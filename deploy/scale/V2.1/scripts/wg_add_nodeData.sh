#!/bin/bash
# wg_add_nodeData.sh — Çalışan tüm node'lara nodeData WireGuard peer'ı ekle
# Bootstrap sonrası nodeData'nın pubkey'i secrets.env'e yazıldıktan sonra çalıştırılır.
#
# Çalıştır (lokal makineden):
#   SECRETS_FILE=./secrets.env bash wg_add_nodeData.sh

set -euo pipefail

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
CYAN='\033[0;36m'; BOLD='\033[1m'; NC='\033[0m'
log_info() { echo -e "${CYAN}[INFO]${NC} $*"; }
log_ok()   { echo -e "${GREEN}[ OK ]${NC} $*"; }
log_err()  { echo -e "${RED}[ERR ]${NC} $*" >&2; }
log_step() { echo -e "\n${BOLD}──── $* ────${NC}"; }

SECRETS_FILE="${SECRETS_FILE:?SECRETS_FILE ortam değişkeni belirtilmeli}"
[ -f "${SECRETS_FILE}" ] || { log_err "Secrets dosyası bulunamadı: ${SECRETS_FILE}"; exit 1; }

get_secret() { grep "^${1}=" "${SECRETS_FILE}" | cut -d'=' -f2- | tr -d ' '; }

NODEDATA_PUBKEY="$(get_secret "nodedata_pubkey")"
if [ -z "${NODEDATA_PUBKEY}" ]; then
    log_err "secrets.env içinde nodedata_pubkey boş — önce nodeData bootstrap tamamla ve pubkey'i kaydet"
    exit 1
fi

log_info "nodeData pubkey: ${NODEDATA_PUBKEY}"

NODEDATA_ENDPOINT="51.91.14.87:51820"
NODEDATA_ALLOWED_IP="10.10.0.10/32"

# Hedef node'lar: tam mesh üyeleri
declare -A NODES=(
    [node1]="193.70.46.74"
    [node2]="135.125.223.43"
    [node3]="51.75.74.124"
    [node4]="135.125.175.223"
    [node5]="45.146.252.165"
    [node6]="5.249.165.10"
)

# nodeMonitor WG üzerinden erişilir (admin tüneli açık olmalı)
NODEMONITOR_WG_IP="10.10.0.99"

add_peer_to_node() {
    local node_name="${1}"
    local node_ip="${2}"
    local ssh_key="${SSH_KEY:-${HOME}/.ssh/${node_name}}"

    log_step "nodeData peer → ${node_name} (${node_ip})"

    local cmd
    cmd="$(cat <<'REMOTE'
        PUBKEY="__PUBKEY__"
        ALLOWED="__ALLOWED__"
        ENDPOINT="__ENDPOINT__"

        # wg0.conf'a ekle (yoksa)
        if grep -q "${PUBKEY}" /etc/wireguard/wg0.conf 2>/dev/null; then
            echo "SKIP: peer zaten /etc/wireguard/wg0.conf içinde"
        else
            printf '\n# nodeData (Data Analytics, Gravelines FR)\n[Peer]\nPublicKey = %s\nAllowedIPs = %s\nEndpoint = %s\nPersistentKeepalive = 25\n' \
                "${PUBKEY}" "${ALLOWED}" "${ENDPOINT}" >> /etc/wireguard/wg0.conf
            echo "ADDED: wg0.conf güncellendi"
        fi

        # Çalışan wg0 arayüzüne dinamik ekle (WG zaten up ise)
        if wg show wg0 &>/dev/null; then
            if wg show wg0 peers | grep -q "${PUBKEY}"; then
                echo "LIVE: peer zaten aktif"
            else
                wg set wg0 peer "${PUBKEY}" \
                    allowed-ips "${ALLOWED}" \
                    endpoint "${ENDPOINT}" \
                    persistent-keepalive 25
                echo "LIVE: wg set tamamlandı"
            fi
        else
            echo "INFO: wg0 kapalı, sadece conf güncellendi"
        fi
REMOTE
)"

    # Placeholder'ları gerçek değerlerle doldur
    cmd="${cmd//__PUBKEY__/${NODEDATA_PUBKEY}}"
    cmd="${cmd//__ALLOWED__/${NODEDATA_ALLOWED_IP}}"
    cmd="${cmd//__ENDPOINT__/${NODEDATA_ENDPOINT}}"

    ssh -i "${ssh_key}" -o StrictHostKeyChecking=no \
        "tucibeyin@${node_ip}" "sudo bash -c '${cmd}'"

    log_ok "${node_name} → nodeData peer eklendi"
}

add_peer_to_nodeMonitor() {
    log_step "nodeData peer → nodeMonitor (${NODEMONITOR_WG_IP}, WG tüneli gerekli)"
    local ssh_key="${SSH_KEY:-${HOME}/.ssh/nodeMonitor}"

    local cmd
    cmd="$(cat <<'REMOTE'
        PUBKEY="__PUBKEY__"
        ALLOWED="__ALLOWED__"
        ENDPOINT="__ENDPOINT__"

        if grep -q "${PUBKEY}" /etc/wireguard/wg0.conf 2>/dev/null; then
            echo "SKIP: peer zaten mevcut"
        else
            printf '\n# nodeData (Data Analytics, Gravelines FR)\n[Peer]\nPublicKey = %s\nAllowedIPs = %s\nEndpoint = %s\nPersistentKeepalive = 25\n' \
                "${PUBKEY}" "${ALLOWED}" "${ENDPOINT}" >> /etc/wireguard/wg0.conf
            echo "ADDED: wg0.conf güncellendi"
        fi

        if wg show wg0 &>/dev/null; then
            if wg show wg0 peers | grep -q "${PUBKEY}"; then
                echo "LIVE: peer zaten aktif"
            else
                wg set wg0 peer "${PUBKEY}" \
                    allowed-ips "${ALLOWED}" \
                    endpoint "${ENDPOINT}" \
                    persistent-keepalive 25
                echo "LIVE: wg set tamamlandı"
            fi
        fi
REMOTE
)"

    cmd="${cmd//__PUBKEY__/${NODEDATA_PUBKEY}}"
    cmd="${cmd//__ALLOWED__/${NODEDATA_ALLOWED_IP}}"
    cmd="${cmd//__ENDPOINT__/${NODEDATA_ENDPOINT}}"

    ssh -i "${ssh_key}" -o StrictHostKeyChecking=no \
        "tucibeyin@${NODEMONITOR_WG_IP}" "sudo bash -c '${cmd}'" || \
        log_err "nodeMonitor'e SSH bağlantısı başarısız — WG tüneli açık mı?"

    log_ok "nodeMonitor → nodeData peer eklendi"
}

# Bağlantı testi: nodeData'dan node1'e ping
test_connectivity() {
    log_step "Bağlantı testi: node1 ↔ nodeData"
    local ssh_key="${SSH_KEY:-${HOME}/.ssh/nodeData}"
    if ssh -i "${ssh_key}" -o StrictHostKeyChecking=no \
        "tucibeyin@${NODEDATA_ENDPOINT%:*}" \
        "ping -c2 -W3 10.10.0.1" &>/dev/null; then
        log_ok "nodeData → node1 (10.10.0.1): OK"
    else
        log_err "nodeData → node1 (10.10.0.1): BAŞARISIZ — nodeData'da da peer eklendi mi kontrol et"
    fi
}

# Ana akış
log_step "nodeData peer ekleniyor (node1-6 + nodeMonitor)"

for node_name in "${!NODES[@]}"; do
    add_peer_to_node "${node_name}" "${NODES[${node_name}]}"
done

add_peer_to_nodeMonitor

echo ""
read -r -p "Bağlantı testi yapalım mı? (nodeData → node1 ping) [y/N] " confirm
[ "${confirm}" = "y" ] || [ "${confirm}" = "Y" ] && test_connectivity || true

echo ""
echo -e "${GREEN}nodeData WireGuard peer ekleme tamamlandı.${NC}"
echo -e "Kontrol: ${CYAN}ssh tucibeyin@193.70.46.74 'sudo wg show wg0'${NC}"
