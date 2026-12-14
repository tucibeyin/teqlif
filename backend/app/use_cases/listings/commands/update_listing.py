import json
from datetime import UTC, datetime
from typing import Any

from app.core.auto_mod import analyze_listing_text
from app.core.exceptions import BadRequestException, ContentPolicyException, ForbiddenException, NotFoundException
from app.core.logger import fire_and_forget, get_logger
from app.core.uow import AbstractUnitOfWork
from app.services import storage_service as storage
from app.use_cases.listings.commands.create_listing import VALID_CATEGORIES, VALID_CONDITIONS

logger = get_logger(__name__)

# Sentinel: parametre hiç gönderilmedi (None'dan ayırt etmek için)
_UNSET: Any = object()


def _parse_url_set(raw) -> set:
    if not raw:
        return set()
    if isinstance(raw, list):
        return set(raw)
    try:
        parsed = json.loads(raw)
        return set(parsed) if isinstance(parsed, list) else set()
    except (json.JSONDecodeError, TypeError):
        return set()


def _owns_upload_url(url: str, user_id: int) -> bool:
    """URL'nin bu kullanıcıya ait upload prefix'ini taşıyıp taşımadığını doğrular."""
    return url.startswith(f"/uploads/listings/{user_id}/")


def _derive_thumb_key(key: str) -> str:
    """abc123.jpg → abc123_thumb.jpg"""
    if "." not in key:
        return f"{key}_thumb.jpg"
    base, ext = key.rsplit(".", 1)
    thumb_ext = "jpg" if ext.lower() in ("jpg", "jpeg", "webp", "gif") else "png"
    return f"{base}_thumb.{thumb_ext}"


class UpdateListingCommand:
    """CQRS Command: Mevcut bir ilanı günceller."""

    def __init__(self, uow: AbstractUnitOfWork):
        self.uow = uow

    async def execute(
        self,
        listing_id: int,
        user_id: int,
        title: str | None = None,
        description: str | None = None,
        price: float | None = None,
        category: str | None = None,
        subcategory: str | None = None,
        condition: str | None = None,
        province: str | None = None,
        district: str | None = None,
        location: str | None = None,
        extra_fields: dict | None = None,
        image_urls: Any = _UNSET,  # list[str] | None | _UNSET ("iletilmedi" anlamı)
        image_url: Any = _UNSET,  # str | None | _UNSET
        thumbnail_url: Any = _UNSET,  # str | None | _UNSET
        video_url: Any = _UNSET,  # str | None | _UNSET
        video_thumbnail_url: Any = _UNSET,  # str | None | _UNSET
    ) -> dict:
        logger.info("[UpdateListingCommand] Başlatıldı | listing_id=%s user_id=%s", listing_id, user_id)

        if title is not None and not title.strip():
            raise BadRequestException(code="LISTING_TITLE_REQUIRED")

        if price is not None and price <= 0:
            raise BadRequestException(code="INVALID_PRICE")

        if category is not None and category.strip().lower() not in VALID_CATEGORIES:
            raise BadRequestException(code="INVALID_CATEGORY")

        if condition is not None:
            cond = condition.strip().lower()
            if cond not in VALID_CONDITIONS:
                raise BadRequestException(code="INVALID_CONDITION")

        if (title or description) and analyze_listing_text(title or "", description or ""):
            raise ContentPolicyException()

        files_to_delete: list[str] = []

        async with self.uow:
            listing = await self.uow.listings.get(listing_id)
            if not listing:
                raise NotFoundException(code="LISTING_NOT_FOUND")

            if listing.user_id != user_id:
                raise ForbiddenException(code="LISTING_UPDATE_FORBIDDEN")

            if title is not None:
                listing.title = title.strip()
            if description is not None:
                listing.description = description.strip()
            if price is not None:
                listing.price = price
            if category is not None:
                listing.category = category.strip().lower()
            if subcategory is not None:
                listing.subcategory = subcategory.strip().lower()
            if condition is not None:
                listing.condition = condition.strip().lower()
            if province is not None:
                listing.province = province.strip()
                listing.location = province.strip()  # backward compat
            if location is not None:
                listing.location = location.strip()
            if district is not None:
                listing.district = district.strip() or None
            if extra_fields is not None:
                listing.extra_fields = extra_fields or None
                # brand / model_name güncelle
                listing.brand = extra_fields.get("brand")
                listing.model_name = extra_fields.get("model") or extra_fields.get("model_name")

            # ── Medya alanları ─────────────────────────────────────────────────
            if image_urls is not _UNSET:
                old_url_set = _parse_url_set(listing.image_urls)
                new_list = list(image_urls) if image_urls else []
                new_url_set = set(new_list)
                # IDOR koruma: yalnızca bu kullanıcının yüklediği URL'ler eklenebilir
                for url in new_url_set - old_url_set:
                    if url.startswith("/uploads/") and not _owns_upload_url(url, user_id):
                        raise ForbiddenException(code="MEDIA_OWNERSHIP_VIOLATION")
                # Kaldırılan fotoğrafları MinIO'dan silinmek üzere işaretle
                for url in old_url_set - new_url_set:
                    if url.startswith("/uploads/"):
                        key = url[len("/uploads/") :]
                        files_to_delete.append(key)
                        files_to_delete.append(_derive_thumb_key(key))
                listing.image_urls = new_list or None
                # Kapak fotoğrafını güncelle (image_url ayrıca iletilmediyse)
                if image_url is _UNSET:
                    listing.image_url = new_list[0] if new_list else None

            if image_url is not _UNSET:
                listing.image_url = image_url

            if thumbnail_url is not _UNSET:
                listing.thumbnail_url = thumbnail_url

            if video_url is not _UNSET:
                old_video = listing.video_url
                # IDOR koruma: değiştiriliyorsa sahiplik doğrula
                if (
                    video_url is not None
                    and video_url != old_video
                    and video_url.startswith("/uploads/")
                    and not _owns_upload_url(video_url, user_id)
                ):
                    raise ForbiddenException(code="MEDIA_OWNERSHIP_VIOLATION")
                listing.video_url = video_url  # None = kaldır, str = güncelle
                if old_video and old_video != video_url and old_video.startswith("/uploads/"):
                    files_to_delete.append(old_video[len("/uploads/") :])
                # video_thumbnail_url iletilmediyse ve yeni video varsa, deterministik türet
                if video_thumbnail_url is _UNSET and video_url:
                    listing.video_thumbnail_url = f"{video_url.rsplit('.', 1)[0]}_vthumb.jpg"

            if video_thumbnail_url is not _UNSET:
                listing.video_thumbnail_url = video_thumbnail_url

            listing.updated_at = datetime.now(UTC)
            from app.services.feed.listing_cache_service import build_listing_snapshot

            _listing_snapshot = build_listing_snapshot(listing)

        # ── DB commit'ten sonra MinIO temizliği ────────────────────────────────
        for key in files_to_delete:
            try:
                await storage.delete_object(key)
                logger.debug("[UpdateListing] MinIO silindi: %s", key)
            except Exception as exc:
                logger.warning("[UpdateListing] MinIO silme başarısız: key=%s | %s", key, exc)

        try:
            from app.core.read_cache import invalidate_cache

            await invalidate_cache(f"listing:{listing_id}")
        except Exception:
            pass

        try:

            from app.services.feed.listing_cache_service import (
                cache_listing_snapshot,
                push_to_recent_feed_cache,
                remove_from_recent_feed_cache,
            )

            fire_and_forget(cache_listing_snapshot(_listing_snapshot))
            if _listing_snapshot.get("status") == "active":
                fire_and_forget(push_to_recent_feed_cache(_listing_snapshot["id"]))
            else:
                fire_and_forget(remove_from_recent_feed_cache(_listing_snapshot["id"]))
        except Exception as e:
            logger.error("[UpdateListingCommand] cache_listing hatası: %s", e)

        logger.info(
            "[UpdateListingCommand] Başarılı | listing_id=%s | silinen_dosya=%d", listing_id, len(files_to_delete)
        )
        return {"id": listing_id, "status": "updated"}
