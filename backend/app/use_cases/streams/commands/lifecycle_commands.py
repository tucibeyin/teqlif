import json

from fastapi import BackgroundTasks
from sqlalchemy import select

from app.core.exceptions import DatabaseException, NotFoundException
from app.core.logger import get_logger
from app.core.uow import AbstractUnitOfWork
from app.models.enums import StreamStatus
from app.models.stream import LiveStream
from app.models.user import User

logger = get_logger(__name__)

_RECORDING_CHANNEL = "teqlif:recording:stream_started"


async def _publish_recording_event(
    stream_id: int,
    room_name: str,
    host_id: int,
    source_node_id: str | None = None,
) -> None:
    """Agent'a kayıt başlat sinyali gönderir (fire-and-forget)."""
    try:
        from app.utils.redis_client import get_redis

        redis = await get_redis()
        payload = json.dumps(
            {
                "stream_id": stream_id,
                "room_name": room_name,
                "host_id": host_id,
                "source_node_id": source_node_id,
            }
        )
        await redis.publish(_RECORDING_CHANNEL, payload)
        logger.info("[STREAMS] Recording eventi yayınlandı | stream_id=%d", stream_id)
    except Exception as exc:
        logger.warning("[STREAMS] Recording eventi yayınlanamadı | stream_id=%d | %s", stream_id, exc)


class ConfirmLiveCommand:
    def __init__(self, uow: AbstractUnitOfWork):
        self.uow = uow

    async def execute(self, stream_id: int, user: User, background_tasks: BackgroundTasks) -> dict:
        async with self.uow:
            stream = await self.uow.session.scalar(
                select(LiveStream).where(
                    LiveStream.id == stream_id,
                    LiveStream.host_id == user.id,
                    LiveStream.is_live == False,
                    LiveStream.ended_at.is_(None),
                )
            )
            if not stream:
                # Idempotency: aynı host daha önce confirmLive çağırmış olabilir
                # (ağ timeout → client retry, veya screen rebuild). Zaten canlıysa 200 dön.
                already_live = await self.uow.session.scalar(
                    select(LiveStream).where(
                        LiveStream.id == stream_id,
                        LiveStream.host_id == user.id,
                        LiveStream.is_live == True,
                        LiveStream.ended_at.is_(None),
                    )
                )
                if already_live:
                    logger.info(
                        "[STREAMS] confirmLive idempotent — zaten canlı | stream_id=%s", stream_id
                    )
                    return {"message": "Yayın canlıya alındı"}
                raise NotFoundException(code="PENDING_STREAM_NOT_FOUND")

            try:
                stream.is_live = True
                stream.status = StreamStatus.LIVE
                await self.uow.session.commit()
            except Exception as exc:
                try:
                    from app.use_cases.streams.stream_utils import delete_livekit_room

                    await delete_livekit_room(stream.room_name)
                    await self.uow.session.delete(stream)
                    await self.uow.session.commit()
                except Exception:
                    pass  # webhook 2dk'da temizler
                raise DatabaseException(code="CONFIRM_LIVE_FAILED") from exc

        # is_live Redis cache — kalp yolundaki Postgres SELECT'i kaldırır
        try:
            from app.utils.redis_client import get_redis

            _redis = await get_redis()
            await _redis.set(f"stream:is_live:{stream.id}", "1", ex=12 * 3600)
        except Exception:
            pass

        # Host meşgul presence — yayın sırasında gelen aramaları CallPolicy engeller
        try:
            from app.services.call_presence import set_presence

            await set_presence(stream.host_id, "live_streaming", stream.id, [])
        except Exception as _exc:
            logger.warning("[STREAMS] call_presence set hatası | stream_id=%s | %s", stream.id, _exc)

        from app.use_cases.streams.stream_utils import notify_followers_task
        from app.services.user_status_cache import on_stream_started

        background_tasks.add_task(notify_followers_task, user.id, user.username, stream.title, stream.id)
        background_tasks.add_task(on_stream_started, user.id, stream.id)
        background_tasks.add_task(
            _publish_recording_event,
            stream.id,
            stream.room_name,
            stream.host_id,
            stream.source_node_id,
        )
        logger.info("[STREAMS] Yayın yayına alındı ve bildirimler tetiklendi | stream_id=%s", stream_id)
        return {"message": "Yayın canlıya alındı"}


class CancelPendingStreamCommand:
    def __init__(self, uow: AbstractUnitOfWork):
        self.uow = uow

    async def execute(self, stream_id: int, user: User) -> dict:
        async with self.uow:
            stream = await self.uow.session.scalar(
                select(LiveStream).where(
                    LiveStream.id == stream_id,
                    LiveStream.host_id == user.id,
                    LiveStream.is_live == False,
                    LiveStream.ended_at.is_(None),
                )
            )
            if not stream:
                raise NotFoundException(code="PENDING_STREAM_NOT_FOUND")

            from app.use_cases.streams.stream_utils import delete_livekit_room

            await delete_livekit_room(stream.room_name)

            await self.uow.session.delete(stream)

        logger.info("[STREAMS] Beklemedeki yayın iptal edildi | stream_id=%s", stream_id)
        return {"message": "Yayın iptal edildi"}
