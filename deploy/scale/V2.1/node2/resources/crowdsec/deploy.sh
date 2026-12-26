#!/bin/bash
# CrowdSec Stalwart entegrasyonu — node2'de çalıştır
# Çalıştırma: sudo bash deploy.sh
set -euo pipefail

REPO_DIR=/var/www/teqlif.com/deploy/scale/V2.1/node2/resources/crowdsec

# 1. Acquisition config
install -m 644 "$REPO_DIR/acquis.d/stalwart.yaml" /etc/crowdsec/acquis.d/stalwart.yaml
echo "[OK] acquis.d/stalwart.yaml"

# 2. Parser
install -d /etc/crowdsec/parsers/s01-parse/
install -m 644 "$REPO_DIR/parsers/s01-parse/stalwart-logs.yaml" \
    /etc/crowdsec/parsers/s01-parse/stalwart-logs.yaml
echo "[OK] parsers/s01-parse/stalwart-logs.yaml"

# 3. Scenario
install -m 644 "$REPO_DIR/scenarios/stalwart-bf.yaml" \
    /etc/crowdsec/scenarios/stalwart-bf.yaml
echo "[OK] scenarios/stalwart-bf.yaml"

# 4. Reload CrowdSec
systemctl reload crowdsec
echo "[OK] CrowdSec reload edildi"

echo ""
echo "Test: cscli parsers list | grep stalwart"
echo "Test: cscli scenarios list | grep stalwart"
echo "İzle: cscli decisions list (brute-force sonrası)"
