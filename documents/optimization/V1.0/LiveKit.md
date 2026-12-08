# LiveKit / Stream Altyapı Analizi

**Konu:** 15 eş zamanlı yayın, 1000 eş zamanlı izleyici senaryosunda hazırlık analizi  
**Tarih:** 2026-12-06  
**Kapsam:** LiveKit konfigürasyonu, OS tuning, Nginx, Cloudflare, uygulama katmanı, bant genişliği

---

## Mevcut Altyapı Özeti

| Bileşen | Detay |
|---------|-------|
| LiveKit node'ları | node3 (live2), node4 (live3) — her biri 6 vCPU, 11.7GB RAM |
| LiveKit versiyonu | 1.13.7 |
| Edge routing | `EdgeOrchestrator` — CPU %30 + katılımcı %70 composite score |
| TURN | Her node'da yerleşik, TLS 5349 + UDP 3478 |
| Redis bağlantısı | HAProxy HA (127.0.0.1:6379 → node1 primary / node2 backup) |
| Backend | node1 — 12 vCPU, 32GB RAM, 12 uvicorn worker |
| Cloudflare | teqlif.com → Proxied; live2/live3.teqlif.com → DNS Only ✅ |

---

## Bant Genişliği Tahmini (1000 izleyici, 15 yayın)

| Parametre | Değer |
|-----------|-------|
| Ortalama yayın kalitesi | ~1.0–1.5 Mbps (mobil yayın) |
| 1000 izleyici, dengeli dağılım | 500/node × 1.5 Mbps = **750 Mbps/node** |
| 1000 izleyici, popüler yayın konsantrasyonu | 800/node × 1.5 Mbps = **1.2 Gbps/node** |
| node3/node4 NIC kapasitesi | ~2 Gbps (YABS ölçümü) |

**→ Dengeli dağılımda 750 Mbps: 2 Gbps NIC için rahat. Popüler yayın konsantrasyonunda 1.2 Gbps: hâlâ yönetilebilir. Teorik max ~1250 izleyici/node.**

---

## Sorun 1 — TURN Relay Port Çakışması 🔴 (Kritik)

**Node:** node3, node4  
**Dosya:** `deploy/scale/V2.1/node3/resources/sysctl.d/99-teqlif.conf` + `livekit.yaml`

**Mevcut durum:**
```yaml
# livekit.yaml
turn:
  relay_range_start: 50000
  relay_range_end: 60000
```
```conf
# 99-teqlif.conf (node3/node4)
net.ipv4.ip_local_port_range = 10000 65535
```

**Sorun:** Linux çekirdeği giden bağlantılar için 10000–65535 aralığından ephemeral port atar. TURN relay 50000–60000 aralığında port alır. Yük altında kernel, TURN'ün ayırmaya çalıştığı porta zaten bir TCP/UDP soketi atamış olabilir. Sonuç: `EADDRINUSE` → relay allocation başarısız → NAT arkasındaki izleyiciler bağlanamaz (sessiz hata, TURN fallback çalışmaz).

**Etkilenen senaryolar:** Türkiye'de mobil operatörler (Turkcell, Vodafone) ve CGN (Carrier-Grade NAT) kullanan ISP'ler TURN'e düşer.

**Çözüm:**
```conf
# 99-teqlif.conf — node3 ve node4'te değiştir
net.ipv4.ip_local_port_range = 10000 49999   # 50000-60000 TURN'e bırak
```

**Uygulama:**
```bash
# node3 ve node4 — sysctl dosyasını güncelle, anında uygula
ssh node3 "sysctl -w net.ipv4.ip_local_port_range='10000 49999'"
ssh node4 "sysctl -w net.ipv4.ip_local_port_range='10000 49999'"
```
Sonra `99-teqlif.conf` dosyası da güncellenmeli (kalıcı).

**Öncelik:** Kritik — NAT arkasındaki izleyicilerin %20–40'ı etkilenebilir.  
**Durum:** ✅ Uygulandı — node3+node4 sysctl kalıcı olarak güncellendi (`10000 49999`), anında aktive edildi

---

## Sorun 2 — EdgeOrchestrator Kapasite Cap'i Düşük 🔴 (Yüksek)

**Dosya:** `backend/app/services/edge_orchestrator.py:19`

**Mevcut kod:**
```python
_MAX_MEDIA_PARTICIPANTS = 500  # medya score normalizasyon kapasitesi
```

**Score formülü:**
```python
def score(m: dict) -> float:
    p = m.get("services", {}).get("livekit", {}).get("participants", 0)
    p_pct = min(p / _MAX_MEDIA_PARTICIPANTS * 100, 100)  # 500'de cap → %100
    return m.get("cpu_percent", 50.0) * 0.3 + p_pct * 0.7
```

**Sorun:** 1000 izleyici 2 node'a dağıldığında her node ~500 katılımcıya ulaşır. `min(500/500 * 100, 100) = 100` → her iki node da maksimum `p_pct = 100`'e çarpar. CPU farkı %30 ağırlık taşıdığından iki node pratikte birbirine yakın score alır — load balancing körleşir, yeni yayınlar rasgele dağıtılır.

Daha kötüsü: 500 katılımcı henüz ½ kapasitedeyken score `100`'e ulaşıyor, yani orchestrator "bu node dolu" kararı verebilir ve yeni yayınları tek bir node'a yığabilir.

**Çözüm:**
```python
# edge_orchestrator.py
_MAX_MEDIA_PARTICIPANTS = 1500  # 2 Gbps NIC @ 1.2 Mbps/viewer → 1667 max, %90 = 1500 cap (node başına)
```

**Not:** Bu değer **node başına** normalizasyon limitidir; orchestrator her node'u bağımsız değerlendirir. Toplam sistem kapasitesi = 1500 × 2 node = **3000 izleyici**. 2 Gbps NIC × %90 ÷ 1.2 Mbps = ~1500. 750 izleyicide p_pct=50% → iki node arasında yeterli fark korunur, routing etkin kalır.

**Öncelik:** Yüksek  
**Durum:** ✅ Uygulandı — `_MAX_MEDIA_PARTICIPANTS = 1500` (edge_orchestrator.py:19)

---

## Sorun 3 — UDP Paket Backlog Yetersiz (node3/node4) 🟡 (Orta)

**Node:** node3, node4  
**Dosya:** `deploy/scale/V2.1/node3/resources/sysctl.d/99-teqlif.conf`

**Mevcut durum:**
```
net.core.netdev_max_backlog  →  ayarlanmamış (kernel default = 1000)
net.core.rmem_default        →  1048576 (1MB)
```

**node1 ile karşılaştırma:**
```conf
# node1 sysctl — var, node3/4'te yok
net.core.netdev_max_backlog = 8192
```

**Sorun:** `netdev_max_backlog = 1000`, NIC'ten gelen paketler işlenemeden dolabilecek kuyruğu ifade eder. UDP-yoğun (WebRTC RTP/RTCP) bir node için 1000 yetersiz. 500 izleyici aynı anda RTP paket gönderirken (kalp atışı, RTCP FB) ani burst'lerde paket düşüşü yaşanabilir.

`rmem_default = 1MB` ise her UDP soketinin varsayılan alım tamponu. 500 izleyici bağlantısında kernel toplam 500MB UDP buffer talep edebilir; bu rmem_max = 25MB'ı aşmadığı için sorun değil — ancak burst'lerde buffer underrun riski var.

**Çözüm:**
```conf
# node3 ve node4 — 99-teqlif.conf'a ekle
net.core.netdev_max_backlog = 8192
net.core.rmem_default = 4194304    # 4MB default UDP buffer
```

**Öncelik:** Orta (paket düşüşü → yeniden iletim → gecikme)  
**Durum:** ✅ Uygulandı — node3+node4 sysctl'e eklendi, anında aktive edildi

---

## Sorun 4 — `max_participants` Guard Yok 🟡 (Orta)

**Dosya:** `deploy/scale/V2.1/node3/resources/livekit/livekit.yaml`

**Mevcut:**
```yaml
room:
  empty_timeout: 300
  departure_timeout: 20
  # max_participants: ayarlanmamış → sınırsız
```

**Sorun:** Popüler bir yayıncı (10K takipçi) yayın açarsa, ilk birkaç dakikada 800+ izleyici aynı node'a yönlendirilebilir. 800 izleyici × 1.5 Mbps = 1.2 Gbps outbound → 1 Gbps NIC doygunluğu.

LiveKit SFU mimarisinde tüm subscriber'ların trafiği publishing node'dan çıkar. Yük dağıtımı için relay/cascade gerekmez (küçük ölçekte), ancak tek odaya 800+ kişi gelirse node tıkanır.

**Çözüm (kısa vadeli):**
```yaml
# livekit.yaml — node3 ve node4
room:
  empty_timeout: 300
  departure_timeout: 20
  max_participants: 800   # 800 × 1.5 Mbps = 1.2 Gbps → %60 NIC, diğer odalar için 800 Mbps kalır
```

**Çözüm (uzun vadeli):** LiveKit'in `distribution_config` ile relay/cascade mimarisi kurarak büyük odaları birden fazla node'a dağıtmak. Bu ciddi bir implementasyon gerektiriyor, şimdilik `max_participants` yeterli.

**Öncelik:** Orta  
**Durum:** ✅ Uygulandı — `max_participants: 800` (600'den güncellendi), node3+node4'e uygulandı

---

## Sorun 5 — Stream WebSocket nginx Timeout 🟡 (Orta)

**Dosya:** `deploy/scale/V2.1/node1/resources/nginx/conf.d/teqlif.conf`

**Mevcut nginx WS kuralı:**
```nginx
location ~ ^/api/(chat|auction|messages|notifications)/.*ws {
    proxy_read_timeout 3600s;
    proxy_send_timeout 3600s;
}
```

**Sorun:** Yayın izleyici WebSocket yolu (`/api/streams/*/ws` veya benzeri) bu `location` bloğuna girmiyor. `^/api/(chat|auction|messages|notifications)` pattern'ı `streams`'i kapsamıyor. Eğer stream viewer socket mevcutsa, `/api/` bloğundaki `proxy_read_timeout 300s` ile 5 dakikada düşer.

Cloudflare katmanında da ek kısıt var: Free/Pro planda WebSocket'lerde Cloudflare inactivity timeout = 100 saniye. `teqlif.com` Proxied olduğundan `/api/streams/` üzerinden giden WS'ler 100 saniye inaktif kalırsa Cloudflare tarafından kesilir. Backend nginx'in 300s veya 3600s timeout'u bunu engelleyemez.

**Çözüm:**
1. Stream viewer WS endpoint varsa nginx kuralına ekle:
```nginx
location ~ ^/api/(chat|auction|messages|notifications|streams)/.*ws {
    proxy_read_timeout 3600s;
    ...
}
```
2. Stream WS'de en az 30s'de bir keepalive ping gönder (Cloudflare 100s limitini aşmamak için).

**Öncelik:** Orta (WS endpoint kullanılıyorsa kritik)  
**Durum:** ✅ Yanlış Alarm — `streams.py` router'ında WebSocket endpoint yok; tüm WS yolları mevcut `location` bloklarıyla zaten kapsanıyor

---

## Sorun 6 — Kayıt (Recording) Yükü 🟡 (Orta)

**Dosya:** `backend/app/tasks/stream_recording_tasks.py`, `backend/app/use_cases/streams/commands/lifecycle_commands.py`

**Mevcut:** `stream_recording_tasks.py` ADR §19 uyarınca gizli abone (aiortc) pattern'ı kullanıyor. Yayın başladığında recording agent LiveKit odaya katılır, RTP stream'i alır, ffmpeg ile encode eder.

**Sorun:** 15 eş zamanlı yayın = 15 eş zamanlı recording process. Her recording:
- 1 LiveKit subscriber slot kullanır (+15 katılımcı sayısına eklenir)
- ffmpeg real-time transcode: ~0.5–1 vCPU/kayıt
- 15 kayıt × 1 vCPU = 15 vCPU — hangi node recording yapıyorsa doyar

Recording node'un hangi node olduğu `edge_orchestrator._pick_media()` tarafından belirleniyor. Yani recording agentları da media node'lara dağıtılıyor ve hem CPU hem katılımcı sayısını etkiliyor.

**Çözüm:**
1. Recording için ayrı `ServiceType.RECORDING` node tipi veya recording-only node ata (şu an yoksa, kısa vadede acceptable risk)
2. Acil önlem: `max_concurrent_recordings` limiti ekle — 15 yayında sınır koy (örn. 8)

**Öncelik:** Orta (büyük etkinlikte aktive olur)  
**Durum:** ✅ Uygulandı — `max_concurrent_recordings: 5` (cluster.yaml) + `recorder.py:_start_recording` guard

---

## Mevcut Durum — İyi Olanlar ✅

| Alan | Değer | Yorum |
|------|-------|-------|
| UDP buffer (max) | rmem_max = wmem_max = 25MB | WebRTC burst için yeterli |
| Congestion control | BBR + fq | Video akışı için optimal |
| TURN TLS | 5349 TLS + 3478 UDP | Güvenli, her iki protokol aktif |
| LimitNOFILE | 65535 | 500 viewer → ~2000 FD → yeterli |
| Redis HA | HAProxy primary/backup | Livekit session durumu güvenli |
| Edge orchestrator | CPU+participant composite | Yük dengeleme aktif |
| somaxconn | 65535 | TCP backlog yeterli |
| LiveKit DNS-Only | live2/live3.teqlif.com | WebRTC media Cloudflare'e gitmiyor ✅ |
| Node belleği | 11.7GB / 10.9GB free | LiveKit Go binary ~300-800MB kullanır |
| Node CPU | 6 vCPU, %97 idle şu an | Yük kapasitesi mevcut |
| room.departure_timeout | 20s | Hızlı temizleme |
| room.empty_timeout | 300s | Oda leak yok |
| Webhook | Yapılandırılmış | Backend event'leri alıyor |
| livekit_service.py | Paralel gather + 3s timeout | Tek node timeout tüm API'yi kilitlemiyor |

---

## Yük Senaryosu: 15 Yayın / 1000 İzleyici — Özet Tahmin

```
Altyapı:  node3 (stream3) + node4 (stream4)
Yayın:    15 host × 1 oda/host = 15 oda
İzleyici: 1000 toplam

--- Dengeli dağılım ---
Her node: ~8 yayın, ~500 izleyici
CPU:      8 yayın × routing + ~500 subscriber RTP forward → tahmin %35-50
Bellek:   LiveKit + 500 WS + RTP buffer → ~1.5-2GB
Bant:     500 × 1.5 Mbps = 750 Mbps outbound ✅ (2 Gbps NIC'in %37'si)

--- Kötü senaryo: 1 popüler yayın (600 izleyici tek nodeda) ---
Bant:     600 × 1.5 Mbps = 900 Mbps → 2 Gbps NIC'in %45'i ✅
CPU:      ~60-70% (recording varsa +20%)

--- Çok kötü senaryo ---
600 izleyici + 15 kayıt node3'te → NIC + CPU doyum 🔴
```

**Sonuç:** 2 Gbps NIC ile dengeli dağılımda yük rahat; popüler yayın konsantrasyonunda bile NIC'in yarısı dolmaz. Darboğaz riski kayıt (recording) eş zamanlılığı ve CPU yükündedir.

---

## Öncelikli Aksiyon Listesi

| # | Sorun | Risk | Durum | Dosya |
|---|-------|------|-------|-------|
| **1** | TURN relay port çakışması (`ip_local_port_range`) | 🔴 Kritik | ✅ Uygulandı | `99-teqlif.conf` node3+node4 |
| **2** | `_MAX_MEDIA_PARTICIPANTS = 500` → 1500 (node başına) | 🔴 Yüksek | ✅ Uygulandı | `edge_orchestrator.py:19` |
| **3** | `netdev_max_backlog = 8192` + `rmem_default = 4MB` | 🟡 Orta | ✅ Uygulandı | `99-teqlif.conf` node3+node4 |
| **4** | `max_participants: 800` livekit.yaml'a ekle | 🟡 Orta | ✅ Uygulandı | `livekit.yaml` node3+node4 |
| **5** | Stream WS nginx timeout doğrula/düzelt | 🟡 Orta | ✅ Yanlış Alarm | WS endpoint yok |
| **6** | Recording eş zamanlılık limiti | 🟡 Orta | ⬜ Bekliyor | `stream_recording_tasks.py` |

---

## Cloudflare Kontrol Listesi

| Ayar | Mevcut | Gerekli |
|------|--------|---------|
| live2/live3.teqlif.com | DNS Only | ✅ |
| teqlif.com | Proxied | ✅ |
| WebSocket timeout | Free/Pro: 100s inactivity | WS'lerde 30s ping zorunlu |
| DDoS / rate limit | Aktif | ✅ |
| uploads.teqlif.com | DNS Only | ✅ |

---

## İzleme Önerileri (Etkinlik Günü)

```bash
# node3/node4'te gerçek zamanlı bant genişliği
watch -n2 "ss -s | grep -E 'estab|UDP'; cat /proc/net/dev | grep -E 'eth0|ens'"

# LiveKit katılımcı sayısı (her 10s)
watch -n10 "journalctl -u teqlif-livekit -n1 --no-pager | grep participants"

# EdgeOrchestrator Redis metrikleri
redis-cli -h 127.0.0.1 -p 6379 --no-auth-warning KEYS 'edge:metrics:*' | xargs redis-cli MGET

# TURN port kullanımı
ss -u -n | grep -c ':5[0-9][0-9][0-9][0-9]'
```
