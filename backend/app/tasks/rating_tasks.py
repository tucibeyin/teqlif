"""
Satış Sonrası Puan Hatırlatma Görevi

notify_post_sale_rating_task  — Her gün 10:30 UTC
  - Önceki gün (24-48h önce) gerçekleşen satışlar için alıcı ve satıcıya
    puan hatırlatma push bildirimi gönderir.
  - Zaten puan vermiş kullanıcılara tekrar gönderilmez.
  - Redis TTL (30 gün) ile aynı çift için birden fazla bildirim önlenir.
"""

from __future__ import annotations

from sqlalchemy import text

from app.core.logger import capture_exception, get_logger
from app.database import AsyncSessionLocal
from app.utils.redis_client import get_redis

logger = get_logger(__name__)

_NUDGE_TTL_S = 30 * 24 * 3600  # 30 gün — aynı çift için tekrar gönderimi önler


async def notify_post_sale_rating_task(ctx: dict) -> None:
    """
    ARQ cron görevi — her gün 10:30 UTC'de çalışır.
    24-48h önce tamamlanan satışlar için alıcı ve satıcıya puan hatırlatma
    push bildirimi gönderir. Zaten puan vermiş ya da daha önce uyarılmış
    çiftler atlanır.
    """
    sent = 0

    try:
        async with AsyncSessionLocal() as db:
            # BUY_IT_NOW: seller = listing.user_id
            buy_it_now = await db.execute(
                text(
                    "SELECT p.buyer_id, l.user_id AS seller_id,"
                    "       buyer.username AS buyer_username,"
                    "       seller.username AS seller_username "
                    "FROM purchases p "
                    "JOIN listings l ON l.id = p.listing_id "
                    "JOIN users buyer  ON buyer.id  = p.buyer_id "
                    "JOIN users seller ON seller.id = l.user_id "
                    "WHERE p.purchase_type = 'BUY_IT_NOW' "
                    "  AND p.created_at BETWEEN NOW() - INTERVAL '48 hours'"
                    "                       AND NOW() - INTERVAL '24 hours'"
                )
            )
            # AUCTION: seller = auction → listing.user_id  OR  stream.host_id
            auction = await db.execute(
                text(
                    "SELECT p.buyer_id,"
                    "       COALESCE(l.user_id, s.host_id) AS seller_id,"
                    "       buyer.username  AS buyer_username,"
                    "       COALESCE(sl.username, ss.username) AS seller_username "
                    "FROM purchases p "
                    "JOIN auctions a ON a.id = p.auction_id "
                    "LEFT JOIN listings l ON l.id = a.listing_id "
                    "LEFT JOIN live_streams s ON s.id = a.stream_id "
                    "JOIN users buyer ON buyer.id = p.buyer_id "
                    "LEFT JOIN users sl ON sl.id = l.user_id "
                    "LEFT JOIN users ss ON ss.id = s.host_id "
                    "WHERE p.purchase_type = 'AUCTION' "
                    "  AND p.created_at BETWEEN NOW() - INTERVAL '48 hours'"
                    "                       AND NOW() - INTERVAL '24 hours'"
                    "  AND COALESCE(l.user_id, s.host_id) IS NOT NULL"
                )
            )
            # DirectSaleOrder: seller_id doğrudan mevcut
            dso = await db.execute(
                text(
                    "SELECT dso.buyer_id, dso.seller_id,"
                    "       buyer.username  AS buyer_username,"
                    "       seller.username AS seller_username "
                    "FROM direct_sale_orders dso "
                    "JOIN users buyer  ON buyer.id  = dso.buyer_id "
                    "JOIN users seller ON seller.id = dso.seller_id "
                    "WHERE dso.status = 'completed' "
                    "  AND dso.created_at BETWEEN NOW() - INTERVAL '48 hours'"
                    "                        AND NOW() - INTERVAL '24 hours'"
                )
            )

            all_sales = (
                list(buy_it_now.fetchall())
                + list(auction.fetchall())
                + list(dso.fetchall())
            )

            if not all_sales:
                logger.info("[RatingTask] Puan hatırlatması için satış bulunamadı.")
                from app.worker import _agent_ok

                await _agent_ok(ctx, "notify_post_sale_rating_task")
                return

            sale_user_ids = list(
                {row.buyer_id for row in all_sales} | {row.seller_id for row in all_sales}
            )
            rated = await db.execute(
                text(
                    "SELECT rater_id, rated_id FROM ratings "
                    "WHERE rater_id = ANY(:ids) OR rated_id = ANY(:ids)"
                ),
                {"ids": sale_user_ids},
            )
            rated_pairs: set[tuple[int, int]] = {
                (r.rater_id, r.rated_id) for r in rated.fetchall()
            }

        redis = await get_redis()
        from app.services.notification_service import push_notification

        for row in all_sales:
            buyer_id: int = row.buyer_id
            seller_id: int = row.seller_id
            buyer_username: str = row.buyer_username or ""
            seller_username: str = row.seller_username or ""

            if buyer_id == seller_id:
                continue

            # Alıcı → satıcıyı değerlendirsin
            if (buyer_id, seller_id) not in rated_pairs:
                rk = f"notif:rnudge:b:{buyer_id}:{seller_id}"
                if not await redis.exists(rk):
                    try:
                        await push_notification(
                            user_id=buyer_id,
                            notif={
                                "type": "rating_nudge",
                                "i18n": {
                                    "title_key": "notifRatingNudgeTitle",
                                    "body_key": "notifRatingNudgeBuyerBody",
                                    "body_params": {"username": seller_username},
                                },
                                "sender_username": seller_username,
                            },
                            pref_key=None,
                        )
                        await redis.set(rk, "1", ex=_NUDGE_TTL_S)
                        sent += 1
                    except Exception as exc:
                        logger.warning(
                            "[RatingTask] Alıcı nudge gönderilemedi | buyer=%s | %s", buyer_id, exc
                        )

            # Satıcı → alıcıyı değerlendirsin
            if (seller_id, buyer_id) not in rated_pairs:
                rk = f"notif:rnudge:s:{seller_id}:{buyer_id}"
                if not await redis.exists(rk):
                    try:
                        await push_notification(
                            user_id=seller_id,
                            notif={
                                "type": "rating_nudge",
                                "i18n": {
                                    "title_key": "notifRatingNudgeTitle",
                                    "body_key": "notifRatingNudgeSellerBody",
                                    "body_params": {"username": buyer_username},
                                },
                                "sender_username": buyer_username,
                            },
                            pref_key=None,
                        )
                        await redis.set(rk, "1", ex=_NUDGE_TTL_S)
                        sent += 1
                    except Exception as exc:
                        logger.warning(
                            "[RatingTask] Satıcı nudge gönderilemedi | seller=%s | %s", seller_id, exc
                        )

        logger.info("[RatingTask] notify_post_sale_rating: %d bildirim gönderildi", sent)
        from app.worker import _agent_ok

        await _agent_ok(ctx, "notify_post_sale_rating_task")

    except Exception as exc:
        logger.error(
            "[RatingTask] notify_post_sale_rating başarısız | %s", exc, exc_info=True
        )
        capture_exception(exc)
        raise
