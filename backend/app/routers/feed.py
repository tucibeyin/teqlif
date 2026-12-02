import asyncio
import base64
import json
from typing import Literal, Optional

from app.core.logger import get_logger

logger = get_logger(__name__)
import numpy as np
from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.uow import SqlAlchemyUnitOfWork
from app.database import get_db, get_uow
from app.models.listing import Listing
from app.models.user import User
from app.services.recommendation_service import (
    get_personalized_feed as get_ch_personalized_feed,
)
from app.services.recommendation_service import (
    get_user_category_affinity,
)
from app.use_cases.feed.queries.feed_queries import FeedQueries
from app.utils.auth import get_current_user, get_current_user_optional
from app.utils.redis_client import get_redis

router = APIRouter(prefix="/api/feed", tags=["feed"])


@router.get("")
async def get_feed(
    page: int = Query(default=0, ge=0, le=100),
    seed: str = Query(default="default", max_length=64),
    cursor: int | None = Query(default=None, description="Son görülen ilan ID'si (keyset pagination)"),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
    current_user: User | None = Depends(get_current_user_optional),
):
    """
    Kişiselleştirilmiş ilan akışı.

    - Giriş yapmış kullanıcılar: kategori ilgisine göre sıralı feed
    - Misafirler: popüler ilanlar (son 30 gün, beğeni sayısına göre)
    - page: 0-tabanlı sayfa numarası (sayfa başına 20 ilan)
    - seed: oturum başında üretilmeli, scroll boyunca aynı kalmalı
    """
    user_id = current_user.id if current_user else None
    return await FeedQueries(uow).get_personalized_feed(user_id, page, seed)


@router.get("/personalized")
async def get_clickhouse_personalized_feed(
    limit: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    ClickHouse telemetri verisinden epsilon-greedy kişiselleştirilmiş feed.

    - click +5 / impression+dwell>3s +2 / skip -2 (son 7 gün)
    - Top-3 kategori belirlenir; %80 bu kategorilerden, %20 keşfet
    - Yeni kullanıcılarda (cold start) son 30 günün popüler ilanları döner
    """
    return await get_ch_personalized_feed(current_user.id, db, limit)


@router.get("/personalized/affinity")
async def get_affinity_profile(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Kullanıcının ClickHouse tabanlı kategori affinite profilini döndürür (debug/test için)."""
    affinity = await get_user_category_affinity(current_user.id, db)
    return {"user_id": current_user.id, "affinity": affinity, "cold_start": not affinity}


@router.delete("/hesitated/{listing_id}", status_code=204)
async def dismiss_hesitated(
    listing_id: int,
    current_user: User = Depends(get_current_user),
):
    """Geri Bak şelfinden bir ilanı kaldır — not_interested'a ekle, cache'i temizle."""
    redis = await get_redis()
    key = f"not_interested:{current_user.id}"
    await redis.sadd(key, listing_id)
    await redis.expire(key, 14 * 86400)
    await redis.delete(f"feed:hesitated:{current_user.id}")


@router.post("/not-interested/{listing_id}", status_code=204)
async def mark_not_interested(
    listing_id: int,
    current_user: User = Depends(get_current_user),
):
    """
    Bir ilanı 'ilgilenmiyorum' olarak işaretle — Redis set'e ekler.
    Feed ve For-You sorgularında bu ilanlar filtrelenir (14 gün TTL).
    """
    redis = await get_redis()
    key = f"not_interested:{current_user.id}"
    await redis.sadd(key, listing_id)
    await redis.expire(key, 14 * 86400)


@router.get("/recent")
async def get_recent_mixed_feed(
    response: Response,
    page: int = Query(default=0, ge=0, le=50),
    since_id: int | None = Query(default=None, description="Delta fetching (pull-to-refresh) için en son bilinen ID"),
    max_id: int | None = Query(
        default=None, description="Eski sayfalara giderken (infinite scroll) kullanılan next_cursor değeri"
    ),
    exclude_ids: str = Query(default=""),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
    current_user: User | None = Depends(get_current_user_optional),
):
    """
    Son ilanlar + ilgi enjeksiyonu (pos 5,10,15) + sponsored (page 0, pos 2,7,12).
    Misafirler: sadece son ilanlar, enjeksiyon yok.
    Yanıt: {items: [...], next_cursor: int|null}
      - next_cursor: organik minimum ID; Flutter bunu bir sonraki isteğe max_id olarak gönderir.
      - since_id yanıtında next_cursor=null (delta fetch cursor güncellemez).
    """
    response.headers["Cache-Control"] = "private, max-age=300, stale-while-revalidate=900"
    user_id = current_user.id if current_user else None
    parsed_exclude = []
    if exclude_ids:
        try:
            parsed_exclude = [int(x) for x in exclude_ids.split(",") if x.strip().isdigit()]
        except (ValueError, AttributeError):
            parsed_exclude = []
    items, next_cursor = await FeedQueries(uow).get_mixed_recent_feed(
        user_id, page, since_id, max_id, exclude_ids=parsed_exclude or None
    )
    return {"items": items, "next_cursor": next_cursor}


@router.get("/for-you")
async def get_for_you_feed(
    response: Response,
    page: int = Query(default=0, ge=0, le=25),
    cursor: int | None = Query(default=None, description="Son görülen ilan ID'si (keyset pagination)"),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
    current_user: User = Depends(get_current_user),
):
    """
    Embedding tabanlı kişisel 'Sana Özel' akışı.

    - preference_embedding yoksa cold start (popüler ilanlar)
    - varsa pgvector cosine distance ile en yakın ilanlar
    - Sayfa başına 20 ilan, maks 25 sayfa (500 ilan havuzu Redis'te 15 dk önbelleklenir)
    """
    response.headers["Cache-Control"] = "private, max-age=300, stale-while-revalidate=900"
    return await FeedQueries(uow).get_foryou_feed(current_user.id, page)


class FeedSignalPayload(BaseModel):
    listing_id: int
    event: Literal["click", "skip"]


def _normalize_embedding(emb_row) -> str:
    """pgvector listesini normalleştirilmiş float32 vektörünün base64'üne çevirir."""
    vec = np.array(emb_row, dtype=np.float32)
    norm = np.linalg.norm(vec)
    if norm > 0:
        vec /= norm
    return base64.b64encode(vec.tobytes()).decode()


def _blend_session_vector(emb_b64, existing_b64) -> str:
    """Session vektörüne yeni embedding EMA ile karıştırır (α=0.3). Thread-safe."""
    new_vec = np.frombuffer(base64.b64decode(emb_b64), dtype=np.float32).copy()
    if existing_b64:
        try:
            alpha = 0.3
            old_vec = np.frombuffer(base64.b64decode(existing_b64), dtype=np.float32)
            blended = (1 - alpha) * old_vec + alpha * new_vec
            bn = np.linalg.norm(blended)
            if bn > 0:
                blended /= bn
            new_vec = blended
        except Exception:
            pass
    return base64.b64encode(new_vec.tobytes()).decode()


@router.post("/signal", status_code=204)
async def record_feed_signal(
    payload: FeedSignalPayload,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Session-içi drift: kullanıcının mevcut oturumda hangi yöne ilgi gösterdiğini yakalar.
    click → session vektörüne eklenir (EMA α=0.3)
    skip  → oturumu etkilemez (negatif sinyal çok gürültülü)
    Session vektörü 30 dakika TTL ile Redis'te tutulur.
    """
    if payload.event != "click":
        return

    redis = await get_redis()
    emb_cache_key = f"feed:emb:{payload.listing_id}"
    session_key = f"feed:session:{current_user.id}"

    # 1. Embedding: Redis önbellek (24s) → DB fallback; her ilan için yalnızca bir kez hesaplanır
    emb_b64 = await redis.get(emb_cache_key)
    if emb_b64 is None:
        emb_row = await db.scalar(
            select(Listing.embedding).where(
                Listing.id == payload.listing_id,
                Listing.embedding.isnot(None),
            )
        )
        if emb_row is None:
            return
        emb_b64 = await asyncio.to_thread(_normalize_embedding, emb_row)
        await redis.setex(emb_cache_key, 86400, emb_b64)

    # 2. Session vektörü: thread havuzunda EMA karıştırma — event loop serbest kalır
    existing = await redis.get(session_key)
    new_b64 = await asyncio.to_thread(_blend_session_vector, emb_b64, existing)
    await redis.setex(session_key, 1800, new_b64)


@router.get("/hesitated")
async def get_hesitated_listings(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Son 14 günde bid_hesitation (teklif yazıp göndermeme) veya
    detail_dwell (30+ saniye inceleme) sinyali üretilen aktif ilanlar.

    - Kategori başına maks 3 ilan (diversity)
    - Fiyat düşüşü ve teklife yaklaşma bayrakları
    - Teklif sayısı (sosyal kanıt)
    - 15 dk Redis cache
    """
    redis = await get_redis()
    cache_key = f"feed:hesitated:{current_user.id}"

    cached = await redis.get(cache_key)
    if cached:
        try:
            return json.loads(cached)
        except Exception:
            pass

    try:
        from app.database_clickhouse import get_clickhouse_client

        ch = await get_clickhouse_client()
        if ch is None:
            return []

        result = await ch.query(
            """
            SELECT
                item_id,
                countIf(event_type = 'bid_hesitation') > 0      AS has_bid_intent,
                argMax(event_type, timestamp)                    AS top_signal,
                MAX(timestamp)                                   AS last_seen,
                argMaxIf(price_point, timestamp,
                         event_type = 'bid_hesitation')          AS bid_price_point,
                argMaxIf(price_point, timestamp,
                         event_type = 'detail_dwell')            AS dwell_price_point
            FROM user_events
            WHERE event_type IN ('bid_hesitation', 'detail_dwell')
              AND item_type = 'listing'
              AND user_id   = %(uid)s
              AND timestamp >= now() - INTERVAL 14 DAY
            GROUP BY item_id
            ORDER BY
                has_bid_intent DESC,
                last_seen DESC
            LIMIT 40
            """,
            parameters={"uid": current_user.id},
        )
        ch_rows = result.result_rows
    except Exception as ch_exc:
        logger.warning("[Feed/Hesitated] ClickHouse sorgu hatası: %s", ch_exc)
        return []

    if not ch_rows:
        return []

    seen_ids: set[int] = set()
    listing_ids: list[int] = []
    signal_map: dict[int, str] = {}
    bid_price_map: dict[int, float | None] = {}
    dwell_price_map: dict[int, float | None] = {}
    for r in ch_rows:
        lid = int(r[0])
        if lid in seen_ids:
            continue
        seen_ids.add(lid)
        listing_ids.append(lid)
        # r[0]=item_id, r[1]=has_bid_intent, r[2]=top_signal, r[3]=last_seen
        # r[4]=bid_price_point, r[5]=dwell_price_point
        signal_map[lid] = r[2]
        bid_price_map[lid] = float(r[4]) if r[4] is not None else None
        dwell_price_map[lid] = float(r[5]) if r[5] is not None else None

    # not_interested filtresi
    try:
        excluded_raw = await redis.smembers(f"not_interested:{current_user.id}")
        excluded_ids = {int(x) for x in excluded_raw} if excluded_raw else set()
        listing_ids = [lid for lid in listing_ids if lid not in excluded_ids]
    except Exception:
        pass

    if not listing_ids:
        return []

    from sqlalchemy import text as sql_text

    rows = await db.execute(
        sql_text("""
            SELECT
                l.id, l.title, l.price, l.image_urls, l.image_url, l.category,
                l.subcategory,
                COUNT(lo.id) AS offer_count
            FROM listings l
            LEFT JOIN listing_offers lo ON lo.listing_id = l.id
            WHERE l.id = ANY(:ids)
              AND l.status = 'active'
              AND l.user_id != :uid
            GROUP BY l.id, l.title, l.price, l.image_urls, l.image_url, l.category, l.subcategory
        """),
        {"ids": listing_ids, "uid": current_user.id},
    )
    listing_map = {r.id: r for r in rows.fetchall()}

    # Diversity: kategori başına maks 3, alt kategori başına maks 2
    category_counts: dict[str, int] = {}
    subcat_counts: dict[str, int] = {}
    listings = []
    for lid in listing_ids:
        r = listing_map.get(lid)
        if r is None:
            continue
        cat = r.category or "other"
        subcat = r.subcategory or ""
        if category_counts.get(cat, 0) >= 3:
            continue
        if subcat and subcat_counts.get(subcat, 0) >= 2:
            continue
        category_counts[cat] = category_counts.get(cat, 0) + 1
        if subcat:
            subcat_counts[subcat] = subcat_counts.get(subcat, 0) + 1

        raw_urls = r.image_urls
        try:
            imgs = json.loads(raw_urls) if isinstance(raw_urls, str) else (raw_urls or [])
        except Exception:
            imgs = []
        photo = imgs[0] if imgs else r.image_url

        current_price = float(r.price) if r.price is not None else None
        signal = signal_map.get(lid, "detail_dwell")
        stored_bid_pp = bid_price_map.get(lid)
        stored_dwell_pp = dwell_price_map.get(lid)
        stored_bid_pp_f = float(stored_bid_pp) if stored_bid_pp is not None else None
        stored_dwell_pp_f = float(stored_dwell_pp) if stored_dwell_pp is not None else None

        # dwell fiyatı = ilanın o andaki liste fiyatı → mevcut fiyat düşmüş mü?
        price_dropped = bool(
            current_price is not None and stored_dwell_pp_f is not None and current_price < stored_dwell_pp_f * 0.99
        )
        # bid fiyatı = kullanıcının yazdığı teklif tutarı → fiyat teklife yaklaştı mı?
        price_near_offer = bool(
            current_price is not None and stored_bid_pp_f is not None and current_price <= stored_bid_pp_f * 1.05
        )

        listings.append(
            {
                "id": r.id,
                "title": r.title,
                "price": current_price,
                "image_url": photo,
                "signal": signal,
                "offer_count": int(r.offer_count) if r.offer_count else 0,
                "price_dropped": price_dropped,
                "price_near_offer": price_near_offer,
            }
        )

        if len(listings) >= 12:
            break

    if listings:
        await redis.setex(cache_key, 900, json.dumps(listings))  # 15 dk

    return listings
