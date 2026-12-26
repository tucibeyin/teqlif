# teqlif V2.1 — Mimari Dokümanı

---

## 1. Node Envanteri

| Node | WG IP | Public IP | Tip | Sağlayıcı / Lokasyon | Rol |
|------|-------|-----------|-----|----------------------|-----|
| node1 | 10.10.0.1 | 193.70.46.74 | Bare metal | OVH Gravelines FR | Core — PG, Redis, MinIO, App |
| node2 | 10.10.0.2 | 135.125.223.43 | Bare metal | OVH Saarbrücken DE | Backup + Mail |
| node3 | 10.10.0.3 | 51.75.74.124 | KVM VPS | OVH Frankfurt DE | LiveKit Streaming #1 |
| node4 | 10.10.0.4 | 135.125.175.223 | KVM VPS | OVH Frankfurt DE | LiveKit Streaming #2 |
| node5 | 10.10.0.5 | 45.146.252.165 | KVM VPS | ZAP Münster DE | Staging + AI Secondary |
| node6 | 10.10.0.6 | 5.249.165.10 | KVM VPS | ZAP Virginia US | AI Primary (Gemini) |
| nodeMonitor | 10.10.0.99 | 94.16.105.135 | KVM VPS | Netcup Karlsruhe DE | Merkezi İzleme (Prometheus + Loki + Alertmanager + Uptime Kuma; Grafana on-demand) |
| node101 | 10.10.0.101 | 195.206.234.142 | KVM VPS | DELUXHOST Kerkrade NL | Offsite Felaket Kurtarma (Restic REST Server, 1 TB HDD) |
| **nodeData** | **10.10.0.10** | **51.91.14.87** | **Bare metal** | **OVH Gravelines FR** | **ClickHouse (NVMe), teqlif-tracking ingestion, Lambda ARQ worker** |
| streaming-N | 10.10.0.20+ | - | KVM VPS | herhangi | LiveKit Streaming #N (plug-and-play) |

---

## 2. Communication Architecture

### 2.1 Fiziksel Bağlantı

```
İnternet
  │
  ├── Cloudflare CDN/Proxy
  │     └── api.teqlif.com → node1:443 (API trafiği)
  │
  ├── Cloudflare DNS Only (direkt)
  │     ├── uploads.teqlif.com → node1:443 (MinIO media)
  │     ├── live1.teqlif.com   → node3:443 (LiveKit WebRTC)
  │     └── live2.teqlif.com   → node4:443 (LiveKit WebRTC)
  │
  ├── Cloudflare DNS Only (direkt)
  │     └── tracking.teqlif.com → nodeData:443 (teqlif-tracking event ingestion)
  │
  └── Direkt (dahili)
        └── WireGuard mesh 10.10.0.0/24
```

### 2.2 Sanal Ağ (WireGuard Mesh)

- **Protokol:** WireGuard UDP, port 51820 (istisna: node5 port **443** — Zap-Hosting DDoS filtresi OVH kaynaklı UDP 51821'i engelliyor; UDP 443/QUIC geçiyor)
- **Subnet:** 10.10.0.0/24
- **Topoloji:** Full mesh — her node diğer tüm node'lara P2P tünel
- **Şifreleme:** ChaCha20-Poly1305 (WireGuard yerleşik)
- **Sabit node'lar:** 10.10.0.1–10.10.0.6 (node1–6), 10.10.0.10 (nodeData), 10.10.0.99 (nodeMonitor)
- **Streaming pool:** 10.10.0.20–10.10.0.50 (plug-and-play)

```
node1 ←──────────────────────────────────── node2
  │ ↖                                          ↑
  │   ╲                                        │
  │    node3 ────────────────────────────────→ │
  │    node4 ────────────────────────────────→ │
  │    node5 ────────────────────────────────→ │
  │    node6 ────────────────────────────────→ │
  │    nodeData (10.10.0.10) ───────────────→ │
  └──→ streaming-N (10.10.0.20+) ───────────→ │
```

### 2.3 Servis Erişim Noktaları

| Servis | Dinlediği arayüz | Port | Erişim |
|--------|-----------------|------|--------|
| FastAPI (node1) | 127.0.0.1 | 8000 | nginx üzerinden |
| PostgreSQL (node1) | 127.0.0.1 + 10.10.0.1 | 5432 | WG mesh (node2 backup) |
| PgBouncer (node1) | 127.0.0.1 + 10.10.0.1 | 6432 | WG mesh |
| Redis core (node1) | 127.0.0.1 + 10.10.0.1 | 6379 | WG mesh (tüm node'lar) |
| MinIO (node1) | 0.0.0.0 | 9000/9001 | nginx + WG |
| LiveKit (node3/4) | 0.0.0.0 | 7880/7881/443 | İnternet + WG |
| LiveKit staging (node5) | 127.0.0.1 | 7890 | nginx proxy → live-staging.teqlif.com |
| TURN staging (node5) | 0.0.0.0 | 5349/tcp, 3478/udp, relay 55000-60000/udp | İnternet — DNS only (live-staging.teqlif.com) |
| AI Proxy (node5/6) | 0.0.0.0 | 8001 | WG mesh |
| ClickHouse (nodeData) | 127.0.0.1 + 10.10.0.10 | 8123/9000/9363 | WG mesh — 8123 HTTP, 9000 native backup, 9363 Prometheus |
| ClickHouse (node5) | 127.0.0.1 | 8123/9000 | staging dahili — WG mesh'e kapalı |
| teqlif-tracking (nodeData) | 0.0.0.0 | 443 | İnternet (nginx → tracking.teqlif.com, DNS Only) |
| Prometheus (nodeMonitor) | 10.10.0.99 | 9090 | WG mesh |
| Grafana (nodeMonitor) | 10.10.0.99 | 3000 | WG mesh |
| Loki (nodeMonitor) | 10.10.0.99 | 3100 | WG mesh (Promtail) |
| Alertmanager (nodeMonitor) | 127.0.0.1 | 9093 | nodeMonitor dahili |
| Uptime Kuma (nodeMonitor) | 10.10.0.99 | 3001 | WG mesh |
| node-exporter (tüm node'lar) | WG arayüzü | 9100 | WG mesh (Prometheus scrape) |

---

## 3. Integration Architecture

### 3.1 API Katmanı

```
Mobil/Web İstemci (Production)
  │
  ├── REST API  → POST/GET/PATCH https://api.teqlif.com/v1/...
  ├── WebSocket → wss://api.teqlif.com/ws/...
  ├── Media     → https://uploads.teqlif.com/...
  └── LiveKit   → wss://live1.teqlif.com (node3) / wss://live2.teqlif.com (node4)

Mobil/Web İstemci (Staging — node5)
  │
  ├── REST API  → https://api-staging.teqlif.com/v1/...
  ├── WebSocket → wss://api-staging.teqlif.com/ws/...
  ├── Media     → https://staging.uploads.teqlif.com/...
  └── LiveKit   → wss://live-staging.teqlif.com (node5:7890)
```

- **Auth:** JWT (HS256, `secret_key` node1'de)
- **Rate limit:** nginx (Cloudflare WAF + nginx limit_req)
- **SSL termination:** nginx (Cloudflare origin cert)

### 3.2 Servisler Arası İletişim

| Kaynak | Hedef | Protokol | Amaç |
|--------|-------|----------|------|
| FastAPI | PostgreSQL | asyncpg (TCP) | ORM sorguları |
| FastAPI | Redis core | aioredis (TCP) | Cache, session, ARQ queue |
| FastAPI | MinIO | S3 API (HTTP) | Presigned URL üretimi |
| FastAPI | AI Proxy | HTTP | AI özellik çağrıları |
| FastAPI | LiveKit | LiveKit SDK | Room token üretimi |
| ARQ Worker | Redis core | aioredis | Job queue |
| ARQ Worker | PostgreSQL | asyncpg | analytics_events buffer yazma (aktif saatlerde) |
| ARQ Worker (node1) | ClickHouse (nodeData) | clickhouse-connect (HTTP/8123) | Gece batch sync (01:50 UTC, `sync_pg_to_clickhouse_task`) |
| ARQ Worker (nodeData) | ClickHouse (nodeData) | clickhouse-connect (HTTP/8123) | Lambda pre-compute 00:05–00:50 UTC → Redis `lambda:*` |
| teqlif-tracking (nodeData) | ClickHouse (nodeData) | clickhouse-connect (HTTP/8123) | Tracking event buffer flush (her 30s) |
| Mobile client | teqlif-tracking (nodeData) | HTTPS | Direct event ingestion (tracking.teqlif.com) |
| LiveKit (node3/4) | Redis core (node1) | TCP 6379 | Node koordinasyonu |
| AI Proxy (node5/6) | Groq/Gemini API | HTTPS | LLM çağrıları |
| Promtail (tüm node'lar) | Loki (nodeMonitor 10.10.0.99:3100) | HTTP Push | Log iletimi |
| Prometheus (nodeMonitor) | node-exporter :9100 (tüm node'lar) | HTTP Scrape | Metrik toplama |
| Uptime Kuma (nodeMonitor) | HTTP/TCP (tüm uç noktalar) | HTTP/TCP Probe | Uptime & health |
| pg_receivewal (node2) | PG (node1) | Replication protocol | WAL stream |
| Metrics Agent (tüm node'lar) | Redis core (node1) | TCP 6379 WG | Servis sağlığı + kaynak metrik yazma + Telegram alert |

### 3.3 Harici Servis Entegrasyonları

| Servis | Amaç | Kimlik doğrulama |
|--------|------|-----------------|
| Cloudflare | CDN, DDoS, DNS | API Token |
| LiveKit Cloud | WebRTC SFU | API Key/Secret |
| Groq API | LLM (AI proxy) | API Key |
| Google Gemini | LLM (AI proxy, US) | API Key |
| Stalwart SMTP | E-posta gönderimi (aiosmtplib → mail.teqlif.com:465) | SMTP Credentials |
| Apple APNS | iOS push bildirimi | AuthKey .p8 |
| Firebase FCM | Android push bildirimi | Service Account JSON |
| Google OAuth | Sosyal giriş | Client ID/Secret |
| Cloudflare Turnstile | CAPTCHA | Site/Secret Key |
| Sentry | Hata izleme | DSN |
| Telegram Bot API | AlertManager (Metrics Agent) | Bot Token + Chat ID |

### 3.4 AI Proxy Failover Zinciri

```
FastAPI (node1)
  │
  ├── Primary  → node6:8001 (Virginia, Gemini kısıtsız)
  │     │ başarısız olursa
  └── Fallback → node5:8001 (Münster EU, Groq + Gemini limitli)
```

### 3.5 Dağıtık Metrics Agent + AlertManager

Her node'da `teqlif-metrics-agent.service` olarak çalışır (`backend/scripts/edge_metrics_agent.py`).

**Görevleri:**
- Yerel servislerin sağlık kontrolü (HTTP ping + systemd unit durumu)
- CPU / RAM / Disk kaynak metrikleri
- Tüm metrikleri Redis core'a (node1 `10.10.0.1:6379`) yazar → EdgeOrchestrator buradan okur

**AlertManager (gömülü):**
- Servis durumu değişiminde (DOWN / kurtarıldı) Telegram bildirimi
- Kaynak eşik aşımında Telegram uyarısı: CPU >%90, RAM >%90, Disk >%85
- İlk döngüde baseline alır — restart sonrası false positive yok
- Servis alertleri: 5 dk cooldown; kaynak alertleri: 30 dk cooldown
- Config: `.env.metrics-agent` → `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`

**Not:** nodeMonitor'deki Prometheus Alertmanager (port 9093, 127.0.0.1'de çalışır) ayrı bir bileşendir — Prometheus kural tabanlı alertler için. Metrics Agent AlertManager ise servis/kaynak bazlı anlık bildirim içindir.

### 3.5b Dağıtık Küme Ajanı — teqlif-agent (CRDT Gossip Mesh)

Her node'da `teqlif-agent.service` olarak çalışır (`/opt/teqlif-agent/agent.py`). `teqlif-metrics-agent` ile paralel çalışır; farklı katmanı kapsar.

**Mimari:**
- **SQLite CRDT veritabanı** — Her node'da yerel SQLite (LWW semantic); network bölünmesine karşı dayanıklı
- **HTTP Gossip Mesh** — Her node diğer node'larla HTTP üzerinden senkronize olur (60s cycle); Redis veya merkezi koordinatör gerektirmez
- **Lider seçimi** — Her node'da öncelik (priority) puanı; en yüksek öncelikli erişilebilir node lider olur; lider Telegram alertleri gönderir

**Veri kaynakları:**
- ARQ worker'lar job tamamlandığında `HSET teqlif:agent:job_ok <job_name> <iso_ts>` yazar → watchdog modülü Redis'ten okuyarak SQLite'a yazar
- `schedule.yaml` dosyasından beklenen job zamanlaması — watchdog_m aşılırsa uyarı üretir
- Gossip ile tüm node'lar birbirinden taze durumu öğrenir

**Modüller:**
- `watchdog.py` — ARQ job sağlığı izleme + Telegram alert (lider node)
- `healer.py` — systemd servisleri izler; `failed` durumunda 10 dk cooldown ile `systemctl restart`
- `gossip.py` — HTTP ile diğer node'lara delta senkronizasyon

**İzlenen servisler (healer):** teqlif.service, teqlif-worker*.service, livekit.service, teqlif-tracking.service, teqlif-agent.service, restic-rest-server.service, crowdsec.service, crowdsec-firewall-bouncer.service (node'da kurulu değilse LoadState=not-found — sessizce atlanır)

**Config:** `deploy/scale/V2.1/teqlif-agent/configs/<node>.yaml` — her node için peer listesi, priority, watched_services

### 3.6 Backup Veri Akışı

```
node1 PostgreSQL ──WAL stream──→ node2 pg_receivewal → /project/teqlif/backups/pg_wal/  [AKTİF ✓ RPO ~1dk]
                                  slot: node2_receivewal | cleanup: günlük 07:15 UTC (pg_archivecleanup, oldest basebackup zinciriyle uyumlu)
node1 PostgreSQL ──pg_dump─────→ node2 /project/teqlif/backups/pg_dump/        (günlük 03:00 UTC)
nodeData CH ──────WG:9000──────→ node2 clickhouse_backup.sh → /project/teqlif/backups/clickhouse/ (günlük 03:20 UTC)
node2 Redis rep. ──BGSAVE──────→ node2 /project/teqlif/backups/redis/          (günlük 03:40 UTC)
node1 MinIO      ──mc mirror───→ node2 /project/teqlif/backups/minio/          (günlük 05:30 UTC)
                                  └─ 3x retry; mirror sonrası PG node2_confirmed_at setler
nodeMonitor      ──rsync────────→ node2 /project/teqlif/backups/loki/          (günlük 06:00 UTC)
nodeMonitor      ──rsync────────→ node2 /project/teqlif/backups/uptime_kuma/   (günlük 06:05 UTC)
nodeMonitor      ──rsync────────→ node2 /project/teqlif/backups/nodemonitor_config/ (günlük 06:10 UTC)
node2 Stalwart   ──tar+gz───────→ node2 /project/teqlif/backups/stalwart/      (günlük 06:15 UTC)
node1 PostgreSQL ──pg_basebackup→ node2 /project/teqlif/backups/pg_basebackup/ (haftalık Paz 08:30 UTC)
```

**Backup Bildirim Katmanı (2026-10-13):** Her backup servisinde `OnFailure=teqlif-backup-failed@%n.service` — hata anında `notify_backup_failed.sh` Telegram bildirim gönderir. İzleme: Katman A (watchdog Redis HSET), Katman B (health.py filesystem yaşı), Katman C (OnFailure= anlık bildirim).

---

## 4. Technology Architecture

### 4.1 node1 — Core

| Katman | Teknoloji | Versiyon |
|--------|-----------|---------|
| OS | Debian 13 Trixie | 6.12 kernel |
| CPU | Intel Xeon E-2236 | 6c/12t, 3.4/4.8GHz |
| RAM | 32GB ECC DDR4 | 2666MHz |
| Disk | 2×512GB NVMe RAID-1 | ~940MB/s 4k |
| Web server | nginx | 1.26.3 |
| App server | uvicorn (ASGI) | 0.x |
| Framework | FastAPI | 0.x |
| Runtime | Python | 3.13 |
| ORM | SQLAlchemy (async) | 2.x |
| DB | PostgreSQL | 17.11 |
| Connection pool | PgBouncer | latest |
| Cache/Queue | Redis | 7.x |
| Object storage | MinIO | RELEASE.2025-09-07T16-13-09Z |
| Task queue | ARQ | latest |
| Process manager | systemd | - |

**Disk layout:**
```
/ (md3, ext4, RAID-1)  — 467GB — OS + tüm servis binary + veri
```

**Kritik OS ayarları:**
- `io_scheduler=none` (NVMe)
- `vm.swappiness=10`
- `vm.dirty_ratio=15`
- `kernel.pid_max=4194304`
- THP = `never`
- `net.core.somaxconn=65535`
- CPU governor = `performance` (`cpu-performance-governor.service` — önceki deployment'ta `powersave` olarak bulundu, düzeltildi)

**nginx Güvenlik (ADR-17 + ADR §65):**
- **Cloudflare Authenticated Origin Pulls (mTLS)** — `include /etc/nginx/cloudflare-origin-pull.conf;`: CF Proxied tüm server bloklarında zorunlu (node1: `teqlif.com`, `api.teqlif.com`; node5: `staging.teqlif.com`, `api-staging.teqlif.com`, `tracking-staging.teqlif.com`). CA: `/etc/ssl/teqlif/cloudflare-origin-pull-ca.crt`. DNS-only domain'ler (`uploads.teqlif.com`, `live1/2.teqlif.com`, `tracking.teqlif.com`) istisna — CF proxy geçmez. (ADR-17)
- **IP Restore** — `include /etc/nginx/cloudflare-real-ip.conf;` (IPv4+IPv6 Cloudflare aralıkları) + `real_ip_header CF-Connecting-IP;` → `$remote_addr` gerçek istemci IP olur. `$http_cf_connecting_ip` doğrudan kullanımı **yasak** (ADR-17).
- **Auth rate limit** — `limit_req zone=auth_limit burst=3 nodelay` (`5r/m`): `/api/auth/(register|verify|login|resend-code|forgot-password|reset-password|change-password|email-change|phone-verify)` uç noktaları brute-force koruması altında. `/refresh` **dahil değil** — JWT yenileme CGNAT'ta tüm aktif oturumların aynı anda çağırdığı endpoint, 5r/m'de meşru kullanıcı oturumları düşer (ADR §65). Genel API (`/api/`) için `api_limit` (50r/s) ayrı.
- **429 rate limit yanıt kodu** — `limit_req_status 429;` + `limit_conn_status 429;` http{} bloğunda tanımlı. Varsayılan 503 `Http5xxRateHigh` Prometheus alert'ini yanlış patlatıyordu (ADR §65).
- **proxy_set_header mirası** — nginx kuralı: `location` bloğunda herhangi bir `proxy_set_header` varsa parent `server` bloğundaki tüm `proxy_set_header` silinir. Her `location` kendi `Host/X-Real-IP/X-Forwarded-For/X-Forwarded-Proto` satırlarını tekrarlar. Aynı kural `add_header` için de geçerli: `/static/` bloğu tüm güvenlik başlıklarını tekrarlar (ADR-17).

**ARQ Worker'lar (ADR §63):**
- 3 ARQ worker (`teqlif-worker`, `teqlif-worker-critical`, `teqlif-worker-video`) `BindsTo=teqlif.service` içermez; yalnızca `After=teqlif.service`. FastAPI yeniden başlatıldığında aktif job'lar kesilmez.

**node-exporter (ADR §64):**
- `/etc/systemd/system/node_exporter.service.d/override.conf` — `--collector.textfile.directory=/var/lib/node_exporter/textfile_collector` flag'i ekler.
- `teqlif-smart-collect.timer` (her 15 dk) → `common/scripts/smart_collect.sh` (root, sudo) → `/var/lib/node_exporter/textfile_collector/smartmon.prom` → node-exporter → Prometheus. İzlenen: NVMe SMART passed, available_spare, percentage_used, media_errors, temperature.

**Uygulama Güvenliği (ADR §66/§67/§68/§69):**
- **ClickHouse Parameterized Query** — `sub_metrics_use_case.py`: f-string CH sorgusu kaldırıldı; `{cats:Array(String)}` + `parameters={"cats": list}` kullanılıyor. İnjection imkânsız.
- **MinIO IDOR Koruması** — Upload path: `listings/{user_id}/{uuid}.ext` (image/thumb), `listings/video/{user_id}/{uuid}.mp4` (video). `UpdateListing` yeni URL'lerin user_id prefix'ine sahip olduğunu doğrular; sahip değilse `ForbiddenException(MEDIA_OWNERSHIP_VIOLATION)` (ADR §66). `app/utils/media.py::owns_upload_url()` utility ile `create_listing` ve `update_listing` her iki command'da image/video URL'leri doğrulanıyor; `..` path traversal reddediliyor (ADR §69).
- **Redis Cache Key Flood** — Analytics endpoint'lerinde (`video_roi`, `gallery_stats`, `video_perf`, `demand_radar`, `sub_insights`) tarih parse işlemi cache key oluşturulmadan önce yapılıyor; geçersiz tarih `400 BadRequest`.
- **scan_iter** — `ai_proxy_client.py`: `r.keys(...)` → `r.scan_iter(...)`, non-blocking.
- **Domain Constants** — `app/constants/listing.py`: `VALID_CATEGORIES` ve `VALID_CONDITIONS` frozenset olarak tek noktada tanımlı. Tüm katmanlar buradan import eder (ADR §67).
- **Auth XSS + OTP** — `_phone_verify_confirm_page`: `action`/`token` → `html.escape`; `/verify`: `hmac.compare_digest` + `verify_fail:{email}` 5-girişim kilidi (ADR §68).
- **DM rate limit** — `/messages/send`: `@limiter.limit("30/minute", key_func=get_user_id_or_ip)` eklendi (ADR §68).
- **Store Notifications DoS** — `StoreNotificationRequest.signedPayload` max 65536 karakter; `@limiter.limit("60/minute")`; JWS format kontrolü (`.` sayısı < 2 ise erken return) (ADR §69).
- **try_amount client bypass** — `PurchaseVerifyRequest` modelinden `try_amount` kaldırıldı; `VerifyPurchaseCommand` her zaman sunucu tarafı `_PRODUCT_TRY_PRICES` tablosuna bakıyor (ADR §69).
- **CSP inline onclick** — `hesabim-page.js`: `onclick="unblockUser(...)"` → `data-username`/`data-user-id` attribute + event delegation `addEventListener('click', ...)` (ADR §69).

---

### 4.2 node2 — Backup + Mail

| Katman | Teknoloji | Versiyon |
|--------|-----------|---------|
| OS | Debian 13 Trixie | 6.12 kernel |
| CPU | Intel Xeon D-2123IT | 4c/8t, 2.2/3.0GHz |
| RAM | 32GB ECC DDR4 | 2400MHz |
| Disk | 2×4TB HDD RAID-1 | ~70MB/s seq, ~440 IOPS (4k random) |
| Log shipper | Promtail | 3.x |
| Mail server | Stalwart | 0.11.8 (TOML mode) |
| Backup PG | pg_receivewal + pg_dump | PG17 tools |
| Backup MinIO | mc (MinIO client) | latest |
| Backup Redis | redis-cli + rdb | - |

**Disk layout:**
```
/ (md3, ext4, RAID-1)  — 3.6TB — OS + tüm servis veri
  ├── /project/teqlif/data/mail/
  ├── /project/teqlif/backups/clickhouse/   ← nodeData CH backup (WG:9000)
  └── /var/backups/
       ├── pg_wal/
       ├── pg_dump/
       ├── redis/
       └── minio/
```

**Kritik OS ayarları:**
- `io_scheduler=mq-deadline` (HDD sıralı yazım)
- `blockdev --setra 8192` (readahead)
- `vm.dirty_ratio=40`
- THP = `never`
- Mount: `noatime,nodiratime`

**node-exporter (ADR §64):**
- `/etc/systemd/system/node_exporter.service.d/override.conf` — `--collector.systemd --collector.systemd.unit-include="stalwart\\.service"` + `--collector.textfile.directory=/var/lib/node_exporter/textfile_collector` flag'leri.
- `teqlif-smart-collect.timer` (her 15 dk) → `common/scripts/smart_collect.sh` → `/var/lib/node_exporter/textfile_collector/smartmon.prom`. İzlenen: HDD SMART passed, reallocated_sector_ct, current_pending_sector, offline_uncorrectable, temperature.

---

### 4.3 node3, node4 — LiveKit Streaming

| Katman | Teknoloji | Versiyon |
|--------|-----------|---------|
| OS | Debian 13 Trixie | 6.12 kernel |
| CPU | 6 vCPU (KVM) | Intel Haswell |
| RAM | 11.4GB | DDR4 |
| Disk | 99GB SSD | ~1GB/s |
| SFU | LiveKit Server | v1.13.7 |
| Flutter SDK | livekit_client | v2.5.4 (pubspec: ^2.3.0) |
| TURN | LiveKit built-in (5349/tcp TLS, 3478/udp) | nginx proxy değil — LiveKit doğrudan dinler |
| Redis client | → node1:6379 | koordinasyon |

**LiveKit Webhook (ADR §65):**
- `webhook.urls: [http://10.10.0.1:8000/api/webhooks/livekit]` — WireGuard üzerinden direkt FastAPI. Önceki `https://www.teqlif.com/api/webhooks/livekit` Cloudflare WAF bağımlıydı; Bot Fight Mode/IP reputation LiveKit IP'lerini engelleyebilirdi. port 8000 node1'de WG-only açık.

**Kritik OS ayarları (UDP-yoğun):**
- `net.core.rmem_max=26214400`
- `net.core.wmem_max=26214400`
- `net.ipv4.ip_local_port_range=10000 65535`
- `net.netfilter.nf_conntrack_max=262144`
- `vm.swappiness=5`
- THP = `never`

**UFW:**
```
22/tcp           SSH
51820/udp        WireGuard
80/tcp           HTTP (nginx → HTTPS redirect, certbot webroot)
443/tcp          nginx (LiveKit WSS proxy → 127.0.0.1:7880)
443/udp          LiveKit RTC UDP (doğrudan, nginx geçmez)
5349/tcp         TURN TLS (LiveKit built-in)
3478/udp         TURN UDP (LiveKit built-in)
50000:60000/udp  WebRTC media + TURN relay
7880/tcp         LiveKit API    (WG only: 10.10.0.0/24)
7881/tcp         LiveKit RTC    (WG only)
6789/tcp         LiveKit Prometheus (WG only: 10.10.0.0/24)
```

---

### 4.4 node5 — Staging + AI Secondary

| Katman | Teknoloji | Versiyon |
|--------|-----------|---------|
| OS | Debian 13 Trixie | 6.12 kernel |
| CPU | 4 vCPU AMD EPYC 7763 | KVM |
| RAM | 7.8GB | DDR4 |
| Disk | 50GB SSD | - |
| nginx | Staging ingress | latest stable |
| Staging stack | PG (5432) + Redis (6379) + MinIO (9100) + CH (8123) + LiveKit (7890) | lokal, izole |
| AI Proxy | uvicorn + FastAPI | port 8001 |

**Kritik OS ayarları:**
- `vm.swappiness=20` (7.8GB kısıtlı)
- `net.core.somaxconn=32768`
- `net.core.rmem_max=8388608` / `wmem_max=8388608` (TURN UDP buffer)
- `net.ipv4.ip_local_port_range=1024 54999` (TURN relay 55000-60000 ephemeral'dan çıkarılır)
- `net.netfilter.nf_conntrack_max=65536`
- THP = `never`

**Staging nginx blokları:**
- `staging.teqlif.com` → FastAPI staging 127.0.0.1:8000 (Cloudflare Proxy)
- `api-staging.teqlif.com` → FastAPI staging 127.0.0.1:8000 (Cloudflare Proxy)
- `staging.uploads.teqlif.com` → MinIO staging :9100 (DNS Only, Let's Encrypt)
- `live-staging.teqlif.com` → LiveKit staging :7890 (DNS Only, Let's Encrypt)
- `10.10.0.5:9182` → metrics-proxy-staging.conf: nginx proxy `/metrics` (WG-only, Prometheus scrape)

**WireGuard:** ListenPort = **443** (Zap-Hosting DDoS filtresi UDP 51820'i engelliyor; UDP 443/QUIC geçiyor)

**UFW:**
```
22/tcp           SSH
80/tcp           HTTP (nginx → HTTPS redirect, certbot webroot)
443/tcp          HTTPS nginx (staging + uploads + live-staging WSS proxy)
443/udp          WireGuard (Zap-Hosting DDoS bypass — UDP 443/QUIC)
5349/tcp         TURN TLS staging (LiveKit built-in, live-staging.teqlif.com)
3478/udp         TURN UDP staging (LiveKit built-in)
55000:60000/udp  TURN relay staging
8001/tcp         AI Proxy  (WG only: 10.10.0.0/24)
9182/tcp         FastAPI staging metrics nginx proxy (WG only: 10.10.0.0/24)
```

---

### 4.5 node6 — AI Primary

| Katman | Teknoloji | Versiyon |
|--------|-----------|---------|
| OS | Debian 13 Trixie | 6.12 kernel |
| CPU | 4 vCPU AMD EPYC 7763 | KVM |
| RAM | 3.8GB | DDR4 |
| Disk | 49GB SSD | - |
| AI Proxy | uvicorn + FastAPI | - |
| LLM | Gemini (kısıtsız, US) + Groq | harici API |

**Kritik OS ayarları:**
- `vm.swappiness=20`
- THP = `never`

**UFW:**
```
22/tcp     SSH
51820/udp  WireGuard
8001/tcp   AI Proxy  (WG only: 10.10.0.0/24)
```

---

### 4.6 nodeData — ClickHouse + Analytics + Tracking

| Katman | Teknoloji | Versiyon |
|--------|-----------|---------|
| OS | Debian 13 Trixie | 6.12 kernel |
| CPU | Intel Xeon D-2123IT | 4c/8t, 2.2/3.0GHz, **AVX-512** |
| RAM | 31GB ECC DDR4 | 2400MHz |
| Disk | 2×512GB NVMe RAID-0 | ~1.08 GB/s 4k mixed (265k IOPS) |
| Public IP | 51.91.14.87 | OVH Gravelines FR |
| WG IP | 10.10.0.10 | - |
| Analitik DB | ClickHouse | 26.x (NVMe, AVX-512 SIMD) |
| Event ingestion | teqlif-tracking (FastAPI) | port 443, tracking.teqlif.com |
| Task queue | ARQ — `WorkerSettingsNodeData` | 16 fonksiyon (lambda + CH buffer + i18n) |
| Gossip | teqlif-agent | priority=8, Redis→node1:6379 |

**Rol:**
- ClickHouse **birincil** analitik node — NVMe sayesinde node2 HDD'ye kıyasla ~30× daha hızlı 4k I/O
- `teqlif-tracking` servisi: mobil client'ten direkt event ingestion (node1 bypass)
- Lambda architecture worker: gece 00:05–00:50 UTC arası 6 pre-compute task → Redis `lambda:*` keys
- CH buffer flush: her 30 saniyede `flush_clickhouse_buffers_task`
- PG yok — `WorkerSettingsNodeData` PG bağımlı job'ları içermez

**Disk layout:**
```
/var/lib/clickhouse/   ← NVMe RAID-0, tüm CH veri
/var/www/teqlif.com/   ← monorepo (git)
/project/teqlif/config/.env.production  ← DATABASE_URL boş, CH + Redis var
```

**Kritik OS ayarları:**
- `io_scheduler=none` (NVMe)
- `vm.swappiness=1` (ML/CH fork patterns için minimize; overcommit=1 ile birlikte)
- `vm.dirty_ratio=20`
- `vm.overcommit_memory=1` (FAISS/numpy fork)
- `vm.max_map_count=524288` (FAISS mmap large index)
- THP = `never`
- TCP BBR congestion control

**UFW:**
```
22/tcp           SSH
51820/udp        WireGuard
80/tcp           HTTP (nginx → HTTPS redirect, Let's Encrypt certbot webroot)
443/tcp          nginx (teqlif-tracking → 127.0.0.1:8001)
8123/tcp         ClickHouse HTTP      (WG only: 10.10.0.0/24)
9000/tcp         ClickHouse native    (WG only — backup protokolü)
9100/tcp         node-exporter        (WG only: Prometheus scrape)
9363/tcp         ClickHouse Prometheus (WG only)
```

---

### 4.7 nodeMonitor — Merkezi İzleme

| Katman | Teknoloji | Versiyon |
|--------|-----------|---------|
| OS | Debian 12 Bookworm | - |
| CPU | 2 vCPU | Netcup KVM |
| RAM | 2GB | DDR4 |
| Disk | 60GB SSD | - |
| Public IP | 94.16.105.135 | Netcup Karlsruhe DE |
| WireGuard IP | 10.10.0.99 | - |
| Metrics | Prometheus | 2.x |
| Dashboard | Grafana | 11.x (bilinçli disabled — şu an ihtiyaç yok; silinmedi, zamanı gelince `sudo systemctl enable --now grafana-server` ile aktif edilir) |
| Log agg. | Loki | 3.x |
| Alerting | Alertmanager | 0.x |
| Uptime | Uptime Kuma | latest |
| Uptime DB | MariaDB | latest |
| Log shipper | Promtail | 3.x |

**Monitoring Stack Mimarisi:**

```
WireGuard mesh (10.10.0.0/24)
  │
  ├── Prometheus :9090  ← scrape node-exporter :9100 (node1–6, nodeData, nodeMonitor, node101, 2gAI hub-and-spoke: nodeDE/nodeAMS/nodeEU/nodeUSA/node102/node103/nodeD/nodeT/nodeM) + uygulama metrikleri: postgres/redis/pgbouncer/fastapi/minio/livekit/clickhouse (31 job)
  │     └── Alertmanager 127.0.0.1:9093 (Telegram alerts)
  │
  ├── Loki :3100         ← Promtail push (tüm node'lardan)
  │
  ├── Grafana :3000      ← Prometheus + Loki datasource  [bilinçli disabled — şu an ihtiyaç yok, silinmedi; aktif etmek için: sudo systemctl enable --now grafana-server]
  │     └── Provisioning: /var/www/teqlif.com/deploy/scale/V2.1/nodeMonitor/config/shared/grafana-provisioning/
  │
  └── Uptime Kuma :3001  ← HTTP/TCP probe (13 monitor)
        └── MariaDB 127.0.0.1:3306
```

**Disk layout:**
```
/opt/monitor/
  ├── shared/
  │   ├── grafana/data/       ← Grafana data + plugins + logs
  │   ├── loki/data/          ← Loki TSDB chunks
  │   ├── prometheus/data/    ← Prometheus TSDB
  │   └── uptime-kuma/        ← Uptime Kuma app + data
  └── teqlif/
      └── alertmanager/data/  ← Alertmanager state

/project/
  ├── shared/config/
  │   ├── grafana.ini                 ← Grafana config (WG bind, provisioning path)
  │   └── uptime-kuma.env             ← MariaDB credentials (600 perm)
  └── teqlif/config/
      ├── prometheus.yml              ← Scrape targets (31 job: node1–6+nodeData+nodeMonitor+node101+2gAI hub-and-spoke+uygulama metrikleri)
      ├── loki.yml                    ← Loki config (retention 30d)
      ├── alertmanager.yml            ← Telegram credentials
      └── alert_rules.yml             ← Prometheus alerting rules
```

**node-exporter (tüm node'larda):**
- Binary: `/usr/local/bin/node_exporter` v1.8.2
- Servis: `deploy/scale/V2.1/common/systemd/node_exporter.service`
- Dinlediği adres: WireGuard IP:9100 (dinamik tespit: `ip -4 addr show wg0`)
- UFW: `allow proto tcp from 10.10.0.0/24 to any port 9100`
- **node1/node2 override** (`/etc/systemd/system/node_exporter.service.d/override.conf`): `--collector.textfile.directory=/var/lib/node_exporter/textfile_collector` — SMART metriklerini `teqlif-smart-collect.timer`'dan okur (ADR §64).

**Alertmanager inhibit_rules (ADR §64):**
- `source_matchers: [alertname="NodeDown"]` → `target_matchers: [severity="warning"]` — yalnızca node tamamen down olduğunda warning'leri susturur. Önceki `severity="critical"` kaynaklı kural kriz sırasında DiskSpaceLow, HighMemory gibi root-cause warning'leri gizliyordu.

**Uptime Kuma Monitörler (17 adet):**

| Grup | Monitor | Tip |
|------|---------|-----|
| Production API | api.teqlif.com/health | HTTP |
| Production API | api.teqlif.com WebSocket | TCP |
| Storage | uploads.teqlif.com/minio/health/live | HTTP |
| Streaming | node3 nginx :443 | TCP |
| Streaming | node4 nginx :443 | TCP |
| Staging | api-staging.teqlif.com/health | HTTP |
| AI Proxy | node6 AI Proxy :8001 | TCP |
| AI Proxy | node5 AI Proxy :8001 | TCP |
| Mail | mail.teqlif.com SMTP :25 | TCP |
| Mail | mail.teqlif.com IMAP :993 | TCP |
| Internal | node1 nginx :80 | TCP |
| Internal | node5 nginx :80 | TCP |
| Internal | nodeMonitor Prometheus :9090 | TCP |
| **nodeData** | **teqlif-tracking (tracking.teqlif.com/health)** | **HTTP** |
| **nodeData** | **ClickHouse HTTP :8123** | **TCP** |
| **nodeData** | **node-exporter :9100** | **TCP** |
| **nodeData** | **crowdsec-cf-sync** | **Push** |

**Grafana override.conf** (nodeMonitor'de, `/etc/systemd/system/grafana-server.service.d/override.conf`):
> **Not:** `grafana-server.service` intentionally **disabled** — on-demand çalıştırılır. Başlatmak için: `sudo systemctl start grafana-server.service`
- `User=tucibeyin`, `Group=tucibeyin`
- `CONF_FILE=/project/shared/config/grafana.ini`
- `cfg:default.paths.bundled_plugins=/usr/share/grafana/plugins-bundled` (Prometheus plugin için zorunlu)
- `/etc/grafana/` dizini `o+rX` izni gerektirir (grafana user'a ait)

**Güvenlik:**
- SSH 2FA: key + şifre (Google Authenticator)
- UFW: sadece 22/tcp + 51820/udp açık; tüm monitoring portları WG-only
- Alertmanager `127.0.0.1:9093` — dışarıya kapalı

**Kritik OS ayarları:**
- `vm.swappiness=20` (2GB kısıtlı)
- THP = `never`

**UFW:**
```
22/tcp     SSH (2FA)
51820/udp  WireGuard
```

---

## 5. Dependency Architecture

### 5.1 Backend (Python) — Temel Bağımlılıklar

| Kütüphane | Amaç |
|-----------|------|
| FastAPI | ASGI web framework |
| SQLAlchemy (async) | ORM |
| asyncpg | PostgreSQL async driver |
| aioredis | Redis async client |
| ARQ | Async task queue |
| Pydantic v2 | Data validation |
| authlib>=1.3.0 | JWT (joserfc migration planned — authlib.jose deprecated) |
| passlib + bcrypt | Şifre hash |
| httpx | Async HTTP client |
| boto3 / aiobotocore | MinIO S3 client |
| livekit-server-sdk | LiveKit room token |
| clickhouse-connect | ClickHouse client (HTTP/8123, async) |
| sentry-sdk | Hata izleme |
| alembic | DB migration |

### 5.2 CI/CD Pipeline (GitHub Actions)

| Workflow | Tetikleyici | İçerik |
|----------|-------------|--------|
| `backend-ci` | push/PR → `main` (backend/ değişince) | ruff lint + ruff format check + pytest |
| `flutter-ci` | push/PR → `main` (mobile/ değişince) | flutter analyze + flutter test |
| `migration-check` | push/PR → `main` | `alembic heads` — tek migration head doğrulama |
| `security-scan` | push → `main` + haftalık (Pazartesi 03:00 UTC) | pip-audit (CVE) + trivy fs scan + gitleaks secret scan |

**security-scan notları:**
- pip-audit: `--ignore-vuln PYSEC-2026-4298 PYSEC-2026-1325` (python-jose/ecdsa upstream fix yok; kütüphane artık kaldırıldı — bu ignore'lar kaldırılabilir)
- trivy: `severity: CRITICAL,HIGH`, `ignore-unfixed: true`, `scan-ref: backend/`
- gitleaks: `gitleaks/gitleaks-action@v2`

### 5.3 3. Taraf Servis Bağımlılıkları

| Servis | Bağımlı node'lar | Kritiklik |
|--------|-----------------|-----------|
| Cloudflare | Tüm (DNS/CDN) | Kritik |
| LiveKit Cloud | node3/4 | Kritik (stream) |
| Groq API | node5/6 | Yüksek (AI) |
| Google Gemini | node6 | Yüksek (AI primary) |
| Stalwart SMTP (node2) | node1 (aiosmtplib) | Orta (e-posta) |
| Apple APNS | node1 | Orta (iOS push) |
| Firebase FCM | node1 | Orta (Android push) |
| Google OAuth | node1 | Orta (sosyal giriş) |
| Sentry | node1/5 | Düşük (izleme) |

---

## 6. Topology Architecture

### 6.1 Ağ Katmanları

```
┌─────────────────────────────────────────────────────────────┐
│  LAYER 1 — İnternet / Cloudflare Edge                                      │
│  teqlif.com, api.teqlif.com → Cloudflare Proxy (prod)                      │
│  staging.teqlif.com, api-staging.teqlif.com → Cloudflare Proxy (staging)   │
│  uploads.teqlif.com, live1/live2.teqlif.com → DNS Only (prod, direkt)      │
│  staging.uploads.teqlif.com, live-staging.teqlif.com → DNS Only (staging)  │
└──────────────────────┬──────────────────────────────────────┘
                       │
┌──────────────────────▼──────────────────────────────────────┐
│  LAYER 2 — Edge / Ingress (node1 nginx)                      │
│  SSL termination, rate limit, routing                        │
│  → /api/* → FastAPI :8000                                    │
│  → /uploads/* → MinIO :9000                                  │
└──────────────────────┬──────────────────────────────────────┘
                       │
┌──────────────────────▼──────────────────────────────────────┐
│  LAYER 3 — Application (node1)                               │
│  FastAPI + ARQ Workers                                       │
│  → PostgreSQL (PgBouncer :6432)                              │
│  → Redis :6379                                               │
│  → MinIO :9000                                               │
│  → AI Proxy (node6 → node5 fallback)                        │
└──────────────────────┬──────────────────────────────────────┘
                       │ WireGuard
        ┌──────────────┼──────────────────────┬──────────┬──────────────────┐
        │              │                      │          │                  │
┌───────▼──────┐ ┌─────▼───────┐ ┌──────────▼──┐ ┌────▼──────────┐ ┌────▼────────────┐
│ LAYER 4a     │ │ LAYER 4b    │ │ LAYER 4c     │ │ LAYER 4d      │ │ LAYER 4e        │
│ Streaming    │ │ AI Proxy    │ │ Backup+Mail  │ │ Monitoring    │ │ Analytics       │
│ node3, node4 │ │ node6, node5│ │ node2        │ │ nodeMonitor   │ │ nodeData        │
│ LiveKit SFU  │ │ Gemini/Groq │ │ Stalwart +   │ │ Prometheus/   │ │ ClickHouse NVMe │
│              │ │             │ │ PG/Redis/    │ │ Loki/Grafana/ │ │ teqlif-tracking │
│              │ │             │ │ MinIO Backup │ │ Uptime Kuma/  │ │ Lambda ARQ      │
│              │ │             │ │              │ │ Alertmanager  │ │                 │
└──────────────┘ └─────────────┘ └─────────────┘ └───────────────┘ └─────────────────┘
```

### 6.2 Veri Akışı Topolojisi

```
Kullanıcı Cihazı
  │
  ├─[API]──────→ Cloudflare ──→ node1:443
  │                                  │
  │                             [nginx]
  │                                  │
  │                             [FastAPI]──→ PG/Redis/MinIO (lokal)
  │                                  │
  │                                  └──→ AI Proxy (node6/5, WG)
  │
  ├─[Media]────→ node1:443 (uploads.teqlif.com, DNS only)
  │
  ├─[Stream]───→ node3:443 (live1.teqlif.com) / node4:443 (live2.teqlif.com)
  │                    │
  │                    └──→ Redis node1:6379 (WG mesh, koordinasyon)
  │
  └─[Tracking]─→ nodeData:443 (tracking.teqlif.com, DNS only)
                      │
                 [teqlif-tracking]──→ ClickHouse buffer (lokal, flush her 30s)
                                            ↑
                              node1 ARQ 01:50: PG analytics_events → CH (batch)
                                            ↓
                              nodeData ARQ 00:05–00:50: CH pre-compute → Redis node1 lambda:*
                              node1   ARQ 02:30–02:45: CH pre-compute → Redis node1 cache:*
```

---

## 7. Configuration Architecture

### 7.0 Multi-Project İzolasyon Modeli

node1 ve node2 çok projeli bare metal. Her proje kendi sandbox'ında çalışır:

```
/project/
├── teqlif/              ← bu proje
│   ├── config/          ← .env.*, redis.conf, livekit.yaml, promtail.yml
│   ├── data/            ← Redis RDB, MinIO object storage
│   │   ├── redis/core/
│   │   └── minio/data/
│   ├── logs/            ← uygulama logları
│   └── backups/         ← node2: pg_dump, pg_wal, redis, minio
│
└── other-project/       ← gelecekteki proje (aynı yapı)
    ├── config/
    ├── data/
    ├── logs/
    └── backups/

/var/www/teqlif.com/     ← monorepo (tüm node'larda)
```

**Bileşen bazlı izolasyon stratejisi:**

| Bileşen | Strateji | Teqlif | Diğer proje |
|---------|----------|--------|-------------|
| Redis | Ayrı instance / port | 6379, `/project/teqlif/data/redis/` | 6383+, `/project/other/data/redis/` |
| MinIO | Ayrı instance / port | 9000, `/project/teqlif/data/minio/` | 9010+, `/project/other/data/minio/` |
| PostgreSQL | Ayrı DB + kullanıcı | DB: `teqlif`, user: `teqlif` | DB: `other`, user: `other` |
| ClickHouse | Ayrı DB + kullanıcı | `teqlif_analytics` | `other_analytics` |
| **nginx** | **/etc/nginx/conf.d/<proje>/ subdirectory** | `/etc/nginx/conf.d/teqlif/` | `/etc/nginx/conf.d/other/` |
| Prometheus | Paylaşımlı + `project` label | `external_labels: {project: teqlif}` | `{project: other}` |
| Loki | Paylaşımlı + tenant ID | `tenant_id: teqlif` (promtail) | `tenant_id: other` |
| Grafana | Organization per project | Org: teqlif | Org: other |
| systemd | Paylaşımlı + isimlendirme | `teqlif-*` | `other-*` |
| WireGuard | Paylaşımlı (altyapı) | — | — |

**nginx izolasyon detayı (ADR-16 + ADR-17):**
```
/etc/nginx/conf.d/
  00-shared/         ← 00-blocklist.conf, 00-default-reject.conf — bootstrap kurar; sync_nginx() DOKUNMAZ
  teqlif/            ← teqlif-restart sync_nginx() tarafından yönetilir
  other-project/     ← diğer projenin kendi restart scripti tarafından yönetilir
```
nginx.conf: `include /etc/nginx/conf.d/*/*.conf;` — bootstrap'ta tek seferlik eklenir.
Repo: `deploy/scale/V2.1/nodeX/resources/nginx/conf.d/<proje>/` → `/etc/nginx/conf.d/<proje>/`
`sync_nginx()` yalnızca kendi projesinin subdirectory'sine dokunur; rollback da izole.

**nginx güvenlik taban çizgisi (ADR-17):**
- **IP Spoofing önlemi:** `real_ip_header CF-Connecting-IP` + `include cloudflare-real-ip.conf` → `$remote_addr` gerçek istemci IP olur. `$http_cf_connecting_ip` doğrudan kullanımı **yasak** — CF başlığı kullanıcı tarafından sahte yazılabilir.
- **Global geo değişkeni:** `geo $global_blocked_ip` — `$teqlif_blocked_ip` değil; namespace çakışmasını önler; her proje aynı değişkeni okur.
- **Default-reject:** `00-shared/00-default-reject.conf` → bilinmeyen Host başlığına port 80: `444`, port 443: `ssl_reject_handshake on` — phishing/taklit sitesi olarak kullanımı engeller.
- **Cloudflare mTLS:** CF Proxied her server bloğunda `include /etc/nginx/cloudflare-origin-pull.conf;` — WAF bypass önler; DNS-only domainlerde gereksiz (zaten gerçek IP gelir).
- **Upstream keepalive:** `proxy_http_version 1.1; proxy_set_header Connection "";` — WS dışı proxy location'larda zorunlu; server seviyesinde `Connection $connection_upgrade` bırakmak keepalive'ı kırar.
- **nginx add_header mirası:** `location` bloğunda herhangi bir `add_header` varsa parent server'daki tüm `add_header` silinir. `/static/` bloğu tüm güvenlik başlıklarını tekrarlar.
- **Yok edilen başlık:** `X-XSS-Protection` — modern tarayıcılarda desteği kaldırıldı, XSS Auditor bazı bypass vektörlerine açıktı.

### 7.1 Config Katmanları

```
secrets.env (lokal makine, git'e girmez)
  │
  ├── bootstrap_nodeX.sh çalıştırılırken SECRETS_FILE ile verilir
  │     └── apply_secrets() → tüm <placeholder>'ları doldurur
  │
  ├── /project/teqlif/config/.env.production  (node1, 600 perm)
  ├── /project/teqlif/config/.env.staging     (node5, 600 perm)
  ├── /project/teqlif/config/redis/redis-core.conf
  ├── /etc/wireguard/wg0.conf                 (sistem seviyesi, 600 perm)
  └── /etc/systemd/system/teqlif-*.service    (sistem seviyesi, zorunlu)
```

### 7.2 Secrets Kategorileri

| Kategori | Örnekler | Kaynak |
|----------|---------|--------|
| Otomatik üretilen | DB/Redis/MinIO şifreleri, JWT key | `openssl rand` |
| Harici panel | LiveKit, APNS, FCM, Google, Groq, Gemini, Sentry | İlgili servis paneli |
| SMTP | Stalwart kullanıcı adı/şifre (mail.teqlif.com:465) | node2 Stalwart admin |
| WireGuard pubkey'ler | nodeX_pubkey | Bootstrap sonrası `cat /etc/wireguard/pubkey` |

### 7.3 Config Dağıtım Akışı

```
1. secrets.env doldur (lokal)
2. scp secrets.env root@<node>:/tmp/teqlif-secrets.env
3. SECRETS_FILE=/tmp/teqlif-secrets.env bash bootstrap_nodeX.sh
4. Bootstrap: apply_secrets() → placeholder'ları doldur → shred secrets
5. Bootstrap sonrası: pubkey topla → secrets.env Bölüm 3'ü tamamla
6. wg_mesh_apply.sh → tüm node'lara pubkey dağıt → WG başlat
```

### 7.4 Plug-and-Play Streaming Config

Yeni streaming node eklemek için tek komut:
```bash
STREAMING_WG_IP=10.10.0.20 \
NEW_NODE_HOST=<ip> \
SECRETS_FILE=./secrets.env \
bash scripts/add_streaming_node.sh
```

Script otomatik:
1. bootstrap_streaming.sh çalıştırır
2. WG pubkey toplar
3. Tüm node'lara yeni peer ekler (`wg set wg0 peer ...`)
4. LiveKit Redis koordinasyonu ile otomatik devreye girer

---

## 8. Network Security

### 8.1 UFW Kuralları — Her Node

| Node | İzin verilen portlar |
|------|---------------------|
| node1 | 22/tcp, 51820/udp, 80/tcp, 443/tcp, WG-only: 5432/6432/6379/9000/8000/9100 |
| node2 | 22/tcp, 51820/udp, 25/tcp, 80/tcp (nginx webmail), 443/tcp (Stalwart ACME), 465/tcp, 993/tcp, WG-only: 9100, 9200/tcp (rehydrate) |
| node3/4 | 22/tcp, 51820/udp, 443/tcp+udp, WG-only: 7880/7881/9100, 50000-60000/udp |
| node5 | 22/tcp, 80/tcp, 443/tcp (nginx), 443/udp (WireGuard), WG-only: 8001/9100/9182 (metrics) |
| node6 | 22/tcp, 51820/udp, WG-only: 8001/9100 |
| nodeMonitor | 22/tcp, 51820/udp — monitoring portları sadece WG-only (3000/3001/3100/9090) |
| nodeData | 22/tcp, 51820/udp, 80/tcp, 443/tcp (nginx → tracking.teqlif.com), WG-only: 8123/9000/9100/9363 |

### 8.2 Güvenlik Katmanları

1. **Cloudflare WAF** — DDoS, bot koruması, IP reputation (API trafiği)
   - **Authenticated Origin Pulls (ADR-17)** — `include /etc/nginx/cloudflare-origin-pull.conf;`: node1 (prod) + node5 (staging) CF Proxied tüm server bloklarında. Cloudflare CA ile imzalanmamış TLS client sertifikasına 400 döner. Direkt IP erişimi Cloudflare WAF'ı bypass edemez. DNS-only domain'ler (`uploads.teqlif.com`, LiveKit) istisna.
2. **nginx rate limiting** — `api_limit` (50r/s) genel API; `auth_limit` (5r/m, burst=3) login/register/forgot-password/OTP uç noktaları (ADR §65 — `/refresh` dahil değil: CGNAT oturum düşürme riski); 429 yanıt kodu (ADR §65)
3. **UFW** — port bazlı erişim kontrolü
4. **WireGuard** — iç servis trafiği şifreli
5. **SSH** — sadece key-based, root girişi kapalı, şifre sadece yerel ağdan
6. **CrowdSec** — brute force koruması (tüm node'larda)
7. **Veri sınırı** — kullanıcı datası sadece EU node'larında (node1-5)
8. **Uygulama katmanı (ADR §66)** — ClickHouse parameterized query (injection yok); MinIO IDOR koruması (`listings/{user_id}/` prefix doğrulama); Redis cache key flood koruması (input validate → key üret); `scan_iter` (non-blocking)

---

## 9. Yüksek Erişilebilirlik ve Failover

### 9.1 Mevcut Durum (V2.1)

| Bileşen | HA Durumu | Açıklama |
|---------|-----------|----------|
| PostgreSQL | **Tek node** (node1) | node2 WAL stream ile kurtarma mümkün, otomatik failover yok. **Not:** node2 HDD (~440 IOPS) — failover hedefi olarak node1 NVMe (~5000 IOPS) performansına ulaşamaz |
| Redis | **Aktif/Standby** (node1+2) | HAProxy + async replica; otomatik failover (bkz. §9.3) |
| MinIO | **Tek node** (node1) | node2 mirror ile kurtarma mümkün |
| LiveKit | **Çift node** (node3+4) | DNS round-robin, birisi düşerse diğeri devam eder |
| AI Proxy | **Çift node** (node5+6) | node6 → node5 failover, kod içinde |
| App server | **Tek node** (node1) | Cloudflare cache ile kısa süreli ayakta kalır |

### 9.2 RTO / RPO

| Senaryo | RTO | RPO |
|---------|-----|-----|
| node1 reboot | ~2 dk | 0 (WAL anlık) |
| node1 tek disk hatası | 0 (software RAID devam eder) | 0 |
| node1 tam çöküş | ~30–60 dk (node2'den WAL+restore) | < 1 dk (WAL streaming) |
| node1 Redis çöküşü | ~30 sn (3 başarısız check × 10 sn) | Son write (async replica gecikmesi) |
| node3 veya node4 çöküşü | 0 (DNS TTL sonrası) | 0 |
| node6 çöküşü | ~5 sn (app retry) | 0 |

**Otomatik PG failover (Patroni):** Bilinçli olarak uygulanmadı. node2'de FastAPI stack çalışmayacağı için Patroni sadece PG'yi promote eder ama servisi ayağa kaldıramaz — eklediği karmaşıklık faydasını karşılamaz. node1 software RAID SSD tam disk arızası riskini zaten minimize ediyor. Manuel failover için bkz. §9.4 ve `runbook.sh` (bkz. §9.5).

### 9.3 Redis HA Mimarisi

```
node3/4: LiveKit  ──→ HAProxy 127.0.0.1:6379 ──→ node1:6379 (veya node2:6379 failover)
node1:   FastAPI/ARQ ──────────────────────────→ Redis 127.0.0.1:6379 (direkt, HAProxy yok)

node3/4 — HAProxy (active):
  ┌────────────────────────┐
  │  balance first         │
  │  → 10.10.0.1:6379 (✅)│
  │  → 10.10.0.2:6379 (⏸) │
  └────────────────────────┘
               │
 ┌─────────────┴─────────────┐
 ↓                           ↓
node1: Redis core          node2: Redis replica
(10.10.0.1:6379)  ─async→ (10.10.0.2:6379)
8GB maxmemory               replicaof node1
AOF+RDB hybrid              save "" (no persistence)
```

**Bileşenler:**
- **HAProxy** (node3/4 — `haproxy.service` active): `127.0.0.1:6379`'u dinler, `balance first` ile node1'i tercih eder; node1 3 kontrolde başarısız olursa node2'ye geçer. **node1'de HAProxy çalışmaz** — FastAPI/ARQ kendi Redis'ine (`127.0.0.1:6379`) direkt bağlanır.
- **Redis replica** (node2): `/etc/redis/redis-replica.conf`, `teqlif-redis-replica.service` ile yönetilir
- **Auto-promote** (node2): `redis-failover.timer` her 10 saniyede çalışır; Redis PING 3 kez başarısız olursa split-brain guard devreye girer: node1 ICMP'ye **yanıt vermiyorsa** → `REPLICAOF NO ONE` + iptables DNAT + Telegram; **yanıt veriyorsa** (sadece Redis process crash) → promote yapılmaz, Telegram uyarısı gönderilir (ADR §62)
- **Geri dönüş**: node1 kurtarıldıktan sonra manuel `REPLICAOF 10.10.0.1 6379` ile yeniden replica yapılır

---

### 9.4 PostgreSQL Manuel Failover Prosedürü

> **Uyarı:** node2 HDD (~440 IOPS) ile node1 NVMe (~5000 IOPS) arasında ciddi performans farkı var. node2'ye failover sırasında yüksek yazma yükünden kaçın — ML batch job'ları ve analytics pipeline'ı kapalı tut. Patroni uygulanmayacak (bkz. §9.2).

**Senaryo: node1 tamamen erişilemez, node2'de pg_receivewal güncel**

> **Önerilen yol:** Aşağıdaki adımları elle çalıştırmak yerine `runbook.sh` kullanın (bkz. §9.5) —
> kurtarma modunu (PITR / DUMP) otomatik seçer, her adımı doğrular ve loglara yazar.

**Mod A — PITR (pg_basebackup + WAL replay, RPO ~1 dk) — TERCİH EDİLEN:**

```bash
# Ön koşul: haftalık pg_basebackup güncel + pg_receivewal aktif WAL segmentleri var
# PITR, fiziksel base backup üzerine WAL replay yapar.
# pg_dump (mantıksal yedek) üzerine WAL uygulanamaz — farklı formatlar.

ssh node2
sudo systemctl stop teqlif-pg-receivewal
# pg_basebackup → PG_DATA'ya aç, WAL segmentlerini staging'e kopyala
# restore_command + recovery.signal → PG başlatınca WAL replay otomatik çalışır
# (Detaylı adımlar runbook.sh §4a'da)
sudo bash /var/www/teqlif.com/deploy/scale/V2.1/node2/resources/scripts/runbook.sh
```

**Mod B — DUMP Fallback (pg_restore, RPO ~24 saat) — pg_basebackup yoksa:**

```bash
# pg_dump mantıksal yedeğini pg_restore ile geri yükler.
# Bu modda WAL replay YAPILMAZ — son dump'tan bu yana olan değişiklikler kaybolur.
# runbook.sh pg_basebackup bulamazsa otomatik bu moda düşer.

ssh node2
sudo bash /var/www/teqlif.com/deploy/scale/V2.1/node2/resources/scripts/runbook.sh
# → "DUMP" modu seçilir; pg_restore tamamlanınca DNS ve uygulama adımlarına geçilir
```

**RTO tahmini:** ~30–60 dk | **RPO:** PITR ~1 dk · DUMP ~24 saat

---

### 9.5 Operasyonel Runbook

#### node1 Tamamen Çevrimdışı

1. **Telegram uyarısını al** (Metrics Agent veya Uptime Kuma)
2. OVH panelinden node1 konsol erişimi dene
3. Soft reboot: `sudo reboot` (SSH erişimi varsa)
4. Hard reboot: OVH Manager → Server → Reboot
5. ~2 dk sonra `sudo teqlif-restart` otomatik çalışır (ExecStartPre → alembic + sync_main → uvicorn)
6. Eğer disk hatası: RAID durumunu kontrol et: `cat /proc/mdstat`
7. **node1 kurtarılamıyorsa:** `ssh node2` → `sudo bash /var/www/teqlif.com/deploy/scale/V2.1/node2/resources/scripts/runbook.sh`
   - PITR modu (pg_basebackup + WAL): RPO ~1 dk
   - Fallback (pg_dump): RPO ~24 saat

#### Redis node1 Çökmesi

1. HAProxy otomatik node2'ye geçer (~30 sn, 3×10 sn check)
2. node2 `redis-failover.timer` → `REPLICAOF NO ONE` → master terfi
3. Telegram bildirimi gelir
4. node1 kurtarıldıktan sonra: `redis-cli -h 10.10.0.2 REPLICAOF 10.10.0.1 6379`

#### LiveKit node3 veya node4 Çökmesi

1. DNS TTL süresi (genellikle 60 sn) sonrası trafik sağlam node'a yönelir
2. Aktif stream'ler kesilir → istemci otomatik yeniden bağlanma dener (30 sn timeout)
3. Çöken node'u OVH'dan yeniden başlat: `sudo teqlif-restart`

#### pg_receivewal WAL Gecikmesi

```bash
# node2'de WAL segment güncelliğini kontrol et
ssh node2
ls -lt /project/teqlif/backups/pg_wal/ | head -3
# Son segment > 5 dk önce ise servisi yeniden başlat
sudo systemctl restart teqlif-pg-receivewal
sudo systemctl status teqlif-pg-receivewal

# node1'de slot durumu
ssh node1
sudo -u postgres psql -At -c "SELECT slot_name, active, pg_size_pretty(pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn)) as lag FROM pg_replication_slots;"
```

#### MinIO Erişim Sorunu (node1)

```bash
# MinIO sağlığını kontrol et
curl -sf http://127.0.0.1:9000/minio/health/live && echo "OK"
# Servis durumu
sudo systemctl status teqlif-minio.service
sudo teqlif-restart
```

---

## 10. Mail Server

### 10.1 Genel Bakış

| Özellik | Değer |
|---------|-------|
| Yazılım | Stalwart Mail Server v1.3.x (Rust, tek binary) |
| Node | node2 (135.125.223.43) |
| Servis adı | `stalwart.service` |
| FQDN | **mail.tucibeyin.com** (proje-nötr altyapı sunucusu — teqlif'e özgü değil) |
| Protokoller | SMTP (25), Submission (465 TLS implicit), IMAPS (993), HTTPS/webmail (443), Mgmt (8080 WG-only) |
| Yönetim | Web admin arayüzü `https://mail.tucibeyin.com/admin/` — OAuth2 |
| Admin API | `http://10.10.0.2:8080` (WireGuard only; Bearer token ile) |
| TLS | Let's Encrypt ACME (tls-alpn-01, port 443 — Stalwart'ın doğrudan sahip olduğu port) |
| Webmail | Stalwart built-in webmail (`mail.tucibeyin.com`); `webmail.teqlif.com` + `webmail.tucibeyin.com` → 301 redirect |
| Config | JSON (`/opt/stalwart/etc/config.json`) + RocksDB (tüm ayarlar DB'de) |
| Depolama | `/opt/stalwart/data/` (RocksDB — mail index + gövde + ayarlar) |
| Backup | `teqlif-mail-backup.timer` — 03:50 UTC, 7 gün |

### 10.2 Mimari

```
İnternet (MTA)
     │  port 25
     ▼
node2: stalwart.service
  ├── SMTP   :25   → gelen mail (MTA-to-MTA)
  ├── Sub    :465  → istemci gönderme (TLS implicit)  [587/STARTTLS kapalı]
  ├── IMAPS  :993  → istemci okuma (TLS implicit)
  ├── HTTPS  :443  → ACME TLS-ALPN-01 + webmail + OAuth2 + yönetim
  ├── POP3S  :995  → (varsayılan, devre dışı bırakılabilir)
  ├── Sieve  :4190 → (ManageSieve, kapalı tutulabilir)
  └── Admin  :8080 → yönetim API (sadece 10.10.0.2 WireGuard)

Port dağılımı:
  Port 443: Stalwart sahip (ACME TLS-ALPN-01 + webmail + OAuth2).
  Port  80: nginx sahip (webmail.teqlif.com + webmail.tucibeyin.com → https://mail.tucibeyin.com 301 redirect).
  Admin :8080: sadece WireGuard (10.10.0.2) üzerinden erişilir.

Dizin yapısı:
  /opt/stalwart/etc/config.json   ← {"@type":"RocksDb","path":"/opt/stalwart/data"}
  /opt/stalwart/etc/.env          ← STALWART_HOSTNAME, STALWART_PUBLIC_URL, recovery modu (repoya girmez)
  /opt/stalwart/data/             ← RocksDB (tüm mail verisi + sistem ayarları + DKIM özel anahtarları)
```

### 10.3 Kurulum Durumu (2026-12-26 tamamlandı)

**Hesaplar (13 hesap — tümü şifreli):**
- teqlif.com: admin, support, noreply, info, destek, teqlif, test
- fikrimdir.com: iletisim
- thevetaris.com: admin, info, support, destek
- tucibeyin.com: me

Şifreler `secrets.env`'de (mail_*_password).

**TLS (ACME — Let's Encrypt, TLS-ALPN-01):**
- mail.tucibeyin.com ✓ (SAN: autoconfig, autodiscover, mta-sts, ua-auto-config), mail.teqlif.com ✓, mail.fikrimdir.com ✓, mail.thevetaris.com ✓ → 90 günlük cert, otomatik yenilenir.

**STALWART_RECOVERY_ADMIN:** Kaldırıldı (`/opt/stalwart/etc/.env`). Admin hesabı DB'de kayıtlı.
Acil kurtarma için: `echo "STALWART_RECOVERY_ADMIN=admin:<şifre>" >> /opt/stalwart/etc/.env` + restart, işten sonra kaldır.

**Yeni kurulumda:**
```bash
# 1. Temiz DB başlat (STALWART_RECOVERY_ADMIN ile)
# 2. SSH tünel: ssh -L 8081:10.10.0.2:8081 node2  # recovery port
# 3. http://localhost:8081/ → OAuth2 device flow ile admin token al
# 4. JMAP API ile domain/hesap/ACME yapılandır
# 5. STALWART_RECOVERY_ADMIN kaldır: sed -i '/STALWART_RECOVERY_ADMIN/d' /opt/stalwart/etc/.env
# 6. restart et
```

### 10.4 Güvenlik Katmanları

| Katman | Mekanizma |
|--------|-----------|
| Ağ | UFW: sadece 25/443/465/993 açık (587/STARTTLS kapalı) |
| Brute force | Stalwart dahili brute-force koruması + CrowdSec (linux+sshd) |
| Kimlik doğrulama | SMTP AUTH zorunlu (open relay yok); web/IMAP OAuth2 |
| Şifreleme (transit) | TLS 1.2+ zorunlu; 465/993 implicit TLS |
| MTA bütünlüğü | SPF + DKIM + DMARC (her domain için) |
| Gelen spam | Stalwart dahili spam filtresi + greylisting |
| Admin erişimi | WireGuard (10.10.0.0/24) ile kısıtlı; OAuth2 Bearer token |
| IP kara liste | Spamhaus DNSBL dahili entegrasyon |

### 10.5 Multi-Domain Yönetimi

Yönetim web arayüzü `https://mail.tucibeyin.com/admin/` — OAuth2 ile giriş yapılır.
API erişimi için OAuth2 `device_code` akışı ile Bearer token alınır (1 saat ömür).

SSH tüneli açarak recovery portuna erişim (Mac'ten):
```bash
ssh -L 8081:10.10.0.2:8081 node2   # recovery port (sadece STALWART_RECOVERY_ADMIN aktifken)
# Tarayıcı: http://localhost:8081/
```

Desteklenen domain'ler:
- **tucibeyin.com** — altyapı sahibi (server hostname, proje-nötr)
- **teqlif.com** — teqlif uygulaması
- **fikrimdir.com** — fikrimdir projesi
- **thevetaris.com** — thevetaris projesi

### 10.6 DNS Kayıtları — Mevcut Durum (2026-12-26)

Stalwart v1.3.2 her domain için 2 DKIM imzası oluşturur: Ed25519 + RSA.
Selector şablonu: `v{version}-{algorithm}-{date}` (otomatik rotasyon: 90 gün).

**tucibeyin.com** — Cloudflare (CF_ADMIN_TOKEN) ⚠️ DNS kayıtları eklenecek
```
A     mail.tucibeyin.com       →  135.125.223.43           ✓ Eklendi
MX    tucibeyin.com            →  mail.tucibeyin.com  10   ⚠ EKLENECEK
TXT   tucibeyin.com            →  "v=spf1 mx -all"         ⚠ EKLENECEK
TXT   _dmarc.tucibeyin.com     →  "v=DMARC1; p=reject; rua=mailto:postmaster@tucibeyin.com"  ⚠ EKLENECEK
TXT   v1-ed25519-20261226._domainkey.tucibeyin.com → "v=DKIM1; k=ed25519; h=sha256; p=yDRtwnGrkoQ/HlmpQ7RwIh8gxk8PvWYDNdX3J8tVJIs="  ⚠ EKLENECEK
TXT   v1-rsa-20261226._domainkey.tucibeyin.com → "v=DKIM1; k=rsa; h=sha256; p=MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAq4DyHKhNkX/yuYmrEQ6X8+JEWHrNSHs2u4w8wYiaYdLn8G7MtOmT6V4Ux9SGxfkiVu1mclZNv5129OAuSEgmfAN7ffRwegYrceK1cQj/tCMmRm9lkm5/0kKtxKbubXaYJBPEYTCNzY8koSrFF1K3iz1k+R7RpjtkMSFJfFkde1Te5Zf7vUJWrPdpzNc/s3p34cSJqEku+aMN40dwz6OKgckbbk/5eOdC+vALG1G5FbvuedPaJk/iRcstKNqwzvcM5/cspntlS6ZpVyeYcXEltSde423f3W/AIVxAyEKPNXpKcUcM6aL+6zXorxsBTJBX44Dgc2rdrWTu4+1BZwRGWwIDAQAB"  ⚠ EKLENECEK
PTR   135.125.223.43           →  mail.tucibeyin.com       ⚠ OVH panelinden güncellenmeli (eski: mail.teqlif.com)
```

**teqlif.com** — Cloudflare (zone: 00937d72408839acf844a92611abc54b, CF_ADMIN_TOKEN)
```
A     mail.teqlif.com          →  135.125.223.43           ✓ Mevcut
MX    teqlif.com               →  mail.teqlif.com  10      ✓ Mevcut
TXT   teqlif.com               →  "v=spf1 ip4:135.125.223.43 -all"  ✓ Mevcut
TXT   _dmarc.teqlif.com        →  "v=DMARC1; p=quarantine; rua=mailto:admin@teqlif.com"  ✓ Mevcut
TXT   v1-ed25519-20261225._domainkey.teqlif.com → "v=DKIM1; k=ed25519; p=0b2ofqh03gY3nd90GFk/t4X/YBOyJDDQ1mUTej+l6Ps="  ✓ Eklendi
TXT   v1-rsa-20261225._domainkey.teqlif.com → "v=DKIM1; k=rsa; p=MIIBIjAN..."  ✓ Eklendi
PTR   135.125.223.43           →  mail.tucibeyin.com       ⚠ OVH panelinden güncellenmeli
```

**fikrimdir.com** — Cloudflare (farklı hesap — API erişimi yok, MANUEL ekle)
```
A     mail.fikrimdir.com          →  135.125.223.43           ✓ Mevcut
MX    fikrimdir.com               →  mail.fikrimdir.com  10   ✓ Mevcut
TXT   fikrimdir.com               →  "v=spf1 ip4:135.125.223.43 -all"  ✓ Mevcut
TXT   _dmarc.fikrimdir.com        →  "v=DMARC1; p=none; rua=mailto:iletisim@fikrimdir.com"  ✓ Mevcut
TXT   v1-ed25519-20261225._domainkey.fikrimdir.com → "v=DKIM1; k=ed25519; p=NoeVf/TrUi5MN3qxG3SNjg1ZoFhAzu9nEnEJuj6NG4M="  ✓ Eklendi
TXT   v1-rsa-20261225._domainkey.fikrimdir.com → "v=DKIM1; k=rsa; p=MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA4dgwYE+vkf9pdDAt9IED/5qQiba/l67WL3azhzm7RVsEzceerR9cFFc4mAA/zQlp3B/IuSVFE43JFQ2L9g/SLou5Agojm7ZoQg3lYVkWIu2ndU3bfReRSy1OEm4KbDfaMujWrj5U6+MoutTdvSF4jnekwOC6OnpsjXLIVa2wv+gAUr3S5qZ8UfPsMLhzQIt7qHRUJxS3uDg7Pc5FNrwPxTxjPWG1Sb3Z5pHw1HCN1ByvfkxIzv+l5EMfE/tUtYzw2bG0qjWolqGyOXA29pbYKE8xO3EabS8l7QmMJzl3WnqFDJzKghcfXxRNECHSDP73ZQMFe+DxnqTSQhC9ZWyhhwIDAQAB"  ✓ Eklendi
```

**thevetaris.com** — Cloudflare (farklı hesap — API erişimi yok, MANUEL ekle)
```
A     mail.thevetaris.com          →  135.125.223.43           ✓ Mevcut
MX    thevetaris.com               →  mail.thevetaris.com  10  ✓ Mevcut
TXT   thevetaris.com               →  "v=spf1 ip4:135.125.223.43 ~all"  ✓ Mevcut
TXT   _dmarc.thevetaris.com        →  "v=DMARC1; p=reject;"  ✓ Mevcut
TXT   v1-ed25519-20261225._domainkey.thevetaris.com → "v=DKIM1; k=ed25519; p=l/lS1ZERir1jLYPlcCY/GUgBEyCwn1ZiSEnGmNZcxhs="  ✓ Eklendi
TXT   v1-rsa-20261225._domainkey.thevetaris.com → "v=DKIM1; k=rsa; p=MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA4FGwM6736QWlI93ZF8RGrk+o8vkR4UoSl5nYSNndNtzmX2kGizuFN+5wh9dw8wMOsEZL8BJAmtljtIu4eRjwnFgH3wUQhehzOz8PnNNHErQjGBO9KwYsUOHKRlrn6ZLruLK6/NkhBz9VnGpb6hRnTkjCgeG9hJYmvcW+cf7q/GTjH6mVBs5PexfRvoetXafy6yiZfUYYPY1+dXlFirhiYsMJjAxRxlxJfh20YcUSqO4W6juKDD236xnNWjxGdUXiaetvwDVz5muwmSOjFCk472qjlz68IFvwWaU3owCz4hIX7WZ1nNdgAJIfYo9q+uKrb9sDM/S6JhrNmNkF/GRRuQIDAQAB"  ✓ Eklendi
```

### 10.7 Gözlemlenebilirlik

| Katman | Araç | Durum |
|--------|------|-------|
| Log yazma | `/opt/stalwart/logs/stalwart.log.*` — debug level, daily rotate | ✅ Aktif |
| **Loki log akışı** | node2 Promtail `{job="stalwart"}` → nodeMonitor Loki | ✅ Aktif |
| **Loki alert kuralları** | `stalwart_loki` grubu — 3 alert (auth spike, delivery failure, store error) | ✅ Aktif |
| Servis sağlığı (Prometheus) | `node_systemd_unit_state{name="stalwart.service"}` → `StalwartMailDown` alert | ✅ Aktif |
| Prometheus metriği | `/api/telemetry/metrics` — Enterprise özelliği | ⛔ Ücretsiz sürümde yok |
| OS metrikleri | node_exporter (10.10.0.2:9100) | ✅ Aktif |
| CrowdSec | Per-IP auth.failed brute-force → nftables ban (§10.9) | ✅ Aktif |

**Log formatı** (plain text, key=value çiftleri):
```
2026-12-26T01:16:31Z DEBUG Authentication failed (auth.failed) listenerId = "imaps", remoteIp = 1.2.3.4, ...
```

**Tracer konfigürasyonu** (JMAP `x:Tracer/set`):
- `path: /opt/stalwart/logs`, `prefix: stalwart.log`, `rotate: daily`, `level: debug`
- `ReadWritePaths` systemd unit'e `/opt/stalwart/logs` eklendi (repo'da güncel)

**Loki ruler kuralları** (`nodeMonitor/config/teqlif/loki-rules/fake/stalwart.yml`):

| Alert | Koşul | Severity |
|-------|-------|----------|
| `StalwartAuthFailedSpike` | `auth.failed` sayısı > 50 / 15dk | warning |
| `StalwartDeliveryFailed` | `queue.message.failed` sayısı > 10 / 10dk | warning |
| `StalwartStoreError` | `store.unexpected-error` sayısı > 3 / 5dk | critical |

Ruler konfigürasyonu (`loki.yml`): `ruler.storage.local.directory` git repo'dan doğrudan okunur — `git pull` ile kurallar güncellenir, deploy script gereksiz.

```bash
# Loki ruler yüklü kurallar (Loki 3.x — X-Scope-OrgID: fake gerekli)
curl -s -H 'X-Scope-OrgID: fake' http://10.10.0.99:3100/prometheus/api/v1/rules | python3 -m json.tool
# Stalwart log akışı — node2 promtail
# /etc/promtail/config.yml → repo symlink; git pull yeterli
```

### 10.8 Backup Takvimi

| Timer | Saat (UTC) | İçerik |
|-------|-----------|--------|
| `teqlif-mail-backup.timer` | **03:50** | RocksDB (`/opt/stalwart/data/`) + `config.json` + `.env`, 7 gün saklanır |

Not: DKIM özel anahtarları RocksDB içinde — ayrıca `etc/dkim/` yedeklenmez.

### 10.9 CrowdSec Entegrasyonu (ADR-18)

Stalwart auth.failed event'leri CrowdSec tarafından parse edilir; 10 başarısız giriş / 5 dk → nftables ban.

| Dosya | Konum |
|-------|-------|
| Acquisition | `/etc/crowdsec/acquis.d/stalwart.yaml` |
| Parser | `/etc/crowdsec/parsers/s01-parse/stalwart-logs.yaml` |
| Scenario | `/etc/crowdsec/scenarios/stalwart-bf.yaml` |
| Repo şablonları | `deploy/scale/V2.1/node2/resources/crowdsec/` |
| Deploy | `sudo bash crowdsec/deploy.sh` |

Parser event filter: `(auth.failed)` satırından `remoteIp` extract edilir.
Scenario: `capacity: 10`, `leakspeed: 30s`, `blackhole: 10m`.

```bash
# Durum kontrolü
sudo cscli parsers list | grep stalwart
sudo cscli scenarios list | grep stalwart
sudo cscli metrics | grep stalwart
```

---

## 11. Redis Cache Mimarisi ve Analytics

### 11.1 Aktif Kullanıcı Saatlerinde nodeData CH İzolasyonu

nodeData CH aktif saatlerde sorgulanmaz. Temel strateji: **aktif saatlerde CH okuma/yazma sıfır**, tüm veri node1 Redis cache'inden servis edilir.

```
Aktif saatler (yaklaşık 07:00–01:00 UTC)
  │
  ├─ Analytics endpoint isteği
  │       → Redis cache hit (TTL dolmamış)  ✅ nodeData'ya hiç gidilmez
  │       → Redis cache miss (soğuk başlangıç veya ilk istek)
  │              → CH sorgusu (nodeData)  ⚠️ yalnızca nadir durum
  │
  ├─ Feed event (impression / click / skip / swipe)
  │       → PG analytics_events (node1 NVMe)  ✅ nodeData'ya hiç gidilmez
  │
  └─ user_interactions (flush)
          → PG user_interactions (node1 NVMe)  ✅ nodeData'ya hiç gidilmez

Gece penceresi (01:00–07:00 UTC)
  ── Analytics pre-compute (nodeData CH, node2 HDD backup ile çakışmaz) ──
  ├─ 01:50  sync_pg_to_clickhouse_task   ← PG buffer → nodeData CH + 48h cleanup
  ├─ 02:30  compute_analytics_cache_task ← nodeData CH → Redis (market_trends, demand_radar)
  ├─ 02:45  precompute_premium_user_analytics_task ← nodeData CH → Redis (pro_insights)
  ── Backup penceresi — HDD seri yazma (03:00–04:45) ─────────────────────
  ├─ 03:00  PG backup     (pg_dump → node2 HDD)
  ├─ 03:20  CH backup     (nodeData lokal → rsync → node2 HDD)
  ├─ 03:40  Redis backup  (node2 HDD, hızlı ~5dk)
  ├─ 03:45  Mail backup   (node2 HDD)
  ├─ 04:00  MinIO backup  (node2 HDD, ~45dk)
  ── ARQ batch (node1 NVMe, nodeData CH'a sınırlı erişim) ────────────────
  ├─ 03:00  Hafif cleanup batch'leri (node1 PG only)
  ├─ 03:40  CH bağımlı işler (user_interests, trending_categories)
  ├─ 04:00  CPU ağır işler (FAISS rebuild, churn, trending_listings)
  ├─ 05:00  Ağır backfill (nsfw, phash, embeddings) + haftalık temizlik
  └─ 05:15  ML training (BPR/ALS/item2vec) — 06:30 UTC'de biter

Kullanıcılar 08:00+ UTC = 11:00+ TR'de gelir — sistem taze, cache'ler dolu
```

Tam zamanlama çizelgesi: bkz. §12.

### 11.2 Redis Cache TTL Tablosu

#### Aktif Saatler — Cache'den Servis Edilen Endpointler

| Endpoint | Cache key deseni | TTL | Kaynak (cache miss) | Invalidasyon |
|----------|-----------------|-----|---------------------|--------------|
| `market_trends` | `cache:market_trends_global_{locale}` | **25 saat** (90000s) | CH sorgusu | 02:30 gece pre-compute |
| `pro_insights` | `cache:pro_insights:{uid}:{locale}::` | **25 saat** (90000s) | CH sorgusu | Yayın bitişinde + 02:45 pre-compute |
| `demand_radar` | `cache:demand_radar:{days}:{cat}:{sub}` | **25 saat** (90000s) | CH sorgusu | 02:30 gece pre-compute |
| `pro_metrics` | `cache:pro_metrics:{uid}` | **25 saat** (90000s) | CH sorgusu | Yayın bitişinde sil |
| `video_roi` | `cache:video_roi:{uid}:{start}:{end}:{cat}` | **4 saat** (14400s) | CH sorgusu | — |
| `gallery_stats` | `cache:gallery_stats:{uid}:{...}` | **4 saat** (14400s) | CH sorgusu | — |
| `video_performance` | `cache:video_perf:{uid}:{...}` | **4 saat** (14400s) | CH sorgusu | — |
| `seller_report` (biten yayın) | `cache:seller_report:{stream_id}` | **7 gün** (604800s) | CH sorgusu | — (immutable) |
| `seller_report` (canlı yayın) | `cache:seller_report:{stream_id}` | **2 dakika** (120s) | CH sorgusu | — |
| `category_report` | `cache:category_report:{...}` | **30 dakika** (1800s) | PG sorgusu | — |
| ForYou feed | Redis key per user | **24 saat** (86400s) | ML pipeline | 03:55 + 15:55 UTC yeniden hesap |
| Embedding | `cache:embedding:{hash}` | **7 gün** (604800s) | ML pipeline | — |

#### Gece Pre-Compute (nodeData CH aktif olduğu pencere)

| Task | Saat (UTC) | Yazdığı cache | TTL |
|------|-----------|---------------|-----|
| `sync_pg_to_clickhouse_task` | 01:50 | — (CH'a yazar, cache değil) | — |
| `compute_analytics_cache_task` | 02:30 | `cache:market_trends_global_{tr/en/ru/ar}` × 4 locale | 25 saat |
| `compute_analytics_cache_task` | 02:30 | `cache:demand_radar:{7,30,90}:*` | 25 saat |
| `precompute_premium_user_analytics_task` | 02:45 | `cache:pro_insights:{uid}:{locale}::` (premium kullanıcılar) | 25 saat |

### 11.3 PG Buffer Mimarisi (analytics_events)

Aktif saatlerde feed/swipe event'leri doğrudan CH yerine PG `analytics_events` tablosuna yazılır. Gece 01:50'de bulk transfer yapılır.

```
İstek yolu (aktif saatler)
  ingest_feed_events      → PG analytics_events  (event_type: feed_impression/click/skip)
  ingest_swipe_live_events → PG analytics_events (event_type: swipelive_raw)
  flush_interactions_to_db → PG user_interactions

Gece penceresi
  sync_pg_to_clickhouse_task (01:50 UTC)
    ├─ PG user_interactions  → CH user_events       (son 24h, LIMIT 200K)
    ├─ PG analytics_events   → CH feed_analytics    (feed_impression/click/skip)
    ├─ PG analytics_events   → CH swipe_live_events (swipelive_raw)
    └─ Cleanup: analytics_events WHERE created_at < NOW() - 48h  (PG bloat önlemi)
```

**PG analytics_events indeksleri:**

| İndeks | Kolonlar | Amaç |
|--------|---------|------|
| `ix_analytics_events_user_created` | `(user_id, created_at)` | Kullanıcı bazlı sorgular |
| `ix_analytics_events_type_created` | `(event_type, created_at)` | Toplu event_type taramaları (sync + swipelive) |
| `ix_analytics_events_session_type` | `(session_id, event_type)` | Seans bazlı sorgular |

**Beklenen tablo boyutu:** ~10K aktif kullanıcıda ~1-2M satır/gün; 48h cleanup ile maksimum ~4M satır sabit kalır.

### 11.4 Stream Sonu Cache Invalidasyonu

Yayın bittiğinde (`stream_finalizer.py`) yayıncıya ait analytics cache'i temizlenir:

```python
# pro_insights tüm locale varyantları silinir (pattern match)
keys = await redis.keys(f"cache:pro_insights:{stream.host_id}:*")
# pro_metrics da silinir
await redis.delete(*keys, f"cache:pro_metrics:{stream.host_id}")
```

Bir sonraki istek fresh CH sorgusu tetikler ve cache 25 saatlik TTL ile yeniden dolar.

---

## 12. Sistem Zamanlama Çizelgesi

Bu bölüm `system_timing/V1.0/01_findings.md` verilerini kapsayan ve sistemin tek zamanlama kaynağı olan bölümdür. `schedule.yaml` ve `worker.py` ile senkronize tutulur.

### 12.1 Sürekli Çalışan ARQ İşler (node1 — programlamasız)

| Sıklık | İş | Kaynak |
|--------|----|--------|
| Her 2 dakika | `cleanup_stale_streams_task` | PG |
| Her 5 dakika | `flush_interactions_to_db` | Redis → PG |
| Her 10 dakika | `sync_ad_campaigns_task` | PG |
| Her 15 dakika | `cleanup_ghost_calls_task` | PG |
| Her 15 dakika | `check_search_alerts_task` | PG |
| Her 15 dakika | `invalidate_swipe_live_configs_task` | Redis |
| Her 20 dakika | `sync_swipelive_interests_task` | PG (analytics_events) |
| Her 30 dakika | `expire_recordings_task` | PG — `available` → `expired` (expires_at geçince) |
| Her saat :00 | `cleanup_expired_stories_task` | PG |
| Her saat :00 | `cleanup_hype_highlights_task` | PG |
| Her 15 dakika | `archive_recordings_task` | PG — `expired` → `archived` (node2_confirmed_at IS NOT NULL + transferred_at < NOW()-2g) |
| Her saat :45 | `backfill_listing_quality_scores_task` | PG |

### 12.2 node2 — Backup Timer'ları (MEVCUT, UTC)

| Saat | Timer | İçerik | I/O |
|------|-------|--------|-----|
| **02:00** (Pazar) | `teqlif-pg-basebackup.timer` | node1 PG fiziksel kopya → node2 HDD; `pg_receivewal` WAL ile birlikte PITR (RPO ~1 dk) sağlar | Seri yazma |
| **03:00** | `teqlif-pg-dump.timer` | node1 PG → WireGuard → node2 HDD | Seri yazma |
| **03:20** | `teqlif-clickhouse-backup.timer` | **nodeData'da** çalışır: CH yerel backup → rsync WG → node2 HDD | Seri yazma |
| **03:40** | `teqlif-redis-backup.timer` | node2 Redis replica BGSAVE → node2 HDD | Seri yazma |
| **03:50** | `teqlif-mail-backup.timer` | Stalwart RocksDB (`/opt/stalwart/data/`) + DKIM → node2 HDD; trap ile stalwart restart garantili | Seri yazma |
| **05:30** | `teqlif-minio-backup.timer` | node1 MinIO → WireGuard → node2 HDD (3x retry); tamamlanınca PG `stream_recordings.node2_confirmed_at` setler | Seri yazma |
| **06:00** | `teqlif-loki-backup.timer` | nodeMonitor Loki chunks → node2 HDD | Seri yazma |
| **06:05** | `teqlif-uptime-kuma-backup.timer` | nodeMonitor Uptime Kuma MariaDB → node2 HDD | Seri yazma |
| **06:10** | `teqlif-nodemonitor-config-backup.timer` | nodeMonitor config dosyaları → node2 HDD | Seri yazma |
| **06:20** | `teqlif-cluster-secrets-backup.timer` | Cluster secrets şifreli arşiv → node2 HDD | Seri yazma |
| **06:30** | `teqlif-offsite-sync.timer` | Tüm backup dizinleri → restic (`--retry-lock 30m`, `flock`) → node101 (ofsite WireGuard); `monitor-config` dahil | Ağ yazma |
| **07:15** | `teqlif-pg-wal-cleanup.timer` | `pg_archivecleanup`: oldest basebackup öncesi WAL segmentleri siler (offsite_sync + offsite_wal bittikten sonra) | Disk silme |
| **Her 2 dk** | `teqlif-redis-failover.timer` | Redis sentinel failover kontrolü | Ağ I/O |
| **Her 2 dk** | `teqlif-dms.timer` | nodeMonitor dead man's switch kontrol | Ağ I/O |
| **Her saat :45** | `teqlif-offsite-wal.timer` | WAL segmentleri → node101 (sürekli ofsite WAL akışı) | Ağ yazma |
| **Her 15 dk** (node1) | `teqlif-smart-collect.timer` | NVMe SMART → textfile_collector → node-exporter → Prometheus (ADR §64) | Disk I/O |
| **Her 15 dk** (node2) | `teqlif-smart-collect.timer` | HDD SMART → textfile_collector → node-exporter → Prometheus (ADR §64) | Disk I/O |
| **07:30** (Ayın 1'i) | `teqlif-financial-worm.timer` | Finansal kayıt WORM dondurma | Disk işlem |

**Toplam: 12 backup + 6 periyodik servis** — backup servislerinde `OnFailure=teqlif-backup-failed@%n.service` (Telegram anlık bildirim). SMART timer'lar node1/node2'de bağımsız olarak çalışır; node2 backup timer tablosuna ayrı satır olarak eklendi.

**Not — Backup penceresi tasarım ilkeleri:**
- 03:00–03:50: Ağır PG/Redis/mail yazmaları + nodeData CH WireGuard rsync — node2 HDD sequential write pik penceresi.
- 05:30–07:15: nodeMonitor + ofsite backup — ağ bağlantılı ve hafif yerel işlemler. offsite_sync (06:30) ve offsite_wal (:45) flock ile sıralıdır; pg_wal_cleanup (07:15) her ikisi bittikten sonra çalışır.
- CH backup (03:20) ile sync_pg_to_clickhouse (01:50): **çakışma yok**.
- minio backup (05:30) ile compute_trending_listings (04:00): **çakışma yok** — minio artık 05:30'a alındı.
- node2 HDD kafası iki eşzamanlı yazma isteği alırsa random I/O = hız 10-20 MB/s'ye düşer. Timer'ların sıralı dizilimi HDD'nin sequential write kapasitesini (~150 MB/s) tam kullanır.

**pg_receivewal durumu:** `teqlif-pg-receivewal.service` node2'de **AKTİF**. RPO = ~1 dakika. Replication slot `node2_receivewal` node1'de aktif. WAL segmentleri `/project/teqlif/backups/pg_wal/`'a akar; `teqlif-pg-wal-cleanup.timer` günlük **07:15 UTC**'de `pg_archivecleanup` ile oldest basebackup öncesi segmentleri siler. node2 HDD etkisi: aktif saatlerde ~0.5–2 MB/s seri yazma (kapasitenin %1–3'ü).

**offsite sync durumu:** `teqlif-offsite-sync.timer` **AKTİF** — her gün 06:30 UTC. Backup dizinleri (`pg_dump`, `pg_basebackup`, `pg_wal`, `minio`, `clickhouse`, `redis`, `loki`, `stalwart`, `uptime_kuma`, `nodemonitor_config/{teqlif-config,shared-config,monitor-config,grafana}`, `cluster_secrets`) restic `--retry-lock 30m` ile WireGuard üzerinden node101'e gönderilir. `offsite_wal_sync` (:45) ile paylaşımlı `flock` — eşzamanlı restic çalışması önlenir. node101 haftalık prune: `pg_wal` retention **15 gün** (pg_basebackup 2 haftalık zinciri destekler).

### 12.3 node1 — ARQ Günlük Batch İşler (UTC, schedule.yaml)

#### Analytics Penceresi (01:50–02:45)

| Saat | İş | Kaynak | Not |
|------|-----|--------|-----|
| **01:50** | `sync_pg_to_clickhouse_task` | PG → CH | PG buffer → CH + 48h cleanup |
| **02:30** | `compute_analytics_cache_task` | CH → Redis | market_trends + demand_radar (4 locale) |
| **02:45** | `precompute_premium_user_analytics_task` | CH → Redis | pro_insights premium kullanıcılar |

#### Temizlik ve Hesap Penceresi (03:00–04:30)

| Saat | İş | Kaynak | Ağırlık |
|------|-----|--------|---------|
| **03:00** | `cleanup_old_notifications_task` | PG | Hafif |
| **03:00** | `cleanup_old_stream_likes_task` | PG | Hafif |
| **03:20** | `compute_seller_badges_task` | PG | Orta |
| **03:20** | `calculate_user_budgets_task` | PG | Orta |
| **03:20** | `compute_trust_scores_task` | PG | Orta |
| **03:40** | `compute_user_interests_task` | CH + Redis | Orta |
| **03:40** | `compute_trending_categories_task` | CH + PG | Orta |
| **03:50** | `compute_user_condition_preferences_task` | PG + Redis | Hafif |
| **03:55** | `populate_foryou_feed_task` | Redis only | Hafif — **2× günlük** |
| **04:00** | `compute_trending_listings_task` | CH + PG | Orta |
| **04:10** | `optimize_notification_timing_task` | CH + Redis | Orta |
| **04:30** | `cleanup_old_impressions_task` | PG | Hafif |
| **04:30** | `rebuild_faiss_index_task` | PG + bellek | **Ağır** (~20 dk) |

#### Ağır Backfill Penceresi (05:00–05:10)

| Saat | İş | Kaynak | Ağırlık |
|------|-----|--------|---------|
| **05:00** | `nsfw_backfill_task` | PG + AI-proxy | Ağır |
| **05:00** | `backfill_phash_task` | PG + MinIO | Ağır |
| **05:00** | `backfill_listing_embeddings_task` | PG + MinIO + GPU | **Çok Ağır** |
| **05:10** | `cleanup_old_media_messages_task` | PG | Hafif |
| **05:10** | `cleanup_hidden_messages_task` | PG | Hafif |

#### Promosyonel Push ve İlan Bildirimleri Penceresi (08:00–10:30)

> K6 kararı: 07:00 TR öncesi push gönderimi fırtınası oluşturuyordu. Tüm promosyonel bildirimler bu pencereye taşındı.

| Saat | İş | Kaynak | Ağırlık |
|------|-----|--------|---------|
| **08:00** | `process_churn_and_airdrop` | CH + PG + FCM | Orta |
| **08:10** | `deactivate_expired_listings_task` | PG + push_notification | Hafif |
| **08:20** | `delete_expired_inactive_listings_task` | PG + MinIO + push_notification | Orta |
| **08:30** | `hesitation_retarget_task` | CH + PG | Orta |
| **09:30** | `notify_listing_expiry_task` | PG + push_notification | Hafif — 48h ve 24h uyarısı; Redis TTL dedup |
| **10:30** | `notify_post_sale_rating_task` | PG + push_notification | Hafif — alıcı↔satıcı; Redis TTL 30 gün |

### 12.4 node1 — ARQ Haftalık Batch İşler (UTC)

| Gün | Saat | İş | Kaynak | Ağırlık |
|-----|------|-----|--------|---------|
| **Pazartesi** | 05:00 | `cleanup_old_analytics_task` | CH (büyük silme) | Ağır |
| **Pazartesi** | 05:15 | `train_bpr_task` | PG + bellek | **Çok Ağır** (~45 dk) |
| **Pazartesi** | 05:45 | `train_churn_model_task` | CH + PG + bellek | Ağır — CH delete bittikten sonra |
| **Salı** | 05:00 | `cleanup_old_user_interactions_task` | PG | Hafif |
| **Çarşamba** | 05:15 | `train_bpr_task` | PG + bellek | **Çok Ağır** |
| **Çarşamba** | 05:45 | `train_kmeans_cold_start_task` | PG + bellek | Ağır |
| **Perşembe** | 05:00 | `cleanup_old_stream_viewers_task` | PG | Hafif |
| **Cuma** | 05:00 | `cleanup_old_calls_task` | PG | Hafif |
| **Cuma** | 05:15 | `train_bpr_task` | PG + bellek | **Çok Ağır** |
| **Cumartesi** | 05:00 | `cleanup_old_listing_offers_task` | PG | Hafif |
| **Pazar** | 05:00 | `cleanup_empty_message_threads_task` | PG | Hafif |
| **Pazar** | 05:15 | `cleanup_inactive_search_alerts_task` | PG | Hafif |
| **Pazar** | 05:15 | `train_swipe_live_als_task` | PG + CH + bellek | **Çok Ağır** (~60 dk) |
| **Pazar** | 05:30 | `train_item2vec_task` | PG + bellek | **Çok Ağır** (~30 dk) |
| **Pazar** | 05:45 | `train_kmeans_cold_start_task` | PG + bellek | Ağır (~20 dk) |
| **Pazar** | 06:00 | `train_feed_als_task` | PG + CH + bellek | **Çok Ağır** (~60 dk) |
| **Pazar** | 06:30 | `train_listing_quality_model_task` | PG + CH + bellek | **Çok Ağır** (~30 dk) |
| **Pazar** | 06:30 | `compute_influence_scores_task` | PG (PageRank) | Ağır (~20 dk) |

**Pazar en ağır gün:** ~08:00 UTC'ye kadar sürer (TR: 11:00) — sabah commute başlamadan önce biter.

**train_bpr weekday:** `{0,2,4}` = Pazartesi/Çarşamba/Cuma. Önceki hatalı değer `{0,2,5}` = Pzt/Çar/**Cumartesi** idi; Python `datetime.weekday()` 5=Cumartesi'dir.

### 12.5 node1 — ARQ Aylık İşler

| Koşul | Saat | İş | Kaynak |
|-------|------|-----|--------|
| Ayın 1'i | 05:00 | `cleanup_old_exchange_rates_task` | PG |
| Ayın 1'i | 05:10 | `cleanup_old_streams_task` | PG + MinIO |

### 12.6 ForYou Feed Zamanlama

| Parametre | Değer | Kaynak |
|-----------|-------|--------|
| `_FORYOU_TTL` | **86400 s (24 saat)** | `schedule.yaml → ttl.foryou_feed_seconds` |
| 1. çalışma | 03:55 UTC | user_interests hesaplandıktan hemen sonra |
| 2. çalışma | **15:55 UTC** = **18:55 TR** | Prime time (20:00–23:00 TR) başlamadan ~1 saat önce |
| Watchdog interval | 720 dk (12 saat) | 2× günlük, max boşluk ~12 saat |

2. çalışma saat seçimi: sabah ilgi vektörleri + günün yeni ilanları prime time öncesi cache'e alınır. 15:55–03:55 arası en uzun açık ~12 saat (gece saatleri, düşük aktivite).

### 12.7 Tam Günlük Çizelge Diyagramı (UTC)

```
SAAT    NODE     İŞ / OLAY                          KAYNAK
────────────────────────────────────────────────────────────────────
── Lambda pre-compute — nodeData CH, Redis'e hazır veri (00:05-00:50) ──────
00:05   nodeData precompute_lambda_hesitations_task  CH → Redis lambda:hesitations:{id} TTL 25h
00:10   nodeData precompute_lambda_engagement_task   CH → Redis lambda:engagement:{id} TTL 25h
00:20   nodeData precompute_lambda_audience_task     CH → Redis lambda:audience:{uid} TTL 25h
00:30   nodeData precompute_lambda_seller_stats_task CH → Redis lambda:seller:{uid} TTL 25h
00:40   nodeData precompute_lambda_hot_leads_task    CH → Redis lambda:hot_leads TTL 5h
00:50   nodeData precompute_lambda_ds_suggestions    CH → Redis lambda:similar:{id} TTL 25h
── Analytics pre-compute — nodeData CH, Redis cache doldur (01:50-02:45) ──
01:50   node1    sync_pg_to_clickhouse_task          PG → CH write (nodeData NVMe)
02:30   node1    compute_analytics_cache_task        CH read (nodeData) → Redis
02:45   node1    precompute_premium_user_analytics   CH read (nodeData) → Redis
── Backup penceresi I — node2 HDD seri yazma (03:00-03:50) ─────────
03:00   node2    pg_dump BAŞLAR                      node1 PG → node2 HDD write
03:00   node1    cleanup_old_notifications           PG (hafif)
03:00   node1    cleanup_old_stream_likes            PG (hafif)
03:20   nodeData clickhouse_backup BAŞLAR            CH yerel backup → rsync WG → node2 HDD
03:20   node1    compute_seller_badges               PG
03:20   node1    calculate_user_budgets              PG
03:20   node1    compute_trust_scores                PG
03:40   nodeData clickhouse_backup BİTER (rsync dahil)
03:40   node2    redis_backup BAŞLAR                 BGSAVE → node2 HDD write (~60s polling)
03:40   node1    compute_user_interests              CH read (nodeData NVMe)
03:40   node1    compute_trending_categories         CH read (nodeData) + PG
03:45   node2    redis_backup BİTER
03:50   node2    mail_backup BAŞLAR                  Stalwart → node2 HDD (~10dk)
03:50   node1    compute_user_condition_preferences  PG + Redis
03:55   node1    populate_foryou_feed (1. tur)       Redis only
04:00   node1    compute_trending_listings           CH read (nodeData NVMe)
04:10   node1    optimize_notification_timing        CH (nodeData) + Redis
04:30   node1    cleanup_old_impressions             PG
04:30   node1    rebuild_faiss_index                 PG + bellek (ağır)
05:00   node1    nsfw_backfill                       PG + AI-proxy (ağır)
05:00   node1    backfill_phash                      PG + MinIO (ağır)
05:00   node1    backfill_listing_embeddings         PG + MinIO + GPU (çok ağır)
05:00   node1    [Pzt] cleanup_old_analytics         CH (büyük silme)
05:00   node1    [Sal] cleanup_old_user_interactions PG
05:00   node1    [Per] cleanup_old_stream_viewers    PG
05:00   node1    [Cum] cleanup_old_calls             PG
05:00   node1    [Cmt] cleanup_old_listing_offers    PG
05:00   node1    [Paz] cleanup_empty_message_threads PG
05:10   node1    cleanup_old_media_messages          PG
05:10   node1    cleanup_hidden_messages             PG
── Backup penceresi II — nodeMonitor + ofsite (05:30-07:15) ─────────
05:30   node2    minio_backup BAŞLAR                 node1 MinIO → node2 HDD (3x retry)
06:00   node2    loki_backup                         nodeMonitor → node2 rsync
06:05   node2    uptime_kuma_backup                  nodeMonitor → node2
06:10   node2    nodemonitor_config_backup           nodeMonitor → node2 (monitor-config dahil)
06:20   node2    cluster_secrets_backup              şifreli arşiv → node2 HDD
06:30   node2    offsite_sync BAŞLAR                 restic --retry-lock 30m → node101 (flock)
        node2    offsite_wal (:45) flock bekler      offsite_sync bitince çalışır
07:15   node2    pg_wal_cleanup                      pg_archivecleanup (oldest basebackup öncesi)
──────────────────────────────────────────────────────────────────────
05:15   node1    [Pzt/Çar/Cum] train_bpr             PG + bellek (çok ağır, ~45 dk)
05:15   node1    [Paz] cleanup_inactive_search_alerts PG
05:15   node1    [Paz] train_swipe_live_als           PG + CH + bellek (çok ağır)
05:30   node1    [Paz] train_item2vec                PG + bellek
05:45   node1    [Pzt] train_churn_model             CH + PG + bellek
05:45   node1    [Çar/Paz] train_kmeans_cold_start   PG + bellek
06:00   node1    [Paz] train_feed_als                PG + CH + bellek (çok ağır)
06:30   node1    [Paz] train_listing_quality_model   PG + CH + bellek
06:30   node1    [Paz] compute_influence_scores      PG (PageRank)
── Promosyonel push penceresi — K6 (08:00-10:30 UTC = 11:00-13:30 TR) ──────
08:00   node1    process_churn_and_airdrop           CH + PG + FCM
08:10   node1    deactivate_expired_listings         PG + push_notification
08:20   node1    delete_expired_inactive_listings    PG + MinIO + push_notification
08:30   node1    hesitation_retarget                 CH + PG
09:30   node1    notify_listing_expiry               PG → push_notification (48h/24h uyarısı)
10:30   node1    notify_post_sale_rating             PG → push_notification (alıcı↔satıcı)
── 07:00–08:00 TÜM BATCH İŞLER TAMAM (Pazar ~08:00) ──────────────────────
08:00+ = 11:00+ TR   Kullanıcılar gelir — sistem taze, tüm cache'ler dolu
────────────────────────────────────────────────────────────────────
15:55   node1    populate_foryou_feed (2. tur)       Redis only — prime time hazırlığı
────────────────────────────────────────────────────────────────────
```

### 12.8 Kaynak Modeli

```
node1 (12 core / 32GB / NVMe SSD)
  ├── CPU  : ML training (ALS, BPR, item2vec, kmeans) → ağır, 05:15–07:00
  ├── CPU  : backfill (nsfw, phash, embeddings) → ağır, 05:00–06:00
  ├── RAM  : FAISS index rebuild → embedding boyutuna göre değişken
  ├── PG   : pg_dump sırasında (01:00) hafif ek yük — PG eşzamanlılık sorun değil
  └── Ağ   : MinIO backup WireGuard trafiği (03:00–03:45)

nodeData (8 thread / 31GB ECC / NVMe RAID-0)
  ├── NVMe : 265k IOPS 4k — CH sorgu yanıtları ~30× node2 HDD'den hızlı
  ├── CPU  : Lambda pre-compute 00:05–00:50 UTC (hafif, 6 CH sorgusu)
  └── CH   : 7/24 teqlif-tracking event buffer flush (her 30s)

node2 (8 core / 32GB / HDD RAID-1)
  ├── HDD  : seri yazma backup penceresi (03:00–03:50) → sequential write
  ├── HDD  : nodeData CH rsync alıcısı (03:20 UTC, WireGuard)
  └── Ağ   : node1 + nodeData + nodeMonitor WireGuard backup trafiği

node3/4 (6 core / 11GB / SSD)
  ├── Ağ   : LiveKit SFU — gün boyunca yayın trafiği
  └── CPU  : ffmpeg encode (gündüz değil, gece boşta)
```

### 12.9 teqlif-agent Entegrasyonu

`teqlif-agent` zamanlama sistemini şu modüllerle izler:

| Modül | Katkı |
|-------|-------|
| `health.py` | Node donanım metriklerini ve `configs/<node>.yaml` içindeki deklaratif `watched_services` (SSOT) systemd birimlerini izler. (`monitor_services` yalnızca `certs.py` TCP port kontrolüne aittir.) |
| `watchdog.py` | ARQ cron job'larının `teqlif:agent:job_ok` sinyallerini okur; beklenen interval'den %50 geç gelirse Telegram uyarısı. `schedule.yaml`'daki `watchdog_m` değerleri kullanılır. |
| `janitor.py` | Her 60 saniyede lider tarafından çalışır. TTL politikalarını değerlendirir. Kayıt pipeline encode + transfer trigger mekanizması mevcut. |
| `healer.py` | Servis `failed` durumuna düşerse otomatik `reset-failed` + `start`. Batch penceresi boyunca servisleri çalışır halde tutar. |

**ADR-15 — Deklaratif `watched_services` (SSOT) İzleme Modeli (2026-12-08):**
* **Bağlam:** Önceki `health.py` yaklaşımı `/etc/systemd/system/<svc>.service` dosya varlığını taradığı için, `systemctl mask` ile `/dev/null`'a yönlendirilmiş kaldırılmış/DR-standby servislerde yanlış pozitif (`node2 — ClickHouse çöktü`), eksik unit dosyasında ise yanlış negatif (sessiz atlama) üretiyordu.
* **Karar:** Her node'un izlenecek systemd servisleri `configs/<node>.yaml` içinde `watched_services` listesiyle deklaratif olarak tanımlanır (`certs.py` port haritası olan `monitor_services`'ten ayrı). Rolling deploy sırasında `watched_services` boş kalan eski config'ler için yalnızca maskelenmemiş (`resolve() != /dev/null`) kurulu servisleri tarayan güvenli fallback korunur.
* **Sonuç:** `teqlif-restart.sh` her deploy'da `configs/$NODE.yaml` → `/etc/teqlif-agent/config.yaml` senkronizasyonunu otomatik yaptığı için sıfır kesintiyle tek doğruluk kaynağı (SSOT) sağlanır; `nodeData`'daki `teqlif-tracking` izleme kör noktası da kapatılır.

**Backup script'leri job_ok entegrasyonu:** `pg_dump`, `clickhouse_backup`, `redis_backup`, `mail_backup`, `minio_backup` script'leri tamamlanınca `teqlif:agent:job_ok` Redis hash'ine UTC timestamp yazar. `schedule.yaml`'da `watchdog_m: 1500` ile izlenir — 25 saati aşan gecikme Telegram uyarısı tetikler.

### 12.10 Bilinen Durumlar

| # | Durum | Önem |
|---|-------|------|
| 1 | `teqlif-pg-receivewal.service` node2'de **AKTİF** ✓ | RPO ~1 dakika. Slot: `node2_receivewal`. WAL cleanup günlük **07:15 UTC** (`pg_archivecleanup`). |
| 2 | `teqlif-offsite-sync.timer` **AKTİF** ✓ | Restic → node101 (ofsite). Her gün 06:30 UTC. `--retry-lock 30m` + `flock`. `monitor-config` dahil. `pg_wal` retention 15 gün. |
| 3 | minio_backup 05:30 — örtüşme yok | minio_backup (05:30+) sequential write, network-bound; compute_trending_listings (04:00) CH read — aralarında 90 dk boşluk. Kritik çakışmalar (CH backup+sync, mail+analytics) çözüldü. |
| 4 | Pazar training CPU spike | 06:00–07:00 UTC = 09:00–10:00 TR; Pazar sabahı commute başlamadan biter; Prom p99 izlenir |

---

## 13. Veri Yaşam Döngüsü

### 13.1 Stream Kayıt Yaşam Döngüsü

#### Statüler ve Geçişler

```
recording → encoding → encoded → transferring → available → expired → archived → deleted
```

#### Zaman Damgaları

| Damga | Kim set eder | Ne zaman |
|-------|-------------|----------|
| `recording_started_at` | `recorder.py` (stream node) | Kayıt başladığında |
| `encoding_started_at` | `recorder.py` (stream node) | Encode başladığında |
| `encoded_at` | `encoder.py` (stream node) | Encode tamamlandığında |
| `transferred_at` | `encoder.py` (stream node) | node1 MinIO'ya transfer tamamlandığında |
| `available_at` | `encoder.py` (stream node) | Kullanıcıya açıldığında |
| `expires_at` | `encoder.py` (stream node) | `available_at + 24 saat` |
| `node2_confirmed_at` | `minio_backup.sh` (node2) | node2 `mc mirror` başarıyla bitince |
| `archived_at` | `archive_recordings_task` (node1 ARQ) | PG `archived` statüsüne geçince |

#### Arşiv Güvenlik Garantisi

`archive_recordings_task` iki koşul birlikte sağlanmadan geçiş yapmaz:
1. `node2_confirmed_at IS NOT NULL` — node2 dosyayı gördüğünü onayladı
2. `transferred_at < NOW() - INTERVAL '2 days'` — MinIO ILM (2 gün expiry) büyük olasılıkla tetiklendi

**Başarısızlık modu:** node2 backup başarısız → `node2_confirmed_at` set edilmez → `archive_recordings_task` bekler. Ancak MinIO ILM PostgreSQL'den **bağımsız** çalışır; `node2_confirmed_at` durumu ne olursa olsun nesneyi 2 günde siler. Bu nedenle `minio_backup.sh`'ın başarısız olması kalıcı veri kaybına yol açar. Bkz. `documents/backup/V1.0/01_findings.md` — minio_backup retry zorunluluğu.

#### MinIO ILM (node1)

| Bucket | Prefix | Expiry | Kural ID |
|--------|--------|--------|----------|
| `teqlif` | `recordings/` | **2 gün** | `db3tiuskndq8as06c0e0` |

Transfer penceresi: **03:00–08:00 UTC** (stream node'larında `encoder.py`, `free_gb` kontrollü).

---

### 13.2 DM Arşiv (A2 — Tiered Storage)

#### Tasarım

| Katman | Depolama | Süre | Format |
|--------|----------|------|--------|
| Hot | PostgreSQL `messages` tablosu | 1 yıl | Satır bazlı |
| Cold | MinIO `teqlif-dm` bucket | Süresiz | `dm-archive/{küçük_id}_{büyük_id}/{yıl}.json.gz` |

#### PG Schema

```sql
-- message_threads tablosuna eklendi:
has_archive BOOLEAN NOT NULL DEFAULT FALSE
-- True: bu konuşmanın MinIO'da arşiv dosyası var
```

#### ARQ İşi

`archive_dm_messages_task` (günlük, gece penceresi):
- 1 yıldan eski mesajları PG'den okur
- MinIO'daki ilgili yıl dosyasına gzip JSON olarak ekler (varsa merge, yoksa yeni oluşturur)
- PG'den siler, `message_threads.has_archive = TRUE` setler

#### Flutter UI

`DirectChatScreen(hasArchive: bool)`:
- `has_archive = true` ise konuşma ekranının **üstünde** "Eski mesajları yükle" butonu gösterilir
- Butona basınca `GET /messages/{id}/archive` çağrılır, arşiv mesajlar listenin başına eklenir
- Yükleme sırasında buton yerine `CircularProgressIndicator` gösterilir
- Arşiv bir kez yüklendikten sonra buton kaybolur (`_archiveLoaded = true`)

