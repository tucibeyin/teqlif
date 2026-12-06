# Redis Cache Miss Analizi

**Konu:** Redis cache miss'leri, stampede (thundering herd) riskleri ve eksik invalidasyon noktaları  
**Tarih:** 2026-12-06  
**Kapsam:** `backend/app/core/read_cache.py`, `backend/app/infrastructure/adapters/redis_cache_service.py`, `backend/app/routers/`, `backend/app/use_cases/feed/`

---

## Mimari Özet

Projede **iki katmanlı** Redis cache mimarisi var:

| Katman | Implementasyon | Kullanım | Stampede Koruması |
|--------|---------------|----------|-------------------|
| CQRS Read Cache | `RedisCacheService` (port/adapter) | `user_profile`, `app_config`, `listing:{id}` detail | ✅ `get_or_compute` + distributed lock |
| Ham Redis | Doğrudan `get_redis()` + `setex/set` | `interests:{uid}`, `feed:foryou:{uid}`, `suggested_streamers`, `stream:is_live` | ❌ Yok |

CQRS katmanı **namespace versioning** ile O(1) invalidasyon ve stampede koruması sunar; ham Redis kullanımları ise bu korumadan yoksundur.

---

## Mevcut Durum — İyi Pratikler

Önce neyin **doğru** yapıldığını belgelemek gerekir:

| Pattern | Nerede | Açıklama |
|---------|--------|----------|
| Namespace versioning invalidasyon | `redis_cache_service.py:142-166` | `INCR ns_ver:{ns}` — scan_iter yok, O(1) |
| Stampede koruması (`get_or_compute`) | `redis_cache_service.py:230-282` | Distributed lock + double-check + jitter |
| Pipeline okuma | `redis_cache_service.py:99-102` | ns_ver + veri tek round-trip'te okunur |
| ETag entegrasyonu | `redis_cache_service.py:168-228` | ns_ver değişince ETag otomatik geçersiz |
| `stream:is_live` read-through | `like_service.py:217-231` | Miss → Postgres → re-cache; `stream_finalizer` temizler |
| Dual-cache invalidasyon | `delete_listing.py:32-43`, `update_listing.py:160-175` | Hem `listing:{id}` snapshot hem `cqrs:listing:{id}` namespace birlikte invalidate edilir |
| `condition_pref:{uid}` worker-side cache | `worker.py:2045` | 6s TTL, worker yazar; miss → "0.0" fallback, Postgres'e gitmez |

---

## Sorun 1 — `feed:foryou:{uid}` Stampede (Yüksek Öncelik)

**Dosya:** `backend/app/use_cases/feed/queries/feed_queries.py`  
**Satır:** 648–657  
**Etki:** Yüksek — pgvector cosine distance sorgusu, aktif kullanıcılarda 15 dakikada bir toplu miss

**Mevcut kod:**
```python
cache_key = f"feed:foryou:{user_id}"
redis = await get_redis()

cached = await redis.get(cache_key)   # ← Ham GET, kilit yok
if cached:
    all_ids = json.loads(cached)
else:
    all_ids = await self._compute_foryou_ids(user_id, limit=self.FORYOU_POOL_SIZE)  # ← Pahalı
    if all_ids:
        await redis.setex(cache_key, self.FORYOU_CACHE_TTL, json.dumps(all_ids))
```

**Sorun:** `FORYOU_CACHE_TTL = 900s`. TTL dolduğunda aynı kullanıcının feed'ine eş zamanlı gelen tüm istekler `_compute_foryou_ids()` çağrısını yarışmalı yapar. Bu fonksiyon pgvector `<=>` operatörü içeren pahalı bir sorgu çalıştırır.

`foryou_worker.py:108` pre-warming yapar ama yalnızca aktif kullanıcıları kapsar; yeni oturum açan veya worker döngüsü dışında kalan kullanıcılar için miss korunmasız kalır.

**Çözüm Önerisi:**
```python
cache_key = f"feed:foryou:{user_id}"

# 1. Hızlı yol: Redis'te varsa döner
redis = await get_redis()
cached = await redis.get(cache_key)
if cached:
    all_ids = json.loads(cached)
else:
    # 2. Dağıtık kilit: ilk gelen hesaplar, diğerleri bekler
    lock_key = f"lock:foryou:{user_id}"
    token = uuid4().hex
    acquired = await redis.set(lock_key, token, nx=True, ex=10)
    if acquired:
        try:
            cached = await redis.get(cache_key)  # double-check
            if cached:
                all_ids = json.loads(cached)
            else:
                all_ids = await self._compute_foryou_ids(user_id, limit=self.FORYOU_POOL_SIZE)
                if all_ids:
                    await redis.setex(cache_key, self.FORYOU_CACHE_TTL, json.dumps(all_ids))
        finally:
            await redis.eval(_UNLOCK_SCRIPT, 1, lock_key, token)
    else:
        await asyncio.sleep(random.uniform(0.05, 0.12))
        cached = await redis.get(cache_key)
        all_ids = json.loads(cached) if cached else await self._compute_foryou_ids(user_id, limit=self.FORYOU_POOL_SIZE)
```

**Daha temiz alternatif:** `_compute_foryou_ids` için `RedisCacheService.get_or_compute()` kullanmak (mevcut altyapıyı yeniden kullanır, ek kod yok):
```python
all_ids = await _cache.get_or_compute(
    f"feed:foryou:{user_id}", {},
    compute_fn=lambda: self._compute_foryou_ids(user_id, limit=self.FORYOU_POOL_SIZE),
    ttl=self.FORYOU_CACHE_TTL,
)
```

**Performans İyileştirmesi:** N eş zamanlı istek → 1 DB sorgusu (N-1 istek bekler, önbellekten döner)

**Öncelik:** Yüksek (pgvector sorgusu pahalı, aktif kullanıcılarda 15 dakikada bir tetiklenir)

**Durum:** ⬜ Uygulanmadı

---

## Sorun 2 — `interests:{uid}` / `subcat_interests:{uid}` Stampede (Orta Öncelik)

**Dosya:** `backend/app/use_cases/feed/queries/feed_queries.py`  
**Satır:** 55–95  
**Etki:** Orta — her feed isteğinde çağrılır; follow/unfollow olaylarında çift invalidasyon ardından toplu miss

**Mevcut kod:**
```python
cache_key = f"interests:{user_id}"
cached = await redis.get(cache_key)   # ← Kilit yok
if cached:
    return json.loads(cached)

rows = await self.uow.session.execute(...)
interests = {row.category: row.score for row in rows}
if interests:
    await redis.setex(cache_key, INTEREST_CACHE_TTL, json.dumps(interests))
return interests
```

**Sorun:** `INTEREST_CACHE_TTL = 900s`. Hem `interests:{uid}` hem `subcat_interests:{uid}` follow/unfollow işlemlerinde (`worker.py:1877`) ve dil değişikliğinde (`i18n.py:159`) invalidate edilir. Bu olaylar sonrasında feed isteği gelen her eş zamanlı request aynı DB sorgusunu tetikler.

Her iki fonksiyon da aynı pattern'ı taşıdığından toplam etki 2×.

**Çözüm Önerisi:** Her iki fonksiyonda da kilit veya `get_or_compute` kullanımı:
```python
return await _cache.get_or_compute(
    f"interests:{user_id}", {},
    compute_fn=lambda: self._fetch_interests_from_db(user_id),
    ttl=INTEREST_CACHE_TTL,
)
```

**Öncelik:** Orta (follow eventi seyrek, ancak feed scoring path'inde kritik)

**Durum:** ⬜ Uygulanmadı

---

## Sorun 3 — `cache:suggested_streamers:{uid}:{limit}` Stampede (Orta Öncelik)

**Dosya:** `backend/app/routers/streams.py`  
**Satır:** 626–766  
**Etki:** Orta — complex JOIN (users, live_streams, user_interests, follows), 5 dakikada bir miss

**Mevcut kod:**
```python
_CACHE_TTL = 300  # 5 dakika
cache_key = f"cache:suggested_streamers:{current_user.id}:{limit}"

try:
    redis = await get_redis()
    cached = await redis.get(cache_key)   # ← Kilit yok
    if cached:
        return json.loads(cached)
except Exception:
    pass

# Pahalı sorgu: user_interests JOIN, live_streams, follower_count subquery, cat_affinity CASE
...
await redis.setex(cache_key, _CACHE_TTL, json.dumps(out, ensure_ascii=False))
```

**Sorun:** 5 dakikada bir miss oluşur. Sorgu içinde `follower_count` için skaler alt sorgu ve `cat_affinity` için JOIN içeren büyük bir CTE var. Miss anında aynı kullanıcının eş zamanlı istekleri bu sorguyu tekrarlı çalıştırır.

**Çözüm Önerisi:** `get_or_compute` ile:
```python
return await _cache.get_or_compute(
    f"suggested_streamers:{current_user.id}:{limit}", {},
    compute_fn=lambda: _compute_suggested_streamers(db, current_user, limit, loc),
    ttl=300,
)
```

**Öncelik:** Orta (servis discovery sayfasında çağrılıyor)

**Durum:** ⬜ Uygulanmadı

---

## Sorun 4 — `create_listing` Sonrası `user_profile` Cache'i Bayatlar (Düşük Öncelik)

**Dosya:** `backend/app/use_cases/listings/commands/create_listing.py`  
**Satır:** 119–130  
**Etki:** Düşük — profil sayfasında `listing_count` 5 dakikaya kadar eski değeri gösterir

**Mevcut durum:**
```python
# create_listing.py — YOK: invalidate_user_profile_cache çağrısı eksik
fire_and_forget(cache_listing_snapshot(snapshot))
fire_and_forget(push_to_recent_feed_cache(new_listing_id))
```

Karşılaştırma için `delete_listing.py` ve `update_listing.py` doğru yapıyor:
```python
# delete_listing.py — DOĞRU
fire_and_forget(invalidate_listing(listing_id))   # listing:{id} sil
await invalidate_cache(f"listing:{listing_id}")    # cqrs ns_ver artır
# NOT: user_profile da invalidate edilmiyor — aynı eksiklik
```

**Sorun:** `user_profile` cache'i `listing_count` gibi alanları içerir (profil endpoint sorgusu). İlan oluşturma/silme sonrasında bu sayı değişir ama cache 5 dakika (TTL 300s) bayat kalır.

**Çözüm Önerisi:** `create_listing.py` ve `delete_listing.py`'ye eklenmeli:
```python
from app.core.read_cache import invalidate_user_profile_cache
fire_and_forget(invalidate_user_profile_cache(username))
```

**Öncelik:** Düşük (görsel tutarsızlık, fonksiyonel hata değil; TTL zaten 5 dakika)

**Durum:** ⬜ Uygulanmadı

---

## Sorun 5 — `RedisCacheService.set()` Ekstra Round-Trip (Düşük / Teknik Borç)

**Dosya:** `backend/app/infrastructure/adapters/redis_cache_service.py`  
**Satır:** 119–140  
**Etki:** Çok düşük — her cache write'ta 1 ek Redis round-trip

**Mevcut kod:**
```python
async def set(self, namespace, params, data, *, ttl=30, prefix_key=None):
    redis = await get_redis()
    ver_raw = await redis.get(self._ns_ver_key(namespace, prefix_key))  # ← Ayrı round-trip
    current_ver = int(ver_raw) if ver_raw else 0
    envelope = json.dumps({"_ver": current_ver, "_d": data}, default=str)
    await redis.set(self._make_key(namespace, params, prefix_key), envelope, ex=ttl)
```

**Sorun:** `get()` zaten pipeline kullanıyor (tek round-trip); `set()` ns_ver için ayrı bir `GET` çağırıyor. Pipeline ile:
```python
async with redis.pipeline(transaction=False) as pipe:
    pipe.get(self._ns_ver_key(namespace, prefix_key))
    pipe.set(self._make_key(namespace, params, prefix_key), "__placeholder__", ex=ttl)
    # Pipeline execute ile ver_raw alınır, placeholder write yeterince hızlı
```

Ancak placeholder yaklaşımı atomik değil; daha temiz çözüm Lua script. Mevcut ölçekte bu optimizasyon gereksiz — sadece teknik borç olarak belgeleniyor.

**Öncelik:** Çok düşük (preventif belgeleme)

**Durum:** ⬜ Belgelendi, uygulanmadı

---

## Cache Key Envanteri

Referans olarak tüm cache key kalıpları ve TTL'leri:

| Anahtar Kalıbı | Kullanım | TTL | Invalidasyon | Stampede Koruması |
|----------------|----------|-----|-------------|-------------------|
| `cqrs:user_profile:{username}:{hash}` | Profil endpoint | 300s | follow/unfollow, `update_me` | ✅ CQRS |
| `cqrs:listing:{id}:{hash}` | İlan detail | 60s | create/update/delete | ✅ CQRS |
| `cqrs:app_config:{hash}` | Uygulama config | 600s | Manuel | ✅ CQRS |
| `etag_store:user_profile:{username}:{hash}` | ETag | 1800s | ns_ver değişince | ✅ CQRS |
| `etag_store:listing:{id}:{hash}` | ETag | 600s | ns_ver değişince | ✅ CQRS |
| `listing:{id}` | Feed snapshot | 7 gün | delete/toggle/update | ❌ |
| `feed:recent` | Yeni ilanlar ZSET | ∞ | insert/delete | ❌ |
| `feed:foryou:{uid}` | For-you ID havuzu | 900s | follow, dil değişikliği, ML worker | ❌ |
| `interests:{uid}` | Kategori ilgi | 900s | follow, dil değişikliği | ❌ |
| `subcat_interests:{uid}` | Alt kategori ilgi | 900s | follow, dil değişikliği | ❌ |
| `condition_pref:{uid}` | Durum tercihi | 21600s | Worker yazar | N/A — worker |
| `cache:suggested_streamers:{uid}:{limit}` | Yayıncı önerileri | 300s | TTL ile | ❌ |
| `stream:is_live:{id}` | Yayın aktiflik | 43200s | `stream_finalizer` siler | ❌ (not needed) |
| `interests:{uid}` (users router) | Öneri algoritması | 900s | follow, dil değişikliği | ❌ |
| `seller:badge:{uid}` | Satıcı rozeti | — | — | ❌ |

---

## Performans İyileştirme Özeti

| # | Sorun | Etki | Öncelik | Çözüm |
|---|-------|------|---------|-------|
| 1 | `feed:foryou` stampede — pgvector sorgusu | Yüksek | Yüksek | `get_or_compute` / distributed lock |
| 2 | `interests/subcat_interests` stampede — feed scoring | Orta | Orta | `get_or_compute` |
| 3 | `suggested_streamers` stampede — complex JOIN | Orta | Orta | `get_or_compute` |
| 4 | `create_listing`/`delete_listing` → profil count bayat | Düşük | Düşük | `invalidate_user_profile_cache` ekle |
| 5 | `RedisCacheService.set()` ekstra round-trip | Çok düşük | Çok düşük | Belgelendi (ileride Lua optimize) |

---

## Genel Değerlendirme

Codebase **cache mimarisi açısından iyi durumda.** CQRS katmanı (namespace versioning + stampede lock + ETag) doğru tasarlanmış; `user_profile`, listing detail ve app_config'de etkin çalışıyor.

Tespit edilen sorunlar ham Redis kullanımı olan, henüz CQRS katmanına taşınmamış cache noktalarında. Kritik tek risk `feed:foryou` stampede'i — pgvector sorgusu pahalıdır ve 15 dakikada bir TTL dolduğunda aktif kullanıcılarda art arda DB round-trip tetiklenebilir. Diğer sorunlar mevcut V2.1 ölçeğinde ölçülebilir bir darboğaz oluşturmaz.

Gerçek cache miss oranı tespiti için:
```
redis-cli INFO stats | grep keyspace_misses
redis-cli INFO stats | grep keyspace_hits
```
Hit ratio = hits / (hits + misses); %95 altı cache sorununa işaret eder.

---

## Dokümantasyon Güncellemesi

- [ ] Sorun 1 uygulanırsa ADR'ye ekle: *"Pahalı hesaplama cache'leri `get_or_compute` ile yazılır."*
- [x] `documents/optimization/V1.0/RedisCacheMiss.md` oluşturuldu

---

## Kaynaklar

- [Redis Stampede / Thundering Herd](https://redis.io/glossary/thundering-herd/)
- [Redlock Algorithm](https://redis.io/docs/latest/develop/use/patterns/distributed-locks/)
- `app/infrastructure/adapters/redis_cache_service.py` — mevcut `get_or_compute` implementasyonu
