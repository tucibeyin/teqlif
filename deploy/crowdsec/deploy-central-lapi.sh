#!/bin/bash
# deploy-central-lapi.sh — teqlif CrowdSec Merkezi LAPI Kurulumu
#
# ADR §70: nodeMonitor (10.10.0.99) merkezi LAPI; node1/node3/node4/node5/node6 agent.
# Dev makineden çalıştırılır. SSH erişimi: ssh node1, ssh node3, ...
#
# Kullanım:
#   SECRETS_FILE=/path/to/secrets.env bash deploy-central-lapi.sh
#   SECRETS_FILE=/path/to/secrets.env bash deploy-central-lapi.sh --verify
#
# --verify: Sadece mevcut durumu kontrol eder, değişiklik yapmaz.

set -euo pipefail

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
BLUE='\033[0;34m'; CYAN='\033[0;36m'; BOLD='\033[1m'; NC='\033[0m'
log_info() { echo -e "${CYAN}[INFO]${NC} $*"; }
log_ok()   { echo -e "${GREEN}[ OK ]${NC} $*"; }
log_warn() { echo -e "${YELLOW}[WARN]${NC} $*"; }
log_err()  { echo -e "${RED}[ERR ]${NC} $*" >&2; }
log_step() { echo -e "\n${BOLD}${BLUE}──── $* ────${NC}"; }

VERIFY_ONLY=0
[ "${1:-}" = "--verify" ] && VERIFY_ONLY=1

LAPI_HOST="nodeMonitor"
LAPI_WG_IP="10.10.0.99"
LAPI_PORT="8080"
LAPI_URL="http://${LAPI_WG_IP}:${LAPI_PORT}"
REPO_DIR="/var/www/teqlif.com"
CS_DIR="${REPO_DIR}/deploy/crowdsec"

# Production agent node'ları (node5 staging ayrı)
AGENT_NODES=("node1" "node3" "node4" "node6")
# LiveKit parser kuracak node'lar (teqlif-livekit.service çalışanlar)
LIVEKIT_NODES=("node3" "node4")

# ── Secrets ──────────────────────────────────────────────────────────────────
load_secrets() {
    local secrets_file="${SECRETS_FILE:-}"
    if [ -z "${secrets_file}" ]; then
        log_err "SECRETS_FILE env değişkeni gerekli"
        log_err "Kullanım: SECRETS_FILE=/path/to/secrets.env bash $0"
        exit 1
    fi
    [ -f "${secrets_file}" ] || { log_err "Secrets dosyası bulunamadı: ${secrets_file}"; exit 1; }
    # Sadece crowdsec_lapi_secret'ı yükle
    CROWDSEC_LAPI_SECRET="$(grep '^crowdsec_lapi_secret=' "${secrets_file}" | cut -d= -f2- | tr -d '"'"'"' ')"
    if [ -z "${CROWDSEC_LAPI_SECRET}" ]; then
        log_err "secrets.env içinde 'crowdsec_lapi_secret=' bulunamadı"
        log_err "Ekle: crowdsec_lapi_secret=$(openssl rand -hex 24)"
        exit 1
    fi
    log_ok "Secrets yüklendi"
}

# Her node için deterministik makine parolası: sha256(node_name + master_secret) ilk 32 karakter
machine_password() {
    local node_name="${1}"
    echo -n "${node_name}${CROWDSEC_LAPI_SECRET}" | sha256sum | awk '{print $1}' | head -c 32
}

# ── SSH yardımcıları ──────────────────────────────────────────────────────────
rsh() { ssh -o StrictHostKeyChecking=no -o ConnectTimeout=10 "${1}" "${2}"; }
rsh_sudo() { ssh -o StrictHostKeyChecking=no -o ConnectTimeout=10 "${1}" "sudo bash -s" <<< "${2}"; }

# ── Git pull ──────────────────────────────────────────────────────────────────
git_pull_all() {
    log_step "Git pull — tüm node'lar"
    for node in "${LAPI_HOST}" "${AGENT_NODES[@]}"; do
        log_info "git pull ${node}..."
        rsh "${node}" "cd ${REPO_DIR} && git pull --ff-only 2>&1 | tail -1" || log_warn "${node}: git pull başarısız (devam ediliyor)"
    done
    log_ok "Git pull tamamlandı"
}

# ── 1. nodeMonitor — Merkezi LAPI Kurulumu ───────────────────────────────────
setup_lapi() {
    log_step "nodeMonitor — Merkezi LAPI kurulumu"

    rsh_sudo "${LAPI_HOST}" "
set -euo pipefail

# CrowdSec kurulu değilse kur
if ! command -v cscli &>/dev/null; then
    install -d /etc/apt/keyrings
    rm -f /etc/apt/keyrings/crowdsec.gpg
    curl -fsSL https://packagecloud.io/crowdsec/crowdsec/gpgkey \
        | gpg --batch --yes --no-tty --dearmor -o /etc/apt/keyrings/crowdsec.gpg
    codename=\$(. /etc/os-release; echo \"\${VERSION_CODENAME}\")
    if ! curl -fsSI \"https://packagecloud.io/crowdsec/crowdsec/debian/dists/\${codename}/Release\" &>/dev/null; then
        codename=bookworm
    fi
    echo \"deb [signed-by=/etc/apt/keyrings/crowdsec.gpg] https://packagecloud.io/crowdsec/crowdsec/debian/ \${codename} main\" \
        > /etc/apt/sources.list.d/crowdsec.list
    apt-get update -qq
    apt-get install -y -qq crowdsec
    echo '[INSTALLED] CrowdSec kuruldu'
else
    echo '[SKIP] CrowdSec zaten kurulu'
fi

# Hub güncelle
cscli hub upgrade 2>/dev/null || true
echo '[OK] Hub güncellendi'

# LAPI'yi WireGuard IP'sinden dinlet (config.yaml .local override)
cat > /etc/crowdsec/config.yaml.local <<'YAML'
api:
  server:
    listen_uri: ${LAPI_WG_IP}:${LAPI_PORT}
YAML
echo '[OK] listen_uri ayarlandı: ${LAPI_WG_IP}:${LAPI_PORT}'

# nftables: 8080'i WireGuard subnet'ten izin ver (internet'ten engelli)
if ! nft list ruleset 2>/dev/null | grep -q 'crowdsec-lapi'; then
    nft add rule inet filter input ip saddr 10.10.0.0/24 tcp dport ${LAPI_PORT} accept comment 'crowdsec-lapi'
    # Kalıcılık için nftables kurallarını kaydet
    nft list ruleset > /etc/nftables.conf 2>/dev/null || true
    echo '[OK] nftables kuralı eklendi'
else
    echo '[SKIP] nftables kuralı zaten mevcut'
fi

# crowdsec'i başlat ve CAPI'ye kaydet
systemctl enable --now crowdsec 2>/dev/null || systemctl restart crowdsec
sleep 2

# CAPI kaydı (zaten kayıtlıysa atla)
if ! cscli capi status 2>/dev/null | grep -q 'successfully'; then
    cscli capi register 2>/dev/null || true
    systemctl restart crowdsec
    sleep 2
    echo '[OK] CAPI kaydı yapıldı'
else
    echo '[SKIP] CAPI zaten kayıtlı'
fi

echo '[DONE] nodeMonitor LAPI hazır'
"
    log_ok "nodeMonitor LAPI kurulumu tamamlandı"
}

# ── 2. Her agent node için makine + bouncer kaydı ────────────────────────────
register_agents() {
    log_step "Agent makineleri + bouncer kayıtları (nodeMonitor'de)"

    for node in "${AGENT_NODES[@]}"; do
        local pass
        pass="$(machine_password "${node}")"

        rsh_sudo "${LAPI_HOST}" "
set -euo pipefail
# Makine kaydı (zaten varsa sil ve yeniden ekle — idempotent)
cscli machines delete '${node}' 2>/dev/null || true
cscli machines add '${node}' --password '${pass}' --url '${LAPI_URL}' 2>/dev/null
echo '[OK] machine: ${node}'

# Bouncer kaydı
cscli bouncers delete '${node}-fw' 2>/dev/null || true
"
        # Bouncer key'i yakala
        BOUNCER_KEY=$(rsh_sudo "${LAPI_HOST}" "cscli bouncers add '${node}-fw' -o raw 2>/dev/null | tail -1")
        # Boş veya hatalı key kontrolü
        if [ -z "${BOUNCER_KEY}" ] || [ ${#BOUNCER_KEY} -lt 20 ]; then
            log_err "${node}: bouncer key alınamadı"
            continue
        fi

        log_info "${node}: makine ve bouncer kaydı OK — agent konfigüre ediliyor..."
        configure_agent "${node}" "${pass}" "${BOUNCER_KEY}"
    done
}

# ── 3. Agent node'u konfigüre et ─────────────────────────────────────────────
configure_agent() {
    local node="${1}"
    local machine_pass="${2}"
    local bouncer_key="${3}"

    rsh_sudo "${node}" "
set -euo pipefail

# CrowdSec kurulu değilse kur
if ! command -v cscli &>/dev/null; then
    install -d /etc/apt/keyrings
    rm -f /etc/apt/keyrings/crowdsec.gpg
    curl -fsSL https://packagecloud.io/crowdsec/crowdsec/gpgkey \
        | gpg --batch --yes --no-tty --dearmor -o /etc/apt/keyrings/crowdsec.gpg
    codename=\$(. /etc/os-release; echo \"\${VERSION_CODENAME}\")
    if ! curl -fsSI \"https://packagecloud.io/crowdsec/crowdsec/debian/dists/\${codename}/Release\" &>/dev/null; then
        codename=bookworm
    fi
    echo \"deb [signed-by=/etc/apt/keyrings/crowdsec.gpg] https://packagecloud.io/crowdsec/crowdsec/debian/ \${codename} main\" \
        > /etc/apt/sources.list.d/crowdsec.list
    apt-get update -qq
    apt-get install -y -qq crowdsec crowdsec-firewall-bouncer
    echo '[INSTALLED] CrowdSec + bouncer kuruldu'
fi

# Hub güncelle
cscli hub upgrade 2>/dev/null || true

# 1) Agent → merkezi LAPI credentials
cat > /etc/crowdsec/local_api_credentials.yaml <<'CREDS'
url: ${LAPI_URL}
login: ${node}
password: ${machine_pass}
CREDS
chmod 600 /etc/crowdsec/local_api_credentials.yaml
echo '[OK] local_api_credentials.yaml güncellendi → ${LAPI_URL}'

# 2) Lokal LAPI devre dışı (agent-only mod)
cat > /etc/crowdsec/config.yaml.local <<'YAML'
api:
  server:
    listen_uri: ''
YAML
echo '[OK] Lokal LAPI devre dışı (agent-only)'

# 3) Bouncer → merkezi LAPI
cat > /etc/crowdsec/bouncers/crowdsec-firewall-bouncer.yaml.local <<'BCFG'
api_url: ${LAPI_URL}/
api_key: ${bouncer_key}
BCFG
chmod 600 /etc/crowdsec/bouncers/crowdsec-firewall-bouncer.yaml.local
echo '[OK] Bouncer → ${LAPI_URL}'

# 4) Hub koleksiyonları (kurulu değilse kur)
cscli collections install \
    crowdsecurity/linux \
    crowdsecurity/sshd \
    crowdsecurity/nginx \
    crowdsecurity/base-http-scenarios \
    crowdsecurity/http-cve \
    2>/dev/null || true

# 5) Restart
systemctl enable crowdsec crowdsec-firewall-bouncer 2>/dev/null || true
systemctl restart crowdsec
sleep 2
systemctl restart crowdsec-firewall-bouncer
echo '[DONE] ${node} agent + bouncer merkezi LAPI kullanıyor'
"
    log_ok "${node}: agent konfigürasyonu tamamlandı"
}

# ── 4. LiveKit parser/scenario/acquis kurulumu ────────────────────────────────
install_livekit_parser() {
    log_step "LiveKit TURN parser/scenario — node3 + node4"

    for node in "${LIVEKIT_NODES[@]}"; do
        rsh_sudo "${node}" "
set -euo pipefail
REPO='${REPO_DIR}'
CS_SRC='\${REPO}/deploy/crowdsec/livekit'

# Acquisition drop-in
mkdir -p /etc/crowdsec/acquis.d
cp '\${CS_SRC}/acquis.d/livekit-turn.yaml' /etc/crowdsec/acquis.d/livekit-turn.yaml

# Parser
mkdir -p /etc/crowdsec/parsers/s01-parse
cp '\${CS_SRC}/parsers/s01-parse/livekit-turn-logs.yaml' \
    /etc/crowdsec/parsers/s01-parse/livekit-turn-logs.yaml

# Scenario
mkdir -p /etc/crowdsec/scenarios
cp '\${CS_SRC}/scenarios/livekit-turn-scan.yaml' \
    /etc/crowdsec/scenarios/livekit-turn-scan.yaml

# crowdsec'i reload (config yeniden yükle — servis yeniden başlamaz)
systemctl reload crowdsec 2>/dev/null || systemctl restart crowdsec
echo '[DONE] ${node} LiveKit parser/scenario aktif'
"
        log_ok "${node}: LiveKit TURN parser kuruldu"
    done
}

# ── 5. Doğrulama ──────────────────────────────────────────────────────────────
verify() {
    log_step "Doğrulama"

    log_info "nodeMonitor — kayıtlı makineler:"
    rsh_sudo "${LAPI_HOST}" "cscli machines list 2>/dev/null" || true

    log_info "nodeMonitor — bouncerlar:"
    rsh_sudo "${LAPI_HOST}" "cscli bouncers list 2>/dev/null" || true

    log_info "nodeMonitor — kararlar:"
    rsh_sudo "${LAPI_HOST}" "cscli decisions list 2>/dev/null | head -10" || true

    log_info "node3 — CrowdSec durumu:"
    rsh "node3" "sudo systemctl is-active crowdsec crowdsec-firewall-bouncer 2>/dev/null | tr '\n' ' '" || true

    log_info "Yayılma testi — 1.2.3.4'ü 2 dk banla:"
    rsh_sudo "${LAPI_HOST}" "cscli decisions add --ip 1.2.3.4 --duration 2m --reason 'deploy-test' 2>/dev/null" || true
    sleep 2

    for node in "${AGENT_NODES[@]}"; do
        local result
        result=$(rsh_sudo "${node}" "cscli decisions list 2>/dev/null | grep '1.2.3.4' || echo 'YOK'" 2>/dev/null || echo "SSH HATASI")
        if echo "${result}" | grep -q "1.2.3.4"; then
            log_ok "${node}: ban yayıldı ✓"
        else
            log_warn "${node}: ban görünmüyor — ${result}"
        fi
    done

    log_info "Test ban kaldırılıyor..."
    rsh_sudo "${LAPI_HOST}" "cscli decisions delete --ip 1.2.3.4 2>/dev/null" || true
    log_ok "Doğrulama tamamlandı"
}

# ── Ana akış ──────────────────────────────────────────────────────────────────
main() {
    echo -e "${BOLD}${CYAN}teqlif — CrowdSec Merkezi LAPI Deploy (ADR §70)${NC}"
    echo -e "  LAPI: ${LAPI_URL} (nodeMonitor)"
    echo -e "  Agent node'lar: ${AGENT_NODES[*]}"
    echo -e "  LiveKit node'lar: ${LIVEKIT_NODES[*]}"
    echo ""

    if [ "${VERIFY_ONLY}" -eq 1 ]; then
        log_warn "VERIFY modu — değişiklik yapılmıyor"
        verify
        return
    fi

    load_secrets
    git_pull_all
    setup_lapi
    register_agents
    install_livekit_parser
    verify

    echo -e "\n${BOLD}${GREEN}Deploy tamamlandı.${NC}"
    echo "  Cloudflare sync: node1'deki crowdsec-cf-sync merkezi LAPI'dan besleniyor"
    echo "  Yeni node eklemek için: AGENT_NODES dizisine ekle ve tekrar çalıştır"
}

main "$@"
