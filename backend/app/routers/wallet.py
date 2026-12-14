import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from pydantic import BaseModel, Field

from app.core.rate_limit import get_user_id_or_ip, limiter
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundException
from app.core.uow import SqlAlchemyUnitOfWork
from app.database import get_db, get_uow
from app.models.gift_event import GiftEvent
from app.models.listing import Listing
from app.models.stream import LiveStream
from app.models.teqlik_transaction import TeqlikTransaction
from app.models.user import User
from app.use_cases.chat.chat_utils import publish_chat
from app.utils.auth import get_current_user, invalidate_user_session_cache
from app.utils.redis_client import get_redis

logger = logging.getLogger("teqlif")
router = APIRouter(prefix="/api/wallet", tags=["wallet"])


# ── IAP satın alma ─────────────────────────────────────────────────────────────


class PurchaseVerifyRequest(BaseModel):
    platform: str = Field(..., pattern="^(apple|google|web)$")
    payload: str
    product_id: str


@router.post("/purchase/verify")
async def verify_purchase(
    body: PurchaseVerifyRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.use_cases.wallet.commands.verify_purchase_command import VerifyPurchaseCommand

    result = await VerifyPurchaseCommand(db).execute(
        user_id=current_user.id,
        platform=body.platform,
        payload=body.payload,
        product_id=body.product_id,
    )
    await db.commit()
    await invalidate_user_session_cache(current_user.id)
    return result


# ── App Store Server Notifications ────────────────────────────────────────────


class StoreNotificationRequest(BaseModel):
    signedPayload: str = Field(..., max_length=65536)


@router.post("/store-notifications/{platform}", status_code=200)
@limiter.limit("60/minute", key_func=get_user_id_or_ip)
async def store_notifications(
    request: Request,
    body: StoreNotificationRequest,
    platform: str = Path(..., pattern="^(apple|google|web)$"),
):
    # Temel JWS format kontrolü — 3 nokta ile ayrılmış segment (header.payload.signature)
    if body.signedPayload.count(".") < 2:
        return {"ok": True}

    from app.use_cases.wallet.commands.handle_store_notification_command import HandleStoreNotificationCommand

    await HandleStoreNotificationCommand().execute(
        platform=platform,
        signed_payload=body.signedPayload,
    )
    return {"ok": True}


_TYPE_LABELS = {
    "airdrop": "Hoş geldin hediyesi",
    "spend_lead_gen": "Sıcak Talep bildirimi",
    "spend_ad_campaign": "İlan sponsorluğu",
    "spend_ai": "Yapay Zeka fiyatlama",
    "web_topup": "Web yükleme",
    "send_gift": "Canlı hediye gönderildi",
    "receive_gift": "Canlı hediye alındı",
    "referral_bonus": "Davet ödülü",
    "welcome_bonus": "Davet kodu bonusu",
    "spend_retargeting": "Retargeting bildirimi",
    "spend_boost": "Öne çıkarma",
    "spend_boost_paid": "Öne çıkarma (ücretli)",
    "spend_reactivation": "Yeniden yayına alma",
    "convert_to_teqlik": "Kazanç teqlik'e dönüştürüldü",
    "bonus_mint": "Dönüşüm bonusu",
    "pro_subscription_biannual": "6 Aylık PRO Aboneliği",
    "spend_stream_minutes": "Yayın dakikası dönüştürüldü",
}


@router.get("/conversion-rates")
async def get_conversion_rates(
    current_user: User = Depends(get_current_user),
    redis=Depends(get_redis),
):
    """Teqlik maliyet listesi — tier.py'den okunur, 1 saat Redis cache."""
    _CACHE_KEY = "wallet:conversion_rates"
    cached = await redis.get(_CACHE_KEY)
    if cached:
        import json as _json

        return _json.loads(cached)
    from app.use_cases.wallet.queries.get_conversion_rates_query import GetConversionRatesQuery

    result = GetConversionRatesQuery().execute()
    import json as _json

    await redis.set(_CACHE_KEY, _json.dumps(result), ex=3600)
    return result


class ConvertStreamMinutesRequest(BaseModel):
    minutes: int = Field(gt=0, le=10000)


@router.post("/stream-minutes/convert")
async def convert_stream_minutes(
    body: ConvertStreamMinutesRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis=Depends(get_redis),
):
    """Teqlik bakiyesini bonus yayın dakikasına dönüştürür.

    Atomik: FOR UPDATE ile row lock. Bonus dakikalar aylık reset'e dahil değil.
    """
    from app.use_cases.wallet.commands.convert_stream_minutes_command import ConvertStreamMinutesCommand

    result = await ConvertStreamMinutesCommand(db).execute(
        user_id=current_user.id,
        minutes=body.minutes,
    )
    await db.commit()

    # Wallet summary cache temizle — taze bakiye gösterilsin
    await redis.delete(f"wallet:{current_user.id}:summary")
    await invalidate_user_session_cache(current_user.id)

    return {
        "ok": True,
        "spent_teqlik": result.spent_teqlik,
        "added_minutes": result.added_minutes,
        "new_balance": result.new_balance,
        "new_bonus_minutes": result.new_bonus_minutes,
    }


@router.get("/summary")
async def wallet_summary(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.use_cases.wallet.queries.get_wallet_summary_query import GetWalletSummaryQuery

    result = await GetWalletSummaryQuery(db).execute(current_user.id)
    # Efektif tier auth katmanından gelir (§56): current_user.user_type, get_current_user
    # dependency'si içinde _effective_user_type() ile hesaplanmıştır. Query bu hesaplamayı
    # tekrarlamaz; sorumluluklar ayrıktır.
    result["user_type"] = current_user.user_type
    return result


# ── Subscription Reconciliation (Apple pull) ───────────────────────────────────


@router.post("/subscription/sync")
async def sync_subscription(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis=Depends(get_redis),
):
    """Apple Server API üzerinden subscription durumunu senkronize eder.

    Rate limit: kullanıcı başına 5 dakikada 1 istek.
    PRO olmayan kullanıcılar için hızlıca {"changed": false} döner.
    store_subscription_id yoksa {"needs_restore": true} döner.
    """
    from app.use_cases.wallet.commands.reconcile_subscription_command import ReconcileSubscriptionCommand

    _RATE_KEY = f"sub_sync:{current_user.id}"
    _RATE_TTL = 300  # 5 dakika

    if await redis.get(_RATE_KEY):
        # Rate limit — cached response gönder (Apple API çağrısı yok)
        return {"changed": False, "rate_limited": True}

    result = await ReconcileSubscriptionCommand(db).execute(current_user.id)

    if result.get("changed"):
        await db.commit()
        await invalidate_user_session_cache(current_user.id)

    # Başarılı sorguyu rate-limit et (sync_unavailable değilse)
    if not result.get("sync_unavailable") and not result.get("error"):
        await redis.set(_RATE_KEY, "1", ex=_RATE_TTL)

    return result


class TopupRequest(BaseModel):
    amount: int = Field(gt=0, le=10000)


class TransferRequest(BaseModel):
    recipient_id: int
    amount: int = Field(gt=0, le=10000)


class GiftRequest(BaseModel):
    stream_id: int
    receiver_username: str
    gift_name: str
    cost: int = Field(gt=0, le=1000)


def _txn_dict(t: TeqlikTransaction) -> dict:
    return {
        "id": t.id,
        "amount": t.amount,
        "transaction_type": t.transaction_type,
        "label": _TYPE_LABELS.get(t.transaction_type, t.transaction_type),
        "created_at": t.created_at.isoformat(),
        "reference_id": t.reference_id,
        "reference_type": t.reference_type,
        "try_amount": float(t.try_amount) if t.try_amount is not None else None,
    }


@router.post("/topup-manual", status_code=503)
async def topup_manual(
    body: TopupRequest,
    current_user: User = Depends(get_current_user),
):
    raise HTTPException(
        status_code=503,
        detail="PAYMENT_NOT_AVAILABLE",
    )


@router.get("/balance")
async def get_balance(
    limit: int = 5,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    limit = max(1, min(limit, 100))
    result = await db.execute(
        select(TeqlikTransaction)
        .where(TeqlikTransaction.user_id == current_user.id)
        .order_by(desc(TeqlikTransaction.created_at))
        .limit(limit)
    )
    txns = result.scalars().all()
    fresh_balance = await db.scalar(select(User.teqlik_balance).where(User.id == current_user.id))
    return {
        "balance": fresh_balance if fresh_balance is not None else 0,
        "transactions": [_txn_dict(t) for t in txns],
    }


@router.post("/transfer")
async def transfer_teqlik(
    data: TransferRequest,
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
    current_user: User = Depends(get_current_user),
):
    from app.use_cases.wallet.commands.transfer_teqlik import TransferTeqlikCommand

    result = await TransferTeqlikCommand(uow).execute(
        sender_id=current_user.id, receiver_id=data.recipient_id, amount=data.amount
    )
    await invalidate_user_session_cache(current_user.id)
    await invalidate_user_session_cache(data.recipient_id)
    return result


@router.get("/transaction/{txn_id}")
async def get_transaction_detail(
    txn_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    txn = await db.scalar(
        select(TeqlikTransaction).where(
            TeqlikTransaction.id == txn_id,
            TeqlikTransaction.user_id == current_user.id,
        )
    )
    if txn is None:
        raise NotFoundException()

    detail = _txn_dict(txn)

    if txn.reference_type == "listing" and txn.reference_id:
        listing = await db.scalar(select(Listing).where(Listing.id == txn.reference_id))
        if listing:
            owner = await db.scalar(select(User).where(User.id == listing.user_id))
            detail["listing"] = {
                "id": listing.id,
                "title": listing.title,
                "category": listing.category,
                "price": listing.price,
                "image_url": listing.image_url,
                "status": listing.status.value if hasattr(listing.status, "value") else str(listing.status),
                "owner_id": listing.user_id,
                "owner_username": owner.username if owner else None,
                "owner_avatar": owner.profile_image_thumb_url if owner else None,
            }

    elif txn.reference_type == "stream" and txn.reference_id:
        stream = await db.scalar(select(LiveStream).where(LiveStream.id == txn.reference_id))
        if stream:
            host = await db.scalar(select(User).where(User.id == stream.host_id))
            detail["stream"] = {
                "id": stream.id,
                "title": stream.title,
                "host_id": stream.host_id,
                "host_username": host.username if host else None,
                "host_avatar": host.profile_image_thumb_url if host else None,
            }

    elif txn.reference_type == "gift_event" and txn.reference_id:
        gift_ev = await db.scalar(select(GiftEvent).where(GiftEvent.id == txn.reference_id))
        if gift_ev:
            sender = await db.scalar(select(User).where(User.id == gift_ev.sender_id))
            receiver = await db.scalar(select(User).where(User.id == gift_ev.receiver_id))
            stream = await db.scalar(select(LiveStream).where(LiveStream.id == gift_ev.stream_id))
            detail["gift_event"] = {
                "id": gift_ev.id,
                "gift_name": gift_ev.gift_name,
                "cost_teqlik": gift_ev.cost_teqlik,
                "host_share": gift_ev.host_share,
                "sent_at": gift_ev.sent_at.isoformat(),
                "sender": {
                    "id": gift_ev.sender_id,
                    "username": sender.username if sender else None,
                    "avatar": sender.profile_image_thumb_url if sender else None,
                },
                "receiver": {
                    "id": gift_ev.receiver_id,
                    "username": receiver.username if receiver else None,
                    "avatar": receiver.profile_image_thumb_url if receiver else None,
                },
                "stream": {
                    "id": gift_ev.stream_id,
                    "title": stream.title if stream else None,
                },
            }

    return detail


@router.post("/send-gift")
async def send_gift(
    body: GiftRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.use_cases.wallet.commands.send_gift_command import SendGiftCommand

    cmd = SendGiftCommand(db)
    result = await cmd.execute(
        sender_id=current_user.id,
        receiver_username=body.receiver_username,
        gift_name=body.gift_name,
        stream_id=body.stream_id,
    )

    # commit — transaction serbest bırakılır, ardından domain events
    await db.commit()

    # Post-commit domain events: commit SONRASI, transaction DIŞINDA
    try:
        await publish_chat(
            body.stream_id,
            {
                "type": "gift",
                "sender": current_user.username,
                "gift_name": body.gift_name,
                "cost": result["cost"],
                "gift_event_id": result["gift_event_id"],
            },
        )
    except Exception as _ws_exc:
        logger.warning("[WALLET] WebSocket yayını başarısız | stream_id=%s | %s", body.stream_id, _ws_exc)

    try:
        from app.core.logger import fire_and_forget
        from app.services.notification_service import push_notification

        _gift_arb_key = "giftName" + "".join(p.title() for p in body.gift_name.split("_"))
        fire_and_forget(
            push_notification(
                result["receiver_id"],
                {
                    "type": "gift_received",
                    "sender_username": current_user.username,
                    "gift_name": body.gift_name,
                    "earned_teqlik": result["earned_teqlik"],
                    "i18n": {
                        "title_key": "notifGiftReceivedTitle",
                        "body_key": "notifGiftReceivedBody",
                        "body_params": {
                            "sender": current_user.username,
                            "gift_name": _gift_arb_key,
                            "teqlik": str(result["earned_teqlik"]),
                        },
                    },
                },
                pref_key="gift_received",
            )
        )
    except Exception as _push_exc:
        logger.warning("[WALLET] Push notification başarısız | %s", _push_exc)

    # Redis gift log (son 200 hediye, 24s TTL)
    try:
        redis = await get_redis()
        key = f"gift:log:{body.stream_id}"
        log_payload = json.dumps(
            {
                "gift_event_id": result["gift_event_id"],
                "gift_name": body.gift_name,
                "cost_teqlik": result["cost"],
                "host_share": result["earned_teqlik"],
                "sender": current_user.username,
            }
        )
        await redis.lpush(key, log_payload)
        await redis.ltrim(key, 0, 199)
        await redis.expire(key, 86400)
    except Exception as _redis_exc:
        logger.warning("[WALLET] Gift log Redis yazılamadı | stream_id=%s | %s", body.stream_id, _redis_exc)

    await invalidate_user_session_cache(current_user.id)
    return {"ok": True, "new_balance": result["sender_balance_after"]}
