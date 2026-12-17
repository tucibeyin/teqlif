#!/bin/bash
# deploy-central-lapi.sh — teqlif CrowdSec Merkezi LAPI Orkestrasyonu
#
# ADR §70: nodeMonitor merkezi LAPI; node1/node3/node4/node5/node6 agent.
#
# Workflow (ADR kuralı):
#   1. Scriptler repoya commit edilir
#   2. git push origin main
#   3. Bu script her node'da git pull yapar
#   4. node üzerindeki setup-*.sh scriptlerini SSH ile çalıştırır
#   SSH üzerinden inline script yok — scp yok.
#
# Ön koşul: Tüm node'larda SSH kullanıcısı passwordless sudo yapılandırılmış
# olmalı. Eksik node için:
#   ssh -tt <node>
#   sudo bash -c 'echo "tucibeyin ALL=(ALL) NOPASSWD:ALL" \
#     > /etc/sudoers.d/tucibeyin-nopasswd && chmod 440 /etc/sudoers.d/tucibeyin-nopasswd'
#
# Kullanım:
#   SECRETS_FILE=/path/to/secrets.env bash deploy-central-lapi.sh
#   SECRETS_FILE=/path/to/secrets.env bash deploy-central-lapi.sh --verify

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
# LiveKit parser kuracak node'lar
LIVEKIT_NODES=("node3" "node4")

# ── Secrets ──────────────────────────────────────────────────────────────────
load_secrets() {
    local secrets_file="${SECRETS_FILE:-}"
    [ -n "${secrets_file}" ] || { log_err "SECRETS_FILE env gerekli"; exit 1; }
    [ -f "${secrets_file}" ]  || { log_err "Dosya yok: ${secrets_file}"; exit 1; }

    CROWDSEC_LAPI_SECRET="$(grep '^crowdsec_lapi_secret=' "${secrets_file}" | cut -d= -f2- | tr -d '"'"'"' ')"
    [ -n "${CROWDSEC_LAPI_SECRET}" ] || {
        log_err "secrets.env içinde 'crowdsec_lapi_secret=' bulunamadı"
        log_err "Ekle: crowdsec_lapi_secret=\$(openssl rand -hex 32)"
        exit 1
    }
    log_ok "Secrets yüklendi"
}

# Deterministik makine parolası: sha256(node_name + master_secret) ilk 32 karakter
machine_password() {
    echo -n "${1}${CROWDSEC_LAPI_SECRET}" | sha256sum | awk '{print $1}' | head -c 32
}

# ── SSH yardımcıları ──────────────────────────────────────────────────────────
# rsh: output yakalamak için, sudo gerektirmeyen komutlar (TTY yok)
rsh() { ssh -o StrictHostKeyChecking=no -o ConnectTimeout=15 "$@"; }
# rsh_exec: agent node'larda passwordless sudo (TTY gereksiz ama zararsız)
rsh_exec() { local node="$1"; shift; ssh -o StrictHostKeyChecking=no -o ConnectTimeout=30 "${node}" "$@"; }
# rsh_interactive: nodeMonitor'de sudo parola gerektirir — TTY açar, kullanıcı girer
rsh_interactive() { local node="$1"; shift; ssh -tt -o StrictHostKeyChecking=no -o ConnectTimeout=30 "${node}" "$@"; }

# ── Preflight: passwordless sudo kontrolü (sadece agent node'lar) ─────────────
preflight_check() {
    log_step "Preflight — agent node'lar passwordless sudo kontrolü"
    # nodeMonitor kasıtlı olarak sudo parola gerektirir (güvenlik kararı) — kontrol edilmez
    local failed=0
    for node in "${AGENT_NODES[@]}"; do
        if rsh "${node}" "sudo -n true 2>/dev/null"; then
            log_ok "${node}: NOPASSWD ✓"
        else
            log_err "${node}: sudo parola gerektiriyor (agent node'larda NOPASSWD olmalı)"
            failed=1
        fi
    done
    [ "${failed}" -eq 0 ] || { log_err "Preflight başarısız"; exit 1; }
    log_ok "Preflight tamamlandı — nodeMonitor adımlarında sudo parolası sorulacak"
}

# ── 0. Git push + pull ───────────────────────────────────────────────────────
git_push_and_pull() {
    log_step "Git push → origin main"
    git -C "$(git rev-parse --show-toplevel 2>/dev/null || echo .)" push origin main 2>&1 || {
        log_warn "git push başarısız — node'larda pull yine de deneniyor"
    }

    log_step "Git pull — tüm node'lar"
    for node in "${LAPI_HOST}" "${AGENT_NODES[@]}"; do
        log_info "git pull ${node}..."
        rsh "${node}" "cd ${REPO_DIR} && git pull --ff-only 2>&1 | tail -1" \
            && log_ok "${node}: up to date" \
            || log_warn "${node}: git pull başarısız (devam ediliyor)"
    done
}

# ── 1. nodeMonitor — Merkezi LAPI ────────────────────────────────────────────
# nodeMonitor'de sudo parola gerektirir — rsh_interactive (TTY) kullanılır
setup_lapi() {
    log_step "nodeMonitor — Merkezi LAPI (setup-lapi.sh)"
    log_warn "nodeMonitor sudo parolası sorulacak — terminale girin"
    rsh_interactive "${LAPI_HOST}" \
        "sudo -E env LAPI_WG_IP=${LAPI_WG_IP} LAPI_PORT=${LAPI_PORT} \
         bash ${CS_DIR}/setup-lapi.sh"
    log_ok "nodeMonitor LAPI kurulumu tamamlandı"
}

# ── 2. Agent makineleri + bouncer kayıtları (nodeMonitor'de cscli) ───────────
register_agents() {
    log_step "Agent makineleri + bouncer kayıtları (nodeMonitor cscli)"

    for node in "${AGENT_NODES[@]}"; do
        local pass
        pass="$(machine_password "${node}")"
        log_info "${node}: makine kaydı..."

        # Makine: idempotent — sil + yeniden ekle (interaktif sudo)
        log_warn "${node}: nodeMonitor sudo parolası sorulabilir"
        rsh_interactive "${LAPI_HOST}" \
            "sudo cscli machines delete '${node}' 2>/dev/null || true; \
             sudo cscli machines add '${node}' --password '${pass}' --url '${LAPI_URL}'" \
            && log_ok "${node}: machine kaydedildi"

        # Bouncer key: temp dosyaya yaz (interaktif sudo), TTY olmadan oku
        log_info "${node}: bouncer oluşturuluyor..."
        rsh_interactive "${LAPI_HOST}" \
            "sudo cscli bouncers delete '${node}-fw' 2>/dev/null || true; \
             sudo cscli bouncers add '${node}-fw' -o raw 2>/dev/null \
             > /tmp/cs_bouncer_${node} && echo 'key yazıldı'"

        local bouncer_key
        bouncer_key="$(rsh "${LAPI_HOST}" "cat /tmp/cs_bouncer_${node} && rm -f /tmp/cs_bouncer_${node}" \
            | tr -d '\r\n ')"

        if [ -z "${bouncer_key}" ] || [ "${#bouncer_key}" -lt 20 ]; then
            log_err "${node}: bouncer key alınamadı — atlanıyor"
            continue
        fi
        log_ok "${node}: bouncer key alındı (${#bouncer_key} chars)"

        configure_agent "${node}" "${pass}" "${bouncer_key}"
    done
}

# ── 3. Agent node konfigürasyonu (setup-agent.sh) ────────────────────────────
configure_agent() {
    local node="${1}" machine_pass="${2}" bouncer_key="${3}"
    local is_livekit=0
    for lk in "${LIVEKIT_NODES[@]}"; do
        [ "${lk}" = "${node}" ] && is_livekit=1 && break
    done

    log_info "${node}: agent konfigürasyonu (setup-agent.sh)..."
    rsh_exec "${node}" \
        "sudo -E env \
           LAPI_URL=${LAPI_URL} \
           MACHINE_LOGIN=${node} \
           MACHINE_PASS=${machine_pass} \
           BOUNCER_KEY=${bouncer_key} \
           IS_LIVEKIT_NODE=${is_livekit} \
           REPO_DIR=${REPO_DIR} \
         bash ${CS_DIR}/setup-agent.sh"
    log_ok "${node}: agent konfigürasyonu tamamlandı"
}

# ── 4. Doğrulama ──────────────────────────────────────────────────────────────
verify() {
    log_step "Doğrulama"

    log_info "Kayıtlı makineler (nodeMonitor sudo parolası sorulabilir):"
    rsh_interactive "${LAPI_HOST}" "sudo cscli machines list 2>/dev/null" || true

    log_info "Bouncerlar:"
    rsh_interactive "${LAPI_HOST}" "sudo cscli bouncers list 2>/dev/null" || true

    log_info "Yayılma testi — 1.2.3.4'ü 2 dk banla:"
    rsh_interactive "${LAPI_HOST}" \
        "sudo cscli decisions add --ip 1.2.3.4 --duration 2m --reason 'deploy-verify' 2>/dev/null" \
        || { log_warn "Test ban eklenemedi"; return; }
    sleep 3

    for node in "${AGENT_NODES[@]}"; do
        local result
        result="$(rsh "${node}" \
            "sudo -n cscli decisions list 2>/dev/null | grep '1.2.3.4' || echo YOK" \
            2>/dev/null || echo "SSH_HATASI")"
        if echo "${result}" | grep -q "1.2.3.4"; then
            log_ok "${node}: ban yayıldı ✓"
        else
            log_warn "${node}: ban görünmüyor — ${result}"
        fi
    done

    log_info "Test ban kaldırılıyor..."
    rsh_interactive "${LAPI_HOST}" "sudo cscli decisions delete --ip 1.2.3.4 2>/dev/null" || true
    log_ok "Doğrulama tamamlandı"
}

# ── Ana akış ──────────────────────────────────────────────────────────────────
main() {
    echo -e "${BOLD}${CYAN}teqlif — CrowdSec Merkezi LAPI Deploy (ADR §70)${NC}"
    echo -e "  LAPI:    ${LAPI_URL} (nodeMonitor)"
    echo -e "  Agent:   ${AGENT_NODES[*]}"
    echo -e "  LiveKit: ${LIVEKIT_NODES[*]}"
    echo ""

    if [ "${VERIFY_ONLY}" -eq 1 ]; then
        log_warn "VERIFY modu — değişiklik yapılmıyor"
        verify
        return
    fi

    load_secrets
    preflight_check
    git_push_and_pull
    setup_lapi
    register_agents
    verify

    echo -e "\n${BOLD}${GREEN}Deploy tamamlandı.${NC}"
    echo "  Cloudflare sync: node1'deki crowdsec-cf-sync merkezi LAPI'dan besleniyor"
    echo "  Yeni node eklemek için: AGENT_NODES dizisine ekle ve tekrar çalıştır"
}

main "$@"
