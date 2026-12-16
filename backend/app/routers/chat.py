"""
Chat router — Clean Router Pattern.

WebSocket endpoint protokol akışını (accept/close/receive döngüsü) yönetir.
Tüm iş mantığı operasyonları (viewer count, history, mesaj kalıcılığı, mute/mod kontrolleri)
app.services.chat_service.ChatService'e taşınmıştır.

Geriye dönük uyumluluk re-exportları:
  _publish_chat, chat_pubsub_listener, moderation_pubsub_listener
  → stream_service.py ve main.py bu isimleri buradan import eder.
"""

import asyncio
import contextlib
import json
import time
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import func, select

from app.constants import ws_types as WS
from app.core.defender import MAX_CONCURRENT_SESSIONS, register_ws_session, release_ws_session
from app.core.log_context import user_id_var
from app.core.logger import fire_and_forget, get_logger
from app.core.ws_manager import safe_send_json, ws_manager
from app.database import AsyncSessionLocal
from app.models.block import UserBlock
from app.models.enums import UserStatus
from app.models.purchase import Purchase
from app.models.stream import LiveStream
from app.models.user import User
from app.services.moderation_service import kick_key, mute_key
from app.services.subscription.tier import has_subscription
from app.use_cases.chat.chat_utils import (
    chat_pubsub_listener,  # noqa: F401 — main.py re-export
    moderation_pubsub_listener,  # noqa: F401 — main.py re-export
    publish_chat,
)
from app.use_cases.chat.commands.chat_commands import _SYSTEM_JOIN_THRESHOLD, ChatCommands
from app.utils.auth import _decode_token_version, decode_token
from app.utils.redis_client import get_redis

# ── WebSocket sabitleri ───────────────────────────────────────────────────────
_WS_AUTH_TIMEOUT_SECS = 5.0  # ilk auth mesajı için bekleme süresi
_WS_RECEIVE_TIMEOUT_SECS = 40.0  # ping timeout — istemciden max bekleme
_MAX_MESSAGE_CHARS = 500  # chat mesajı max karakter
_MAX_PIN_CHARS = 200  # host pin max karakter
_PIN_TTL_SECS = 86_400  # Redis'te pin saklama süresi (24 saat)
_COUNTDOWN_DURATION_SECS = 10  # geri sayım toplam süresi
_COUNTDOWN_TTL_SECS = 15       # Redis countdown anahtarı TTL (süre + tampon)

# ── WebSocket kapatma kodları ────────────────────────────────────────────────
_WS_CODE_UNAUTHORIZED = 4001  # geçersiz token veya aktif olmayan kullanıcı
_WS_CODE_KICKED = 4003  # yayından atılmış kullanıcı
_WS_CODE_SESSION_LIMIT = 4008  # eş zamanlı oturum limiti aşıldı
_WS_CODE_SERVER_ERROR = 1011  # beklenmeyen sunucu hatası

logger = get_logger(__name__)
router = APIRouter(prefix="/api/chat", tags=["chat"])

# ── Balina Radarı ─────────────────────────────────────────────────────────────
_WHALE_THRESHOLD_TL = 5_000.0  # Son 30 gün harcama eşiği
_WHALE_LOOKBACK_DAYS = 30
_WHALE_CACHE_TTL = 3_600  # Aynı (kullanıcı, yayın) için tekrar uyarı engeli (saniye)


async def _check_whale_status(
    user_id: int,
    username: str,
    stream_id: int,
    host_id: int,
) -> None:
    """
    Kullanıcı bir yayına katıldığında arka planda çalışır.
    Son 30 günlük satın alma toplamı eşiği geçiyorsa, yalnızca yayın sahibine
    WHALE_ALERT WebSocket eventi gönderir.
    KVKK: net tutar gönderilmez, yalnızca tier (VIP) bilgisi iletilir.
    """
    try:
        redis = await get_redis()
        cache_key = f"whale_alerted:{stream_id}:{user_id}"
        if await redis.exists(cache_key):
            return
    except Exception:
        pass  # Redis yoksa devam et, duplicate gönderim kabul edilebilir

    try:
        cutoff = datetime.now(UTC) - timedelta(days=_WHALE_LOOKBACK_DAYS)
        async with AsyncSessionLocal() as db:
            host_row = await db.execute(select(User.user_type).where(User.id == host_id))
            host_type = host_row.scalar_one_or_none()
            if not has_subscription(host_type):
                return  # Balina radarı yalnızca Pro host'lara gönderilir

            result = await db.execute(
                select(func.coalesce(func.sum(Purchase.price), 0.0)).where(
                    Purchase.buyer_id == user_id,
                    Purchase.created_at >= cutoff,
                )
            )
            total: float = float(result.scalar() or 0.0)

        if total < _WHALE_THRESHOLD_TL:
            return

        tier = "VIP"
        host_topic = f"chat:{stream_id}:u{host_id}"
        await ws_manager.publish(
            "chat_broadcast",
            host_topic,
            {
                "type": WS.WHALE_ALERT,
                "username": username,
                "tier": tier,
            },
        )
        logger.info(
            "[WHALE] Alert gönderildi | stream=%s user=%s tier=%s total=%.0f",
            stream_id,
            username,
            tier,
            total,
        )

        try:
            redis = await get_redis()
            await redis.setex(cache_key, _WHALE_CACHE_TTL, "1")
        except Exception:
            pass
    except Exception as exc:
        logger.warning("[WHALE] Kontrol başarısız | user=%s | %s", user_id, exc)


async def _handle_ws_message(
    *,
    websocket: WebSocket,
    payload: dict,
    svc: "ChatCommands",
    stream_id: int,
    user_id: int,
    username: str,
    profile_image_url: str | None,
    is_host: bool,
    host_id: int | None = None,
    room_name: str | None = None,
) -> None:
    """Gelen WS payload tipine göre ilgili işleyiciye yönlendirir.

    Desteklenen tipler: message, host_pin, countdown_start (host-only),
    countdown_cancel (host-only).
    """
    msg_type = payload.get("type")
    if msg_type == WS.MESSAGE:
        await _handle_chat_message(
            websocket=websocket,
            payload=payload,
            svc=svc,
            stream_id=stream_id,
            user_id=user_id,
            username=username,
            profile_image_url=profile_image_url,
            is_host=is_host,
            host_id=host_id,
            room_name=room_name,
        )
    elif msg_type == WS.HOST_PIN and is_host:
        await _handle_host_pin(stream_id=stream_id, payload=payload, username=username)
    elif msg_type == WS.COUNTDOWN_START and is_host:
        await _handle_countdown_event(stream_id=stream_id, event_type=WS.COUNTDOWN_START)
    elif msg_type == WS.COUNTDOWN_CANCEL and is_host:
        await _handle_countdown_event(stream_id=stream_id, event_type=WS.COUNTDOWN_CANCEL)


async def _handle_countdown_event(*, stream_id: int, event_type: str) -> None:
    """Geri sayım olayını Redis'e kaydeder ve tüm odaya yayınlar.

    COUNTDOWN_START: ends_at (UTC ms) Redis'e yazılır; geç bağlanan izleyiciler
    bağlantı anında aktif sayımı yakalayabilir.
    COUNTDOWN_CANCEL: Redis anahtarı silinir.
    """
    payload: dict = {"type": event_type}
    try:
        redis = await get_redis()
        key = f"countdown:{stream_id}"
        if event_type == WS.COUNTDOWN_START:
            ends_at = int(time.time() * 1000) + (_COUNTDOWN_DURATION_SECS * 1000)
            await redis.set(key, str(ends_at), ex=_COUNTDOWN_TTL_SECS)
            payload["ends_at"] = ends_at
        else:
            await redis.delete(key)
    except Exception as exc:
        logger.warning("[CHAT WS] Countdown Redis hatası | %s", exc)
    await publish_chat(stream_id, payload)


async def _handle_chat_message(
    *,
    websocket: WebSocket,
    payload: dict,
    svc: "ChatCommands",
    stream_id: int,
    user_id: int,
    username: str,
    profile_image_url: str | None,
    is_host: bool,
    host_id: int | None = None,
    room_name: str | None = None,
) -> None:
    """Sohbet mesajını işler: mute/shadowban kontrolleri yapılır, broadcast edilir."""
    content = str(payload.get("content", "")).strip()[:_MAX_MESSAGE_CHARS]
    if not content:
        return
    result = await svc.process_message(
        stream_id=stream_id,
        user_id=user_id,
        username=username,
        profile_image_url=profile_image_url,
        is_host=is_host,
        content=content,
    )
    if result is None:
        await safe_send_json(
            websocket,
            {
                "type": "error",
                "code": "muted",
            },
        )
        return
    if result.get("is_rate_limited"):
        await safe_send_json(
            websocket,
            {
                "type": "error",
                "code": "rate_limited",
            },
        )
        return
    if result.get("is_hidden"):
        # Shadowban / küfür: mesajı sadece gönderene yolla (ghost)
        await safe_send_json(websocket, result)
        return

    # ── Chat hızı sayacı (SwipeLive momentum için) ────────────────────────────
    try:
        from app.utils.redis_client import get_redis

        _redis = await get_redis()
        _tick_key = f"stream:chat_tick:{stream_id}"
        await _redis.incr(_tick_key)
        await _redis.expire(_tick_key, 90)  # 90s pencere
    except Exception:
        pass

    # ── Hype Meter: mesaj puanla, skoru güncelle, broadcast et ───────────────
    from app.core.hype_manager import hype_manager
    from app.utils.sentiment import calculate_message_hype

    delta = calculate_message_hype(content)
    if delta != 0:
        viewer_count = ws_manager.subscriber_count(f"chat:{stream_id}")
        new_score = await hype_manager.add_delta(
            stream_id,
            delta,
            user_id=user_id,
            viewer_count=max(1, viewer_count),
        )
        try:
            await publish_chat(
                stream_id,
                {
                    "type": WS.HYPE_UPDATE,
                    "score": round(new_score),
                },
            )
        except Exception as exc:
            logger.warning("[Hype] Broadcast başarısız | stream=%s | %s", stream_id, exc)

        # Auto-Highlight: oda için ilk kez 90 barajı geçildiyse 15s video çek
        if room_name and host_id and await hype_manager.should_highlight(stream_id, new_score):
            from app.core.task_queue import get_pool

            _pool = get_pool()
            if _pool:
                await _pool.enqueue_job(
                    "capture_hype_highlight",
                    room_name,
                    stream_id,
                    host_id,
                    _queue_name="video",
                    _job_id=f"highlight:{stream_id}",
                )
                logger.info("[Highlight] Video görevi kuyruğa alındı | stream_id=%s room=%s", stream_id, room_name)
            else:
                logger.warning("[Highlight] ARQ pool hazır değil, görev atlandı | stream_id=%s", stream_id)

        # Host uyarısı: eşik geçildiyse ve cooldown dolduysa
        if host_id and await hype_manager.should_alert(stream_id):
            await hype_manager.mark_alerted(stream_id)
            host_topic = f"chat:{stream_id}:u{host_id}"
            try:
                await ws_manager.publish(
                    "chat_broadcast",
                    host_topic,
                    {
                        "type": WS.HYPE_ALERT,
                    },
                )
            except Exception as exc:
                logger.warning("[Hype] Host alert gönderilemedi | stream=%s | %s", stream_id, exc)


async def _handle_host_pin(*, stream_id: int, payload: dict, username: str) -> None:
    """Host pin mesajını Redis'e kaydeder ve tüm izleyicilere yayınlar.

    Boş içerik = sabiti kaldır komutu; o da yayınlanır.
    """
    pin_content = str(payload.get("content", "")).strip()[:_MAX_PIN_CHARS]
    try:
        redis = await get_redis()
        pin_key = f"pin:{stream_id}"
        if pin_content:
            await redis.set(pin_key, pin_content, ex=_PIN_TTL_SECS)
        else:
            await redis.delete(pin_key)
    except Exception as exc:
        logger.warning("[CHAT WS] Pin Redis yazma hatası | %s", exc)
    await publish_chat(
        stream_id,
        {
            "type": WS.HOST_PIN,
            "content": pin_content,
            "username": username,
        },
    )


# Geriye dönük uyumluluk: streams.py / stream_service.py gibi modüller
# `from app.routers.chat import _publish_chat` şeklinde import edebilir.
_publish_chat = publish_chat


# ── WebSocket endpoint ────────────────────────────────────────────────────────
@router.websocket("/{stream_id}/ws")
async def chat_ws(stream_id: int, websocket: WebSocket):
    # ── 1. Bağlantıyı kabul et (token URL'de taşınmaz) ───────────────────────
    try:
        await websocket.accept()
    except Exception as exc:
        logger.error(
            "[CHAT WS] accept() başarısız | stream_id=%s | %s",
            stream_id,
            exc,
            exc_info=True,
        )
        return

    # ── 2. İlk mesajdan token al (5s timeout) ────────────────────────────────
    try:
        raw = await asyncio.wait_for(websocket.receive_json(), timeout=_WS_AUTH_TIMEOUT_SECS)
        token = raw.get("token", "") if isinstance(raw, dict) else ""
    except WebSocketDisconnect:
        # İstemci (kullanıcı) bağlantıyı zaten kopardı.
        # Kapatılacak bir socket kalmadığı için sessizce çık.
        return
    except (TimeoutError, Exception):
        # 5 saniye dolduysa veya başka bir hata olduysa bağlantıyı BİZ kapatıyoruz.
        with contextlib.suppress(RuntimeError):
            await websocket.close(code=_WS_CODE_UNAUTHORIZED)
        return

    user_id = decode_token(token)
    if not user_id:
        logger.warning("[CHAT WS] Geçersiz token, bağlantı kapatıldı | stream_id=%s", stream_id)
        await websocket.close(code=_WS_CODE_UNAUTHORIZED)
        return
    user_id_var.set(str(user_id))

    # ── 3. Doğrulama: Redis session cache → DB fallback ─────────────────────────
    is_host = False
    room_name = None
    username: str | None = None
    profile_image_url: str | None = None
    host_id: int | None = None

    try:
        # Kullanıcı verisini Redis session cache'den oku (DB connection'ı korur).
        # Cache miss → aşağıda DB'de sorgulanır.
        _need_db_user = True
        try:
            _rc = await get_redis()
            _raw_session = await _rc.get(f"session:user:{user_id}")
            if _raw_session:
                _ud = json.loads(_raw_session)
                _status_val = _ud.get("status", "")
                try:
                    _cached_status = UserStatus(_status_val)
                except ValueError:
                    _cached_status = None
                _cached_tv = _ud.get("token_version")
                if _cached_status == UserStatus.ACTIVE and _cached_tv is not None:
                    if _decode_token_version(token) != _cached_tv:
                        logger.warning(
                            "[CHAT WS] Geçersiz token_version (cache) | user_id=%s stream_id=%s", user_id, stream_id
                        )
                        await websocket.close(code=_WS_CODE_UNAUTHORIZED)
                        return
                    username = _ud.get("username")
                    profile_image_url = _ud.get("profile_image_thumb_url") or _ud.get("profile_image_url")
                    _need_db_user = False
                elif _cached_status is not None and _cached_status != UserStatus.ACTIVE:
                    await websocket.close(code=_WS_CODE_UNAUTHORIZED)
                    return
        except Exception:
            pass  # Redis erişim hatası → DB fallback'e düş

        # Stream + bilateral block + (cache miss ise user) tek DB oturumunda
        async with AsyncSessionLocal() as db:
            if _need_db_user:
                result = await db.execute(select(User).where(User.id == user_id))
                user = result.scalar_one_or_none()
                if not user or user.status != UserStatus.ACTIVE:
                    await websocket.close(code=_WS_CODE_UNAUTHORIZED)
                    return
                if _decode_token_version(token) != user.token_version:
                    logger.warning("[CHAT WS] Geçersiz token_version | user_id=%s stream_id=%s", user_id, stream_id)
                    await websocket.close(code=_WS_CODE_UNAUTHORIZED)
                    return
                username = user.username
                profile_image_url = user.profile_image_thumb_url or user.profile_image_url

            stream_result = await db.execute(select(LiveStream).where(LiveStream.id == stream_id))
            stream = stream_result.scalar_one_or_none()
            if stream:
                if not stream.is_live:
                    await safe_send_json(websocket, {"type": WS.STREAM_ENDED})
                    await websocket.close(code=1000)
                    return
                is_host = stream.host_id == user_id
                room_name = stream.room_name
                host_id = stream.host_id
            else:
                await websocket.close(code=_WS_CODE_UNAUTHORIZED)
                return

            # Bilateral block → auto-mute, aynı DB oturumunda (ikinci bağlantı yok)
            if not is_host and host_id:
                block = await db.scalar(
                    select(UserBlock)
                    .where(
                        (UserBlock.blocker_id == host_id) & (UserBlock.blocked_id == user_id)
                        | (UserBlock.blocker_id == user_id) & (UserBlock.blocked_id == host_id)
                    )
                    .limit(1)
                )
                if block:
                    try:
                        _mrc = await get_redis()
                        _mk = mute_key(stream_id)
                        await _mrc.sadd(_mk, str(user_id))
                        await _mrc.expire(_mk, 86400)  # TTL: yayın bitince otomatik temizlenir
                        logger.info(
                            "[CHAT WS] Auto-mute uygulandı | stream_id=%s user_id=%s host_id=%s",
                            stream_id,
                            user_id,
                            host_id,
                        )
                    except Exception as exc:
                        logger.warning(
                            "[CHAT WS] Auto-mute Redis yazma başarısız | stream_id=%s user_id=%s | %s",
                            stream_id,
                            user_id,
                            exc,
                        )

    except Exception as exc:
        logger.error(
            "[CHAT WS] DB doğrulama hatası | stream_id=%s user_id=%s | %s",
            stream_id,
            user_id,
            exc,
            exc_info=True,
        )
        with contextlib.suppress(Exception):
            await websocket.close(code=_WS_CODE_SERVER_ERROR)
        return

    # ── 4. Kick kontrolü ─────────────────────────────────────────────────────
    if not is_host:
        try:
            redis = await get_redis()
            if await redis.sismember(kick_key(stream_id), str(user_id)):
                await websocket.close(code=_WS_CODE_KICKED)
                logger.info(
                    "[CHAT WS] Kicklenen kullanıcı engellendi | stream_id=%s user_id=%s",
                    stream_id,
                    user_id,
                )
                return
        except Exception as exc:
            logger.warning(
                "[CHAT WS] Kick Redis kontrolü başarısız | stream_id=%s user_id=%s | %s",
                stream_id,
                user_id,
                exc,
            )

    # ── 5. Token klonlama / eş zamanlı oturum koruması ──────────────────────
    session_count = await register_ws_session(user_id)
    if session_count > MAX_CONCURRENT_SESSIONS:
        await release_ws_session(user_id)
        await websocket.close(code=_WS_CODE_SESSION_LIMIT)
        logger.warning(
            "[CHAT WS] Eş zamanlı oturum limiti aşıldı | stream_id=%s user_id=%s | count=%s limit=%s",
            stream_id,
            user_id,
            session_count,
            MAX_CONCURRENT_SESSIONS,
        )
        return

    # ── 6. Tüm doğrulamalar geçti → Gateway'e kaydet ─────────────────────────
    chat_topic = f"chat:{stream_id}"
    user_topic = f"chat:{stream_id}:u{user_id}"
    ws_manager.connect(websocket, chat_topic)
    ws_manager.connect(websocket, user_topic)
    logger.info(
        "[CHAT WS] BAĞLANDI | stream_id=%s user_id=%s | oda_abonesi=%s",
        stream_id,
        user_id,
        ws_manager.subscriber_count(chat_topic),
    )

    svc = ChatCommands()

    try:
        # ── 7. İzleyici sayacı ve katılma bildirimi ───────────────────────────
        current_viewer_count: int | None = None
        if not is_host and room_name:
            current_viewer_count = await svc.add_viewer(stream_id, room_name, username)
            if current_viewer_count < _SYSTEM_JOIN_THRESHOLD:
                await publish_chat(stream_id, {"type": WS.SYSTEM_JOIN, "username": username})
            if host_id:
                fire_and_forget(_check_whale_status(user_id, username, stream_id, host_id))

        # ── 8. Geçmiş mesajlar, mevcut izleyici sayısı ve mod durumu ─────────
        try:
            history_raw = await svc.load_history(stream_id)
            # Ghost mesajları filtrele: is_hidden=True olanları sadece kendi sahibi görür
            history = [m for m in history_raw if not m.get("is_hidden") or m.get("username") == username]
            if history:
                await safe_send_json(websocket, {"type": WS.HISTORY, "messages": history})

            if room_name:
                count = (
                    current_viewer_count if current_viewer_count is not None else await svc.get_viewer_count(stream_id)
                )
                await safe_send_json(websocket, {"type": WS.VIEWER_COUNT, "count": count})

            if not is_host:
                is_mod = await svc.get_mod_status(stream_id, user_id)
                if is_mod:
                    await safe_send_json(websocket, {"type": WS.MOD_STATUS, "is_mod": True})
                    logger.info(
                        "[CHAT WS] Moderatör bağlandı — mod_status gönderildi | stream_id=%s user_id=%s",
                        stream_id,
                        user_id,
                    )

            # Aktif pin varsa yeni bağlanana gönder
            try:
                _redis = await get_redis()
                _saved_pin = await _redis.get(f"pin:{stream_id}")
                if _saved_pin:
                    _pin_str = _saved_pin.decode() if isinstance(_saved_pin, bytes) else _saved_pin
                    await safe_send_json(websocket, {"type": WS.HOST_PIN, "content": _pin_str})
            except Exception:
                pass

            # Aktif geri sayım varsa yeni bağlanana ends_at ile gönder
            try:
                _cd_redis = await get_redis()
                _cd_raw = await _cd_redis.get(f"countdown:{stream_id}")
                if _cd_raw:
                    _ends_at = int(_cd_raw.decode() if isinstance(_cd_raw, bytes) else _cd_raw)
                    if _ends_at > int(time.time() * 1000):
                        await safe_send_json(
                            websocket,
                            {"type": WS.COUNTDOWN_START, "ends_at": _ends_at},
                        )
            except Exception:
                pass

        except Exception as exc:
            logger.warning(
                "[CHAT WS] Geçmiş/sayaç/mod_status gönderilemedi | stream_id=%s | %s",
                stream_id,
                exc,
            )

        # ── 9. Mesaj döngüsü (Gateway üzerinden) ─────────────────────────────
        from app.core.ws_gateway import ws_gateway as gateway

        async def on_message(payload: dict):
            await _handle_ws_message(
                websocket=websocket,
                payload=payload,
                svc=svc,
                stream_id=stream_id,
                user_id=user_id,
                username=username,
                profile_image_url=profile_image_url,
                is_host=is_host,
                host_id=host_id,
                room_name=room_name,
            )

        await gateway.run_message_loop(
            websocket=websocket,
            user_id=user_id,
            topic=str(stream_id),
            on_message=on_message,
            timeout_secs=_WS_RECEIVE_TIMEOUT_SECS,
        )

    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.warning(
            "[CHAT WS] BEKLENMEYEN HATA | stream_id=%s user_id=%s | %s",
            stream_id,
            user_id,
            exc,
        )
    finally:
        ws_manager.disconnect(websocket, chat_topic, user_topic)
        await release_ws_session(user_id)
        logger.info(
            "[CHAT WS] AYRILDI | stream_id=%s user_id=%s | oda_abonesi=%s",
            stream_id,
            user_id,
            ws_manager.subscriber_count(chat_topic),
        )
        if not is_host and room_name and username:
            from app.utils.redis_client import get_redis as _get_redis
            _redis = await _get_redis()
            _in_pip = await _redis.sismember(f"live:pip_viewer_set:{stream_id}", str(user_id))
            if not _in_pip:
                await svc.remove_viewer(stream_id, room_name, username)
