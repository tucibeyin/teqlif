from app.core.exceptions import ForbiddenException, NotFoundException
from app.core.logger import fire_and_forget, get_logger
from app.core.uow import AbstractUnitOfWork
from app.models.enums import ListingStatus

logger = get_logger(__name__)


class DeleteListingCommand:
    """CQRS Command: Bir ilanı siler (soft delete)."""

    def __init__(self, uow: AbstractUnitOfWork):
        self.uow = uow

    async def execute(self, listing_id: int, user_id: int, username: str | None = None) -> dict:
        logger.info("[DeleteListingCommand] Başlatıldı | listing_id=%s user_id=%s", listing_id, user_id)

        async with self.uow:
            listing = await self.uow.listings.get(listing_id)
            if not listing or listing.status == ListingStatus.DELETED:
                logger.warning("[DeleteListingCommand] İlan bulunamadı veya silinmiş | listing_id=%s", listing_id)
                raise NotFoundException(code="LISTING_NOT_FOUND")

            if listing.user_id != user_id:
                logger.warning("[DeleteListingCommand] Yetkisiz erişim | listing_id=%s user_id=%s", listing_id, user_id)
                raise ForbiddenException(code="LISTING_DELETE_FORBIDDEN")

            listing.status = ListingStatus.DELETED

            try:

                from app.services.feed.listing_cache_service import invalidate_listing

                fire_and_forget(invalidate_listing(listing_id))
            except Exception as e:
                logger.error("[DeleteListingCommand] invalidate_listing hatası: %s", e)

            # TODO: EventBus publish ListingDeletedEvent

        try:
            from app.core.read_cache import invalidate_cache

            await invalidate_cache(f"listing:{listing_id}")
        except Exception:
            pass

        if username:
            from app.core.read_cache import invalidate_user_profile_cache
            fire_and_forget(invalidate_user_profile_cache(username))

        logger.info("[DeleteListingCommand] Başarılı | listing_id=%s", listing_id)
        return {"id": listing_id, "status": "deleted"}
