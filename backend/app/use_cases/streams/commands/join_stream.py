from sqlalchemy import select
from sqlalchemy.orm import selectinload
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.exceptions import BadRequestException, ForbiddenException, NotFoundException
from app.core.logger import get_logger
from app.core.uow import AbstractUnitOfWork
from app.models.enums import StreamStatus
from app.models.stream import LiveStream, LiveStreamViewer
from app.models.user import User
from app.schemas.stream import JoinTokenOut
from app.services.edge_orchestrator import orchestrator
from app.use_cases.streams.stream_utils import make_livekit_token
from app.utils.redis_client import get_redis

logger = get_logger(__name__)


class JoinStreamCommand:
    def __init__(self, uow: AbstractUnitOfWork):
        self.uow = uow

    async def execute(self, stream_id: int, user: User) -> JoinTokenOut:
        from app.services.moderation_service import kick_key

        async with self.uow:
            result = await self.uow.session.execute(
                select(LiveStream)
                .options(selectinload(LiveStream.host))
                .where(LiveStream.id == stream_id)
            )
            stream = result.scalar_one_or_none()

            if not stream or stream.status != StreamStatus.LIVE:
                raise NotFoundException(code="STREAM_NOT_FOUND")

            if stream.host_id == user.id:
                raise ForbiddenException(code="SELF_STREAM_JOIN_FORBIDDEN")

            redis = await get_redis()
            if await redis.sismember(kick_key(stream_id), str(user.id)):
                raise ForbiddenException(code="STREAM_ACCESS_FORBIDDEN")

            # Relay aktifse izleyici relay node'una, değilse source node'una yönlenir (Kural 2)
            endpoint = await orchestrator.resolve_stream_endpoint(stream)
            token = make_livekit_token(endpoint["room_name"], user, can_publish=False)
            if not endpoint["livekit_url"]:
                logger.error("[JoinStream] Yayının livekit_url'i yok! stream_id=%s", stream.id)
                raise BadRequestException(code="STREAM_NODE_MISSING")
            node_url = endpoint["livekit_url"]
            room_name = endpoint["room_name"]

            await self.uow.session.execute(
                pg_insert(LiveStreamViewer)
                .values(stream_id=stream_id, user_id=user.id)
                .on_conflict_do_update(index_elements=["stream_id", "user_id"], set_={"left_at": None})
            )

            return JoinTokenOut(
                stream_id=stream.id,
                room_name=room_name,
                livekit_url=node_url,
                token=token,
                title=stream.title,
                category=stream.category,
                host_username=stream.host.username,
                host_livekit_identity=str(stream.host_id),
            )
