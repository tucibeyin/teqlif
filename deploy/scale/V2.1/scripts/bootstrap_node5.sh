#!/bin/bash
# bootstrap_node5.sh — teqlif V2.1 Staging + AI Secondary (ZAP Münster DE, 10.10.0.5)
# KVM VPS | Staging stack (izole) + AI Proxy Secondary

set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/_common.sh"

NODE_ID="node5"
WG_IP="10.10.0.5"
REPO_DIR="${REPO_DIR:-/var/www/teqlif.com}"
NODE_DIR="${REPO_DIR}/deploy/scale/V2.1/${NODE_ID}"
SECRETS_FILE="${SECRETS_FILE:-}"
PG_VERSION="17"
MINIO_RELEASE="${MINIO_RELEASE:-RELEASE.2025-09-07T16-13-09Z}"
LIVEKIT_VER="${LIVEKIT_VER:-v1.13.7}"

main() {
    check_root
    check_debian
    echo -e "${BOLD}${CYAN}teqlif V2.1 — ${NODE_ID} bootstrap (${WG_IP}) [STAGING + AI SECONDARY]${NC}"

    install_base_packages
    install_pgdg_repo
    setup_user "${SSH_PUBKEY:-}"
    setup_teqlif_directories
    setup_ntp
    setup_autoupdates
    setup_limits
    setup_swap 4
    clone_repo "${REPO_DIR}"
    setup_logrotate
    setup_journald
    setup_auditd
    setup_thp_disable
    setup_crowdsec
    setup_node_conf    "${NODE_DIR}"
    setup_wg_keygen
    setup_wg_config    "${NODE_DIR}"
    setup_wg_sudoers
    setup_redis_vip_sudoers_client
    setup_sysctl       "${NODE_DIR}"
    setup_apt_timing
    ufw_node5
    install_postgresql_staging
    systemctl enable postgresql@17-main
    install_redis_staging
    install_minio_staging
    install_livekit_staging
    setup_venv "${REPO_DIR}"
    setup_env_template \
        "${NODE_DIR}/resources/.env.staging.template" \
        "/project/teqlif/config/.env.staging"
    setup_env_template \
        "${NODE_DIR}/resources/.env.ai-proxy.template" \
        "/project/teqlif/config/.env.ai-proxy"
    setup_staging_services "${NODE_DIR}"
    setup_ai_proxy_service "${NODE_DIR}"
    install_nginx_staging
    install_certbot
    install_promtail
    setup_promtail "${NODE_DIR}" "${NODE_ID}"
    install_node_exporter

    if [ -n "${SECRETS_FILE:-}" ]; then
        apply_secrets "${SECRETS_FILE}" /project/teqlif/config /etc/wireguard
    fi

    print_summary "${NODE_ID}" "${WG_IP}" \
        "wg_mesh_apply.sh çalıştır" \
        "wg-quick up wg0 && systemctl enable wg-quick@wg0" \
        "Staging PG user + db: createuser teqlif && createdb teqlif_staging" \
        "alembic upgrade head (staging env ile)" \
        "teqlif-agent staging DB erişimi (alembic'ten sonra): pg_hba.conf'a teqlif_agent satırı ekle + sudo -u postgres psql -d teqlif_staging -c 'GRANT SELECT ON users, stream_recordings TO teqlif_agent'" \
        "PG_DSN_STAGING=/etc/teqlif-agent/env dosyasına ekle (aynı credentials, host=127.0.0.1, db=teqlif_staging)" \
        "MinIO staging bucket oluştur: teqlif-staging, teqlif-dm-staging" \
        "certbot certonly --nginx -d staging.uploads.teqlif.com (LE cert)" \
        "Cloudflare origin cert → /etc/ssl/teqlif/cf-origin.{crt,key}" \
        "Credential JSON kopyala: scp firebase-service-account.json node5:/var/www/teqlif.com/backend/" \
        "Credential JSON kopyala: scp google-play-service-account.json node5:/var/www/teqlif.com/backend/" \
        "chmod 600 /var/www/teqlif.com/backend/{firebase,google-play}-service-account.json" \
        "systemctl start teqlif-staging teqlif-worker-staging teqlif-ai-proxy"
}

ufw_node5() {
    log_step "UFW (node5 — Staging + AI Secondary)"
    ufw default deny incoming
    ufw default allow outgoing
    ufw allow 22/tcp
    # WireGuard: node5'te Zap-Hosting 51820'i engelliyor; 443/UDP kullanılır
    ufw allow 443/udp
    # Staging HTTP(S) — Cloudflare proxied üzerinden gelir
    ufw allow 80/tcp
    ufw allow 443/tcp
    # LiveKit TURN staging (live-staging.teqlif.com, DNS only)
    ufw allow 5349/tcp
    ufw allow 3478/udp
    ufw allow 55000:60000/udp
    # AI Proxy sadece WG mesh'ten
    ufw allow in on wg0 from 10.10.0.0/24 to any port 8001 proto tcp
    # Prometheus scrape: FastAPI staging /metrics — nginx metrics-proxy-staging.conf (10.10.0.5:9182)
    # uvicorn artık 127.0.0.1:8000, WG'ye doğrudan açık değil (PROD parity)
    ufw allow in on wg0 to 10.10.0.5 port 9182 proto tcp
    ufw_enable
}

install_postgresql_staging() {
    log_step "PostgreSQL ${PG_VERSION} + pgvector (staging)"
    apt-get install -y -qq \
        "postgresql-${PG_VERSION}" \
        "postgresql-client-${PG_VERSION}" \
        "postgresql-${PG_VERSION}-pgvector"
    log_ok "PostgreSQL ${PG_VERSION} + pgvector kuruldu"
}

install_redis_staging() {
    log_step "Redis (staging — tek instance :6379)"
    apt-get install -y -qq redis-server
    # Config node1 mimarisiyle uyumlu: /project/teqlif/config/redis/
    # (apply_secrets /etc/redis'e erişemez; /etc/redis 2750 redis:redis — Bulgu 1)
    mkdir -p /project/teqlif/config/redis /project/teqlif/data/redis
    cat > /project/teqlif/config/redis/redis-staging.conf <<'EOF'
bind 127.0.0.1
port 6379
requirepass <staging_redis_pass>
daemonize no
loglevel notice
logfile /project/teqlif/logs/redis-staging.log
dir /project/teqlif/data/redis
dbfilename dump-staging.rdb
save 900 1
maxmemory 512mb
maxmemory-policy allkeys-lru
EOF
    chown -R tucibeyin:tucibeyin /project/teqlif/config/redis /project/teqlif/data/redis
    chmod 600 /project/teqlif/config/redis/redis-staging.conf
    systemctl disable --now redis-server 2>/dev/null || true
    cat > /etc/systemd/system/teqlif-redis-staging.service <<'EOF'
[Unit]
Description=teqlif Redis Staging
After=network.target
[Service]
Type=simple
User=tucibeyin
ExecStart=/usr/bin/redis-server /project/teqlif/config/redis/redis-staging.conf
Restart=always
RestartSec=3
LimitNOFILE=65535
[Install]
WantedBy=multi-user.target
EOF
    systemctl daemon-reload
    systemctl enable teqlif-redis-staging
    log_ok "teqlif-redis-staging enable edildi"
}

install_minio_staging() {
    log_step "MinIO (staging, port 9100)"
    local base="https://github.com/minio/minio/releases/download/${MINIO_RELEASE}"
    curl -fsSL "${base}/minio.linux-amd64.${MINIO_RELEASE}" -o /usr/local/bin/minio
    chmod +x /usr/local/bin/minio
    local mc_rel="RELEASE.2025-08-13T08-35-41Z"
    curl -fsSL "https://github.com/minio/mc/releases/download/${mc_rel}/mc.linux-amd64.${mc_rel}" -o /usr/local/bin/mc
    chmod +x /usr/local/bin/mc
    mkdir -p /project/teqlif/data/minio/data
    chown -R tucibeyin:tucibeyin /project/teqlif/data/minio
    cat > /project/teqlif/config/.env.minio-staging <<'ENVEOF'
MINIO_ROOT_USER=<minio_staging_root_user>
MINIO_ROOT_PASSWORD=<minio_staging_root_password>
ENVEOF
    chmod 600 /project/teqlif/config/.env.minio-staging
    cat > /etc/systemd/system/teqlif-minio-staging.service <<'EOF'
[Unit]
Description=teqlif MinIO Staging
After=network.target
[Service]
Type=simple
User=tucibeyin
EnvironmentFile=/project/teqlif/config/.env.minio-staging
ExecStart=/usr/local/bin/minio server /project/teqlif/data/minio/data --address 127.0.0.1:9100 --console-address 127.0.0.1:9101 --json
Restart=always
RestartSec=5
LimitNOFILE=65535
[Install]
WantedBy=multi-user.target
EOF
    systemctl daemon-reload
    systemctl enable teqlif-minio-staging
    log_ok "teqlif-minio-staging enable edildi"
}

install_livekit_staging() {
    log_step "LiveKit (staging, port 7890)"
    curl -fsSL "https://github.com/livekit/livekit/releases/download/${LIVEKIT_VER}/livekit_${LIVEKIT_VER#v}_linux_amd64.tar.gz" \
        | tar xz -C /tmp/
    mv /tmp/livekit-server /usr/local/bin/livekit-server
    chmod +x /usr/local/bin/livekit-server
    mkdir -p /project/teqlif/config /project/teqlif/logs/livekit
    chown tucibeyin:tucibeyin /project/teqlif/logs/livekit
    # Repo'daki canonical config kullan (TURN bloğu dahil)
    cp "${NODE_DIR}/resources/livekit/livekit-staging.yaml" /project/teqlif/config/livekit-staging.yaml
    chown tucibeyin:tucibeyin /project/teqlif/config/livekit-staging.yaml
    # Certbot renewal hook — TURN cert'ini LiveKit dizinine kopyalar
    setup_certbot_hook "${NODE_DIR}"
    cat > /etc/systemd/system/teqlif-livekit-staging.service <<'EOF'
[Unit]
Description=teqlif LiveKit Staging
After=network.target
[Service]
Type=simple
User=tucibeyin
ExecStart=/usr/local/bin/livekit-server --config /project/teqlif/config/livekit-staging.yaml
Restart=always
RestartSec=5
LimitNOFILE=65535
[Install]
WantedBy=multi-user.target
EOF
    systemctl daemon-reload
    systemctl enable teqlif-livekit-staging
    log_ok "teqlif-livekit-staging enable edildi"
}

setup_certbot_hook() {
    local node_dir="${1}"
    log_step "Certbot renewal hook (LiveKit cert sync)"
    local hook_dir="/etc/letsencrypt/renewal-hooks/deploy"
    mkdir -p "${hook_dir}"
    cp "${node_dir}/resources/certbot/renewal-hooks/deploy/copy-livekit-certs.sh" \
        "${hook_dir}/copy-livekit-certs.sh"
    chmod 755 "${hook_dir}/copy-livekit-certs.sh"
    log_ok "Certbot hook kuruldu: ${hook_dir}/copy-livekit-certs.sh"
}

setup_staging_services() {
    local node_dir="${1}"
    log_step "Staging uygulama servisleri"
    for svc in teqlif-staging.service teqlif-worker-staging.service teqlif-worker-critical-staging.service teqlif-worker-video-staging.service; do
        cp "${node_dir}/systemd/${svc}" /etc/systemd/system/
    done
    systemctl daemon-reload
    systemctl enable teqlif-staging teqlif-worker-staging teqlif-worker-critical-staging teqlif-worker-video-staging
    log_ok "Staging servisleri enable edildi"
}

setup_ai_proxy_service() {
    local node_dir="${1}"
    log_step "AI Proxy Secondary servis"
    cp "${node_dir}/systemd/teqlif-ai-proxy.service" /etc/systemd/system/
    systemctl daemon-reload
    systemctl enable teqlif-ai-proxy
    log_ok "teqlif-ai-proxy enable edildi"
}

install_nginx_staging() {
    log_step "nginx (staging ingress)"
    apt-get install -y -qq nginx

    # nginx.conf — repo'daki canonical dosyayı kullan (ADR-16 uyumlu, hardcoded heredoc değil)
    cp "${NODE_DIR}/resources/nginx/nginx.conf" /etc/nginx/nginx.conf

    # Cloudflare IP restore + mTLS dosyaları
    cp "${NODE_DIR}/resources/nginx/cloudflare-real-ip.conf"       /etc/nginx/cloudflare-real-ip.conf
    cp "${NODE_DIR}/resources/nginx/cloudflare-origin-pull.conf"   /etc/nginx/cloudflare-origin-pull.conf

    # ADR-16: conf.d/<proje>/ subdirectory yapısı
    # 00-shared — global blocklist ve default-reject (bootstrap kurar, teqlif-restart dokunmaz)
    mkdir -p /etc/nginx/conf.d/00-shared
    cp "${NODE_DIR}/resources/nginx/conf.d/00-shared/"*.conf /etc/nginx/conf.d/00-shared/

    # Proje conf'ları
    for _src_dir in "${NODE_DIR}/resources/nginx/conf.d"/*/; do
        [ -d "${_src_dir}" ] || continue
        _project=$(basename "${_src_dir}")
        [[ "${_project}" == 00-* ]] && continue   # 00-shared zaten yukarıda kopyalandı
        mkdir -p "/etc/nginx/conf.d/${_project}"
        cp "${_src_dir}"*.conf "/etc/nginx/conf.d/${_project}/" 2>/dev/null || true
    done

    mkdir -p /etc/ssl/teqlif
    touch /etc/ssl/teqlif/cf-origin.crt /etc/ssl/teqlif/cf-origin.key
    chmod 600 /etc/ssl/teqlif/cf-origin.key
    nginx -t 2>/dev/null || log_warn "nginx config test başarısız (SSL cert eksik, devam ediliyor)"
    systemctl enable nginx
    log_ok "nginx (staging) enable edildi"
}

install_certbot() {
    apt-get install -y -qq certbot python3-certbot-nginx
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
ExecStart=/usr/local/bin/node_exporter --web.listen-address=10.10.0.5:9100
Restart=always
[Install]
WantedBy=multi-user.target
EOF
    systemctl daemon-reload
    systemctl enable --now node_exporter
    log_ok "node_exporter aktif (10.10.0.5:9100)"
}

main "$@"
