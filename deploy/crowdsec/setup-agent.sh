#!/bin/bash
# setup-agent.sh — Her agent node'da çalıştırılır (deploy-central-lapi.sh tarafından çağrılır)
# Env: LAPI_URL, MACHINE_LOGIN, MACHINE_PASS, BOUNCER_KEY, IS_LIVEKIT_NODE

set -euo pipefail
LAPI_URL="${LAPI_URL:?gerekli}"
MACHINE_LOGIN="${MACHINE_LOGIN:?gerekli}"
MACHINE_PASS="${MACHINE_PASS:?gerekli}"
BOUNCER_KEY="${BOUNCER_KEY:?gerekli}"
IS_LIVEKIT_NODE="${IS_LIVEKIT_NODE:-0}"
REPO_DIR="${REPO_DIR:-/var/www/teqlif.com}"

echo "[AGENT:${MACHINE_LOGIN}] CrowdSec kurulum kontrolü..."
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
    apt-get install -y -qq crowdsec crowdsec-firewall-bouncer
    echo "[AGENT:${MACHINE_LOGIN}] CrowdSec + bouncer kuruldu"
fi

echo "[AGENT:${MACHINE_LOGIN}] Hub güncelleniyor..."
cscli hub upgrade 2>/dev/null || true

echo "[AGENT:${MACHINE_LOGIN}] Koleksiyonlar yükleniyor..."
cscli collections install \
    crowdsecurity/linux \
    crowdsecurity/sshd \
    crowdsecurity/nginx \
    crowdsecurity/base-http-scenarios \
    crowdsecurity/http-cve \
    2>/dev/null || true

echo "[AGENT:${MACHINE_LOGIN}] Agent → merkezi LAPI credentials..."
cat > /etc/crowdsec/local_api_credentials.yaml <<CREDS
url: ${LAPI_URL}
login: ${MACHINE_LOGIN}
password: ${MACHINE_PASS}
CREDS
chmod 600 /etc/crowdsec/local_api_credentials.yaml

echo "[AGENT:${MACHINE_LOGIN}] Lokal LAPI devre dışı (agent-only mod)..."
cat > /etc/crowdsec/config.yaml.local <<YAML
api:
  server:
    listen_uri: ""
YAML

echo "[AGENT:${MACHINE_LOGIN}] Bouncer → merkezi LAPI..."
mkdir -p /etc/crowdsec/bouncers
cat > /etc/crowdsec/bouncers/crowdsec-firewall-bouncer.yaml.local <<BCFG
api_url: ${LAPI_URL}/
api_key: ${BOUNCER_KEY}
BCFG
chmod 600 /etc/crowdsec/bouncers/crowdsec-firewall-bouncer.yaml.local

echo "[AGENT:${MACHINE_LOGIN}] crowdsec + bouncer yeniden başlatılıyor..."
systemctl enable crowdsec crowdsec-firewall-bouncer 2>/dev/null || true
systemctl restart crowdsec
sleep 3
systemctl restart crowdsec-firewall-bouncer

if [ "${IS_LIVEKIT_NODE}" = "1" ]; then
    echo "[AGENT:${MACHINE_LOGIN}] LiveKit TURN parser/scenario kuruluyor..."
    CS_SRC="${REPO_DIR}/deploy/crowdsec/livekit"
    mkdir -p /etc/crowdsec/acquis.d
    cp "${CS_SRC}/acquis.d/livekit-turn.yaml" /etc/crowdsec/acquis.d/livekit-turn.yaml
    mkdir -p /etc/crowdsec/parsers/s01-parse
    cp "${CS_SRC}/parsers/s01-parse/livekit-turn-logs.yaml" \
        /etc/crowdsec/parsers/s01-parse/livekit-turn-logs.yaml
    mkdir -p /etc/crowdsec/scenarios
    cp "${CS_SRC}/scenarios/livekit-turn-scan.yaml" \
        /etc/crowdsec/scenarios/livekit-turn-scan.yaml
    systemctl reload crowdsec 2>/dev/null || systemctl restart crowdsec
    echo "[AGENT:${MACHINE_LOGIN}] LiveKit parser aktif"
fi

echo "[AGENT:${MACHINE_LOGIN}] DONE"
