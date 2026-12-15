import json
import logging
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.listing import Listing
from app.models.listing_impression import ListingImpression
from app.models.user import User

logger = logging.getLogger(__name__)


async def _fetch_unique_reach(db: AsyncSession, impression_map: dict[int, int], listing_ids: list[int]) -> None:
    """listing_impressions tablosundan her ilanı kaç farklı kişinin gördüğünü döndürür (unique reach)."""
    if not listing_ids:
        return
    try:
        result = await db.execute(
            select(ListingImpression.listing_id, func.count(func.distinct(ListingImpression.user_id)))
            .where(ListingImpression.listing_id.in_(listing_ids))
            .group_by(ListingImpression.listing_id)
        )
        for lid, count in result.all():
            impression_map[lid] = count
    except Exception as e:
        logger.warning("[ListingUtils] Unique reach fetch failed: %s", e)


async def _fetch_seller_meta(
    user_ids: list[int],
) -> tuple[dict[int, str | None], set[str], set[int], dict[int, int | None], dict[int, int | None]]:
    """
    Batch olarak Redis'ten seller_badge, trending kategoriler, trending listing ID'leri,
    trust_score ve influence_rank çeker.
    Döner: (badge_map, trending_categories, trending_listing_ids, trust_map, influence_map)
    """
    try:
        from app.utils.redis_client import get_redis

        redis = await get_redis()
        badge_keys = [f"seller:badge:{uid}" for uid in user_ids]
        trust_keys = [f"trust_score:{uid}" for uid in user_ids]
        influence_keys = [f"influence_rank:{uid}" for uid in user_ids]
        all_keys = badge_keys + trust_keys + influence_keys
        all_vals = await redis.mget(*all_keys) if all_keys else []
        n = len(user_ids)
        badge_vals, trust_vals, inf_vals = all_vals[:n], all_vals[n : 2 * n], all_vals[2 * n :]
        badge_map = {uid: (val or None) for uid, val in zip(user_ids, badge_vals, strict=False)}
        trust_map = {uid: (int(val) if val is not None else None) for uid, val in zip(user_ids, trust_vals, strict=False)}
        influence_map = {uid: (int(val) if val is not None else None) for uid, val in zip(user_ids, inf_vals, strict=False)}
        pipe = redis.pipeline()
        pipe.smembers("trending:categories")
        pipe.smembers("trending:listings")
        pipe.smembers("trending:listings:velocity")
        t_cats_raw, t_slow_raw, t_fast_raw = await pipe.execute()
        trending_cats = set(t_cats_raw or [])
        trending_listing_ids = {int(v) for v in (t_slow_raw or set())} | {int(v) for v in (t_fast_raw or set())}
        return badge_map, trending_cats, trending_listing_ids, trust_map, influence_map
    except Exception as exc:
        logger.warning("[SellerMeta] Redis fetch başarısız — badge/trending boş dönüyor: %s", exc)
        return {}, set(), set(), {}, {}


async def _fetch_lambda_seller_conv(user_ids: list[int]) -> dict[int, float]:
    """
    lambda:seller:{uid} key'lerinden ClickHouse tabanlı conversion_rate çeker.
    Döner: {seller_id: conv_rate} — key yoksa veya hata varsa boş dict.

    PG tabanlı seller_conv CTE'sine tamamlayıcı sinyal (CH event verisi, daha geniş kapsam).
    """
    if not user_ids:
        return {}
    try:
        from app.services.lambda_cache import lambda_cache

        stats = await lambda_cache.get_seller_stats_bulk(user_ids)
        return {uid: s.conversion_rate for uid, s in stats.items()}
    except Exception as exc:
        logger.warning("[SellerMeta] lambda:seller conv_rate fetch başarısız: %s", exc)
        return {}


def _parse_image_urls(image_urls_raw) -> list:
    """image_urls DB'de JSONB (list) olarak saklanır; geriye dönük TEXT uyumluluğu için str de kabul eder."""
    if image_urls_raw is None:
        return []
    if isinstance(image_urls_raw, list):
        return image_urls_raw
    try:
        parsed = json.loads(image_urls_raw)
        return parsed if isinstance(parsed, list) else []
    except (json.JSONDecodeError, TypeError):
        return []


def _card_dict(
    listing: Listing,
    user: User,
    likes_count: int = 0,
    is_liked: bool = False,
    is_sponsored: bool = False,
    campaign_id: int | None = None,
    seller_badge: str | None = None,
    is_trending: bool = False,
    is_favorited: bool = False,
) -> dict:
    """Feed kartı için slim payload — detay ekranı _row_dict kullanır."""
    return {
        "id": listing.id,
        "title": listing.title,
        "price": listing.price,
        "image_url": listing.image_url,
        "thumbnail_url": listing.thumbnail_url,
        "video_thumbnail_url": listing.video_thumbnail_url,
        "province": listing.province,
        "category": listing.category,
        "subcategory": listing.subcategory,
        "status": listing.status.value if hasattr(listing.status, "value") else str(listing.status),
        "is_highlight": listing.is_highlight,
        "likes_count": likes_count,
        "is_liked": is_liked or is_favorited,
        "is_favorited": is_favorited or is_liked,
        "is_sponsored": is_sponsored,
        "campaign_id": campaign_id,
        "is_trending": is_trending,
        "seller_badge": seller_badge,
        "user": {
            "id": user.id,
            "username": user.username,
            "avatar_url": user.profile_image_url,
            "user_type": user.user_type,
            "is_verified": user.is_verified,
            "badge": seller_badge,
        },
    }


def _row_dict(
    listing: Listing,
    user: User,
    likes_count: int = 0,
    is_liked: bool = False,
    is_sponsored: bool = False,
    campaign_id: int | None = None,
    seller_badge: str | None = None,
    is_trending: bool = False,
    impression_count: int = 0,
    seller_trust_score: float | None = None,
    seller_influence_rank: str | None = None,
    is_favorited: bool = False,
) -> dict:
    return {
        "id": listing.id,
        "title": listing.title,
        "description": listing.description,
        "price": listing.price,
        "category": listing.category,
        "subcategory": listing.subcategory,
        "brand": listing.brand,
        "condition": listing.condition,
        "extra_fields": listing.extra_fields,
        "image_url": listing.image_url,
        "image_urls": _parse_image_urls(listing.image_urls),
        "thumbnail_url": listing.thumbnail_url,
        "video_url": listing.video_url,
        "video_thumbnail_url": listing.video_thumbnail_url,
        "province": listing.province,
        "district": listing.district,
        "location": listing.location,
        "status": listing.status.value if hasattr(listing.status, "value") else str(listing.status),
        "created_at": listing.created_at,
        "updated_at": listing.updated_at,
        "deactivated_at": listing.deactivated_at,
        "expires_at": listing.expires_at,
        "is_highlight": listing.is_highlight,
        "buy_it_now_price": listing.buy_it_now_price,
        "likes_count": likes_count,
        "is_liked": is_liked or is_favorited,
        "is_favorited": is_favorited or is_liked,
        "impression_count": impression_count,
        "is_sponsored": is_sponsored,
        "campaign_id": campaign_id,
        "is_trending": is_trending,
        "user": {
            "id": user.id,
            "username": user.username,
            "full_name": user.full_name,
            "avatar_url": user.profile_image_url,
            "profile_image_url": user.profile_image_url,
            "profile_image_thumb_url": user.profile_image_thumb_url,
            "user_type": user.user_type,
            "is_verified": user.is_verified,
            "badge": seller_badge,
            "trust_score": seller_trust_score,
            "influence_rank": seller_influence_rank,
        },
    }


async def fetch_live_story_status(
    db: AsyncSession,
    user_ids: list[int],
) -> dict[int, dict]:
    """Verilen kullanıcı ID'leri için is_live, has_story, active_stream_id bilgisini döner.

    Önce Redis cache'i kontrol eder (TTL=300s). Cache miss olan UID'ler için
    PG'ye tek bulk sorgu yapar ve sonuçları Redis'e yazar.

    Döner: {uid: {"is_live": bool, "has_story": bool, "active_stream_id": int | None}}
    """
    if not user_ids:
        return {}

    from app.services.user_status_cache import get_cached_status_bulk, set_cached_status_bulk
    from app.models.story import Story
    from app.models.stream import LiveStream

    # ── 1. Redis cache hit ──────────────────────────────────────────────────────
    cached = await get_cached_status_bulk(user_ids)
    cache_hits = {uid: v for uid, v in cached.items()}
    miss_ids = [uid for uid in user_ids if uid not in cache_hits]

    if not miss_ids:
        return {uid: cache_hits.get(uid, {"is_live": False, "has_story": False, "active_stream_id": None}) for uid in user_ids}

    # ── 2. PG fallback — sadece cache miss'ler için ─────────────────────────────
    now = datetime.now(timezone.utc)

    live_rows = (
        await db.execute(
            select(LiveStream.host_id, LiveStream.id)
            .where(LiveStream.host_id.in_(miss_ids), LiveStream.is_live)
        )
    ).all()
    live_map: dict[int, int] = {r[0]: r[1] for r in live_rows}

    story_rows = (
        await db.execute(
            select(Story.user_id)
            .where(
                Story.user_id.in_(miss_ids),
                Story.expires_at > now,
                Story.status == "ready",
            )
            .distinct()
        )
    ).scalars().all()
    story_set: set[int] = set(story_rows)

    # ── 3. PG sonuçlarını Redis'e yaz — tek pipeline (O(1) round trip) ──────────
    miss_statuses: dict[int, dict] = {}
    for uid in miss_ids:
        status = {
            "is_live": uid in live_map,
            "has_story": uid in story_set,
            "active_stream_id": live_map.get(uid),
        }
        cache_hits[uid] = status
        miss_statuses[uid] = status
    await set_cached_status_bulk(miss_statuses)

    return {
        uid: cache_hits.get(uid, {"is_live": False, "has_story": False, "active_stream_id": None})
        for uid in user_ids
    }
