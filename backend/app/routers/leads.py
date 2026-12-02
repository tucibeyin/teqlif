"""
Lead Generation (Sıcak Talep & Kitle Satışı) Router

GET  /api/leads/audience-size  — Son 7 gün içinde ilgili ilanları gören eşsiz kullanıcı sayısı
GET  /api/leads/blast-credits  — Aylık blast kredi durumu
POST /api/leads/send-blast     — Hedef kitleye push bildirimi gönder
"""

from __future__ import annotations

import asyncio
import hashlib
import logging

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy import text as sql_text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import CooldownException, ForbiddenException, InsufficientFundsException, NotFoundException
from app.database import AsyncSessionLocal, get_db
from app.models.enums import ListingStatus
from app.models.listing import Listing
from app.models.teqlik_transaction import TeqlikTransaction
from app.models.user import User
from app.services import credit_service
from app.services.credit_service import CreditFeature
from app.services.subscription.tier import has_subscription
from app.utils.auth import get_current_user, invalidate_user_session_cache
from app.utils.redis_client import get_redis

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/leads", tags=["leads"])


# ── Kitle Büyüklüğü ──────────────────────────────────────────────────────────


@router.get("/audience-size")
async def audience_size(
    title: str = Query(..., min_length=2, max_length=200),
    category: str = Query(default=""),
    subcategory: str = Query(default=""),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Bu başlık/kategori ile eşleşen ve son 7 gün içinde aktif olan,
    FCM token'ı bulunan gerçek kullanıcı sayısını döndürür.
    send-blast ile aynı mantık kullanılır — tahmin yoktur.
    """
    listing_q = select(Listing.id).where(
        Listing.status != ListingStatus.DELETED,
        Listing.status == ListingStatus.ACTIVE,
    )
    if category:
        listing_q = listing_q.where(Listing.category == category)
    if subcategory:
        listing_q = listing_q.where(Listing.subcategory == subcategory)
    listing_q = listing_q.limit(500)

    result = await db.execute(listing_q)
    listing_ids: list[int] = [row[0] for row in result.fetchall()]

    if not listing_ids:
        return {"audience_size": 0, "estimated_cost": 0}

    # ClickHouse'dan gerçek user_id listesi (tahmin değil)
    ids_str = ", ".join(str(i) for i in listing_ids)
    target_user_ids: list[int] = []
    try:
        from app.database_clickhouse import get_clickhouse_client

        ch = await get_clickhouse_client()
        ch_result = await ch.query(f"""
            SELECT DISTINCT user_id
            FROM user_events
            WHERE item_type = 'listing'
              AND item_id IN ({ids_str})
              AND event_type IN ('view', 'dwell', 'bid_hesitation')
              AND timestamp >= now() - INTERVAL 30 DAY
              AND user_id IS NOT NULL
              AND user_id != {current_user.id}
            LIMIT 10001
        """)
        target_user_ids = [int(r[0]) for r in ch_result.result_rows if r[0]]
    except Exception as exc:
        logger.warning("[Leads] ClickHouse sorgusu başarısız: %s", exc)

    audience_capped = len(target_user_ids) > 10000
    target_user_ids = target_user_ids[:10000]

    # Redis cache — aynı satıcı+filtre kombinasyonu için 120 sn
    redis = await get_redis()
    ids_hash = hashlib.md5(",".join(str(i) for i in sorted(target_user_ids)).encode()).hexdigest()
    cache_key = f"leads:audience:{current_user.id}:{ids_hash}"
    cached = await redis.get(cache_key)
    if cached is not None:
        reachable = int(cached)
    elif target_user_ids:
        # NOT EXISTS — anti-join; NOT IN'e göre çok daha iyi plan
        token_count = await db.scalar(
            sql_text("""
            SELECT COUNT(*) FROM users u
            WHERE u.id = ANY(:ids)
              AND u.fcm_token IS NOT NULL AND u.fcm_token != ''
              AND NOT EXISTS (
                  SELECT 1 FROM follows f
                  WHERE f.follower_id = u.id AND f.followed_id = :me
              )
        """),
            {"ids": target_user_ids, "me": current_user.id},
        )
        reachable = int(token_count or 0)
        await redis.set(cache_key, reachable, ex=120)
    else:
        reachable = 0

    cap = credit_service.per_op_cap(CreditFeature.BLAST, current_user.user_type)
    limit = credit_service.free_limit(CreditFeature.BLAST, current_user.user_type)
    used = await credit_service.get_used(CreditFeature.BLAST, current_user.id, current_user.premium_since)
    credits_remaining = max(0, limit - used)

    actual_cap = min(reachable, cap)
    free_used = min(credits_remaining, actual_cap)
    paid_count = actual_cap - free_used
    estimated_cost = paid_count * credit_service.cost_teqlik(CreditFeature.BLAST)

    return {
        "audience_size": reachable,
        "non_follower_audience": reachable,
        "estimated_cost": estimated_cost,
        "audience_capped": audience_capped,
        "per_blast_cap": cap,
        "credits_remaining": credits_remaining,
        "teqlik_balance": current_user.teqlik_balance,
    }


# ── Blast Kredi Durumu ────────────────────────────────────────────────────────


@router.get("/blast-credits")
async def blast_credits(
    current_user: User = Depends(get_current_user),
):
    """Kullanıcının bu ayki blast kredi durumunu döndürür."""
    limit = credit_service.free_limit(CreditFeature.BLAST, current_user.user_type)
    cap = credit_service.per_op_cap(CreditFeature.BLAST, current_user.user_type)
    used = await credit_service.get_used(CreditFeature.BLAST, current_user.id, current_user.premium_since)
    renewal_date: str | None = None
    if current_user.premium_since:
        renewal_date = credit_service.next_billing_date(current_user.premium_since).isoformat()
    return {
        "used": used,
        "limit": limit,
        "remaining": max(0, limit - used),
        "cost_teqlik": credit_service.cost_teqlik(CreditFeature.BLAST),
        "user_type": current_user.user_type,
        "per_op_cap": cap,
        "per_blast_cap": cap,  # geriye dönük uyumluluk
        "teqlik_balance": current_user.teqlik_balance,
        "renewal_date": renewal_date,
        "sub_expires_at": current_user.sub_expires_at.isoformat() if current_user.sub_expires_at else None,
        "last_tier": current_user.last_tier,
        "monthly_stream_minutes_used": current_user.monthly_stream_minutes_used,
        "monthly_stream_reset_at": current_user.monthly_stream_reset_at.isoformat()
        if current_user.monthly_stream_reset_at
        else None,
        "stream_minutes_bonus": current_user.stream_minutes_bonus,
    }


# ── Push Blast Gönder ─────────────────────────────────────────────────────────


class BlastRequest(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    category: str = Field(default="")
    subcategory: str = Field(default="")
    listing_id: int | None = Field(default=None)
    stream_id: int | None = Field(default=None)
    estimated_cost: int | None = Field(default=None, ge=0)
    recipient_count: int | None = Field(default=None, ge=1)  # kullanıcının seçtiği alıcı sayısı


@router.post("/send-blast", status_code=202)
async def send_blast(
    body: BlastRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Hedef kitleye push bildirimi gönderir.

    Karma model: free_used kredi ücretsiz, kalan paid_count × 10 TEQlik.
    1. Kredi + per_blast_cap → actual alıcı sayısı belirlenir.
    2. ClickHouse → son 7 günde aktif user_id listesi (takipçiler hariç).
    3. PostgreSQL → FCM tokenları al.
    4. Firebase → toplu push gönder.
    """
    # ── ARQ pool erken kontrol: pool yoksa bakiye/cooldown dokunmadan hata dön ──
    from app.core.task_queue import get_pool

    pool = get_pool()
    if pool is None:
        from fastapi import HTTPException

        raise HTTPException(status_code=503, detail="WORKER_UNAVAILABLE")

    # ── 24 saatlik cooldown: aynı kullanıcı 24 saat içinde tekrar lead blast gönderemesin ──
    from datetime import datetime as _dt
    from datetime import timedelta as _td

    from app.models.mass_notification import MassNotificationCampaign as _MNC

    _last_lead_blast = await db.scalar(
        select(_MNC.id)
        .where(
            _MNC.user_id == current_user.id,
            _MNC.created_at >= _dt.utcnow() - _td(hours=24),
        )
        .order_by(_MNC.created_at.desc())
        .limit(1)
    )
    if _last_lead_blast is not None:
        raise CooldownException()

    cap = credit_service.per_op_cap(CreditFeature.BLAST, current_user.user_type)
    limit = credit_service.free_limit(CreditFeature.BLAST, current_user.user_type)
    used = await credit_service.get_used(CreditFeature.BLAST, current_user.id, current_user.premium_since)
    credits_remaining = max(0, limit - used)

    # İstenen maksimum kişi sayısı
    # estimated_cost is None → alan gönderilmemiş, tam cap kullan (eski caller'lar).
    # estimated_cost >= 0 → kullanıcının onayladığı fatura tavanı; bu kadarı geçme.
    desired = body.recipient_count if body.recipient_count else cap
    if body.estimated_cost is not None:
        max_paid_authorized = body.estimated_cost // credit_service.cost_teqlik(CreditFeature.BLAST)
        actual_count_max = min(desired, credits_remaining + max_paid_authorized, cap)
    else:
        actual_count_max = min(desired, cap)

    # ── Kategorideki listing ID'leri ─────────────────────────────────────────
    listing_q = select(Listing.id).where(
        Listing.status != ListingStatus.DELETED,
        Listing.status == ListingStatus.ACTIVE,
    )
    if body.category:
        listing_q = listing_q.where(Listing.category == body.category)
    if body.subcategory:
        listing_q = listing_q.where(Listing.subcategory == body.subcategory)
    listing_q = listing_q.limit(500)
    listing_result = await db.execute(listing_q)
    listing_ids = [r[0] for r in listing_result.fetchall()]

    if not listing_ids:
        return {"error": "NO_AUDIENCE_DATA"}

    # ── ClickHouse: aktif user_id listesi ────────────────────────────────────
    ids_str = ", ".join(str(i) for i in listing_ids)
    target_user_ids: list[int] = []
    try:
        from app.database_clickhouse import get_clickhouse_client

        ch = await get_clickhouse_client()
        ch_result = await ch.query(f"""
            SELECT DISTINCT user_id
            FROM user_events
            WHERE item_type = 'listing'
              AND item_id IN ({ids_str})
              AND event_type IN ('view', 'dwell', 'bid_hesitation')
              AND timestamp >= now() - INTERVAL 30 DAY
              AND user_id IS NOT NULL
              AND user_id != {current_user.id}
            LIMIT 10000
        """)
        target_user_ids = [int(r[0]) for r in ch_result.result_rows if r[0]]
    except Exception as exc:
        logger.warning("[Leads] ClickHouse user listesi alınamadı: %s", exc)

    if not target_user_ids:
        return {"error": "NO_RECIPIENTS"}

    # ── PostgreSQL: hedef kullanıcılar + FCM tokenlar ───────────────────────────
    # Opt-out eden PRO kullanıcılar: in-app bildirim alır, push almaz.
    recipient_result = await db.execute(
        sql_text("""
        SELECT id, fcm_token,
               (notification_prefs->>'receive_blast_notifications')::boolean AS receive_push
        FROM users
        WHERE id = ANY(:ids)
          AND id NOT IN (
              SELECT follower_id FROM follows WHERE followed_id = :me
          )
        LIMIT :cap
    """),
        {"ids": target_user_ids, "me": current_user.id, "cap": actual_count_max},
    )
    rows = recipient_result.fetchall()

    recipient_ids: list[int] = [r[0] for r in rows]
    # receive_push NULL (yeni kayıt, henüz pref set edilmemiş) → True kabul et
    fcm_tokens: list[str] = [r[1] for r in rows if r[1] and r[2] is not False]

    # GERÇEK (ACTUAL) ALICI SAYISI
    actual_count = len(recipient_ids)

    if actual_count == 0:
        return {"error": "NO_RECIPIENTS"}

    # ── Atomik check-and-consume (TOCTOU önleme) ──────────────────────────────
    # get_used yukarıda yalnızca kota tahmini için kullanıldı; asıl rezervasyon
    # burada Lua script ile tek adımda atomik yapılır.
    free_used = await credit_service.check_and_consume(
        CreditFeature.BLAST,
        current_user.id,
        current_user.premium_since,
        count=actual_count,
        user_type=current_user.user_type,
    )
    paid_count = actual_count - free_used
    teqlik_cost = paid_count * credit_service.cost_teqlik(CreditFeature.BLAST)

    # Atomik rezervasyon sonucu önceden onaylanan tutarı aşıyorsa alıcı listesini kırp
    if body.estimated_cost is not None and teqlik_cost > body.estimated_cost:
        max_paid = body.estimated_cost // credit_service.cost_teqlik(CreditFeature.BLAST)
        trimmed_total = free_used + max_paid
        rows = rows[:trimmed_total]
        recipient_ids = [r[0] for r in rows]
        fcm_tokens = [r[1] for r in rows if r[1] and r[2] is not False]
        actual_count = len(recipient_ids)
        paid_count = actual_count - free_used
        teqlik_cost = paid_count * credit_service.cost_teqlik(CreditFeature.BLAST)
        if actual_count == 0:
            return {"error": "NO_RECIPIENTS"}

    # ── TEQlik bakiye kontrolü ─────────────────────────────────────────────────
    if teqlik_cost > 0 and current_user.teqlik_balance < teqlik_cost:
        return {
            "error": f"Yetersiz TEQlik bakiyesi. Mevcut: {current_user.teqlik_balance} TEQlik, Gerekli: {teqlik_cost} TEQlik"
        }

    # ── Kampanya Kaydı Oluştur ────────────────────────────────────────────────
    from app.models.mass_notification import MassNotificationCampaign

    campaign = MassNotificationCampaign(
        user_id=current_user.id,
        listing_id=body.listing_id,
        stream_id=body.stream_id,
        target_count=actual_count,
        sent_count=0,  # Asıl gönderimde güncellenir
        click_count=0,
        spent_teqlik=teqlik_cost,
        spent_free_credits=free_used,
    )
    db.add(campaign)
    await db.flush()  # get campaign.id

    # ── TEQlik düş ──────────────────────────────────────────────────────────────
    if teqlik_cost > 0:
        deduct = await db.execute(
            sql_text(
                "UPDATE users SET teqlik_balance = teqlik_balance - :cost "
                "WHERE id = :uid AND teqlik_balance >= :cost RETURNING teqlik_balance"
            ),
            {"cost": teqlik_cost, "uid": current_user.id},
        )
        if deduct.fetchone() is None:
            raise InsufficientFundsException(code="INSUFFICIENT_FUNDS_BLAST")
        db.add(
            TeqlikTransaction(
                user_id=current_user.id,
                amount=-teqlik_cost,
                transaction_type="spend_blast",
                reference_id=body.listing_id,
                reference_type="listing",
            )
        )

    await db.commit()
    if teqlik_cost > 0:
        try:
            await invalidate_user_session_cache(current_user.id)
        except Exception:
            pass

    # check_and_consume ile atomik olarak tüketildi — increment gerekmez.

    # ── Bildirim metnini hesapla, ARQ'ya devret ───────────────────────────────
    from app.utils.i18n import _get_t

    lang = current_user.locale if current_user.locale else "tr"
    t = _get_t(lang)
    notif_title = "lead_blast"
    if body.subcategory:
        sub_label = t.get(f"cat_{body.subcategory}", body.subcategory.upper())
        notif_body = f"[{sub_label}] {body.title}"
    else:
        notif_body = body.title

    await pool.enqueue_job(
        "process_lead_blast_task",
        campaign_id=campaign.id,
        recipient_ids=recipient_ids,
        fcm_tokens=fcm_tokens,
        notif_title=notif_title,
        notif_body=notif_body,
        listing_id=body.listing_id,
        stream_id=body.stream_id,
    )

    return {
        "campaign_id": campaign.id,
        "status": "processing",
        "recipient_count": actual_count,
        # Geriye dönük uyumluluk: mobil + web istemcileri bu alanları okur
        "sent": actual_count,
        "spent": teqlik_cost,
        "sent_count": actual_count,
    }


# ── Retargeting ───────────────────────────────────────────────────────────────


@router.get("/retargeting-audience/{listing_id}")
async def retargeting_audience(
    listing_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    PRO: İlanı görüntüleyen ama satın almayan kullanıcı sayısını döner.
    ClickHouse feed_analytics + user_events tablosundan çekilir.
    """
    if not has_subscription(current_user.user_type):
        raise ForbiddenException(code="PRO_REQUIRED")

    listing = await db.scalar(select(Listing).where(Listing.id == listing_id, Listing.user_id == current_user.id))
    if not listing:
        raise NotFoundException()

    try:
        from app.database_clickhouse import get_clickhouse_client

        ch = await get_clickhouse_client()

        # ClickHouse: görüntüleyen eşsiz user_id listesi (son 30 gün)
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
            parameters={"lid": listing_id, "uid": current_user.id},
        )
        viewer_ids = [int(r[0]) for r in vid_result.result_rows]
        total_viewers = len(viewer_ids)

        # Kazanılan açık artırma sayısı (purchases çift sayımını önlemek için sadece auctions kullan)
        buyer_result = await db.scalar(
            sql_text("""
            SELECT COUNT(*) FROM auctions
            WHERE listing_id = :lid AND winner_username IS NOT NULL AND status = 'completed'
        """),
            {"lid": listing_id},
        )
        already_bought = int(buyer_result or 0)

        # Gerçek FCM token sayısını say — takipçiler hariç
        if viewer_ids:
            token_count = await db.scalar(
                sql_text("""
                SELECT COUNT(*) FROM users
                WHERE id = ANY(:ids)
                  AND fcm_token IS NOT NULL AND fcm_token != ''
                  AND id NOT IN (
                      SELECT follower_id FROM follows WHERE followed_id = :me
                  )
            """),
                {"ids": viewer_ids, "me": current_user.id},
            )
            reachable_with_token = int(token_count or 0)
        else:
            reachable_with_token = 0

        cap = credit_service.per_op_cap(CreditFeature.BLAST, current_user.user_type)
        used = await credit_service.get_used(CreditFeature.BLAST, current_user.id, current_user.premium_since)
        credits_remaining = max(0, credit_service.free_limit(CreditFeature.BLAST, current_user.user_type) - used)
        actual_cap = min(reachable_with_token, cap)
        free_used = min(credits_remaining, actual_cap)
        paid_count = actual_cap - free_used
        estimated_cost = paid_count * credit_service.cost_teqlik(CreditFeature.BLAST)

        return {
            "listing_id": listing_id,
            "listing_title": listing.title,
            "total_viewers_30d": total_viewers,
            "already_bought": already_bought,
            "reachable_audience": reachable_with_token,
            "non_follower_audience": reachable_with_token,
            "estimated_cost_teqlik": estimated_cost,
            "blast_credits_remaining": credits_remaining,
            "blast_credits_limit": credit_service.free_limit(CreditFeature.BLAST, current_user.user_type),
            "per_blast_cap": cap,
            "teqlik_balance": current_user.teqlik_balance,
        }

    except Exception as exc:
        logger.warning("[Retargeting] audience-size başarısız: %s", exc)
        return {
            "listing_id": listing_id,
            "listing_title": listing.title,
            "total_viewers_30d": 0,
            "already_bought": 0,
            "reachable_audience": 0,
            "non_follower_audience": 0,
            "estimated_cost_teqlik": 0,
            "blast_credits_remaining": 0,
            "blast_credits_limit": credit_service.free_limit(CreditFeature.BLAST, current_user.user_type),
            "per_blast_cap": credit_service.per_op_cap(CreditFeature.BLAST, current_user.user_type),
            "teqlik_balance": current_user.teqlik_balance,
        }


class RetargetingBlastBody(BaseModel):
    listing_id: int
    estimated_audience: int | None = Field(default=None, ge=0)
    estimated_cost: int | None = Field(default=None, ge=0)
    recipient_count: int | None = Field(default=None, ge=1)  # kullanıcının seçtiği alıcı sayısı


@router.post("/send-retargeting")
async def send_retargeting(
    body: RetargetingBlastBody,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    PRO: İlanı görüntüleyen ama satın almayan kullanıcılara kişiselleştirilmiş bildirim gönderir.
    1 TEQlik per kişi (blast kredi sayımına dahil edilmez — ayrı bir işlem).
    """
    if not has_subscription(current_user.user_type):
        raise ForbiddenException(code="PRO_REQUIRED")

    listing = await db.scalar(select(Listing).where(Listing.id == body.listing_id, Listing.user_id == current_user.id))
    if not listing:
        raise NotFoundException()

    # 24 saatlik cooldown: aynı ilan için 24 saat içinde tekrar retargeting gönderemesin
    _redis = await get_redis()
    _cooldown_key = f"retarget:cd:{current_user.id}:{body.listing_id}"
    if await _redis.exists(_cooldown_key):
        raise CooldownException()

    # Karma model: kredi ücretsiz, kalan × 10 TEQlik
    cap = credit_service.per_op_cap(CreditFeature.BLAST, current_user.user_type)
    used = await credit_service.get_used(CreditFeature.BLAST, current_user.id, current_user.premium_since)
    credits_remaining = max(0, credit_service.free_limit(CreditFeature.BLAST, current_user.user_type) - used)

    desired = body.recipient_count if body.recipient_count else cap
    if body.estimated_cost is not None:
        max_paid_authorized = body.estimated_cost // credit_service.cost_teqlik(CreditFeature.BLAST)
        actual_count = min(desired, credits_remaining + max_paid_authorized, cap)
    else:
        actual_count = min(desired, cap)
    free_used = min(credits_remaining, actual_count)
    paid_count = actual_count - free_used
    teqlik_cost = paid_count * credit_service.cost_teqlik(CreditFeature.BLAST)

    if teqlik_cost > 0 and current_user.teqlik_balance < teqlik_cost:
        raise InsufficientFundsException()

    # ClickHouse'dan viewer user_id'lerini çek
    viewer_ids: list[int] = []
    try:
        from app.database_clickhouse import get_clickhouse_client

        ch = await get_clickhouse_client()
        result = await ch.query(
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
            parameters={"lid": body.listing_id, "uid": current_user.id},
        )
        viewer_ids = [int(r[0]) for r in result.result_rows]
    except Exception as exc:
        logger.warning("[Retargeting] ClickHouse viewer query başarısız: %s", exc)

    if not viewer_ids:
        return {"sent": 0, "spent": 0, "code": "NO_AUDIENCE_DATA"}

    # FCM token'ları PostgreSQL'den çek — takipçiler hariç, actual_count ile sınırlı
    token_rows = (
        await db.execute(
            sql_text("""
        SELECT fcm_token FROM users
        WHERE id = ANY(:ids)
          AND fcm_token IS NOT NULL AND fcm_token != ''
          AND id NOT IN (
              SELECT follower_id FROM follows WHERE followed_id = :me
          )
        LIMIT :cap
    """),
            {"ids": viewer_ids, "me": current_user.id, "cap": actual_count},
        )
    ).fetchall()
    fcm_tokens = [r[0] for r in token_rows]

    if not fcm_tokens:
        return {"sent": 0, "spent": 0, "code": "NO_RECIPIENTS"}

    listing_url = f"/listing/{body.listing_id}"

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
                extra_data={"listing_id": str(body.listing_id), "url": listing_url},
            )
        except InvalidFCMTokenError:
            pass
        except Exception as exc:
            logger.warning("[Retargeting] Push başarısız: %s", exc)

    # ── Atomik bakiye düşümü — push göndermeden önce ────────────────────────────
    if teqlik_cost > 0:
        deduct = await db.execute(
            sql_text(
                "UPDATE users SET teqlik_balance = teqlik_balance - :cost "
                "WHERE id = :uid AND teqlik_balance >= :cost RETURNING teqlik_balance"
            ),
            {"cost": teqlik_cost, "uid": current_user.id},
        )
        if deduct.fetchone() is None:
            raise InsufficientFundsException(code="INSUFFICIENT_FUNDS_RETARGET")
        db.add(
            TeqlikTransaction(
                user_id=current_user.id,
                amount=-teqlik_cost,
                transaction_type="spend_retargeting",
                reference_id=body.listing_id,
                reference_type="listing",
            )
        )
        await db.commit()
        try:
            await invalidate_user_session_cache(current_user.id)
        except Exception:
            pass

    # Cooldown key'i yaz (bakiye başarıyla düşüldükten sonra)
    await _redis.setex(_cooldown_key, 86400, "1")

    # ── Push bildirimleri — bakiye güvence altında ────────────────────────────
    sent = 0
    for i in range(0, len(fcm_tokens), 50):
        chunk = fcm_tokens[i : i + 50]
        await asyncio.gather(*[_send_one(t) for t in chunk])
        sent += len(chunk)

    if free_used > 0:
        await credit_service.increment(
            CreditFeature.BLAST, current_user.id, current_user.premium_since, count=free_used
        )

    logger.info(
        "[Retargeting] Gönderildi | seller=%d | sent=%d | free=%d | paid=%d | cost=%d TEQlik",
        current_user.id,
        sent,
        free_used,
        paid_count,
        teqlik_cost,
    )

    return {
        "sent": sent,
        "spent": teqlik_cost,
    }


# ── Mass Notification Report & Click Tracking ──────────────────────────────────


@router.get("/mass-notification-report")
async def get_mass_notification_report(
    listing_id: int | None = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from sqlalchemy import func, select

    from app.models.listing import Listing
    from app.models.mass_notification import MassNotificationCampaign

    base = [MassNotificationCampaign.user_id == current_user.id]
    if listing_id:
        base.append(MassNotificationCampaign.listing_id == listing_id)

    agg = select(
        func.sum(MassNotificationCampaign.target_count).label("total_target"),
        func.sum(MassNotificationCampaign.sent_count).label("total_sent"),
        func.sum(MassNotificationCampaign.click_count).label("total_clicks"),
        func.sum(MassNotificationCampaign.spent_teqlik).label("total_spent_teqlik"),
        func.sum(MassNotificationCampaign.spent_free_credits).label("total_free_credits"),
    ).where(*base)

    row = (await db.execute(agg)).fetchone()

    response: dict = {
        "total_target": int(row.total_target or 0),
        "total_sent": int(row.total_sent or 0),
        "total_clicks": int(row.total_clicks or 0),
        "total_spent_teqlik": int(row.total_spent_teqlik or 0),
        "total_free_credits": int(row.total_free_credits or 0),
    }

    if listing_id:
        camp_q = (
            select(
                MassNotificationCampaign.id,
                MassNotificationCampaign.target_count,
                MassNotificationCampaign.sent_count,
                MassNotificationCampaign.click_count,
                MassNotificationCampaign.spent_teqlik,
                MassNotificationCampaign.spent_free_credits,
                MassNotificationCampaign.created_at,
            )
            .where(*base)
            .order_by(MassNotificationCampaign.created_at.desc())
            .limit(30)
        )
        camps = (await db.execute(camp_q)).fetchall()
        response["campaigns"] = [
            {
                "id": r.id,
                "target_count": r.target_count,
                "sent_count": r.sent_count,
                "click_count": r.click_count,
                "spent_teqlik": r.spent_teqlik,
                "spent_free_credits": r.spent_free_credits,
                "sent_at": r.created_at.isoformat(),
            }
            for r in camps
        ]
        title_r = await db.execute(select(Listing.title).where(Listing.id == listing_id))
        response["listing_title"] = title_r.scalar()

    return response


@router.post("/campaign/{campaign_id}/click", status_code=204)
async def track_campaign_click(
    campaign_id: int,
    db: AsyncSession = Depends(get_db),
    # Optional auth if we track anon clicks
):
    from sqlalchemy import update

    from app.models.mass_notification import MassNotificationCampaign

    await db.execute(
        update(MassNotificationCampaign)
        .where(MassNotificationCampaign.id == campaign_id)
        .values(click_count=MassNotificationCampaign.click_count + 1)
    )
    await db.commit()
