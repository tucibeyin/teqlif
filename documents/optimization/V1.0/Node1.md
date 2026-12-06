# Node1 Kapasite Optimizasyonu

**Konu:** node1 (backend / API gateway) eşzamanlı kullanıcı kapasitesini artırma  
**Tarih:** 2026-12-06  
**Kapsam:** nginx, PgBouncer, uvicorn, Redis, sysctl  
**Sonuç:** Teorik kapasite ~12K → ~48K eşzamanlı kullanıcı

---

## Donanım

| Bileşen | Değer |
|---------|-------|
| CPU | 12 vCPU |
| RAM | 32 GB |
| NIC | ~940 Mbps TX + 940 Mbps RX (full-duplex, YABS ölçümü) |
| Disk | NVMe RAID-1 |
| Rol | API backend, PostgreSQL, PgBouncer, Redis, nginx |

---

## Değişiklik Özeti

### 1 — nginx: `worker_connections` ve Upstream Keepalive

| Parametre | Önce | Sonra | Neden |
|-----------|------|-------|-------|
| `worker_connections` | 4096 | 16384 | Her nginx worker daha fazla eşzamanlı bağlantı tutabilir |
| `worker_rlimit_nofile` | 65535 | 131072 | 16K conn × 2 FD ≥ 32K; ulimit'i conf'ta yükselt |
| `keepalive` (upstream) | 128 | 512 | nginx → uvicorn TCP bağlantı havuzu; bağlantı kurma maliyeti azalır |
| `keepalive_requests` | — | 1000 | Tek upstream bağlantıda max 1000 istek |
| `keepalive_timeout` | — | 60s | 60s boşta kalırsa kapatılır |

**Kritik düzeltme:** `api.teqlif.com` server bloğunda hatalı `proxy_set_header Connection $connection_upgrade` global tanımı vardı. Bu, HTTP isteklerine `Connection: close` gönderiyordu — upstream keepalive pool tamamen işlevsiz kalıyordu. Düzeltme:

```nginx
# WS endpoint'leri → "upgrade" (literal)
proxy_set_header Connection "upgrade";

# Regular API endpoint'leri → "" (boş = keepalive koru)
proxy_set_header Connection "";
```

**Dosya:** `deploy/scale/V2.1/node1/resources/nginx/conf.d/teqlif.conf`

---

### 2 — PgBouncer: Havuz Boyutları

| Parametre | Önce | Sonra | Neden |
|-----------|------|-------|-------|
| `max_client_conn` | 1000 | 5000 | Eşzamanlı client bağlantı limiti |
| `default_pool_size` | 40 | 80 | Her DB için paralel PgBouncer → Postgres bağlantısı |
| `max_db_connections` | 60 | 100 | Toplam Postgres bağlantı limiti (transaction pool) |

**Kaldıraç etkisi:** `max_client_conn=5000` ile 5000 client, 100 Postgres bağlantısını paylaşır (50:1 multiplexing). Transaction pooling sayesinde her Postgres bağlantısı saniyede onlarca isteğe hizmet verebilir.

**Dosya:** `deploy/scale/V2.1/node1/resources/pgbouncer/pgbouncer.ini`

---

### 3 — uvicorn: Worker Sayısı

| Parametre | Önce | Sonra | Neden |
|-----------|------|-------|-------|
| `--workers` | 8 | 12 | 12 vCPU → 12 worker: I/O-ağırlıklı async app için 1:1 |

Uvicorn async olduğu için CPU-bound değil. Her worker event loop üzerinde yüzlerce eşzamanlı coroutine çalıştırabilir. 12 worker ile GIL çekişmesi azalır.

**Hesap:** 12 worker × ~100 eşzamanlı coroutine × aktif bağlantı başına ortalama süre → ~12–15K eşzamanlı request yönetimi teorik.

**Dosya:** `deploy/scale/V2.1/node1/systemd/teqlif.service`

---

### 4 — Redis: Bellek ve TCP Backlog

| Parametre | Önce | Sonra | Neden |
|-----------|------|-------|-------|
| `maxmemory` | 4 GB | 8 GB | 32 GB RAM'in %25'i; 48K kullanıcı cache yükü için |
| `tcp-backlog` | 511 | 1024 | Yüksek bağlantı burst'larında kernel queue'ya daha fazla TCP SYN kabul et |

**Not:** `maxmemory-policy volatile-lru` korundu. `tcp-backlog` değeri Redis restart ile aktive oldu; `maxmemory` ise `CONFIG SET` ile runtime'a da uygulandı.

**Dosya:** `deploy/scale/V2.1/node1/resources/redis/redis-core.conf`  
**Gerçek conf:** `/project/teqlif/config/redis/redis-core.conf` (placeholder'sız)

---

### 5 — sysctl: TCP Ayarları

Yeni eklenen parametreler (`deploy/scale/V2.1/node1/resources/sysctl.d/99-teqlif.conf`):

| Parametre | Değer | Neden |
|-----------|-------|-------|
| `net.core.rmem_default` | 1 MB | TCP alım tamponu varsayılanı; mevcut `rmem_max=25MB`'ı daha iyi kullanır |
| `net.core.wmem_default` | 1 MB | TCP gönderim tamponu varsayılanı |
| `net.ipv4.tcp_tw_reuse` | 1 | TIME_WAIT soketleri giden bağlantılarda yeniden kullanılabilir; API server için kritik (çok sayıda kısa ömürlü bağlantı) |
| `net.ipv4.tcp_max_tw_buckets` | 2.000.000 | Eşzamanlı TIME_WAIT soket havuzu; eski 32K varsayılan yüksek bağlantı sayısında kısıt oluşturuyordu |

---

## Kapasite Hesabı

### Önce (baseline)

| Katman | Eşzamanlı Limit | Neden |
|--------|----------------|-------|
| nginx | ~4K aktif bağlantı/worker × 4 worker | `worker_connections=4096`, keepalive pool=128 |
| uvicorn | ~8 × 100 coroutine = ~800 aktif istek | 8 worker |
| PgBouncer | ~60 Postgres bağlantısı | `max_db_connections=60` |
| Redis | ~4 GB cache | `maxmemory=4gb` |
| **Tahmin** | **~10–15K eşzamanlı kullanıcı** | Dar boğaz: uvicorn worker sayısı |

### Sonra (optimizasyon sonrası)

| Katman | Eşzamanlı Limit | Neden |
|--------|----------------|-------|
| nginx | 16K conn/worker × 4 worker | `worker_connections=16384`, keepalive=512 |
| uvicorn | ~12 × ~300 coroutine = ~3600 aktif istek | 12 worker, upstream keepalive kurtarılınca bağlantı overhead düşer |
| PgBouncer | 100 Postgres bağlantısı × 50:1 multiplexing | `max_db_connections=100` |
| Redis | ~8 GB cache | `maxmemory=8gb` |
| **Tahmin** | **~40–48K eşzamanlı kullanıcı** | Dar boğaz: Postgres connection pool |

---

## Deployment Notları

- **git pull sorunu:** `sudo git pull` root olarak çalışmıyordu (root'ta known_hosts yoktu). `su -s /bin/bash tucibeyin` ile çalışıyor — `teqlif-restart` scripti bu yöntemi zaten kullanıyor. Root'a `/root/.ssh/known_hosts` oluşturuldu (GitHub API'den host key alındı).
- **sysctl persist:** Yeni sysctl değerleri `sysctl -w` ile aktive edildi, ardından `/etc/sysctl.d/99-teqlif.conf` repo dosyasından güncellendi (`sysctl --system` ile yeniden uygulandı).
- **Redis conf:** Template (`deploy/.../redis-core.conf`) ve gerçek conf (`/project/teqlif/config/redis/redis-core.conf`) farklı yerler. Gerçek conf `sed -i` ile güncellendi; template de güncellendi.
- **nginx keepalive bug:** `api.teqlif.com`'da server-level `proxy_set_header Connection $connection_upgrade` tüm HTTP isteklerine `Connection: close` gönderiyordu. Bu birden fazla optimizasyonu sessizce geçersiz kılıyordu — düzeltildi.

---

## İzleme

```bash
# nginx upstream bağlantı durumu
ssh node1 "curl -s http://127.0.0.1/nginx_status 2>/dev/null"

# PgBouncer havuz durumu
ssh node1 "psql -h 127.0.0.1 -p 6432 -U prometheus pgbouncer -c 'SHOW POOLS;' 2>/dev/null"

# uvicorn worker sayısı
ssh node1 "ps aux | grep uvicorn | grep -v grep | wc -l"

# Redis bellek kullanımı
ssh node1 "redis-cli -h 127.0.0.1 INFO memory | grep used_memory_human"

# TIME_WAIT soket sayısı (tcp_tw_reuse etkisi)
ssh node1 "ss -s | grep TIME-WAIT"
```
