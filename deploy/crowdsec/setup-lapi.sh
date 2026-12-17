#!/bin/bash
# setup-lapi.sh — nodeMonitor'de merkezi LAPI kurulumu
# Doğrudan node üzerinde çalıştırılır (deploy-central-lapi.sh tarafından çağrılır)
# Env: LAPI_WG_IP, LAPI_PORT

set -euo pipefail
LAPI_WG_IP="${LAPI_WG_IP:-10.10.0.99}"
LAPI_PORT="${LAPI_PORT:-8080}"

echo "[LAPI] CrowdSec kurulum kontrolü..."
if ! command -v cscli &>/dev/null; then
    install -d /etc/apt/keyrings
    rm -f /etc/apt/keyrings/crowdsec.gpg
    curl -fsSL https://packagecloud.io/crowdsec/crowdsec/gpgkey \
        | gpg --batch --yes --no-tty --dearmor -o /etc/apt/keyrings/crowdsec.gpg
    codename="$(. /etc/os-release; echo "${VERSION_CODENAME}")"
    if ! curl -fsSI "https://packagecloud.io/crowdsec/crowdsec/debian/dists/${codename}/Release" &>/dev/null; then
        codename="bookworm"
    fi
    echo "deb [signed-by=/etc/apt/keyrings/crowdsec.gpg] https://packagecloud.io/crowdsec/crowdsec/debian/ ${codename} main" \
        > /etc/apt/sources.list.d/crowdsec.list
    apt-get update -qq
    apt-get install -y -qq crowdsec
    echo "[LAPI] CrowdSec kuruldu"
fi

echo "[LAPI] Hub güncelleniyor..."
cscli hub upgrade 2>/dev/null || true

echo "[LAPI] listen_uri ayarlanıyor: ${LAPI_WG_IP}:${LAPI_PORT}"
cat > /etc/crowdsec/config.yaml.local <<YAML
api:
  server:
    listen_uri: "${LAPI_WG_IP}:${LAPI_PORT}"
YAML

echo "[LAPI] nftables kuralı ekleniyor (10.10.0.0/24 → :${LAPI_PORT})..."
if ! nft list ruleset 2>/dev/null | grep -q "crowdsec-lapi"; then
    nft add rule inet filter input ip saddr 10.10.0.0/24 tcp dport "${LAPI_PORT}" accept comment '"crowdsec-lapi"'
    nft list ruleset > /etc/nftables.conf 2>/dev/null || true
    echo "[LAPI] nftables kuralı eklendi"
else
    echo "[LAPI] nftables kuralı zaten mevcut"
fi

echo "[LAPI] crowdsec başlatılıyor..."
systemctl enable --now crowdsec 2>/dev/null || systemctl restart crowdsec
sleep 3

echo "[LAPI] CAPI kontrolü..."
if ! cscli capi status 2>/dev/null | grep -q "successfully"; then
    cscli capi register 2>/dev/null || true
    systemctl restart crowdsec
    sleep 3
    echo "[LAPI] CAPI kaydı yapıldı"
else
    echo "[LAPI] CAPI zaten kayıtlı"
fi

echo "[LAPI] DONE"
