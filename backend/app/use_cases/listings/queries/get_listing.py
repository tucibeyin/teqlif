
from sqlalchemy import select, text

from app.core.exceptions import NotFoundException
from app.core.logger import get_logger
from app.core.uow import AbstractUnitOfWork
from app.models.ad_campaign import AdCampaign
from app.models.direct_sale import DirectSale
from app.models.enums import ListingStatus
from app.models.listing import Listing
from app.models.user import User
from app.services.like_service import LikeService
from app.use_cases.listings.queries.listing_utils import _fetch_seller_meta, _fetch_unique_reach, _row_dict, fetch_live_story_status

logger = get_logger(__name__)


class GetListingQuery:
    def __init__(self, uow: AbstractUnitOfWork):
        self.uow = uow

    async def execute(self, listing_id: int, current_user_id: int | None, ip_address: str | None = None) -> dict:
        query = (
            select(Listing, User)
            .join(User, User.id == Listing.user_id)
            .where(Listing.id == listing_id, Listing.status != ListingStatus.DELETED)
        )
        result = await self.uow.session.execute(query)
        row = result.first()

        if not row:
            raise NotFoundException(code="LISTING_NOT_FOUND")

        listing, seller = row

        if current_user_id and listing.user_id != current_user_id:
            try:
                # ON CONFLICT DO NOTHING: aynı kullanıcı aynı ilanı tekrar açarsa sessizce geçilir.
                await self.uow.session.execute(
                    text(
                        "INSERT INTO listing_impressions (user_id, listing_id) "
                        "VALUES (:uid, :lid) ON CONFLICT DO NOTHING"
                    ),
                    {"uid": current_user_id, "lid": listing.id},
                )
                await self.uow.session.commit()
            except Exception as exc:
                logger.warning("[GetListingQuery] İzlenme kaydedilemedi: %s", exc)
                await self.uow.session.rollback()  # session'ı temiz bırak

        counts, liked_set = await LikeService.batch_listing_likes(self.uow.session, [listing.id], current_user_id)

        camp_result = await self.uow.session.execute(
            select(AdCampaign.id)
            .where(
                AdCampaign.listing_id == listing.id,
                AdCampaign.status.in_(["active", "paused"]),
            )
            .limit(1)
        )
        cid = camp_result.scalar_one_or_none()

        badge_map, _trending_cats, trending_lids, trust_map, influence_map = await _fetch_seller_meta([seller.id])
        live_story = await fetch_live_story_status(self.uow.session, [seller.id])
        impression_map: dict[int, int] = {}
        await _fetch_unique_reach(self.uow.session, impression_map, [listing.id])

        sale_id: int | None = None
        if listing.status == ListingStatus.SOLD:
            sale_row = await self.uow.session.execute(
                select(DirectSale.id).where(DirectSale.listing_id == listing.id).order_by(DirectSale.id.desc()).limit(1)
            )
            sale_id = sale_row.scalar_one_or_none()

        result = _row_dict(
            listing,
            seller,
            counts.get(listing.id, 0),
            listing.id in liked_set,
            is_sponsored=bool(cid),
            campaign_id=cid,
            seller_badge=badge_map.get(seller.id),
            is_trending=listing.id in trending_lids,
            impression_count=impression_map.get(listing.id, 0),
            seller_trust_score=trust_map.get(seller.id),
            seller_influence_rank=influence_map.get(seller.id),
        )
        result["sale_id"] = sale_id
        ls = live_story.get(seller.id, {})
        result["user"]["is_live"] = ls.get("is_live", False)
        result["user"]["has_story"] = ls.get("has_story", False)
        result["user"]["active_stream_id"] = ls.get("active_stream_id")
        return result
