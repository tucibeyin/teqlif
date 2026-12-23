#!/bin/bash
# bootstrap_nodeData.sh — teqlif V2.1 Data+Analytics (OVH Gravelines FR, 10.10.0.10)
# Bare metal NVMe RAID-0 | ClickHouse + ARQ Worker + teqlif-tracking + ML models
#
# Kullanım:
#   SSH_PUBKEY="ssh-ed25519 AAAA..." \
#   SECRETS_FILE=/path/to/secrets.env \
#   sudo -E bash deploy/scale/V2.1/scripts/bootstrap_nodeData.sh
#
# Donanım: Xeon D-2123IT 4c/8t, 31GB DDR4 ECC, 2x512GB NVMe RAID-0 (md3=928GB)

set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/_common.sh"

NODE_ID="nodeData"
WG_IP="10.10.0.10"
REPO_DIR="${REPO_DIR:-/var/www/teqlif.com}"
NODE_DIR="${REPO_DIR}/deploy/scale/V2.1/${NODE_ID}"
SECRETS_FILE="${SECRETS_FILE:-}"

main() {
    check_root
    check_debian
    echo -e "${BOLD}${CYAN}teqlif V2.1 — ${NODE_ID} bootstrap (${WG_IP}) [DATA+ANALYTICS]${NC}"

    install_base_packages
    setup_user "${SSH_PUBKEY:-}"
    setup_teqlif_directories_nodedata
    setup_ntp
    setup_autoupdates
    setup_limits_nodedata
    setup_swap 8
    setup_noatime
    setup_logrotate
    setup_journald
    setup_auditd
    setup_thp_disable
    setup_crowdsec_nodedata
    # Repo önce klonlanmalı — aşağıdaki adımlar NODE_DIR içindeki dosyalara ihtiyaç duyar
    setup_github_deploy_key
    clone_repo         "${REPO_DIR}"
    setup_node_conf    "${NODE_DIR}"
    setup_wg_keygen
    setup_wg_config    "${NODE_DIR}"
    setup_wg_sudoers
    setup_sysctl       "${NODE_DIR}"
    setup_apt_timing_nodedata
    setup_cpu_governor
    ufw_nodedata
    install_clickhouse_nodedata
    setup_clickhouse   "${NODE_DIR}"
    setup_venv         "${REPO_DIR}"
    setup_env_template \
        "${NODE_DIR}/resources/.env.production.template" \
        "/project/teqlif/config/.env.production"
    setup_env_template \
        "${NODE_DIR}/resources/.env.production.template" \
        "/project/teqlif/config/.env.backup"   # backup env — apply_secrets dolduracak
    setup_nodedata_services "${NODE_DIR}"
    install_nginx_nodedata
    install_certbot
    install_promtail
    setup_promtail     "${NODE_DIR}" "${NODE_ID}"
    install_node_exporter "10.10.0.10"
    setup_exporters_nodedata "${NODE_DIR}"
    setup_teqlif_agent "${NODE_DIR}"
    setup_rsync_key_for_node2

    if [ -n "${SECRETS_FILE:-}" ]; then
        apply_secrets "${SECRETS_FILE}" \
            /project/teqlif/config \
            /etc/wireguard \
            /etc/clickhouse-server
    fi

    print_summary "${NODE_ID}" "${WG_IP}" \
        "wg_mesh_apply.sh çalıştır" \
        "wg-quick up wg0 && systemctl enable wg-quick@wg0" \
        "Diğer node'larda nodeData peer ekle (planning §7.4 — wg_mesh_apply.sh)" \
        "ClickHouse başlat: systemctl start clickhouse-server" \
        "CH v26 kullanıcıları SQL ile oluştur (planning §7.6 Adım 2):" \
        "  clickhouse-client -h 127.0.0.1 --user default --password '<nodedata_ch_default_password>'" \
        "  CREATE DATABASE teqlif_prod_analytics; CREATE USER teqlif ..." \
        "~/.clickhouse-client/config.xml oluştur (default yerine teqlif user kullanmak için):" \
        "  mkdir -p ~/.clickhouse-client && cat > ~/.clickhouse-client/config.xml" \
        "  <config><user>teqlif</user><password>PASS</password><host>127.0.0.1</host></config>" \
        "Veri migration: node2'den CH dump al → nodeData'ya restore (planning §Faz 2)" \
        "certbot --nginx -d tracking.teqlif.com (LE cert)" \
        "node2'de nodeData SSH pubkey'i ekle (rsync backup için):" \
        "  cat /home/tucibeyin/.ssh/id_ed25519_node2_rsync.pub → node2 authorized_keys" \
        "node1 .env.production'da CLICKHOUSE_HOST=10.10.0.10 güncelle" \
        "node1'de teqlif-restart çalıştır (config yenile)" \
        "nodeMonitor Prometheus reload: systemctl reload prometheus" \
        "node2'de teqlif-clickhouse-backup.timer disable: teqlif-restart otomatik yapar"
}

setup_teqlif_directories_nodedata() {
    log_step "nodeData dizin yapısı"
    # Ortak dizinler
    mkdir -p /var/www/teqlif.com
    mkdir -p /project/teqlif/config
    mkdir -p /project/teqlif/logs/{tracking,worker,clickhouse_backup}
    mkdir -p /project/teqlif/tmp
    chmod 700 /project/teqlif/config
    chmod 755 /project/teqlif/logs

    # ML + data dizinleri (NVMe RAID-0 üzerinde)
    mkdir -p /project/teqlif/data/models/{bpr,kmeans,churn,als}
    mkdir -p /project/teqlif/data/cache

    # ClickHouse backup dizini — CH (clickhouse OS user) yazmalı; tucibeyin cleanup yapabilmeli
    mkdir -p /project/teqlif/backups/clickhouse
    chown clickhouse:tucibeyin /project/teqlif/backups/clickhouse 2>/dev/null || \
        chown tucibeyin:tucibeyin /project/teqlif/backups/clickhouse   # CH henüz kurulmadıysa
    chmod 2775 /project/teqlif/backups/clickhouse   # setgid: yeni dosyalar tucibeyin grubunu alır

    # FAISS index dizini
    mkdir -p /var/www/teqlif.com/faiss

    chown -R tucibeyin:tucibeyin \
        /var/www/teqlif.com \
        /project/teqlif/config \
        /project/teqlif/data \
        /project/teqlif/logs \
        /project/teqlif/backups \
        /project/teqlif/tmp
    log_ok "nodeData dizinleri hazır"
}

setup_limits_nodedata() {
    log_step "LimitNOFILE (nodeData: 1048576 — CH + tracking)"
    cat > /etc/security/limits.d/teqlif.conf <<'EOF'
tucibeyin soft nofile 1048576
tucibeyin hard nofile 1048576
root      soft nofile 1048576
root      hard nofile 1048576
EOF
    for conf in /etc/systemd/system.conf /etc/systemd/user.conf; do
        sed -i 's/^#*DefaultLimitNOFILE=.*/DefaultLimitNOFILE=1048576/' "${conf}"
        grep -q "^DefaultLimitNOFILE" "${conf}" \
            || echo "DefaultLimitNOFILE=1048576" >> "${conf}"
    done
    systemctl daemon-reload
    log_ok "LimitNOFILE=1048576"
}

setup_noatime() {
    log_step "noatime (NVMe RAID-0 — write amplification azalt)"
    # md3 ve kök için noatime/nodiratime — CH + ML workload I/O azaltır
    local fstab=/etc/fstab
    if grep -q "relatime\|noatime" "${fstab}"; then
        sed -i 's/\brelatime\b/noatime,nodiratime/g' "${fstab}"
        log_info "/etc/fstab: relatime → noatime,nodiratime"
    elif grep -q "ext4\|xfs\|btrfs" "${fstab}"; then
        sed -i 's/\(ext4\|xfs\|btrfs\)\(\s\+\)defaults/\1\2defaults,noatime,nodiratime/g' "${fstab}"
        log_ok "/etc/fstab: noatime,nodiratime eklendi"
    else
        log_warn "fstab satır formatı tanınamadı — noatime manuel eklenmeli"
    fi
    mount -o remount,noatime / 2>/dev/null || true
    log_ok "noatime aktif"
}

setup_cpu_governor() {
    log_step "CPU governor: performance (Xeon D-2123IT turbo için)"
    # cpufrequtils yoksa apt ile kur
    apt-get install -y -qq cpufrequtils 2>/dev/null || true
    # Anlık uygula
    for f in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do
        echo performance > "${f}" 2>/dev/null || true
    done
    # systemd servis dosyasını kopyala (kalıcı)
    cp "${NODE_DIR}/systemd/cpu-performance-governor.service" \
        /etc/systemd/system/cpu-performance-governor.service
    systemctl daemon-reload
    systemctl enable --now cpu-performance-governor
    log_ok "CPU governor=performance (kalıcı)"
}

setup_crowdsec_nodedata() {
    log_step "CrowdSec (nodeData — linux + sshd collections)"
    if ! command -v cscli &>/dev/null; then
        install -d /etc/apt/keyrings
        rm -f /etc/apt/keyrings/crowdsec.gpg
        curl -fsSL https://packagecloud.io/crowdsec/crowdsec/gpgkey \
            | gpg --batch --yes --no-tty --dearmor -o /etc/apt/keyrings/crowdsec.gpg
        # Debian 13 (trixie) için packagecloud'da henüz repo yok; bookworm fallback
        local codename
        codename="$(. /etc/os-release; echo "${VERSION_CODENAME}")"
        if ! curl -fsSI \
            "https://packagecloud.io/crowdsec/crowdsec/debian/dists/${codename}/Release" \
            &>/dev/null; then
            log_warn "${codename} CrowdSec repo yok — bookworm fallback kullanılıyor"
            codename="bookworm"
        fi
        echo "deb [signed-by=/etc/apt/keyrings/crowdsec.gpg] \
https://packagecloud.io/crowdsec/crowdsec/debian/ ${codename} main" \
            > /etc/apt/sources.list.d/crowdsec.list
        apt-get update -qq
        apt-get install -y -qq crowdsec crowdsec-firewall-bouncer-iptables
    else
        log_info "CrowdSec zaten kurulu"
    fi
    # Sadece linux + sshd — canlı trafik node'ları gibi değil
    cscli collections install \
        crowdsecurity/linux \
        crowdsecurity/sshd \
        2>/dev/null || true
    systemctl enable --now crowdsec crowdsec-firewall-bouncer
    log_ok "CrowdSec + firewall-bouncer (linux+sshd) aktif"
}

setup_apt_timing_nodedata() {
    log_step "apt-daily-upgrade timer (Pazar 03:00 UTC — CH+ML batch saati dışı)"
    mkdir -p /etc/systemd/system/apt-daily-upgrade.timer.d
    cp "${NODE_DIR}/systemd-overrides/apt-daily-upgrade.timer.d/teqlif-timing.conf" \
        /etc/systemd/system/apt-daily-upgrade.timer.d/teqlif-timing.conf
    systemctl daemon-reload
    systemctl restart apt-daily-upgrade.timer 2>/dev/null || true
    log_ok "apt-daily-upgrade → Pazar 03:00 UTC (±600s)"
}

ufw_nodedata() {
    log_step "UFW (nodeData)"
    ufw default deny incoming
    ufw default allow outgoing
    ufw allow 22/tcp                        # SSH
    ufw allow 51820/udp                     # WireGuard
    ufw allow 443/tcp                       # tracking.teqlif.com (nginx TLS)
    ufw allow 80/tcp                        # Certbot ACME + HTTP→HTTPS
    ufw allow from 10.10.0.0/24 to any port 8123 proto tcp  # ClickHouse HTTP - WG mesh
    ufw allow from 10.10.0.0/24 to any port 9100 proto tcp  # node_exporter - WG mesh
    ufw allow from 10.10.0.0/24 to any port 9000 proto tcp  # ClickHouse native - WG mesh (backup)
    ufw allow from 10.10.0.0/24 to any port 9363 proto tcp  # ClickHouse Prometheus metrics - WG mesh
    ufw_enable
}

install_clickhouse_nodedata() {
    log_step "ClickHouse (NVMe optimize)"
    apt-get install -y -qq apt-transport-https ca-certificates
    curl -fsSL https://packages.clickhouse.com/rpm/lts/repodata/repomd.xml.key \
        | gpg --batch --no-tty --dearmor | tee /usr/share/keyrings/clickhouse.gpg > /dev/null
    echo "deb [signed-by=/usr/share/keyrings/clickhouse.gpg] https://packages.clickhouse.com/deb stable main" \
        | tee /etc/apt/sources.list.d/clickhouse.list
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
        clickhouse-server clickhouse-client
    log_ok "ClickHouse kuruldu"
}

setup_clickhouse() {
    local node_dir="${1}"
    log_step "ClickHouse config (nodeData — 18GB, NVMe agresif merge)"
    mkdir -p /etc/clickhouse-server/config.d /etc/clickhouse-server/users.d

    cp "${node_dir}/resources/clickhouse/config.d/teqlif.xml" \
        /etc/clickhouse-server/config.d/teqlif.xml
    cp "${node_dir}/resources/clickhouse/config.d/prometheus.xml" \
        /etc/clickhouse-server/config.d/prometheus.xml
    cp "${node_dir}/resources/clickhouse/config.d/system_logs_ttl.xml" \
        /etc/clickhouse-server/config.d/system_logs_ttl.xml
    cp "${node_dir}/resources/clickhouse/users.d/default.xml" \
        /etc/clickhouse-server/users.d/default.xml
    cp "${node_dir}/resources/clickhouse/users.d/teqlif.xml" \
        /etc/clickhouse-server/users.d/teqlif.xml

    chown root:clickhouse /etc/clickhouse-server/config.d/*.xml \
                          /etc/clickhouse-server/users.d/*.xml
    chmod 640 /etc/clickhouse-server/config.d/*.xml \
              /etc/clickhouse-server/users.d/*.xml

    # Backup dizini clickhouse:tucibeyin 2775 — CH bootstrap sonrası düzelt
    if id clickhouse &>/dev/null; then
        chown clickhouse:tucibeyin /project/teqlif/backups/clickhouse
        chmod 2775 /project/teqlif/backups/clickhouse
        log_ok "Backup dizini clickhouse:tucibeyin 2775"
    fi

    systemctl enable clickhouse-server
    log_ok "ClickHouse config kopyalandı (apply_secrets → password_sha256_hex dolduracak)"
}

setup_github_deploy_key() {
    log_step "GitHub deploy key (nodeData — read-only)"
    local key_path="/home/tucibeyin/.ssh/github_nodedata"
    if [ ! -f "${key_path}" ]; then
        sudo -u tucibeyin ssh-keygen -t ed25519 -C "tucibeyin@nodeData" \
            -f "${key_path}" -N ""
        log_ok "Deploy key üretildi: ${key_path}"
    else
        log_info "Deploy key mevcut: ${key_path}"
    fi
    # SSH config
    local ssh_conf="/home/tucibeyin/.ssh/config"
    if ! grep -q "github_nodedata" "${ssh_conf}" 2>/dev/null; then
        cat >> "${ssh_conf}" <<'SSHCONF'
Host github.com
    HostName github.com
    User git
    IdentityFile /home/tucibeyin/.ssh/github_nodedata
    IdentitiesOnly yes
SSHCONF
        chown tucibeyin:tucibeyin "${ssh_conf}"
        chmod 600 "${ssh_conf}"
        log_ok "~/.ssh/config: github_nodedata eklendi"
    fi
    echo ""
    log_warn "MANUEL ADIM — GitHub'da deploy key ekle (read-only):"
    log_warn "  Repo → Settings → Deploy keys → Add key"
    log_warn "  Title: nodeData"
    cat "${key_path}.pub"
    echo ""
    log_warn "Devam etmek için deploy key eklendikten sonra Enter'a bas..."
    read -r
}

setup_nodedata_services() {
    local node_dir="${1}"
    log_step "nodeData systemd servisleri"

    # Servis dosyaları
    for f in \
        teqlif-tracking.service \
        teqlif-worker.service \
        teqlif-agent.service \
        teqlif-clickhouse-backup.service \
        teqlif-clickhouse-backup.timer \
        thp-disable.service; do
        cp "${node_dir}/systemd/${f}" /etc/systemd/system/
    done

    # apt-daily-upgrade override'ı zaten setup_apt_timing_nodedata yaptı
    systemctl daemon-reload

    # Log dizinleri servislerin yazacağı yerlerde var olmalı
    mkdir -p /project/teqlif/logs/tracking
    chown tucibeyin:tucibeyin /project/teqlif/logs/tracking

    # THP servis aktifleştir
    systemctl enable --now thp-disable

    # Backup timer enable — start Faz 2 sonrası manual
    systemctl enable teqlif-clickhouse-backup.timer
    systemctl enable teqlif-tracking.service
    # teqlif-worker: DATABASE_URL boş → PG-free guard aktif, sadece CH lambda task'ları çalışır
    systemctl enable teqlif-worker.service

    log_ok "Servisler enable edildi (teqlif-tracking + teqlif-worker: CH hazır olunca başlatılacak)"
}

install_nginx_nodedata() {
    log_step "nginx (tracking TLS termination)"
    apt-get install -y -qq nginx
    # ADR-16: conf.d/<project>/ subdirectory yapısı
    local conf_root="${NODE_DIR}/resources/nginx/conf.d"
    for src_dir in "${conf_root}"/*/; do
        [ -d "${src_dir}" ] || continue
        local project; project=$(basename "${src_dir}")
        mkdir -p "/etc/nginx/conf.d/${project}"
        cp "${src_dir}"*.conf "/etc/nginx/conf.d/${project}/" 2>/dev/null || true
    done
    # nginx.conf varsa kopyala, yoksa include satırını güncelle
    if [ -f "${NODE_DIR}/resources/nginx/nginx.conf" ]; then
        cp "${NODE_DIR}/resources/nginx/nginx.conf" /etc/nginx/nginx.conf
    else
        sed -i 's|include /etc/nginx/conf\.d/\*\.conf;|include /etc/nginx/conf.d/*/*.conf;|' \
            /etc/nginx/nginx.conf
    fi
    systemctl enable --now nginx
    log_ok "nginx aktif — certbot çalıştırıldıktan sonra SSL aktif olur"
}

install_certbot() {
    log_step "Certbot (Let's Encrypt)"
    apt-get install -y -qq certbot python3-certbot-nginx
    log_ok "Certbot kuruldu"
    log_warn "Manuel adım: certbot --nginx -d tracking.teqlif.com --non-interactive --agree-tos -m tucibeyin@gmail.com"
}

setup_exporters_nodedata() {
    local node_dir="${1}"
    log_step "nodeData exporters (CH prometheus endpoint)"

    # ClickHouse prometheus endpoint
    local prom_xml="${node_dir}/resources/clickhouse/config.d/prometheus.xml"
    local dest_xml="/etc/clickhouse-server/config.d/prometheus.xml"
    # Zaten setup_clickhouse tarafından kopyalandı — idempotent kontrol
    if [ ! -f "${dest_xml}" ]; then
        cp "${prom_xml}" "${dest_xml}"
        chown root:clickhouse "${dest_xml}"
        chmod 640 "${dest_xml}"
        log_ok "ClickHouse prometheus.xml kopyalandı → ${dest_xml}"
    fi
    # node_exporter install_node_exporter tarafından kuruldu (10.10.0.10:9100)
    log_ok "nodeData exporters hazır (CH:9363, node_exporter:9100)"
}

setup_teqlif_agent() {
    local node_dir="${1}"
    log_step "teqlif-agent"
    local agent_src="${REPO_DIR}/deploy/scale/V2.1/teqlif-agent"
    local agent_dst="/opt/teqlif-agent"

    # Kullanıcı
    if ! id teqlif-agent &>/dev/null; then
        useradd --system --no-create-home --shell /usr/sbin/nologin teqlif-agent
        usermod -aG systemd-journal teqlif-agent || true
        log_ok "teqlif-agent OS kullanıcısı oluşturuldu"
    fi

    # Kod kopyala
    mkdir -p "${agent_dst}"
    rsync -a --exclude '__pycache__' --exclude '*.pyc' \
          --exclude 'configs/' --exclude 'setup/' \
          "${agent_src}/" "${agent_dst}/"
    cp "${REPO_DIR}/deploy/scale/V2.1/cluster.yaml" "${agent_dst}/cluster.yaml"
    git -C "${REPO_DIR}" rev-parse HEAD > "${agent_dst}/.git_hash" 2>/dev/null || true
    chown -R teqlif-agent:teqlif-agent "${agent_dst}"

    # Venv
    python3 -m venv "${agent_dst}/venv"
    "${agent_dst}/venv/bin/pip" install --upgrade pip -q
    "${agent_dst}/venv/bin/pip" install -r "${agent_src}/requirements.txt" -q 2>/dev/null || \
        log_warn "teqlif-agent requirements.txt yüklenemedi — sonradan yükle"
    chown -R teqlif-agent:teqlif-agent "${agent_dst}/venv"

    # Config
    mkdir -p /etc/teqlif-agent
    cp "${agent_src}/configs/nodeData.yaml" /etc/teqlif-agent/config.yaml
    chown teqlif-agent:teqlif-agent /etc/teqlif-agent/config.yaml

    # Schedule
    cp "${REPO_DIR}/deploy/scale/V2.1/schedule.yaml" "${agent_dst}/schedule.yaml"
    chown teqlif-agent:teqlif-agent "${agent_dst}/schedule.yaml"

    # State + log dizinleri
    mkdir -p /var/lib/teqlif-agent /var/log/teqlif-agent
    chown teqlif-agent:teqlif-agent /var/lib/teqlif-agent /var/log/teqlif-agent

    # /etc/teqlif-agent/env — apply_secrets <core_redis_pass> placeholder'ını dolduracak
    cp "${node_dir}/resources/teqlif-agent.env.template" /etc/teqlif-agent/env
    chown teqlif-agent:teqlif-agent /etc/teqlif-agent/env
    chmod 600 /etc/teqlif-agent/env

    # Systemd servis
    cp "${node_dir}/systemd/teqlif-agent.service" /etc/systemd/system/
    systemctl daemon-reload
    systemctl enable teqlif-agent
    log_ok "teqlif-agent enable edildi"
}

setup_rsync_key_for_node2() {
    log_step "nodeData → node2 rsync SSH key (CH backup için)"
    local key_path="/home/tucibeyin/.ssh/id_ed25519_node2_rsync"
    if [ ! -f "${key_path}" ]; then
        sudo -u tucibeyin ssh-keygen -t ed25519 -C "nodeData-backup-rsync" \
            -f "${key_path}" -N ""
        log_ok "rsync key üretildi: ${key_path}"
    else
        log_info "rsync key mevcut: ${key_path}"
    fi
    # SSH config alias
    local ssh_conf="/home/tucibeyin/.ssh/config"
    if ! grep -q "node2-wg" "${ssh_conf}" 2>/dev/null; then
        cat >> "${ssh_conf}" <<'SSHCONF'

Host node2-wg
    HostName 10.10.0.2
    User tucibeyin
    IdentityFile /home/tucibeyin/.ssh/id_ed25519_node2_rsync
    IdentitiesOnly yes
    StrictHostKeyChecking accept-new
SSHCONF
        chown tucibeyin:tucibeyin "${ssh_conf}"
        chmod 600 "${ssh_conf}"
    fi
    echo ""
    log_warn "MANUEL ADIM — node2'de bu pubkey'i authorized_keys'e ekle:"
    log_warn "  node2: echo '<pubkey>' >> /home/tucibeyin/.ssh/authorized_keys"
    log_warn "  Kısıtlı erişim (opsiyonel): from=\"10.10.0.10\",restrict,command=\"rsync --server ...\" <pubkey>"
    cat "${key_path}.pub"
    echo ""
}

main "$@"
