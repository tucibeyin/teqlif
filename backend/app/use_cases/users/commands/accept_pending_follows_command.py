from sqlalchemy import and_, or_, select
from sqlalchemy import update as sa_update

from app.models.follow import Follow
from app.models.message_thread import MessageThread


class AcceptPendingFollowsCommand:
    """Kullanıcı private→public geçişinde tüm pending follow'ları kabul eder.

    İlgili pending message thread'leri accepted'e çeker ve her çift için
    relationship_changed WS event'i yayar.
    """

    def __init__(self, session_factory=None):
        self._session_factory = session_factory

    def _make_session(self):
        if self._session_factory is not None:
            return self._session_factory()
        from app.database import AsyncSessionLocal
        return AsyncSessionLocal()

    async def execute(self, user_id: int) -> None:
        from app.services.relationship_service import RelationshipStateService
        from app.utils.redis_client import get_redis

        async with self._make_session() as session:
            rows = await session.execute(
                select(Follow.follower_id).where(
                    Follow.followed_id == user_id,
                    Follow.status == "pending",
                )
            )
            follower_ids = [row[0] for row in rows.all()]
            if not follower_ids:
                return

            await session.execute(
                sa_update(Follow)
                .where(Follow.followed_id == user_id, Follow.status == "pending")
                .values(status="accepted")
            )

            pending_threads_result = await session.execute(
                select(MessageThread).where(
                    or_(
                        and_(MessageThread.user_a_id == user_id, MessageThread.user_b_id.in_(follower_ids)),
                        and_(MessageThread.user_b_id == user_id, MessageThread.user_a_id.in_(follower_ids)),
                    ),
                    MessageThread.status == "pending",
                    MessageThread.initiator_id != user_id,
                )
            )
            pending_threads = pending_threads_result.scalars().all()
            for t in pending_threads:
                t.status = "accepted"

            await session.commit()

            if pending_threads:
                redis = await get_redis()
                await redis.decrby(f"msg:unread:request:{user_id}", len(pending_threads))

            for follower_id in follower_ids:
                ua, ub = min(follower_id, user_id), max(follower_id, user_id)
                state = await RelationshipStateService.recompute_and_cache(ua, ub, session)
                RelationshipStateService.broadcast(state)
