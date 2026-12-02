import asyncio
import json
import uuid
from datetime import UTC, datetime, timezone

from sqlalchemy import select

from app.constants import ws_types as WS
from app.core.auto_mod import analyze_text_all, auto_mod
from app.core.logger import get_logger
from app.core.rate_limit import check_chat_rate_limit
from app.core.ws_manager import safe_send_json, ws_manager
from app.database import AsyncSessionLocal
from app.models.user import User
from app.services.moderation_service import MOD_CHANNEL, mod_key, mute_key
from app.utils.redis_client import get_redis

logger = get_logger(__name__)

_CHAT_CHANNEL = "chat_broadcast"
_WS_HISTORY_LIMIT = 50  # canlı yayına yeni bağlanan izleyiciye gönderilir — değişmez
_REPLAY_PERSIST_LIMIT = 2000  # Redis LTRIM tavanı; yalnızca replay dump için kullanılır
_MAX_HISTORY = _WS_HISTORY_LIMIT  # geriye dönük uyumluluk


def chat_key(stream_id: int) -> str:
    return f"chat:{stream_id}:messages"


async def publish_chat(stream_id: int, payload: dict) -> None:
    await ws_manager.publish(_CHAT_CHANNEL, f"chat:{stream_id}", payload)


async def chat_announcement(
    stream_id: int,
    announcement_type: str,
    payload: dict,
    *,
    persist: bool = True,
) -> None:
    """Tüm sistem duyurularının tek giriş noktası. announcement_type örnekleri:
    'auction_winner', 'bin_accepted', 'ds_purchase'
    """
    msg = {
        "type": WS.ANNOUNCEMENT,
        "id": str(uuid.uuid4())[:8],
        "announcement_type": announcement_type,
        "payload": payload,
        "created_at": datetime.now(UTC).isoformat(),
    }
    if persist:
        redis = await get_redis()
        await redis.rpush(chat_key(stream_id), json.dumps(msg))
        await redis.ltrim(chat_key(stream_id), -_REPLAY_PERSIST_LIMIT, -1)
        await redis.expire(chat_key(stream_id), 24 * 3600)
    await publish_chat(stream_id, msg)


async def chat_pubsub_listener() -> None:
    from app.core.stream_listener import stream_listener

    async def _on_message(data: dict) -> None:
        topic = data.pop("_topic")
        asyncio.create_task(ws_manager.broadcast_local(topic, data))

    await stream_listener(_CHAT_CHANNEL, _on_message)


async def moderation_pubsub_listener() -> None:
    from app.core.stream_listener import stream_listener

    async def _on_message(data: dict) -> None:
        await _dispatch_mod_event(data)

    await stream_listener(MOD_CHANNEL, _on_message)


async def _dispatch_mod_event(data: dict) -> None:
    sid = data.pop("_stream_id", None)
    if not sid:
        return
    await ws_manager.broadcast_local(f"chat:{sid}", data)
