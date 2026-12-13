import asyncio
import contextlib
import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi import Query as FastApiQuery
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import text as sql_text
from starlette.responses import Response

from app.constants.ws_types import CACHE_INVALIDATE as _WS_CACHE_INVALIDATE
from app.core.exceptions import (
    CooldownException,
    InsufficientFundsException,
    ListingNotActiveException,
    NotFoundException,
)
from app.core.logger import fire_and_forget
from app.core.rate_limit import limiter
from app.core.read_cache import cache_get, cache_get_etag, cache_set, etag_normalize, invalidate_cache
from app.core.task_queue import get_pool
from app.core.uow import SqlAlchemyUnitOfWork
from app.core.ws_manager import ws_manager
from app.database import AsyncSessionLocal, get_db, get_uow
from app.models.enums import ListingStatus
from app.models.listing import Listing
from app.models.mass_notification import MassNotificationCampaign
from app.models.teqlik_transaction import TeqlikTransaction
from app.models.user import User
from app.schemas.listing import ListingDetailOut, ListingOfferCreate, ListingOut
from app.services import credit_service
from app.services.credit_service import CreditFeature
from app.services.subscription.tier import has_subscription
from app.use_cases.listings.commands.create_listing import CreateListingCommand
from app.use_cases.listings.commands.create_offer import CreateListingOfferCommand
from app.use_cases.listings.commands.delete_listing import DeleteListingCommand
from app.use_cases.listings.commands.toggle_listing import ToggleListingCommand
from app.use_cases.listings.commands.update_listing import UpdateListingCommand
from app.use_cases.listings.queries.get_listing import GetListingQuery
from app.use_cases.listings.queries.get_listing_offers import GetListingOffersQuery
from app.use_cases.listings.queries.get_my_listings import GetMyListingsQuery
from app.use_cases.listings.queries.get_reactivation_cost import GetReactivationCostQuery
from app.use_cases.listings.queries.get_swipe_feed import GetSwipeFeedQuery
from app.use_cases.listings.queries.get_video_feed import GetVideoFeedQuery
from app.use_cases.listings.queries.listing_utils import _parse_image_urls
from app.use_cases.listings.queries.search_listings_query import SearchListingsQuery
from app.utils.auth import (
    bearer_scheme,
    decode_token,
    get_current_user,
    get_current_user_optional,
    invalidate_user_session_cache,
)

logger = logging.getLogger(__name__)

_DM_CHANNEL = "dm_broadcast"

# ── Cache Invalidation Fan-out ────────────────────────────────────────────────


async def _fanout_listing_invalidate(listing_id: int, owner_id: int) -> None:
    """
    İlan güncellendiğinde hem sahibine hem son görüntüleyenlere
    mobile entity cache invalidation sinyali gönderir.

    listing_impressions'dan son 100 benzersiz görüntüleyeni alır,
    her birine notif kanalı üzerinden cache_invalidate yayar.
    Fire-and-forget — ana istek akışını bloklamaz.
    """
    payload = {"type": _WS_CACHE_INVALIDATE, "scope": "listing", "id": listing_id}
    # Önce ilan sahibine gönder
    await ws_manager.publish(_DM_CHANNEL, f"notif:{owner_id}", payload)
    # Son görüntüleyenlere fan-out
    try:
        async with AsyncSessionLocal() as db:
            rows = await db.execute(
                sql_text(
                    "SELECT DISTINCT user_id FROM listing_impressions "
                    "WHERE listing_id = :lid AND user_id != :uid LIMIT 100"
                ),
                {"lid": listing_id, "uid": owner_id},
            )
            for (viewer_id,) in rows.fetchall():
                await ws_manager.publish(_DM_CHANNEL, f"notif:{viewer_id}", payload)
    except Exception as exc:
        logger.warning("[listing_invalidate] fan-out hatası listing_id=%s: %s", listing_id, exc)


router = APIRouter(prefix="/api/listings", tags=["listings"])


# ── Opsiyonel token çözümleyici ─────────────────────────────────────────────
async def _optional_user_id(
    credentials=Depends(bearer_scheme),
) -> int | None:
    if not credentials:
        return None
    return decode_token(credentials.credentials)


@router.get("", response_model=list[ListingOut])
async def get_listings(
    request: Request,
    user_id: int | None = None,
    category: str | None = None,
    subcategory: str | None = None,
    location: str | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
    date_from: str | None = None,
    date_to: str | None = None,
    sort_by: str | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
    condition: str | None = None,
    cursor_at: str | None = None,
    cursor_id: int | None = None,
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
    current_user: User | None = Depends(get_current_user_optional),
):
    if user_id and current_user and user_id == current_user.id:
        active_str = request.query_params.get("active")
        is_active = (active_str.lower() == "true") if active_str else None
        return await GetMyListingsQuery(uow).execute(
            current_user=current_user,
            active=is_active,
            q=q,
            category=category,
            limit=limit,
            offset=offset,
            date_from=date_from,
            date_to=date_to,
        )
    else:
        parsed_cursor_at = None
        if cursor_at:
            with contextlib.suppress(ValueError):
                parsed_cursor_at = datetime.fromisoformat(cursor_at)
        return await SearchListingsQuery().execute(
            db_session=uow.session,
            user_id=user_id,
            category=category,
            subcategory=subcategory,
            location=location,
            q=q,
            limit=limit,
            offset=offset,
            current_user_id=current_user.id if current_user else None,
            date_from=date_from,
            date_to=date_to,
            sort_by=sort_by,
            min_price=min_price,
            max_price=max_price,
            condition=condition,
            cursor_at=parsed_cursor_at,
            cursor_id=cursor_id,
        )


@router.get("/video-feed")
async def get_video_feed(
    limit: int = 8,
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    return await GetVideoFeedQuery(uow).execute(limit=limit)


@router.get("/swipe-feed")
async def get_swipe_feed(
    limit: int = 10,
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
    current_user: User | None = Depends(get_current_user_optional),
):
    preferred: list[str] | None = None
    if current_user:
        try:
            from app.use_cases.feed.queries.feed_queries import FeedQueries

            interests = await FeedQueries(uow).get_user_interests(current_user.id)
            if interests:
                preferred = [cat for cat, _ in sorted(interests.items(), key=lambda x: -x[1])[:3]]
        except Exception:
            pass
    return await GetSwipeFeedQuery(uow).execute(limit=limit, preferred_categories=preferred)


@router.get("/my")
async def get_my_listings(
    request: Request,
    active: str | None = None,
    q: str | None = None,
    category: str | None = None,
    subcategory: str | None = None,
    limit: int = 50,
    offset: int = 0,
    date_from: str | None = None,
    date_to: str | None = None,
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    is_active = (active.lower() == "true") if active else None
    return await GetMyListingsQuery(uow).execute(
        current_user=current_user,
        active=is_active,
        q=q,
        category=category,
        subcategory=subcategory,
        limit=limit,
        offset=offset,
        date_from=date_from,
        date_to=date_to,
    )


@router.get("/{listing_id:int}", response_model=ListingDetailOut)
async def get_listing(
    request: Request,
    listing_id: int,
    current_user_id: int | None = Depends(_optional_user_id),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    _cache_ns = f"listing:{listing_id}"
    _cache_params = {"uid": current_user_id or 0}

    # CACHE-20: Pre-route ETag check — Redis'te saklı ETag eşleşiyorsa DB'ye gitmeden 304.
    client_etag = request.headers.get("if-none-match", "")
    if client_etag:
        stored = await cache_get_etag(_cache_ns, _cache_params)
        if stored and any(etag_normalize(p) == stored for p in client_etag.split(",")):
            return Response(status_code=304, headers={"etag": f'"{stored}"'})

    cached = await cache_get(_cache_ns, _cache_params)
    if cached is not None:
        return cached
    ip_address = request.client.host if request.client else None
    result = await GetListingQuery(uow).execute(listing_id, current_user_id, ip_address=ip_address)
    await cache_set(_cache_ns, _cache_params, result, ttl=60)
    # CACHE-20: Middleware'e cache bilgisi — ETag'ı hesaplanan yanıttan Redis'e kaydet.
    request.state.etag_cache_ns = _cache_ns
    request.state.etag_cache_params = _cache_params
    request.state.etag_cache_ttl = 600
    return result


@router.post("")
@limiter.limit("20/minute")
async def create_listing(
    request: Request,
    payload: dict,
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    result = await CreateListingCommand(uow).execute(
        user_id=current_user.id,
        title=payload.get("title", ""),
        description=payload.get("description"),
        price=payload.get("price"),
        category=payload.get("category", "other"),
        subcategory=payload.get("subcategory"),
        condition=payload.get("condition"),
        province=payload.get("province"),
        district=payload.get("district"),
        location=payload.get("location"),
        extra_fields=payload.get("extra_fields"),
        image_url=payload.get("image_url"),
        image_urls=payload.get("image_urls"),
        thumbnail_url=payload.get("thumbnail_url"),
        video_url=payload.get("video_url"),
        video_thumbnail_url=payload.get("video_thumbnail_url"),
        username=current_user.username,
    )

    pool = get_pool()
    if pool:
        await pool.enqueue_job("generate_listing_embedding_task", result["id"])

    try:
        from app.database_clickhouse import buffer_user_event

        fire_and_forget(
            buffer_user_event(
                event_type="listing_created",
                item_id=result["id"],
                item_type="listing",
                user_id=current_user.id,
                price_point=float(payload.get("price") or 0) or None,
                subcategory=str(payload.get("subcategory") or ""),
            )
        )
    except Exception:
        pass

    return result


@router.put("/{listing_id}")
async def update_listing(
    listing_id: int,
    payload: dict,
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    # Sadece payload'da gerçekten bulunan medya alanlarını ilet.
    # Yoksa _UNSET varsayılanı devreye girer → DB'deki değer değişmez.
    media_kwargs = {}
    for field in ("image_urls", "image_url", "thumbnail_url", "video_url", "video_thumbnail_url"):
        if field in payload:
            media_kwargs[field] = payload[field]

    result = await UpdateListingCommand(uow).execute(
        listing_id=listing_id,
        user_id=current_user.id,
        title=payload.get("title"),
        description=payload.get("description"),
        price=payload.get("price"),
        category=payload.get("category"),
        subcategory=payload.get("subcategory"),
        condition=payload.get("condition"),
        province=payload.get("province"),
        district=payload.get("district"),
        location=payload.get("location"),
        extra_fields=payload.get("extra_fields"),
        **media_kwargs,
    )
    # Redis server-side cache anında temizle — 60s TTL beklemeden taze veri gelsin.
    fire_and_forget(invalidate_cache(f"listing:{listing_id}"))
    # CACHE-23: ilan sahibine ve son görüntüleyenlere mobile entity cache invalidation.
    fire_and_forget(_fanout_listing_invalidate(listing_id, current_user.id))
    return result


@router.get("/{listing_id}/reactivation-cost")
async def reactivation_cost(
    listing_id: int,
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    return await GetReactivationCostQuery(uow).execute(listing_id, current_user)


@router.patch("/{listing_id}/toggle")
async def toggle_listing(
    listing_id: int,
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    result = await ToggleListingCommand(uow).execute(listing_id, current_user)
    fire_and_forget(invalidate_cache(f"listing:{listing_id}"))
    fire_and_forget(_fanout_listing_invalidate(listing_id, current_user.id))
    return result


@router.delete("/{listing_id}")
async def delete_listing(
    listing_id: int,
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    result = await DeleteListingCommand(uow).execute(listing_id=listing_id, user_id=current_user.id, username=current_user.username)
    fire_and_forget(invalidate_cache(f"listing:{listing_id}"))
    fire_and_forget(_fanout_listing_invalidate(listing_id, current_user.id))
    return result


@router.get("/{listing_id}/sale-reference")
async def get_listing_sale_reference(
    listing_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Satılmış bir ilanın satış kaydını döndürür — direkt veya açık artırma."""
    from app.models.auction import Auction
    from app.models.direct_sale import DirectSale
    from app.models.user import User as UserModel

    listing = await db.scalar(select(Listing).where(Listing.id == listing_id, Listing.user_id == current_user.id))
    if not listing:
        raise HTTPException(status_code=404, detail="LISTING_NOT_FOUND")

    # Önce direkt satış ara
    ds = await db.scalar(
        select(DirectSale).where(DirectSale.listing_id == listing_id).order_by(DirectSale.id.desc()).limit(1)
    )
    if ds:
        return {"type": "direct", "id": ds.id}

    # Sonra açık artırma ara
    from sqlalchemy.orm import aliased

    winner_alias = aliased(UserModel)
    row = await db.execute(
        select(
            Auction.id,
            Auction.item_name,
            Auction.final_price,
            Auction.start_price,
            Auction.is_bought_it_now,
            Auction.bid_count,
            Auction.started_at,
            Auction.ended_at,
            Auction.proof_image_url,
            Listing.image_url,
            Listing.thumbnail_url,
            Listing.category,
            winner_alias.username.label("buyer_username"),
            winner_alias.id.label("buyer_id"),
        )
        .join(Listing, Listing.id == Auction.listing_id, isouter=True)
        .join(winner_alias, winner_alias.id == Auction.winner_id, isouter=True)
        .where(Auction.listing_id == listing_id, Auction.status == "completed")
        .order_by(Auction.id.desc())
        .limit(1)
    )
    auction = row.first()
    if auction:
        return {
            "type": "auction",
            "id": auction.id,
            "item_name": auction.item_name,
            "final_price": float(auction.final_price) if auction.final_price else 0.0,
            "total_revenue": float(auction.final_price) if auction.final_price else 0.0,
            "start_price": float(auction.start_price) if auction.start_price else 0.0,
            "is_bought_it_now": auction.is_bought_it_now,
            "bid_count": auction.bid_count,
            "started_at": auction.started_at.isoformat() if auction.started_at else None,
            "ended_at": auction.ended_at.isoformat() if auction.ended_at else None,
            "proof_image_url": auction.proof_image_url,
            "image_url": auction.thumbnail_url or auction.image_url,
            "thumbnail_url": auction.thumbnail_url or auction.image_url,
            "category": auction.category,
            "listing_id": listing_id,
            "buyer_username": auction.buyer_username,
            "buyer_id": auction.buyer_id,
        }

    raise HTTPException(status_code=404, detail="SALE_NOT_FOUND")


@router.post("/{listing_id}/offers")
async def create_offer(
    listing_id: int,
    payload: ListingOfferCreate,
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    return await CreateListingOfferCommand(uow).execute(listing_id, current_user, payload.amount)


@router.post("/{listing_id}/view", status_code=204)
async def record_listing_view(
    listing_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Doğrudan raw SQL impression kaydı — UoW gerektirmez
    await db.execute(
        sql_text("""
            INSERT INTO listing_impressions (user_id, listing_id)
            VALUES (:uid, :lid)
            ON CONFLICT DO NOTHING
        """),
        {"uid": current_user.id, "lid": listing_id},
    )
    await db.commit()


@router.post("/{listing_id}/like")
async def toggle_listing_like(
    listing_id: int,
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    from app.use_cases.listings.commands.like_listing import LikeListingCommand

    return await LikeListingCommand(uow).execute(listing_id, current_user.id)


@router.get("/{listing_id}/offers")
async def get_listing_offers(
    listing_id: int,
    limit: int = FastApiQuery(20, ge=1, le=100),
    offset: int = FastApiQuery(0, ge=0),
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    return await GetListingOffersQuery(uow).execute(
        listing_id,
        current_user_id=current_user.id,
        limit=limit,
        offset=offset,
    )


# ── Similar Listings ──────────────────────────────────────────────────────────


@router.get("/{listing_id}/similar")
async def similar_listings(
    listing_id: int,
    limit: int = 10,
    db: AsyncSession = Depends(get_db),
):
    from sqlalchemy import case as sa_case

    listing = await db.scalar(select(Listing).where(Listing.id == listing_id))
    if not listing:
        return []
    result = await db.execute(
        select(Listing)
        .where(
            Listing.id != listing_id,
            Listing.category == listing.category,
            Listing.status == ListingStatus.ACTIVE,
        )
        .order_by(
            # Aynı condition → önce göster; condition yoksa nötr
            sa_case(
                (Listing.condition == listing.condition, 0),
                else_=1,
            ),
            Listing.created_at.desc(),
        )
        .limit(limit)
    )
    items = result.scalars().all()
    return [
        {
            "id": item.id,
            "title": item.title,
            "price": item.price,
            "image_url": item.image_url,
            "image_urls": _parse_image_urls(item.image_urls),
            "thumbnail_url": item.thumbnail_url,
            "video_url": item.video_url,
            "video_thumbnail_url": item.video_thumbnail_url,
            "category": item.category,
            "condition": item.condition,
            "location": item.location,
            "status": item.status.value if hasattr(item.status, "value") else str(item.status),
        }
        for item in items
    ]


# ── Notification Cooldown ─────────────────────────────────────────────────────

_BLAST_COOLDOWN_SECS = 86400  # 24 saat


@router.get("/{listing_id}/notification-cooldown")
async def notification_cooldown(
    listing_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    last_sent = await db.scalar(
        select(MassNotificationCampaign.created_at)
        .where(
            MassNotificationCampaign.listing_id == listing_id,
            MassNotificationCampaign.user_id == current_user.id,
        )
        .order_by(MassNotificationCampaign.created_at.desc())
        .limit(1)
    )
    if last_sent:
        aware = last_sent.replace(tzinfo=UTC) if last_sent.tzinfo is None else last_sent
        elapsed = int((datetime.now(UTC) - aware).total_seconds())
        remaining = max(0, _BLAST_COOLDOWN_SECS - elapsed)
        return {"seconds_remaining": remaining}
    return {"seconds_remaining": 0}


# ── Audience Estimate ─────────────────────────────────────────────────────────


async def _build_listing_audience(
    listing_id: int,
    listing_category: str,
    owner_id: int,
    db: AsyncSession,
    cap: int = 500,
) -> list[int]:
    """
    İlan için potansiyel hedef kitleyi iki sinyalden oluşturur:
    1. Doğrudan görüntüleyenler  — ClickHouse user_events → listing_impressions fallback
    2. Kategori ilgisi olanlar   — user_interests WHERE category = listing.category AND score >= 0.3

    İkisi birleştirilip (union) owner_id filtresi uygulanır.
    """
    audience: set[int] = set()

    # ── Sinyal 1: Doğrudan görüntüleyenler ───────────────────────────────────
    try:
        from app.database_clickhouse import get_clickhouse_client

        ch = await get_clickhouse_client()
        vid_result = await ch.query(
            """
            SELECT DISTINCT user_id
            FROM user_events
            WHERE item_id = %(lid)s
              AND event_type IN ('view', 'dwell', 'detail_dwell', 'click')
              AND timestamp >= now() - INTERVAL 30 DAY
              AND user_id != %(uid)s
              AND user_id != 0
            LIMIT 500
        """,
            parameters={"lid": listing_id, "uid": owner_id},
        )
        audience.update(int(r[0]) for r in vid_result.result_rows)
    except Exception as exc:
        logging.getLogger(__name__).warning("[AudienceEstimate] ClickHouse başarısız: %s", exc)
        # ClickHouse yoksa listing_impressions'dan doğrudan görüntüleyenleri al
        rows = await db.execute(
            sql_text(
                "SELECT DISTINCT user_id FROM listing_impressions WHERE listing_id = :lid AND user_id != :uid LIMIT 500"
            ),
            {"lid": listing_id, "uid": owner_id},
        )
        audience.update(r[0] for r in rows.fetchall())

    # ── Sinyal 2: Kategori ilgisi olan potansiyel kullanıcılar ───────────────
    # user_interests: bu kategoriyle ilgilenen (score >= 0.3) kullanıcılar
    try:
        interest_rows = await db.execute(
            sql_text("""
                SELECT DISTINCT user_id
                FROM user_interests
                WHERE category = :cat
                  AND score >= 0.3
                  AND user_id != :uid
                LIMIT :lim
            """),
            {"cat": listing_category, "uid": owner_id, "lim": cap},
        )
        audience.update(r[0] for r in interest_rows.fetchall())
    except Exception as exc:
        logging.getLogger(__name__).warning("[AudienceEstimate] user_interests sorgusu başarısız: %s", exc)

    return list(audience)[:cap]


@router.get("/{listing_id}/audience-estimate")
async def audience_estimate(
    listing_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    listing = await db.scalar(select(Listing).where(Listing.id == listing_id, Listing.user_id == current_user.id))
    if not listing:
        raise NotFoundException(code="LISTING_NOT_FOUND")
    if listing.status != ListingStatus.ACTIVE:
        raise ListingNotActiveException()

    cap = credit_service.per_op_cap(CreditFeature.BLAST, current_user.user_type)
    limit = credit_service.free_limit(CreditFeature.BLAST, current_user.user_type)
    used = await credit_service.get_used(CreditFeature.BLAST, current_user.id, current_user.premium_since)
    credits_remaining = max(0, limit - used)

    candidate_ids = await _build_listing_audience(
        listing_id=listing_id,
        listing_category=listing.category or "",
        owner_id=current_user.id,
        db=db,
    )

    reachable = 0
    if candidate_ids:
        token_count = await db.scalar(
            sql_text("""
            SELECT COUNT(*) FROM users
            WHERE id = ANY(:ids)
              AND fcm_token IS NOT NULL AND fcm_token != ''
              AND id NOT IN (SELECT follower_id FROM follows WHERE followed_id = :me)
        """),
            {"ids": candidate_ids, "me": current_user.id},
        )
        reachable = int(token_count or 0)

    actual_cap = min(reachable, cap)
    free_used = min(credits_remaining, actual_cap)
    paid_count = actual_cap - free_used
    estimated_cost = paid_count * credit_service.cost_teqlik(CreditFeature.BLAST)

    return {
        "audience_size": reachable,
        "blast_credits_remaining": credits_remaining,
        "per_blast_cap": cap,
        "teqlik_balance": current_user.teqlik_balance,
        "estimated_cost": estimated_cost,
    }


# ── Fiyat Sinyali (DS / Auction start için) ──────────────────────────────────


class ListingPriceSignalOut(BaseModel):
    suggested_price: float | None = None
    ds_avg: float | None = None
    auction_avg: float | None = None
    sample_count: int = 0
    confidence: str = "low"  # "low" | "medium" | "high"


_EMPTY_SIGNAL = ListingPriceSignalOut()

_SIMILAR_ATTRS_SQL = sql_text("""
    SELECT price, sale_type FROM (
        SELECT a.final_price AS price, 'auction' AS sale_type
        FROM auctions a
        JOIN listings l ON a.listing_id = l.id
        WHERE a.listing_id != :listing_id
          AND a.winner_id IS NOT NULL
          AND a.final_price IS NOT NULL
          AND a.ended_at >= NOW() - INTERVAL '180 days'
          AND l.subcategory = :subcategory
          AND (:brand   = '' OR l.brand      = :brand)
          AND (:model   = '' OR l.model_name = :model)
          AND (:cond    = '' OR l.condition  = :cond)

        UNION ALL

        SELECT dso.unit_price, 'ds'
        FROM direct_sale_orders dso
        JOIN listings l ON dso.listing_id = l.id
        WHERE dso.listing_id != :listing_id
          AND dso.status = 'completed'
          AND dso.created_at >= NOW() - INTERVAL '180 days'
          AND l.subcategory = :subcategory
          AND (:brand   = '' OR l.brand      = :brand)
          AND (:model   = '' OR l.model_name = :model)
          AND (:cond    = '' OR l.condition  = :cond)
    ) sub
""")

_EXACT_SALES_SQL = sql_text("""
    SELECT final_price AS price, 'auction' AS sale_type
    FROM auctions
    WHERE listing_id = :listing_id
      AND winner_id IS NOT NULL
      AND final_price IS NOT NULL
      AND ended_at >= NOW() - INTERVAL '365 days'

    UNION ALL

    SELECT unit_price, 'ds'
    FROM direct_sale_orders
    WHERE listing_id = :listing_id
      AND status = 'completed'
      AND created_at >= NOW() - INTERVAL '365 days'
""")


def _compute_signal(rows: list, confidence: str) -> ListingPriceSignalOut:
    ds_prices = [float(p) for p, t in rows if t == "ds"]
    auction_prices = [float(p) for p, t in rows if t == "auction"]
    ds_avg = round(sum(ds_prices) / len(ds_prices), 2) if ds_prices else None
    auction_avg = round(sum(auction_prices) / len(auction_prices), 2) if auction_prices else None

    if ds_avg is not None and auction_avg is not None:
        suggested = round(ds_avg * 0.70 + auction_avg * 0.30, 2)
    elif ds_avg is not None:
        suggested = ds_avg
    else:
        # Auction-only: DS genellikle auction'dan ~%10 daha ucuz
        suggested = round(auction_avg * 0.90, 2)  # type: ignore[operator]

    return ListingPriceSignalOut(
        suggested_price=suggested,
        ds_avg=ds_avg,
        auction_avg=auction_avg,
        sample_count=len(rows),
        confidence=confidence,
    )


@router.get("/{listing_id}/price-signal", response_model=ListingPriceSignalOut)
async def listing_price_signal(
    listing_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    İlanlı DS / Auction start için fiyat sinyali.
    Teqlif'in organik satış verisinden beslenir — TEQlik harcanmaz.
    Yeterli veri yoksa boş döner (öneri gösterilmez).
    """
    listing = await db.scalar(select(Listing).where(Listing.id == listing_id, Listing.user_id == current_user.id))
    if not listing:
        raise NotFoundException(code="LISTING_NOT_FOUND")

    MIN_EXACT = 2
    MIN_SIMILAR = 5
    MIN_BROAD = 10

    # 1. Aynı ilanın geçmiş satışları
    result = await db.execute(_EXACT_SALES_SQL, {"listing_id": listing_id})
    rows = result.fetchall()
    if len(rows) >= MIN_EXACT:
        conf = "high" if len(rows) >= 5 else "medium"
        return _compute_signal(rows, conf)

    # 2. Benzer ilanlar — subcategory + brand + model + condition
    subcat = listing.subcategory or ""
    brand = listing.brand or ""
    model = listing.model_name or ""
    cond = listing.condition or ""

    if not subcat:
        return _EMPTY_SIGNAL

    params = {"listing_id": listing_id, "subcategory": subcat, "brand": brand, "model": model, "cond": cond}

    result = await db.execute(_SIMILAR_ATTRS_SQL, params)
    rows = result.fetchall()
    if len(rows) >= MIN_SIMILAR:
        return _compute_signal(rows, "medium")

    # 3. Kondisyon olmadan — subcategory + brand + model
    if cond:
        result = await db.execute(_SIMILAR_ATTRS_SQL, {**params, "cond": ""})
        rows = result.fetchall()
        if len(rows) >= MIN_SIMILAR:
            return _compute_signal(rows, "low")

    # 4. Model olmadan — subcategory + brand
    if model:
        result = await db.execute(_SIMILAR_ATTRS_SQL, {**params, "model": "", "cond": ""})
        rows = result.fetchall()
        if len(rows) >= MIN_BROAD:
            return _compute_signal(rows, "low")

    return _EMPTY_SIGNAL


# ── AI Listing Description ────────────────────────────────────────────────────


class GenerateDescriptionRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=200)
    category: str = Field(..., min_length=1, max_length=50)
    condition: str | None = Field(default=None)
    price: float | None = Field(default=None, ge=0)
    subcategory: str | None = Field(default=None)
    extra_fields: dict[str, Any] | None = Field(default=None)
    lang: str = Field(default="tr")


@router.get("/ai-desc-credits")
async def ai_desc_credits(current_user: User = Depends(get_current_user)):
    """PRO kullanıcının bu ayki AI açıklama yazarı kredi durumunu döndürür."""
    if not has_subscription(current_user.user_type):
        return {
            "used": 0,
            "limit": 0,
            "remaining": 0,
            "cost_teqlik": credit_service.cost_teqlik(CreditFeature.AI_DESC),
            "user_type": "standard",
            "renewal_date": None,
        }
    used = await credit_service.get_used(CreditFeature.AI_DESC, current_user.id, current_user.premium_since)
    limit = credit_service.free_limit(CreditFeature.AI_DESC, current_user.user_type)
    remaining = max(0, limit - used)
    renewal_date: str | None = None
    if current_user.premium_since:
        renewal_date = credit_service.next_billing_date(current_user.premium_since).isoformat()
    return {
        "used": used,
        "limit": limit,
        "remaining": remaining,
        "cost_teqlik": credit_service.cost_teqlik(CreditFeature.AI_DESC),
        "user_type": current_user.user_type,
        "renewal_date": renewal_date,
    }


from app.services.ml.ai_proxy_client import generate_via_proxy


@router.post("/generate-description")
@limiter.limit("10/minute")
async def generate_description(
    request: Request,
    body: GenerateDescriptionRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    AI ilan açıklaması üretir — node2 (Groq + Gemini) primary, lokal Groq fallback.
    PRO: ayda 6 ücretsiz, sonrası 5 TEQlik. Standart: her seferinde 5 TEQlik.
    """
    logger.info("[API] /generate-description user_id=%s title=%r", current_user.id, body.title[:60])

    # ── Atomik ön kontrol + kredi düş (TOCTOU önlenir) ──────────────────────────
    _ai_desc_cost = credit_service.cost_teqlik(CreditFeature.AI_DESC)
    _ai_desc_limit = credit_service.free_limit(CreditFeature.AI_DESC, current_user.user_type)

    # Redis sayacı LLM çağrısından ÖNCE artırılır: paralel istekler aynı anda
    # "limit içinde" sayılıp ücret atlatamaz (SRE-65).
    ai_used_new = await credit_service.increment(CreditFeature.AI_DESC, current_user.id, current_user.premium_since)

    teqlik_spent = 0
    if not has_subscription(current_user.user_type) or ai_used_new > _ai_desc_limit:
        # Standart kullanıcı VEYA ücretli tier ücretsiz limitini aştı → atomik DB düşürme LLM öncesi
        result = await db.execute(
            sql_text(
                "UPDATE users SET teqlik_balance = teqlik_balance - :cost "
                "WHERE id = :uid AND teqlik_balance >= :cost "
                "RETURNING teqlik_balance"
            ),
            {"cost": _ai_desc_cost, "uid": current_user.id},
        )
        if result.scalar_one_or_none() is None:
            raise InsufficientFundsException(
                code="MONTHLY_LIMIT_INSUFFICIENT_FUNDS"
                if has_subscription(current_user.user_type)
                else "INSUFFICIENT_FUNDS"
            )
        db.add(TeqlikTransaction(user_id=current_user.id, amount=-_ai_desc_cost, transaction_type="spend_ai_desc"))
        await db.commit()
        teqlik_spent = _ai_desc_cost

    # ── AI üretimi — node2'ye ilet, yoksa lokal fallback ─────────────────────
    params = dict(
        title=body.title,
        category=body.category,
        condition=body.condition,
        price=body.price,
        subcategory=body.subcategory,
        extra_fields=body.extra_fields,
        lang=body.lang,
    )
    try:
        # generate_via_proxy lokal fallback da dahil tüm provider'lar başarısız olursa
        # AIServiceBusyException fırlatır (503).
        description, provider = await generate_via_proxy(params)
    except Exception:
        # Compensating transaction: LLM başarısız olursa düşürülen TEQlik iade edilir
        if teqlik_spent:
            try:
                await db.execute(
                    sql_text("UPDATE users SET teqlik_balance = teqlik_balance + :cost WHERE id = :uid"),
                    {"cost": teqlik_spent, "uid": current_user.id},
                )
                db.add(
                    TeqlikTransaction(user_id=current_user.id, amount=teqlik_spent, transaction_type="refund_ai_desc")
                )
                await db.commit()
            except Exception as refund_exc:
                logger.error(
                    "[AI Desc] İade başarısız user_id=%s cost=%d: %s", current_user.id, teqlik_spent, refund_exc
                )
        raise

    logger.info("[API] /generate-description done | provider=%s teqlik_spent=%d", provider, teqlik_spent)
    return {"description": description, "provider": provider, "teqlik_spent": teqlik_spent}


# ── Send Mass Notification ────────────────────────────────────────────────────


class MassNotificationRequest(BaseModel):
    estimated_cost: int = Field(default=0, ge=0)
    recipient_count: int | None = Field(default=None, ge=1)


@router.post("/{listing_id}/send-mass-notification", status_code=202)
async def send_mass_notification(
    listing_id: int,
    body: MassNotificationRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Cooldown kontrolü
    last_sent = await db.scalar(
        select(MassNotificationCampaign.created_at)
        .where(
            MassNotificationCampaign.listing_id == listing_id,
            MassNotificationCampaign.user_id == current_user.id,
        )
        .order_by(MassNotificationCampaign.created_at.desc())
        .limit(1)
    )
    if last_sent:
        aware = last_sent.replace(tzinfo=UTC) if last_sent.tzinfo is None else last_sent
        elapsed = int((datetime.now(UTC) - aware).total_seconds())
        remaining = max(0, _BLAST_COOLDOWN_SECS - elapsed)
        if remaining > 0:
            raise CooldownException(seconds_remaining=remaining)

    listing = await db.scalar(select(Listing).where(Listing.id == listing_id, Listing.user_id == current_user.id))
    if not listing:
        raise NotFoundException(code="LISTING_NOT_FOUND")
    if listing.status != ListingStatus.ACTIVE:
        raise ListingNotActiveException()

    cap = credit_service.per_op_cap(CreditFeature.BLAST, current_user.user_type)
    limit = credit_service.free_limit(CreditFeature.BLAST, current_user.user_type)
    used = await credit_service.get_used(CreditFeature.BLAST, current_user.id, current_user.premium_since)
    credits_remaining = max(0, limit - used)

    desired = body.recipient_count or cap
    max_paid_authorized = body.estimated_cost // credit_service.cost_teqlik(CreditFeature.BLAST)
    # actual_count: PG sorgu tavanı için tahmin — asıl kredi rezervasyonu aşağıda atomik yapılır
    actual_count = min(desired, credits_remaining + max_paid_authorized, cap)

    # Hedef kitleyi oluştur: doğrudan görüntüleyenler + kategori ilgisi olanlar
    candidate_ids = await _build_listing_audience(
        listing_id=listing_id,
        listing_category=listing.category or "",
        owner_id=current_user.id,
        db=db,
        cap=min(cap * 3, 1500),
    )

    if not candidate_ids:
        return {"sent": 0, "spent": 0, "code": "NO_AUDIENCE_DATA"}

    token_rows = (
        await db.execute(
            sql_text("""
        SELECT fcm_token FROM users
        WHERE id = ANY(:ids)
          AND fcm_token IS NOT NULL AND fcm_token != ''
          AND id NOT IN (SELECT follower_id FROM follows WHERE followed_id = :me)
        LIMIT :cap
    """),
            {"ids": candidate_ids, "me": current_user.id, "cap": actual_count},
        )
    ).fetchall()
    fcm_tokens = [r[0] for r in token_rows]

    if not fcm_tokens:
        return {"sent": 0, "spent": 0, "code": "NO_RECIPIENTS"}

    # ── Atomik check-and-consume (TOCTOU önleme) ──────────────────────────────
    # get_used yukarıda yalnızca actual_count tahmini için kullanıldı; asıl
    # rezervasyon burada Lua script ile tek adımda atomik yapılır.
    free_used = await credit_service.check_and_consume(
        CreditFeature.BLAST,
        current_user.id,
        current_user.premium_since,
        count=len(fcm_tokens),
        user_type=current_user.user_type,
    )
    paid_count = len(fcm_tokens) - free_used
    teqlik_cost = paid_count * credit_service.cost_teqlik(CreditFeature.BLAST)

    # Atomik rezervasyon önceden onaylanan tutarı aşıyorsa token listesini kırp
    if teqlik_cost > body.estimated_cost:
        max_paid_tokens = body.estimated_cost // credit_service.cost_teqlik(CreditFeature.BLAST)
        fcm_tokens = fcm_tokens[: free_used + max_paid_tokens]
        paid_count = len(fcm_tokens) - free_used
        teqlik_cost = paid_count * credit_service.cost_teqlik(CreditFeature.BLAST)
        if not fcm_tokens:
            return {"sent": 0, "spent": 0, "code": "NO_RECIPIENTS"}

    from app.services.firebase_service import InvalidFCMTokenError, send_push
    from app.utils.i18n import _get_t

    _t = _get_t(current_user.locale or "tr")

    async def _send_one(token: str) -> None:
        try:
            await send_push(
                token=token,
                title=_t("notifRetargetTitle"),
                body=listing.title,
                notif_type="new_listing",
                extra_data={"listing_id": str(listing_id), "url": f"/listing/{listing_id}"},
            )
        except InvalidFCMTokenError:
            pass
        except Exception as exc:
            logging.getLogger(__name__).warning("[MassNotif] Push başarısız: %s", exc)

    # Önce bakiyeyi atomik olarak düş, sonra FCM gönder
    if teqlik_cost > 0:
        # Atomik: bakiye yeterliyse düş ve yeni bakiyeyi döndür; yetersizse 0 satır döner
        upd = await db.execute(
            sql_text(
                "UPDATE users SET teqlik_balance = teqlik_balance - :cost "
                "WHERE id = :uid AND teqlik_balance >= :cost RETURNING teqlik_balance"
            ),
            {"cost": teqlik_cost, "uid": current_user.id},
        )
        if upd.fetchone() is None:
            raise InsufficientFundsException()
        db.add(
            TeqlikTransaction(
                user_id=current_user.id,
                amount=-teqlik_cost,
                transaction_type="spend_blast",
                reference_id=listing_id,
                reference_type="listing",
            )
        )

    # Kampanya kaydı
    campaign = MassNotificationCampaign(
        user_id=current_user.id,
        listing_id=listing_id,
        target_count=len(fcm_tokens),
        sent_count=len(fcm_tokens),
        spent_teqlik=teqlik_cost,
        spent_free_credits=free_used,
    )
    db.add(campaign)

    await db.commit()
    await invalidate_user_session_cache(current_user.id)

    # check_and_consume ile atomik olarak tüketildi — increment gerekmez.

    # FCM commit'ten SONRA gönderilir — bakiye kesinleşmeden bildirim gitmesin
    sent = 0
    for i in range(0, len(fcm_tokens), 50):
        chunk = fcm_tokens[i : i + 50]
        await asyncio.gather(*[_send_one(t) for t in chunk])
        sent += len(chunk)

    logging.getLogger(__name__).info(
        "[MassNotif] Gönderildi | seller=%d | listing=%d | sent=%d | free=%d | paid=%d | cost=%d TEQlik",
        current_user.id,
        listing_id,
        sent,
        free_used,
        paid_count,
        teqlik_cost,
    )

    return {"sent": sent, "spent": teqlik_cost}
