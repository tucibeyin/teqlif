#!/bin/bash
# setup-agent.sh — CrowdSec agent + bouncer konfigürasyonu (her agent node)
#
# deploy-central-lapi.sh tarafından SSH üzerinden çalıştırılır.
# Env: LAPI_URL, MACHINE_LOGIN, MACHINE_PASS, BOUNCER_KEY, IS_LIVEKIT_NODE, REPO_DIR

set -euo pipefail

LAPI_URL="${LAPI_URL:?gerekli}"
MACHINE_LOGIN="${MACHINE_LOGIN:?gerekli}"
MACHINE_PASS="${MACHINE_PASS:?gerekli}"
BOUNCER_KEY="${BOUNCER_KEY:?gerekli}"
IS_LIVEKIT_NODE="${IS_LIVEKIT_NODE:-0}"
REPO_DIR="${REPO_DIR:-/var/www/teqlif.com}"

echo "[AGENT:${MACHINE_LOGIN}] Başlıyor..."

# ── 1. Kurulum ────────────────────────────────────────────────────────────────
if ! command -v cscli &>/dev/null; then
    echo "[AGENT:${MACHINE_LOGIN}] CrowdSec kuruluyor..."
    install -d /etc/apt/keyrings
    curl -fsSL https://packagecloud.io/crowdsec/crowdsec/gpgkey \
        | gpg --batch --yes --dearmor -o /etc/apt/keyrings/crowdsec.gpg
    codename="$(. /etc/os-release; echo "${VERSION_CODENAME}")"
    echo "deb [signed-by=/etc/apt/keyrings/crowdsec.gpg] https://packagecloud.io/crowdsec/crowdsec/debian/ ${codename} main" \
        > /etc/apt/sources.list.d/crowdsec.list
    apt-get update -qq && apt-get install -y -qq crowdsec crowdsec-firewall-bouncer
fi

if ! command -v crowdsec-firewall-bouncer &>/dev/null 2>&1 && \
   ! systemctl list-units --full -all 2>/dev/null | grep -q crowdsec-firewall-bouncer; then
    apt-get install -y -qq crowdsec-firewall-bouncer 2>/dev/null || true
fi

# ── 2. Hub + koleksiyonlar ────────────────────────────────────────────────────
echo "[AGENT:${MACHINE_LOGIN}] Hub güncelleniyor..."
cscli hub upgrade 2>/dev/null || true
cscli collections install \
    crowdsecurity/linux \
    crowdsecurity/sshd \
    crowdsecurity/nginx \
    crowdsecurity/base-http-scenarios \
    crowdsecurity/http-cve \
    2>/dev/null || true

# ── 3. Merkezi LAPI credentials ───────────────────────────────────────────────
echo "[AGENT:${MACHINE_LOGIN}] Credentials → ${LAPI_URL}"
cat > /etc/crowdsec/local_api_credentials.yaml <<CREDS
url: ${LAPI_URL}
login: ${MACHINE_LOGIN}
password: ${MACHINE_PASS}
CREDS
chmod 600 /etc/crowdsec/local_api_credentials.yaml

# ── 4. Lokal LAPI sunucusunu devre dışı bırak (agent-only) ───────────────────
cat > /etc/crowdsec/config.yaml.local <<YAML
api:
  server:
    enable: false
YAML

# ── 5. Bouncer → merkezi LAPI ─────────────────────────────────────────────────
mkdir -p /etc/crowdsec/bouncers
cat > /etc/crowdsec/bouncers/crowdsec-firewall-bouncer.yaml.local <<BCFG
api_url: ${LAPI_URL}/
api_key: ${BOUNCER_KEY}
mode: nftables
BCFG
chmod 600 /etc/crowdsec/bouncers/crowdsec-firewall-bouncer.yaml.local

# ── 6. LiveKit TURN parser/scenario (sadece node3/node4) ─────────────────────
if [ "${IS_LIVEKIT_NODE}" = "1" ]; then
    echo "[AGENT:${MACHINE_LOGIN}] LiveKit TURN parser kuruluyor..."
    CS_SRC="${REPO_DIR}/deploy/scale/V2.1/${MACHINE_LOGIN}/resources/crowdsec"
    mkdir -p /etc/crowdsec/acquis.d \
             /etc/crowdsec/parsers/s01-parse \
             /etc/crowdsec/scenarios
    cp "${CS_SRC}/acquis.d/livekit-turn.yaml"                    /etc/crowdsec/acquis.d/
    cp "${CS_SRC}/parsers/s01-parse/livekit-turn-logs.yaml"      /etc/crowdsec/parsers/s01-parse/
    cp "${CS_SRC}/scenarios/livekit-turn-scan.yaml"              /etc/crowdsec/scenarios/
fi

# ── 7. Servisleri yeniden başlat ──────────────────────────────────────────────
echo "[AGENT:${MACHINE_LOGIN}] Servisler yeniden başlatılıyor..."
systemctl enable crowdsec crowdsec-firewall-bouncer 2>/dev/null || true
systemctl restart crowdsec
sleep 2
systemctl restart crowdsec-firewall-bouncer

echo "[DONE] ${MACHINE_LOGIN} → ${LAPI_URL}"
