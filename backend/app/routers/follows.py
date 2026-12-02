import asyncio
from typing import Optional

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy import update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BadRequestException, ConflictException, ForbiddenException, NotFoundException
from app.core.read_cache import invalidate_user_profile_cache
from app.core.uow import SqlAlchemyUnitOfWork
from app.database import get_db, get_uow
from app.models.enums import UserStatus
from app.models.follow import Follow
from app.models.message_thread import MessageThread
from app.models.user import User
from app.services.relationship_service import RelationshipStateService
from app.use_cases.follows.queries.get_followers_query import GetFollowersQuery
from app.use_cases.follows.queries.get_following_query import GetFollowingQuery
from app.utils.auth import bearer_scheme, decode_token, get_current_user

router = APIRouter(prefix="/api/follows", tags=["follows"])


async def _optional_user(
    credentials=Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User | None:
    if not credentials:
        return None
    user_id = decode_token(credentials.credentials)
    if not user_id:
        return None
    result = await db.execute(select(User).where(User.id == user_id, User.status == UserStatus.ACTIVE))
    return result.scalar_one_or_none()


@router.get("/requests")
async def get_follow_requests(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rows = await db.execute(
        select(User)
        .join(Follow, Follow.follower_id == User.id)
        .where(Follow.followed_id == current_user.id, Follow.status == "pending", User.status == UserStatus.ACTIVE)
        .order_by(Follow.created_at.desc())
    )
    users = rows.scalars().all()
    return [
        {
            "id": u.id,
            "username": u.username,
            "full_name": u.full_name,
            "profile_image_thumb_url": u.profile_image_thumb_url,
        }
        for u in users
    ]


@router.get("/requests/sent")
async def get_sent_follow_requests(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rows = await db.execute(
        select(User)
        .join(Follow, Follow.followed_id == User.id)
        .where(Follow.follower_id == current_user.id, Follow.status == "pending", User.status == UserStatus.ACTIVE)
        .order_by(Follow.created_at.desc())
    )
    users = rows.scalars().all()
    return [
        {
            "id": u.id,
            "username": u.username,
            "full_name": u.full_name,
            "profile_image_thumb_url": u.profile_image_thumb_url,
        }
        for u in users
    ]


@router.post("/{user_id}")
async def follow_user(
    user_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if user_id == current_user.id:
        raise ForbiddenException(code="SELF_FOLLOW_FORBIDDEN")

    target = await db.scalar(select(User).where(User.id == user_id, User.status == UserStatus.ACTIVE))
    if not target:
        raise NotFoundException(code="USER_NOT_FOUND")

    existing = await db.scalar(
        select(Follow).where(Follow.follower_id == current_user.id, Follow.followed_id == user_id)
    )
    if existing:
        raise ConflictException(code="ALREADY_FOLLOWING")

    status = "pending" if target.is_private else "accepted"
    follow = Follow(follower_id=current_user.id, followed_id=user_id, status=status)
    db.add(follow)
    if status == "accepted":
        await db.execute(sa_update(User).where(User.id == user_id).values(follower_count=User.follower_count + 1))
    await db.commit()

    asyncio.create_task(invalidate_user_profile_cache(target.username))
    asyncio.create_task(invalidate_user_profile_cache(current_user.username))

    # Public hesap: follow anında "accepted" — relationship state değişti
    if status == "accepted":
        state = await RelationshipStateService.recompute_and_cache(current_user.id, user_id, db)
        RelationshipStateService.broadcast(state)

    from app.routers.notifications import push_notification

    if status == "pending":
        asyncio.create_task(
            push_notification(
                user_id=user_id,
                notif={
                    "type": "follow_request",
                    "i18n": {
                        "title_key": "notifFollowRequestTitle",
                        "title_params": {"username": current_user.username},
                    },
                    "body": current_user.username,
                    "related_id": current_user.id,
                    "sender_username": current_user.username,
                },
                pref_key="follows",
            )
        )
    else:
        asyncio.create_task(
            push_notification(
                user_id=user_id,
                notif={
                    "type": "follow",
                    "i18n": {
                        "title_key": "notifFollow",
                        "title_params": {"username": current_user.username},
                    },
                    "body": current_user.username,
                    "related_id": current_user.id,
                    "sender_username": current_user.username,
                },
                pref_key="follows",
            )
        )

    return {"ok": True, "status": status}


@router.delete("/{user_id}")
async def unfollow_user(
    user_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    follow = await db.scalar(select(Follow).where(Follow.follower_id == current_user.id, Follow.followed_id == user_id))
    if not follow:
        raise NotFoundException(code="FOLLOW_RECORD_NOT_FOUND")
    target = await db.get(User, user_id)
    if follow.status == "accepted":
        await db.execute(
            sa_update(User)
            .where(User.id == user_id, User.follower_count > 0)
            .values(follower_count=User.follower_count - 1)
        )
    await db.delete(follow)
    await db.commit()

    state = await RelationshipStateService.recompute_and_cache(current_user.id, user_id, db)
    RelationshipStateService.broadcast(state)
    if target:
        asyncio.create_task(invalidate_user_profile_cache(target.username))
    asyncio.create_task(invalidate_user_profile_cache(current_user.username))

    return {"ok": True}


@router.get("/{user_id}/followers")
async def get_followers(
    user_id: int,
    current_user: User | None = Depends(_optional_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    return await GetFollowersQuery(uow).execute(user_id, current_user)


@router.get("/{user_id}/following")
async def get_following(
    user_id: int,
    current_user: User | None = Depends(_optional_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    return await GetFollowingQuery(uow).execute(user_id, current_user)


@router.post("/{follower_id}/accept")
async def accept_follow_request(
    follower_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    follow = await db.scalar(
        select(Follow).where(
            Follow.follower_id == follower_id,
            Follow.followed_id == current_user.id,
            Follow.status == "pending",
        )
    )
    if not follow:
        raise NotFoundException(code="FOLLOW_REQUEST_NOT_FOUND")

    follow.status = "accepted"
    await db.execute(sa_update(User).where(User.id == current_user.id).values(follower_count=User.follower_count + 1))

    # Follow kabul edilince mesaj isteği de normal konuşmaya dönüşür
    user_a, user_b = min(follower_id, current_user.id), max(follower_id, current_user.id)
    res = await db.execute(
        sa_update(MessageThread)
        .where(
            MessageThread.user_a_id == user_a,
            MessageThread.user_b_id == user_b,
            MessageThread.status == "pending",
        )
        .values(status="accepted")
    )
    await db.commit()

    if res.rowcount > 0:
        from app.utils.redis_client import get_redis

        _redis = await get_redis()
        await _redis.eval(
            """
            local cur = redis.call('get', KEYS[1])
            if cur and tonumber(cur) > 0 then
                return redis.call('decr', KEYS[1])
            else
                redis.call('set', KEYS[1], 0)
                return 0
            end
            """,
            1,
            f"msg:unread:request:{current_user.id}",
        )

    state = await RelationshipStateService.recompute_and_cache(follower_id, current_user.id, db)
    RelationshipStateService.broadcast(state)
    follower = await db.get(User, follower_id)
    if follower:
        asyncio.create_task(invalidate_user_profile_cache(follower.username))
    asyncio.create_task(invalidate_user_profile_cache(current_user.username))

    from app.routers.notifications import push_notification

    asyncio.create_task(
        push_notification(
            user_id=follower_id,
            notif={
                "type": "follow_accepted",
                "i18n": {
                    "title_key": "notifFollowAcceptedTitle",
                    "title_params": {"username": current_user.username},
                },
                "body": current_user.username,
                "related_id": current_user.id,
                "sender_username": current_user.username,
            },
            pref_key="follows",
        )
    )

    return {"ok": True}


@router.post("/{follower_id}/reject")
async def reject_follow_request(
    follower_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    follow = await db.scalar(
        select(Follow).where(
            Follow.follower_id == follower_id,
            Follow.followed_id == current_user.id,
            Follow.status == "pending",
        )
    )
    if not follow:
        raise NotFoundException(code="FOLLOW_REQUEST_NOT_FOUND")

    await db.delete(follow)
    await db.commit()

    state = await RelationshipStateService.recompute_and_cache(follower_id, current_user.id, db)
    RelationshipStateService.broadcast(state)
    follower = await db.get(User, follower_id)
    if follower:
        asyncio.create_task(invalidate_user_profile_cache(follower.username))
    asyncio.create_task(invalidate_user_profile_cache(current_user.username))

    return {"ok": True}
