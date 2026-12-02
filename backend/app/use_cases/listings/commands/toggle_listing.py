import asyncio
from datetime import UTC, datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import delete, select
from sqlalchemy.sql import text

from app.core.exceptions import DatabaseException, InsufficientFundsException, NotFoundException
from app.core.logger import capture_exception, get_logger
from app.core.uow import AbstractUnitOfWork
from app.models.ad_campaign import AdCampaign
from app.models.enums import ListingStatus, StreamStatus
from app.models.listing import Listing
from app.models.listing_impression import ListingImpression
from app.models.teqlik_transaction import TeqlikTransaction
from app.models.user import User
from app.services import credit_service
from app.services.credit_service import CreditFeature
from app.services.subscription.tier import has_subscription
from app.utils.auth import invalidate_user_session_cache

logger = get_logger(__name__)


class ToggleListingCommand:
    """CQRS Command: Kullanıcı ilanını aktif veya pasif yapar."""

    def __init__(self, uow: AbstractUnitOfWork):
        self.uow = uow

    async def execute(self, listing_id: int, current_user: User) -> dict:
        logger.info("[ToggleListingCommand] Başlatıldı | listing_id=%s user_id=%s", listing_id, current_user.id)

        async with self.uow:
            result = await self.uow.session.execute(
                select(Listing).where(
                    Listing.id == listing_id,
                    Listing.user_id == current_user.id,
                    Listing.status != ListingStatus.DELETED,
                )
            )
            listing = result.scalar_one_or_none()

            if not listing:
                raise NotFoundException(code="LISTING_NOT_FOUND")

            reactivating = listing.status != ListingStatus.ACTIVE
            is_free = False
            is_free_due_to_window = False
            reactivation_cost = credit_service.cost_teqlik(CreditFeature.REACTIVATION)

            if reactivating:
                created_at = listing.created_at
                if created_at.tzinfo is None:
                    created_at = created_at.replace(tzinfo=UTC)
                within_window = created_at > (datetime.now(UTC) - timedelta(days=30))

                if within_window:
                    is_free = True
                    is_free_due_to_window = True
                else:
                    if has_subscription(current_user.user_type):
                        used = await credit_service.get_used(
                            CreditFeature.REACTIVATION, current_user.id, current_user.premium_since
                        )
                        is_free = used < credit_service.free_limit(CreditFeature.REACTIVATION, current_user.user_type)

                    if not is_free:
                        if current_user.teqlik_balance < reactivation_cost:
                            raise InsufficientFundsException(code="insufficient_balance")

                listing.status = ListingStatus.ACTIVE
                if not is_free_due_to_window:
                    listing.reactivated_at = datetime.now(UTC)
                listing.deactivated_at = None
            else:
                listing.status = ListingStatus.PASSIVE

            if reactivating and not is_free:
                deduct = await self.uow.session.execute(
                    text(
                        "UPDATE users SET teqlik_balance = teqlik_balance - :cost "
                        "WHERE id = :uid AND teqlik_balance >= :cost RETURNING teqlik_balance"
                    ),
                    {"cost": reactivation_cost, "uid": current_user.id},
                )
                if deduct.fetchone() is None:
                    raise InsufficientFundsException(code="insufficient_balance")
                asyncio.create_task(invalidate_user_session_cache(current_user.id))
                self.uow.session.add(
                    TeqlikTransaction(
                        user_id=current_user.id,
                        amount=-reactivation_cost,
                        transaction_type="spend_reactivation",
                        reference_id=listing_id,
                        reference_type="listing",
                    )
                )

            if not reactivating:
                await self.uow.session.execute(delete(AdCampaign).where(AdCampaign.listing_id == listing_id))

            await self.uow.session.execute(delete(ListingImpression).where(ListingImpression.listing_id == listing_id))

        try:
            from app.core.read_cache import invalidate_cache

            asyncio.create_task(invalidate_cache(f"listing:{listing_id}"))
        except Exception:
            pass

        try:
            if reactivating:
                from app.services.feed.listing_cache_service import (
                    build_listing_snapshot,
                    cache_listing_snapshot,
                    push_to_recent_feed_cache,
                )

                snapshot = build_listing_snapshot(listing)
                listing_id_for_feed = listing.id
                asyncio.create_task(cache_listing_snapshot(snapshot))
                asyncio.create_task(push_to_recent_feed_cache(listing_id_for_feed))
            else:
                from app.utils.listing_cleanup import cleanup_listing_redis

                asyncio.create_task(cleanup_listing_redis(listing_id))
        except Exception:
            pass

        if not reactivating:
            try:
                from app.services.ad_service import load_active_campaigns_to_redis

                asyncio.create_task(load_active_campaigns_to_redis())
            except Exception:
                pass

        if reactivating and is_free and not is_free_due_to_window:
            await credit_service.increment(CreditFeature.REACTIVATION, current_user.id, current_user.premium_since)

        return {"status": listing.status.value if hasattr(listing.status, "value") else str(listing.status)}
