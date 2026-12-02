from app.core.uow import AbstractUnitOfWork
from app.use_cases.auctions.auction_utils import _require_host, auction_key, broadcast_to_stream_viewers, fmt_price
from app.use_cases.auctions.queries.auction_queries import GetAuctionStateQuery

"""
Açık artırma servisi — iş mantığını router'dan ayırır.

AuctionService sınıfı tüm DB işlemlerini, Redis/Lua atomik güncellemelerini,
WebSocket yayınlarını ve bildirim gönderimlerini yönetir. Router katmanı
sadece HTTP/WS bağlantısını alır, AuctionService'i instantiate eder ve
sonucu döner.

Dependency Injection:
    db: AsyncSession — constructor üzerinden alınır (FastAPI Depends ile inject edilir)

Hata Yönetimi:
    DB hataları  → logger.error + capture_exception → DatabaseException (500)
    İş kuralları → BadRequestException (400) / ForbiddenException (403) / NotFoundException (404)
"""
import asyncio
import json
import uuid
from datetime import UTC, datetime, timezone
from typing import Dict, Optional, Set

from fastapi import WebSocket
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import ws_types as WS
from app.core.exceptions import (
    BadRequestException,
    DatabaseException,
    ForbiddenException,
    NotFoundException,
)
from app.core.logger import capture_exception, fire_and_forget, get_logger
from app.core.saga import Saga, SagaError
from app.core.ws_manager import ws_manager
from app.models.auction import Auction
from app.models.bid import Bid
from app.models.enums import ListingStatus
from app.models.listing import Listing
from app.models.message import DirectMessage
from app.models.purchase import Purchase
from app.models.stream import LiveStream
from app.models.user import User
from app.repositories.auction_redis_repo import AuctionRedisRepository
from app.schemas.auction import AuctionStart, BidIn
from app.services.bid_validation_service import BidValidationService
from app.services.fraud_detection_service import FraudDetectionService, _log_fraud_attempt
from app.services.moderation_service import mute_key
from app.services.notification_service import push_notification
from app.utils.redis_client import get_redis

_DM_CHANNEL = "dm_broadcast"

logger = get_logger(__name__)

_PUBSUB_CHANNEL = "auction_broadcast"


# ── Fiyat formatlama yardımcısı ──────────────────────────────────────────────
def fmt_price(v: float) -> str:
    s = str(int(v))
    r, i = "", 0
    for ch in reversed(s):
        if i and i % 3 == 0:
            r = "." + r
        r = ch + r
        i += 1
    return f"₺{r}"


# ── Redis key ────────────────────────────────────────────────────────────────
def auction_key(stream_id: int) -> str:
    return f"auction:{stream_id}"


# ── WebSocket bağlantı yöneticisi (her worker'a özel) ───────────────────────


async def get_bids(stream_id: int, db: AsyncSession, limit: int = 50) -> list:
    """Bir stream'in son [limit] teklifini DB'den döner (en yeniden eskiye)."""
    result = await db.execute(
        select(Bid).where(Bid.stream_id == stream_id).order_by(Bid.created_at.desc()).limit(limit)
    )
    return result.scalars().all()

    listing_id_raw = data.get("listing_id")
    bin_raw = data.get("buy_it_now_price")
    result = {
        "status": data.get("status", "idle"),
        "item_name": data.get("item_name"),
        "start_price": float(data["start_price"]) if data.get("start_price") else None,
        "buy_it_now_price": float(bin_raw) if bin_raw else None,
        "current_bid": float(data["current_bid"]) if data.get("current_bid") else None,
        "current_bidder": data.get("current_bidder_name") or None,
        "bid_count": int(data.get("bid_count", 0)),
        "listing_id": int(listing_id_raw) if listing_id_raw else None,
    }
    if data.get("status") == "buy_it_now_pending":
        result["bin_buyer_username"] = data.get("bin_buyer_username") or None
    return result


# ── Servis sınıfı ────────────────────────────────────────────────────────────
class AuctionCommands:
    """
    Tüm açık artırma iş mantığını barındıran servis sınıfı.

    Kullanım:
        service = AuctionService(db)
        state = await service.start(stream_id, data, current_user)
    """

    def __init__(self, uow):
        self.uow = uow
        self.redis_repo = AuctionRedisRepository()

    # ── Yardımcı: stream & host doğrulama ───────────────────────────────────
    async def _require_host(self, stream_id: int, user: User) -> LiveStream:

        result = await self.uow.session.execute(select(LiveStream).where(LiveStream.id == stream_id))
        stream = result.scalar_one_or_none()
        if not stream:
            raise NotFoundException(code="STREAM_NOT_FOUND")
        if stream.host_id != user.id:
            # Moderatör de bu işlemi yapabilir
            is_mod = await self.redis_repo.is_user_mod(stream_id, user.id)
            if not is_mod:
                raise ForbiddenException(code="HOST_OR_MOD_REQUIRED")
        if not stream.is_live:
            raise BadRequestException(code="LISTING_NOT_ACTIVE")
        return stream

    # ── Redis state recovery ─────────────────────────────────────────────────
    async def _rebuild_auction_state_from_db(self, stream_id: int) -> dict[str, str] | None:
        """Redis state kaybolduğunda DB'deki bid kayıtlarından auction state'ini yeniden oluşturur."""
        stream = (
            await self.uow.session.execute(select(LiveStream).where(LiveStream.id == stream_id))
        ).scalar_one_or_none()
        if not stream or not stream.is_live:
            return None

        last_auction = (
            await self.uow.session.execute(
                select(Auction)
                .where(Auction.stream_id == stream_id, Auction.status == "completed")
                .order_by(Auction.ended_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

        bid_filter = [Bid.stream_id == stream_id]
        if last_auction and last_auction.ended_at:
            bid_filter.append(Bid.created_at > last_auction.ended_at)

        bid_count = (
            await self.uow.session.execute(select(func.count()).select_from(Bid).where(*bid_filter))
        ).scalar() or 0

        top_bid = None
        if bid_count > 0:
            top_bid = (
                await self.uow.session.execute(select(Bid).where(*bid_filter).order_by(Bid.amount.desc()).limit(1))
            ).scalar_one_or_none()

        logger.warning(
            "[AÇIK ARTIRMA] Redis state yok — DB'den yeniden oluşturuldu | stream_id=%s bid_count=%s",
            stream_id,
            bid_count,
        )
        return {
            "status": "active",
            "item_name": "",
            "start_price": str(float(top_bid.amount)) if top_bid else "0",
            "buy_it_now_price": "",
            "current_bid": str(float(top_bid.amount)) if top_bid else "0",
            "current_bidder_id": str(top_bid.bidder_id) if top_bid else "",
            "current_bidder_name": top_bid.bidder_username if top_bid else "",
            "bid_count": str(bid_count),
            "host_ip": "",
            "listing_id": "",
        }

    # ── Durum ────────────────────────────────────────────────────────────────

    # ── Başlat ───────────────────────────────────────────────────────────────
    async def start(self, stream_id: int, data: AuctionStart, user: User, host_ip: str | None = None) -> dict:
        from app.use_cases.auctions.queries.auction_queries import GetAuctionStateQuery

        await self._require_host(stream_id, user)
        existing_status = await self.redis_repo.get_status(stream_id)
        if existing_status == "active":
            raise BadRequestException(code="AUCTION_ALREADY_ACTIVE")

        listing_id_val = data.listing_id
        start_price = float(data.start_price)
        if listing_id_val:
            listing = await self.uow.session.scalar(
                select(Listing).where(Listing.id == listing_id_val, Listing.status != ListingStatus.DELETED)
            )
            if not listing:
                raise NotFoundException(code="LISTING_NOT_FOUND")
            item_name = listing.title
        else:
            item_name = data.item_name
            listing_id_val = None

        bin_price = float(data.buy_it_now_price) if data.buy_it_now_price else None
        await self.redis_repo.set_state(
            stream_id,
            {
                "status": "active",
                "item_name": item_name or "",
                "start_price": start_price or 0,
                "buy_it_now_price": bin_price or "",
                "current_bid": start_price or 0,
                "current_bidder_name": "",
                "bid_count": 0,
                "host_ip": host_ip or "",
                "listing_id": listing_id_val or "",
            },
        )

        state = await GetAuctionStateQuery().execute(stream_id)
        await broadcast_to_stream_viewers(stream_id, {"type": WS.AUCTION_STATE, **state})
        logger.info(
            "[AÇIK ARTIRMA] BAŞLADI | stream_id=%s item=%r start_price=%s | ws_hedef=%s",
            stream_id,
            data.item_name,
            data.start_price,
            ws_manager.subscriber_count(f"auction:{stream_id}"),
        )
        return state

    # ── Duraklat ─────────────────────────────────────────────────────────────
    async def pause(self, stream_id: int, user: User) -> dict:
        from app.use_cases.auctions.queries.auction_queries import GetAuctionStateQuery

        await self._require_host(stream_id, user)
        if await self.redis_repo.get_status(stream_id) != "active":
            raise BadRequestException(code="AUCTION_NOT_ACTIVE")
        await self.redis_repo.set_status(stream_id, "paused")
        state = await GetAuctionStateQuery().execute(stream_id)
        await broadcast_to_stream_viewers(stream_id, {"type": WS.AUCTION_STATE, **state})
        logger.info(
            "[AÇIK ARTIRMA] DURAKLATILDI | stream_id=%s | ws_hedef=%s",
            stream_id,
            ws_manager.subscriber_count(f"auction:{stream_id}"),
        )
        from app.database_clickhouse import track_user_event

        fire_and_forget(
            track_user_event(
                event_type="auction_paused",
                item_id=stream_id,
                item_type="stream",
                user_id=user.id,
                price_point=0.0,
            )
        )
        return state

    # ── Devam Ettir ──────────────────────────────────────────────────────────
    async def resume(self, stream_id: int, user: User) -> dict:
        from app.use_cases.auctions.queries.auction_queries import GetAuctionStateQuery

        await self._require_host(stream_id, user)
        if await self.redis_repo.get_status(stream_id) != "paused":
            raise BadRequestException(code="AUCTION_NOT_PAUSED")
        await self.redis_repo.set_status(stream_id, "active")
        state = await GetAuctionStateQuery().execute(stream_id)
        await broadcast_to_stream_viewers(stream_id, {"type": WS.AUCTION_STATE, **state})
        logger.info(
            "[AÇIK ARTIRMA] DEVAM ETTİ | stream_id=%s | ws_hedef=%s",
            stream_id,
            ws_manager.subscriber_count(f"auction:{stream_id}"),
        )
        from app.database_clickhouse import track_user_event

        fire_and_forget(
            track_user_event(
                event_type="auction_resumed",
                item_id=stream_id,
                item_type="stream",
                user_id=user.id,
                price_point=0.0,
            )
        )
        return state

    async def end_auction(
        self, stream_id: int, user: User, proof_image_url: str | None = None, system_end: bool = False
    ):
        data = await self.redis_repo.get_state(stream_id)

        if not data:
            data = await self._rebuild_auction_state_from_db(stream_id)
            if not data:
                if system_end:
                    return
                raise BadRequestException(code="AUCTION_NOT_ACTIVE")
            await self.redis_repo.set_state(stream_id, data)

        winner_id_str = data.get("current_bidder_id", "")
        final_price = float(data["current_bid"]) if data.get("current_bid") else float(data.get("start_price", 0))
        lid_str = data.get("listing_id", "")

        bid_count = int(data.get("bid_count", 0))

        if bid_count > 0:
            auction = Auction(
                stream_id=stream_id,
                listing_id=int(lid_str) if lid_str else None,
                item_name=data.get("item_name", ""),
                start_price=float(data.get("start_price", 0)),
                final_price=final_price if data.get("current_bidder_id") else None,
                winner_id=int(winner_id_str) if winner_id_str else None,
                winner_username=data.get("current_bidder_name") or None,
                bid_count=bid_count,
                status="completed",
                ended_at=datetime.now(UTC),
                proof_image_url=proof_image_url,
            )
            self.uow.session.add(auction)

            if lid_str and data.get("current_bidder_id"):
                from sqlalchemy import update

                from app.models.listing import Listing

                await self.uow.session.execute(
                    update(Listing)
                    .where(Listing.id == int(lid_str))
                    .values(last_sold_price=final_price, last_start_price=float(data.get("start_price", 0)))
                )
            try:
                await self.uow.session.commit()
            except Exception as exc:
                await self.uow.session.rollback()
                logger.error(
                    "[AÇIK ARTIRMA] end DB commit HATASI | stream_id=%s | %s",
                    stream_id,
                    exc,
                    exc_info=True,
                )
                capture_exception(exc)
                raise DatabaseException(code="AUCTION_RESULT_FAILED")

        # Kazananlar listesini Redis'ten al, ardından key'leri temizle
        _raw_bidders = await self.redis_repo.delete_auction(stream_id)
        _bidder_ids = [int(x) for x in _raw_bidders] if _raw_bidders else []

        if bid_count > 0:
            from app.database_clickhouse import track_user_event

            _host_id = user.id if user else None
            _track_lid = int(lid_str) if lid_str else stream_id
            _track_type = "listing" if lid_str else "stream"
            fire_and_forget(
                track_user_event(
                    event_type="auction_ended",
                    item_id=_track_lid,
                    item_type=_track_type,
                    user_id=_host_id,
                    price_point=final_price if data.get("current_bidder_id") else None,
                )
            )

        state = {
            "status": "ended",
            "winner_accepted": False,  # bitir/kes — kazanan onaylanmadı
            "item_name": data.get("item_name"),
            "bid_count": bid_count,
            "current_bid": final_price if data.get("current_bidder_id") else None,
            "current_bidder": data.get("current_bidder_name") or None,
            "start_price": float(data.get("start_price", 0)),
        }
        await broadcast_to_stream_viewers(stream_id, {"type": WS.AUCTION_STATE, **state})
        logger.info(
            "[AÇIK ARTIRMA] BİTTİ | stream_id=%s winner=%s price=%s bid_count=%s",
            stream_id,
            state["current_bidder"],
            state["current_bid"],
            state["bid_count"],
        )

        # CACHE-23: Listing cache invalidation push
        if lid_str:
            _lid_int = int(lid_str)
            _inval = {"type": WS.CACHE_INVALIDATE, "scope": "listing", "id": _lid_int}
            fire_and_forget(ws_manager.publish(_DM_CHANNEL, f"notif:{user.id}", _inval))
            if winner_id_str:
                fire_and_forget(ws_manager.publish(_DM_CHANNEL, f"notif:{int(winner_id_str)}", _inval))

        # Teklif verenlere artırma sona erdi bildirimi
        from app.core.task_queue import get_pool as _get_pool

        _pool = _get_pool()
        if _pool and bid_count > 0:
            await _pool.enqueue_job(
                "notify_auction_losers_task",
                stream_id,
                None,
                data.get("item_name", ""),
                final_price if data.get("current_bidder_id") else None,
                False,
                _bidder_ids,
                _queue_name="critical",
            )

        return state

    # ── Teklif Ver ───────────────────────────────────────────────────────────
    async def place_bid(self, stream_id: int, data: BidIn, user: User, bidder_ip: str | None = None) -> dict:
        from app.core.action_guard import check_user_action_rate
        from app.core.exceptions import TooManyRequestsException

        # Hız sınırı: 3 saniyede 1 teklif kuralı (Bot Spam Koruması)
        allowed, _ = await check_user_action_rate(user.id, "place_bid", limit=1, window=3)
        if not allowed:
            raise TooManyRequestsException(code="BID_RATE_LIMIT")

        result = await self.uow.session.execute(select(LiveStream).where(LiveStream.id == stream_id))
        stream = result.scalar_one_or_none()
        if stream and stream.host_id == user.id:
            raise ForbiddenException(code="HOST_CANNOT_BID")

        # Mute kontrolü
        if await self.redis_repo.is_user_muted(stream_id, user.id):
            raise ForbiddenException(code="BID_BLOCKED_MUTE")

        # Önceki teklif sahibini kaydet (outbid bildirimi için)
        prev_data = await self.redis_repo.get_state(stream_id)
        prev_bidder_id_str = prev_data.get("current_bidder_id", "")
        prev_item_name = prev_data.get("item_name", "")

        # ── Shill Bidding ─────────────────────────────────────────────────────
        decision = await FraudDetectionService(self.uow.session).evaluate_bid(
            stream_id, user, bidder_ip, prev_data.get("host_ip", ""), float(data.amount)
        )
        if decision.action == "MUTE":
            raise ForbiddenException(code="BID_BLOCKED_SUSPICIOUS")

        # ── Troll Teklif Koruması (Telefon + Hesap Doğrulama) ────────────────
        current_bid_raw = prev_data.get("current_bid")
        current_bid = float(current_bid_raw) if current_bid_raw else 0.0
        await BidValidationService.validate_troll_bid(stream_id, user, float(data.amount), current_bid)

        # Fiyat & durum doğrulama (read-only, Redis değişmez)
        ok, msg = await self.redis_repo.validate_bid(stream_id, float(data.amount))
        if ok == 0:
            if msg == "not_active":
                raise BadRequestException(code="AUCTION_NOT_ACTIVE")
            raise BadRequestException(code="BID_TOO_LOW")

        # DB'ye flush et (transaction açık kalır) — Redis onayından önce commit etme
        new_bid = Bid(
            stream_id=stream_id,
            bidder_id=user.id,
            bidder_username=user.username,
            amount=data.amount,
        )
        self.uow.session.add(new_bid)
        try:
            await self.uow.session.flush()  # ID üretilir, transaction hâlâ açık
        except Exception as exc:
            await self.uow.session.rollback()
            logger.error(
                "[TEKLİF] DB flush HATASI | stream_id=%s user=%s amount=%s | %s",
                stream_id,
                user.username,
                data.amount,
                exc,
                exc_info=True,
            )
            capture_exception(exc)
            raise DatabaseException(code="BID_SAVE_FAILED")

        # Redis atomik güncelle (CAS) — Redis reddederse DB rollback yapılır
        ok, msg = await self.redis_repo.execute_bid(stream_id, float(data.amount), user.id, user.username)
        if ok == 0:
            await self.uow.session.rollback()  # Reddedilen teklif DB'ye yazılmaz
            logger.warning(
                "[TEKLİF] Race condition — teklif reddedildi, DB rollback | stream_id=%s user=%s amount=%s reason=%s",
                stream_id,
                user.username,
                data.amount,
                msg,
            )
            if msg == "not_active":
                raise BadRequestException(code="AUCTION_NOT_ACTIVE")
            raise BadRequestException(code="CONCURRENT_BID_OUTBID")

        # Redis onayladı — DB'yi commit et
        try:
            await self.uow.session.commit()
        except Exception as exc:
            # Nadir: Redis güncellendi ama DB commit başarısız — Redis'i önceki duruma al
            logger.error(
                "[TEKLİF] DB commit HATASI (Redis güncellendi) | stream_id=%s user=%s amount=%s | %s",
                stream_id,
                user.username,
                data.amount,
                exc,
                exc_info=True,
            )
            capture_exception(exc)
            await self.redis_repo.update_bid_state(
                stream_id,
                current_bid=prev_data.get("current_bid", "0"),
                bidder_id=prev_data.get("current_bidder_id", ""),
                bidder_name=prev_data.get("current_bidder_name", ""),
            )
            raise DatabaseException(code="BID_SAVE_FAILED")

        await self.redis_repo.add_bidder(stream_id, user.id)  # 24 saat — auction sonunda da silinir

        state = await GetAuctionStateQuery().execute(stream_id)
        await broadcast_to_stream_viewers(stream_id, {"type": WS.AUCTION_STATE, **state})
        logger.info(
            "[TEKLİF] KAYDEDILDI+YAYINLANDI | stream_id=%s user=%s amount=%s | ws_hedef=%s",
            stream_id,
            user.username,
            data.amount,
            ws_manager.subscriber_count(f"auction:{stream_id}"),
        )

        # Push bildirimler (arka planda, non-blocking)
        _price_str = f"₺{data.amount:,.0f}".replace(",", ".")
        if stream and stream.host_id:
            fire_and_forget(
                push_notification(
                    user_id=stream.host_id,
                    notif={
                        "type": "new_bid",
                        "i18n": {
                            "title_key": "notifNewBid",
                            "title_params": {"username": user.username},
                            "body_key": "notifNewBidBody" if prev_item_name else "notifNewBidBodyNoItem",
                            "body_params": (
                                {"item": prev_item_name, "price": _price_str}
                                if prev_item_name
                                else {"price": _price_str}
                            ),
                        },
                        "related_id": stream_id,
                        "stream_id": stream_id,
                    },
                    pref_key="new_bid",
                    amount=float(data.amount),
                )
            )

        if prev_bidder_id_str and prev_bidder_id_str != str(user.id):
            try:
                prev_bidder_id = int(prev_bidder_id_str)
                from app.core.task_queue import get_pool as _get_pool

                _pool = _get_pool()
                if _pool:
                    await _pool.enqueue_job(
                        "notify_outbid_task",
                        prev_bidder_id,
                        stream_id,
                        prev_item_name,
                        float(data.amount),
                        _queue_name="critical",
                        # Bid ID bazlı job_id: ARQ aynı teklif için iki kez
                        # retry'da bile kullanıcıya tek push gönderir.
                        _job_id=f"outbid:{stream_id}:{prev_bidder_id}:{int(data.amount)}",
                    )
                else:
                    fire_and_forget(
                        push_notification(
                            user_id=prev_bidder_id,
                            notif={
                                "type": "outbid",
                                "i18n": {
                                    "title_key": "notifOutbid",
                                    "body_key": "notifOutbidBody" if prev_item_name else "notifOutbidBodyNoItem",
                                    "body_params": (
                                        {"item": prev_item_name, "price": _price_str}
                                        if prev_item_name
                                        else {"price": _price_str}
                                    ),
                                },
                                "related_id": stream_id,
                                "stream_id": stream_id,
                            },
                            pref_key="outbid",
                        )
                    )
            except ValueError:
                logger.warning(
                    "[TEKLİF] Geçersiz prev_bidder_id formatı, outbid bildirimi atlandı | stream_id=%s prev_bidder_id_str=%r",
                    stream_id,
                    prev_bidder_id_str,
                )

        return state

    # ── Hemen Al Talebi ──────────────────────────────────────────────────────
    async def request_buy_it_now(self, stream_id: int, user: User) -> dict:
        result = await self.uow.session.execute(select(LiveStream).where(LiveStream.id == stream_id))
        stream = result.scalar_one_or_none()
        if not stream:
            raise NotFoundException(code="STREAM_NOT_FOUND")
        if stream.host_id == user.id:
            raise ForbiddenException(code="HOST_CANNOT_BUY")
        if not stream.is_live:
            raise BadRequestException(code="LISTING_NOT_ACTIVE")

        from app.core.exceptions import TooManyRequestsException

        # DoS Koruması: Önceki talebi reddedildiyse 60 saniyelik cooldown bloğu.
        if await self.redis_repo.has_cooldown(stream_id, user.id):
            raise TooManyRequestsException(code="BUY_NOW_REJECTED_COOLDOWN")

        if await self.redis_repo.is_user_muted(stream_id, user.id):
            raise ForbiddenException(code="STREAM_MUTED_PURCHASE")

        ok, msg = await self.redis_repo.request_buy_it_now(stream_id, user.id, user.username)
        if ok == 0:
            if msg == "not_active":
                raise BadRequestException(code="AUCTION_NOT_ACTIVE")
            if msg == "no_bin_price":
                raise BadRequestException(code="BUY_NOW_UNAVAILABLE")
            if msg == "bid_exceeds_bin":
                raise BadRequestException(code="BIDS_EXCEED_BUY_NOW")
            raise BadRequestException(code="BUY_NOW_SEND_FAILED")

        bin_price = float(msg)
        redis_data = await self.redis_repo.get_state(stream_id)
        item_name = redis_data.get("item_name", "")

        state = await GetAuctionStateQuery().execute(stream_id)
        await broadcast_to_stream_viewers(stream_id, {"type": WS.AUCTION_STATE, **state})
        await broadcast_to_stream_viewers(
            stream_id,
            {
                "type": WS.BUY_IT_NOW_REQUESTED,
                "buyer": {"id": user.id, "username": user.username},
                "price": bin_price,
                "item_name": item_name,
            },
        )

        logger.info(
            "[HEMEN AL] TALEP | stream_id=%s buyer=%s price=%s",
            stream_id,
            user.username,
            bin_price,
        )
        return {"detail": "Talebiniz iletildi, host onayı bekleniyor"}

    # ── Hemen Al Kabul ───────────────────────────────────────────────────────
    async def accept_buy_it_now(self, stream_id: int, user: User, proof_image_url: str | None = None) -> dict:
        await self._require_host(stream_id, user)

        logger.info(f"[DEBUG_PROOF] accept_buy_it_now called for stream {stream_id}. proof_image_url={proof_image_url}")

        ok, msg, buyer_id_str, buyer_username = await self.redis_repo.accept_buy_it_now(stream_id)
        if ok == 0:
            if msg == "not_pending":
                raise BadRequestException(code="NO_PENDING_BUY_NOW")
            if msg == "no_bin_price":
                raise BadRequestException(code="BUY_NOW_UNAVAILABLE")
            raise BadRequestException(code="BUY_NOW_ACCEPT_FAILED")

        bin_price = float(msg)

        if not buyer_id_str:
            await self.redis_repo.set_status(stream_id, "active")
            raise NotFoundException(code="BUYER_NOT_FOUND")

        buyer_id = int(buyer_id_str)
        redis_data = await self.redis_repo.get_state(stream_id)
        item_name = redis_data.get("item_name", "")
        lid_str = redis_data.get("listing_id", "")
        listing_id = int(lid_str) if lid_str else None
        bid_count = int(redis_data.get("bid_count", 0))
        start_price = float(redis_data.get("start_price", bin_price))

        listing_line = f"\n🔗 https://teqlif.com/ilan/{listing_id}" if listing_id else ""
        dm_content = (
            f"🛒 Hemen Al tamamlandı! Tebrikler!\n📦 Ürün: {item_name}\n💰 Fiyat: {fmt_price(bin_price)}{listing_line}"
        )

        try:
            listing: Listing | None = None
            if listing_id:
                listing_result = await self.uow.session.execute(
                    select(Listing).where(Listing.id == listing_id).with_for_update()
                )
                listing = listing_result.scalar_one_or_none()

            auction = Auction(
                stream_id=stream_id,
                listing_id=listing_id,
                item_name=item_name,
                start_price=start_price,
                buy_it_now_price=bin_price,
                final_price=bin_price,
                winner_id=buyer_id,
                winner_username=buyer_username,
                bid_count=bid_count,
                status="completed",
                is_bought_it_now=True,
                ended_at=datetime.now(UTC),
                proof_image_url=proof_image_url,
            )
            self.uow.session.add(auction)
            await self.uow.session.flush()

            if listing:
                listing.status = ListingStatus.PASSIVE

            purchase = Purchase(
                buyer_id=buyer_id,
                listing_id=listing_id,
                auction_id=auction.id,
                price=bin_price,
                purchase_type="BUY_IT_NOW",
            )
            self.uow.session.add(purchase)

            if listing_id:
                from app.database_clickhouse import track_user_event

                _seller_id = listing.user_id if listing else user.id
                fire_and_forget(
                    track_user_event(
                        event_type="listing_sold",
                        item_id=listing_id,
                        item_type="listing",
                        user_id=_seller_id,
                        price_point=bin_price,
                    )
                )

            winner_dm_content = dm_content + f"\n📋 teqlif://auction/{auction.id}"
            dm = DirectMessage(
                sender_id=user.id,
                receiver_id=buyer_id,
                content=winner_dm_content,
            )
            self.uow.session.add(dm)
            await self.uow.session.commit()

        except Exception as exc:
            await self.uow.session.rollback()
            await self.redis_repo.set_status(stream_id, "buy_it_now_pending")
            logger.error(
                "[HEMEN AL KABUL] DB commit HATASI | stream_id=%s | %s",
                stream_id,
                exc,
                exc_info=True,
            )
            capture_exception(exc)
            raise DatabaseException(code="PURCHASE_SAVE_FAILED")

        if listing_id:
            from app.services.feed.listing_cache_service import remove_from_recent_feed_cache

            fire_and_forget(remove_from_recent_feed_cache(listing_id))

        # DM WS broadcast (satıcı→alıcı mesajı her iki tarafa bildir)
        try:
            now_iso = datetime.now(UTC).isoformat()
            buyer_dm_payload = {
                "type": "message",
                "id": dm.id,
                "sender_id": user.id,
                "receiver_id": buyer_id,
                "sender_username": user.username,
                "content": winner_dm_content,
                "is_read": False,
                "created_at": now_iso,
            }
            fire_and_forget(ws_manager.publish(_DM_CHANNEL, f"dm:{buyer_id}", buyer_dm_payload))
            fire_and_forget(ws_manager.publish(_DM_CHANNEL, f"dm:{user.id}", buyer_dm_payload))
        except Exception as exc:
            logger.error("[HEMEN AL KABUL] DM WS broadcast başarısız | %s", exc)

        # CACHE-23: Listing cache invalidation push
        if listing_id:
            _inval = {"type": WS.CACHE_INVALIDATE, "scope": "listing", "id": listing_id}
            fire_and_forget(ws_manager.publish(_DM_CHANNEL, f"notif:{user.id}", _inval))
            fire_and_forget(ws_manager.publish(_DM_CHANNEL, f"notif:{buyer_id}", _inval))

        # Commit sonrası bildirim (non-blocking)
        try:
            await push_notification(
                buyer_id,
                {
                    "type": "auction_won",
                    "i18n": {
                        "title_key": "notifBuyItNow",
                        "body_key": "notifBuyItNowBody",
                        "body_params": {"item": item_name, "price": fmt_price(bin_price)},
                    },
                    "related_id": listing_id or stream_id,
                    "auction_id": auction.id,
                    **({"listing_id": listing_id} if listing_id else {"stream_id": stream_id}),
                },
                pref_key="auction_won",
            )
            logger.info(
                "[HEMEN AL KABUL] DM+bildirim gönderildi | buyer_id=%s | item=%r | price=%s",
                buyer_id,
                item_name,
                bin_price,
            )
        except Exception as exc:
            logger.error("[HEMEN AL KABUL] Bildirim gönderilemedi | buyer_id=%s | %s", buyer_id, exc)

        _raw_bidders = await self.redis_repo.delete_auction(stream_id)
        _bidder_ids = [int(x) for x in _raw_bidders] if _raw_bidders else []

        state = {
            "status": "ended",
            "item_name": item_name,
            "bid_count": bid_count,
            "current_bid": bin_price,
            "current_bidder": buyer_username,
            "start_price": start_price,
            "buy_it_now_price": bin_price,
            "listing_id": listing_id,
        }
        await broadcast_to_stream_viewers(stream_id, {"type": WS.AUCTION_STATE, **state})
        await broadcast_to_stream_viewers(
            stream_id,
            {
                "type": WS.AUCTION_ENDED_BY_BUY_IT_NOW,
                "listing_id": listing_id,
                "buyer": {"id": buyer_id, "username": buyer_username},
                "price": bin_price,
                "item_name": item_name,
            },
        )

        # Teklif verip kaybedenlere bildirim (hemen al ile bitti)
        if bid_count > 0:
            from app.core.task_queue import get_pool as _get_pool

            _pool = _get_pool()
            if _pool:
                await _pool.enqueue_job(
                    "notify_auction_losers_task",
                    stream_id,
                    buyer_id,
                    item_name,
                    bin_price,
                    True,
                    _bidder_ids,
                    _queue_name="critical",
                )

        from app.use_cases.chat.chat_utils import chat_announcement

        await chat_announcement(
            stream_id,
            "bin_accepted",
            {
                "buyer": buyer_username,
                "item": item_name,
                "price": bin_price,
                "bid_count": bid_count,
                **({"listing_id": listing_id} if listing_id else {}),
            },
        )

        from app.database_clickhouse import track_user_event

        fire_and_forget(
            track_user_event(
                event_type="buy_it_now_accepted",
                item_id=stream_id,
                item_type="stream",
                user_id=buyer_id,
                price_point=bin_price,
            )
        )
        logger.info(
            "[HEMEN AL KABUL] TAMAMLANDI | stream_id=%s buyer=%s price=%s",
            stream_id,
            buyer_username,
            bin_price,
        )
        return state

    # ── Hemen Al Red ─────────────────────────────────────────────────────────
    async def reject_buy_it_now(self, stream_id: int, user: User) -> dict:
        await self._require_host(stream_id, user)

        ok, msg, prev_status, buyer_id_str = await self.redis_repo.reject_buy_it_now(stream_id)
        if ok == 0:
            raise BadRequestException(code="NO_PENDING_BUY_NOW")

        buyer_username = msg
        buyer_id = buyer_id_str

        # Hemen al talebini reddettik, kötü niyetli döngü saldırılarını kırmak için
        # reddedilen kişiye 60 saniye cooldown (işlem engeli) koyuyoruz.
        if buyer_id and buyer_id != "":
            await self.redis_repo.set_cooldown(stream_id, int(buyer_id), 60)

        state = await GetAuctionStateQuery().execute(stream_id)
        await broadcast_to_stream_viewers(stream_id, {"type": WS.AUCTION_STATE, **state})
        await broadcast_to_stream_viewers(
            stream_id,
            {
                "type": WS.BUY_IT_NOW_REJECTED,
                "buyer_username": buyer_username,
            },
        )

        logger.info(
            "[HEMEN AL RED] | stream_id=%s host=%s buyer=%s restored_status=%s",
            stream_id,
            user.username,
            buyer_username,
            prev_status,
        )
        if buyer_id:
            from app.database_clickhouse import track_user_event

            fire_and_forget(
                track_user_event(
                    event_type="buy_it_now_rejected",
                    item_id=stream_id,
                    item_type="stream",
                    user_id=int(buyer_id),
                    price_point=0.0,
                )
            )
        return state

    # ── Teklif Kabul ─────────────────────────────────────────────────────────
    async def accept_bid(self, stream_id: int, user: User, proof_image_url: str | None = None) -> dict:
        await self._require_host(stream_id, user)

        # Atomik kilit: durumu 'accepting' yapar, bu noktadan sonra yeni teklif giremez
        ok, raw_bid, winner_id_str, winner_name, original_status = await self.redis_repo.lock_accept_bid(stream_id)
        if ok == 0:
            if raw_bid == "no_bid":
                raise BadRequestException(code="NO_BID_TO_ACCEPT")
            raise BadRequestException(code="AUCTION_NOT_ACTIVE")
        final_price = float(raw_bid)

        # Durum artık 'accepting' — kalan alanları oku (yeni teklif giremez)
        data = await self.redis_repo.get_state(stream_id)
        lid_str = data.get("listing_id", "")
        listing_id = int(lid_str) if lid_str else None
        item_name = data.get("item_name", "")

        listing_line = f"\n🔗 https://teqlif.com/ilan/{listing_id}" if listing_id else ""
        dm_content = (
            f"🏆 Tebrikler! Teklifiniz kabul edildi.\n"
            f"📦 Ürün: {item_name}\n"
            f"💰 Kazanan fiyat: {fmt_price(final_price)}"
            f"{listing_line}"
        )

        listing: Listing | None = None
        if listing_id:
            listing_result = await self.uow.session.execute(
                select(Listing).where(Listing.id == listing_id).with_for_update()
            )
            listing = listing_result.scalar_one_or_none()

        # ── Saga: her adımda kompanzasyon tanımlı ────────────────────────────
        saga = Saga("accept_bid")
        auction: Auction | None = None
        dm: DirectMessage | None = None
        winner_user_id: int | None = None

        async def _create_auction():
            nonlocal auction
            _a = Auction(
                stream_id=stream_id,
                listing_id=listing_id,
                item_name=item_name,
                start_price=float(data.get("start_price", 0)),
                final_price=final_price,
                winner_id=int(winner_id_str) if winner_id_str else None,
                winner_username=winner_name,
                bid_count=int(data.get("bid_count", 0)),
                status="completed",
                ended_at=datetime.now(UTC),
                proof_image_url=proof_image_url,
            )
            self.uow.session.add(_a)
            await self.uow.session.flush()
            auction = _a
            return _a

        async def _compensate_auction():
            if auction and auction.id:
                await self.uow.session.delete(auction)
                await self.uow.session.flush()
            # Redis state'i geri yükle
            await self.redis_repo.set_status(stream_id, original_status)

        await saga.step("create_auction", do=_create_auction, compensate=_compensate_auction)

        if listing:
            _prev_active = listing.status == ListingStatus.ACTIVE

            async def _deactivate_listing():
                listing.status = ListingStatus.PASSIVE
                from app.services.feed.listing_cache_service import remove_from_recent_feed_cache

                fire_and_forget(remove_from_recent_feed_cache(listing.id))

            async def _reactivate_listing():
                listing.status = ListingStatus.ACTIVE if _prev_active else ListingStatus.PASSIVE

            await saga.step("deactivate_listing", do=_deactivate_listing, compensate=_reactivate_listing)

        async def _create_purchase_and_dm():
            nonlocal winner_user_id, dm
            if not winner_id_str:
                return
            try:
                _winner_user_id = int(winner_id_str)
            except ValueError:
                return
            winner_user_id = _winner_user_id
            if listing_id:
                purchase = Purchase(
                    buyer_id=winner_user_id,
                    listing_id=listing_id,
                    auction_id=auction.id,
                    price=final_price,
                    purchase_type="AUCTION_WIN",
                )
                self.uow.session.add(purchase)
            from app.models.analytics import UserInteraction

            if listing_id:
                self.uow.session.add(
                    UserInteraction(
                        user_id=winner_user_id,
                        item_id=listing_id,
                        item_type="listing",
                        interaction_type="auction_won",
                    )
                )
            _winner_dm_content = dm_content + f"\n📋 teqlif://auction/{auction.id}"
            _dm = DirectMessage(
                sender_id=user.id,
                receiver_id=winner_user_id,
                content=_winner_dm_content,
            )
            self.uow.session.add(_dm)
            dm = _dm

        await saga.step("create_purchase_dm", do=_create_purchase_and_dm, compensate=None)

        try:
            await self.uow.session.commit()
        except Exception as exc:
            await self.uow.session.rollback()
            # Redis state'i geri yükle (DB commit başarısız oldu)
            await self.redis_repo.set_status(stream_id, original_status)
            logger.error("[ACCEPT] DB commit HATASI | stream_id=%s | %s", stream_id, exc, exc_info=True)
            capture_exception(exc)
            raise DatabaseException(code="BID_ACCEPT_FAILED")

        winner_dm_content = dm_content + (f"\n📋 teqlif://auction/{auction.id}" if auction else "")

        # Commit başarılı → kazananlar listesini al, Redis key'leri temizle
        _raw_bidders = await self.redis_repo.delete_auction(stream_id)
        _bidder_ids = [int(x) for x in _raw_bidders] if _raw_bidders else []

        # DM WS broadcast (satıcı→kazanan mesajı her iki tarafa bildir)
        if winner_user_id and dm:
            try:
                now_iso = datetime.now(UTC).isoformat()
                winner_dm_payload = {
                    "type": "message",
                    "id": dm.id,
                    "sender_id": user.id,
                    "receiver_id": winner_user_id,
                    "sender_username": user.username,
                    "content": winner_dm_content,
                    "is_read": False,
                    "created_at": now_iso,
                }
                fire_and_forget(ws_manager.publish(_DM_CHANNEL, f"dm:{winner_user_id}", winner_dm_payload))
                fire_and_forget(ws_manager.publish(_DM_CHANNEL, f"dm:{user.id}", winner_dm_payload))
            except Exception as exc:
                logger.error("[ACCEPT] DM WS broadcast başarısız | %s", exc)

        # Kazananın preference_embedding'ini kuyruğa al
        if winner_user_id:
            try:
                from app.core.task_queue import get_pool

                pool = get_pool()
                if pool:
                    await pool.enqueue_job(
                        "update_user_preference_embedding",
                        winner_user_id,
                        _job_id=f"pref_emb:{winner_user_id}",
                    )
            except Exception as exc:
                logger.warning(
                    "[ACCEPT] preference_embedding kuyruğa alınamadı | winner_id=%s | %s", winner_user_id, exc
                )

        from app.database_clickhouse import track_user_event

        if winner_user_id and listing_id:
            fire_and_forget(
                track_user_event(
                    event_type="auction_won",
                    item_id=listing_id,
                    item_type="listing",
                    user_id=winner_user_id,
                    price_point=final_price,
                )
            )
            _seller_id = listing.user_id if listing else user.id
            fire_and_forget(
                track_user_event(
                    event_type="listing_sold",
                    item_id=listing_id,
                    item_type="listing",
                    user_id=_seller_id,
                    price_point=final_price,
                )
            )

        # Kazanana push notification (commit sonrası, non-blocking)
        if winner_user_id:
            try:
                await push_notification(
                    winner_user_id,
                    {
                        "type": "auction_won",
                        "i18n": {
                            "title_key": "notifAuctionWon",
                            "body_key": "notifAuctionWonBody",
                            "body_params": {"item": item_name, "price": fmt_price(final_price)},
                        },
                        "related_id": listing_id or stream_id,
                        "auction_id": auction.id,
                        **({"listing_id": listing_id} if listing_id else {"stream_id": stream_id}),
                    },
                    pref_key="auction_won",
                )
                logger.info(
                    "[ACCEPT] DM+bildirim gönderildi | winner_id=%s | item=%r | price=%s",
                    winner_user_id,
                    item_name,
                    final_price,
                )
            except Exception as exc:
                logger.error("[ACCEPT] Bildirim gönderilemedi | winner_id=%s | %s", winner_user_id, exc)

        from app.use_cases.chat.chat_utils import chat_announcement

        await chat_announcement(
            stream_id,
            "auction_winner",
            {
                "winner": winner_name,
                "price": final_price,
                "item": item_name,
                "bid_count": int(data.get("bid_count", 0)),
                "start_price": float(data.get("start_price", 0)),
                **({"listing_id": listing_id} if listing_id else {}),
            },
        )

        state = {
            "status": "ended",
            "winner_accepted": True,  # accept_bid → kazanan onaylandı
            "item_name": item_name,
            "bid_count": int(data.get("bid_count", 0)),
            "current_bid": final_price,
            "current_bidder": winner_name,
            "start_price": float(data.get("start_price", 0)),
            "listing_id": listing_id,
        }
        await broadcast_to_stream_viewers(stream_id, {"type": WS.AUCTION_STATE, **state})
        logger.info(
            "[AÇIK ARTIRMA] TEKLİF KABUL EDİLDİ | stream_id=%s winner=%s price=%s",
            stream_id,
            winner_name,
            final_price,
        )

        # CACHE-23: Listing cache invalidation push
        if listing_id:
            _inval = {"type": WS.CACHE_INVALIDATE, "scope": "listing", "id": listing_id}
            fire_and_forget(ws_manager.publish(_DM_CHANNEL, f"notif:{user.id}", _inval))
            if winner_user_id:
                fire_and_forget(ws_manager.publish(_DM_CHANNEL, f"notif:{winner_user_id}", _inval))

        # Kaybedenlere bildirim (kazanan hariç tüm teklif verenler)
        from app.core.task_queue import get_pool as _get_pool

        _pool = _get_pool()
        if _pool and int(data.get("bid_count", 0)) > 1:
            await _pool.enqueue_job(
                "notify_auction_losers_task",
                stream_id,
                winner_user_id,
                item_name,
                final_price,
                True,
                _bidder_ids,
                _queue_name="critical",
            )

        return state
