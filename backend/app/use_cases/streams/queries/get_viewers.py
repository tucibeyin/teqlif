from sqlalchemy import select

from app.core.exceptions import ForbiddenException, NotFoundException
from app.core.uow import AbstractUnitOfWork
from app.models.enums import StreamStatus
from app.models.stream import LiveStream
from app.models.user import User
from app.services.moderation_service import mute_key
from app.utils.redis_client import get_redis


class GetViewersQuery:
    def __init__(self, uow: AbstractUnitOfWork):
        self.uow = uow

    async def execute(self, stream_id: int, user: User) -> dict:
        result = await self.uow.session.execute(select(LiveStream).where(LiveStream.id == stream_id))
        stream = result.scalar_one_or_none()
        if not stream or stream.status != StreamStatus.LIVE:
            raise NotFoundException(code="STREAM_NOT_FOUND")
        if stream.host_id != user.id:
            raise ForbiddenException(code="HOST_ONLY_VIEW")

        redis = await get_redis()
        members = await redis.smembers(f"live:viewer_set:{stream_id}")
        muted_ids = await redis.smembers(mute_key(stream_id))

        muted_usernames: set[str] = set()
        if muted_ids:
            try:
                uid_ints = [int(uid) for uid in muted_ids]
                rows = await self.uow.session.execute(select(User.id, User.username).where(User.id.in_(uid_ints)))
                muted_usernames = {row.username for row in rows.all()}
            except Exception:
                pass

        all_usernames = list(members)
        user_data: dict[str, dict] = {}
        if all_usernames:
            try:
                profile_rows = await self.uow.session.execute(
                    select(User.id, User.username, User.full_name, User.profile_image_thumb_url)
                    .where(User.username.in_(all_usernames))
                )
                for row in profile_rows.all():
                    user_data[row.username] = {
                        "user_id": row.id,
                        "full_name": row.full_name,
                        "profile_image_thumb_url": row.profile_image_thumb_url,
                    }
            except Exception:
                pass

        viewers = [
            {
                "user_id": user_data.get(uname, {}).get("user_id"),
                "username": uname,
                "full_name": user_data.get(uname, {}).get("full_name"),
                "profile_image_thumb_url": user_data.get(uname, {}).get("profile_image_thumb_url"),
                "is_muted": uname in muted_usernames,
            }
            for uname in sorted(members)
        ]
        return {"viewers": viewers}
