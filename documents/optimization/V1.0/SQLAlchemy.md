# SQLAlchemy Lazy Loading — N+1 Sorgu Analizi

**Konu:** SQLAlchemy lazy loading kaynaklı N+1 sorguları (PostgreSQL)  
**Tarih:** 2026-12-04  
**Kapsam:** `backend/app/routers/`, `backend/app/use_cases/feed/`

---

## Mevcut Durum — İyi Pratikler

Önce neyin **doğru** yapıldığını belgelemek gerekir:

| Pattern | Nerede | Açıklama |
|---------|--------|----------|
| `lazy="raise"` | `listing.py:81`, `story.py:35`, `stream.py:42` | İlişkiye yanlışlıkla erişilirse exception fırlatır — sessiz N+1'i engeller |
| JOIN ile toplu çekiş | `feed_queries.py:180-183` | `select(Listing, User).join(User)` — ayrı sorgular yok |
| `selectinload` model bazlı | `stream.py:40` | `host: lazy="selectin"` — tüm koleksiyon için tek ek SELECT |
| Batch Redis `mget` | `users.py:241`, `streams.py:842-843` | `mget(*keys)` — per-item Redis yerine toplu çekiş |
| Batch `IN` sorgusu | `feed_queries.py:177` | `Listing.id.in_(listing_ids)` — döngü içi SELECT yok |

---

## Sorun 1 — Per-Item Redis Çağrısı

**Dosya:** `backend/app/use_cases/feed/queries/feed_queries.py`  
**Satır:** 828–836  
**ADR Uyum:** Clean architecture — servis katmanı dışarıya tek I/O noktası sunmalı

**Mevcut kod:**
```python
for lid in recent_viewed:                         # max 5 item
    for sid in await get_similar_from_redis(lid):  # her lid için ayrı Redis round-trip
        ...
```

**Sorun:** `recent_viewed` max 5 eleman olsa da her eleman için ayrı bir Redis round-trip yapılıyor. Node'lar arası network latency'si kümülatif birikir; HAProxy üzerinden geçen Redis bağlantısında bu fark hissedilir.

**Çözüm Önerisi:**
```python
# Pipeline ile toplu çekiş — tek round-trip
pipe = redis.pipeline()
for lid in recent_viewed:
    pipe.lrange(f"sim:{lid}", 0, 19)
results = await pipe.execute()

i2v_ids: list[int] = []
seen_i2v: set[int] = set()
for sims in results:
    for sid in (int(x) for x in sims):
        if sid not in seen_i2v and sid not in excl_set:
            i2v_ids.append(sid)
            seen_i2v.add(sid)
        if len(i2v_ids) >= 40:
            break
```

**Performans İyileştirmesi:** 5 Redis round-trip → 1 round-trip (~4ms tasarruf/istek)

**Öncelik:** Düşük (max 5 çağrı, cached path'te çağrılıyor)

**Durum:** ✅ Uygulandı — `feed_queries.py:824-843`

---

## Sorun 2 — Model Seviyesi `selectin` Her Zaman Tetikleniyor

**Dosya:** `backend/app/models/stream.py:40`, `backend/app/routers/streams.py:829`  
**ADR Uyum:** Eager loading ihtiyaç noktasında açılmalı, model genelinde değil

**Mevcut kod:**
```python
# stream.py — model seviyesinde tanımlı
host: Mapped["User"] = relationship("User", lazy="selectin")

# streams.py — her LiveStream yüklemesinde User SELECT otomatik tetikleniyor
result = await db.execute(select(LiveStream).where(LiveStream.is_live, ...))
streams = result.scalars().all()  # ← burada gizli 2. SELECT fırlatılıyor
```

**Sorun:** `lazy="selectin"` tüm `LiveStream` yüklemelerinde User tablosuna ek bir SELECT fırlatır — `s.host`'a erişilmese bile. `_score()` fonksiyonunda `s.host.user_type` kullanıldığı için bu endpoint'te gereksiz değil; ancak host verisine ihtiyaç duymayan başka endpoint'ler de gereksiz yere User çekiyor.

**Çözüm Önerisi:**
```python
# stream.py — lazy="raise" ile koruma
host: Mapped["User"] = relationship("User", lazy="raise")

# streams.py:829 — sadece ihtiyaç duyulduğunda açık eager loading
from sqlalchemy.orm import selectinload

result = await db.execute(
    select(LiveStream)
    .options(selectinload(LiveStream.host))
    .where(LiveStream.is_live, LiveStream.id != stream_id)
)
```

**Performans İyileştirmesi:** Host verisine ihtiyaç duymayan endpoint'lerde fazladan SELECT kaldırılır.

**Öncelik:** Orta (canlı yayın listesi aktif kullanıcılarda sık çağrılıyor)

**Durum:** ✅ Uygulandı — 7 query site'a `selectinload(LiveStream.host)` eklendi, model `lazy="raise"` yapıldı

---

## Sorun 3 — Yeni Relationship'lerde `lazy="raise"` Eksikliği Riski

**Dosya:** Tüm `backend/app/models/` dosyaları  
**ADR Uyum:** Preventif kural — ileride eklenecek modeller için

**Durum:** `likes` relationship'leri `lazy="raise"` ile korunuyor. Ancak ileride eklenecek yeni relationship'lerde bu kuralın unutulma riski var — SQLAlchemy varsayılanı `lazy="select"` (N+1 yapan).

**Öneri:** ADR'ye kural olarak eklenmeli: *"Her yeni SQLAlchemy relationship `lazy='raise'` ile başlar; eager loading ihtiyaç noktasında `selectinload` veya `joinedload` ile açılır."*

**Öncelik:** Düşük (preventif)

---

## Performans İyileştirme Özeti

| # | Sorun | Etki | Öncelik | Çözüm |
|---|-------|------|---------|-------|
| 1 | Per-item Redis (`get_similar_from_redis`) | Düşük | Düşük | Redis pipeline |
| 2 | Model seviyesi `selectin` (LiveStream.host) | Orta | Orta | `lazy="raise"` + explicit `selectinload` |
| 3 | Yeni relationship'lerde varsayılan risk | Preventif | Düşük | ADR kuralı |

---

## Genel Değerlendirme

Codebase **N+1 açısından iyi durumda.** Temel liste endpoint'leri (`feed_queries.py`) JOIN kullanıyor, Redis batch ile optimize edilmiş, `lazy="raise"` ile ilişki erişimleri korunuyor. Tespit edilen sorunlar kritik değil; mevcut V2.1 ölçeğinde ölçülebilir bir darboğaz oluşturmuyorlar.

Gerçek performans darboğazı tespiti için `pg_stat_statements` ile slow query analizi yapılması, ardından bu dokümandaki sıraya göre iyileştirme yapılması önerilir.

---

## Dokümantasyon Güncellemesi

- [ ] ADR'ye eklenecek kural: *"Her yeni SQLAlchemy relationship `lazy='raise'` ile tanımlanır."*
- [x] `documents/optimization/V1.0/SQLAlchemy.md` oluşturuldu

---

## Kaynaklar

- [SQLAlchemy Relationship Loading Techniques](https://docs.sqlalchemy.org/en/20/orm/queryguide/relationships.html)
- [FastAPI Async SQLAlchemy](https://fastapi.tiangolo.com/tutorial/sql-databases/)