"""
Moderasyon servisi — iş mantığını router'dan ayırır.

ModerationService sınıfı; mute/unmute/kick/promote/demote gibi tüm
moderasyon işlemlerini, Redis state yönetimini, Pub/Sub event
yayınlarını ve LiveKit katılımcı çıkarma işlemlerini yönetir.

Dependency Injection:
    db: AsyncSession — constructor üzerinden alınır

Redis key fonksiyonları (mute_key, kick_key, mod_key) ve MOD_CHANNEL
sabiti bu modülde tanımlanır; diğer modüller buradan import eder.

Hata Yönetimi:
    İş kuralları → BadRequest / Forbidden / NotFound (HTTP exception)
    LiveKit hataları → logger.warning (non-critical, işlem yine de tamamlanır)
"""

import json

import aiohttp
from livekit.api.room_service import RoomParticipantIdentity, RoomService
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.constants import ws_types as WS
from app.core.exceptions import ForbiddenException, NotFoundException
from app.core.logger import get_logger
from app.models.stream import LiveStream
from app.models.user import User
from app.utils.redis_client import get_redis

logger = get_logger(__name__)

# ── Sabitler ─────────────────────────────────────────────────────────────────
MOD_CHANNEL = "moderation_broadcast"
_TTL = 86_400  # 24 saat


# ── Redis key yardımcıları (diğer modüller buradan import eder) ───────────────
def mute_key(stream_id: int) -> str:
    return f"stream:{stream_id}:muted"


def kick_key(stream_id: int) -> str:
    return f"stream:{stream_id}:kicked"


def mod_key(stream_id: int) -> str:
    return f"stream:{stream_id}:mods"


# ── Pub/Sub yardımcısı ───────────────────────────────────────────────────────
async def publish_mod_event(
    stream_id: int,
    event_type: str,
    target_user_id: int,
    **extra,
) -> None:
    """Tüm worker'lara moderasyon eventi yayınla (Redis Stream üzerinden).

    extra kwargs payload'a düz olarak eklenir (örn: username=, promoted_by=).
    """
    from app.core.stream_listener import STREAM_MAXLEN

    redis = await get_redis()
    data = json.dumps(
        {
            "_stream_id": stream_id,
            "type": event_type,
            "user_id": target_user_id,
            **extra,
        }
    )
    await redis.xadd(MOD_CHANNEL, {"data": data}, maxlen=STREAM_MAXLEN, approximate=True)


# ── LiveKit yardımcısı ───────────────────────────────────────────────────────
async def remove_from_livekit(room_name: str, user_id: int, livekit_url: str | None = None) -> None:
    """Katılımcıyı LiveKit odasından zorla çıkar (non-critical)."""
    try:
        logger.info(
            "[MOD] LiveKit katılımcı çıkarılıyor | room=%s user_id=%s identity=%s",
            room_name,
            user_id,
            str(user_id),
        )
        if livekit_url:
            api_url = livekit_url
        else:
            from app.services.edge_orchestrator import ServiceType, orchestrator

            node = await orchestrator.allocate_node(ServiceType.MEDIA)
            api_url = node["livekit_url"]
        async with aiohttp.ClientSession() as session:
            svc = RoomService(session, api_url, settings.livekit_api_key, settings.livekit_api_secret)
            req = RoomParticipantIdentity()
            req.room = room_name
            req.identity = str(user_id)
            await svc.remove_participant(req)
        logger.info("[MOD] LiveKit katılımcı çıkarıldı | room=%s user_id=%s", room_name, user_id)
    except Exception as exc:
        logger.warning(
            "[MOD] LiveKit katılımcı çıkarılamadı | room=%s user_id=%s | %s",
            room_name,
            user_id,
            exc,
        )


# ── Servis sınıfı ────────────────────────────────────────────────────────────
class ModerationService:
    """
    Tüm moderasyon iş mantığını barındıran servis sınıfı.

    Kullanım:
        svc = ModerationService(db)
        result = await svc.mute(stream_id, body.username, current_user)
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    # ── Yardımcı: yetki doğrula + hedef kullanıcıyı bul ─────────────────────
    async def _resolve_actors(
        self,
        stream_id: int,
        username: str,
        current_user: User,
        *,
        host_only: bool = False,
    ) -> tuple[LiveStream, User]:
        """
        Yetki doğrula (host veya co-host) + hedef kullanıcıyı bul.

        host_only=True  → sadece yayın sahibi geçebilir (promote/demote gibi kritik işlemler).
        host_only=False → host VEYA Redis mods set'indeki co-host geçebilir.
        """
        stream_res = await self.db.execute(select(LiveStream).where(LiveStream.id == stream_id))
        stream = stream_res.scalar_one_or_none()
        if not stream or not stream.is_live:
            raise NotFoundException(code="STREAM_NOT_FOUND")

        is_host = stream.host_id == current_user.id

        if not is_host:
            if host_only:
                raise ForbiddenException(code="STREAM_HOST_ONLY")
            # Co-host kontrolü: Redis mods set'inde mi?
            redis = await get_redis()
            is_mod = await redis.sismember(mod_key(stream_id), str(current_user.id))
            if not is_mod:
                raise ForbiddenException(code="HOST_OR_MOD_REQUIRED")

        target_res = await self.db.execute(select(User).where(User.username == username))
        target = target_res.scalar_one_or_none()
        if not target:
            raise NotFoundException(code="USER_NOT_FOUND")
        if target.id == current_user.id:
            raise ForbiddenException(code="STREAM_MOD_SELF_FORBIDDEN")
        # Co-host, yayın sahibini hedef alamaz
        if not is_host and target.id == stream.host_id:
            raise ForbiddenException(code="STREAM_MOD_HOST_PROTECTED")

        return stream, target

    # ── Sistem Mute (Fraud / Shill Tespiti) ─────────────────────────────────
    async def system_mute(self, stream_id: int, user_id: int, reason: str) -> None:
        """Sistem tarafından tetiklenen mute (shill/fraud). WS event dahil.

        Manuel mute'dan farkı: DB session veya yetki doğrulaması gerektirmez;
        host_id referansı olmadan direkt çağrılabilir. shill_mute meta hash'e
        kayıt yazar → host unmute'u override edebilir.
        """
        redis = await get_redis()
        await redis.sadd(mute_key(stream_id), str(user_id))
        await redis.expire(mute_key(stream_id), _TTL)
        await redis.hset(f"shill_mute:{stream_id}", str(user_id), reason)
        await redis.expire(f"shill_mute:{stream_id}", _TTL)
        await publish_mod_event(stream_id, WS.MUTED, user_id, reason=reason, source="system")
        logger.warning(
            "[MOD] SYSTEM_MUTE | stream_id=%s user_id=%s reason=%s",
            stream_id,
            user_id,
            reason,
        )

    # ── Sustur ───────────────────────────────────────────────────────────────
    async def mute(self, stream_id: int, username: str, current_user: User) -> dict:
        _, target = await self._resolve_actors(stream_id, username, current_user)

        redis = await get_redis()
        await redis.sadd(mute_key(stream_id), str(target.id))
        await redis.expire(mute_key(stream_id), _TTL)

        await publish_mod_event(stream_id, WS.MUTED, target.id)
        logger.info(
            "[MOD] MUTE | stream_id=%s by=%s target=%s",
            stream_id,
            current_user.username,
            target.username,
        )
        return {"message": f"@{target.username} susturuldu"}

    # ── Susturmayı Kaldır ────────────────────────────────────────────────────
    async def unmute(self, stream_id: int, username: str, current_user: User) -> dict:
        _, target = await self._resolve_actors(stream_id, username, current_user)

        redis = await get_redis()
        await redis.srem(mute_key(stream_id), str(target.id))
        # Sistem (shill) mute meta kaydını da temizle — host override
        await redis.hdel(f"shill_mute:{stream_id}", str(target.id))

        await publish_mod_event(stream_id, WS.UNMUTED, target.id)
        logger.info(
            "[MOD] UNMUTE | stream_id=%s by=%s target=%s",
            stream_id,
            current_user.username,
            target.username,
        )
        return {"message": f"@{target.username} susturma kaldırıldı"}

    # ── Yayından At ──────────────────────────────────────────────────────────
    async def kick(self, stream_id: int, username: str, current_user: User) -> dict:
        stream, target = await self._resolve_actors(stream_id, username, current_user)

        redis = await get_redis()
        await redis.sadd(kick_key(stream_id), str(target.id))
        await redis.expire(kick_key(stream_id), _TTL)

        await publish_mod_event(stream_id, WS.KICKED, target.id)
        # LiveKit odasından zorla çıkar — stream'in atandığı node'u kullan
        await remove_from_livekit(stream.room_name, target.id, stream.livekit_url)
        logger.info(
            "[MOD] KICK | stream_id=%s by=%s target=%s",
            stream_id,
            current_user.username,
            target.username,
        )
        return {"message": f"@{target.username} yayından atıldı"}

    # ── Moderatör Ata ─────────────────────────────────────────────────────────
    async def promote(self, stream_id: int, username: str, current_user: User) -> dict:
        """İzleyiciyi Co-Host (moderatör) olarak atar. Sadece host çağırabilir."""
        _, target = await self._resolve_actors(stream_id, username, current_user, host_only=True)

        redis = await get_redis()
        await redis.sadd(mod_key(stream_id), str(target.id))
        await redis.expire(mod_key(stream_id), _TTL)

        await publish_mod_event(
            stream_id,
            WS.MOD_PROMOTED,
            target.id,
            username=target.username,
            promoted_by=current_user.username,
        )
        logger.info(
            "[MOD] PROMOTE | stream_id=%s by=%s target=%s",
            stream_id,
            current_user.username,
            target.username,
        )
        return {"message": f"@{target.username} moderatör yapıldı"}

    # ── Moderatörlüğü Geri Al ────────────────────────────────────────────────
    async def demote(self, stream_id: int, username: str, current_user: User) -> dict:
        """Kullanıcının moderatörlüğünü geri alır. Sadece host çağırabilir."""
        _, target = await self._resolve_actors(stream_id, username, current_user, host_only=True)

        redis = await get_redis()
        await redis.srem(mod_key(stream_id), str(target.id))

        await publish_mod_event(
            stream_id,
            WS.MOD_DEMOTED,
            target.id,
            username=target.username,
            demoted_by=current_user.username,
        )
        logger.info(
            "[MOD] DEMOTE | stream_id=%s by=%s target=%s",
            stream_id,
            current_user.username,
            target.username,
        )
        return {"message": f"@{target.username} moderatörlükten alındı"}

    # ── Moderatör Listesi ────────────────────────────────────────────────────
    async def list_mods(self, stream_id: int, current_user: User) -> dict:
        """Aktif moderatör listesini döndürür (tüm kimliği doğrulanmış izleyiciler görebilir)."""
        stream_res = await self.db.execute(
            select(LiveStream).where(
                LiveStream.id == stream_id,
                LiveStream.is_live == True,
            )
        )
        if not stream_res.scalar_one_or_none():
            raise NotFoundException(code="STREAM_NOT_FOUND")

        redis = await get_redis()
        mod_ids = await redis.smembers(mod_key(stream_id))
        return {"mod_user_ids": [int(x) for x in mod_ids]}

    # ── Moderasyon Durumu ────────────────────────────────────────────────────
    async def get_status(self, stream_id: int, current_user: User) -> dict:
        """Host için mevcut mute/kick/mods listelerini döndürür."""
        stream_res = await self.db.execute(select(LiveStream).where(LiveStream.id == stream_id))
        stream = stream_res.scalar_one_or_none()
        if not stream:
            raise NotFoundException(code="STREAM_NOT_FOUND")
        if stream.host_id != current_user.id:
            raise ForbiddenException(code="STREAM_HOST_ONLY")

        redis = await get_redis()
        muted_ids = await redis.smembers(mute_key(stream_id))
        kicked_ids = await redis.smembers(kick_key(stream_id))
        mod_ids = await redis.smembers(mod_key(stream_id))

        return {
            "muted_user_ids": [int(x) for x in muted_ids],
            "kicked_user_ids": [int(x) for x in kicked_ids],
            "mod_user_ids": [int(x) for x in mod_ids],
        }
