"""
Kullanıcı router — Clean Router Pattern.

Her endpoint sadece:
  1. Bağımlılıkları (auth, db) alır
  2. UserService'i instantiate eder
  3. Uygun servis metodunu çağırır ve sonucu döner

İş mantığı, DB sorguları ve yetki kontrolleri tamamen
app.services.user_service.UserService'e taşınmıştır.
"""

import math

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy import text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import Response

from app.core.exceptions import NotFoundException
from app.core.read_cache import cache_get, cache_get_etag, cache_set, etag_normalize
from app.core.uow import SqlAlchemyUnitOfWork
from app.database import get_db, get_uow
from app.models.enums import UserStatus
from app.models.referral import Referral
from app.models.user import User
from app.schemas.block import BlockedUserOut, BlockStatusOut
from app.services.referral_service import apply_referral
from app.use_cases.users.commands.block_commands import UnblockUserCommand
from app.use_cases.users.queries.get_blocked_users import GetBlockedUsersQuery
from app.use_cases.users.queries.get_user_profile import GetUserProfileQuery
from app.utils.auth import bearer_scheme, decode_token, get_current_user

router = APIRouter(prefix="/api/users", tags=["users"])


class ApplyReferralBody(BaseModel):
    referral_code: str = Field(min_length=4, max_length=12)


# ── Opsiyonel kullanıcı bağımlılığı (unauthenticated profil erişimi) ─────────
async def _optional_user(
    credentials=Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User | None:
    if not credentials:
        return None
    user_id = decode_token(credentials.credentials)
    if not user_id:
        return None
    result = await db.execute(select(User).where(User.id == user_id, User.status == UserStatus.ACTIVE))
    return result.scalar_one_or_none()


# ── Endpoints ────────────────────────────────────────────────────────────────


@router.get("/blocked", response_model=list[BlockedUserOut])
async def list_blocked_users(
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    return await GetBlockedUsersQuery(uow).execute(current_user)


@router.post("/{username}/block", response_model=BlockStatusOut)
async def block_user(
    username: str,
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    from app.use_cases.users.block_user_use_case import BlockUserUseCase

    return await BlockUserUseCase(uow).execute(username, current_user)


@router.delete("/{username}/block", response_model=BlockStatusOut)
async def unblock_user(
    username: str,
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    return await UnblockUserCommand(uow).execute(username, current_user)


@router.post("/apply-referral")
async def apply_referral_code(
    request: Request,
    body: ApplyReferralBody,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.utils.i18n import get_locale

    lang = get_locale(request=request)
    # get_current_user → CurrentUserDTO; servis ORM instance bekliyor
    db_user = await db.get(User, current_user.id)
    if db_user is None:
        raise NotFoundException(code="USER_NOT_FOUND")
    return await apply_referral(db, db_user, body.referral_code, lang)


from app.services.referral_service import ensure_valid_referral_code


@router.get("/my-referral")
async def my_referral(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Kullanıcının kendi davet kodunu, son kullanma tarihini ve istatistiklerini döner."""
    # get_current_user → CurrentUserDTO; servis ORM instance bekliyor
    db_user = await db.get(User, current_user.id)
    if db_user is None:
        raise NotFoundException(code="USER_NOT_FOUND")
    ref_data = await ensure_valid_referral_code(db, db_user)

    total_invited = await db.scalar(select(func.count()).where(Referral.referrer_id == current_user.id))
    already_used = await db.scalar(select(Referral).where(Referral.referred_id == current_user.id))
    return {
        "referral_code": ref_data["code"],
        "expires_at": ref_data["expires_at"],
        "total_invited": total_invited or 0,
        "referrer_bonus_per_invite": 50,
        "referred_bonus": 10,
        "already_used_a_code": already_used is not None,
    }


@router.get("/suggested-sellers")
async def get_suggested_sellers(
    limit: int = Query(default=20, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Kullanıcının ilgi profiline göre 'Kimi Takip Et' önerilerini döndürür.

    Algoritma:
      1. user_interests → kullanıcının ilgi kategorileri (top-5)
      2. Bu kategorilerde en çok aktif ilan bulunan satıcılar seçilir
      3. Kullanıcının zaten takip ettiği satıcılar hariç tutulur
      4. Sıralama: kategori_eşleşme × ilan_sayısı_skoru × satıcı_kalitesi
    """
    from app.utils.redis_client import get_redis

    redis = await get_redis()
    cached_interests = await redis.get(f"interests:{current_user.id}")
    if cached_interests:
        import json as _json

        interests = _json.loads(cached_interests)
    else:
        rows = await db.execute(
            sa_text("SELECT category, score FROM user_interests WHERE user_id = :uid ORDER BY score DESC LIMIT 5"),
            {"uid": current_user.id},
        )
        interests = {row.category: row.score for row in rows}

    top_cats = list(interests.keys())[:5] if interests else []

    if top_cats:
        cat_params: dict = {}
        case_parts: list[str] = []
        for i, (cat, score) in enumerate(list(interests.items())[:5]):
            cat_params[f"cat{i}"] = cat
            cat_params[f"score{i}"] = round(score, 4)
            case_parts.append(f"WHEN l.category = :cat{i} THEN :score{i}")
        cat_score_expr = "COALESCE(MAX(CASE " + " ".join(case_parts) + " ELSE 0.0 END), 0.0)"
        order_expr = f"""
            {cat_score_expr} * 0.60
            + LEAST(LOG(1.0 + COUNT(l.id)) / 4.0, 0.25)
            + LEAST(LOG(1.0 + u.follower_count) / 8.0, 0.15)
        """
    else:
        cat_params = {}
        # Cold start: kişisel ilgi yok — son 7 gün içinde en aktif satıcıları öne çıkar
        cat_score_expr = "0.0"
        order_expr = """
            LEAST(LOG(1.0 + COUNT(l.id)) / 4.0, 0.40)
            + LEAST(LOG(1.0 + u.follower_count) / 8.0, 0.25)
            + CASE WHEN MAX(l.created_at) > NOW() - INTERVAL '7 days' THEN 0.25 ELSE 0.0 END
            + LEAST(LOG(1.0 + COUNT(CASE WHEN l.created_at > NOW() - INTERVAL '7 days' THEN 1 END)) / 3.0, 0.10)
        """

    base_query = f"""
        SELECT
            u.id,
            u.username,
            u.full_name,
            u.profile_image_url,
            u.bio,
            (u.email_verified AND u.phone_verified) AS is_verified,
            u.user_type,
            COUNT(l.id)                                     AS listing_count,
            {cat_score_expr}                                AS cat_match,
            u.follower_count                                AS follower_count
        FROM users u
        INNER JOIN listings l ON l.user_id = u.id
            AND l.status = 'active' AND l.status != 'deleted'
        WHERE u.id != :uid
          AND u.status = 'active'
          AND u.id NOT IN (
              SELECT blocked_id FROM user_blocks WHERE blocker_id = :uid
              UNION
              SELECT blocker_id FROM user_blocks WHERE blocked_id = :uid
          )
        {{follow_filter}}
        GROUP BY u.id, u.username, u.full_name, u.profile_image_url, u.bio, u.email_verified, u.phone_verified, u.user_type, u.follower_count
        HAVING COUNT(l.id) >= 1
        ORDER BY ({order_expr}) DESC
        LIMIT :lim
    """

    fetch_lim = min(limit * 2, 100)
    base_params = {"uid": current_user.id, "lim": fetch_lim, **cat_params}

    result = await db.execute(
        sa_text(
            base_query.format(
                follow_filter="AND u.id NOT IN (SELECT followed_id FROM follows WHERE follower_id = :uid)"
            )
        ),
        base_params,
    )
    rows_out = result.fetchall()

    # Takip edilmeyenler boşsa takip edilenleri de göster (fallback)
    if not rows_out:
        result = await db.execute(
            sa_text(base_query.format(follow_filter="")),
            base_params,
        )
        rows_out = result.fetchall()

    # Redis'ten satıcı rozeti verisi — badge sinyal ağırlığı
    if rows_out:
        seller_ids = [row[0] for row in rows_out]
        raw_badges = await redis.mget(*[f"seller:badge:{sid}" for sid in seller_ids])

        def _badge_score(b) -> float:
            if b is None:
                return 0.0
            s = b.decode() if isinstance(b, bytes) else str(b)
            return 1.0 if s == "trusted_seller" else (0.5 if s == "active_seller" else 0.0)

        badge_map = {sid: _badge_score(b) for sid, b in zip(seller_ids, raw_badges, strict=False)}

        def _rank(row) -> float:
            cat_m = float(row[8])
            badge = badge_map.get(row[0], 0.0)
            lst_cnt = int(row[7])
            fol_cnt = int(row[9])
            return (
                cat_m * 0.45
                + badge * 0.20
                + min(math.log(1.0 + lst_cnt) / 4.0, 0.20)
                + min(math.log(1.0 + fol_cnt) / 8.0, 0.15)
            )

        rows_out = sorted(rows_out, key=_rank, reverse=True)[:limit]

    if rows_out:
        from app.use_cases.listings.queries.listing_utils import fetch_live_story_status
        seller_ids = [row[0] for row in rows_out]
        live_story = await fetch_live_story_status(db, seller_ids)
    else:
        live_story = {}

    return [
        {
            "id": row[0],
            "username": row[1],
            "full_name": row[2],
            "profile_image_url": row[3],
            "bio": row[4],
            "is_verified": row[5],
            "user_type": row[6],
            "listing_count": row[7],
            "follower_count": row[9],
            "is_live": live_story.get(row[0], {}).get("is_live", False),
            "has_story": live_story.get(row[0], {}).get("has_story", False),
            "active_stream_id": live_story.get(row[0], {}).get("active_stream_id"),
        }
        for row in rows_out
    ]


@router.get("/{username}")
async def get_user_profile(
    request: Request,
    username: str,
    current_user: User | None = Depends(_optional_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    _cache_params = {"username": username, "viewer_id": current_user.id if current_user else 0}

    # CACHE-20: Pre-route ETag check — Redis'te saklı ETag eşleşiyorsa DB'ye gitmeden 304.
    client_etag = request.headers.get("if-none-match", "")
    if client_etag:
        stored = await cache_get_etag("user_profile", _cache_params, prefix_key=username)
        if stored and any(etag_normalize(p) == stored for p in client_etag.split(",")):
            return Response(status_code=304, headers={"etag": f'"{stored}"'})

    cached = await cache_get("user_profile", _cache_params, prefix_key=username)
    if cached is not None:
        return cached
    result = await GetUserProfileQuery(uow).execute(username, current_user)
    await cache_set("user_profile", _cache_params, result, ttl=300, prefix_key=username)
    # CACHE-20: Middleware'e cache bilgisi — ETag'ı hesaplanan yanıttan Redis'e kaydet.
    request.state.etag_cache_ns = "user_profile"
    request.state.etag_cache_params = _cache_params
    request.state.etag_cache_prefix = username
    request.state.etag_cache_ttl = 1800
    return result
