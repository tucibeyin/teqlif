import json

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import ForbiddenException, NotFoundException
from app.core.logger import get_logger
from app.models.enums import StreamStatus
from app.models.stream import LiveStream
from app.models.user import User
from app.schemas.stream import PeekTokenOut
from app.services.edge_orchestrator import orchestrator
from app.use_cases.streams.stream_utils import make_livekit_token
from app.utils.redis_client import get_redis

logger = get_logger(__name__)

_TOKEN_TTL = 90  # LiveKit token süresi içinde kalır; swipe hızı için yeterli


class PeekStreamQuery:
    """Viewer kaydı oluşturmadan ön-bağlantı tokeni döner.

    Swipe sırasında bir sonraki yayın için WebRTC handshake'i önceden başlatmak
    amacıyla kullanılır. DB'ye LiveStreamViewer yazmaz; yalnızca LiveKit token
    üretir. Token Redis'te _TOKEN_TTL sn cache'lenir — hızlı ardışık swipe'larda
    DB ve token üretim maliyeti sıfıra iner.
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    async def execute(self, stream_id: int, user: User) -> PeekTokenOut:
        from app.services.moderation_service import kick_key

        redis = await get_redis()
        cache_key = f"peek_token:{stream_id}:{user.id}"

        cached = await redis.get(cache_key)
        if cached:
            data = json.loads(cached)
            return PeekTokenOut(**data)

        result = await self.db.execute(
            select(LiveStream)
            .options(selectinload(LiveStream.host))
            .where(LiveStream.id == stream_id)
        )
        stream = result.scalar_one_or_none()

        if not stream or stream.status != StreamStatus.LIVE:
            raise NotFoundException(code="STREAM_NOT_FOUND")

        if stream.host_id == user.id:
            raise ForbiddenException(code="SELF_STREAM_JOIN_FORBIDDEN")

        if await redis.sismember(kick_key(stream_id), str(user.id)):
            raise ForbiddenException(code="STREAM_ACCESS_FORBIDDEN")

        endpoint = await orchestrator.resolve_stream_endpoint(stream)
        token = make_livekit_token(endpoint["room_name"], user, can_publish=False)

        out = PeekTokenOut(
            stream_id=stream.id,
            room_name=endpoint["room_name"],
            livekit_url=endpoint["livekit_url"],
            token=token,
            title=stream.title,
            category=stream.category,
            host_username=stream.host.username,
            host_livekit_identity=str(stream.host_id),
        )

        await redis.setex(cache_key, _TOKEN_TTL, json.dumps(out.model_dump()))
        return out
