from app.core.uow import AbstractUnitOfWork
from app.use_cases.chat.chat_utils import chat_key, publish_chat

"""
Chat servisi — Pub/Sub altyapısı ve mesaj iş mantığını router'dan ayırır.

İçerir:
  • chat_key / publish_chat — altyapı yardımcıları
  • chat_pubsub_listener / moderation_pubsub_listener — arka plan görevleri
  • ChatService — WebSocket bağlantısının iş mantığı operasyonları

Dependency Injection:
    ChatService'in hiçbir metodu `AsyncSession` almaz; tüm state Redis'te tutulur.
    DB doğrulaması (kullanıcı/stream lookup) WebSocket bağlantısı sırasında doğrudan
    AsyncSessionLocal ile chat.py'de yapılır (WS protokol akışına özel).

Hata Yönetimi:
    Altyapı hataları (viewer count, history) → logger.warning (non-critical, WS açık kalır)
    Mesaj işleme hataları → logger.warning (döngü devam eder)
"""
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


# ── Redis key ────────────────────────────────────────────────────────────────


# ── Pub/Sub yayın yardımcısı ─────────────────────────────────────────────────


# ── Viewer count ─────────────────────────────────────────────────────────────
_VIEWER_TTL = 48 * 3600  # 48 saat — yayın crash'lansa bile key otomatik silinir
_SYSTEM_JOIN_THRESHOLD = 50  # SRE-115: bu eşiğin üstünde system_join yayını bastırılır


# ── Stream dinleyicileri (arka plan görevleri) ───────────────────────────────


async def _dispatch_mod_event(data: dict) -> None:
    """Moderasyon event verisini ilgili WebSocket topic'lerine dağıtır."""
    stream_id = int(data["_stream_id"])
    user_id = int(data["user_id"])
    event_type = data["type"]
    logger.info(
        "[MOD PUBSUB] EVENT ALINDI | type=%s stream_id=%s user_id=%s",
        event_type,
        stream_id,
        user_id,
    )
    if event_type == WS.MOD_PROMOTED:
        await ws_manager.broadcast_local(
            f"chat:{stream_id}",
            {
                "type": WS.MOD_PROMOTED,
                "user_id": user_id,
                "username": data.get("username"),
                "promoted_by": data.get("promoted_by"),
            },
        )
        await ws_manager.broadcast_local(
            f"chat:{stream_id}:u{user_id}",
            {"type": WS.MOD_PROMOTED_SELF, "promoted_by": data.get("promoted_by")},
        )
    elif event_type == WS.MOD_DEMOTED:
        await ws_manager.broadcast_local(
            f"chat:{stream_id}",
            {
                "type": WS.MOD_DEMOTED,
                "user_id": user_id,
                "username": data.get("username"),
                "demoted_by": data.get("demoted_by"),
            },
        )
        await ws_manager.broadcast_local(
            f"chat:{stream_id}:u{user_id}",
            {"type": WS.MOD_DEMOTED_SELF, "demoted_by": data.get("demoted_by")},
        )
    else:
        await ws_manager.broadcast_local(
            f"chat:{stream_id}:u{user_id}",
            {"type": event_type},
        )


# ── Servis sınıfı ────────────────────────────────────────────────────────────
class ChatCommands:
    def __init__(self, uow=None):
        self.uow = uow

    """
    WebSocket chat bağlantısının iş mantığı operasyonlarını barındıran servis.

    DB bağımlılığı yoktur; tüm state Redis'te tutulur.
    WS protokol akışı (accept/close/receive döngüsü) chat.py router'ında kalır,
    business operasyonları (history, mute kontrolü, mesaj kalıcılığı) buraya taşınmıştır.

    Kullanım:
        svc = ChatService()
        history = await svc.load_history(stream_id)
        chat_msg = await svc.process_message(...)
    """

    # ── Bağlantı Başlangıcı ──────────────────────────────────────────────────
    async def load_history(self, stream_id: int) -> list:
        """Son _WS_HISTORY_LIMIT mesajı Redis'ten okur."""
        redis = await get_redis()
        history_raw = await redis.lrange(chat_key(stream_id), -_WS_HISTORY_LIMIT, -1)
        return [json.loads(m) for m in history_raw] if history_raw else []

    async def get_viewer_count(self, stream_id: int) -> int:
        """Redis'ten mevcut izleyici sayısını okur."""
        redis = await get_redis()
        count_raw = await redis.get(f"live:viewers:{stream_id}")
        return int(count_raw) if count_raw else 0

    async def get_mod_status(self, stream_id: int, user_id: int) -> bool:
        """Kullanıcının bu yayında moderatör olup olmadığını kontrol eder."""
        redis = await get_redis()
        return bool(await redis.sismember(mod_key(stream_id), str(user_id)))

    async def add_viewer(self, stream_id: int, room_name: str, username: str) -> int:
        """viewer_set'e ekler, yeni üyeyse sayacı artırır ve izleyici sayısını döner.

        sadd dönüş değeri kontrol edilir: kullanıcı zaten setteyse (yeniden bağlantı)
        INCR çalışmaz — sayaç şişmesi ve desenkronizasyon engellenir.
        Dönen count caller'ın system_join eşiği kararı ile VIEWER_COUNT
        mesajı için reuse edilebilir — ekstra Redis round-trip gerekmez.
        """
        try:
            redis = await get_redis()
            set_key = f"live:viewer_set:{stream_id}"
            cnt_key = f"live:viewers:{stream_id}"
            added = await redis.sadd(set_key, username)
            await redis.expire(set_key, _VIEWER_TTL)
            if added:
                count = await redis.incr(cnt_key)
            else:
                count_raw = await redis.get(cnt_key)
                count = int(count_raw) if count_raw else 1
            await redis.expire(cnt_key, _VIEWER_TTL)
            peak_key = f"live:peak_viewers:{stream_id}"
            peak_raw = await redis.get(peak_key)
            current_peak = int(peak_raw) if peak_raw else 0
            if count > current_peak:
                await redis.setex(peak_key, _VIEWER_TTL, count)
            await publish_chat(stream_id, {"type": WS.VIEWER_COUNT, "count": int(count)})
            return int(count)
        except Exception as exc:
            logger.warning("[CHAT] add_viewer başarısız | stream_id=%s | %s", stream_id, exc)
            return 0

    async def remove_viewer(self, stream_id: int, room_name: str, username: str) -> None:
        """viewer_set'ten çıkarır, gerçekten setteyse sayacı azaltır.

        srem dönüş değeri kontrol edilir: kullanıcı settede yoksa (örn. çift
        disconnect) DECR çalışmaz — negatif sayaca ve desenkronizasyona engel olur.
        """
        try:
            redis = await get_redis()
            set_key = f"live:viewer_set:{stream_id}"
            cnt_key = f"live:viewers:{stream_id}"
            removed = await redis.srem(set_key, username)
            await redis.expire(set_key, _VIEWER_TTL)
            if removed:
                count = await redis.decr(cnt_key)
                if count < 0:
                    await redis.set(cnt_key, 0)
                    count = 0
            else:
                count_raw = await redis.get(cnt_key)
                count = int(count_raw) if count_raw else 0
            await redis.expire(cnt_key, _VIEWER_TTL)
            await publish_chat(stream_id, {"type": WS.VIEWER_COUNT, "count": int(count)})
        except Exception as exc:
            logger.warning("[CHAT] remove_viewer başarısız | stream_id=%s | %s", stream_id, exc)

    # ── Shadowban cache yardımcısı ────────────────────────────────────────────
    async def is_shadowbanned(self, user_id: int) -> bool:
        """
        Kullanıcının shadowban durumunu Redis cache'den okur.
        Cache'de yoksa DB'den çekip 5 dakika boyunca cache'ler.
        """
        redis = await get_redis()
        cache_key = f"shadowban:{user_id}"
        cached = await redis.get(cache_key)
        if cached is not None:
            return cached == b"1" or cached == "1"

        async with AsyncSessionLocal() as db:
            result = await db.execute(select(User.is_shadowbanned).where(User.id == user_id))
            row = result.scalar_one_or_none()
            banned = bool(row) if row is not None else False

        await redis.set(cache_key, "1" if banned else "0", ex=300)
        return banned

    # ── Mesaj İşle ───────────────────────────────────────────────────────────
    async def _check_muted(self, redis, stream_id: int, user_id: int) -> bool:
        """Kullanıcının bu yayında mute'lu olup olmadığını kontrol eder."""
        return bool(await redis.sismember(mute_key(stream_id), str(user_id)))

    async def _apply_content_filters(self, user_id: int, content: str) -> bool:
        """Shadowban veya küfür içeriyorsa True (mesaj gizlenecek) döner."""
        if await self.is_shadowbanned(user_id):
            return True
        return analyze_text_all(content)

    async def _build_message_obj(
        self,
        redis,
        stream_id: int,
        user_id: int,
        username: str,
        profile_image_url: str | None,
        content: str,
        is_host: bool,
        is_hidden: bool,
    ) -> dict:
        """Mesaj sözlüğünü oluşturur; moderatör rozetini Redis'ten kontrol eder."""
        is_mod = bool(await redis.sismember(mod_key(stream_id), str(user_id)))
        return {
            "type": WS.MESSAGE,
            "id": str(uuid.uuid4())[:8],
            "username": username,
            "profile_image_url": profile_image_url,
            "content": content,
            "created_at": datetime.now(UTC).isoformat(),
            "is_mod": is_mod,
            "is_host": is_host,
            "is_hidden": is_hidden,
        }

    async def _persist_and_publish(self, redis, stream_id: int, chat_msg: dict, username: str) -> None:
        """Mesajı Redis'e kaydeder; gizli değilse Pub/Sub ile yayınlar."""
        key = chat_key(stream_id)
        await redis.rpush(key, json.dumps(chat_msg))
        await redis.ltrim(key, -_REPLAY_PERSIST_LIMIT, -1)
        await redis.expire(key, 24 * 3600)

        if not chat_msg["is_hidden"]:
            await publish_chat(stream_id, chat_msg)
            logger.info("[CHAT] stream_id=%s user=%s | mesaj gönderildi", stream_id, username)
        else:
            logger.info(
                "[CHAT] stream_id=%s user=%s | ghost mesaj (shadowban veya küfür)",
                stream_id,
                username,
            )

    async def process_message(
        self,
        stream_id: int,
        user_id: int,
        username: str,
        profile_image_url: str | None,
        is_host: bool,
        content: str,
    ) -> dict | None:
        """
        Mesajı işler: mute → shadowban/auto-mod → mod rozeti → Redis → broadcast.

        Dönüş değerleri:
          None        → kullanıcı mute'lu (caller "muted" hatası gönderir)
          dict        → mesaj (is_hidden=True ise ghost; caller sadece gönderene yollar)
        """
        redis = await get_redis()

        if await self._check_muted(redis, stream_id, user_id):
            return None

        # Chat hız sınırı: 10 saniyede 5 mesaj
        if not await check_chat_rate_limit(str(user_id)):
            logger.info("[CHAT RATE] Limit aşıldı | stream_id=%s user_id=%s", stream_id, user_id)
            return {"type": "error", "code": "rate_limited", "is_rate_limited": True}

        is_hidden = await self._apply_content_filters(user_id, content)
        chat_msg = await self._build_message_obj(
            redis, stream_id, user_id, username, profile_image_url, content, is_host, is_hidden
        )
        await self._persist_and_publish(redis, stream_id, chat_msg, username)
        return chat_msg
