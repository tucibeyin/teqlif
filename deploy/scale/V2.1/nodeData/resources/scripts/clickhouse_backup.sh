#!/bin/bash
# clickhouse_backup.sh — teqlif ClickHouse backup (nodeData — lokal)
# Zamanlama: her gün 03:20 UTC (teqlif-clickhouse-backup.timer — nodeData)
#
# Yöntem 1: clickhouse-backup CLI (tercih edilen, atomik snapshot)
# Yöntem 2: SQL BACKUP DATABASE TO Disk('backups', 'name.zip') — GRANT BACKUP ON *.* zorunlu
# Yöntem 3: Native format export + schema.sql DDL (son çare)
#
# Backup tamamlandıktan sonra node2'ye rsync yapılır (offsite_sync.sh için hazırlanır).
# node2 06:30'da offsite_sync ile restic→node101'e gönderir.
#
# Ortam değişkenleri /project/teqlif/config/.env.backup'tan gelir:
#   CLICKHOUSE_DB        — veritabanı adı (varsayılan: teqlif_prod_analytics)
#   CLICKHOUSE_USER      — CH kullanıcısı (varsayılan: teqlif)
#   CLICKHOUSE_PASSWORD  — CH parolası
#   CORE_REDIS_PASS      — job_ok Redis kaydı için
#   NODE2_WG_IP          — node2 WireGuard IP (varsayılan: 10.10.0.2)
#   NODE2_BACKUP_USER    — rsync hedef kullanıcı (varsayılan: tucibeyin)

set -euo pipefail

source /project/teqlif/config/.env.backup

CH_HOST="127.0.0.1"
CH_DB="${CLICKHOUSE_DB:-teqlif_prod_analytics}"
CH_USER="${CLICKHOUSE_USER:-teqlif}"
CH_PASS="${CLICKHOUSE_PASSWORD:-}"
CH_PASS_ARG=()
[[ -n "${CH_PASS}" ]] && CH_PASS_ARG=(--password "${CH_PASS}")

NODE2_WG_IP="${NODE2_WG_IP:-10.10.0.2}"
NODE2_BACKUP_USER="${NODE2_BACKUP_USER:-tucibeyin}"

BACKUP_DIR=/project/teqlif/backups/clickhouse
RETENTION_DAYS=7
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
BACKUP_NAME="${CH_DB}_${TIMESTAMP}"
DEST="${BACKUP_DIR}/${BACKUP_NAME}"
BACKUP_METHOD="primary"

LOGFILE=/project/teqlif/logs/clickhouse_backup.log
install -d "$(dirname "${LOGFILE}")"
exec >> "${LOGFILE}" 2>&1

echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) clickhouse_backup: start"

mkdir -p "${BACKUP_DIR}"

# Yöntem 1: clickhouse-backup CLI (tercih edilen, atomik snapshot)
if command -v clickhouse-backup &>/dev/null && \
   clickhouse-backup create "${BACKUP_NAME}" --tables="${CH_DB}.*" 2>/dev/null; then
    :

# Yöntem 2: SQL BACKUP — Disk('backups', ...) → /project/teqlif/backups/clickhouse/
elif clickhouse-client \
        --host "${CH_HOST}" --port 9000 --user "${CH_USER}" "${CH_PASS_ARG[@]}" \
        --query "BACKUP DATABASE \`${CH_DB}\` TO Disk('backups', '${BACKUP_NAME}.zip')"; then
    BACKUP_METHOD="sql"

# Yöntem 3: Native format export + schema.sql DDL (son çare)
else
    BACKUP_METHOD="fallback"
    echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) clickhouse_backup: WARN — Yöntem 1/2 başarısız, fallback başlatıldı"

    if ! clickhouse-client --host "${CH_HOST}" --port 9000 --user "${CH_USER}" "${CH_PASS_ARG[@]}" \
            --query "SELECT 1" > /dev/null 2>&1; then
        echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) clickhouse_backup: FAIL — ClickHouse erişilemiyor (fallback iptal)"
        logger -p user.err "teqlif clickhouse_backup: ClickHouse erişilemiyor"
        exit 1
    fi
    mkdir -p "${DEST}"

    while IFS= read -r tname; do
        echo "-- ${tname}" >> "${DEST}/schema.sql"
        clickhouse-client --host "${CH_HOST}" --port 9000 --user "${CH_USER}" "${CH_PASS_ARG[@]}" \
            --query "SELECT create_table_query FROM system.tables WHERE database='${CH_DB}' AND name='${tname}' FORMAT TabSeparated" \
            2>/dev/null >> "${DEST}/schema.sql" || true
        echo "" >> "${DEST}/schema.sql"
    done < <(clickhouse-client --host "${CH_HOST}" --port 9000 --user "${CH_USER}" "${CH_PASS_ARG[@]}" \
        --query "SELECT name FROM system.tables WHERE database='${CH_DB}' AND name NOT LIKE '.inner%' ORDER BY name" \
        2>/dev/null || true)

    while IFS= read -r tname; do
        clickhouse-client --host "${CH_HOST}" --port 9000 --user "${CH_USER}" "${CH_PASS_ARG[@]}" \
            --query "SELECT * FROM \`${CH_DB}\`.\`${tname}\` FORMAT Native" \
            > "${DEST}/${tname}.native" || true
    done < <(clickhouse-client --host "${CH_HOST}" --port 9000 --user "${CH_USER}" "${CH_PASS_ARG[@]}" \
        --query "SELECT name FROM system.tables WHERE database='${CH_DB}' AND engine NOT IN ('MaterializedView','View') AND name NOT LIKE '.inner%' ORDER BY name" \
        2>/dev/null || true)

    if ! grep -q "^CREATE " "${DEST}/schema.sql" 2>/dev/null; then
        echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) clickhouse_backup: FAIL — fallback schema.sql boş"
        logger -p user.err "teqlif clickhouse_backup: fallback schema.sql geçersiz"
        rm -rf "${DEST}"
        exit 1
    fi

    tar -czf "${DEST}.tar.gz" -C "${BACKUP_DIR}" "$(basename "${DEST}")"
    rm -rf "${DEST}"

    if [[ ! -s "${DEST}.tar.gz" ]]; then
        echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) clickhouse_backup: FAIL — fallback tar.gz boş"
        logger -p user.err "teqlif clickhouse_backup: fallback BAŞARISIZ"
        exit 1
    fi
fi

# Retention temizliği
find "${BACKUP_DIR}" -name '*.tar.gz' -mtime +${RETENTION_DAYS} -delete
find "${BACKUP_DIR}" -name '*.zip'    -mtime +${RETENTION_DAYS} -delete
find "${BACKUP_DIR}" -mindepth 1 -maxdepth 1 -type d -mtime +${RETENTION_DAYS} -exec rm -rf {} +

# ── node2'ye rsync — offsite_sync.sh (06:30) için hazırla ───────────────────
# node2 tucibeyin@10.10.0.2'nin ~/.ssh/authorized_keys'inde nodeData'nın pubkey'i olmalı
NODE2_BACKUP_DIR="/project/teqlif/backups/clickhouse"
NODE2_SSH_PORT="${NODE2_SSH_PORT:-2222}"
if ssh -o BatchMode=yes -o ConnectTimeout=10 -p "${NODE2_SSH_PORT}" \
       "${NODE2_BACKUP_USER}@${NODE2_WG_IP}" "true" 2>/dev/null; then
    if rsync -az --delete --checksum -e "ssh -p ${NODE2_SSH_PORT}" \
            "${BACKUP_DIR}/" \
            "${NODE2_BACKUP_USER}@${NODE2_WG_IP}:${NODE2_BACKUP_DIR}/" 2>&1; then
        echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) clickhouse_backup: rsync → node2 OK"
    else
        echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) clickhouse_backup: FAIL — node2 rsync başarısız (offsite etkilenebilir)"
        exit 1
    fi
else
    echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) clickhouse_backup: WARN — node2 SSH erişilemiyor, rsync atlandı"
    logger -p user.warning "teqlif clickhouse_backup: node2 rsync atlandı (SSH bağlantı hatası)"
fi

TIMESTAMP_NOW=$(date -u +%Y-%m-%dT%H:%M:%SZ)
redis-cli -h 10.10.0.1 -p 6379 -a "${CORE_REDIS_PASS}" --no-auth-warning \
    HSET teqlif:agent:job_ok clickhouse_backup "${TIMESTAMP_NOW}" >/dev/null 2>&1 || true

if [[ "${BACKUP_METHOD}" == "fallback" ]]; then
    logger -p user.warning "teqlif clickhouse_backup: native fallback kullanıldı (Yöntem 1/2 kurulu değil)"
fi

echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) clickhouse_backup: OK (${BACKUP_METHOD})"
logger "teqlif clickhouse_backup: tamamlandı (${BACKUP_METHOD})"
