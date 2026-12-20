#!/bin/bash
# setup-lapi.sh — Merkezi CrowdSec LAPI konfigürasyonu (nodeMonitor)
#
# Çalıştırma: sudo bash /var/www/teqlif.com/deploy/crowdsec/setup-lapi.sh

set -euo pipefail

LAPI_PORT="${LAPI_PORT:-8080}"
WG_SUBNET="${WG_SUBNET:-10.10.0.0/24}"

# ── 1. Kurulum ────────────────────────────────────────────────────────────────
if ! command -v cscli &>/dev/null; then
    echo "[LAPI] CrowdSec kuruluyor..."
    install -d /etc/apt/keyrings
    curl -fsSL https://packagecloud.io/crowdsec/crowdsec/gpgkey \
        | gpg --batch --yes --dearmor -o /etc/apt/keyrings/crowdsec.gpg

    codename="$(. /etc/os-release; echo "${VERSION_CODENAME}")"
    # packagecloud.io en güncel Debian sürümünü desteklemeyebilir — bookworm'a düş
    if ! curl -fsSI --max-time 5 \
        "https://packagecloud.io/crowdsec/crowdsec/debian/dists/${codename}/Release" \
        &>/dev/null 2>&1; then
        echo "[LAPI] ${codename} repo yok, bookworm kullanılıyor"
        codename="bookworm"
    fi

    echo "deb [signed-by=/etc/apt/keyrings/crowdsec.gpg] https://packagecloud.io/crowdsec/crowdsec/debian/ ${codename} main" \
        > /etc/apt/sources.list.d/crowdsec.list
    apt-get update -qq
    apt-get install -y -qq crowdsec

    command -v cscli &>/dev/null || { echo "[ERR] CrowdSec kurulumu başarısız"; exit 1; }
fi
echo "[LAPI] CrowdSec: $(cscli version 2>/dev/null | head -1)"

# ── 2. Hub güncellemesi ───────────────────────────────────────────────────────
echo "[LAPI] Hub güncelleniyor..."
cscli hub upgrade 2>/dev/null || true

# ── 3. LAPI konfigürasyonu ────────────────────────────────────────────────────
# 0.0.0.0: hem lokal agent (127.0.0.1) hem uzak agentlar (WireGuard) erişebilir.
# Erişim kontrolü OS firewall katmanında yapılır.
echo "[LAPI] listen_uri: 0.0.0.0:${LAPI_PORT}"
mkdir -p /etc/crowdsec
cat > /etc/crowdsec/config.yaml.local <<YAML
api:
  server:
    listen_uri: "0.0.0.0:${LAPI_PORT}"
YAML

# ── 4. Firewall: port ${LAPI_PORT} sadece WireGuard subnet'ten ───────────────
echo "[LAPI] Firewall kuralı: ${WG_SUBNET} → :${LAPI_PORT}"
if ufw status 2>/dev/null | grep -q "^Status: active"; then
    if ! ufw status 2>/dev/null | grep -q "${LAPI_PORT}"; then
        ufw allow from "${WG_SUBNET}" to any port "${LAPI_PORT}" proto tcp \
            comment "crowdsec-lapi"
        echo "[LAPI] ufw kuralı eklendi"
    else
        echo "[LAPI] ufw kuralı zaten mevcut"
    fi
elif nft list tables 2>/dev/null | grep -q "inet"; then
    nft add rule inet filter input ip saddr "${WG_SUBNET}" tcp dport "${LAPI_PORT}" \
        accept comment '"crowdsec-lapi"' 2>/dev/null || true
    echo "[LAPI] nftables kuralı eklendi"
else
    echo "[WARN] Firewall otomatik yapılandırılamadı — ${LAPI_PORT}/tcp ${WG_SUBNET}'e manuel açılmalı"
fi

# ── 5. Servis başlat ──────────────────────────────────────────────────────────
echo "[LAPI] crowdsec başlatılıyor..."
systemctl enable crowdsec 2>/dev/null
systemctl restart crowdsec
sleep 3

if ! systemctl is-active --quiet crowdsec; then
    echo "[ERR] crowdsec başlatılamadı:"
    journalctl -u crowdsec --no-pager -n 15
    exit 1
fi
echo "[LAPI] crowdsec aktif"

# ── 6. CAPI kaydı ─────────────────────────────────────────────────────────────
echo "[LAPI] CAPI kontrolü..."
if cscli capi status 2>/dev/null | grep -q "successfully"; then
    echo "[LAPI] CAPI zaten kayıtlı"
else
    cscli capi register
    systemctl restart crowdsec
    sleep 3
    echo "[LAPI] CAPI kaydı tamamlandı"
fi

echo "[DONE] Merkezi LAPI hazır — 0.0.0.0:${LAPI_PORT} (erişim: ${WG_SUBNET})"
