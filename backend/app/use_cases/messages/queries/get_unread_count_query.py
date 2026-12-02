from sqlalchemy import func, select

from app.core.uow import AbstractUnitOfWork
from app.models.message import DirectMessage


class GetUnreadCountQuery:
    def __init__(self, uow: AbstractUnitOfWork):
        self.uow = uow

    async def execute(self, uid: int) -> int:
        result = await self.uow.session.execute(
            select(func.count()).where(
                DirectMessage.receiver_id == uid,
                not DirectMessage.is_read,
                not DirectMessage.is_shadowbanned,
                not DirectMessage.deleted_for_receiver,
            )
        )
        return result.scalar_one()
