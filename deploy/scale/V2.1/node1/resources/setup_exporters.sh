#!/usr/bin/env bash
# SRE-116: node1 Prometheus exporter kurulum scripti
# Çalıştır: sudo bash deploy/scale/V2.1/node1/resources/setup_exporters.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../../.." && pwd)"

echo "=== SRE-116 exporter kurulumu (node1) ==="

# ── 1. Linux prometheus system user ───────────────────────────────────────
if ! id prometheus &>/dev/null; then
  useradd --system --no-create-home --shell /usr/sbin/nologin prometheus
  echo "[OK] Linux user 'prometheus' oluşturuldu"
else
  echo "[SKIP] Linux user 'prometheus' zaten mevcut"
fi

# ── 2. PostgreSQL monitoring user (peer auth) ──────────────────────────────
if sudo -u postgres psql -Atc "SELECT 1 FROM pg_roles WHERE rolname='prometheus'" | grep -q 1; then
  echo "[SKIP] PostgreSQL user 'prometheus' zaten mevcut"
else
  sudo -u postgres psql -c "CREATE USER prometheus WITH LOGIN CONNECTION LIMIT 3 NOSUPERUSER NOCREATEDB NOCREATEROLE;"
  sudo -u postgres psql -c "GRANT pg_monitor TO prometheus;"
  echo "[OK] PostgreSQL user 'prometheus' oluşturuldu, pg_monitor role atandı"
fi

# ── 3. postgres_exporter systemd service ──────────────────────────────────
cp "${SCRIPT_DIR}/../systemd/prometheus-postgres-exporter.service" \
   /etc/systemd/system/prometheus-postgres-exporter.service
echo "[OK] prometheus-postgres-exporter.service kopyalandı"

# ── 4. redis_exporter (apt) ────────────────────────────────────────────────
if ! dpkg -l prometheus-redis-exporter &>/dev/null; then
  apt-get install -y prometheus-redis-exporter
  echo "[OK] prometheus-redis-exporter kuruldu"
else
  echo "[SKIP] prometheus-redis-exporter zaten kurulu"
fi

# Redis şifresini redis.conf'tan oku; Debian paketi ExecStart=/usr/bin/prometheus-redis-exporter $ARGS
# kullanır — env dosyasına ARGS formatında yaz.
REDIS_CONF="/project/teqlif/config/redis/redis-core.conf"
REDIS_PASS=$(grep -m1 '^requirepass' "${REDIS_CONF}" 2>/dev/null | awk '{print $2}' || true)
echo "ARGS=--redis.addr=redis://127.0.0.1:6379 --redis.password=${REDIS_PASS} --web.listen-address=10.10.0.1:9121" \
  > /etc/default/prometheus-redis-exporter
chmod 640 /etc/default/prometheus-redis-exporter
chown root:prometheus /etc/default/prometheus-redis-exporter
# drop-in: boş ExecStart + ARGS kullanan yeni ExecStart (Debian base servisle uyumlu)
mkdir -p /etc/systemd/system/prometheus-redis-exporter.service.d
cat > /etc/systemd/system/prometheus-redis-exporter.service.d/override.conf <<'DROPIN'
[Service]
ExecStart=
ExecStart=/usr/bin/prometheus-redis-exporter $ARGS
DROPIN
echo "[OK] /etc/default/prometheus-redis-exporter yazıldı"

# ── 5. pgbouncer_exporter (apt) ────────────────────────────────────────────
if ! dpkg -l prometheus-pgbouncer-exporter &>/dev/null; then
  apt-get install -y prometheus-pgbouncer-exporter
  echo "[OK] prometheus-pgbouncer-exporter kuruldu"
else
  echo "[SKIP] prometheus-pgbouncer-exporter zaten kurulu"
fi

# pgbouncer stats_users eklenmişse atla
if ! grep -q 'stats_users' /etc/pgbouncer/pgbouncer.ini; then
  PROM_PGBOUNCER_PASS=$(tr -dc 'A-Za-z0-9' </dev/urandom | head -c 24)
  echo "\"prometheus\" \"${PROM_PGBOUNCER_PASS}\"" >> /etc/pgbouncer/userlist.txt
  sed -i '/^\[pgbouncer\]/a stats_users = prometheus' /etc/pgbouncer/pgbouncer.ini
else
  # Şifreyi mevcut userlist.txt'ten oku
  PROM_PGBOUNCER_PASS=$(grep '"prometheus"' /etc/pgbouncer/userlist.txt | sed 's/.*" "\(.*\)"/\1/')
  echo "[SKIP] pgbouncer stats_users zaten tanımlı, şifre userlist.txt'ten okundu"
fi
# Go-tabanlı postgres-exporter extra_float_digits startup parametresi gönderir;
# PgBouncer bilinmeyen parametreleri reddeder — transaction pooling için gerekli.
if ! grep -q 'ignore_startup_parameters' /etc/pgbouncer/pgbouncer.ini; then
  sed -i '/^\[pgbouncer\]/a ignore_startup_parameters = extra_float_digits' /etc/pgbouncer/pgbouncer.ini
  echo "[OK] ignore_startup_parameters = extra_float_digits eklendi"
else
  echo "[SKIP] ignore_startup_parameters zaten tanımlı"
fi
systemctl reload pgbouncer
# Debian paketi ExecStart=/usr/bin/prometheus-pgbouncer-exporter $ARGS kullanır;
# drop-in override ARGS'ı geçirecek şekilde ayarlanmalı.
echo "ARGS=--pgBouncer.connectionString=postgresql://prometheus:${PROM_PGBOUNCER_PASS}@127.0.0.1:6432/pgbouncer?sslmode=disable --web.listen-address=10.10.0.1:9127" \
  > /etc/default/prometheus-pgbouncer-exporter
chmod 640 /etc/default/prometheus-pgbouncer-exporter
chown root:postgres /etc/default/prometheus-pgbouncer-exporter
mkdir -p /etc/systemd/system/prometheus-pgbouncer-exporter.service.d
cat > /etc/systemd/system/prometheus-pgbouncer-exporter.service.d/override.conf <<'DROPIN'
[Service]
ExecStart=
ExecStart=/usr/bin/prometheus-pgbouncer-exporter $ARGS
DROPIN
echo "[OK] pgbouncer exporter env + drop-in yazıldı"

# ── 6. nginx metrics proxy (FastAPI /metrics → 10.10.0.1:9182) ────────────
# ADR-16: conf.d/teqlif/ subdirectory'sine taşındı
NGINX_CONF_SRC="${SCRIPT_DIR}/nginx/conf.d/teqlif/metrics-proxy.conf"
NGINX_CONF_DST="/etc/nginx/conf.d/teqlif/metrics-proxy.conf"
if [ ! -f "${NGINX_CONF_DST}" ]; then
  mkdir -p "$(dirname "${NGINX_CONF_DST}")"
  cp "${NGINX_CONF_SRC}" "${NGINX_CONF_DST}"
  nginx -t && systemctl reload nginx
  echo "[OK] nginx metrics-proxy.conf kuruldu (conf.d/teqlif/), nginx yeniden yüklendi"
else
  echo "[SKIP] nginx metrics-proxy.conf zaten mevcut"
fi

# ── 7. systemd reload ve servisleri başlat ─────────────────────────────────
systemctl daemon-reload
systemctl enable --now prometheus-postgres-exporter
systemctl enable --now prometheus-redis-exporter
systemctl enable --now prometheus-pgbouncer-exporter

echo ""
echo "=== Servis durumları ==="
for svc in prometheus-postgres-exporter prometheus-redis-exporter prometheus-pgbouncer-exporter; do
  status=$(systemctl is-active "${svc}" 2>/dev/null || echo "UNKNOWN")
  echo "  ${svc}: ${status}"
done

echo ""
echo "=== Erişilebilirlik testi (nodeMonitor'dan scrape edilebilir portlar) ==="
for port in 9187 9121 9127 9182; do
  if ss -tlnp | grep -q "10.10.0.1:${port}"; then
    echo "  10.10.0.1:${port} — AÇIK"
  else
    echo "  10.10.0.1:${port} — KAPALI"
  fi
done

# ── 8. SMART textfile_collector (node1 NVMe) ──────────────────────────────
echo ""
echo "=== SMART textfile_collector kurulumu (node1) ==="
apt-get install -y smartmontools jq
mkdir -p /var/lib/node_exporter/textfile_collector
chmod 755 "${SCRIPT_DIR}/../../../common/scripts/smart_collect.sh"

# node_exporter drop-in: textfile_collector flag ekle
mkdir -p /etc/systemd/system/node_exporter.service.d
cp "${SCRIPT_DIR}/../systemd/node_exporter-override.conf" \
   /etc/systemd/system/node_exporter.service.d/override.conf

# SMART collect timer
cp "${SCRIPT_DIR}/../systemd/teqlif-smart-collect.service" /etc/systemd/system/
cp "${SCRIPT_DIR}/../systemd/teqlif-smart-collect.timer"   /etc/systemd/system/

systemctl daemon-reload
systemctl enable --now teqlif-smart-collect.timer
systemctl restart node_exporter
echo "[OK] SMART textfile_collector kurulumu tamamlandı"

echo ""
echo "[DONE] SRE-116 exporter kurulumu tamamlandı."
echo "Prometheus yeniden yükle: curl -X POST http://10.10.0.99:9090/-/reload"
