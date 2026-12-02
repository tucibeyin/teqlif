import json

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ForbiddenException, NotFoundException
from app.database import get_db
from app.models.enums import ListingStatus
from app.models.favorite import Favorite
from app.models.like import ListingLike
from app.models.listing import Listing
from app.models.user import User
from app.services.like_service import LikeService
from app.utils.auth import get_current_user

router = APIRouter(prefix="/api/favorites", tags=["favorites"])


def _listing_dict(lst: Listing, u: User, likes_count: int = 0, is_liked: bool = False) -> dict:
    raw = lst.image_urls
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            raw = []
    image_urls = raw if isinstance(raw, list) else []
    return {
        "id": lst.id,
        "title": lst.title,
        "description": lst.description,
        "price": lst.price,
        "category": lst.category,
        "location": lst.location,
        "image_url": lst.image_url,
        "image_urls": image_urls,
        "created_at": lst.created_at.isoformat() if lst.created_at else None,
        "status": lst.status.value,
        "user": {"id": u.id, "username": u.username, "full_name": u.full_name},
        "likes_count": likes_count,
        "is_liked": True,
        "is_favorited": True,
    }


@router.get("")
async def get_favorites(
    current_user: User = Depends(get_current_user),
    limit: int = Query(20, ge=1, le=50),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(Listing, User, Favorite)
            .join(Favorite, Favorite.listing_id == Listing.id)
            .join(User, User.id == Listing.user_id)
            .where(Favorite.user_id == current_user.id, Listing.status != ListingStatus.DELETED)
            .order_by(Favorite.created_at.desc(), Favorite.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()

    if not rows:
        return []

    listing_ids = [lst.id for lst, _, _ in rows]

    like_counts, liked_set = await LikeService.batch_listing_likes(db, listing_ids, current_user.id)

    return [_listing_dict(lst, u, likes_count=like_counts.get(lst.id, 0), is_liked=lst.id in liked_set) for lst, u, _ in rows]


@router.get("/{listing_id}")
async def check_favorite(
    listing_id: int, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    fav = await db.scalar(
        select(Favorite).where(Favorite.user_id == current_user.id, Favorite.listing_id == listing_id)
    )
    return {"is_favorited": fav is not None}


@router.post("/{listing_id}")
async def add_favorite(
    listing_id: int, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    listing = await db.scalar(select(Listing).where(Listing.id == listing_id, Listing.status != ListingStatus.DELETED))
    if not listing:
        raise NotFoundException(code="LISTING_NOT_FOUND")
    if listing.user_id == current_user.id:
        raise ForbiddenException(code="SELF_FAVORITE_FORBIDDEN")
    existing_fav = await db.scalar(
        select(Favorite).where(Favorite.user_id == current_user.id, Favorite.listing_id == listing_id)
    )
    existing_like = await db.scalar(
        select(ListingLike).where(ListingLike.user_id == current_user.id, ListingLike.listing_id == listing_id)
    )
    if not existing_fav:
        db.add(Favorite(user_id=current_user.id, listing_id=listing_id))
    if not existing_like:
        db.add(ListingLike(user_id=current_user.id, listing_id=listing_id))
    try:
        await db.commit()
    except IntegrityError:
        # Çift tıklama yarışında kayıt zaten eklendi — başarı sayılır
        await db.rollback()
    try:
        from app.utils.redis_client import get_redis

        await (await get_redis()).delete(f"listing:engagement:{listing_id}")
    except Exception:
        pass
    return {"ok": True, "is_favorited": True, "is_liked": True}


@router.delete("/{listing_id}")
async def remove_favorite(
    listing_id: int, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    fav = await db.scalar(
        select(Favorite).where(Favorite.user_id == current_user.id, Favorite.listing_id == listing_id)
    )
    if fav:
        await db.delete(fav)
    await db.commit()
    try:
        from app.utils.redis_client import get_redis

        await (await get_redis()).delete(f"listing:engagement:{listing_id}")
    except Exception:
        pass
    return {"ok": True, "is_favorited": False}
