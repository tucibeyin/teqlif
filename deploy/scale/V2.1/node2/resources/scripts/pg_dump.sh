#!/bin/bash
set -euo pipefail

BACKUP_DIR=/project/teqlif/backups/pg_dump
PGHOST=10.10.0.1
PGPORT=5432
PGUSER=teqlif
PGDATABASE=teqlif
RETENTION_DAYS=7
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
DEST="${BACKUP_DIR}/teqlif_${TIMESTAMP}.dump"
GLOBALS_DEST="${BACKUP_DIR}/globals_${TIMESTAMP}.sql"

install -d "${BACKUP_DIR}"

source /project/teqlif/config/.env.backup

# ── 1. Globals dump (roller, pgvector uyumu) ─────────────────────────────────
# teqlif_repl NOSUPERUSER — pg_hba.conf: host postgres teqlif_repl 10.10.0.2/32 scram-sha-256
GLOBALS_TMP="${GLOBALS_DEST}.tmp"
PGPASSWORD="${REPL_PASSWORD}" pg_dumpall \
    --globals-only --no-role-passwords \
    -h "${PGHOST}" -p "${PGPORT}" -U teqlif_repl \
    > "${GLOBALS_TMP}"
mv "${GLOBALS_TMP}" "${GLOBALS_DEST}"
find "${BACKUP_DIR}" -name "globals_*.sql" -mtime +${RETENTION_DAYS} -delete

# ── 2. Veritabanı dump (.tmp → doğrulama → mv) ───────────────────────────────
DEST_TMP="${DEST}.tmp"
PGPASSWORD="${TEQLIF_DB_PASSWORD}" pg_dump \
    -h "${PGHOST}" -p "${PGPORT}" -U "${PGUSER}" \
    -Fc "${PGDATABASE}" > "${DEST_TMP}"

# Bütünlük doğrulaması — içerik listesi çıkarılamazsa dump bozuk
pg_restore --list "${DEST_TMP}" > /dev/null

mv "${DEST_TMP}" "${DEST}"

find "${BACKUP_DIR}" -name "teqlif_*.dump*" -mtime +${RETENTION_DAYS} -delete
logger "teqlif pg_dump: ${DEST} ($(du -sh ${DEST} | cut -f1))"
REDIS_OUT=$(redis-cli -h 10.10.0.1 -p 6379 -a "${CORE_REDIS_PASS}" --no-auth-warning HSET teqlif:agent:job_ok pg_dump "$(date -u +%Y-%m-%dT%H:%M:%SZ)" 2>&1) || true
logger "teqlif pg_dump: redis_heartbeat=${REDIS_OUT}"
