import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Request
from livekit.api import TokenVerifier, WebhookReceiver
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.exceptions import UnauthorizedException
from app.core.task_queue import get_pool
from app.database import AsyncSessionLocal
from app.models.stream import LiveStream
from app.utils.redis_client import get_redis

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])

if settings.livekit_api_key and settings.livekit_api_secret:
    _receiver = WebhookReceiver(TokenVerifier(settings.livekit_api_key, settings.livekit_api_secret))
else:
    _receiver = None


@router.api_route("/livekit", methods=["GET", "POST"], include_in_schema=False)
async def livekit_webhook(request: Request, background_tasks: BackgroundTasks):
    body = await request.body()

    # LiveKit bazen GET ile gönderir; body yoksa probe (sağlık kontrolü)
    if not body:
        return {"status": "ok"}

    auth_header = request.headers.get("Authorization", "")
    if not _receiver:
        logger.error("LiveKit credentials not configured. Webhook rejected.")
        raise UnauthorizedException()

    try:
        event = _receiver.receive(body.decode(), auth_header)
    except Exception:
        logger.error("LiveKit webhook imza doğrulaması başarısız | method=%s", request.method, exc_info=True)
        raise UnauthorizedException()

    event_type = event.event
    room_name = event.room.name if event.room else None

    logger.info("LiveKit webhook alındı | method=%s event=%s room=%s", request.method, event_type, room_name)

    if event_type == "room_finished" and room_name:
        if room_name.startswith("call_"):
            background_tasks.add_task(_on_call_room_finished, room_name)
        elif "_relay_" in room_name:
            pass  # Relay odası kapandığında DB'ye dokunma — relay.py zaten temizler
        else:
            background_tasks.add_task(_delayed_close_stream, room_name)

    # Katılımcı olayları — host grace period / reconnect yönetimi
    if room_name and event.participant and not room_name.startswith("call_") and "_relay_" not in room_name:
        identity = event.participant.identity or ""
        if event_type == "participant_left":
            background_tasks.add_task(_on_host_left, room_name, identity, time.time())
        elif event_type == "participant_joined":
            background_tasks.add_task(_on_host_rejoined, room_name, identity)

    return {"ok": True}


_HOST_GRACE_SECONDS = 120  # 2 dakika bekleme süresi


async def _on_call_room_finished(room_name: str) -> None:
    """Ghost call cleanup from LiveKit webhook for calls."""
    try:
        from datetime import datetime, timezone

        from sqlalchemy import select
        from sqlalchemy import update as _sa_update

        from app.core.ws_manager import ws_manager
        from app.database import AsyncSessionLocal
        from app.models.call import Call, CallParticipant
        from app.services.call_ws import broadcast_to_call_participants as _bcast_participants

        async with AsyncSessionLocal() as db:
            result = await db.execute(select(Call).where(Call.room_name == room_name))
            call = result.scalar_one_or_none()
            if not call or call.status in ("ended", "missed", "rejected"):
                return

            logger.info("Call %s closed via Webhook (room_finished)", room_name)
            # Grup katılımcılarını da güncelle — calls.py:end_call ile simetrik
            await db.execute(
                _sa_update(CallParticipant)
                .where(CallParticipant.call_id == call.id, CallParticipant.status == "joined")
                .values(status="ended")
                .execution_options(synchronize_session=False)
            )
            call.status = "ended"
            call.ended_at = datetime.now(UTC)
            call_id = call.id
            caller_id = call.caller_id
            callee_id = call.callee_id
            await db.commit()

            # Presence temizleme — 10 dk busy kilidi kaldır
            from app.services.call_presence import clear_presence as _clear_presence

            asyncio.create_task(_clear_presence(caller_id))
            asyncio.create_task(_clear_presence(callee_id))

            # NX lock: if end_call API already set this key, skip — avoids duplicate delivery.
            from app.utils.redis_client import get_redis as _get_redis

            _redis = await _get_redis()
            if not await _redis.set(f"call_ended_sent:{call_id}", "webhook", ex=300, nx=True):
                logger.info(
                    "[CALL_PROCESS][END] Webhook: call_ended already sent by API, skipping | call_id=%s", call_id
                )
                from app.utils.call_redis import clear_call_redis as _clear_call_redis

                await _clear_call_redis(call_id)
                return

            logger.info(
                "[CALL_PROCESS][END] Webhook room_finished: sending call_ended to caller %s and callee %s",
                caller_id,
                callee_id,
            )
            # Grup katılımcılarına bildir — call:{id}:participants SET clear_call_redis'ten önce okunmalı
            await _bcast_participants(call_id, {"type": "call_ended", "call_id": call_id})
            _DM = "dm_broadcast"
            await ws_manager.publish(_DM, f"dm:{caller_id}", {"type": "call_ended", "call_id": call_id})
            await ws_manager.publish(_DM, f"dm:{callee_id}", {"type": "call_ended", "call_id": call_id})

            # Redis temizleme — broadcast'lerden SONRA
            from app.utils.call_redis import clear_call_redis as _clear_call_redis

            await _clear_call_redis(call_id)

    except Exception as exc:
        logger.error(f"Error closing ghost call {room_name} via webhook: {exc}", exc_info=True)


async def _on_host_left(room_name: str, identity: str, disconnected_at: float) -> None:
    """
    Host LiveKit odasından ayrıldığında çağrılır.
    ARQ job olarak planlanır; restart-safe. ARQ yoksa asyncio.sleep fallback.
    """
    stream_id: int | None = None
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(LiveStream).where(
                LiveStream.room_name == room_name,
                LiveStream.is_live == True,
            )
        )
        stream = result.scalar_one_or_none()
        if not stream or str(stream.host_id) != identity:
            return  # Yayıncı değil, izleyici ayrıldı — işlem yok
        stream_id = stream.id

    logger.warning(
        "[STREAMS] Host ayrıldı — %d sn grace period başladı | stream_id=%s room=%s",
        _HOST_GRACE_SECONDS,
        stream_id,
        room_name,
    )

    pool = get_pool()
    if pool:
        await pool.enqueue_job(
            "auto_close_stream_if_host_absent_task",
            stream_id,
            room_name,
            disconnected_at,
            _defer_by=timedelta(seconds=_HOST_GRACE_SECONDS),
            _job_id=f"close_stream_{stream_id}_{int(disconnected_at)}",
        )
        return

    # Fallback: ARQ pool yok (geliştirme ortamı vb.)
    await asyncio.sleep(_HOST_GRACE_SECONDS)

    try:
        redis = await get_redis()
        reconnect_raw = await redis.get(f"live:host_reconnect:{stream_id}")
        if reconnect_raw and float(reconnect_raw) > disconnected_at:
            logger.info("[STREAMS] Host grace period içinde geri döndü — kapatma iptal | stream_id=%s", stream_id)
            return
    except Exception as exc:
        logger.warning("[STREAMS] Redis host_reconnect okunamadı | stream_id=%s | %s", stream_id, exc)

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(LiveStream).where(
                LiveStream.id == stream_id,
                LiveStream.is_live == True,
            )
        )
        if not result.scalar_one_or_none():
            return
        logger.warning(
            "[STREAMS] Host %d sn görüntü göndermedi — yayın otomatik kapatılıyor | stream_id=%s",
            _HOST_GRACE_SECONDS,
            stream_id,
        )
        from app.use_cases.streams.commands.force_close_stream import force_close_stream

        await force_close_stream(db, room_name)


async def _on_host_rejoined(room_name: str, identity: str) -> None:
    """Host LiveKit odasına geri dönünce zaman damgasını Redis'e yazar."""
    stream_id: int | None = None
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(LiveStream).where(
                LiveStream.room_name == room_name,
                LiveStream.is_live == True,
            )
        )
        stream = result.scalar_one_or_none()
        if not stream or str(stream.host_id) != identity:
            return
        stream_id = stream.id

    try:
        redis = await get_redis()
        await redis.set(f"live:host_reconnect:{stream_id}", str(time.time()), ex=600)
        logger.info("[STREAMS] Host geri döndü | stream_id=%s room=%s", stream_id, room_name)
    except Exception as exc:
        logger.warning("[STREAMS] Redis host_reconnect yazılamadı | stream_id=%s | %s", stream_id, exc)


async def _delayed_close_stream(room_name: str) -> None:
    """room_finished webhook'tan 60sn sonra oda hâlâ aktifse kapatır. ARQ yoksa asyncio.sleep fallback."""
    pool = get_pool()
    if pool:
        await pool.enqueue_job(
            "delayed_close_stream_task",
            room_name,
            _defer_by=timedelta(seconds=60),
            _job_id=f"delayed_close_{room_name}",
        )
        return

    # Fallback: ARQ pool yok
    await asyncio.sleep(60)

    # 1. DB-first: yetkili kayıt yoksa zaten kapatılmış
    try:
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(LiveStream).where(
                    LiveStream.room_name == room_name,
                    LiveStream.is_live == True,
                )
            )
            stream = result.scalar_one_or_none()
    except Exception as exc:
        logger.warning("[Webhooks] DB sorgusu başarısız, kapatma iptal | room=%s | %s", room_name, exc)
        return

    if stream is None:
        logger.debug("[Webhooks] DB'de aktif kayıt yok | room=%s", room_name)
        return

    auth_url = stream.livekit_url or (settings.edge_livekit_urls[0] if settings.edge_livekit_urls else "")
    if not auth_url:
        logger.warning("[Webhooks] Yetkili node URL yok, kapatma iptal | room=%s", room_name)
        return

    # 2. Yalnızca yetkili node'a hedefli sorgu — Redis/edge:metrics bağımlılığı yok
    try:
        import aiohttp
        from livekit.api.room_service import ListRoomsRequest as _LRR
        from livekit.api.room_service import RoomService

        _timeout = aiohttp.ClientTimeout(total=5.0)
        async with aiohttp.ClientSession(timeout=_timeout) as session:
            svc = RoomService(session, auth_url, settings.livekit_api_key, settings.livekit_api_secret)
            res = await svc.list_rooms(_LRR(names=[room_name]))
            if any(r.name == room_name for r in res.rooms):
                logger.info("[Webhooks] Oda hâlâ aktif, kapatma iptal | room=%s url=%s", room_name, auth_url)
                return
    except Exception as exc:
        # Fail-safe: yetkili node'a erişilemedi → aktif yayını kapatma
        logger.warning("[Webhooks] Yetkili node erişilemedi, fail-safe → kapatma iptal | room=%s | %s", room_name, exc)
        return

    # 3. Yetkili node'da oda yok → kapat
    async with AsyncSessionLocal() as db:
        from app.use_cases.streams.commands.force_close_stream import force_close_stream

        await force_close_stream(db, room_name)


async def _close_stream(db: AsyncSession, room_name: str) -> None:
    """Geriye dönük uyumluluk için ince sarmalayıcı."""
    from app.use_cases.streams.commands.force_close_stream import force_close_stream

    await force_close_stream(db, room_name)
