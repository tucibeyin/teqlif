import json
from datetime import UTC, datetime


def _parse_dt(val) -> datetime:
    if isinstance(val, datetime):
        return val
    if val:
        try:
            return datetime.fromisoformat(val)
        except (ValueError, TypeError):
            pass
    return datetime.now(UTC)


from sqlalchemy import delete as sa_delete
from sqlalchemy import text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import ws_types as WS
from app.core.logger import capture_exception, get_logger
from app.models.enums import StreamStatus
from app.models.stream import LiveStream, LiveStreamViewer
from app.models.stream_chat_message import StreamChatMessage
from app.use_cases.chat.chat_utils import chat_key
from app.utils.redis_client import get_redis

logger = get_logger(__name__)


async def dump_chat_to_db(stream_id: int, db: AsyncSession) -> bool:
    """Redis'teki chat geçmişini stream_chat_messages tablosuna dump eder.

    Returns True on success (including empty chat), False on error.
    Idempotent: DELETE + INSERT in a single transaction.
    """
    try:
        redis = await get_redis()
        key = chat_key(stream_id)
        raw_messages = await redis.lrange(key, 0, -1)
        if not raw_messages:
            return True

        rows = []
        for raw in raw_messages:
            try:
                msg = json.loads(raw)
            except (json.JSONDecodeError, ValueError):
                logger.warning("[Finalizer] stream_id=%s bozuk chat JSON atlandı", stream_id)
                continue
            content = (msg.get("content") or "").strip()
            if not content:
                continue
            rows.append(
                {
                    "stream_id": stream_id,
                    "user_id": msg.get("user_id"),
                    "username": msg.get("username", ""),
                    "avatar_url": msg.get("profile_image_url"),
                    "content": content,
                    "is_host": msg.get("is_host", False),
                    "is_mod": msg.get("is_mod", False),
                    "is_hidden": msg.get("is_hidden", False),
                    "created_at": _parse_dt(msg.get("created_at")),
                }
            )

        if not rows:
            return True

        # asyncpg int16 parametre limiti: 32767 / 9 parametre/satır ≈ 3640 satır.
        # 500'lük chunk'lar bu sınırın çok altında kalır.
        _CHUNK = 500
        await db.execute(sa_delete(StreamChatMessage).where(StreamChatMessage.stream_id == stream_id))
        for i in range(0, len(rows), _CHUNK):
            await db.execute(pg_insert(StreamChatMessage).values(rows[i : i + _CHUNK]))
        await db.commit()
        logger.info("[Finalizer] Chat dump tamamlandı | stream_id=%s mesaj=%d", stream_id, len(rows))
        return True
    except Exception as exc:
        await db.rollback()
        logger.error("[Finalizer] Chat dump başarısız | stream_id=%s", stream_id, exc_info=True)
        capture_exception(exc)
        return False


async def finalize_stream(stream: LiveStream, db: AsyncSession) -> None:
    """Tüm stream kapatma yollarının ortak cleanup helper'ı.
    Çağıranlar: EndStreamCommand, force_close_stream, admin_end_stream.
    """
    redis = await get_redis()
    now = datetime.now(UTC)

    # 1. İstatistik snapshot — Redis silinmeden önce
    live_count = await redis.get(f"live:viewers:{stream.id}")
    peak_count = await redis.get(f"live:peak_viewers:{stream.id}")
    likes_count = await redis.get(f"stream:likes:{stream.id}")
    if live_count is not None:
        stream.viewer_count = max(stream.viewer_count or 0, int(live_count))
    if peak_count is not None:
        stream.peak_viewer_count = int(peak_count)
    if likes_count is not None:
        stream.total_likes = int(likes_count)

    # 2. DB: stream kapat + aylık süre güncelle
    stream.is_live = False
    stream.status = StreamStatus.ENDED
    stream.ended_at = now

    if stream.started_at:
        started = stream.started_at if stream.started_at.tzinfo else stream.started_at.replace(tzinfo=UTC)
        duration_secs = max(0, int((now - started).total_seconds()))
        duration_mins = -(-duration_secs // 60)  # ceil integer division
        if duration_mins > 0:
            # Bonus dakikalar önce tükenir (kullanıcı teqlik ödemişti).
            # Kalan dakika aylık sayaca eklenir.
            await db.execute(
                text(
                    "UPDATE users SET "
                    "  stream_minutes_bonus = GREATEST(0, COALESCE(stream_minutes_bonus, 0) - :mins), "
                    "  monthly_stream_minutes_used = COALESCE(monthly_stream_minutes_used, 0) "
                    "    + GREATEST(0, :mins - COALESCE(stream_minutes_bonus, 0)) "
                    "WHERE id = :uid"
                ),
                {"mins": duration_mins, "uid": stream.host_id},
            )

    # 3. DB: açık kalan viewer seanslarını kapat
    await db.execute(
        update(LiveStreamViewer)
        .where(
            LiveStreamViewer.stream_id == stream.id,
            LiveStreamViewer.left_at.is_(None),
        )
        .values(left_at=now)
    )

    await db.commit()

    # 4. Chat dump — Redis'teki mesajları DB'ye yaz
    dump_ok = await dump_chat_to_db(stream.id, db)

    # 5. LiveKit room sil (idempotent — 404 sessizce geçilir)
    try:
        from app.use_cases.streams.stream_utils import delete_livekit_room

        await delete_livekit_room(stream.room_name)
    except Exception:
        pass

    # 6. Redis temizle — Faz 8 canonical şeması: stream_id bazlı key'ler
    try:
        base_keys = [
            f"live:viewers:{stream.id}",
            f"live:peak_viewers:{stream.id}",
            f"live:viewer_set:{stream.id}",
            f"live:room_to_stream:{stream.room_name}",
            f"live:pip_viewer_set:{stream.id}",
            f"live:host_reconnect:{stream.id}",
            f"stream:stats:{stream.id}",
            f"stream:likes:{stream.id}",
            f"stream:likes:pending:{stream.id}",
            f"stream:is_live:{stream.id}",
        ]
        if dump_ok:
            base_keys.append(chat_key(stream.id))
        await redis.delete(*base_keys)
    except Exception:
        logger.error("finalize_stream: Redis temizliği başarısız | stream_id=%s", stream.id, exc_info=True)

    # 6b. Hype state temizle (score, highlight flag, alert cooldown)
    try:
        from app.core.hype_manager import hype_manager

        await hype_manager.remove_stream(stream.id)
    except Exception:
        logger.warning("finalize_stream: Hype state temizlenemedi | stream_id=%s", stream.id, exc_info=True)

    # 6c. Host call presence temizle — yayın bitince aramalara açık olsun
    try:
        from app.services.call_presence import clear_presence

        await clear_presence(stream.host_id)
    except Exception:
        logger.warning("finalize_stream: call_presence clear hatası | stream_id=%s", stream.id, exc_info=True)

    # 7. pro_insights ve pro_metrics cache'i invalidate et (yayıncı raporunu güncel görsün)
    try:
        keys = [k async for k in redis.scan_iter(f"cache:sub_insights:{stream.host_id}:*")]
        to_delete = [*keys, f"cache:sub_metrics:{stream.host_id}"]
        if to_delete:
            await redis.delete(*to_delete)
    except Exception:
        pass

    # 8. WS bildirimi
    try:
        from app.core.ws_manager import ws_manager
        from app.use_cases.chat.chat_utils import publish_chat

        await publish_chat(stream.id, {"type": WS.STREAM_ENDED})
        await ws_manager.publish(
            "chat_broadcast",
            "global",
            {"type": WS.STREAM_ENDED, "stream_id": stream.id},
        )
    except Exception:
        logger.warning("finalize_stream: WS yayınlanamadı | stream_id=%s", stream.id, exc_info=True)

    # 9. Avatar durum cache + takipçi push
    try:
        from app.services.user_status_cache import on_stream_ended

        await on_stream_ended(stream.host_id)
    except Exception:
        logger.warning("finalize_stream: user_status_cache güncelleme başarısız | stream_id=%s", stream.id, exc_info=True)
