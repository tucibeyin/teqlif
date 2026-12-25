from sqlalchemy import select

from app.core.exceptions import NotFoundException
from app.core.uow import AbstractUnitOfWork
from app.models.message_thread import MessageThread
from app.services.relationship_service import RelationshipStateService
from app.utils.redis_client import get_redis


class DismissMessageRequestCommand:
    """Pending mesaj isteğini hard-delete eder — thread silinir, relationship null'a döner.

    Decline'dan farkı: gönderen tekrar mesaj isteği gönderebilir.
    """

    def __init__(self, uow: AbstractUnitOfWork, session_factory=None):
        self.uow = uow
        self._session_factory = session_factory

    def _make_session(self):
        if self._session_factory is not None:
            return self._session_factory()
        from app.database import AsyncSessionLocal
        return AsyncSessionLocal()

    async def execute(self, uid: int, requester_id: int) -> None:
        user_a, user_b = min(uid, requester_id), max(uid, requester_id)

        async with self.uow:
            thread = await self.uow.session.scalar(
                select(MessageThread).where(
                    MessageThread.user_a_id == user_a,
                    MessageThread.user_b_id == user_b,
                    MessageThread.status == "pending",
                )
            )
            if not thread:
                raise NotFoundException(code="MESSAGE_REQUEST_NOT_FOUND")

            await self.uow.session.delete(thread)

        # Thread silinince unread request sayacını düşür
        redis = await get_redis()
        await redis.decr(f"msg:unread:request:{uid}")

        # Commit sonrası recompute — thread null olduğu için state "no thread" döner
        async with self._make_session() as rel_session:
            state = await RelationshipStateService.recompute_and_cache(user_a, user_b, rel_session)
        RelationshipStateService.broadcast(state)
