"""
Direct Sale sold_out → ended geçişi için DB-polled periyodik scheduler.

Neden asyncio.create_task değil?
  Worker restart sırasında in-memory task'lar kaybolur. scheduled_end_at
  DB'de kalıcı olduğu için restart sonrası da doğru geçiş gerçekleşir.

Periyot: 10s — sold_out penceresi 5s, tolerans 5s, toplam max gecikme 10s.
Eşzamanlılık koruması: SELECT ... FOR UPDATE SKIP LOCKED — birden fazla
  worker aynı satışı işlemez.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timezone

from sqlalchemy import select
from sqlalchemy import update as sql_update

from app.constants import ws_types as WS
from app.core.logger import fire_and_forget
from app.database import AsyncSessionLocal
from app.database_clickhouse import buffer_direct_sale_event
from app.models.direct_sale import DirectSale
from app.models.listing import Listing
from app.use_cases.direct_sales import direct_sale_redis as redis_mgr

logger = logging.getLogger(__name__)

_POLL_INTERVAL_SECS = 10


async def direct_sale_scheduler() -> None:
    """
    Periyodik olarak scheduled_end_at süresi dolmuş sold_out satışları
    ended state'ine geçirir ve WS broadcast atar.
    """
    logger.info("[DIRECT_SALE][SCHEDULER] start | interval=%ds", _POLL_INTERVAL_SECS)
    while True:
        await asyncio.sleep(_POLL_INTERVAL_SECS)
        try:
            await _process_overdue_sales()
        except Exception as exc:
            logger.error("[DIRECT_SALE][SCHEDULER] poll error | %s", exc, exc_info=True)


async def _process_overdue_sales() -> None:
    now = datetime.now(UTC)
    async with AsyncSessionLocal() as session:
        # FOR UPDATE SKIP LOCKED: çok worker varsa aynı satışı iki kez işlemez
        result = await session.execute(
            select(DirectSale)
            .where(
                DirectSale.status == "sold_out",
                DirectSale.scheduled_end_at <= now,
            )
            .with_for_update(skip_locked=True)
        )
        sales = result.scalars().all()

        if not sales:
            return

        logger.info("[DIRECT_SALE][SCHEDULER] poll | overdue=%d", len(sales))
        end_reason = "sold_out"
        listing_updates: list[tuple[int, float]] = []
        for sale in sales:
            try:
                await redis_mgr.end_sale(sale.stream_id, end_reason)
                sale.status = "ended"
                sale.end_reason = end_reason
                sale.ended_at = now
                sale.scheduled_end_at = None
                if sale.listing_id:
                    listing_updates.append((sale.listing_id, float(sale.price)))
                logger.info(
                    "[DIRECT_SALE][SCHEDULER] auto-end | sale_id=%s stream=%s",
                    sale.id,
                    sale.stream_id,
                )
            except Exception as exc:
                logger.error(
                    "[DIRECT_SALE][SCHEDULER] end_sale failed | sale_id=%s | %s",
                    sale.id,
                    exc,
                )

        for listing_id, price in listing_updates:
            await session.execute(
                sql_update(Listing)
                .where(Listing.id == listing_id)
                .values(last_sold_price=price, last_start_price=price)
            )

        await session.commit()

        # Commit sonrası WS broadcast (her satış için ayrı)
        for sale in sales:
            total_sold = sale.total_stock
            total_revenue = total_sold * float(sale.price)
            fire_and_forget(
                redis_mgr.publish_direct_sale(
                    sale.stream_id,
                    {
                        "type": WS.DIRECT_SALE_ENDED,
                        "sale_id": sale.id,
                        "end_reason": end_reason,
                        "total_sold": total_sold,
                        "total_revenue": total_revenue,
                    },
                )
            )
            fire_and_forget(
                buffer_direct_sale_event(
                    event_type="sale_ended",
                    sale_id=sale.id,
                    stream_id=sale.stream_id,
                    host_id=sale.host_id,
                    user_id=0,  # sistem otomatik geçiş
                    listing_id=sale.listing_id,
                    category=sale.category or "",
                    unit_price=float(sale.price),
                    remaining_stock_after=0,
                    end_reason=end_reason,
                )
            )
