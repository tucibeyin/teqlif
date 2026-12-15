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

# Atomik GET+MERGE+SET: eş zamanlı yazmalarda alan kaybını önler (Redis WATCH gerektirmez).
_LUA_MERGE_STATUS = """
local raw = redis.call('GET', KEYS[1])
local cur
if raw then
    cur = cjson.decode(raw)
else
    cur = {}
    cur['is_live'] = false
    cur['has_story'] = false
    cur['active_stream_id'] = cjson.null
end
local patch = cjson.decode(ARGV[1])
for k, v in pairs(patch) do
    cur[k] = v
end
redis.call('SET', KEYS[1], cjson.encode(cur), 'EX', tonumber(ARGV[2]))
return 1
"""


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


async def set_cached_status_bulk(statuses: dict[int, dict]) -> None:
    """Birden fazla kullanıcı durumunu tek Redis pipeline ile yazar."""
    if not statuses:
        return
    try:
        from app.utils.redis_client import get_redis

        redis = await get_redis()
        async with redis.pipeline(transaction=False) as pipe:
            for uid, status in statuses.items():
                pipe.set(f"user:status:{uid}", json.dumps(status), ex=_STATUS_TTL)
            await pipe.execute()
    except Exception as exc:
        logger.warning("[UserStatusCache] bulk write failed: %s", exc)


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


async def _fetch_status_from_db(uid: int) -> dict:
    """
    Redis cache miss durumunda DB'den gerçek is_live / has_story değerlerini okur.
    300s TTL dolmuşsa Lua'nın false varsayılanı yerine doğru taban sağlar.
    """
    try:
        from sqlalchemy import func, select

        from app.database import AsyncSessionLocal
        from app.models.stream import LiveStream
        from app.models.story import Story

        async with AsyncSessionLocal() as db:
            stream_id = (
                await db.execute(
                    select(LiveStream.id)
                    .where(LiveStream.host_id == uid, LiveStream.is_live.is_(True))
                    .limit(1)
                )
            ).scalar()

            has_story = (
                await db.execute(
                    select(func.count())
                    .select_from(Story)
                    .where(
                        Story.user_id == uid,
                        Story.status == "ready",
                        Story.expires_at > func.now(),
                    )
                )
            ).scalar() > 0

        return {
            "is_live": stream_id is not None,
            "has_story": has_story,
            "active_stream_id": stream_id,
        }
    except Exception as exc:
        logger.warning("[UserStatusCache] DB fallback failed uid=%d: %s", uid, exc)
        return {"is_live": False, "has_story": False, "active_stream_id": None}


async def _write_status(uid: int, patch: dict) -> None:
    """
    Mevcut cache kaydını Lua scripti ile atomik olarak birleştirip Redis'e yazar.
    Cache miss (300s TTL dolmuş) durumunda DB'den gerçek taban değerlerini okur —
    bu sayede uzun yayın + hikaye gibi eş zamanlı durumlarda yanlış false push engellenir.
    """
    try:
        from app.utils.redis_client import get_redis

        redis = await get_redis()
        key = f"user:status:{uid}"

        if not await redis.exists(key):
            base = await _fetch_status_from_db(uid)
            # nx=True: eş zamanlı başka bir istek seti kaçırmaz
            await redis.set(key, json.dumps(base), ex=_STATUS_TTL, nx=True)

        await redis.eval(
            _LUA_MERGE_STATUS,
            1,
            key,
            json.dumps(patch),
            str(_STATUS_TTL),
        )
    except Exception as exc:
        logger.warning("[UserStatusCache] write failed uid=%d: %s", uid, exc)


async def _push_to_followers(uid: int, payload: dict) -> None:
    """
    Kullanıcının takipçilerine user_status_changed WS mesajı gönderir.
    Sadece online (notif WS bağlı) takipçilere publish edilir.

    O(1) Redis: local subscriber check (I/O yok) → MGET batch → pipeline XADD.
    """
    try:
        from sqlalchemy import select

        from app.core.stream_listener import STREAM_MAXLEN
        from app.core.ws_manager import ws_manager
        from app.database import AsyncSessionLocal
        from app.models.follow import Follow
        from app.utils.redis_client import get_redis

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

        from app.constants.ws_types import USER_STATUS_CHANGED

        ws_payload = {"type": USER_STATUS_CHANGED, **payload}

        # 1. Local check (I/O yok): bu worker'da bağlı takipçiler
        local_online: list[int] = []
        need_check: list[int] = []
        for fid in follower_ids:
            if ws_manager.subscriber_count(f"notif:{fid}") > 0:
                local_online.append(fid)
            else:
                need_check.append(fid)

        # 2. Diğer worker'larda online olanlar için tek MGET (O(1) round trip)
        remote_online: list[int] = []
        redis = await get_redis()
        if need_check:
            vals = await redis.mget(*[f"ws_notif_online:{fid}" for fid in need_check])
            remote_online = [fid for fid, v in zip(need_check, vals) if v]

        online_fids = local_online + remote_online
        if not online_fids:
            logger.debug(
                "[UserStatusCache] push uid=%d followers=%d ws_sent=0",
                uid, len(follower_ids),
            )
            return

        # 3. Pipeline XADD — tüm online takipçilere tek Redis round trip
        async with redis.pipeline(transaction=False) as pipe:
            for fid in online_fids:
                data = json.dumps({"_topic": f"notif:{fid}", **ws_payload})
                pipe.xadd(_DM_CHANNEL, {"data": data}, maxlen=STREAM_MAXLEN, approximate=True)
            await pipe.execute()

        logger.debug(
            "[UserStatusCache] push uid=%d followers=%d ws_sent=%d",
            uid, len(follower_ids), len(online_fids),
        )
    except Exception as exc:
        logger.warning("[UserStatusCache] push_to_followers failed uid=%d: %s", uid, exc)


async def _push_full_snapshot(uid: int, fallback: dict, extra: dict | None = None) -> None:
    """
    _write_status sonrası Redis'ten birleşmiş tam snapshot'ı okuyup takipçilere push eder.
    Partial payload'un mobilde is_live / has_story'yi silmesini önler.
    """
    full = await get_cached_status(uid) or fallback
    payload = {"user_id": uid, **full}
    if extra:
        payload.update(extra)
    await _push_to_followers(uid, payload)


async def on_stream_started(uid: int, stream_id: int) -> None:
    """Yayın başladığında cache güncelle + takipçilere tam snapshot push et."""
    await _write_status(uid, {"is_live": True, "active_stream_id": stream_id})
    await _push_full_snapshot(
        uid,
        fallback={"is_live": True, "has_story": False, "active_stream_id": stream_id},
    )


async def on_stream_ended(uid: int) -> None:
    """Yayın bittiğinde cache güncelle + takipçilere tam snapshot push et."""
    await _write_status(uid, {"is_live": False, "active_stream_id": None})
    await _push_full_snapshot(
        uid,
        fallback={"is_live": False, "has_story": False, "active_stream_id": None},
    )


async def on_story_ready(uid: int, expires_at: str) -> None:
    """Hikaye ready olduğunda cache güncelle + takipçilere tam snapshot push et."""
    await _write_status(uid, {"has_story": True})
    await _push_full_snapshot(
        uid,
        fallback={"is_live": False, "has_story": True, "active_stream_id": None},
        extra={"story_expires_at": expires_at},
    )


async def on_story_removed(uid: int) -> None:
    """
    Kullanıcının son aktif hikayesi silindikten/süresi dolduktan sonra çağrılır.
    Cache günceller + takipçilere has_story=False snapshot push eder.
    """
    await _write_status(uid, {"has_story": False})
    await _push_full_snapshot(
        uid,
        fallback={"is_live": False, "has_story": False, "active_stream_id": None},
    )
