# nodeData — Teknik Özellikler ve Servis Envanteri

## Donanım (OVH Gravelines FR — Bare Metal)

| Özellik | Değer |
|---------|-------|
| Model | Supermicro X11SDV-4C-TLN2F |
| CPU | Intel Xeon D-2123IT (4 core / 8 thread, 2.20–3.00 GHz) |
| RAM | 31 GB DDR4 |
| Disk | ~928 GB (RAID /dev/md3) |
| OS | Debian GNU/Linux 13 (trixie) |
| Public IP | 51.91.14.87 |
| WireGuard IP | 10.10.0.10 |
| Rol | Data & Analytics (prod) |

## Servisler

| Servis | Port/Adres | Açıklama |
|--------|------------|----------|
| `clickhouse-server` | `127.0.0.1:8123` (HTTP), `127.0.0.1:9000` (TCP), `10.10.0.10:9363` (Prometheus) | Prod analytics DB — `teqlif_prod_analytics` |
| `teqlif-tracking` | `127.0.0.1:8300` → nginx `tracking.teqlif.com` | PG-free FastAPI tracking service |
| `teqlif-worker` | ARQ queue: `nodedata` | Batch ML/analytics jobs (WorkerSettingsNodeData) |
| `teqlif-agent` | WG gossip port `10.10.0.10:19100` | Cluster control plane agent |
| `node_exporter` | `10.10.0.10:9100` | Prometheus OS metrikleri |
| `promtail` | `127.0.0.1:9080` | Log toplama → Loki (10.10.0.99:3100) |
| `crowdsec` | — | Saldırı tespiti |
| `nginx` | `443` (Certbot SSL) | Reverse proxy — `tracking.teqlif.com` |

## Timer / Cron

| Timer | Schedule | İş |
|-------|----------|----|
| `teqlif-clickhouse-backup.timer` | Günlük 03:20 UTC | CH `teqlif_prod_analytics` → S3/restic backup |

## ClickHouse Veritabanı

**DB:** `teqlif_prod_analytics`

| Tablo | Engine | Açıklama |
|-------|--------|----------|
| `user_events` | MergeTree | Kullanıcı davranış olayları |
| `search_events` | MergeTree | Arama sorguları |
| `swipe_live_events` | MergeTree | Swipe-live etkileşimleri |
| `direct_sale_events` | MergeTree | Doğrudan satış olayları |
| `feed_analytics` | MergeTree | Feed gösterim analitiği |
| `mv_listing_events_daily` | MaterializedView | Günlük listing özet |

## Veri Akışı

```
[Mobil Client]
     │
     │ POST /e/u, /e/s, /e/ub
     ▼
[tracking.teqlif.com] → [nginx nodeData] → [teqlif-tracking :8300]
                                                    │
                                               Redis buffer
                                             ch_buf:* (node1 Redis)
                                                    │
                                           30s flush (ARQ)
                                                    │
                                                    ▼
                                      [ClickHouse nodeData :8123]
                                       teqlif_prod_analytics.*
                                                    │
                                           [ARQ WorkerSettingsNodeData]
                                            queue: nodedata
                                           ML/batch analytics jobs
```

## Redis Bağlantısı

nodeData'nın kendi Redis'i yoktur. `node1:6379` (core Redis) üzerinden:
- ARQ buffer: `ch_buf:*` key'leri → `flush_clickhouse_buffers_task` (30s)
- ARQ task queue: `nodedata` queue

## WireGuard Mesh

nodeData tüm V2.1 node'larıyla peer: node1–6, nodeMonitor (10.10.0.99), node101 (10.10.0.101).

## nodeMonitor İzleme

| Job | Hedef | Ne izlenir |
|-----|-------|------------|
| `nodedata` | `10.10.0.10:9100` | OS / donanım metrikleri |
| `nodedata-clickhouse` | `10.10.0.10:9363` | CH query/merge/memory metrikleri |
| Promtail → Loki | `10.10.0.99:3100` | journal, CH log, nginx, tracking/worker log |

## teqlif-agent

- gossip_port: 19100 (WireGuard)
- monitor_services (TCP port kontrolü): `teqlif-tracking`, `clickhouse-server`
- watched_services (systemd sağlık izleme — SSOT): `teqlif-agent`, `clickhouse-server`, `teqlif-tracking`, `teqlif-worker`
- Peers: nodeMonitor (prio 1), node2 (prio 2), node1 (prio 3), node5–6–3–4 (prio 4–7), node101 (prio 10)
- `/etc/teqlif-agent/env` → `REDIS_URL` buradan okunur

## Gereksinimler (Bootstrap Sonrası Elle Yapılacaklar)

```bash
# 1. teqlif-agent env'ine Redis URL ekle
echo "REDIS_URL=redis://:<core_redis_pass>@10.10.0.1:6379/0" | \
  sudo tee /etc/teqlif-agent/env
sudo systemctl restart teqlif-agent

# 2. ClickHouse backup timer başlat (ilk bootstrap'ta eksik kalıyor)
sudo systemctl start teqlif-clickhouse-backup.timer
```
