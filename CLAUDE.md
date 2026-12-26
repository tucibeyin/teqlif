# teqlif — Claude Çalışma Kılavuzu

teqlif, Türkiye pazarına yönelik C2C canlı yayın pazaryeri ve gerçek zamanlı açık artırma motorudur.
Stack: **FastAPI/Python** (backend) + **Flutter** (mobile) + **LiveKit** (WebRTC SFU) + **PostgreSQL/Redis/MinIO/ClickHouse**.

---

## Dizin Yapısı

```
teqlif/
├── backend/app/          ← FastAPI uygulama kodu
│   ├── routers/          ← HTTP endpoint'leri
│   ├── use_cases/        ← İş mantığı
│   ├── tasks/            ← ARQ worker görevleri
│   ├── services/         ← Servis katmanı
│   ├── models/           ← SQLAlchemy ORM
│   └── schemas/          ← Pydantic şemalar
├── mobile/lib/           ← Flutter uygulama kodu
│   ├── screens/          ← Ekranlar
│   ├── providers/        ← Riverpod state management
│   ├── services/         ← API/WS servisleri
│   └── core/             ← AppEventBus, config
├── deploy/scale/V2.1/    ← Cluster konfigürasyonu (tek kaynak)
│   ├── documents/01_architecture.md  ← Mimari referans dokümanı
│   ├── cluster.yaml      ← Cluster geneli config
│   ├── schedule.yaml     ← ARQ batch job zamanlaması
│   ├── teqlif-agent/     ← Dağıtık küme ajanı (CRDT gossip)
│   ├── nodeX/            ← Her node için systemd/nginx/config şablonları
│   └── scripts/          ← bootstrap, teqlif-restart
└── README.md             ← ARC42 mimari dokümanı (genel bakış)
```

### ⚑ Tek Kaynak Kuralı

**Sistem mimarisine, yazılım/component/tool/OS/ağ/node config'lerine dair her şey `deploy/scale/V2.1/` altındadır.**
Bu dizin cluster'ın yaşayan belgesidir — bir node'un nasıl kurulduğunu, hangi parametrelerle çalıştığını, hangi servislerin koştuğunu öğrenmek için buraya bak:
- Mimari → `documents/01_architecture.md`
- Cluster topolojisi → `cluster.yaml`
- Job zamanlaması → `schedule.yaml`
- Node bazlı systemd/nginx/WG/config şablonları → `nodeX/`
- Deployment scriptleri → `scripts/`
- Dağıtık ajan → `teqlif-agent/`

**`secrets.env` sadece lokalde bulunur — git'e girmez, node'lara scp ile taşınmaz.**
Node'lardaki canlı secret'lar `/project/teqlif/config/.env.production` vb. yollarda zaten yerleşiktir.
Yeni bir secret eklenecekse: lokalde `secrets.env` → node'da ilgili `.env` dosyasına manuel eklenir.

---

**İnfrastrüktür işi** için: `deploy/scale/V2.1/documents/01_architecture.md` yeterli.
**Backend/feature işi** için: `backend/app/` kodunu doğrudan oku.
**Mobile işi** için: `mobile/lib/` kodunu doğrudan oku.

---

## Cluster Node'ları

| Node | WG IP | Public IP | Rol |
|------|-------|-----------|-----|
| node1 | 10.10.0.1 | 193.70.46.74 | Production API + Worker + MinIO + PostgreSQL + Redis (master) |
| node2 | 10.10.0.2 | 135.125.223.43 | Backup + Mail (Stalwart) + Redis (replica) |
| node3 | 10.10.0.3 | 51.75.74.124 | LiveKit Streaming #1 |
| node4 | 10.10.0.4 | 135.125.175.223 | LiveKit Streaming #2 |
| node5 | 10.10.0.5 | 45.146.252.165 | Staging + AI Proxy secondary (WG port: **443**) |
| node6 | 10.10.0.6 | 5.249.165.10 | AI Proxy primary (Gemini, Virginia US) |
| nodeData | 10.10.0.10 | 51.91.14.87 | ClickHouse + teqlif-tracking + ARQ Lambda worker |
| nodeMonitor | 10.10.0.99 | 94.16.105.135 | Prometheus + Loki + Grafana + Alertmanager + Uptime Kuma |
| node101 | 10.10.0.101 | 195.206.234.142 | Offsite DR (Restic REST Server, 1 TB HDD) |

**SSH:** `ssh nodeX` (SSH config'de tanımlı takma adlar)
**Repo yolu (her node'da):** `/var/www/teqlif.com`

---

## Deploy Workflow — ZORUNLU

```
1. Değişikliği lokalde yap
2. git push
3. İlgili node'larda: cd /var/www/teqlif.com && git pull --ff-only
4. Servisleri restart/reload et
```

**SCP YASAK** — tek istisna: git'e girmeyen secret dosyaları (`.env`, WireGuard private key, vb.).
Config dosyaları (nginx.conf, livekit.yaml vb.) asla scp ile kopyalanmaz; repo'dan git pull ile çekilir.
Live config'de secret varsa `sed` ile sadece değişen satır güncellenir, dosya baştan yazılmaz.

---

## Sudo Kuralları

| Node | Sudo |
|------|------|
| nodeMonitor | **Her zaman parola gerektirir** — passwordless YASAK (güvenlik kararı) |
| node1/2/3/4/5/6/nodeData/node101 | `sudo -n` (passwordless sudo) çalışır |

nodeMonitor'de uzaktan sudo gerektiren işlem için kullanıcıdan interaktif SSH açıp manuel çalıştırmasını iste.

---

## Servis Restart Kalıpları

**Backend deploy (node1):**
```bash
ssh node1 "cd /var/www/teqlif.com && git pull --ff-only && sudo systemctl restart teqlif.service teqlif-worker.service teqlif-worker-critical.service teqlif-worker-video.service"
```

**Staging deploy (node5):**
```bash
ssh node5 "cd /var/www/teqlif.com && git pull --ff-only && sudo systemctl restart teqlif-staging.service teqlif-worker-staging.service teqlif-worker-critical-staging.service teqlif-worker-video-staging.service"
```

**Tüm cluster git pull:**
```bash
for n in node1 node2 node3 node4 node5 node6 nodeData node101; do
    ssh $n "cd /var/www/teqlif.com && git pull --ff-only" &
done; wait
```

**teqlif-restart scripti** (nodeMonitor hariç her node'da): `sudo teqlif-restart`

---

## WireGuard Bağlantı Testleri

Mac'ten `10.10.0.x` ping **çalışmaz** — Mac WG mesh'e dahil değil.
Bağlantı testlerini nodeMonitor üzerinden yap:
```bash
ssh nodeMonitor "ping -c1 10.10.0.X"
```

---

## Mimari — Kritik Noktalar

**Event-driven:** Polling timer yok. WS event'leri `AppEventBus` üzerinden typed event olarak dağıtılır.
- Backend: `app/services/app_event_publisher.py` → WS broadcast
- Mobile: `core/app_event_bus.dart` → Riverpod provider'lar dinler

**teqlif-agent (CRDT gossip mesh):** Her node'da `/opt/teqlif-agent/agent.py` çalışır.
- SQLite CRDT + HTTP gossip ile job sağlığını cluster geneline yayar
- `watchdog.py`: ARQ job sinyallerini Redis'ten okur (`teqlif:agent:job_ok`)
- `healer.py`: systemd servisleri izler, `failed` durumunda otomatik restart
- Config: `deploy/scale/V2.1/teqlif-agent/configs/<node>.yaml`

**ARQ Workers:** Job tamamlandığında `HSET teqlif:agent:job_ok <job_name> <iso_ts>` yazar.
Zamanlama: `deploy/scale/V2.1/schedule.yaml`

**Backup akışı:** nodeData → ClickHouse backup → node2'ye rsync. node2 kendi PG/Redis/MinIO/Mail backup'larını alır. Haftalık pg_basebackup + restic offsite → node101.

**CrowdSec:** Her node'da `crowdsec.service` + `crowdsec-firewall-bouncer.service` (nftables). Cloudflare IP list sync: node1'de `crowdsec-cf-sync.timer` (custom script, 300s).

---

## Live Config Drift Uyarısı

`/etc/nginx/nginx.conf`, `/etc/wireguard/wg0.conf`, `/etc/redis/redis.conf` gibi dosyalar secret içerdiğinden git'e girmez. Repo şablonları ile live arasında zaman içinde drift oluşabilir.
Karşılaştırma: `diff deploy/scale/V2.1/nodeX/resources/.../dosya <(ssh nodeX "sudo cat /etc/.../dosya")`

---

## Geliştirme Felsefesi ve Standartlar

### Referans Sistemler
teqlif, aşağıdaki sistemlerle aynı mühendislik kalitesinde geliştirilir:
- **WhatsApp** — mesajlaşma güvenilirliği, gerçek zamanlı teslim, uçtan uca bütünlük
- **Instagram** — feed algoritması, medya işleme, bildirim sistemi, story/live akışı
- **Whatnot** — canlı yayın açık artırma motoru, gerçek zamanlı teklif senkronizasyonu
- **Sahibinden** — C2C pazaryeri ölçeği, ilan yönetimi, güven & doğrulama katmanları

Her özellik bu sistemlerin production mühendislik pratikleriyle kıyaslanabilir kalitede tasarlanır ve implemente edilir.

### Mimari Prensipler

**ADR (Architecture Decision Records):**
Tüm önemli mimari kararlar README.md §9'da ADR olarak kayıt altındadır. Yeni bir karar alındığında ADR numarası ile belgelenir. Mevcut ADR kararlarına aykırı değişiklik önerilmez; gerekiyorsa önce yeni ADR yazılır.

**Clean Architecture:**
- Katmanlar arası bağımlılık tek yönlü: router → use_case → repository → model
- Use case'ler framework bağımsız iş mantığını kapsar
- Repository pattern: veri kaynağı (PG, Redis, CH, MinIO) use case'ten soyutlanır
- Dependency injection: FastAPI `Depends()` ve Riverpod `Provider` ile

**Clean Code:**
- Fonksiyonlar tek sorumluluk taşır
- İsimlendirme niyeti açıklar — yorum gerektirmez
- Magic number yok; sabitler `constants/` altında
- Hata yönetimi: domain exception'lar (`ForbiddenException`, `NotFoundException` vb.), HTTP layer'da map edilir

**MVVM (Mobile):**
- `screens/` → View (sadece UI, iş mantığı yok)
- `providers/` → ViewModel (Riverpod `NotifierProvider`/`AsyncNotifierProvider`)
- `repositories/` → Model/data katmanı
- ViewModel'lar birbirini doğrudan çağırmaz; `AppEventBus` üzerinden event iletişimi

**OTA (Over-The-Air) Uyumluluğu:**
- Kritik iş mantığı backend'de; mobil sadece sunum katmanı
- API versiyonlaması: breaking change'ler yeni endpoint açar, eskisi deprecate edilir
- Feature flag yaklaşımı: yeni özellikler backend'den toggle edilebilir

**ARB (Application Resource Bundle — i18n):**
- Tüm kullanıcıya görünen string'ler `.arb` dosyalarında tanımlıdır (`mobile/lib/l10n/`)
- Hard-coded Türkçe/İngilizce string yasak; `AppLocalizations.of(context)` kullanılır
- Yeni string eklenirken tüm desteklenen dillere çeviri eklenir (eksik bırakılmaz)
- Backend push notification ve e-posta metinleri de çok dilli: `app/constants/i18n/`

### Endüstriyel Pratikler

- **Güvenlik önce:** Her input boundary'de validation, parametrik sorgular, rate limiting, IDOR koruması
- **Gözlemlenebilirlik:** Her servis Prometheus metrikleri + Loki log akışı + Telegram alert üretir
- **Idempotency:** Kritik işlemler (ödeme, transfer, bildirim) tekrar çalıştırılabilir tasarlanır
- **Graceful degradation:** Bir bileşen (AI proxy, CH) düşse çekirdek akış etkilenmez
- **Backpressure:** ARQ queue derinliği izlenir; `critical > 500` anında alert
- **Veri bütünlüğü:** Finansal işlemler (wallet, transfer) database transaction içinde; WORM arşivi TTK/MASAK uyumlu

---

## Mimari Karar Referansları (ADR §)

| ADR | Konu |
|-----|------|
| §63 | ARQ worker'lar `BindsTo` yerine `After=teqlif.service` |
| §64 | node-exporter textfile collector + SMART, Alertmanager inhibit_rules |
| §65 | nginx: `limit_req_status 429`, LiveKit webhook WG üzerinden, PRO expiry 15dk |
| §66-69 | Güvenlik: CH parametrik sorgu, MinIO IDOR, Redis cache flood, XSS/OTP |
| §70 | ClickHouse backup nodeData'ya taşındı (node2'den kaldırıldı) |
| ADR-16 | nginx per-project subdirectory izolasyonu: `conf.d/<proje>/`; `00-shared/` global; `sync_nginx()` sadece kendi subdir'ine dokunur |
| ADR-17 | nginx güvenlik taban çizgisi: `$remote_addr` (IP spoofing önlemi), `$global_blocked_ip`, `00-default-reject.conf`, CF mTLS, `Connection ""` keepalive, `/static/` başlık tekrarı |
| ADR-18 | Stalwart mail sunucusu hostname: proje-nötr `mail.tucibeyin.com` (teqlif.com değil); CrowdSec custom parser/scenario auth.failed → nftables ban |
