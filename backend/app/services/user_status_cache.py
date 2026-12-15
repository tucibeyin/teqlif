"""
Kullanıcı avatar durumu (is_live, has_story) için Redis cache + follower push servisi.

Redis: "user:status:{uid}" → JSON {is_live, has_story, active_stream_id}  TTL=300s
WS:   "dm_broadcast" → "notif:{follower_id}" kanalına type=user_status_changed mesajı

Sadece durum değişikliklerinde çağrılır (stream başlat/bitir, hikaye ready).
Yoğun sorgular (fetch_live_story_status) buradan Redis'i okur → PG bypass.
"""

from __future__ import annotations

import json
import logging

logger = logging.getLogger(__name__)

_STATUS_TTL = 300  # 5 dakika
_DM_CHANNEL = "dm_broadcast"


async def get_cached_status(uid: int) -> dict | None:
    """Redis'ten tek kullanıcı durumunu döner. Miss → None."""
    try:
        from app.utils.redis_client import get_redis

        redis = await get_redis()
        raw = await redis.get(f"user:status:{uid}")
        return json.loads(raw) if raw else None
    except Exception as exc:
        logger.warning("[UserStatusCache] get failed uid=%d: %s", uid, exc)
        return None


async def get_cached_status_bulk(uids: list[int]) -> dict[int, dict]:
    """Redis'ten birden fazla kullanıcı durumunu batch olarak döner. Miss → eksik."""
    if not uids:
        return {}
    try:
        from app.utils.redis_client import get_redis

        redis = await get_redis()
        keys = [f"user:status:{uid}" for uid in uids]
        vals = await redis.mget(*keys)
        result: dict[int, dict] = {}
        for uid, raw in zip(uids, vals, strict=False):
            if raw:
                result[uid] = json.loads(raw)
        return result
    except Exception as exc:
        logger.warning("[UserStatusCache] bulk get failed: %s", exc)
        return {}


async def _write_status(uid: int, patch: dict) -> None:
    """Mevcut cache kaydını patch ile birleştirip Redis'e yazar."""
    try:
        from app.utils.redis_client import get_redis

        redis = await get_redis()
        existing_raw = await redis.get(f"user:status:{uid}")
        base = json.loads(existing_raw) if existing_raw else {"is_live": False, "has_story": False, "active_stream_id": None}
        merged = {**base, **patch}
        await redis.set(f"user:status:{uid}", json.dumps(merged), ex=_STATUS_TTL)
    except Exception as exc:
        logger.warning("[UserStatusCache] write failed uid=%d: %s", uid, exc)


async def _push_to_followers(uid: int, payload: dict) -> None:
    """
    Kullanıcının takipçilerine user_status_changed WS mesajı gönderir.
    Sadece online (notif WS bağlı) takipçilere publish edilir.
    """
    try:
        from sqlalchemy import select

        from app.core.ws_manager import ws_manager
        from app.database import AsyncSessionLocal
        from app.models.follow import Follow

        async with AsyncSessionLocal() as db:
            follower_ids = (
                await db.execute(
                    select(Follow.follower_id).where(
                        Follow.followed_id == uid,
                        Follow.status == "accepted",
                    )
                )
            ).scalars().all()

        if not follower_ids:
            return

        ws_payload = {"type": "user_status_changed", **payload}
        sent = 0
        for fid in follower_ids:
            if await ws_manager.is_notif_online(fid):
                await ws_manager.publish(_DM_CHANNEL, f"notif:{fid}", ws_payload)
                sent += 1

        logger.debug(
            "[UserStatusCache] push uid=%d followers=%d ws_sent=%d",
            uid, len(follower_ids), sent,
        )
    except Exception as exc:
        logger.warning("[UserStatusCache] push_to_followers failed uid=%d: %s", uid, exc)


async def on_stream_started(uid: int, stream_id: int) -> None:
    """Yayın başladığında cache güncelle + takipçilere push et."""
    patch = {"is_live": True, "active_stream_id": stream_id}
    await _write_status(uid, patch)
    await _push_to_followers(uid, {"user_id": uid, **patch})


async def on_stream_ended(uid: int) -> None:
    """Yayın bittiğinde cache güncelle + takipçilere push et."""
    patch = {"is_live": False, "active_stream_id": None}
    await _write_status(uid, patch)
    await _push_to_followers(uid, {"user_id": uid, **patch})


async def on_story_ready(uid: int, expires_at: str) -> None:
    """Hikaye ready olduğunda cache güncelle + takipçilere push et."""
    patch = {"has_story": True}
    await _write_status(uid, patch)
    await _push_to_followers(uid, {"user_id": uid, **patch, "story_expires_at": expires_at})
