# nodeData Kurulum & Mimari Planı — V1.2

**Tarih:** 2026-12-08  
**Durum:** Planlama  
**Kapsam:** nodeData kurulumu, ClickHouse migrasyonu, direkt mobil tracking, ARQ worker taşıması  
**Şifreler:** `deploy/scale/V2.1/secrets.env` → `nodedata_ch_*` bölümüne bakın

---

## 1. Mevcut Durum (AS-IS)

### 1.1 Aktif Sorunlar

| Sorun | Etki |
|-------|------|
| ClickHouse node2 HDD üzerinde | 4k okuma 1.81 MB/s (442 IOPS) — tüm analytics/ML sorguları yavaş |
| ARQ worker + ML training node1'de | CPU/RAM rekabeti app server ile; `BindsTo=teqlif.service` → worker restart app restart tetikler |
| Flush loop node1 app process'inde | node1 yük altındayken flush gecikmesi CH yazma gecikmesi demek |
| Tek tracking yolu node1 | Tüm mobil olaylar node1 → Redis → CH zincirinden geçiyor |

### 1.2 Mevcut Veri Akışı

```
Mobil App
   │
   ▼
node1 FastAPI (authenticated)
   │  buffer_user_event() / buffer_search_event()
   ▼
Redis RPUSH ch_buf:{table}            (node1, 10.10.0.1:6379)
   │  _flush_loop() her 30 saniyede
   ▼
ClickHouse (node2, 10.10.0.2:8123)   ← HDD, 1.81 MB/s 4k
   │
   ▼
ARQ batch jobs (node1)                ← sync_pg_to_clickhouse, ML training
   │
   ▼
PostgreSQL / Redis (node1)            ← sonuçlar gün boyu kullanılır
```

### 1.3 Node Rolleri (Mevcut)

| Node | WG IP | Rol |
|------|-------|-----|
| node1 | 10.10.0.1 | App, PG primary, Redis primary, MinIO, ARQ worker, ClickHouse client |
| node2 | 10.10.0.2 | ClickHouse (HDD), PG replica, Stalwart mail, backup deposu |
| node3/4 | 10.10.0.3-4 | LiveKit recording |
| node5 | 10.10.0.5 | Staging |
| node6 | 10.10.0.6 | AI proxy |

---

## 2. nodeData Fiziksel Profil

| Özellik | Değer |
|---------|-------|
| Sunucu | OVH KS-1-B, Gravelines France |
| Public IP | 51.91.14.87 |
| WireGuard IP | **10.10.0.10** (atanacak) |
| CPU | Intel Xeon D-2123IT, 4c/8t, 3.0 GHz base |
| Instruction sets | AVX2 + **AVX-512** (ClickHouse SIMD vectorization için kritik) |
| RAM | 31 GB |
| Disk | 928 GB NVMe RAID 0 (/dev/md3) |
| Disk 4k okuma | **542 MB/s (132K IOPS)** — node2 HDD'den ~300x hızlı |
| Network | 500 Mbps, Gravelines DC — node1 ile aynı DC, ~1 ms latency |
| Geekbench 6 | 1078 single / 3796 multi |
| OS | Debian 13 (trixie), kernel 6.12.118 |
| Swap | 8 GB |

**DC avantajı:** node1 de Gravelines (193.70.46.74). İki sunucu aynı OVH datacenter'da — WireGuard üzerinden LAN benzeri latency (~0.5-1 ms).

---

## 3. Hedef Mimari (TO-BE)

### 3.1 Veri Akışı

```
Mobil App
   │
   ├──[tracking events]──────────────────────────────────────────────────────┐
   │   tracking.teqlif.com:443 (HTTPS, Cloudflare DNS-only)                  │
   │                                                                          ▼
   │                                                            nodeData teqlif-tracking
   │                                                               │  JWT validate (shared secret_key)
   │                                                               │  in-memory micro-batch (500ms)
   │                                                               ▼
   │                                                        ClickHouse (nodeData, localhost:8123)
   │                                                               ▲
   └──[app events]───────────────────────────────────────────────┐  │
       node1 FastAPI (auth + iş mantığı)                         │  │
          │  buffer_*() → Redis ch_buf:{table}                   │  │
          │  _flush_loop() her 30s → nodeData CH (10.10.0.10)  ──┘  │
          └────────────────────────────────────────────────────────-─┘

nodeData ARQ Worker (batch jobs, maintenance window 00:00-06:30 UTC)
   │  sync_pg_to_clickhouse, ML training, FAISS rebuild, analytics cache
   │  okur: PG (10.10.0.1:5432), CH (localhost:8123)
   │  yazar: PG (10.10.0.1:5432), Redis (10.10.0.1:6379)
   ▼
node1 — gün boyu sonuçları kullanır
```

### 3.2 Node Rolleri (Hedef)

| Node | WG IP | Rol |
|------|-------|-----|
| node1 | 10.10.0.1 | App, PG primary, Redis primary, MinIO — CH client olarak nodeData'ya yazar |
| **nodeData** | **10.10.0.10** | **ClickHouse (NVMe), ARQ workers, ML training, teqlif-tracking ingestion** |
| node2 | 10.10.0.2 | PG replica, Stalwart mail, backup deposu — ClickHouse ileride kaldırılabilir |
| node3/4 | 10.10.0.3-4 | LiveKit recording (değişmez) |
| node5 | 10.10.0.5 | Staging (değişmez) |
| node6 | 10.10.0.6 | AI proxy (değişmez) |

---

## 4. Çok-Proje İzolasyonu

nodeData başka projeler tarafından da kullanılabilir. Her proje kendi kaynaklarında izole çalışır.

### 4.1 İzolasyon Katmanları

| Katman | Teqlif | Gelecek Proje X |
|--------|--------|-----------------|
| OS Kullanıcısı | `tucibeyin` (mevcut) | `proje_x` (ayrı) |
| CH Database | `teqlif_prod_analytics` | `projex_analytics` |
| CH User | `teqlif` | `projex` |
| CH Şifresi | `nodedata_ch_teqlif_password` (secrets.env) | `nodedata_ch_projex_password` |
| Systemd prefix | `teqlif-*` | `projex-*` |
| Log dizini | `/var/log/teqlif/` | `/var/log/projex/` |
| Data dizini | `/project/teqlif/` | `/project/projex/` |
| Tracking port | 8300 | 8301 |

### 4.2 ClickHouse Kullanıcı Politikası

- `default` kullanıcısı: sadece `127.0.0.1`, şifreli, `access_management=1`
- Her proje kullanıcısı: kendi DB'sine `SELECT,INSERT,CREATE TABLE,DROP TABLE,ALTER TABLE,CREATE VIEW,DROP VIEW,TRUNCATE` izni
- Backup grant: `BACKUP ON *.* TO teqlif`
- Proje kullanıcıları WireGuard subnet'ten (`10.10.0.0/24`) + `127.0.0.1`'den bağlanabilir

---

## 5. Mobile Direkt Tracking

### 5.1 Yeni Servis: teqlif-tracking

**Neden direkt tracking?**
- Mevcut akış: mobil → node1 (FastAPI, auth middleware, iş mantığı) → Redis → CH
- Sorun: tracking event'leri auth/iş-mantığı gerektirmiyor; node1'e gereksiz yük
- Çözüm: tracking olayları node1'i bypass ederek doğrudan nodeData'ya gider

**Servis özellikleri:**
- Lightweight FastAPI, `backend/app/tracking/` modülü olarak eklenir
- nodeData'da uvicorn, sadece `localhost:8300`
- nginx reverse proxy: `tracking.teqlif.com` → `localhost:8300`
- TLS: Let's Encrypt (Certbot)

**Kimlik doğrulama:**
- Mevcut JWT `secret_key` kullanılır (nodeData `.env.production`'da paylaşılır)
- `Authorization: Bearer <token>` header — mobil app zaten taşıyor
- Stateless doğrulama: DB sorgusu yok, sadece JWT decode

**Desteklenen event türleri (ilk faz):**
- `user_events` — view, dwell, bid_hesitation, listing_sold
- `feed_analytics` — impression, click, dwell
- `search_events` — query, result_count
- `swipe_live_events` — toplu flush endpoint (zaten batch)

**Desteklenmeyen (node1'den gelmeye devam eder):**
- `direct_sale_events` — PG transaction'a bağlı, node1'den gelir
- `feed_analytics` toplu insert — backend zaten toplu gönderiyor

**Micro-batch stratejisi:**
- In-memory asyncio.Queue buffer
- 500ms veya 500 event dolunca flush (hangisi önce)
- DLQ: Redis `ch_dlq:tracking:{table}` (node1 Redis'e WireGuard üzerinden)

### 5.2 Cloudflare Konfigürasyonu

**Ücretsiz tarife — tek adım: DNS kaydı ekle.**

#### DNS Kaydı

| Ad | Tür | İçerik | Proxy |
|----|-----|---------|-------|
| `tracking` | A | `51.91.14.87` | **DNS Only (gri bulut)** |

**Neden DNS-only?**
- TLS'i nodeData üzerinde Let's Encrypt ile kendin yönetirsin — Cloudflare'e bağımlılık yok
- Let's Encrypt HTTP-01 challenge direkt çalışır (Cloudflare proxy'si araya girmez)
- Certbot 90 günde bir otomatik yeniler, bakım gerektirmez
- Fire-and-forget tracking event'leri için Cloudflare PoP latency avantajı önemsiz

#### SSL — Let's Encrypt (Certbot)

```bash
apt install -y certbot python3-certbot-nginx
certbot --nginx -d tracking.teqlif.com --non-interactive --agree-tos -m tucibeyin@gmail.com
```

Certbot nginx config'i otomatik düzenler ve `/etc/letsencrypt/live/tracking.teqlif.com/` altına sertifikaları yazar.

**Otomatik yenileme** Debian 13'te systemd timer ile gelir, ayrıca kurulum gerekmez:
```bash
systemctl status certbot.timer   # aktif olduğunu doğrula
```

**nginx config (`/etc/nginx/sites-available/teqlif-tracking`):**
```nginx
server {
    listen 443 ssl;
    server_name tracking.teqlif.com;

    ssl_certificate     /etc/letsencrypt/live/tracking.teqlif.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/tracking.teqlif.com/privkey.pem;

    location / {
        proxy_pass http://127.0.0.1:8300;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }
}

server {
    listen 80;
    server_name tracking.teqlif.com;
    return 301 https://$host$request_uri;
}
```

#### UFW

```bash
ufw allow 443/tcp   # HTTPS tracking endpoint
ufw allow 80/tcp    # Certbot ACME challenge + HTTP→HTTPS redirect
ufw allow 22/tcp    # SSH
ufw allow 51820/udp # WireGuard
# CH (8123/9000) kapalı — sadece WireGuard üzerinden
```

#### Mevcut DNS Kayıtlarıyla Uyum

| Kayıt | Proxy | Değişiklik |
|-------|-------|-----------|
| `teqlif.com` | Proxied | Değişmez |
| `staging.teqlif.com` | Proxied | Değişmez |
| `uploads.teqlif.com` | DNS Only | Değişmez |
| `live.teqlif.com` | DNS Only | Değişmez |
| `minio.teqlif.com` | DNS Only | Değişmez |
| **`tracking.teqlif.com`** | **DNS Only — YENİ** | Eklenecek |

### 5.3 Mobil Client Değişikliği

`dart_defines/production.json` ve `staging.json`'a eklenecek:
```json
"TRACKING_HOST": "https://tracking.teqlif.com"
```

Flutter `TrackingService` → `kTrackingHost` sabiti üzerinden endpoint'i alır. Mevcut `kBaseHost` çağrıları değişmez.

---

## 6. Backend Değişiklikleri (node1)

### 6.1 Config Değişiklikleri

| Değişken | Mevcut | Yeni |
|----------|--------|------|
| `CLICKHOUSE_HOST` | `10.10.0.2` | `10.10.0.10` |
| `CLICKHOUSE_PORT` | `8123` | `8123` (aynı) |
| `CLICKHOUSE_DB` | `teqlif_prod_analytics` | `teqlif_prod_analytics` (aynı) |
| `CLICKHOUSE_USER` | `teqlif` | `teqlif` (aynı) |
| `CLICKHOUSE_PASSWORD` | `<teqlif_ch_password>` | `<nodedata_ch_teqlif_password>` |

### 6.2 Flush Loop

`database_clickhouse.py` değişmez — sadece `CLICKHOUSE_HOST` env değişkeni güncellenir. Flush loop node1 app process'inde çalışmaya devam eder, artık nodeData CH'a yazar.

### 6.3 Worker Servisleri

`teqlif-worker.service` ve `teqlif-worker-critical.service` değişiklikleri:

```ini
# KALDIRILACAK (nodeData versiyonunda):
BindsTo=teqlif.service
After=teqlif.service

# YERİNE:
After=network.target clickhouse-server.service
Requires=network.target
```

**WorkingDirectory:** `/var/www/teqlif.com/backend` (nodeData'da aynı path, monorepo)  
**EnvironmentFile:** `/project/teqlif/config/.env.production` (nodeData'ya özgü kopya)

---

## 7. nodeData Kurulum Planı

### 7.1 Donanım Profili

| Bileşen | Detay | Optimizasyon Notu |
|---------|-------|-------------------|
| CPU | Xeon D-2123IT, 4c/8t, max 3.0 GHz | AVX-512 (f/dq/cd/bw/vl), VNNI yok |
| L1/L2/L3 | 32KB×4 / 1MB×4 / **8.3MB shared** | L3 küçük — CH mark cache L3'ü aşmamalı |
| RAM | 31 GB DDR4 ECC | Tek NUMA node — NUMA overhead yok |
| NVMe | 2× WDC SN720 512GB **RAID 0** (md3) | 542 MB/s 4k, 2.17 GB/s 512k — CH merge agresif |
| Ağ | 500 Mbps, Gravelines DC | node1 ile aynı DC → ~0.5ms WireGuard RTT |
| Swap | 8 GB (md3 üzerinde) | swappiness=1 — ML/CH RAM baskısında son çare |

**AVX-512 ClickHouse'da otomatik aktif** (`avx512f avx512dq avx512bw avx512vl` mevcut). Manuel config gerekmez.

---

### 7.2 OS Optimizasyonu

#### Paket Kurulumu

```bash
apt install -y wireguard wireguard-tools ufw \
  python3 python3-pip python3-venv git \
  nginx certbot python3-certbot-nginx \
  htop iotop nvme-cli sysstat curl jq
```

#### /etc/sysctl.d/99-nodedata.conf

```ini
# ClickHouse zorunlu
vm.max_map_count = 262144

# RAM: ML eğitim sırasında swap'a sürüklenmeyi önle
vm.swappiness = 1
vm.overcommit_memory = 1

# Transparent Huge Pages: CH ve NumPy için belirgin kazanım
# (kurulum sonrası elle: echo madvise > /sys/kernel/mm/transparent_hugepage/enabled)

# Ağ tamponu — tracking ingestion + WireGuard CH sorgular
net.core.somaxconn = 65535
net.core.netdev_max_backlog = 65535
net.ipv4.tcp_max_syn_backlog = 65535
net.core.rmem_max = 134217728
net.core.wmem_max = 134217728

# Dosya limitleri
fs.file-max = 1048576
kernel.pid_max = 4194304
```

#### /etc/security/limits.d/99-nodedata.conf

```ini
# Tüm kullanıcılar
* soft nofile 1048576
* hard nofile 1048576
* soft nproc  65536
* hard nproc  65536

# ClickHouse
clickhouse soft nofile 262144
clickhouse hard nofile 262144
clickhouse soft memlock unlimited
clickhouse hard memlock unlimited
```

#### CPU Governor (ML training döneminde tam hız)

```bash
apt install -y cpufrequtils
echo 'GOVERNOR="performance"' > /etc/default/cpufrequtils
systemctl restart cpufrequtils
# Doğrula:
cat /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor
```

#### /etc/fstab — NVMe noatime

NVMe RAID 0 (md3) bağlama seçeneklerine `noatime,nodiratime` ekle — gereksiz atime yazma I/O'sunu kaldırır, NVMe'de marginal ama ücretsiz kazanım:

```bash
# /etc/fstab içinde md3 satırını bul ve options'a ekle:
# defaults,noatime,nodiratime
# Örnek:
# /dev/md3  /  ext4  defaults,noatime,nodiratime  0  1

# Yeniden mount etmeden aktif etmek için:
mount -o remount,noatime,nodiratime /
```

> **Not:** Sistemin `relatime` ile kurulmuş olması halinde `noatime` ek kazanım sağlar; `nodiratime` dizin erişim zamanı güncellemelerini de engeller.

#### Transparent Huge Pages

```bash
# /etc/rc.local veya systemd oneshot service olarak:
echo madvise > /sys/kernel/mm/transparent_hugepage/enabled
echo defer+madvise > /sys/kernel/mm/transparent_hugepage/defrag
```

---

### 7.3 SSH Sertleştirme

```bash
# /etc/ssh/sshd_config değişiklikleri
sed -i 's/^#\?PermitRootLogin.*/PermitRootLogin no/' /etc/ssh/sshd_config
sed -i 's/^#\?PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config
sed -i 's/^#\?PubkeyAuthentication.*/PubkeyAuthentication yes/' /etc/ssh/sshd_config
sed -i 's/^#\?MaxAuthTries.*/MaxAuthTries 3/' /etc/ssh/sshd_config

systemctl reload sshd

# Doğrula (mevcut bağlantıyı kesme, yeni terminal ile test et):
ssh -o PasswordAuthentication=no nodeData "echo ok"
```

---

### 7.4 WireGuard

#### 1. Key Üretimi (nodeData üzerinde)

```bash
wg genkey | tee /etc/wireguard/nodedata_private.key | wg pubkey > /etc/wireguard/nodedata_public.key
chmod 600 /etc/wireguard/nodedata_private.key
cat /etc/wireguard/nodedata_public.key   # → secrets.env'e yaz: nodedata_pubkey=...
```

**Public key'i lokaldeki `secrets.env`'e ekle:**
```
nodedata_pubkey=<yukarıdaki çıktı>
```

#### 2. /etc/wireguard/wg0.conf (nodeData)

```ini
[Interface]
Address    = 10.10.0.10/24
ListenPort = 51820
PrivateKey = <nodedata_private.key içeriği>
PostUp     = iptables -A FORWARD -i wg0 -j ACCEPT; iptables -t nat -A POSTROUTING -o wg0 -j MASQUERADE
PostDown   = iptables -D FORWARD -i wg0 -j ACCEPT; iptables -t nat -D POSTROUTING -o wg0 -j MASQUERADE

# node1 — Gravelines, aynı DC
[Peer]
PublicKey           = iNHTjgnM4qYDE1KN7E7irdzK8feL1KvJIyQKZnlKBXU=
AllowedIPs          = 10.10.0.1/32
Endpoint            = 193.70.46.74:51820
PersistentKeepalive = 25

# node2 — PG replica, Stalwart, backup
[Peer]
PublicKey           = QaXHmUSjuRTGgzEboNrfGMcE3UM2SOqCeKM620xLcxg=
AllowedIPs          = 10.10.0.2/32
Endpoint            = 135.125.223.43:51820
PersistentKeepalive = 25

# node3 — LiveKit
[Peer]
PublicKey           = d1fHXNLagBjw6WhoogtkaIrPFhRj2lX1e3eW35GYRVs=
AllowedIPs          = 10.10.0.3/32
Endpoint            = 51.75.74.124:51820
PersistentKeepalive = 25

# node4 — LiveKit
[Peer]
PublicKey           = YlL1fVRlyTSaRE8UybBxxhnm/Rxm0yLlChb+PXTJ+X0=
AllowedIPs          = 10.10.0.4/32
Endpoint            = 135.125.175.223:51820
PersistentKeepalive = 25

# node5 — Staging
[Peer]
PublicKey           = Oawv8S0HhJOCqgl4znnf58Zk0FFNPCu464no9rkWoQY=
AllowedIPs          = 10.10.0.5/32
Endpoint            = 45.146.252.165:51820
PersistentKeepalive = 25

# node6 — AI proxy
[Peer]
PublicKey           = tcsUAOeJAQbJfVGXuEmO2x9EeB1irfJawiIQG+gDzxA=
AllowedIPs          = 10.10.0.6/32
Endpoint            = 5.249.165.10:51820
PersistentKeepalive = 25

# node101 — offsite backup
[Peer]
PublicKey           = F+jt5OziPM8OkSc7kRggUVFraRh6jJ30SryGE82KcAY=
AllowedIPs          = 10.10.0.101/32
Endpoint            = 195.206.234.142:51820
PersistentKeepalive = 25

# nodeMonitor — Loki/Grafana/Uptime Kuma (endpoint yok, o bağlanır)
[Peer]
PublicKey           = BlXEtl9dMmyg2zdpSqqDKdHkelBQKG4Xug5MOfKOYTs=
AllowedIPs          = 10.10.0.99/32
PersistentKeepalive = 25
```

#### 3. WireGuard Başlatma

```bash
systemctl enable --now wg-quick@wg0
wg show   # peer listesi ve handshake zamanlarını gösterir
```

#### 4. Mevcut Node'lara nodeData Peer Ekleme

Her mevcut node'da (node1, node2, node3, node4, node5, node6, node101, nodeMonitor) çalıştırılır:

```bash
# /etc/wireguard/wg0.conf sonuna ekle:
cat >> /etc/wireguard/wg0.conf << 'EOF'

# nodeData — ClickHouse, ARQ worker, tracking
[Peer]
PublicKey           = <nodedata_pubkey>
AllowedIPs          = 10.10.0.10/32
Endpoint            = 51.91.14.87:51820
PersistentKeepalive = 25
EOF

# Çalışan WireGuard'a hot-reload (restart gerekmez):
wg addconf wg0 <(wg-quick strip /etc/wireguard/wg0.conf | grep -A4 "nodeData" | head -5)
# veya basit yöntem:
systemctl restart wg-quick@wg0
```

**Lokaldeki paralel komut (tüm node'lar tek seferde):**

```bash
# ADR §13 deploy akışına göre teqlif-restart değil, sadece WireGuard için:
NODEDATA_PUBKEY="<nodedata_pubkey>"
for node in node1 node2 node3 node4 node5 node6 node101; do
  ssh $node "
    cat >> /etc/wireguard/wg0.conf << 'WGEOF'

[Peer]
PublicKey           = ${NODEDATA_PUBKEY}
AllowedIPs          = 10.10.0.10/32
Endpoint            = 51.91.14.87:51820
PersistentKeepalive = 25
WGEOF
    systemctl restart wg-quick@wg0
    echo \$(hostname): \$(wg show wg0 | grep -A2 'nodeData\|51.91')
  " &
done
wait
```

#### 5. Bağlantı Doğrulama

```bash
# nodeData'dan tüm node'lara ping:
for ip in 10.10.0.1 10.10.0.2 10.10.0.3 10.10.0.4 10.10.0.5 10.10.0.6 10.10.0.99 10.10.0.101; do
  ping -c1 -W2 $ip && echo "$ip OK" || echo "$ip FAIL"
done

# node1'den nodeData CH portuna erişim (Faz 1 sonunda):
ssh node1 "curl -s http://10.10.0.10:8123/ping"  # → "Ok."
```

---

### 7.5 CrowdSec

> **Kural:** fail2ban yasak — tüm node'larda CrowdSec. Backup/data node'lar için `linux + sshd` collection yeterli.

```bash
# Kurulum
curl -s https://packagecloud.io/install/repositories/crowdsec/crowdsec/script.deb.sh | bash
apt install -y crowdsec crowdsec-firewall-bouncer-iptables

# nodeData için koleksiyonlar (sadece linux + sshd — canlı trafik node'ları gibi değil)
cscli collections install crowdsecurity/linux
cscli collections install crowdsecurity/sshd

# Bouncer config: /etc/crowdsec/bouncers/crowdsec-firewall-bouncer.yaml
# mode: iptables (varsayılan)

systemctl enable --now crowdsec
systemctl enable --now crowdsec-firewall-bouncer

# Doğrula
cscli decisions list   # boş olmalı başlangıçta
cscli alerts list
```

---

### 7.6 ClickHouse Kurulumu & Optimizasyonu

#### Kurulum

```bash
curl -fsSL 'https://packages.clickhouse.com/rpm/lts/repodata/repomd.xml.key' \
  | gpg --dearmor -o /usr/share/keyrings/clickhouse.gpg
echo "deb [signed-by=/usr/share/keyrings/clickhouse.gpg] \
  https://packages.clickhouse.com/deb stable main" \
  > /etc/apt/sources.list.d/clickhouse.list
apt update && apt install -y clickhouse-server clickhouse-client
```

Config dosyaları: `deploy/scale/V2.1/nodeData/resources/clickhouse/`

#### RAM Tahsisi (31 GB toplam)

| Servis | Rezerv | Açıklama |
|--------|--------|----------|
| ClickHouse server | **18 GB** | `max_server_memory_usage` |
| ARQ Worker | 10 GB | `MemoryMax` systemd |
| teqlif-tracking | 3 GB | `MemoryMax` systemd |
| OS + buffers | 2 GB | — |
| **Toplam** | **33 GB** | Swap 8GB tampon — aynı anda tüm max değerler dolmaz |

#### config.d/teqlif.xml — Donanıma Özel Değerler

```xml
<clickhouse>
    <listen_host>127.0.0.1</listen_host>
    <listen_host>10.10.0.10</listen_host>
    <http_port>8123</http_port>
    <tcp_port>9000</tcp_port>

    <!-- RAM: 18GB server sınırı (ARQ+tracking için 13GB bırak) -->
    <max_server_memory_usage>19327352832</max_server_memory_usage> <!-- 18 GB -->

    <!-- Mark + uncompressed cache: L3=8.3MB küçük, cache RAM'de tutulur -->
    <mark_cache_size>5368709120</mark_cache_size>       <!-- 5 GB -->
    <uncompressed_cache_size>8589934592</uncompressed_cache_size> <!-- 8 GB -->

    <!-- NVMe RAID 0: agresif background merge (HDD'de 4'tü) -->
    <background_pool_size>8</background_pool_size>
    <background_merges_mutations_concurrency_ratio>2</background_merges_mutations_concurrency_ratio>
    <!-- effective pool = 16 -->

    <merge_tree>
        <!-- NVMe: küçük part eşiğini düşür, daha hızlı merge -->
        <min_bytes_for_wide_part>10485760</min_bytes_for_wide_part>  <!-- 10 MB -->
        <min_rows_for_wide_part>512000</min_rows_for_wide_part>
        <number_of_free_entries_in_pool_to_execute_mutation>7</number_of_free_entries_in_pool_to_execute_mutation>
        <number_of_free_entries_in_pool_to_execute_optimize_entire_partition>14</number_of_free_entries_in_pool_to_execute_optimize_entire_partition>
    </merge_tree>

    <!-- max_connections: tracking + node1 + node2 backup eş zamanlı -->
    <max_connections>256</max_connections>

    <logger>
        <level>warning</level>
        <log>/var/log/clickhouse-server/clickhouse-server.log</log>
        <errorlog>/var/log/clickhouse-server/clickhouse-server.err.log</errorlog>
        <size>1000M</size>
        <count>7</count>
    </logger>

    <storage_configuration>
        <disks>
            <backups>
                <type>local</type>
                <path>/project/teqlif/backups/clickhouse/</path>
            </backups>
        </disks>
    </storage_configuration>
    <backups>
        <allowed_disk>backups</allowed_disk>
        <allowed_path>/project/teqlif/backups/clickhouse/</allowed_path>
    </backups>
</clickhouse>
```

#### users.d/teqlif.xml — Profil Değerleri

```xml
<profiles>
    <default>
        <max_memory_usage>4294967296</max_memory_usage>  <!-- 4 GB -->
        <max_threads>8</max_threads>
        <max_execution_time>60</max_execution_time>
        <log_queries>1</log_queries>
    </default>
    <teqlif>
        <!-- Pre-compute sorguları: 12GB / tüm sorgular: 16GB -->
        <max_memory_usage>12884901888</max_memory_usage>
        <max_memory_usage_for_all_queries>17179869184</max_memory_usage_for_all_queries>
        <max_threads>8</max_threads>
        <max_execution_time>3600</max_execution_time>
        <log_queries>1</log_queries>
    </teqlif>
</profiles>
```

#### CH v26 Kullanıcı Yönetimi (SQL ile — users.xml readonly)

> **Kritik:** ClickHouse 26.x'te `users.xml` read-only tanımlardır. Kullanıcılar ve şifreler SQL ile (`CREATE USER`) oluşturulur. `access_management=1` default user'da zorunlu.

**Adım 1 — default user'da access_management aktif et** (`users.d/default.xml`):

```xml
<users>
    <default>
        <password_sha256_hex><nodedata_ch_default_password_sha256></password_sha256_hex>
        <networks>
            <ip>127.0.0.1</ip>
        </networks>
        <access_management>1</access_management>
        <named_collection_control>1</named_collection_control>
    </default>
</users>
```

**Adım 2 — teqlif kullanıcısı ve database SQL ile oluştur:**

```bash
# CH başladıktan sonra (127.0.0.1 — TCP üzerinden)
clickhouse-client -h 127.0.0.1 --password "<nodedata_ch_default_password>" << 'SQL'

-- Database
CREATE DATABASE IF NOT EXISTS teqlif_prod_analytics;

-- Kullanıcı (şifre secrets.env'den)
CREATE USER IF NOT EXISTS teqlif
  IDENTIFIED WITH sha256_hash BY '<nodedata_ch_teqlif_password_sha256>'
  HOST IP '127.0.0.1', IP '10.10.0.0/24';

-- Profile
ALTER USER teqlif SETTINGS
  max_memory_usage = 12884901888,
  max_memory_usage_for_all_queries = 17179869184,
  max_threads = 8,
  max_execution_time = 3600,
  log_queries = 1;

-- Yetkiler
GRANT SELECT, INSERT, CREATE TABLE, DROP TABLE, ALTER TABLE,
      CREATE VIEW, DROP VIEW, TRUNCATE
  ON teqlif_prod_analytics.* TO teqlif;

GRANT BACKUP ON *.* TO teqlif;

-- Doğrula
SHOW USERS;
SHOW GRANTS FOR teqlif;
SQL
```

**Adım 3 — Tabloları oluştur:**

Tablolar `sync_pg_to_clickhouse` task'ı tarafından `CREATE TABLE IF NOT EXISTS` ile oluşturulur. Manuel oluşturma gerekmez; ancak migration (§11) RESTORE yapılırsa tablolar zaten gelir.

#### CH Başlatma ve Doğrulama

```bash
systemctl enable --now clickhouse-server
# Servis sağlığı:
systemctl status clickhouse-server
# Ping:
curl http://127.0.0.1:8123/ping   # → "Ok."
# WireGuard üzerinden node1'den erişim testi (Faz 1 doğrulama):
ssh node1 "curl -s http://10.10.0.10:8123/ping"
```

---

### 7.7 Proje Dizin Yapısı (teqlif)

Çok-proje tasarımı: her proje `/project/{proje_adı}/` altında izole.

```
/project/
└── teqlif/                              # teqlif proje kökü
    ├── config/
    │   └── .env.production              # nodeData'ya özgü env (secrets dahil)
    ├── backups/
    │   └── clickhouse/                  # CH BACKUP hedefi — 2775 clickhouse:tucibeyin
    ├── data/
    │   ├── models/                      # eğitilmiş ML modelleri (.pkl, .npy, .joblib)
    │   │   ├── bpr/
    │   │   ├── kmeans/
    │   │   ├── churn/
    │   │   └── als/
    │   └── cache/                       # batch ara çıktılar (silinebilir)
    ├── logs/
    │   ├── worker/                      # ARQ worker log redirect
    │   └── tracking/                    # teqlif-tracking log redirect
    └── tmp/                             # batch job geçici dosyalar

/var/www/teqlif.com/                     # monorepo clone (git pull ile senkron)
├── backend/
│   └── app/
├── .venv/                               # Python virtualenv
└── faiss/                               # FAISS index (rebuild_faiss_index_task yazar)
```

**Dizin oluşturma:**

```bash
mkdir -p /project/teqlif/{config,backups/clickhouse,data/models/{bpr,kmeans,churn,als},data/cache,logs/{worker,tracking},tmp}
chown -R tucibeyin:tucibeyin /project/teqlif
# Clickhouse backup dizinine CH yazabilmeli:
chown tucibeyin:clickhouse /project/teqlif/backups/clickhouse
chmod 2775 /project/teqlif/backups/clickhouse
```

---

### 7.8 Python Ortamı

#### Git Clone & Virtualenv

```bash
# Monorepo clone
mkdir -p /var/www
cd /var/www
git clone git@github.com:tucibeyin/teqlif.git teqlif.com
chown -R tucibeyin:tucibeyin /var/www/teqlif.com

# Python venv (sistem Python kullanma — izole)
cd /var/www/teqlif.com
python3 -m venv .venv
source .venv/bin/activate

# Bağımlılıklar
pip install --upgrade pip
pip install -r backend/requirements.txt

# FAISS dizini
mkdir -p /var/www/teqlif.com/faiss
```

#### GitHub Deploy Key (nodeData için)

```bash
# nodeData'da ayrı deploy key üret (read-only repo erişimi için)
ssh-keygen -t ed25519 -C "tucibeyin@nodeData" -f /home/tucibeyin/.ssh/github_nodedata -N ""
cat /home/tucibeyin/.ssh/github_nodedata.pub
# → GitHub repo Settings → Deploy keys → Add key (Allow write access: NO)
```

`~/.ssh/config` (nodeData üzerinde):

```
Host github.com
    HostName github.com
    User git
    IdentityFile /home/tucibeyin/.ssh/github_nodedata
    IdentitiesOnly yes
```

#### Git Pull (deploy akışı)

nodeData'ya `teqlif-restart` komutunu eklenecek — ADR §13 workflow'una dahil edilir. Worker yeniden başlatmadan önce `git pull` yapılır:

```bash
# /usr/local/bin/teqlif-restart içine nodeData için:
cd /var/www/teqlif.com && git pull --ff-only
systemctl restart teqlif-worker teqlif-tracking
```

---

### 7.9 teqlif-tracking Servisi

#### FastAPI Modülü

Tracking servisi `backend/app/tracking/` altına eklenir. Node1'deki endpoint'lerle aynı path'leri expose eder:

| Endpoint | Tablo |
|----------|-------|
| `POST /api/analytics/track` | `user_events` |
| `POST /api/analytics/interaction` | `user_events` / `feed_analytics` |
| `POST /api/analytics/interactions/batch` | `feed_analytics` |
| `POST /api/analytics/track-search` | `search_events` |

**Kimlik doğrulama:** JWT decode-only (DB sorgusu yok), `SECRET_KEY` env'den.

**Buffer:** `asyncio.Queue`, 500ms veya 500 event flush. CH yazma hatası → DLQ: Redis `ch_dlq:tracking:{table}`.

#### teqlif-tracking.service

```ini
[Unit]
Description=teqlif Tracking Service (nodeData)
After=network.target clickhouse-server.service
Requires=network.target

[Service]
Type=simple
User=tucibeyin
Group=tucibeyin
WorkingDirectory=/var/www/teqlif.com/backend
EnvironmentFile=/project/teqlif/config/.env.production
ExecStart=/var/www/teqlif.com/.venv/bin/uvicorn app.tracking.main:app \
    --host 127.0.0.1 \
    --port 8300 \
    --workers 2 \
    --log-level warning
Restart=always
RestartSec=10
LimitNOFILE=1048576

MemoryHigh=2G
MemoryMax=3G
OOMPolicy=kill

StandardOutput=append:/project/teqlif/logs/tracking/access.log
StandardError=append:/project/teqlif/logs/tracking/error.log

[Install]
WantedBy=multi-user.target
```

```bash
systemctl enable --now teqlif-tracking
systemctl status teqlif-tracking

# Lokal test:
curl -s http://127.0.0.1:8300/health   # → {"status":"ok"}
```

---

### 7.10 ARQ Worker & ML Optimizasyonu

#### Env Değişkenleri (.env.production)

```env
# ML: 4 fiziksel core, HT'yi CH'a bırak
OMP_NUM_THREADS=4
OPENBLAS_NUM_THREADS=4
MKL_NUM_THREADS=4
NUMEXPR_NUM_THREADS=4

# FAISS: index yolu nodeData lokal
FAISS_INDEX_DIR=/var/www/teqlif.com/faiss

# ML model çıktı dizini
ML_MODELS_DIR=/project/teqlif/data/models
```

#### teqlif-worker.service (nodeData versiyonu)

```ini
[Unit]
Description=teqlif ARQ Worker (nodeData — batch queue)
After=network.target clickhouse-server.service
Requires=network.target

[Service]
Type=simple
User=tucibeyin
Group=tucibeyin
WorkingDirectory=/var/www/teqlif.com/backend
EnvironmentFile=/project/teqlif/config/.env.production
ExecStart=/var/www/teqlif.com/.venv/bin/python -m arq app.worker.WorkerSettings
Restart=always
RestartSec=30
LimitNOFILE=1048576

# RAM: 10GB max (CH 18GB + tracking 3GB + OS 2GB = 31GB)
MemoryHigh=8G
MemoryMax=10G
OOMPolicy=kill

# CPU: ML training sırasında OS starvation'ı önle
CPUWeight=512          # default=1024, CH'a öncelik bırak

StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
```

#### Worker Config Parametreleri (app/worker.py)

```python
# nodeData WorkerSettings için override edilecek:
max_jobs = 8           # 4 core × 2 HT — async I/O bound işler için yeterli
job_timeout = 7200     # 2 saat — ML eğitim süre aşımı koruması
health_check_interval = 30
```

**Ağır ML job'lar (BPR, KMeans, churn) seri çalışmalı** — aynı anda iki CPU-bound training job CPU'yu paylaşırsa ikisi de yavaşlar. ARQ queue'da bunlar `max_jobs=1` olan ayrı bir queue'da çalıştırılabilir (ilerleyen fazda):

```python
queue=["batch_ml"]    # CPU-bound training
queue=["batch_io"]    # CH sorgu + Redis push (I/O bound, paralel olabilir)
```

### 7.11 nginx & SSL

**Rol:** Sadece `teqlif-tracking` için TLS termination + reverse proxy. ClickHouse/ARQ/ML'in nginx'e ihtiyacı yok.

#### Kurulum

```bash
apt install -y nginx certbot python3-certbot-nginx
```

#### Site Config

`/etc/nginx/sites-available/teqlif-tracking`:

```nginx
server {
    listen 80;
    server_name tracking.teqlif.com;
    # Certbot bu bloğu otomatik düzenler; manuel değiştirme
}
```

İlk config'i oluşturduktan sonra certbot çalıştırılır — 443 bloğunu ve SSL direktiflerini otomatik ekler:

```bash
certbot --nginx -d tracking.teqlif.com --non-interactive --agree-tos -m tucibeyin@gmail.com
```

#### Certbot Sonrası Nihai Config

Certbot'un yazdığı yapı (referans — elle düzenleme gerekmez):

```nginx
server {
    listen 80;
    server_name tracking.teqlif.com;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl;
    server_name tracking.teqlif.com;

    ssl_certificate     /etc/letsencrypt/live/tracking.teqlif.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/tracking.teqlif.com/privkey.pem;
    include             /etc/letsencrypt/options-ssl-nginx.conf;
    ssl_dhparam         /etc/letsencrypt/ssl-dhparams.pem;

    # Gerçek IP'yi tracking servisine ilet (mobil analytics için önemli)
    proxy_set_header X-Real-IP      $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header Host            $host;

    # Büyük tracking batch'leri için body limit
    client_max_body_size 1m;

    location / {
        proxy_pass http://127.0.0.1:8300;
        proxy_read_timeout 10s;
        proxy_connect_timeout 5s;
    }
}
```

#### Site Aktifleştirme

```bash
ln -s /etc/nginx/sites-available/teqlif-tracking /etc/nginx/sites-enabled/
nginx -t          # config doğrula
systemctl reload nginx
```

#### Otomatik Yenileme

Debian 13'te certbot systemd timer kurulumla birlikte gelir:

```bash
systemctl status certbot.timer    # active (waiting) olmalı
certbot renew --dry-run           # renewal simülasyonu — ilk kurulum sonrası çalıştır
```

Timer her gün iki kez dener, 90 günlük sertifikayı 30 gün kala yeniler. Bakım gerekmez.

#### Deployment Config Dosyası

`deploy/scale/V2.1/nodeData/resources/nginx/teqlif-tracking` — template olarak repoda tutulur, certbot direktifleri placeholder olarak işaretlenir.

### 7.12 Firewall (UFW)

```bash
ufw default deny incoming
ufw allow 22/tcp          # SSH
ufw allow 51820/udp       # WireGuard
ufw allow 443/tcp         # nginx — tracking.teqlif.com
ufw allow 80/tcp          # Certbot ACME challenge + HTTP→HTTPS redirect
# CH (8123/9000) sadece WireGuard üzerinden — public'e kapalı
ufw enable
ufw status verbose        # kuralları doğrula
```

---

### 7.13 node_exporter & teqlif-agent (Monitoring)

#### node_exporter

```bash
# Versiyon: nodeMonitor ve diğer node'larla tutarlı olsun
NODE_EXPORTER_VERSION="1.8.2"
wget "https://github.com/prometheus/node_exporter/releases/download/v${NODE_EXPORTER_VERSION}/node_exporter-${NODE_EXPORTER_VERSION}.linux-amd64.tar.gz"
tar xzf node_exporter-*.tar.gz
mv node_exporter-*/node_exporter /usr/local/bin/
chmod +x /usr/local/bin/node_exporter

# systemd service
cat > /etc/systemd/system/node_exporter.service << 'EOF'
[Unit]
Description=Prometheus node_exporter
After=network.target

[Service]
Type=simple
User=nobody
ExecStart=/usr/local/bin/node_exporter \
  --web.listen-address=10.10.0.10:9100 \
  --collector.filesystem.mount-points-exclude='^/(sys|proc|dev|host|etc)($$|/)' \
  --collector.diskstats
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

systemctl enable --now node_exporter
# WireGuard üzerinden nodeMonitor'e açık, public'e kapalı (UFW yok — WG subnet zaten kısıtlı)
```

**nodeMonitor Prometheus config'e eklenecek** (`/etc/prometheus/prometheus.yml` üzerinde):

```yaml
  - job_name: 'nodedata'
    static_configs:
      - targets: ['10.10.0.10:9100']
        labels:
          instance: 'nodeData'
```

#### teqlif-agent (Telegram infra bot)

```bash
# Diğer node'lardaki kurulumla aynı:
mkdir -p /etc/teqlif-agent

cat > /etc/teqlif-agent/env << 'EOF'
TELEGRAM_BOT_TOKEN=<secrets.env → TELEGRAM_BOT_TOKEN>
TELEGRAM_CHAT_ID=<secrets.env → TELEGRAM_CHAT_ID>
EOF
chmod 600 /etc/teqlif-agent/env

# Agent binary — teqlif-restart ile diğer node'lardan kopyalanabilir
# veya monorepo'dan build edilir

systemctl enable --now teqlif-agent
```

#### THP Systemd Service (Kalıcı Ayar)

`/etc/rc.local` güvenilmez; systemd oneshot service daha sağlam:

```bash
cat > /etc/systemd/system/thp-disable.service << 'EOF'
[Unit]
Description=Set Transparent Huge Pages to madvise
After=local-fs.target

[Service]
Type=oneshot
ExecStart=/bin/sh -c 'echo madvise > /sys/kernel/mm/transparent_hugepage/enabled'
ExecStart=/bin/sh -c 'echo defer+madvise > /sys/kernel/mm/transparent_hugepage/defrag'
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
EOF

systemctl enable --now thp-disable
# Doğrula:
cat /sys/kernel/mm/transparent_hugepage/enabled   # [madvise] görmeli
```

#### sysctl uygulama

```bash
sysctl --system   # /etc/sysctl.d/99-nodedata.conf dahil tüm dosyaları yükler
# Doğrula:
sysctl vm.swappiness vm.max_map_count net.core.somaxconn
```

---

## 8. node1 ↔ nodeData ↔ node2 İlişkisi

```
node1 (core)
├─ app: FastAPI, PG primary, Redis, MinIO
├─ tracking buffer (backend-side events) → nodeData CH via WireGuard
└─ ARQ WorkerCritical — node1'de KALIR (teqlif.service'e bağlı, hızlı SLA)

nodeData (data)
├─ ClickHouse prod (NVMe, 10.10.0.10:8123)
├─ ARQ Worker batch jobs (maintenance window 00:00-06:30 UTC)
├─ teqlif-tracking (public: tracking.teqlif.com:443)
└─ ML training (FAISS, BPR, KMeans, churn model)

node2 (backup + mail)
├─ PG replica (10.10.0.2:5432)
├─ Stalwart mail
└─ Backup deposu → clickhouse_backup nodeData'dan alır
```

### 8.1 Kritik Bağlantılar

| Bağlantı | Protokol | Yön | Açıklama |
|----------|----------|-----|----------|
| nodeData → node1 PG | TCP 5432 (WG) | nodeData→node1 | ARQ batch jobs PG okuma/yazma |
| nodeData → node1 Redis | TCP 6379 (WG) | nodeData→node1 | ARQ job kuyruk, sonuç cache |
| node1 → nodeData CH | TCP 8123 (WG) | node1→nodeData | Flush loop CH yazma |
| node2 → nodeData CH | TCP 8123 (WG) | node2→nodeData | clickhouse_backup (BACKUP DATABASE) |
| nodeMonitor → nodeData | TCP 9100 (WG) | nodeMonitor→nodeData | node_exporter metrics |

### 8.2 PG Erişimi (nodeData için)

`pg_hba.conf` (node1) eklenmesi gereken satır:
```
host teqlif_db teqlif 10.10.0.10/32 scram-sha-256
```

---

## 9. nodeData Çalışma Modeli & Maintenance Window

### 9.1 Temel Prensip: "Gün boyu pişir, sabah sun"

nodeData live traffic serve etmez — kısıtlama yok. CPU/RAM/disk son damlasına kadar kullanılır.

```
nodeData (gün boyu)                         node1 (gün boyu)
────────────────────────────────────        ────────────────────────────
06:30 UTC sonrası:                          Dün gece hazırlanan veriden serve eder.
  Tracking verisi topla (anlık, 7/24)       CH'a GİTMEZ.
  PG'den günün verisini sync et             Redis pre-computed key'lerden okur:
  ML model eğit (CPU yoğun, kısıtsız)         ch:hesitations:{user_id}
  FAISS index yeniden kur                      ch:stream_eng:{user_id}
  Analytics aggregate et                       ch:audience:{listing_id}
  Pre-compute Redis key'lerini hazırla         ch:seller_stats:{user_id}
                                               ch:hot_leads:{listing_id}
00:00-05:00 UTC:                               ch:ds_suggest:{host_id}
  Bugünkü veriye son ML pass                  (25h TTL — bir sonraki push'a kadar geçerli)
  Tüm pre-computed key'leri Redis'e push
  node1'e "yeni veri hazır" sinyali gönder

05:00-05:30 UTC:                            05:15 UTC:
  node2 CH backup + offsite sync            Yeni Redis key'leri aktif → taze veri
  Temizlik (cleanup tasks)
```

**node1 graceful degradation:** Redis miss olursa (yeni kullanıcı / TTL henüz dolmamış)
→ CH'a fallback sorgusu yapar (WireGuard ~1ms, aynı DC). Tamamen kopuk kalmaz.

---

### 9.2 Mevcut Schedule (node1 ağırlıklı, kısıtlı)

```
00:00 UTC  daily_financial_reconciliation   node1
01:50 UTC  sync_pg_to_clickhouse            node1 → node2 CH (HDD, 1.81 MB/s)
02:30 UTC  compute_analytics_cache          node1 → node2 CH (HDD)
04:30 UTC  rebuild_faiss_index              node1 — app ile CPU rekabeti
05:00+ UTC ML training                      node1 — app ile CPU/RAM rekabeti
06:30 UTC  Maintenance window biter
```

---

### 9.3 Hedef Schedule (nodeData 24/7, kısıtsız)

nodeData'da maintenance window kavramı yok — tüm gün çalışır. Saat sırası optimum kaynak kullanımına göre dizayn edildi.

```
── node1'de KALAN işler ──────────────────────────────────────────────────────
00:00 UTC  daily_financial_reconciliation   node1  (PG transaction)
00:05 UTC  reset_monthly_withdrawal_quota   node1  (ayın 1'i, PG)
02:15 UTC  release_pending_earnings         node1  (PG transaction)
08:00 UTC  process_churn_and_airdrop        node1  (PG + push notification)
08:10 UTC  deactivate_expired_listings      node1  (PG)
08:20 UTC  delete_expired_inactive_listings node1  (PG)
08:30 UTC  hesitation_retarget             node1  (PG + push notification)
11:00 UTC  notify_subscription_expiry       node1  (PG + push)
11:15 UTC  notify_pending_referral_bonuses  node1  (PG + push)
09:00/13:00 update_tcmb_rates              node1  (external API)
*/15 min   check_expired_pro_users         node1  (PG, staleness kritik)

── nodeData işleri ───────────────────────────────────────────────────────────
06:40 UTC  sync_pg_to_clickhouse           nodeData → CH local
           (node2 backup biter bitmez başlar, taze PG verisi)

07:00 UTC  ── ML TRAINING BLOĞU BAŞLAR (CPU yoğun, AVX-512) ──────────────────
07:00 UTC  train_bpr_task                  nodeData  (Pzt/Çar/Cum)
07:00 UTC  run_ml_training_pipeline_task   nodeData  (Pazar)
07:30 UTC  train_kmeans_cold_start_task    nodeData  (Çarşamba)
07:30 UTC  train_churn_model_task          nodeData  (Pazartesi)

09:00 UTC  ── ANALYTICS & AGGREGATION BLOĞU ──────────────────────────────────
09:00 UTC  compute_analytics_cache         nodeData  → Redis
09:30 UTC  precompute_premium_user_analytics nodeData → Redis
10:00 UTC  compute_seller_badges           nodeData
10:00 UTC  calculate_user_budgets          nodeData
10:00 UTC  compute_trust_scores            nodeData

11:00 UTC  ── KULLANICI MODELLEME BLOĞU ────────────────────────────────────────
11:00 UTC  compute_user_interests          nodeData  → Redis/PG
11:00 UTC  compute_trending_categories     nodeData  → Redis
11:30 UTC  compute_user_condition_prefs    nodeData
11:30 UTC  compute_trending_listings       nodeData  → Redis

12:00 UTC  rebuild_faiss_index             nodeData  → /var/www/teqlif.com/faiss/
12:30 UTC  optimize_notification_timing    nodeData
12:30 UTC  populate_foryou_feed            nodeData  → Redis (sabah çalışması 15:55'e kayıyor)

13:00 UTC  ── CPU BACKFILL BLOĞU (uzun sürer, CPU doldurur) ───────────────────
13:00 UTC  nsfw_backfill                   nodeData
13:00 UTC  backfill_listing_embeddings     nodeData

── Haftalık temizlik (nodeData, Pazartesi-Pazar kendi gününde) ───────────────
(cleanup_old_analytics, cleanup_old_user_interactions, vb. — saatleri korunur)

── YENİ: Pre-compute bloğu (her gün) ─────────────────────────────────────────
22:00 UTC  precompute_user_hesitations     nodeData → Redis ch:hesitations:{user_id}
22:30 UTC  precompute_listing_audience     nodeData → Redis ch:audience:{listing_id}
23:00 UTC  precompute_user_stream_eng      nodeData → Redis ch:stream_eng:{user_id}
23:30 UTC  precompute_seller_analytics     nodeData → Redis ch:seller_stats:{user_id}
23:45 UTC  precompute_hot_leads            nodeData → Redis ch:hot_leads:{listing_id}
23:50 UTC  precompute_direct_sale_suggest  nodeData → Redis ch:ds_suggest:{host_id}

── Gece push & backup ────────────────────────────────────────────────────────
00:00 UTC  push_data_version_signal        nodeData → Redis teqlif:data_version
           (node1 bu signal'i görünce yeni key'leri aktif sayar)
00:10 UTC  cleanup_old_impressions         nodeData
00:30 UTC  cleanup_old_stream_chat_messages nodeData
00:30 UTC  cleanup_old_media_messages      nodeData
00:30 UTC  cleanup_old_analytics           nodeData  (Pzt)
...diğer cleanup'lar...

── node2 backup (node2 üzerinde çalışır, nodeData'dan veri çeker) ────────────
03:00 UTC  pg_dump                         node2
03:20 UTC  clickhouse_backup               node2 ← nodeData'ya BACKUP DATABASE atar
03:40 UTC  redis_backup                    node2
05:30 UTC  minio_backup                    node2
06:00+ UTC loki/uptime/config backups     node2
06:30 UTC  offsite_sync → node101          node2
```

---

### 9.4 nodeData Kaynak Kullanım Profili

| Zaman (UTC) | CPU | RAM | Disk I/O | Ağ |
|-------------|-----|-----|----------|----|
| 06:40-07:00 | 30% | 8GB | Yüksek (CH write) | Orta (PG→CH) |
| 07:00-09:00 | **90%** | 20-25GB | Orta | Düşük |
| 09:00-13:00 | 50-70% | 15GB | Yüksek (CH read) | Düşük |
| 13:00-22:00 | 40-60% | 10GB | Orta | Düşük |
| 22:00-00:00 | 30% | 8GB | Orta (CH read) | **Yüksek** (Redis push) |
| 00:00-06:30 | 20% | 5GB | Yüksek (CH backup) | Orta |

**Hiçbir zaman diliminde idle kalmaz.**

---

### 9.5 Pre-compute Redis Key Şeması

```
ch:hesitations:{user_id}      → list[{item_id, event_type, last_seen, price}]  TTL: 25h
ch:stream_eng:{user_id}       → dict[stream_id → engagement_score]             TTL: 25h
ch:audience:{listing_id}      → list[user_id]                                  TTL: 25h
ch:seller_stats:{user_id}     → dict[metric → value]                           TTL: 25h
ch:hot_leads:{listing_id}     → list[{user_id, signal, score}]                 TTL: 25h
ch:ds_suggest:{host_id}       → {suggested_price, avg_cr, avg_demand, ...}     TTL: 25h
ch:listing_stream_corr:{uid}  → list[listing_category]                         TTL: 25h
teqlif:data_version           → {date, pushed_at, task_count}                  TTL: 30h
```

**TTL = 25h:** Bir sonraki push (~24h sonra) gerçekleşmeden önce expire olmaz. Eğer nodeData bir gün çalışmazsa node1 otomatik fallback ile CH'a sorgu atar.

---

### 9.6 node1 Kod Değişikliği Şeması

Mevcut her CH sorgusu şu patterne dönüşür:

```python
# Mevcut (doğrudan CH):
ch = await get_clickhouse_client()
result = await ch.query("SELECT ... FROM user_events WHERE user_id = ...")

# Yeni (Redis önce, CH fallback):
redis = await get_redis()
cached = await redis.get(f"ch:hesitations:{user_id}")
if cached:
    return json.loads(cached)
# Miss: nodeData henüz push etmemiş veya yeni kullanıcı → CH'a fallback
ch = await get_clickhouse_client()
result = await ch.query(...)   # ~1ms WireGuard, aynı DC
```

---

### 9.7 schedule.yaml / ARQ Queue Stratejisi

**Yaklaşım — Ayrı ARQ queue:**
- nodeData worker: `queue=["batch"]`
- node1 worker: `queue=["default"]`
- Batch task'lar `@job(queue="batch")` decorator ile işaretlenir
- Yeni pre-compute task'lar `queue=["batch"]` ile eklenir
- `schedule.yaml`'a node bazlı yeni saat değerleri yazılır (§9.3 tablosuna göre)

---

## 10. Secrets Planı

### 10.1 secrets.env Eklemeleri

`deploy/scale/V2.1/secrets.env`'a eklenecek bölüm (şifreler zaten üretildi ve eklendi):

```
# ── ClickHouse (nodeData — prod) ──────────────────────────────────────────────
nodedata_ch_teqlif_password=<bakın: secrets.env>
nodedata_ch_teqlif_password_sha256=<bakın: secrets.env>
nodedata_ch_default_password=<bakın: secrets.env>
nodedata_ch_default_password_sha256=<bakın: secrets.env>
```

### 10.2 nodeData .env.production İçeriği (Anahtarlar)

```env
DATABASE_URL=postgresql+asyncpg://teqlif:<teqlif_db_password>@10.10.0.1:5432/teqlif_db
REDIS_URL=redis://:<core_redis_pass>@10.10.0.1:6379/0
CLICKHOUSE_HOST=localhost
CLICKHOUSE_PORT=8123
CLICKHOUSE_DB=teqlif_prod_analytics
CLICKHOUSE_USER=teqlif
CLICKHOUSE_PASSWORD=<nodedata_ch_teqlif_password>
SECRET_KEY=<secret_key>  # tracking JWT doğrulaması için
MINIO_ENDPOINT=http://10.10.0.1:9000
```

### 10.3 node1 .env.production Değişikliği

```diff
- CLICKHOUSE_HOST=10.10.0.2
+ CLICKHOUSE_HOST=10.10.0.10
  CLICKHOUSE_PASSWORD=<nodedata_ch_teqlif_password>  # yeni şifre
```

---

## 11. ClickHouse Veri Migrasyonu

### 11.1 Strateji

CH veri kaybı yaşanmaz çünkü `sync_pg_to_clickhouse` PG'den yeniden doldurabilir. Yine de tarihsel veri taşınır: `BACKUP DATABASE` → rsync → `RESTORE`.

### 11.2 Adımlar

```bash
# 1. node2'de backup al
clickhouse-client --host 127.0.0.1 -q \
  "BACKUP DATABASE teqlif_prod_analytics TO Disk('backups', 'migration_to_nodedata.zip')"

# 2. Backup dosyasını nodeData'ya kopyala (WireGuard üzerinden)
rsync -avz --progress \
  node2:/project/teqlif/backups/clickhouse/migration_to_nodedata.zip \
  nodeData:/project/teqlif/backups/clickhouse/

# 3. nodeData'da restore
clickhouse-client --host 127.0.0.1 -q \
  "RESTORE DATABASE teqlif_prod_analytics FROM Disk('backups', 'migration_to_nodedata.zip')"

# 4. Doğrula
clickhouse-client --host 127.0.0.1 -q \
  "SELECT table, sum(rows) FROM system.parts \
   WHERE database='teqlif_prod_analytics' GROUP BY table"
```

---

## 12. Geçiş Planı (Adımlar)

Sistem şu an canlıda. Tüm geçiş sıfır kesintili.

### Faz 1 — nodeData Altyapı (Kesintisiz)

- [ ] WireGuard kurulumu ve mesh'e ekleme
- [ ] UFW firewall kuralları
- [ ] ClickHouse kurulum ve konfigürasyon
- [ ] `teqlif_prod_analytics` database ve tabloları oluştur
- [ ] Veri migrasyonu: node2 → nodeData BACKUP/RESTORE
- [ ] node1'den test: `10.10.0.10:8123` erişimi doğrula
- [ ] Monorepo clone + Python venv

### Faz 2 — ClickHouse Geçişi (node1 ~30s restart)

- [ ] node1 `.env.production` → `CLICKHOUSE_HOST=10.10.0.10`
- [ ] `sudo teqlif-restart` (sadece node1)
- [ ] 30s bekle — flush loop yeni CH'a yazıyor mu logdan kontrol et
- [ ] nodeData CH'da yeni satırlar geliyor mu doğrula

### Faz 3 — ARQ Worker Taşıması (Maintenance window'da)

- [ ] nodeData'da `teqlif-worker.service` kur ve başlat (`queue=batch`)
- [ ] Batch task'lara `@job(queue="batch")` ekle
- [ ] Bir maintenance window boyunca ikisi paralel (doğrulama)
- [ ] node1 worker'dan batch task'ları kaldır

### Faz 4 — Tracking Servisi (Kesintisiz, mobil update sonrası)

- [ ] `tracking.teqlif.com` DNS kaydı (Cloudflare DNS-only)
- [ ] nodeData'da nginx + Let's Encrypt
- [ ] `teqlif-tracking.service` kur
- [ ] `backend/app/tracking/` modülü yaz
- [ ] Staging'de test
- [ ] Mobil client `TRACKING_HOST` dart define ekle + prod release

### Faz 5 — node2 ClickHouse Temizliği (Opsiyonel)

- [ ] node2 CH servisini durdur ve disable et
- [ ] CH veri dizinini arşivle veya sil
- [ ] node2 kazanımı: ~4GB RAM, ~yüzlerce GB disk

---

## 13. Kararlar & Notlar

| # | Konu | Karar |
|---|------|-------|
| 1 | ARQ WorkerCritical nodeData'ya taşınacak mı? | ✅ **node1'de kalır** — `BindsTo=teqlif.service`, hızlı SLA |
| 2 | nodeData monitoring | ✅ **§7.13** — node_exporter + teqlif-agent + nodeMonitor Prometheus |
| 3 | nodeData backup stratejisi | ✅ **§9.3** — node2 `clickhouse_backup` nodeData'ya `BACKUP DATABASE` atar (03:20 UTC) |
| 4 | `tracking.teqlif.com` subdomain | ✅ **Onaylandı** — Cloudflare DNS-only, Let's Encrypt |
| 5 | `feed_analytics` toplu insert tracking servisine taşınacak mı? | ⏳ İleride değerlendirilebilir; şimdilik node1'den gelir |
| 6 | Mobil client Flutter değişiklikleri | ✅ **Tamamlandı** — `AppConfig.trackingUrl`, fallback node1, `release.json` TRACKING_HOST |
| 7 | fail2ban vs CrowdSec | ✅ **CrowdSec** — §7.5, linux+sshd collection |
| 8 | WireGuard pubkey | ⚠️ **nodeData'da üretilecek** — §7.4 Adım 1, `secrets.env`'e `nodedata_pubkey` eklenecek |
