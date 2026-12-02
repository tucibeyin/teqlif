"""
DirectSale Redis katmanı — LIFECYCLE cache yönetimi.

Keys (her stream için):
  direct_sale:{stream_id}:state  → Hash  — aktif satış snapshot'ı
  direct_sale:{stream_id}:stock  → String (int) — kalan stok, atomik azaltma

Lua dönüş değerleri (decrement_stock):
  -1  → key bulunamadı (satış Redis'te yok)
  -2  → yetersiz stok (purchase reddedildi, stok değişmedi)
  >=0 → kalan stok (0 = son adet satıldı → sold_out akışı başlar)
"""

from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)

# ── Key yardımcıları ──────────────────────────────────────────────────────────


def _state_key(stream_id: int) -> str:
    return f"direct_sale:{stream_id}:state"


def _stock_key(stream_id: int) -> str:
    return f"direct_sale:{stream_id}:stock"


# ── Lua — atomik stok azaltma ─────────────────────────────────────────────────
# KEYS[1] = direct_sale:{stream_id}:stock
# ARGV[1] = istenen miktar
# Dönüş: -1 (bulunamadı) | -2 (yetersiz) | >=0 (kalan stok)

_DECREMENT_STOCK_SCRIPT = """
local current = tonumber(redis.call('GET', KEYS[1]))
if current == nil then return -1 end
if current < tonumber(ARGV[1]) then return -2 end
local remaining = current - tonumber(ARGV[1])
redis.call('SET', KEYS[1], remaining)
return remaining
"""

# ── Lua — atomik compensating restore ────────────────────────────────────────
# DB commit başarısız olduğunda Redis'i önceki durumuna geri alır.
# KEYS[1] = direct_sale:{stream_id}:stock
# KEYS[2] = direct_sale:{stream_id}:state
# ARGV[1] = iade edilecek miktar
# Dönüş: geri yüklenen stok değeri

_INCREMENT_STOCK_SCRIPT = """
local new_stock = redis.call('INCRBY', KEYS[1], ARGV[1])
redis.call('HSET', KEYS[2], 'remaining_stock', tostring(new_stock))
local status = redis.call('HGET', KEYS[2], 'status')
if status == 'sold_out' then
    redis.call('HSET', KEYS[2], 'status', 'active')
end
return new_stock
"""

# ── State geçişleri ───────────────────────────────────────────────────────────


async def start_sale(
    stream_id: int,
    sale_id: int,
    title: str,
    price: float,
    total_stock: int,
    product_image_url: str | None,
    proof_image_url: str | None,
    listing_id: int | None = None,
) -> None:
    """Yeni satış başlat: hash + stock key'lerini yükle."""
    from app.utils.redis_client import get_redis

    logger.debug(
        "[DIRECT_SALE][REDIS] start | stream=%s sale_id=%s stock=%s listing_id=%s",
        stream_id,
        sale_id,
        total_stock,
        listing_id,
    )
    redis = await get_redis()
    state_key = _state_key(stream_id)
    stock_key = _stock_key(stream_id)

    await redis.hset(
        state_key,
        mapping={
            "sale_id": str(sale_id),
            "status": "active",
            "title": title,
            "price": str(price),
            "total_stock": str(total_stock),
            "remaining_stock": str(total_stock),
            "product_image_url": product_image_url or "",
            "proof_image_url": proof_image_url or "",
            "end_reason": "",
            "listing_id": str(listing_id) if listing_id else "",
        },
    )
    await redis.set(stock_key, total_stock)

    # LIFECYCLE: akış kapanınca veya satış bitince silinir
    _ttl = 24 * 3600
    await redis.expire(state_key, _ttl)
    await redis.expire(stock_key, _ttl)


async def pause_sale(stream_id: int) -> None:
    logger.debug("[DIRECT_SALE][REDIS] pause | stream=%s", stream_id)
    from app.utils.redis_client import get_redis

    redis = await get_redis()
    await redis.hset(_state_key(stream_id), "status", "paused")


async def resume_sale(stream_id: int) -> None:
    logger.debug("[DIRECT_SALE][REDIS] resume | stream=%s", stream_id)
    from app.utils.redis_client import get_redis

    redis = await get_redis()
    await redis.hset(_state_key(stream_id), "status", "active")


async def set_sold_out(stream_id: int) -> None:
    """Stok sıfırlandı — status'u sold_out yap (key'ler henüz silinmez)."""
    logger.debug("[DIRECT_SALE][REDIS] set_sold_out | stream=%s", stream_id)
    from app.utils.redis_client import get_redis

    redis = await get_redis()
    await redis.hset(_state_key(stream_id), "status", "sold_out")


async def end_sale(stream_id: int, end_reason: str) -> None:
    """Satışı sonlandır ve LIFECYCLE key'lerini temizle."""
    logger.debug("[DIRECT_SALE][REDIS] end | stream=%s reason=%s", stream_id, end_reason)
    from app.utils.redis_client import get_redis

    redis = await get_redis()
    await redis.hset(
        _state_key(stream_id),
        mapping={
            "status": "ended",
            "end_reason": end_reason,
        },
    )
    await redis.delete(_state_key(stream_id), _stock_key(stream_id))


async def cancel_sale(stream_id: int) -> None:
    """Satışı iptal et ve LIFECYCLE key'lerini temizle."""
    logger.debug("[DIRECT_SALE][REDIS] cancel | stream=%s", stream_id)
    from app.utils.redis_client import get_redis

    redis = await get_redis()
    await redis.hset(_state_key(stream_id), "status", "cancelled")
    await redis.delete(_state_key(stream_id), _stock_key(stream_id))


async def decrement_stock(stream_id: int, quantity: int) -> int:
    """
    Atomik stok azaltma. Dönüş:
      -1  → satış Redis'te yok
      -2  → yetersiz stok
      >=0 → kalan stok (0 = sold_out tetiklenir)
    """
    from app.utils.redis_client import get_redis

    redis = await get_redis()
    script = redis.register_script(_DECREMENT_STOCK_SCRIPT)
    result = await script(keys=[_stock_key(stream_id)], args=[quantity])
    remaining = int(result)
    logger.debug(
        "[DIRECT_SALE][REDIS] decrement | stream=%s qty=%s → remaining=%s",
        stream_id,
        quantity,
        remaining,
    )
    return remaining


async def increment_stock(stream_id: int, quantity: int) -> None:
    """
    Compensating transaction: DB commit başarısız olduğunda stoğu geri yükler.

    Tek Lua call'da atomik olarak:
      1. stock key'i quantity kadar artırır
      2. state hash remaining_stock'ını günceller
      3. status 'sold_out' ise 'active'e döndürür
    """
    from app.utils.redis_client import get_redis

    redis = await get_redis()
    script = redis.register_script(_INCREMENT_STOCK_SCRIPT)
    new_stock = await script(
        keys=[_stock_key(stream_id), _state_key(stream_id)],
        args=[quantity],
    )
    logger.warning(
        "[DIRECT_SALE][REDIS] increment (compensating) | stream=%s qty=%s → new_stock=%s",
        stream_id,
        quantity,
        new_stock,
    )


async def update_remaining_stock(stream_id: int, remaining: int) -> None:
    """Hash'teki remaining_stock alanını güncelle (purchase sonrası sync)."""
    from app.utils.redis_client import get_redis

    redis = await get_redis()
    await redis.hset(_state_key(stream_id), "remaining_stock", str(remaining))


# ── Okuma ─────────────────────────────────────────────────────────────────────


async def get_state(stream_id: int) -> dict | None:
    """
    Redis hash'ten güncel satış state'ini döner.
    Aktif satış yoksa None döner.
    """
    from app.utils.redis_client import get_redis

    redis = await get_redis()
    data = await redis.hgetall(_state_key(stream_id))
    if not data:
        return None
    raw_lid = data.get("listing_id", "")
    return {
        "sale_id": int(data["sale_id"]),
        "status": data["status"],
        "title": data["title"],
        "price": float(data["price"]),
        "total_stock": int(data["total_stock"]),
        "remaining_stock": int(data["remaining_stock"]),
        "product_image_url": data["product_image_url"] or None,
        "proof_image_url": data["proof_image_url"] or None,
        "end_reason": data["end_reason"] or None,
        "listing_id": int(raw_lid) if raw_lid else None,
    }


# ── WS yayını ─────────────────────────────────────────────────────────────────


async def publish_direct_sale(stream_id: int, payload: dict) -> None:
    """
    Direct sale event'ini tüm stream viewer'larına yayınlar.
    Auction broadcast kanalını yeniden kullanır — aynı WS bağlantısı,
    event type field'i ile ayrışır.
    """
    logger.debug(
        "[DIRECT_SALE][REDIS] publish | stream=%s type=%s",
        stream_id,
        payload.get("type"),
    )
    from app.use_cases.auctions.auction_utils import broadcast_to_stream_viewers

    await broadcast_to_stream_viewers(stream_id, payload)
