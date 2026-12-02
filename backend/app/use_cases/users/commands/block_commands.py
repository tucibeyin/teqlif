from sqlalchemy import select

from app.core.exceptions import ForbiddenException, NotFoundException
from app.core.logger import get_logger
from app.core.uow import AbstractUnitOfWork
from app.database import AsyncSessionLocal
from app.models.block import UserBlock
from app.models.user import User
from app.schemas.block import BlockStatusOut
from app.services.relationship_service import RelationshipStateService

logger = get_logger(__name__)


class BlockUserCommand:
    def __init__(self, uow: AbstractUnitOfWork):
        self.uow = uow

    async def execute(self, username: str, current_user: User) -> BlockStatusOut:
        target_id = None

        async with self.uow:
            target = await self.uow.session.scalar(select(User).where(User.username == username))
            if not target:
                raise NotFoundException(code="USER_NOT_FOUND")
            if target.id == current_user.id:
                raise ForbiddenException(code="SELF_BLOCK_FORBIDDEN")

            existing = await self.uow.session.scalar(
                select(UserBlock).where(
                    UserBlock.blocker_id == current_user.id,
                    UserBlock.blocked_id == target.id,
                )
            )
            if existing:
                return BlockStatusOut(target_username=username, is_blocked=True)

            self.uow.session.add(UserBlock(blocker_id=current_user.id, blocked_id=target.id))
            target_id = target.id

        logger.info("[USER] Kullanıcı engellendi | blocker=%s blocked=%s", current_user.username, username)

        async with AsyncSessionLocal() as rel_session:
            state = await RelationshipStateService.recompute_and_cache(current_user.id, target_id, rel_session)
        RelationshipStateService.broadcast(state)

        from app.core.task_queue import get_pool

        pool = get_pool()
        if pool:
            await pool.enqueue_job("clear_user_recommendations_cache_task", current_user.id)
            await pool.enqueue_job("clear_user_recommendations_cache_task", target_id)

        return BlockStatusOut(target_username=username, is_blocked=True)


class UnblockUserCommand:
    def __init__(self, uow: AbstractUnitOfWork):
        self.uow = uow

    async def execute(self, username: str, current_user: User) -> BlockStatusOut:
        target_id = None

        async with self.uow:
            target = await self.uow.session.scalar(select(User).where(User.username == username))
            if not target:
                raise NotFoundException(code="USER_NOT_FOUND")

            existing = await self.uow.session.scalar(
                select(UserBlock).where(
                    UserBlock.blocker_id == current_user.id,
                    UserBlock.blocked_id == target.id,
                )
            )
            if not existing:
                return BlockStatusOut(target_username=username, is_blocked=False)

            await self.uow.session.delete(existing)
            target_id = target.id

        logger.info("[USER] Kullanıcı engeli kaldırıldı | blocker=%s blocked=%s", current_user.username, username)

        async with AsyncSessionLocal() as rel_session:
            state = await RelationshipStateService.recompute_and_cache(current_user.id, target_id, rel_session)
        RelationshipStateService.broadcast(state)

        from app.core.task_queue import get_pool

        pool = get_pool()
        if pool:
            await pool.enqueue_job("clear_user_recommendations_cache_task", current_user.id)
            await pool.enqueue_job("clear_user_recommendations_cache_task", target_id)

        return BlockStatusOut(target_username=username, is_blocked=False)
