#!/usr/bin/env bash
# node2 Prometheus exporter kurulum scripti (BIZ-04-B)
#
# Kurar:
#   1. prometheus-redis-exporter — Redis replica metrikleri (10.10.0.2:9121)
#   2. DMS systemd timer + state dizini
#
# NOT: ClickHouse node2'de kurulu değil (nodeData'da). CH Prometheus endpoint bu scriptte yok.
#
# Çalıştır: sudo bash deploy/scale/V2.1/node2/resources/setup_exporters.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../../.." && pwd)"
NODE_DIR="${SCRIPT_DIR}/.."

echo "=== BIZ-04-B node2 exporter + DMS kurulumu ==="

# ── 1. prometheus system user ───────────────────────────────────────────────
if ! id prometheus &>/dev/null; then
    useradd --system --no-create-home --shell /usr/sbin/nologin prometheus
    echo "[OK] Linux user 'prometheus' oluşturuldu"
else
    echo "[SKIP] Linux user 'prometheus' zaten mevcut"
fi

# ── 2. Redis replica exporter (apt) ────────────────────────────────────────
if ! dpkg -l prometheus-redis-exporter &>/dev/null; then
    apt-get install -y prometheus-redis-exporter
    echo "[OK] prometheus-redis-exporter kuruldu"
else
    echo "[SKIP] prometheus-redis-exporter zaten kurulu"
fi

REDIS_CONF="/etc/redis/redis-replica.conf"
REDIS_PASS=$(grep -m1 '^requirepass' "${REDIS_CONF}" 2>/dev/null | awk '{print $2}' || true)

echo "ARGS=--redis.addr=redis://127.0.0.1:6379 --redis.password=${REDIS_PASS} --web.listen-address=10.10.0.2:9121" \
    > /etc/default/prometheus-redis-exporter
chmod 640 /etc/default/prometheus-redis-exporter
chown root:prometheus /etc/default/prometheus-redis-exporter

mkdir -p /etc/systemd/system/prometheus-redis-exporter.service.d
cat > /etc/systemd/system/prometheus-redis-exporter.service.d/override.conf <<'DROPIN'
[Service]
ExecStart=
ExecStart=/usr/bin/prometheus-redis-exporter $ARGS
DROPIN
echo "[OK] /etc/default/prometheus-redis-exporter yazıldı (10.10.0.2:9121)"

# ── 3. DMS state dizini (teqlif-dms watchdog) ───────────────────────────────
mkdir -p /var/lib/teqlif-dms
chown tucibeyin:tucibeyin /var/lib/teqlif-dms
chmod 700 /var/lib/teqlif-dms
echo "[OK] /var/lib/teqlif-dms hazır"

# ── 4. DMS systemd servisleri ───────────────────────────────────────────────
chmod 755 "${NODE_DIR}/resources/scripts/nodemonitor_dms_check.sh"
cp "${NODE_DIR}/resources/systemd/teqlif-dms.service" /etc/systemd/system/
cp "${NODE_DIR}/resources/systemd/teqlif-dms.timer"   /etc/systemd/system/
echo "[OK] teqlif-dms.service + teqlif-dms.timer kopyalandı"

# ── 5. Servisleri etkinleştir ───────────────────────────────────────────────
systemctl daemon-reload
systemctl enable --now prometheus-redis-exporter
systemctl enable --now teqlif-dms.timer

echo ""
echo "=== Doğrulama ==="
for svc in prometheus-redis-exporter teqlif-dms.timer; do
    status=$(systemctl is-active "${svc}" 2>/dev/null || echo "UNKNOWN")
    echo "  ${svc}: ${status}"
done

if ss -tlnp | grep -q "10.10.0.2:9121"; then
    echo "  10.10.0.2:9121 (redis-replica exporter) — AÇIK"
else
    echo "  10.10.0.2:9121 (redis-replica exporter) — KAPALI"
fi

# ── 6. SMART textfile_collector (node2 HDD) ──────────────────────────────
echo ""
echo "=== SMART textfile_collector kurulumu (node2 HDD) ==="
apt-get install -y smartmontools jq
mkdir -p /var/lib/node_exporter/textfile_collector
chmod 755 "${REPO_ROOT}/deploy/scale/V2.1/common/scripts/smart_collect.sh"

# node_exporter drop-in: textfile_collector ekle (stalwart-mail collector korunur)
mkdir -p /etc/systemd/system/node_exporter.service.d
cp "${NODE_DIR}/systemd/node_exporter-override.conf" \
   /etc/systemd/system/node_exporter.service.d/override.conf

# SMART collect timer
cp "${NODE_DIR}/systemd/teqlif-smart-collect.service" /etc/systemd/system/
cp "${NODE_DIR}/systemd/teqlif-smart-collect.timer"   /etc/systemd/system/

systemctl daemon-reload
systemctl enable --now teqlif-smart-collect.timer
systemctl restart node_exporter
echo "[OK] SMART textfile_collector kurulumu tamamlandı"

echo ""
echo "[DONE] node2 BIZ-04-B exporter + DMS kurulumu tamamlandı."
echo ""
echo "Kalan manuel adımlar:"
echo "  1. MinIO bearer token: mc admin prometheus generate <alias> cluster > /project/teqlif/config/minio_metrics_token"
echo "     (nodeMonitor'da — Prometheus'un okuyacağı yol, Prometheus tucibeyin olarak çalışır)"
echo "  2. DMS dry-run: sudo -u tucibeyin /var/www/teqlif.com/deploy/scale/V2.1/node2/resources/scripts/nodemonitor_dms_check.sh"
echo "  3. Prometheus reload (nodeMonitor'da): sudo systemctl reload prometheus"
