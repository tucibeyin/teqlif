"""
Satış Sonrası Puan Hatırlatma Görevi

notify_post_sale_rating_task  — Her gün 10:30 UTC
  - Önceki gün (24-48h önce) gerçekleşen satışlar için alıcı ve satıcıya
    puan hatırlatma push bildirimi gönderir.
  - Zaten puan vermiş kullanıcılara tekrar gönderilmez.
  - Redis TTL (30 gün) ile aynı çift için birden fazla bildirim önlenir.
"""

from __future__ import annotations

from datetime import UTC, datetime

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
                    "       seller.username AS seller_username,"
                    "       buyer.fcm_token  AS buyer_fcm,"
                    "       seller.fcm_token AS seller_fcm,"
                    "       buyer.locale     AS buyer_locale,"
                    "       seller.locale    AS seller_locale "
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
                    "       COALESCE(sl.username, ss.username) AS seller_username,"
                    "       buyer.fcm_token AS buyer_fcm,"
                    "       COALESCE(sl.fcm_token, ss.fcm_token) AS seller_fcm,"
                    "       buyer.locale    AS buyer_locale,"
                    "       COALESCE(sl.locale, ss.locale) AS seller_locale "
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
                    "       seller.username AS seller_username,"
                    "       buyer.fcm_token AS buyer_fcm,"
                    "       seller.fcm_token AS seller_fcm,"
                    "       buyer.locale    AS buyer_locale,"
                    "       seller.locale   AS seller_locale "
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

            rated = await db.execute(text("SELECT rater_id, rated_id FROM ratings"))
            rated_pairs: set[tuple[int, int]] = {
                (r.rater_id, r.rated_id) for r in rated.fetchall()
            }

        redis = await get_redis()
        from app.services.firebase_service import send_push
        from app.utils.i18n import _get_t

        for row in all_sales:
            buyer_id: int = row.buyer_id
            seller_id: int = row.seller_id
            buyer_username: str = row.buyer_username or ""
            seller_username: str = row.seller_username or ""

            if buyer_id == seller_id:
                continue

            # Alıcı → satıcıyı değerlendirsin
            if row.buyer_fcm and (buyer_id, seller_id) not in rated_pairs:
                rk = f"notif:rnudge:b:{buyer_id}:{seller_id}"
                if not await redis.exists(rk):
                    t = _get_t(row.buyer_locale or "tr")
                    try:
                        await send_push(
                            token=row.buyer_fcm,
                            title=t.get("notifRatingNudgeTitle", "Değerlendirme zamanı!"),
                            body=t.get(
                                "notifRatingNudgeBuyerBody",
                                "Alışveriş yaptığınız @{username} kullanıcısını değerlendirin. Nasıldı?",
                            ).replace("{username}", seller_username),
                            notif_type="rating_nudge",
                            extra_data={"deeplink": f"teqlif://profil/{seller_username}"},
                        )
                        await redis.set(rk, "1", ex=_NUDGE_TTL_S)
                        sent += 1
                    except Exception as exc:
                        logger.warning(
                            "[RatingTask] Alıcı nudge gönderilemedi | buyer=%s | %s", buyer_id, exc
                        )

            # Satıcı → alıcıyı değerlendirsin
            if row.seller_fcm and (seller_id, buyer_id) not in rated_pairs:
                rk = f"notif:rnudge:s:{seller_id}:{buyer_id}"
                if not await redis.exists(rk):
                    t = _get_t(row.seller_locale or "tr")
                    try:
                        await send_push(
                            token=row.seller_fcm,
                            title=t.get("notifRatingNudgeTitle", "Değerlendirme zamanı!"),
                            body=t.get(
                                "notifRatingNudgeSellerBody",
                                "Satış yaptığınız @{username} kullanıcısını değerlendirin. Nasıldı?",
                            ).replace("{username}", buyer_username),
                            notif_type="rating_nudge",
                            extra_data={"deeplink": f"teqlif://profil/{buyer_username}"},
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
