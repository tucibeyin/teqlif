#!/usr/bin/env bash
# nodeData Prometheus exporter kurulum scripti
#
# Kurar:
#   1. ClickHouse Prometheus endpoint config (prometheus.xml → /etc/clickhouse-server/config.d/)
#   2. node_exporter systemd service (10.10.0.10:9100 — WireGuard üzerinden)
#
# Çalıştır: sudo bash deploy/scale/V2.1/nodeData/resources/setup_exporters.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NODE_DIR="${SCRIPT_DIR}/.."

echo "=== nodeData exporter kurulumu ==="

# ── 1. ClickHouse Prometheus endpoint ──────────────────────────────────────
PROM_XML="${NODE_DIR}/resources/clickhouse/config.d/prometheus.xml"
DEST_XML="/etc/clickhouse-server/config.d/prometheus.xml"
if [ ! -f "${DEST_XML}" ]; then
    cp "${PROM_XML}" "${DEST_XML}"
    chown root:clickhouse "${DEST_XML}"
    chmod 640 "${DEST_XML}"
    echo "[OK] ClickHouse prometheus.xml kopyalandı → ${DEST_XML}"
else
    echo "[SKIP] ${DEST_XML} zaten mevcut"
fi

if systemctl is-active clickhouse-server &>/dev/null; then
    systemctl reload clickhouse-server 2>/dev/null \
        || systemctl restart clickhouse-server 2>/dev/null \
        || echo "[WARN] ClickHouse reload başarısız — manuel yeniden başlatma gerekebilir"
    echo "[OK] ClickHouse prometheus endpoint aktif (port 9363)"
else
    echo "[INFO] ClickHouse çalışmıyor — başlatıldığında prometheus.xml otomatik yüklenir"
fi

# ── 2. node_exporter systemd service ───────────────────────────────────────
if ! [ -f /etc/systemd/system/node_exporter.service ]; then
    cat > /etc/systemd/system/node_exporter.service <<'UNIT'
[Unit]
Description=Prometheus node_exporter
After=network.target

[Service]
Type=simple
User=tucibeyin
ExecStart=/usr/local/bin/node_exporter \
  --web.listen-address=10.10.0.10:9100 \
  --collector.filesystem.mount-points-exclude='^/(sys|proc|dev|host|etc)($$|/)' \
  --collector.diskstats
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT
    echo "[OK] node_exporter.service yazıldı"
else
    echo "[SKIP] node_exporter.service zaten mevcut"
fi

if ! command -v node_exporter >/dev/null 2>&1; then
    echo "[WARN] node_exporter binary bulunamadı — 01_planning.md §7.13 adımlarını takip et"
else
    systemctl daemon-reload
    systemctl enable --now node_exporter
    echo "[OK] node_exporter aktif (10.10.0.10:9100)"
fi

echo ""
echo "=== Doğrulama ==="
for svc in clickhouse-server node_exporter; do
    status=$(systemctl is-active "${svc}" 2>/dev/null || echo "UNKNOWN")
    echo "  ${svc}: ${status}"
done

if ss -tlnp | grep -q "10.10.0.10:9100"; then
    echo "  10.10.0.10:9100 (node_exporter) — AÇIK"
else
    echo "  10.10.0.10:9100 (node_exporter) — KAPALI"
fi

if ss -tlnp | grep -q ":9363"; then
    echo "  :9363 (clickhouse prometheus) — AÇIK"
else
    echo "  :9363 (clickhouse prometheus) — KAPALI"
fi

echo ""
echo "[DONE] nodeData exporter kurulumu tamamlandı."
