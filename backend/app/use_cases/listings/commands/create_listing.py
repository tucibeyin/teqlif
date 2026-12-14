
from app.constants.listing import VALID_CATEGORIES, VALID_CONDITIONS
from app.core.auto_mod import analyze_listing_text
from app.core.exceptions import BadRequestException, ContentPolicyException, ForbiddenException
from app.core.logger import fire_and_forget, get_logger
from app.core.uow import AbstractUnitOfWork
from app.models.enums import ListingStatus
from app.utils.media import owns_upload_url

logger = get_logger(__name__)

__all__ = ["VALID_CATEGORIES", "VALID_CONDITIONS"]


class CreateListingCommand:
    def __init__(self, uow: AbstractUnitOfWork):
        self.uow = uow

    async def execute(
        self,
        user_id: int,
        title: str,
        description: str | None = None,
        price: float | None = None,
        category: str = "other",
        subcategory: str | None = None,
        condition: str | None = None,
        province: str | None = None,
        district: str | None = None,
        location: str | None = None,
        extra_fields: dict | None = None,
        image_url: str | None = None,
        image_urls: list | None = None,
        thumbnail_url: str | None = None,
        video_url: str | None = None,
        video_thumbnail_url: str | None = None,
        username: str | None = None,
    ) -> dict:
        logger.info("[CreateListingCommand] İşlem başlatıldı | user_id=%s", user_id)

        _title = (title or "").strip()
        _desc = (description or "").strip()

        if not _title:
            raise BadRequestException(code="LISTING_TITLE_REQUIRED")

        if price is None or price <= 0:
            raise BadRequestException(code="INVALID_PRICE")

        _province = (province or "").strip()
        if not _province:
            raise BadRequestException(code="PROVINCE_REQUIRED")

        if analyze_listing_text(_title, _desc):
            raise ContentPolicyException()

        cat = category.strip().lower()
        if cat not in VALID_CATEGORIES:
            cat = "other"

        cond = condition.strip().lower() if condition else ""
        is_real_estate = cat == "real_estate"
        if not is_real_estate and (not cond or cond not in VALID_CONDITIONS):
            raise BadRequestException(code="INVALID_CONDITION")
        if is_real_estate:
            cond = cond if cond in VALID_CONDITIONS else ""

        # brand / model_name: extra_fields'den çıkar, arama indexleri için dedicated kolonlara yaz
        ef = extra_fields or {}
        brand = ef.get("brand")
        model_name = ef.get("model") or ef.get("model_name")

        # IDOR koruma: yalnızca bu kullanıcının yüklediği medya URL'leri kabul edilir
        for _url in (image_urls or []) + ([image_url] if image_url else []):
            if _url.startswith("/uploads/") and not owns_upload_url(_url, user_id):
                raise ForbiddenException(code="MEDIA_OWNERSHIP_VIOLATION")
        if video_url and video_url.startswith("/uploads/") and not owns_upload_url(video_url, user_id):
            raise ForbiddenException(code="MEDIA_OWNERSHIP_VIOLATION")

        # video_thumbnail_url: upload endpoint'ten gelir; yoksa video_url'den türet.
        if not video_thumbnail_url and video_url:
            video_thumbnail_url = f"{video_url.rsplit('.', 1)[0]}_vthumb.jpg"

        async with self.uow:
            listing_data = {
                "user_id": user_id,
                "title": _title,
                "description": _desc,
                "price": price,
                "category": cat,
                "subcategory": (subcategory or "").strip().lower() or None,
                "condition": cond or None,
                "province": _province,
                "district": (district or "").strip() or None,
                "location": (location or "").strip()
                or _province,  # Flutter'dan gelen location öncelikli; yoksa province
                "country_code": "TR",
                "extra_fields": ef or None,
                "brand": brand,
                "model_name": model_name,
                "image_url": image_url,
                "image_urls": image_urls or [],
                "thumbnail_url": thumbnail_url,
                "video_url": video_url,
                "video_thumbnail_url": video_thumbnail_url,
            }

            new_listing = await self.uow.listings.create(obj_in=listing_data)

        from app.core.event_bus import event_bus
        from app.core.events import ListingCreatedEvent

        event_bus.publish(
            ListingCreatedEvent(
                listing_id=new_listing.id,
                user_id=user_id,
                title=_title,
                category=cat,
                price=price,
            )
        )

        try:

            from app.services.feed.listing_cache_service import (
                build_listing_snapshot,
                cache_listing_snapshot,
                push_to_recent_feed_cache,
            )

            snapshot = build_listing_snapshot(new_listing)
            new_listing_id = new_listing.id
            new_listing_active = new_listing.status == ListingStatus.ACTIVE
            fire_and_forget(cache_listing_snapshot(snapshot))
            if new_listing_active:
                fire_and_forget(push_to_recent_feed_cache(new_listing_id))
        except Exception as e:
            logger.error("[CreateListingCommand] cache_listing hatası: %s", e)

        if username:
            from app.core.read_cache import invalidate_user_profile_cache
            fire_and_forget(invalidate_user_profile_cache(username))

        logger.info("[CreateListingCommand] Başarılı | listing_id=%s", new_listing.id)
        return {"id": new_listing.id, "status": "created"}
