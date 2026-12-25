#!/bin/bash
# Stalwart Mail Server v1.3.x — node2 kurulum scripti
# Çalıştırma: sudo bash setup.sh
# İdempotent: birden fazla kez çalıştırılabilir
#
# Dizin yapısı (tüm projelerden bağımsız):
#   /opt/stalwart/etc/        config.json + .env + dkim/
#   /opt/stalwart/data/       RocksDB (tüm mail verisi)
#   Kullanıcı: stalwart (sistem kullanıcısı)
#
# v1.3.x NOT: config formatı JSON (TOML değil).
# Tüm ayarlar veritabanında (RocksDB) saklanır — config.json sadece DB yolunu belirtir.
# Admin arayüzü: https://mail.teqlif.com (OAuth2, ilk giriş tarayıcıda wizard gerektirir)
set -euo pipefail

STALWART_VERSION="1.3.2"
BINARY_URL="https://github.com/stalwartlabs/mail-server/releases/download/v${STALWART_VERSION}/stalwart-x86_64-unknown-linux-musl.tar.gz"
BINARY=/usr/local/bin/stalwart
STALWART_BASE=/opt/stalwart
REPO_DIR=/var/www/teqlif.com/deploy/scale/V2.1/node2/resources

echo "=== Stalwart Mail Server v${STALWART_VERSION} kurulumu başlıyor ==="

# ── 1. Sistem kullanıcısı ──────────────────────────────────────────────────────
if ! id stalwart &>/dev/null; then
    useradd --system --no-create-home --shell /sbin/nologin stalwart
    echo "[OK] stalwart kullanıcısı oluşturuldu"
else
    echo "[SKIP] stalwart kullanıcısı zaten mevcut"
fi

# ── 2. Dizinler ────────────────────────────────────────────────────────────────
install -d -o stalwart -g stalwart -m 750 \
    "${STALWART_BASE}" \
    "${STALWART_BASE}/etc" \
    "${STALWART_BASE}/etc/dkim" \
    "${STALWART_BASE}/data"
echo "[OK] Dizinler hazır: ${STALWART_BASE}/"

# ── 3. Binary kurulumu ─────────────────────────────────────────────────────────
if [[ ! -f "${BINARY}" ]] || ! "${BINARY}" --version 2>/dev/null | grep -q "${STALWART_VERSION}"; then
    TMP=$(mktemp -d)
    curl -fsSL "${BINARY_URL}" | tar -xz -C "${TMP}"
    install -m 755 "${TMP}/stalwart" "${BINARY}"
    rm -rf "${TMP}"
    echo "[OK] stalwart v${STALWART_VERSION} kuruldu"
else
    echo "[SKIP] stalwart zaten kurulu (v${STALWART_VERSION})"
fi

# port 25/443/465/993/995/4190/8080 bağlama yetkisi
setcap 'cap_net_bind_service=+eip' "${BINARY}"
echo "[OK] CAP_NET_BIND_SERVICE ayarlandı"

# ── 4. Config dosyası (JSON — sadece DB yolunu belirtir) ───────────────────────
if [[ ! -f "${STALWART_BASE}/etc/config.json" ]]; then
    cat > "${STALWART_BASE}/etc/config.json" <<'EOF'
{"@type":"RocksDb","path":"/opt/stalwart/data"}
EOF
    chown stalwart:stalwart "${STALWART_BASE}/etc/config.json"
    chmod 640 "${STALWART_BASE}/etc/config.json"
    echo "[OK] config.json oluşturuldu"
else
    echo "[SKIP] config.json zaten mevcut"
fi

# ── 5. .env secrets ────────────────────────────────────────────────────────────
if [[ ! -f "${STALWART_BASE}/etc/.env" ]]; then
    cp "${REPO_DIR}/stalwart/stalwart.env.template" "${STALWART_BASE}/etc/.env"
    chown root:stalwart "${STALWART_BASE}/etc/.env"
    chmod 640 "${STALWART_BASE}/etc/.env"
    echo ""
    echo "!!! ${STALWART_BASE}/etc/.env oluşturuldu"
    echo "!!! STALWART_RECOVERY_ADMIN değerini doldurun:"
    echo "!!!   openssl rand -base64 32  # şifre oluştur"
    echo "!!!   nano ${STALWART_BASE}/etc/.env"
    echo ""
else
    echo "[SKIP] .env zaten mevcut"
fi

# ── 6. DKIM anahtarları kopyalama ─────────────────────────────────────────────
# Mevcut anahtarlar /project/mail/config/dkim/'dan kopyalanır
OLD_DKIM=/project/mail/config/dkim
NEW_DKIM=${STALWART_BASE}/etc/dkim
for PEM_FILE in "${OLD_DKIM}"/*.pem; do
    [[ -f "${PEM_FILE}" ]] || continue
    DEST="${NEW_DKIM}/$(basename "${PEM_FILE}")"
    if [[ ! -f "${DEST}" ]]; then
        install -m 600 -o stalwart -g stalwart "${PEM_FILE}" "${DEST}"
        echo "[OK] DKIM kopyalandı: $(basename "${PEM_FILE}")"
    else
        echo "[SKIP] DKIM zaten mevcut: $(basename "${PEM_FILE}")"
    fi
done

# ── 7. Systemd ────────────────────────────────────────────────────────────────
install -m 644 "${REPO_DIR}/systemd/stalwart.service" \
    /etc/systemd/system/stalwart.service
systemctl daemon-reload
echo "[OK] systemd unit yüklendi: stalwart.service"

# ── 8. UFW ────────────────────────────────────────────────────────────────────
for PORT in 25 443 465 993; do
    ufw allow "${PORT}/tcp" comment "stalwart" >/dev/null
done
echo "[OK] UFW kuralları eklendi: 25, 443, 465, 993"

# ── 9. node_exporter override ─────────────────────────────────────────────────
# stalwart.service durumunu Prometheus'a açar
mkdir -p /etc/systemd/system/node_exporter.service.d/
install -m 644 "${REPO_DIR}/../systemd/node_exporter-override.conf" \
    /etc/systemd/system/node_exporter.service.d/override.conf
systemctl daemon-reload
systemctl restart node_exporter 2>/dev/null || true
echo "[OK] node_exporter override güncellendi"

# ── Sonraki adımlar ───────────────────────────────────────────────────────────
cat <<EOF

============================================================
Kurulum tamamlandı. Sonraki adımlar:

1. Admin şifresini belirle ve .env'e yaz:
   openssl rand -base64 32
   nano ${STALWART_BASE}/etc/.env

2. Servisi başlat:
   systemctl enable --now stalwart
   journalctl -u stalwart -f

3. Web setup wizard'ı tamamla (ilk kurulumda):
   Mac'ten: ssh -N monitor-tunnel  (8080 → 10.10.0.2:8080)
   Tarayıcı: http://localhost:8080/
   - Admin kullanıcı adı: admin
   - Admin şifre: .env'deki STALWART_RECOVERY_ADMIN değeri

4. Admin arayüzünden domain ve hesap ekle:
   Domains → teqlif.com, fikrimdir.com, thevetaris.com
   Accounts → her domain için mail hesapları
   DKIM → /opt/stalwart/etc/dkim/*.pem dosyalarını yükle

5. Kurulum bittikten sonra .env'den STALWART_RECOVERY_ADMIN sil:
   nano ${STALWART_BASE}/etc/.env
   systemctl restart stalwart
============================================================
EOF
