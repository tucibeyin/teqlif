#!/bin/bash
# ╔══════════════════════════════════════════════════════════════════════════════╗
# ║  teqlif V2.1 — node1 Tam Çöküş Kurtarma Runbook                           ║
# ║                                                                              ║
# ║  ÇALIŞTIRILACAK YER: node2                                                  ║
# ║  KULLANIM: sudo bash runbook.sh                                              ║
# ║                                                                              ║
# ║  İki mod (otomatik seçilir):                                                 ║
# ║    PITR  — pg_basebackup + WAL replay → RPO ~1 dk  (tercih edilen)          ║
# ║    DUMP  — pg_dump restore            → RPO ~24 saat (fallback)             ║
# ╚══════════════════════════════════════════════════════════════════════════════╝
set -euo pipefail

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
CYAN='\033[0;36m'; BOLD='\033[1m'; NC='\033[0m'

log_step() { echo -e "\n${BOLD}${CYAN}══ $* ══${NC}"; }
log_ok()   { echo -e "${GREEN}  ✓${NC} $*"; }
log_warn() { echo -e "${YELLOW}  ⚠${NC} $*"; }
log_err()  { echo -e "${RED}  ✗${NC} $*" >&2; }
confirm()  {
    echo -e "${YELLOW}  → $1${NC}"
    read -r -p "    Devam et? [y/N] " ans
    [[ "${ans,,}" == "y" ]] || { echo "İptal edildi."; exit 1; }
}

# ── Sabitler ─────────────────────────────────────────────────────────────────
NODE2_IP="135.125.223.43"
NODE1_WG="10.10.0.1"
PG_DATA="/var/lib/postgresql/17/main"
PG_CONF="/etc/postgresql/17/main"
WAL_DIR="/project/teqlif/backups/pg_wal"
BASEBACKUP_DIR="/project/teqlif/backups/pg_basebackup"
DUMP_DIR="/project/teqlif/backups/pg_dump"
RESTORE_DIR="/project/teqlif/recovery/pg_restore"
LOG="/project/teqlif/logs/runbook_$(date +%Y%m%d_%H%M%S).log"

source /project/teqlif/config/.env.backup

# ── Yetki kontrolü ───────────────────────────────────────────────────────────
[ "$(id -u)" -eq 0 ] || { log_err "sudo ile çalıştırın: sudo bash $0"; exit 1; }

exec > >(tee -a "${LOG}") 2>&1

echo ""
echo -e "${BOLD}╔══════════════════════════════════════════════════════════════╗${NC}"
echo -e "${BOLD}║       teqlif node1 Kurtarma Runbook — $(date -u +%Y-%m-%d\ %H:%M\ UTC)     ║${NC}"
echo -e "${BOLD}╚══════════════════════════════════════════════════════════════╝${NC}"
echo ""
log_warn "Bu script node1 tamamen erişilemez olduğunda çalıştırılır."
log_warn "Log: ${LOG}"
echo ""

# ────────────────────────────────────────────────────────────────────────────
log_step "1. Ön Kontroller"
# ────────────────────────────────────────────────────────────────────────────

# node1 gerçekten çökmüş mü?
if ping -c 2 -W 2 "${NODE1_WG}" >/dev/null 2>&1; then
    log_warn "node1 (${NODE1_WG}) PING'e yanıt veriyor!"
    confirm "node1 erişilebilir görünüyor. Yine de devam etmek istiyor musun?"
else
    log_ok "node1 erişilemez — devam."
fi

# WAL güncelliği
log_step "WAL Segment Durumu"
LATEST_WAL=$(ls -t "${WAL_DIR}" 2>/dev/null | head -1)
if [ -z "${LATEST_WAL}" ]; then
    log_warn "WAL dizini boş: ${WAL_DIR}"
else
    WAL_AGE=$(( $(date +%s) - $(stat -c %Y "${WAL_DIR}/${LATEST_WAL}") ))
    WAL_AGE_MIN=$(( WAL_AGE / 60 ))
    if [ "${WAL_AGE_MIN}" -lt 5 ]; then
        log_ok "Son WAL segmenti ${WAL_AGE_MIN} dk önce (${LATEST_WAL})"
    else
        log_warn "Son WAL segmenti ${WAL_AGE_MIN} dk önce — pg_receivewal durmuş olabilir"
    fi
fi

# pg_receivewal durdur
log_step "2. pg_receivewal Durdur"
if systemctl is-active teqlif-pg-receivewal >/dev/null 2>&1; then
    systemctl stop teqlif-pg-receivewal
    log_ok "teqlif-pg-receivewal durduruldu"
else
    log_ok "teqlif-pg-receivewal zaten durmuş"
fi

# ────────────────────────────────────────────────────────────────────────────
log_step "3. Kurtarma Modu Seç"
# ────────────────────────────────────────────────────────────────────────────

LATEST_BASEBACKUP=$(ls -1dt "${BASEBACKUP_DIR}"/[0-9]* 2>/dev/null | grep -v '\.tmp$' | head -1 || true)
LATEST_DUMP=$(ls -1t "${DUMP_DIR}"/teqlif_*.dump 2>/dev/null | grep -v '\.tmp$' | head -1 || true)

if [ -n "${LATEST_BASEBACKUP}" ]; then
    BB_AGE=$(( ( $(date +%s) - $(stat -c %Y "${LATEST_BASEBACKUP}") ) / 3600 ))
    log_ok "pg_basebackup bulundu: $(basename ${LATEST_BASEBACKUP}) (${BB_AGE} saat önce)"
    log_ok "WAL ile birlikte RPO ~1 dk"
    RESTORE_MODE="PITR"
else
    log_warn "pg_basebackup YOK — pg_dump'a düşülüyor (RPO ~24 saat)"
    if [ -z "${LATEST_DUMP}" ]; then
        log_err "pg_dump da bulunamadı! ${DUMP_DIR} kontrol et."
        exit 1
    fi
    DUMP_AGE=$(( ( $(date +%s) - $(stat -c %Y "${LATEST_DUMP}") ) / 3600 ))
    log_ok "pg_dump bulundu: $(basename ${LATEST_DUMP}) (${DUMP_AGE} saat önce)"
    RESTORE_MODE="DUMP"
fi

echo ""
echo -e "  Kurtarma modu: ${BOLD}${RESTORE_MODE}${NC}"
confirm "Kurtarmaya başlanacak. Onaylıyor musun?"

# ────────────────────────────────────────────────────────────────────────────
log_step "4. PostgreSQL Hazırlık"
# ────────────────────────────────────────────────────────────────────────────

# Önce mevcut PG instance'ını durdur
systemctl stop postgresql 2>/dev/null || true
log_ok "Mevcut PostgreSQL durduruldu (varsa)"

if [ "${RESTORE_MODE}" = "PITR" ]; then
    # ── PITR: pg_basebackup + WAL replay ─────────────────────────────────────
    log_step "4a. PITR — Base Backup Geri Yükle"

    install -d "${RESTORE_DIR}"
    rm -rf "${PG_DATA}"
    install -d -o postgres -g postgres -m 700 "${PG_DATA}"

    # base.tar.gz'yi data dizinine aç
    BASE_TAR="${LATEST_BASEBACKUP}/base.tar.gz"
    log_ok "Aç: ${BASE_TAR} → ${PG_DATA}"
    sudo -u postgres tar -xzf "${BASE_TAR}" -C "${PG_DATA}"

    # pg_wal.tar.gz varsa pg_wal dizinine aç (--wal-method=stream ürünü)
    WAL_TAR="${LATEST_BASEBACKUP}/pg_wal.tar.gz"
    sudo -u postgres mkdir -p "${PG_DATA}/pg_wal"
    if [ -f "${WAL_TAR}" ]; then
        log_ok "Aç: ${WAL_TAR} → ${PG_DATA}/pg_wal/"
        sudo -u postgres tar -xzf "${WAL_TAR}" -C "${PG_DATA}/pg_wal/"
    else
        log_warn "pg_wal.tar.gz bulunamadı: ${WAL_TAR} — pg_receivewal WAL'larıyla devam"
    fi

    # conf.d dizini yoksa oluştur (pg_basebackup data dizini oluşturur, conf dizini ayrı)
    mkdir -p "${PG_CONF}/conf.d"
    chown postgres:postgres "${PG_CONF}/conf.d"

    # WAL dosyalarını staging'e kopyala — 700/600 backup ağacını değiştirmeden postgres erişimi sağlar.
    # /project/teqlif/backups üst dizini 700 ve WAL dosyaları 600 tucibeyin:tucibeyin olduğundan
    # 'chgrp postgres + chmod 750 pg_wal' yaklaşımı üst dizin (700) traversal bariyerini aşamaz.
    WAL_STAGE="${RESTORE_DIR}/pg_wal_stage"
    rm -rf "${WAL_STAGE}"
    install -d -o postgres -g postgres -m 755 "${WAL_STAGE}"
    cp "${WAL_DIR}"/* "${WAL_STAGE}/" 2>/dev/null || true
    chown -R postgres:postgres "${WAL_STAGE}"
    chmod 750 "${WAL_STAGE}"
    find "${WAL_STAGE}" -type f -exec chmod 640 {} +
    WAL_STAGE_COUNT=$(ls -1 "${WAL_STAGE}" 2>/dev/null | wc -l)
    log_ok "WAL staging: ${WAL_STAGE} (${WAL_STAGE_COUNT} segment)"
    [ "${WAL_STAGE_COUNT}" -eq 0 ] && { log_err "WAL_DIR boş — staging başarısız"; exit 1; }

    # max_connections ve hot_standby: node1 (150) ile uyumlu olmazsa PG açılışta FATAL verir
    cat > "${PG_CONF}/conf.d/dr.conf" <<EOF
max_connections = 200
hot_standby = on
EOF
    chown postgres:postgres "${PG_CONF}/conf.d/dr.conf"
    log_ok "dr.conf: max_connections=200, hot_standby=on yazıldı"

    # restore_command yapılandır
    # recovery_target_timeline='latest': pg_wal.tar.gz + pg_receivewal WAL'larının
    # TÜMünü replay eder. 'immediate' kullanılmamalı — ilk checkpoint'te durur.
    cat > "${PG_CONF}/conf.d/recovery.conf" <<EOF
restore_command = 'cp ${WAL_STAGE}/%f %p'
recovery_target_timeline = 'latest'
EOF
    chown postgres:postgres "${PG_CONF}/conf.d/recovery.conf"

    # recovery.signal oluştur
    sudo -u postgres touch "${PG_DATA}/recovery.signal"
    log_ok "recovery.signal oluşturuldu — PG başlarken WAL replay yapacak"

else
    # ── DUMP: pg_restore ──────────────────────────────────────────────────────
    log_step "4b. DUMP — pg_restore"
    log_ok "Kaynak: ${LATEST_DUMP}"

    # node2 local PostgreSQL başlat (varsa, temiz halde)
    systemctl start postgresql
    sleep 3

    # Globals (roller, pgvector uyumu) önce restore et
    LATEST_GLOBALS=$(ls -1t "${DUMP_DIR}"/globals_*.sql 2>/dev/null | head -1 || true)
    if [ -n "${LATEST_GLOBALS}" ]; then
        log_ok "Globals restore: ${LATEST_GLOBALS}"
        sudo -u postgres psql -f "${LATEST_GLOBALS}" postgres || true
    else
        log_warn "globals_*.sql bulunamadı — teqlif rolü manuel oluşturulacak"
        sudo -u postgres psql -c "CREATE ROLE teqlif WITH LOGIN;" postgres 2>/dev/null || true
    fi

    # Veritabanı oluştur ve restore et
    sudo -u postgres psql -c "DROP DATABASE IF EXISTS teqlif;" postgres || true
    sudo -u postgres psql -c "CREATE DATABASE teqlif OWNER teqlif;" postgres

    # pg_restore: local socket (peer auth), postgres superuser ile restore
    # --role=teqlif kaldırıldı: CREATE EXTENSION (vector/pg_trgm/unaccent) SUPERUSER gerektirir
    # dump içindeki "ALTER TABLE ... OWNER TO teqlif" komutları sahipliği doğru aktarır
    EXT="${LATEST_DUMP##*.}"
    if [ "${EXT}" = "gz" ]; then
        zcat "${LATEST_DUMP}" | sudo -u postgres pg_restore -d teqlif
    else
        sudo -u postgres pg_restore -d teqlif "${LATEST_DUMP}"
    fi
    log_ok "pg_restore tamamlandı"
fi

# ────────────────────────────────────────────────────────────────────────────
log_step "5. PostgreSQL Başlat"
# ────────────────────────────────────────────────────────────────────────────

systemctl start postgresql

if [ "${RESTORE_MODE}" = "PITR" ]; then
    # WAL replay bitene kadar bekle (pg_is_in_recovery() = false → tamamlandı)
    log_ok "PITR WAL replay bekleniyor (maks 10 dk)..."
    pitr_ok=false
    for i in $(seq 1 120); do
        if sudo -u postgres psql -At -c "SELECT NOT pg_is_in_recovery();" postgres 2>/dev/null | grep -q '^t$'; then
            pitr_ok=true
            break
        fi
        sleep 5
    done
    if ! $pitr_ok; then
        log_err "PITR 10 dakikada tamamlanamadı — 'journalctl -u postgresql' kontrol et."
        exit 1
    fi
    log_ok "PITR tamamlandı (pg_is_in_recovery = false)"

    # WAL staging temizle (backup ağacı hiç değiştirilmedi — restore gerekmiyor)
    rm -rf "${WAL_STAGE}"

    # conf.d temizle (artık gerekmiyor)
    rm -f "${PG_CONF}/conf.d/recovery.conf"
    systemctl reload postgresql 2>/dev/null || true
    log_ok "PITR recovery modu kapatıldı, WAL staging temizlendi"
else
    sleep 5
fi

if sudo -u postgres psql -At -c "SELECT 'OK';" teqlif 2>/dev/null | grep -q OK; then
    log_ok "PostgreSQL ayakta — teqlif veritabanı erişilebilir"
else
    log_err "PostgreSQL başlatılamadı! 'journalctl -u postgresql' kontrol et."
    exit 1
fi

# ────────────────────────────────────────────────────────────────────────────
log_step "6. Uygulama Sunucusu (nginx + FastAPI DR)"
# ────────────────────────────────────────────────────────────────────────────

REPO_DIR="/var/www/teqlif.com"
DR_ENV="/project/teqlif/config/.env.dr"
CF_CERT="/etc/ssl/teqlif/cf-origin.crt"
CF_KEY="/etc/ssl/teqlif/cf-origin.key"
APP_OK=false

prereq_ok=true
if [ ! -f "${DR_ENV}" ]; then
    log_err ".env.dr bulunamadı: ${DR_ENV}"
    echo "  FastAPI DR için bu dosya zorunludur. İçermesi gereken değişkenler:"
    echo "  DATABASE_URL=postgresql://teqlif:<şifre>@127.0.0.1:5432/teqlif"
    echo "  REDIS_URL=redis://:<redis_şifre>@127.0.0.1:6379/0"
    echo "  SECRET_KEY=<üretim_secret_key>, USE_PGBOUNCER=false"
    echo "  (node1:/project/teqlif/config/.env.production referans alın)"
    prereq_ok=false
elif grep -q '<[a-z_]*>' "${DR_ENV}" 2>/dev/null; then
    log_err ".env.dr içinde doldurulmamış yer tutucu var:"
    grep '<[a-z_]*>' "${DR_ENV}" | sed 's/^/    /' >&2
    prereq_ok=false
fi
if [ ! -f "${CF_CERT}" ] || [ ! -f "${CF_KEY}" ]; then
    log_err "Cloudflare origin sertifikası eksik: /etc/ssl/teqlif/"
    echo "  nginx HTTPS için gereklidir. Başka bir node'dan kopyalayın:"
    echo "  mkdir -p /etc/ssl/teqlif"
    echo "  scp node3:/etc/ssl/teqlif/cf-origin.crt /etc/ssl/teqlif/"
    echo "  scp node3:/etc/ssl/teqlif/cf-origin.key /etc/ssl/teqlif/"
    prereq_ok=false
fi

if $prereq_ok; then
    REPO_NODE2="${REPO_DIR}/deploy/scale/V2.1/node2"

    # P0: Stalwart 0.0.0.0:443'ü ACME TLS-ALPN-01 için tutuyor; DR'da nginx 443'e ihtiyaç duyar.
    # Stalwart'ı durdur → nginx 443'ü bağlayabilir.
    # Mail servisi (25/465/993) DR boyunca durur — teqlif.com ayakta kalması öncelik.
    # Kalıcı çözüm: Stalwart → DNS-01 ACME + 127.0.0.1:8443 (bkz. 01_architecture.md)
    if systemctl is-active stalwart-mail >/dev/null 2>&1; then
        systemctl stop stalwart-mail
        log_ok "stalwart-mail durduruldu (nginx port 443 için — P0 DR güvenliği)"
    fi

    # nginx config güncelle ve başlat
    cp "${REPO_NODE2}/resources/nginx/nginx.conf" /etc/nginx/nginx.conf
    # ADR-17: Cloudflare IP restore + mTLS (dr.conf'ta cloudflare-origin-pull.conf include'u var)
    cp "${REPO_NODE2}/resources/nginx/cloudflare-real-ip.conf"     /etc/nginx/cloudflare-real-ip.conf
    cp "${REPO_NODE2}/resources/nginx/cloudflare-origin-pull.conf" /etc/nginx/cloudflare-origin-pull.conf
    # ADR-16: conf.d/<project>/ subdirectory yapısı
    # Not: dr.conf.disabled normal modda yüklenmez; DR aktivasyonunda aşağıda .conf'a çevrilir
    _conf_root="${REPO_NODE2}/resources/nginx/conf.d"
    for _src_dir in "${_conf_root}"/*/; do
        [ -d "${_src_dir}" ] || continue
        _project=$(basename "${_src_dir}")
        mkdir -p "/etc/nginx/conf.d/${_project}"
        cp "${_src_dir}"*.conf "/etc/nginx/conf.d/${_project}/" 2>/dev/null || true
    done
    # DR aktivasyonu: dr.conf.disabled → dr.conf (Stalwart durduruldu, :443 artık boş)
    cp "${REPO_NODE2}/resources/nginx/conf.d/teqlif/dr.conf.disabled" \
       /etc/nginx/conf.d/teqlif/dr.conf
    if nginx -t 2>&1; then
        # enable --now değil: nginx zaten active olabilir ama :443'ü bağlamamış.
        # restart zorunlu — master process'in yeni socket alması için.
        systemctl enable nginx && systemctl restart nginx
        log_ok "nginx başlatıldı (restart — port 443 bağlandı)"
    else
        log_err "nginx config hatası — 'nginx -t' çıktısını kontrol et"
        prereq_ok=false
    fi
fi

if $prereq_ok; then
    # teqlif-dr.service kur ve başlat
    cp "${REPO_NODE2}/systemd/teqlif-dr.service" /etc/systemd/system/
    systemctl daemon-reload
    systemctl enable --now teqlif-dr.service
    sleep 8

    if systemctl is-active teqlif-dr.service > /dev/null 2>&1; then
        log_ok "teqlif-dr.service aktif"
        APP_OK=true
    else
        log_err "teqlif-dr.service başlatılamadı"
        echo "  Detay: journalctl -u teqlif-dr.service -n 30 --no-pager"
    fi
fi

if ! $prereq_ok && ! $APP_OK; then
    echo ""
    log_warn "Uygulama sunucusu hazır DEĞİL — yukarıdaki hataları giderin."
    log_warn "DNS değişikliği yapılırsa tüm kullanıcılar 502/ERR_CONNECTION_REFUSED alacak."
    echo ""
    confirm "Uygulama sunucusu hazır olmadan DNS adımına geçmek istiyor musun?"
fi

# ────────────────────────────────────────────────────────────────────────────
log_step "7. DNS Değişikliği (MANUEL)"
# ────────────────────────────────────────────────────────────────────────────

echo ""
echo -e "${BOLD}  Cloudflare panelinde şu A kayıtlarını ${NODE2_IP} yap:${NC}"
echo ""
echo -e "  ${YELLOW}teqlif.com${NC}         A  →  ${NODE2_IP}  (Proxied)"
echo -e "  ${YELLOW}www.teqlif.com${NC}     A  →  ${NODE2_IP}  (Proxied)"
echo -e "  ${YELLOW}api.teqlif.com${NC}     A  →  ${NODE2_IP}  (Proxied)"
echo ""
echo -e "  ${RED}⚠ uploads.teqlif.com: MinIO node1'de — bu DNS kaydını DEĞİŞTİRME${NC}"
echo -e "     Node1 recovery tamamlanana kadar medya yüklemeleri çalışmayacak."
echo -e "     Bu beklenen bir degradation'dır; DNS'i değiştirirsen node2'de de 502 alırsın."
echo ""
echo -e "  URL: ${CYAN}https://dash.cloudflare.com → teqlif.com → DNS${NC}"
echo ""
confirm "DNS değişikliklerini yaptın mı?"

# ────────────────────────────────────────────────────────────────────────────
log_step "8. Özet"
# ────────────────────────────────────────────────────────────────────────────

echo ""
log_ok "PostgreSQL: çalışıyor (node2 local, 127.0.0.1:5432)"
log_ok "Kurtarma modu: ${RESTORE_MODE}"
if $APP_OK; then
    log_ok "nginx + teqlif-dr.service: aktif"
else
    log_warn "nginx + teqlif-dr.service: BAŞLATILMADI (ön koşullar eksikti)"
fi
log_ok "DNS: teqlif.com/www/api → node2'ye (${NODE2_IP}) yönlendirildi"
log_warn "DNS: uploads.teqlif.com → değiştirilmedi (MinIO node1'de, erişilemez)"
log_ok "Log dosyası: ${LOG}"
echo ""
echo -e "${YELLOW}  NOTLAR:${NC}"
echo "  • node2 HDD (~445 IOPS) — node1 NVMe'ye kıyasla %5-15 PG performansı"
echo "  • Medya yüklemeleri (hikaye/DM video) çalışmayacak — MinIO node1'de"
echo "  • Arka plan worker'ları (teqlif-worker) başlatılmadı — HDD'yi zorlamasın"
echo "  • teqlif-redis-replica node2'de aktif; node1 çökmüşse auto-promote olmuş olmalı"
echo ""
echo -e "${BOLD}  GERİ DÖNÜŞ (node1 kurtarıldığında):${NC}"
echo "  1. node1 bootstrap + sudo teqlif-restart"
echo "  2. node2'den pg_dump al: pg_dump -h 127.0.0.1 -U teqlif -Fc teqlif > /tmp/recovery.dump"
echo "  3. node1'e restore: scp /tmp/recovery.dump node1:/tmp/ && ssh node1 pg_restore ..."
echo "  4. DNS'i node1'e geri al (tüm kayıtlar dahil uploads.teqlif.com)"
echo "  5. node2 DR kapat: sudo systemctl disable --now teqlif-dr.service"
echo "  6. pg_receivewal yeniden başlat: sudo systemctl start teqlif-pg-receivewal"
echo ""
echo -e "${GREEN}  Runbook tamamlandı — $(date -u +%Y-%m-%dT%H:%M:%SZ)${NC}"
