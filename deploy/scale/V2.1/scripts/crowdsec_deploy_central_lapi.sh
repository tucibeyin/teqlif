#!/bin/bash
# deploy-central-lapi.sh — teqlif CrowdSec Merkezi LAPI Orkestrasyonu
#
# ADR §70: nodeMonitor merkezi LAPI; node1/node3/node4/node6 agent.
#
# Workflow:
#   Dev makinede: SECRETS_FILE=... bash deploy-central-lapi.sh
#   Adımlar:
#     1. git push + tüm node'larda git pull
#     2. nodeMonitor: tek SSH oturumunda sudo şifresi (LAPI + kayıt)
#     3. Agent node'lar: otomatik (passwordless sudo)
#     4. Doğrulama
#
# Credential stratejisi — tamamı deterministik, output capture yok:
#   machine_pass(node) = sha256(node + secret) | head -c 32
#   bouncer_key(node)  = sha256("bouncer-" + node + secret) | head -c 32
#   cscli bouncers add <name> --key <predetermined_key>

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
CS_DIR="${REPO_DIR}/deploy/scale/V2.1/scripts"

AGENT_NODES=("node1" "node2" "node3" "node4" "node5" "node6" "nodeData" "node101")
LIVEKIT_NODES=("node3" "node4")

# ── Credentials ───────────────────────────────────────────────────────────────
load_secrets() {
    local f="${SECRETS_FILE:?SECRETS_FILE env gerekli}"
    [ -f "${f}" ] || { log_err "Dosya bulunamadı: ${f}"; exit 1; }
    CROWDSEC_LAPI_SECRET="$(grep '^crowdsec_lapi_secret=' "${f}" | cut -d= -f2- | tr -d "\"' ")"
    [ -n "${CROWDSEC_LAPI_SECRET}" ] || {
        log_err "secrets.env: 'crowdsec_lapi_secret=' eksik"
        log_err "  Ekle: crowdsec_lapi_secret=\$(openssl rand -hex 32)"
        exit 1
    }
    log_ok "Secrets yüklendi"
}

machine_pass() { echo -n "${1}${CROWDSEC_LAPI_SECRET}"          | sha256sum | awk '{print $1}' | head -c 32; }
bouncer_key()  { echo -n "bouncer-${1}${CROWDSEC_LAPI_SECRET}"  | sha256sum | awk '{print $1}' | head -c 32; }

# ── SSH ───────────────────────────────────────────────────────────────────────
SSH_OPTS="-o StrictHostKeyChecking=no -o ConnectTimeout=15"
# nodeMonitor: sudo parola gerektirir → TTY aç (kullanıcı girer)
rsh_tty()  { ssh -tt ${SSH_OPTS} "${1}" "${2}"; }
# Agent node'lar: passwordless sudo → TTY gereksiz
rsh()      { ssh    ${SSH_OPTS} "${1}" "${2}"; }

# ── Preflight: sadece agent node'lar ──────────────────────────────────────────
preflight_check() {
    log_step "Preflight — agent node'lar (passwordless sudo)"
    local failed=0
    for node in "${AGENT_NODES[@]}"; do
        if rsh "${node}" "sudo -n true 2>/dev/null"; then
            log_ok "${node}: NOPASSWD ✓"
        else
            log_err "${node}: sudo parola gerektiriyor (NOPASSWD yapılandırılmalı)"
            failed=1
        fi
    done
    [ "${failed}" -eq 0 ] || exit 1
    log_ok "Preflight tamamlandı"
}

# ── 0. Git push + pull ────────────────────────────────────────────────────────
git_push_and_pull() {
    log_step "Git push → origin main"
    git -C "$(git rev-parse --show-toplevel)" push origin main 2>&1 || \
        log_warn "git push başarısız — devam ediliyor"

    log_step "Git pull — tüm node'lar"
    for node in "${LAPI_HOST}" "${AGENT_NODES[@]}"; do
        log_info "${node}..."
        rsh "${node}" "cd ${REPO_DIR} && git pull --ff-only 2>&1 | tail -1" \
            && log_ok "${node}" || log_warn "${node}: başarısız"
    done
}

# ── 1+2. nodeMonitor: LAPI konfigürasyonu + tüm agent kayıtları ──────────────
# Tek SSH oturumu — sudo şifresi bir kez istenir, sudo cache kalan komutlara yeter
setup_lapi_and_register() {
    log_step "nodeMonitor — LAPI konfigürasyon + agent kayıtları (sudo şifresi sorulacak)"

    # Tüm cscli kayıt komutlarını tek oturumda birleştir
    local register_cmds=""
    for node in "${AGENT_NODES[@]}"; do
        local pass bkey
        pass="$(machine_pass "${node}")"
        bkey="$(bouncer_key "${node}")"
        register_cmds+="
sudo cscli machines delete '${node}' 2>/dev/null || true
sudo cscli machines add '${node}' --password '${pass}' --url '${LAPI_URL}' -f /dev/null
sudo cscli bouncers delete '${node}-fw' 2>/dev/null || true
sudo cscli bouncers add '${node}-fw' --key '${bkey}'
echo '[OK] Kayıt: ${node}'"
    done

    rsh_tty "${LAPI_HOST}" "
set -euo pipefail
sudo bash ${CS_DIR}/crowdsec_setup_lapi.sh
${register_cmds}
echo '[DONE] LAPI + kayıtlar tamamlandı'
"
    log_ok "nodeMonitor adımları tamamlandı"
}

# ── 3. Agent node'lar: konfigürasyon (otomatik) ───────────────────────────────
configure_agents() {
    log_step "Agent node'lar konfigürasyonu (otomatik)"
    for node in "${AGENT_NODES[@]}"; do
        local pass bkey is_lk=0
        pass="$(machine_pass "${node}")"
        bkey="$(bouncer_key "${node}")"
        for lk in "${LIVEKIT_NODES[@]}"; do [ "${lk}" = "${node}" ] && is_lk=1 && break; done

        log_info "${node}..."
        rsh "${node}" \
            "sudo -E env \
               LAPI_URL=${LAPI_URL} \
               MACHINE_LOGIN=${node} \
               MACHINE_PASS=${pass} \
               BOUNCER_KEY=${bkey} \
               IS_LIVEKIT_NODE=${is_lk} \
               REPO_DIR=${REPO_DIR} \
             bash ${CS_DIR}/crowdsec_setup_agent.sh"
        log_ok "${node}"
    done
}

# ── 4. Doğrulama ──────────────────────────────────────────────────────────────
verify() {
    log_step "Doğrulama"

    log_info "Kayıtlı makineler + bouncerlar:"
    rsh_tty "${LAPI_HOST}" "sudo cscli machines list && sudo cscli bouncers list" || true

    log_info "Ban yayılma testi (1.2.3.4, 2 dk)..."
    rsh_tty "${LAPI_HOST}" \
        "sudo cscli decisions add --ip 1.2.3.4 --duration 2m --reason 'deploy-verify'" || \
        { log_warn "Test ban eklenemedi"; return; }
    sleep 3

    for node in "${AGENT_NODES[@]}"; do
        if rsh "${node}" "sudo -n cscli decisions list 2>/dev/null | grep -q '1.2.3.4'"; then
            log_ok "${node}: ban yayıldı ✓"
        else
            log_warn "${node}: ban görünmüyor"
        fi
    done

    rsh_tty "${LAPI_HOST}" "sudo cscli decisions delete --ip 1.2.3.4" 2>/dev/null || true
    log_ok "Test ban temizlendi"
}

# ── Ana akış ──────────────────────────────────────────────────────────────────
main() {
    echo -e "${BOLD}${CYAN}teqlif — CrowdSec Merkezi LAPI Deploy (ADR §70)${NC}"
    echo -e "  LAPI:    ${LAPI_URL} (nodeMonitor)"
    echo -e "  Agent:   ${AGENT_NODES[*]}"
    echo -e "  LiveKit: ${LIVEKIT_NODES[*]}"
    echo ""

    if [ "${VERIFY_ONLY}" -eq 1 ]; then
        verify; return
    fi

    load_secrets
    preflight_check
    git_push_and_pull
    setup_lapi_and_register   # nodeMonitor — interaktif sudo
    configure_agents           # agent node'lar — otomatik
    verify

    echo -e "\n${BOLD}${GREEN}Deploy tamamlandı.${NC}"
    echo "  node1'deki crowdsec-cf-sync merkezi LAPI'dan besleniyor (Cloudflare WAF sync)"
    echo "  Yeni node: AGENT_NODES dizisine ekle ve tekrar çalıştır (idempotent)"
}

main "$@"
