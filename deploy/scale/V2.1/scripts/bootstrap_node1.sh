#!/bin/bash
# bootstrap_node1.sh — teqlif V2.1 Core (OVH Gravelines FR, 10.10.0.1)
# Bare metal NVMe RAID-1 | PostgreSQL + PgBouncer + Redis×3 + MinIO + FastAPI + nginx
# Çalıştır: sudo bash bootstrap_node1.sh
# Ortam: SECRETS_FILE=/tmp/teqlif-secrets.env SSH_PUBKEY="ssh-ed25519 ..."

set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/_common.sh"

NODE_ID="node1"
WG_IP="10.10.0.1"
REPO_DIR="${REPO_DIR:-/var/www/teqlif.com}"
NODE_DIR="${REPO_DIR}/deploy/scale/V2.1/${NODE_ID}"
SECRETS_FILE="${SECRETS_FILE:-}"
PG_VERSION="17"
LIVEKIT_VER="${LIVEKIT_VER:-v1.13.7}"
MINIO_RELEASE="${MINIO_RELEASE:-RELEASE.2025-09-07T16-13-09Z}"

main() {
    check_root
    check_debian
    echo -e "${BOLD}${CYAN}teqlif V2.1 — ${NODE_ID} bootstrap (${WG_IP}) [CORE]${NC}"

    install_base_packages
    install_pgdg_repo
    setup_user "${SSH_PUBKEY:-}"
    setup_teqlif_directories
    setup_ntp
    setup_autoupdates
    setup_limits
    # NVMe bare metal: swap gerekmiyor (32GB ECC RAM)
    clone_repo "${REPO_DIR}"
    setup_logrotate
    setup_journald
    setup_auditd
    setup_thp_disable
    setup_crowdsec
    setup_crowdsec_cloudflare_bouncer "${NODE_DIR}"
    setup_crowdsec_cf_sync            "${NODE_DIR}"
    setup_node_conf    "${NODE_DIR}"
    setup_wg_keygen
    setup_wg_config    "${NODE_DIR}"
    setup_wg_sudoers
    setup_sysctl       "${NODE_DIR}"
    setup_apt_timing
    setup_nvme_io_scheduler
    ufw_node1
    install_postgresql
    setup_postgresql_conf "${NODE_DIR}"
    install_pgbouncer
    install_redis
    setup_redis_instances "${NODE_DIR}"
    install_minio
    setup_minio        "${NODE_DIR}"
    setup_venv "${REPO_DIR}"
    setup_env_template \
        "${NODE_DIR}/resources/.env.production.template" \
        "/project/teqlif/config/.env.production"
    setup_core_services "${NODE_DIR}"
    install_nginx
    setup_nginx "${NODE_DIR}"
    install_certbot
    install_promtail
    setup_promtail "${NODE_DIR}" "${NODE_ID}"
    install_node_exporter
    install_postgres_exporter

    if [ -n "${SECRETS_FILE:-}" ]; then
        apply_secrets "${SECRETS_FILE}" \
            /project/teqlif/config /etc/wireguard /project/teqlif/config/redis \
            /etc/crowdsec/bouncers
        # CF secrets tamam → sync timer'ı başlat
        # (crowdsec-cloudflare-bouncer servisi v0.3.0 broken, kasıtlı disable — ADR §48)
        systemctl start crowdsec-cf-sync.timer 2>/dev/null || \
            log_warn "crowdsec-cf-sync.timer başlatılamadı"
        # İlk sync'i hemen tetikle (timer OnBootSec=120s beklemeden)
        systemctl start crowdsec-cf-sync.service 2>/dev/null || \
            log_warn "crowdsec-cf-sync ilk çalışma başarısız (log: journalctl -u crowdsec-cf-sync)"
    fi

    print_summary "${NODE_ID}" "${WG_IP}" \
        "secrets.env Bölüm 3: pubkey → $(cat /etc/wireguard/pubkey)" \
        "wg_mesh_apply.sh çalıştır (tüm pubkey'ler dolduktan sonra)" \
        "wg-quick up wg0 && systemctl enable wg-quick@wg0" \
        "pg_hba.conf: teqlif satırı + node2 replicator satırı ekle (conf.d/teqlif.conf otomatik kopyalandı)" \
        "createdb teqlif && createuser teqlif (plan §2.1)" \
        "alembic upgrade head" \
        "certbot certonly --nginx -d uploads.teqlif.com (LE cert)" \
        "Cloudflare origin cert → /etc/ssl/teqlif/cf-origin.{crt,key}" \
        "CrowdSec CF sync: secrets.env'e CLOUDFLARE_ACCOUNT_ID + CLOUDFLARE_TOKEN ekle" \
        "CrowdSec CF sync: apply_secrets sonrası timer otomatik başlar; manuel test: systemctl start crowdsec-cf-sync.service && journalctl -u crowdsec-cf-sync -n 5" \
        "CrowdSec CF sync: Uptime Kuma push URL'si için kalıcı drop-in oluştur:" \
        "  sudo mkdir -p /etc/systemd/system/crowdsec-cf-sync.service.d" \
        "  sudo tee /etc/systemd/system/crowdsec-cf-sync.service.d/heartbeat.conf <<<'[Service]\\nEnvironment=\"HEARTBEAT_URL=<push-url>\"'" \
        "  sudo systemctl daemon-reload" \
        "Cloudflare WAF Custom Rule (zaten kurulu): teqlif.com > Security > WAF > Custom Rules > crowdsec-block: (ip.src in \$crowdsec_block) → Block, First" \
        "Credential JSON kopyala: scp firebase-service-account.json node1:/var/www/teqlif.com/backend/" \
        "Credential JSON kopyala: scp google-play-service-account.json node1:/var/www/teqlif.com/backend/" \
        "chmod 600 /var/www/teqlif.com/backend/{firebase,google-play}-service-account.json" \
        "systemctl start teqlif-redis-core" \
        "systemctl start teqlif-minio && mc alias set + bucket oluştur + bash deploy/scale/V2.1/scripts/setup_minio_policy.sh" \
        "systemctl start teqlif teqlif-worker teqlif-worker-critical"
}

setup_nvme_io_scheduler() {
    log_step "NVMe I/O Scheduler (none)"
    cat > /etc/udev/rules.d/60-nvme-scheduler.rules <<'EOF'
ACTION=="add|change", KERNEL=="nvme[0-9]*", ATTR{queue/scheduler}="none"
EOF
    # Hemen uygula (reboot gerekmez)
    for dev in /sys/block/nvme*/queue/scheduler; do
        [ -f "${dev}" ] && echo none > "${dev}" 2>/dev/null || true
    done
    log_ok "NVMe I/O scheduler = none"
}

ufw_node1() {
    log_step "UFW (node1 — Core)"
    ufw default deny incoming
    ufw default allow outgoing
    ufw allow 22/tcp
    ufw allow 51820/udp
    ufw allow 80/tcp
    ufw allow 443/tcp
    # Tüm dahili servisler sadece WG subnet'ten erişilebilir
    ufw allow in on wg0 from 10.10.0.0/24
    ufw_enable
}

install_postgresql() {
    log_step "PostgreSQL ${PG_VERSION} + pgvector"
    apt-get install -y -qq \
        "postgresql-${PG_VERSION}" \
        "postgresql-client-${PG_VERSION}" \
        "postgresql-${PG_VERSION}-pgvector"
    log_ok "PostgreSQL ${PG_VERSION} + pgvector kuruldu"
}

setup_postgresql_conf() {
    local node_dir="${1}"
    log_step "PostgreSQL conf.d (K4 parametreleri)"
    local conf_src="${node_dir}/resources/postgresql/conf.d/teqlif.conf"
    local conf_dst="/etc/postgresql/${PG_VERSION}/main/conf.d/teqlif.conf"
    local conf_dir="/etc/postgresql/${PG_VERSION}/main/conf.d"
    mkdir -p "${conf_dir}"
    chown root:postgres "${conf_dir}"
    chmod 750 "${conf_dir}"
    cp "${conf_src}" "${conf_dst}"
    chown root:postgres "${conf_dst}"
    chmod 640 "${conf_dst}"
    # postgresql.conf'da include_dir etkinse conf.d otomatik yüklenir; değilse ekle
    local pg_conf="/etc/postgresql/${PG_VERSION}/main/postgresql.conf"
    grep -qxF "include_dir = 'conf.d'" "${pg_conf}" \
        || echo "include_dir = 'conf.d'" >> "${pg_conf}"
    log_ok "conf.d/teqlif.conf kopyalandı (pg_reload_conf() ile aktif olur)"
}

install_pgbouncer() {
    log_step "PgBouncer"
    apt-get install -y -qq pgbouncer
    systemctl disable --now pgbouncer 2>/dev/null || true
    log_ok "PgBouncer kuruldu (config sonrası başlatılacak)"
}

install_redis() {
    log_step "Redis"
    apt-get install -y -qq redis-server
    systemctl disable --now redis-server 2>/dev/null || true
    log_ok "redis-server kuruldu (varsayılan servis durduruldu)"
}

setup_redis_instances() {
    local node_dir="${1}"
    log_step "teqlif Redis (core)"
    mkdir -p /project/teqlif/config/redis
    cp "${node_dir}/resources/redis/redis-core.conf" /project/teqlif/config/redis/
    mkdir -p /project/teqlif/data/redis/core
    chown -R tucibeyin:tucibeyin /project/teqlif/data/redis
    cp "${node_dir}/systemd/teqlif-redis-core.service" /etc/systemd/system/
    systemctl daemon-reload
    systemctl enable teqlif-redis-core
    log_ok "teqlif-redis-core enable edildi"
}

install_minio() {
    log_step "MinIO (${MINIO_RELEASE})"
    local base="https://github.com/minio/minio/releases/download/${MINIO_RELEASE}"
    curl -fsSL "${base}/minio.linux-amd64.${MINIO_RELEASE}" -o /usr/local/bin/minio
    chmod +x /usr/local/bin/minio
    # mc (MinIO client)
    local mc_rel="RELEASE.2025-08-13T08-35-41Z"
    curl -fsSL "https://github.com/minio/mc/releases/download/${mc_rel}/mc.linux-amd64.${mc_rel}" -o /usr/local/bin/mc
    chmod +x /usr/local/bin/mc
    log_ok "MinIO + mc kuruldu"
}

setup_minio() {
    local node_dir="${1}"
    log_step "teqlif MinIO config"
    mkdir -p /project/teqlif/data/minio/data
    chown -R tucibeyin:tucibeyin /project/teqlif/data/minio
    # MinIO için ayrı minimal env (sadece root credentials)
    cat > /project/teqlif/config/.env.minio <<'ENVEOF'
MINIO_ROOT_USER=<minio_root_user>
MINIO_ROOT_PASSWORD=<minio_root_password>
ENVEOF
    chmod 600 /project/teqlif/config/.env.minio
    cp "${node_dir}/systemd/teqlif-minio.service" /etc/systemd/system/
    systemctl daemon-reload
    systemctl enable teqlif-minio
    log_ok "teqlif-minio enable edildi (secrets doldurulunca: systemctl start teqlif-minio)"
    log_ok "MinIO ILM (recordings/ 4 gün): servis başladıktan sonra çalıştır → scripts/setup_minio_ilm.sh"
}

install_nginx() {
    log_step "nginx"
    apt-get install -y -qq nginx
    log_ok "nginx kuruldu"
}

setup_nginx() {
    local node_dir="${1}"
    log_step "nginx config"
    cp "${node_dir}/resources/nginx/nginx.conf" /etc/nginx/nginx.conf
    # ADR-17: Cloudflare IP restore + mTLS dosyaları /etc/nginx/ kök dizinine
    cp "${node_dir}/resources/nginx/cloudflare-real-ip.conf"     /etc/nginx/cloudflare-real-ip.conf
    cp "${node_dir}/resources/nginx/cloudflare-origin-pull.conf" /etc/nginx/cloudflare-origin-pull.conf
    # ADR-16: conf.d/<proje>/ subdirectory yapısı; 00-shared/ global kurallar
    local conf_root="${node_dir}/resources/nginx/conf.d"
    for src_dir in "${conf_root}"/*/; do
        [ -d "${src_dir}" ] || continue
        local project; project=$(basename "${src_dir}")
        mkdir -p "/etc/nginx/conf.d/${project}"
        cp "${src_dir}"*.conf "/etc/nginx/conf.d/${project}/" 2>/dev/null || true
    done
    mkdir -p /etc/ssl/teqlif
    touch /etc/ssl/teqlif/cf-origin.crt /etc/ssl/teqlif/cf-origin.key
    chmod 600 /etc/ssl/teqlif/cf-origin.key
    nginx -t 2>/dev/null || log_warn "nginx config test başarısız (SSL cert eksik, devam ediliyor)"
    systemctl enable nginx
    log_ok "nginx config kopyalandı"
}

install_certbot() {
    log_step "Certbot (Let's Encrypt)"
    apt-get install -y -qq certbot python3-certbot-nginx
    log_ok "Certbot kuruldu"
}

install_node_exporter() {
    log_step "node_exporter"
    local VER="1.8.2"
    curl -fsSL "https://github.com/prometheus/node_exporter/releases/download/v${VER}/node_exporter-${VER}.linux-amd64.tar.gz" \
        | tar xz -C /tmp/
    mv "/tmp/node_exporter-${VER}.linux-amd64/node_exporter" /usr/local/bin/
    cat > /etc/systemd/system/node_exporter.service <<EOF
[Unit]
Description=Prometheus Node Exporter
[Service]
Type=simple
User=tucibeyin
ExecStart=/usr/local/bin/node_exporter --web.listen-address=10.10.0.1:9100
Restart=always
[Install]
WantedBy=multi-user.target
EOF
    systemctl daemon-reload
    systemctl enable --now node_exporter
    log_ok "node_exporter aktif (10.10.0.1:9100)"
}

install_postgres_exporter() {
    log_step "postgres_exporter"
    local VER="0.15.0"
    curl -fsSL "https://github.com/prometheus-community/postgres_exporter/releases/download/v${VER}/postgres_exporter-${VER}.linux-amd64.tar.gz" \
        | tar xz -C /tmp/
    mv "/tmp/postgres_exporter-${VER}.linux-amd64/postgres_exporter" /usr/local/bin/
    cp "${NODE_DIR}/systemd/postgres-exporter.service" /etc/systemd/system/
    systemctl daemon-reload
    systemctl enable postgres-exporter
    log_ok "postgres_exporter enable edildi (PG hazır olunca: systemctl start postgres-exporter)"
}

setup_core_services() {
    local node_dir="${1}"
    log_step "teqlif uygulama servisleri"
    for svc in teqlif.service teqlif-worker.service teqlif-worker-critical.service teqlif-worker-video.service; do
        cp "${node_dir}/systemd/${svc}" /etc/systemd/system/
    done
    systemctl daemon-reload
    systemctl enable teqlif teqlif-worker teqlif-worker-critical teqlif-worker-video
    log_ok "teqlif servisleri enable edildi"
}

main "$@"
