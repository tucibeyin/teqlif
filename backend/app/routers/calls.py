"""
Voice call signaling endpoints.

Flow:
  POST /start        → caller gets LK token; callee gets WS event + FCM push
  POST /{id}/accept  → callee gets LK token; caller gets WS call_accepted + FCM (backup for background)
  POST /{id}/reject  → caller gets WS call_rejected
  POST /{id}/end     → other party gets WS call_ended; LK room deleted
  POST /{id}/missed  → callee gets WS call_missed (caller-side 30s timeout)
  POST /{id}/ack     → (unauthenticated) Android FCM bg isolate ACK; triggers call_ringing to caller
  GET  /active       → returns current user's active/calling call (crash/reconnect recovery)
  GET  /history      → paginated call history for the current user
"""

import asyncio
import secrets
import time
import uuid
from datetime import UTC, datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import or_, select, text
from sqlalchemy import update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.constants import ws_types
from app.core.exceptions import (
    AppException,
    BadRequestException,
    ConflictException,
    ForbiddenException,
    NotFoundException,
)
from app.core.logger import get_logger
from app.core.task_queue import get_pool
from app.core.ws_manager import ws_manager
from app.database import AsyncSessionLocal, get_db
from app.models.call import Call, CallParticipant
from app.models.follow import Follow
from app.models.message_thread import MessageThread
from app.models.notification import Notification
from app.models.user import User
from app.services.apns_service import send_voip_push
from app.services.call_policy import CallPolicy
from app.services.call_presence import clear_presence, set_presence
from app.services.call_ws import broadcast_to_call_participants, send_to_user
from app.services.edge_orchestrator import ServiceType, orchestrator
from app.services.firebase_service import send_push
from app.services.livekit_service import lk_broadcast_delete
from app.use_cases.messages.queries.get_thread_status_query import _compute_can_call
from app.utils.auth import get_current_user
from app.utils.call_redis import (
    acquire_invite_lock,
    add_participant_redis,
    clear_call_redis,
    get_participants_redis,
    is_participant_redis,
    release_invite_lock,
    remove_participant_redis,
)
from app.utils.i18n import _get_t, get_locale

logger = get_logger(__name__)
router = APIRouter(prefix="/api/calls", tags=["calls"])

_DM_CHANNEL = "dm_broadcast"
_CALL_RING_TIMEOUT = 15  # seconds — Flutter client fires missed after this many seconds
_CALL_RING_TIMEOUT_BACKUP = _CALL_RING_TIMEOUT + 10  # ARQ backup fires 10s after client timeout


def _make_livekit_token(room_name: str, user: User) -> str:
    from livekit.api import AccessToken, VideoGrants

    grant = VideoGrants(
        room_join=True,
        room=room_name,
        can_publish=True,
        can_subscribe=True,
        can_publish_data=True,
    )
    return (
        AccessToken(settings.livekit_api_key, settings.livekit_api_secret)
        .with_identity(str(user.id))
        .with_name(user.username)
        .with_grants(grant)
        .to_jwt()
    )


@router.get("/{call_id}/callee-token")
async def get_callee_token(
    call_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    VoIP push token'ı taşımaz — callee, uyanınca bu endpoint'ten taze LK token'ını çeker.
    Sadece call.callee_id == current_user.id ise erişilebilir.
    """
    call = await db.get(Call, call_id)
    if not call or call.callee_id != current_user.id:
        raise NotFoundException()
    if call.status not in ("calling", "active"):
        logger.warning(
            "[CALL_PROCESS][IN] callee-token rejected — call not active | call_id=%d status=%s",
            call_id,
            call.status,
        )
        raise ConflictException()

    token = _make_livekit_token(call.room_name, current_user)
    logger.info(
        "[CALL_PROCESS][IN] callee-token issued | call_id=%d callee=%d room=%s",
        call_id,
        current_user.id,
        call.room_name,
    )
    return {
        "token": token,
        "livekit_url": call.livekit_url or (await orchestrator.allocate_node(ServiceType.MEDIA))["livekit_url"],
        "room_name": call.room_name,
    }


@router.get("/{call_id}/status")
async def get_call_status(
    call_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    stmt = select(Call).where(Call.id == call_id)
    result = await db.execute(stmt)
    call = result.scalars().first()
    if not call:
        raise NotFoundException()

    if current_user.id not in (call.caller_id, call.callee_id):
        raise ForbiddenException()

    return {
        "status": call.status,
        "accepted_at": call.accepted_at.isoformat() if call.accepted_at else None,
    }


# ── GET /api/calls/active ─────────────────────────────────────────────────────


@router.get("/active")
async def get_active_call(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Returns the caller's or callee's currently active/ringing call.
    Used by mobile client for crash recovery and WS-reconnect state restore.

    Response shape:
      { "active_call": { call_id, status, role, room_name, livekit_url,
                         token, other_user, accepted_at, created_at } }
    active_call is null when the user has no active call — always 200.
    """
    logger.info("[CALL_PROCESS][RECOVERY] get_active_call ENTER | user=%d", current_user.id)

    result = await db.execute(
        select(Call)
        .where(
            or_(Call.caller_id == current_user.id, Call.callee_id == current_user.id),
            Call.status.in_(["calling", "active"]),
        )
        .order_by(Call.started_at.desc())
        .limit(1)
    )
    call = result.scalar_one_or_none()

    if not call:
        logger.info("[CALL_PROCESS][RECOVERY] get_active_call → no active call | user=%d", current_user.id)
        return {"active_call": None}

    role = "caller" if call.caller_id == current_user.id else "callee"
    other_user_id = call.callee_id if role == "caller" else call.caller_id
    other_user = await db.get(User, other_user_id)

    # Always generate a fresh LK token — original token TTL may have elapsed after crash/restart.
    token = _make_livekit_token(call.room_name, current_user)

    logger.info(
        "[CALL_PROCESS][RECOVERY] get_active_call → found | call_id=%d status=%s role=%s "
        "caller=%d callee=%d other=%s token_len=%d",
        call.id,
        call.status,
        role,
        call.caller_id,
        call.callee_id,
        other_user.username if other_user else "?",
        len(token),
    )

    return {
        "active_call": {
            "call_id": call.id,
            "status": call.status,
            "role": role,
            "room_name": call.room_name,
            "livekit_url": call.livekit_url or (await orchestrator.allocate_node(ServiceType.MEDIA))["livekit_url"],
            "token": token,
            "other_user": {
                "id": other_user_id,
                "username": other_user.username if other_user else None,
                "avatar": (other_user.profile_image_thumb_url or other_user.profile_image_url) if other_user else None,
            },
            "accepted_at": call.accepted_at.isoformat() if call.accepted_at else None,
            "started_at": call.started_at.isoformat() if call.started_at else None,
        }
    }


async def _ws_broadcast(user_id: int, payload: dict) -> None:
    await ws_manager.publish(_DM_CHANNEL, f"dm:{user_id}", payload)
    event_type = payload.get("type", "")
    # Only replay non-terminal events — terminal events (call_ended/rejected/missed/unreachable) are
    # handled by backendStatus check on reconnect; storing them causes replay duplicates.
    if event_type.startswith("call_") and event_type not in (
        "call_ended",
        "call_rejected",
        "call_missed",
        "call_unreachable",
    ):
        await ws_manager.store_call_event(user_id, payload)


async def _push_unless_acked(
    call_id: int,
    callee_id: int,
    caller_id: int,
    room_name: str,
    callee_token: str,
) -> None:
    """
    Background task: WS online görünen callee için ACK bekler (max 500ms).
    ACK gelirse uygulama foreground'da → call_ringing caller'a gönderilir, push atlanır.
    Timeout → WS race condition veya arka plan → push gönder + uzun ACK bekle.
    """
    ack = await ws_manager.wait_for_call_ack(call_id, timeout=0.5)
    if ack:
        logger.info(
            "[CALL_PROCESS][RING] _push_unless_acked: WS ACK → call_ringing | call_id=%d caller=%d",
            call_id,
            caller_id,
        )
        await _ws_broadcast(caller_id, {"type": "call_ringing", "call_id": call_id})
    else:
        logger.info(
            "[CALL_PROCESS][RING] _push_unless_acked: no ACK (WS race/background) — push fallback | call_id=%d callee=%d",
            call_id,
            callee_id,
        )
        await _push_await_ring(callee_id, caller_id, call_id, room_name, callee_token)


async def _push_await_ring(
    callee_id: int,
    caller_id: int,
    call_id: int,
    room_name: str,
    callee_lk_token: str,
) -> None:
    """
    Push gönderir, ardından 8 saniye boyunca ACK bekler.
    ACK gelirse (callee cihazı teslim aldı) → call_ringing caller'a bildirilir.
    Timeout (callee ulaşılamaz) → call_unreachable caller'a gönderilir, call DB'de missed'a çekilir.
    Android: FCM bg handler POST /calls/{id}/ack → ACK (hızlı, ~1s).
    iOS VoIP: uyanır → WS reconnect → call_incoming_ack → ACK (2-4s).
    """
    try:
        async with AsyncSessionLocal() as db:
            callee = await db.get(User, callee_id)
            caller = await db.get(User, caller_id)
            if callee and caller:
                await _send_call_push(callee, caller, call_id, room_name, callee_lk_token, db)
            else:
                logger.warning(
                    "[CALL_PROCESS][RING] _push_await_ring: user not found | callee=%d caller=%d",
                    callee_id,
                    caller_id,
                )
                return
    except Exception as exc:
        logger.exception("[CALL_PROCESS][RING] _push_await_ring send push UNHANDLED | call_id=%d %s", call_id, exc)

    ack = await ws_manager.wait_for_call_ack(call_id, timeout=12.0)
    if ack:
        logger.info(
            "[CALL_PROCESS][RING] _push_await_ring: push ACK → call_ringing | call_id=%d caller=%d",
            call_id,
            caller_id,
        )
        await _ws_broadcast(caller_id, {"type": "call_ringing", "call_id": call_id})
    else:
        logger.info(
            "[CALL_PROCESS][RING] _push_await_ring: 12s timeout → call_unreachable | call_id=%d caller=%d",
            call_id,
            caller_id,
        )
        await _ws_broadcast(caller_id, {"type": "call_unreachable", "call_id": call_id})
        await _mark_call_unreachable(call_id, caller_id, callee_id)


async def _mark_call_unreachable(call_id: int, caller_id: int, callee_id: int) -> None:
    """Callee ulaşılamaz durumunda çağrıyı DB'de missed'a çeker, LiveKit odasını siler."""
    try:
        async with AsyncSessionLocal() as db:
            result = await db.execute(select(Call).where(Call.id == call_id).with_for_update())
            call = result.scalar_one_or_none()
            if not call or call.status != "calling":
                return
            room_name = call.room_name
            room_lk_url = call.livekit_url
            call.status = "missed"
            call.ended_at = datetime.now(UTC)
            caller = await db.get(User, caller_id)
            callee = await db.get(User, callee_id)
            if callee and caller:
                locale = get_locale(callee)
                t = _get_t(locale)
                title_raw = t.get("notifCallMissed", "")
                body_raw = t.get("notifCallMissedBody", "")
                try:
                    title = title_raw.format_map({"username": caller.username})
                    body = body_raw.format_map({"username": caller.username})
                except (KeyError, ValueError):
                    title = title_raw
                    body = body_raw
                db.add(
                    Notification(
                        user_id=callee_id,
                        type="call_missed",
                        title=title,
                        body=body,
                        related_id=caller_id,
                    )
                )
            await db.commit()
            # Callee'ye call_missed bildirimi — callee IncomingCallBar'ı kapatabilsin.
            await _ws_broadcast(callee_id, {"type": "call_missed", "call_id": call_id})
            # Callee background'daysa WS ulaşmaz; FCM ile de gönder —
            # background isolate FlutterCallkitIncoming.endCall() çağırarak bildirimi kapatır,
            # böylece sonraki aramada hasActiveCall=true kaynaklı otomatik red engellenir.
            if callee and caller:
                asyncio.create_task(_send_missed_call_push(callee, caller, call_id))
            try:
                await clear_call_redis(call_id)
            except Exception as _e:
                logger.warning("[CALL_PROCESS][RING] clear_call_redis FAILED | call_id=%d %s", call_id, _e)
            try:
                await clear_presence(caller_id)
                await clear_presence(callee_id)
            except Exception as _pe:
                logger.warning("[CALL_PROCESS][RING] clear_presence FAILED | call_id=%d %s", call_id, _pe)
            await lk_broadcast_delete(room_name, livekit_url=room_lk_url)
            logger.info("[CALL_PROCESS][RING] call marked missed (unreachable) | call_id=%d", call_id)
    except Exception as exc:
        logger.exception("[CALL_PROCESS][RING] _mark_call_unreachable UNHANDLED | call_id=%d %s", call_id, exc)


async def _send_call_push_bg(
    callee_id: int,
    caller_id: int,
    call_id: int,
    room_name: str,
    callee_lk_token: str,
) -> None:
    """Background wrapper for _send_call_push with its own DB session.

    Called via asyncio.create_task() so /start returns immediately without
    blocking on push delivery (which can take 1-3s per provider).
    """
    try:
        async with AsyncSessionLocal() as db:
            callee = await db.get(User, callee_id)
            caller = await db.get(User, caller_id)
            if callee and caller:
                await _send_call_push(callee, caller, call_id, room_name, callee_lk_token, db)
            else:
                logger.warning(
                    "[CALL_PROCESS][PUSH] _send_call_push_bg: user not found | callee=%s caller=%s",
                    callee_id,
                    caller_id,
                )
    except Exception as exc:
        logger.exception("[CALL_PROCESS][PUSH] _send_call_push_bg UNHANDLED | call_id=%d %s", call_id, exc)


async def _send_call_push(
    callee: User,
    caller: User,
    call_id: int,
    room_name: str,
    callee_token: str,
    db: AsyncSession,
) -> None:
    """VoIP push (iOS) veya FCM fallback gönderir.

    Token yaş stratejisi (WhatsApp pattern):
      - Taze token  (<= 7 gün): sadece VoIP — batarya dostu, hızlı
      - Stale token (8-30 gün): VoIP + FCM aynı anda — biri mutlaka ulaşır
      - Çok eski    (> 30 gün): FCM önce, VoIP best-effort
    """
    logger.info(
        "[CALL_PROCESS][PUSH] _send_call_push | callee=%d voip=%s fcm=%s",
        callee.id,
        f"{callee.voip_token[:10]}…" if callee.voip_token else "NONE",
        f"{callee.fcm_token[:10]}…" if callee.fcm_token else "NONE",
    )
    if not callee.fcm_token and not callee.voip_token:
        logger.warning("[CALL_PROCESS][PUSH] callee=%d has NO push tokens — push skipped", callee.id)
        return

    locale = get_locale(callee)
    t = _get_t(locale)

    title_raw = t.get("callNotifTitle", "")
    body_raw = t.get("callNotifBody", "Gelen Sesli Arama")

    try:
        title = title_raw.format_map({"username": caller.username})
        body = body_raw.format_map({"username": caller.username})
    except (KeyError, ValueError):
        title = title_raw
        body = body_raw

    # Reuse the livekit_url stored at call creation — never re-allocate here.
    # Re-allocating independently could pick a different node and split caller/callee.
    _call_row = await db.get(Call, call_id)
    _stored_lk_url = (
        _call_row.livekit_url
        if _call_row and _call_row.livekit_url
        else (await orchestrator.allocate_node(ServiceType.MEDIA))["livekit_url"]
    )

    # ack_token'ı Redis'ten çek — push payload'una göm (güvenli ACK doğrulaması için)
    _ack_token = ""
    try:
        from app.utils.redis_client import get_redis as _get_redis_push

        _r = await _get_redis_push()
        _stored = await _r.get(f"call_ack_token:{call_id}")
        if _stored:
            _ack_token = _stored
    except Exception as _exc:
        logger.warning("[CALL_PROCESS][PUSH] ack_token fetch failed | call_id=%d %s", call_id, _exc)

    # FCM payload: tam veri — Android flutter_callkit_incoming extra dict'i doğru map eder
    fcm_extra_data = {
        "call_id": str(call_id),
        "room_name": room_name,
        "caller_id": str(caller.id),
        "caller_username": caller.username,
        "caller_avatar": caller.profile_image_thumb_url or caller.profile_image_url or "",
        "livekit_url": _stored_lk_url,
        "callee_token": callee_token,
        "ack_token": _ack_token,
    }

    # VoIP (APNs) payload: self-contained — callee_token + livekit_url dahil.
    # iOS uyanınca HTTP fetch gerekmez; pre-connect hemen başlar (WhatsApp pattern).
    voip_extra_data = {
        "call_id": str(call_id),
        "room_name": room_name,
        "caller_id": str(caller.id),
        "caller_username": caller.username,
        "caller_avatar": caller.profile_image_thumb_url or caller.profile_image_url or "",
        "livekit_url": _stored_lk_url,
        "callee_token": callee_token,
        "ack_token": _ack_token,
    }

    # Token yaşını hesapla
    token_age_days = 999
    if callee.voip_token and callee.voip_token_updated_at:
        delta = datetime.now(UTC) - (
            callee.voip_token_updated_at
            if callee.voip_token_updated_at.tzinfo
            else callee.voip_token_updated_at.replace(tzinfo=UTC)
        )
        token_age_days = delta.days

    async def _try_voip() -> bool:
        """VoIP push dener; başarısızsa token'ı temizler. True döner → başarılı."""
        if not callee.voip_token:
            return False
        logger.info(
            "[CALL_PROCESS][PUSH] VoIP push attempt | callee=%d tokenAge=%dd token=%s…",
            callee.id,
            token_age_days,
            callee.voip_token[:10],
        )
        # Self-contained payload: callee_token + livekit_url dahil → Dart HTTP fetch'ini atlar.
        payload = {
            "aps": {"content-available": 1},
            **voip_extra_data,
        }
        success, bad_token = await send_voip_push(callee.voip_token, payload, sandbox=callee.apns_sandbox)
        logger.info(
            "[CALL_PROCESS][PUSH] VoIP push result | callee=%d success=%s bad_token=%s",
            callee.id,
            success,
            bad_token,
        )
        if bad_token:
            logger.warning("[CALL_PROCESS][PUSH] VoIP token invalid → clearing from DB | callee=%d", callee.id)
            callee.voip_token = None
            await db.commit()
        return success

    async def _try_fcm() -> None:
        """FCM push dener — data-only (is_silent=True) + yüksek öncelik + 45s TTL."""
        if not callee.fcm_token:
            logger.warning("[CALL_PROCESS][PUSH] FCM push skipped — no fcm_token | callee=%d", callee.id)
            return
        logger.info("[CALL_PROCESS][PUSH] FCM push attempt | callee=%d token=%s…", callee.id, callee.fcm_token[:10])
        try:
            await send_push(
                token=callee.fcm_token,
                title=title,
                body=body,
                badge=None,
                notif_type="incoming_call",
                extra_data=fcm_extra_data,
                # Data-only: flutter_callkit_incoming callkit UI'ını kendisi gösterir.
                # Sistem bildirimi + callkit double-UI'ını önler.
                is_silent=True,
                # 45s: çalma süresiyle uyumlu — Doze window'u aşmadan expire olur.
                ttl=45,
                android_channel_id="teqlif_calls",
            )
            logger.info("[CALL_PROCESS][PUSH] FCM push sent | callee=%d", callee.id)
        except Exception as exc:
            logger.warning("[CALL_PROCESS][PUSH] FCM push FAILED | callee=%d | %s", callee.id, exc)

    if callee.voip_token:
        if token_age_days <= 7:
            logger.info("[CALL_PROCESS][PUSH] strategy=VoIP_ONLY | tokenAge=%dd", token_age_days)
            ok = await _try_voip()
            if not ok:
                logger.info("[CALL_PROCESS][PUSH] VoIP failed → FCM fallback | callee=%d", callee.id)
                await _try_fcm()

        elif token_age_days <= 30:
            logger.info("[CALL_PROCESS][PUSH] strategy=VoIP+FCM_PARALLEL | tokenAge=%dd", token_age_days)
            await asyncio.gather(_try_voip(), _try_fcm())

        else:
            logger.info("[CALL_PROCESS][PUSH] strategy=FCM_FIRST+VoIP_BESTEFFORT | tokenAge=%dd", token_age_days)
            await asyncio.gather(_try_fcm(), _try_voip())
    else:
        logger.info("[CALL_PROCESS][PUSH] strategy=FCM_ONLY (no voip_token) | callee=%d", callee.id)
        await _try_fcm()


# ── POST /api/calls/start ─────────────────────────────────────────────────────


@router.post("/start")
async def start_call(
    body: dict,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    callee_id: int = body.get("callee_id")
    logger.info("[CALL_PROCESS][OUT] start_call ENTER | caller=%d callee_id=%s", current_user.id, callee_id)
    if not callee_id or callee_id == current_user.id:
        logger.warning(
            "[CALL_PROCESS][OUT] start_call REJECTED | reason=invalid_callee_id caller=%d callee_id=%s",
            current_user.id,
            callee_id,
        )
        raise BadRequestException()

    callee = await db.get(User, callee_id)
    if not callee:
        logger.warning(
            "[CALL_PROCESS][OUT] start_call REJECTED | reason=callee_not_found caller=%d callee_id=%d",
            current_user.id,
            callee_id,
        )
        raise NotFoundException()

    # Call permission: follow-based + toggle
    follows_callee = await db.scalar(
        select(Follow).where(
            Follow.follower_id == current_user.id,
            Follow.followed_id == callee_id,
            Follow.status == "accepted",
        )
    )
    followed_by_callee = await db.scalar(
        select(Follow).where(
            Follow.follower_id == callee_id,
            Follow.followed_id == current_user.id,
            Follow.status == "accepted",
        )
    )
    _call_user_a = min(current_user.id, callee_id)
    _call_user_b = max(current_user.id, callee_id)
    _call_thread = await db.scalar(
        select(MessageThread).where(
            MessageThread.user_a_id == _call_user_a,
            MessageThread.user_b_id == _call_user_b,
        )
    )
    if not _compute_can_call(
        viewer_follows_target=follows_callee is not None,
        target_follows_viewer=followed_by_callee is not None,
        thread_status=_call_thread.status if _call_thread else None,
        call_allowed=_call_thread.call_allowed if _call_thread else False,
    ):
        logger.warning(
            "[CALL_PROCESS][OUT] start_call REJECTED | reason=call_forbidden caller=%d callee=%d",
            current_user.id,
            callee_id,
        )
        raise AppException(status_code=403, code="CALL_FORBIDDEN")

    # Check if caller is already in an active call
    caller_busy = await db.scalar(
        select(Call).where(
            or_(Call.caller_id == current_user.id, Call.callee_id == current_user.id),
            Call.status.in_(["calling", "active"]),
        )
    )
    if caller_busy:
        is_caller_role = caller_busy.caller_id == current_user.id
        if is_caller_role and caller_busy.status == "calling":
            # Stale "calling" call where current user was the CALLER: callee never answered
            # (client crash / network failure / CallKit auto-dismiss race). Safe to auto-end.
            # We mark as "missed" (not "ended") and immediately notify the stale callee —
            # without this, callee would keep ringing for up to 35s until the ARQ timeout fires.
            stale_call_id = caller_busy.id
            stale_callee_id = caller_busy.callee_id
            stale_room_name = caller_busy.room_name
            stale_lk_url = caller_busy.livekit_url

            caller_busy.status = "missed"
            caller_busy.ended_at = datetime.now(UTC)

            stale_callee = await db.get(User, stale_callee_id)
            locale = get_locale(stale_callee) if stale_callee else get_locale(current_user)
            t = _get_t(locale)
            title_raw = t.get("notifCallMissed", "")
            body_raw = t.get("notifCallMissedBody", "")
            try:
                title = title_raw.format_map({"username": current_user.username})
                body = body_raw.format_map({"username": current_user.username})
            except (KeyError, ValueError):
                title = title_raw
                body = body_raw
            db.add(
                Notification(
                    user_id=stale_callee_id, type="call_missed", title=title, body=body, related_id=current_user.id
                )
            )
            await db.commit()

            asyncio.create_task(clear_presence(current_user.id))
            asyncio.create_task(clear_presence(stale_callee_id))
            await _ws_broadcast(stale_callee_id, {"type": "call_missed", "call_id": stale_call_id})
            await lk_broadcast_delete(stale_room_name, livekit_url=stale_lk_url)
            if stale_callee:
                await db.refresh(stale_callee)
                await _send_missed_call_push(stale_callee, current_user, stale_call_id)

            logger.info(
                "[CALL_PROCESS][OUT] start_call: stale CALLING → missed, callee notified | stale_call_id=%d caller=%d stale_callee=%d",
                stale_call_id,
                current_user.id,
                stale_callee_id,
            )
        else:
            # Either: (a) current user is active caller, (b) current user is callee in calling/active call.
            logger.warning(
                "[CALL_PROCESS][OUT] start_call REJECTED | reason=CALLER_BUSY caller=%d busy_call_id=%d role=%s",
                current_user.id,
                caller_busy.id,
                "caller" if is_caller_role else "callee",
            )
            raise AppException(status_code=409, message="Already in a call", code="CALLER_BUSY")

    # Callee'nin aranamaz durumda olup olmadığını kontrol et (ör. canlı yayın)
    await CallPolicy().check_callee_callable(callee)

    # Serialize concurrent start_call between this user pair at DB level.
    # Canonical ordering (min, max) ensures A→B and B→A fight for the exact same lock,
    # preventing split-brain where both directions pass the "not busy" check simultaneously.
    # pg_advisory_xact_lock holds until the transaction commits.
    # Namespace key 42 prevents collisions with other advisory lock usages in the app.
    _u_min, _u_max = min(current_user.id, callee_id), max(current_user.id, callee_id)
    await db.execute(text("SELECT pg_advisory_xact_lock(:u_min, :u_max)"), {"u_min": _u_min, "u_max": _u_max})

    # Check if callee is already in an active call
    active_call = await db.scalar(
        select(Call).where(
            or_(Call.caller_id == callee_id, Call.callee_id == callee_id), Call.status.in_(["calling", "active"])
        )
    )
    if active_call:
        logger.warning(
            "[CALL_PROCESS][OUT] start_call REJECTED | reason=USER_BUSY caller=%d callee=%d", current_user.id, callee_id
        )
        raise AppException(status_code=409, message="User is busy", code="USER_BUSY")

    room_name = f"call_{current_user.id}_{callee_id}_{int(time.time() * 1000)}_{secrets.token_hex(4)}"
    _livekit_url = (await orchestrator.allocate_node(ServiceType.MEDIA))["livekit_url"]
    call = Call(
        caller_id=current_user.id, callee_id=callee_id, room_name=room_name, status="calling", livekit_url=_livekit_url
    )
    db.add(call)
    await db.commit()
    await db.refresh(call)
    asyncio.create_task(set_presence(current_user.id, "ringing", call.id, [callee_id]))
    asyncio.create_task(set_presence(callee_id, "ringing", call.id, [current_user.id]))
    logger.info("[CALL_PROCESS][OUT] start_call: DB call created | call_id=%d room=%s", call.id, room_name)

    token = _make_livekit_token(room_name, current_user)
    callee_token = _make_livekit_token(room_name, callee)

    # ACK token: UUID4 — push/WS payload'a gömülür, callee ACK'inde doğrulanır
    ack_token = str(uuid.uuid4())
    await ws_manager.store_call_ack_token(call.id, ack_token)

    # Notify callee via WS (foreground) + FCM (background)
    ws_payload = {
        "type": "call_incoming",
        "call_id": call.id,
        "room_name": room_name,
        "caller_id": current_user.id,
        "caller_username": current_user.username,
        "caller_avatar": current_user.profile_image_thumb_url or current_user.profile_image_url or "",
        "livekit_url": call.livekit_url,
        "callee_token": callee_token,
        "ack_token": ack_token,
    }
    await _ws_broadcast(callee_id, ws_payload)
    callee_ws_connected = await ws_manager.is_dm_online(callee_id)
    if callee_ws_connected:
        # WS bağlı görünüyor: client'ın call_incoming_ack göndermesini arka planda bekle.
        # ACK gelirse foreground + WS teslim onaylandı → push atla (iOS CallKit flash önlenir).
        # ACK gelmezse WS race condition → push fallback. /start response'u engellenmez.
        asyncio.create_task(
            _push_unless_acked(
                call.id,
                callee_id,
                current_user.id,
                room_name,
                callee_token,
            )
        )
        logger.info(
            "[CALL_PROCESS][OUT] start_call: WS online — ACK guard armed | call_id=%d callee=%d",
            call.id,
            callee_id,
        )
    else:
        # Callee offline — push tek güvenilir teslimat yolu.
        # Fire-and-forget: APNs/FCM gecikmesi (1-3s) /start'ı engellemez.
        # ACK gelirse call_ringing; 8s timeout → call_unreachable.
        asyncio.create_task(_push_await_ring(callee_id, current_user.id, call.id, room_name, callee_token))
        logger.info(
            "[CALL_PROCESS][OUT] start_call: push+ring-wait scheduled | call_id=%d callee=%d voip=%s fcm=%s",
            call.id,
            callee_id,
            "YES" if callee.voip_token else "NO",
            "YES" if callee.fcm_token else "NO",
        )
    # Askıda kalan aramaları (Ghost calls) 35-40 sn sonra timeout'a çekmek için ARQ görevi ekle
    pool = get_pool()
    if pool:
        await pool.enqueue_job(
            "delayed_call_timeout_task",
            call.id,
            current_user.id,
            callee_id,
            _defer_by=timedelta(seconds=_CALL_RING_TIMEOUT_BACKUP),
            _job_id=f"call_timeout_{call.id}",
        )
        logger.info(
            "[CALL_PROCESS][OUT] start_call: ARQ timeout task enqueued | call_id=%d defer=%ds",
            call.id,
            _CALL_RING_TIMEOUT_BACKUP,
        )
    else:
        logger.warning(
            "[CALL_PROCESS][OUT] start_call: ARQ pool not available — timeout task NOT enqueued | call_id=%d", call.id
        )

    logger.info(
        "[CALL_PROCESS][OUT] start_call OK | call_id=%d caller=%d callee=%d room=%s callee_voip=%s callee_fcm=%s",
        call.id,
        current_user.id,
        callee_id,
        room_name,
        "YES" if callee.voip_token else "NO",
        "YES" if callee.fcm_token else "NO",
    )
    return {
        "call_id": call.id,
        "room_name": room_name,
        "livekit_url": call.livekit_url,
        "token": token,
    }


# ── POST /api/calls/{id}/ack ─────────────────────────────────────────────────


class CallAckBody(BaseModel):
    ack_token: str


@router.post("/{call_id}/ack")
async def call_incoming_ack_http(call_id: int, body: CallAckBody):
    """
    Unauthenticated. Android FCM background isolate bu endpoint'i push alındıktan
    sonra çağırır — auth token'a background isolate'den erişilemez.
    ack_token push payload'ında gömülü UUID4 ile doğrulanır; geçersiz token reddedilir.
    """
    await ws_manager.store_call_ack(call_id, body.ack_token)
    logger.info("[CALL_PROCESS][ACK] HTTP call_incoming_ack | call_id=%d", call_id)
    return {"ok": True}


# ── POST /api/calls/{id}/accept ───────────────────────────────────────────────


@router.post("/{call_id}/accept")
async def accept_call(
    call_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    logger.info("[CALL_PROCESS][IN] accept_call ENTER | call_id=%d callee=%d", call_id, current_user.id)
    # SELECT FOR UPDATE — eş zamanlı iki accept isteği race condition'ı önler
    result = await db.execute(select(Call).where(Call.id == call_id).with_for_update())
    call = result.scalar_one_or_none()
    if not call or call.callee_id != current_user.id:
        logger.warning("[CALL_PROCESS][IN] accept_call NOT FOUND | call_id=%d callee=%d", call_id, current_user.id)
        raise NotFoundException()
    if call.status != "calling":
        logger.warning("[CALL_PROCESS][IN] accept_call CONFLICT | call_id=%d current_status=%s", call_id, call.status)
        raise ConflictException()

    # Yerel değişkenlere al — commit sonrası SQLAlchemy attribute expire olmaz
    accepted_at = datetime.now(UTC)
    call.status = "active"
    call.accepted_at = accepted_at
    room_name = call.room_name
    caller_id = call.caller_id
    call_id_val = call.id
    await db.commit()
    asyncio.create_task(set_presence(caller_id, "in_call", call_id_val, [current_user.id]))
    asyncio.create_task(set_presence(current_user.id, "in_call", call_id_val, [caller_id]))

    # Send WS IMMEDIATELY before LK token generation.
    # Token gen takes ~200-500ms; the caller's TrackSubscribed event may already have fired
    # by the time WS arrives. Sending first eliminates that avoidable delay.
    await _ws_broadcast(
        caller_id,
        {
            "type": "call_accepted",
            "call_id": call_id_val,
            "room_name": room_name,
            "accepted_at": accepted_at.isoformat(),
        },
    )
    logger.info(
        "[CALL_PROCESS][IN] accept_call: call_accepted WS sent (pre-token-gen) | call_id=%d caller=%d",
        call_id_val,
        caller_id,
    )

    # FCM backup: WS is the primary channel but may be missed if caller's screen is locked
    # (iOS suspended) or WS is momentarily down. Silent data push wakes the app; on resume
    # WsService "connected" event triggers checkActiveCall() which restores the calling state
    # and opens the call screen.  iOS: content-available=1 wakes background fetch.
    caller_user = await db.get(User, caller_id)
    if caller_user and caller_user.fcm_token:
        logger.info(
            "[CALL_PROCESS][IN] accept_call: call_accepted FCM push → caller | call_id=%d caller=%d token=%s…",
            call_id_val,
            caller_id,
            caller_user.fcm_token[:10],
        )
        try:
            await send_push(
                token=caller_user.fcm_token,
                title="",
                body="",
                notif_type="call_accepted",
                extra_data={"call_id": str(call_id_val)},
                is_silent=True,
            )
            logger.info(
                "[CALL_PROCESS][IN] accept_call: call_accepted FCM sent | call_id=%d caller=%d",
                call_id_val,
                caller_id,
            )
        except Exception as push_err:
            logger.warning(
                "[CALL_PROCESS][IN] accept_call: call_accepted FCM FAILED (non-fatal) | call_id=%d caller=%d | %s",
                call_id_val,
                caller_id,
                push_err,
            )
    else:
        logger.info(
            "[CALL_PROCESS][IN] accept_call: call_accepted FCM skipped (no token) | call_id=%d caller=%d has_token=%s",
            call_id_val,
            caller_id,
            "NO",
        )

    _token_gen_start = time.monotonic()
    token = _make_livekit_token(room_name, current_user)
    _token_gen_ms = int((time.monotonic() - _token_gen_start) * 1000)

    logger.info(
        "[CALL_PROCESS][IN] accept_call OK | call_id=%d callee=%d caller=%d accepted_at=%s token_gen_ms=%d",
        call_id,
        current_user.id,
        caller_id,
        accepted_at.isoformat(),
        _token_gen_ms,
    )
    _lk_url = call.livekit_url or (await orchestrator.allocate_node(ServiceType.MEDIA))["livekit_url"]
    return {
        "call_id": call_id_val,
        "room_name": room_name,
        "livekit_url": _lk_url,
        "token": token,
        "accepted_at": accepted_at.isoformat(),
    }


# ── POST /api/calls/{id}/connected ───────────────────────────────────────────
# Called by the Flutter client when both sides reach CallStatus.connected (real
# audio data is flowing). Stamps connected_at for accurate duration measurement.


@router.post("/{call_id}/connected")
async def call_connected(
    call_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Call).where(Call.id == call_id))
    call = result.scalar_one_or_none()
    if not call or current_user.id not in (call.caller_id, call.callee_id):
        raise NotFoundException()
    if call.connected_at is None and call.status in ("active", "calling"):
        call.connected_at = datetime.now(UTC)
        await db.commit()
        logger.info(
            "[CALL_PROCESS] call_connected | call_id=%d by=%d connected_at=%s",
            call_id,
            current_user.id,
            call.connected_at.isoformat(),
        )
    return {"ok": True}


# ── POST /api/calls/{id}/reject ───────────────────────────────────────────────


@router.post("/{call_id}/reject")
async def reject_call(
    call_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    logger.info("[CALL_PROCESS][IN] reject_call ENTER | call_id=%d callee=%d", call_id, current_user.id)
    # SELECT FOR UPDATE serializes reject vs accept — prevents stale-read lost-update race
    # where reject reads "calling", accept commits "active", reject overwrites with "rejected".
    result = await db.execute(select(Call).where(Call.id == call_id).with_for_update())
    call = result.scalar_one_or_none()
    if not call or call.callee_id != current_user.id:
        logger.warning("[CALL_PROCESS][IN] reject_call NOT FOUND | call_id=%d callee=%d", call_id, current_user.id)
        raise NotFoundException()

    if call.status in ("ended", "missed", "rejected"):
        logger.info(
            "[CALL_PROCESS][IN] reject_call ALREADY TERMINAL | call_id=%d status=%s callee=%d",
            call_id,
            call.status,
            current_user.id,
        )
        return {"ok": True}

    if call.status == "active":
        # Call was already accepted — callee device sent a stale reject (ghost-call dismiss race).
        # Silently ignore: accepted calls must be ended via /end, not rejected.
        logger.info(
            "[CALL_PROCESS][IN] reject_call BLOCKED (call accepted) | call_id=%d callee=%d", call_id, current_user.id
        )
        return {"ok": True}

    room_name = call.room_name
    room_lk_url_reject = call.livekit_url
    caller_id = call.caller_id
    call_id_val = call.id
    call.status = "rejected"
    call.ended_at = datetime.now(UTC)
    await db.commit()
    asyncio.create_task(clear_presence(caller_id))
    asyncio.create_task(clear_presence(current_user.id))

    try:
        await clear_call_redis(call_id_val)
    except Exception as _e:
        logger.warning("[CALL_PROCESS][IN] reject_call: clear_call_redis FAILED | call_id=%d %s", call_id_val, _e)

    await _ws_broadcast(caller_id, {"type": "call_rejected", "call_id": call_id_val})
    caller = await db.get(User, caller_id)
    if caller and caller.fcm_token:
        logger.info("[CALL_PROCESS][IN] reject_call FCM push | call_id=%d caller=%s", call_id_val, caller.username)
        try:
            await send_push(
                token=caller.fcm_token,
                title="",
                body="",
                notif_type="call_rejected",
                extra_data={"call_id": str(call_id_val)},
                is_silent=True,
            )
        except Exception as _e:
            logger.warning("[CALL_PROCESS][IN] reject_call FCM push FAILED | call_id=%d %s", call_id_val, _e)

    # LK room'u sil — reject sonrası oda askıda kalıyordu
    await lk_broadcast_delete(room_name, livekit_url=room_lk_url_reject)

    logger.info(
        "[CALL_PROCESS][IN] reject_call OK | call_id=%d callee=%d caller=%d room=%s",
        call_id,
        current_user.id,
        caller_id,
        room_name,
    )
    return {"ok": True}


# ── POST /api/calls/{id}/end ──────────────────────────────────────────────────


@router.post("/{call_id}/end")
async def end_call(
    call_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    logger.info("[CALL_PROCESS][END] end_call ENTER | call_id=%d by=%d", call_id, current_user.id)
    result = await db.execute(select(Call).where(Call.id == call_id).with_for_update())
    call = result.scalar_one_or_none()
    if not call or current_user.id not in (call.caller_id, call.callee_id):
        logger.warning("[CALL_PROCESS][END] end_call NOT FOUND | call_id=%d by=%d", call_id, current_user.id)
        raise NotFoundException()

    # Idempotency: zaten bitmişse tekrar işleme, duplicate WS/FCM gönderme
    if call.status in ("ended", "rejected", "missed"):
        logger.info(
            "[CALL_PROCESS][END] end_call ALREADY TERMINAL | call_id=%d status=%s by=%d",
            call_id,
            call.status,
            current_user.id,
        )
        return {"ok": True}

    # Yerel değişkenlere al — commit sonrası SQLAlchemy attribute expire olmaz
    other_id = call.callee_id if current_user.id == call.caller_id else call.caller_id
    call_id_val = call.id
    room_name = call.room_name
    room_lk_url_end = call.livekit_url
    accepted_at = call.accepted_at

    ended_at = datetime.now(UTC)
    # Arama süresi hesapla (sadece bağlantı kurulmuş aramalarda)
    duration_seconds: int | None = None
    if accepted_at:
        acc = accepted_at if accepted_at.tzinfo else accepted_at.replace(tzinfo=UTC)
        duration_seconds = max(0, int((ended_at - acc).total_seconds()))

    # Use connected_at for duration if available (more accurate than accepted_at)
    connected_at = call.connected_at
    if connected_at:
        conn = connected_at if connected_at.tzinfo else connected_at.replace(tzinfo=UTC)
        duration_seconds = max(0, int((ended_at - conn).total_seconds()))

    # Grup katılımcılarının DB kayıtlarını güncelle
    await db.execute(
        sa_update(CallParticipant)
        .where(CallParticipant.call_id == call_id_val, CallParticipant.status == "joined")
        .values(status="ended")
        .execution_options(synchronize_session=False)
    )
    final_status = "ended" if accepted_at else "missed"
    call.status = final_status
    call.ended_at = ended_at
    call.duration_seconds = duration_seconds
    await db.commit()

    # FOR UPDATE above handles concurrent API-vs-API end_call.
    # NX lock handles API-vs-webhook race: whoever sets this key first wins.
    # NX lock WS broadcast ve Redis temizleme'den ÖNCE — duplicate tespit edilirse
    # temizlik yapıp döneriz, sahte bildirim gitmez.
    try:
        from app.utils.redis_client import get_redis as _get_redis

        _redis = await _get_redis()
        if not await _redis.set(f"call_ended_sent:{call_id_val}", "api", ex=300, nx=True):
            logger.info("[CALL_PROCESS][END] end_call: duplicate suppressed by Redis NX | call_id=%d", call_id_val)
            try:
                await clear_call_redis(call_id_val)
            except Exception:
                pass
            asyncio.create_task(clear_presence(current_user.id))
            asyncio.create_task(clear_presence(other_id))
            return {"ok": True}
    except Exception:
        pass  # Redis failure is non-fatal — proceed without webhook dedup

    ws_type = f"call_{final_status}"
    # Grup katılımcılarına bildir — call:{id}:participants SET clear_call_redis'ten önce okunmalı
    await broadcast_to_call_participants(call_id_val, {"type": ws_type, "call_id": call_id_val})
    # Orijinal karşı taraf (1-on-1 ve grup aramaları için)
    await _ws_broadcast(other_id, {"type": ws_type, "call_id": call_id_val})
    other_user = await db.get(User, other_id)
    if other_user and other_user.fcm_token:
        logger.info(
            f"[Calls] Sending '{ws_type}' FCM push to {other_user.username} from end_call endpoint (call_id={call_id})"
        )
        try:
            await send_push(
                token=other_user.fcm_token,
                title="",
                body="",
                notif_type=ws_type,
                extra_data={"call_id": str(call_id_val)},
                is_silent=True,
            )
        except Exception as push_err:
            logger.warning(f"[Calls] Failed to send 'call_ended' push: {push_err}")

    # Redis temizleme — broadcast'lerden SONRA (participants SET'i artık okunmadı)
    try:
        await clear_call_redis(call_id_val)
    except Exception as _e:
        logger.warning("[CALL_PROCESS][END] end_call: clear_call_redis FAILED | call_id=%d %s", call_id_val, _e)
    asyncio.create_task(clear_presence(current_user.id))
    asyncio.create_task(clear_presence(other_id))

    await lk_broadcast_delete(room_name, livekit_url=room_lk_url_end)

    logger.info(
        "[CALL_PROCESS][END] end_call OK | call_id=%d by=%d duration=%ss",
        call_id,
        current_user.id,
        duration_seconds,
    )
    return {"ok": True}


# ── POST /api/calls/{id}/missed ───────────────────────────────────────────────


async def _send_missed_call_push(callee: User, caller: User, call_id: int) -> None:
    if not callee.fcm_token:
        return
    logger.info(f"[Calls] Sending 'call_missed' FCM push to {callee.username}")
    locale = get_locale(callee)
    t = _get_t(locale)

    title_raw = t.get("notifCallMissed", "")
    body_raw = t.get("notifCallMissedBody", "")

    try:
        title = title_raw.format_map({"username": caller.username})
        body = body_raw.format_map({"username": caller.username})
    except (KeyError, ValueError):
        title = title_raw
        body = body_raw

    try:
        await send_push(
            token=callee.fcm_token,
            title=title,
            body=body,
            notif_type="call_missed",
            extra_data={"caller_username": caller.username, "related_id": str(caller.id), "call_id": str(call_id)},
            content_available=True,
        )
    except Exception as _e:
        logger.warning("[CALL_PROCESS][IN] missed_call FCM push FAILED | call_id=%d %s", call_id, _e)


@router.post("/{call_id}/missed")
async def missed_call(
    call_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    logger.info("[CALL_PROCESS][END] missed_call ENTER | call_id=%d caller=%d", call_id, current_user.id)
    result = await db.execute(select(Call).where(Call.id == call_id).with_for_update())
    call = result.scalar_one_or_none()
    if not call or call.caller_id != current_user.id:
        logger.warning("[CALL_PROCESS][END] missed_call NOT FOUND | call_id=%d caller=%d", call_id, current_user.id)
        raise NotFoundException()

    if call.status == "calling":
        call.status = "missed"
        call.ended_at = datetime.now(UTC)

        # Callee'yi bir kez çek — locale için ve push için aynı obje kullanılır
        callee = await db.get(User, call.callee_id)
        locale = get_locale(callee) if callee else get_locale(current_user)
        t = _get_t(locale)

        title_raw = t.get("notifCallMissed", "")
        body_raw = t.get("notifCallMissedBody", "")

        try:
            title = title_raw.format_map({"username": current_user.username})
            body = body_raw.format_map({"username": current_user.username})
        except (KeyError, ValueError):
            title = title_raw
            body = body_raw

        n = Notification(user_id=call.callee_id, type="call_missed", title=title, body=body, related_id=current_user.id)
        db.add(n)

        await db.commit()
        asyncio.create_task(clear_presence(current_user.id))
        asyncio.create_task(clear_presence(call.callee_id))

        try:
            await clear_call_redis(call.id)
        except Exception as _e:
            logger.warning("[CALL_PROCESS][END] missed_call: clear_call_redis FAILED | call_id=%d %s", call.id, _e)

        await _ws_broadcast(call.callee_id, {"type": "call_missed", "call_id": call.id})
        await lk_broadcast_delete(call.room_name, livekit_url=call.livekit_url)

        if callee:
            # commit sonrası expire olan attribute'ları yenile
            await db.refresh(callee)
            await _send_missed_call_push(callee, current_user, call_id)

    logger.info("[CALL_PROCESS][END] missed_call OK | call_id=%d caller=%d", call_id, current_user.id)
    return {"ok": True}


# ── History ──────────────────────────────────────────────────────────────────


@router.get("/history")
async def get_call_history(
    page: int = 1,
    per_page: int = 20,
    filter: str = "all",  # "all" | "missed" | "incoming" | "outgoing"
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Paginated call history for the current user.

    Returns newest-first. Each item includes role (caller/callee), status,
    duration_seconds, started_at, and the other participant's public profile.

    filter:
      all      — every call the user participated in
      missed   — calls where status=missed and user is callee
      incoming — user was callee (any status)
      outgoing — user was caller (any status)
    """
    if per_page < 1 or per_page > 100:
        raise BadRequestException()
    if page < 1:
        raise BadRequestException()

    uid = current_user.id
    offset = (page - 1) * per_page

    if filter == "all":
        filter_where = or_(Call.caller_id == uid, Call.callee_id == uid)
        stmt = select(Call).where(filter_where).order_by(Call.started_at.desc()).limit(per_page).offset(offset)
    else:
        if filter == "missed":
            filter_where = (Call.callee_id == uid) & (Call.status == "missed")
        elif filter == "incoming":
            filter_where = Call.callee_id == uid
        elif filter == "outgoing":
            filter_where = Call.caller_id == uid
        else:
            filter_where = or_(Call.caller_id == uid, Call.callee_id == uid)
        stmt = select(Call).where(filter_where).order_by(Call.started_at.desc()).limit(per_page).offset(offset)

    result = await db.execute(stmt)
    calls = result.scalars().all()

    # Collect all unique other-user IDs in one query
    other_ids = set()
    for c in calls:
        other_ids.add(c.callee_id if c.caller_id == uid else c.caller_id)

    other_users: dict[int, User] = {}
    if other_ids:
        users_result = await db.execute(select(User).where(User.id.in_(other_ids)))
        for u in users_result.scalars().all():
            other_users[u.id] = u

    items = []
    for c in calls:
        role = "caller" if c.caller_id == uid else "callee"
        other_id = c.callee_id if role == "caller" else c.caller_id
        other = other_users.get(other_id)
        items.append(
            {
                "call_id": c.id,
                "status": c.status,
                "role": role,
                "duration_seconds": c.duration_seconds,
                "started_at": c.started_at.isoformat() if c.started_at else None,
                "accepted_at": c.accepted_at.isoformat() if c.accepted_at else None,
                "ended_at": c.ended_at.isoformat() if c.ended_at else None,
                "other_user": {
                    "id": other_id,
                    "username": other.username if other else None,
                    "avatar": (other.profile_image_thumb_url or other.profile_image_url) if other else None,
                }
                if other
                else None,
            }
        )

    has_more = len(calls) == per_page

    logger.info(
        "[CALL_PROCESS][HISTORY] get_call_history | user=%d filter=%s page=%d per_page=%d count=%d has_more=%s",
        uid,
        filter,
        page,
        per_page,
        len(items),
        has_more,
    )
    return {
        "items": items,
        "page": page,
        "per_page": per_page,
        "has_more": has_more,
    }


# ── Grup Arama: Katılımcı Yönetimi ───────────────────────────────────────────


async def _participant_list_payload(call_id: int, db: AsyncSession) -> list[dict]:
    """Return joined participants as a list of dicts (for API responses and WS payloads)."""
    result = await db.execute(
        select(CallParticipant, User)
        .join(User, User.id == CallParticipant.user_id)
        .where(
            CallParticipant.call_id == call_id,
            CallParticipant.status == "joined",
        )
    )
    rows = result.all()
    return [
        {
            "user_id": cp.user_id,
            "username": u.username,
            "avatar": u.profile_image_thumb_url or u.profile_image_url,
            "role": cp.role,
            "status": cp.status,
        }
        for cp, u in rows
    ]


# ── POST /api/calls/{call_id}/invite ─────────────────────────────────────────


@router.post("/{call_id}/invite")
async def invite_to_call(
    call_id: int,
    body: dict,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    invitee_id: int = body.get("invitee_id")
    logger.info(
        "[CALL_GROUP][INVITE] invite_to_call ENTER | call_id=%d by=%d invitee=%s", call_id, current_user.id, invitee_id
    )
    if not invitee_id or invitee_id == current_user.id:
        raise BadRequestException()

    call = await db.get(Call, call_id)
    if not call or call.status != "active":
        raise NotFoundException()

    # Requester must be a current participant (caller, callee, or joined guest)
    is_in_call = current_user.id in (call.caller_id, call.callee_id) or await is_participant_redis(
        call_id, current_user.id
    )
    if not is_in_call:
        raise ForbiddenException()

    # Requester must follow invitee
    follows = await db.scalar(
        select(Follow).where(
            Follow.follower_id == current_user.id,
            Follow.followed_id == invitee_id,
            Follow.status == "accepted",
        )
    )
    if not follows:
        raise ForbiddenException()

    invitee = await db.get(User, invitee_id)
    if not invitee:
        raise NotFoundException()

    # Check max participants
    current_count = len(await get_participants_redis(call_id))
    if current_count >= call.max_participants:
        raise ConflictException()

    # Invitee must not already be in another active call
    invitee_busy = await db.scalar(
        select(Call).where(
            or_(Call.caller_id == invitee_id, Call.callee_id == invitee_id), Call.status.in_(["calling", "active"])
        )
    )
    if invitee_busy:
        raise ConflictException()

    # Invitee must not already be a participant of THIS call
    existing = await db.scalar(
        select(CallParticipant).where(
            CallParticipant.call_id == call_id,
            CallParticipant.user_id == invitee_id,
            CallParticipant.status.in_(["invited", "ringing", "joined"]),
        )
    )
    if existing:
        raise ConflictException()

    # Race condition guard: only one in-flight invite per user+call
    if not await acquire_invite_lock(call_id, invitee_id):
        raise ConflictException()

    now = datetime.now(UTC)
    livekit_token = _make_livekit_token(call.room_name, invitee)

    cp = CallParticipant(
        call_id=call_id,
        user_id=invitee_id,
        role="guest",
        status="invited",
        invited_by=current_user.id,
        livekit_token=livekit_token,
        invited_at=now,
        ringing_at=now,
    )
    db.add(cp)
    await db.commit()
    await db.refresh(cp)

    # Schedule timeout task (30s)
    pool = get_pool()
    if pool:
        await pool.enqueue_job(
            "invite_timeout_task",
            call_id,
            invitee_id,
            cp.id,
            _defer_by=timedelta(seconds=30),
            _job_id=f"invite_timeout_{call_id}_{invitee_id}",
        )
        logger.info("[CALL_GROUP][INVITE] ARQ timeout task enqueued | call_id=%d invitee=%d", call_id, invitee_id)

    _invite_lk_url = call.livekit_url or (await orchestrator.allocate_node(ServiceType.MEDIA))["livekit_url"]

    # WS: invite notification to invitee
    ws_invite_payload = {
        "type": ws_types.CALL_GROUP_INVITE,
        "call_id": call_id,
        "room_name": call.room_name,
        "livekit_url": _invite_lk_url,
        "livekit_token": livekit_token,
        "inviter_id": current_user.id,
        "inviter_username": current_user.username,
        "inviter_avatar": current_user.profile_image_thumb_url or current_user.profile_image_url or "",
        "participant_id": cp.id,
    }
    await send_to_user(invitee_id, ws_invite_payload)

    # FCM fallback — send regular (not VoIP) push if invitee is not WS-connected
    invitee_online = await ws_manager.is_dm_online(invitee_id)
    if not invitee_online and invitee.fcm_token:
        logger.info("[CALL_GROUP][INVITE] invitee offline → FCM push | call_id=%d invitee=%d", call_id, invitee_id)
        try:
            await send_push(
                token=invitee.fcm_token,
                title=current_user.username,
                body="Sizi aktif bir aramaya davet ediyor",
                notif_type="call_group_invite",
                extra_data={
                    "call_id": str(call_id),
                    "room_name": call.room_name,
                    "livekit_url": _invite_lk_url,
                    "livekit_token": livekit_token,
                    "inviter_id": str(current_user.id),
                    "inviter_username": current_user.username,
                    "inviter_avatar": current_user.profile_image_thumb_url or current_user.profile_image_url or "",
                    "participant_id": str(cp.id),
                },
            )
        except Exception as fcm_err:
            logger.warning("[CALL_GROUP][INVITE] FCM push failed (non-fatal) | %s", fcm_err)

    # WS: notify existing participants that an invite was sent
    await broadcast_to_call_participants(
        call_id,
        {
            "type": ws_types.CALL_PARTICIPANT_INVITED,
            "call_id": call_id,
            "invitee_id": invitee_id,
            "invitee_username": invitee.username,
            "inviter_id": current_user.id,
        },
    )

    logger.info(
        "[CALL_GROUP][INVITE] invite OK | call_id=%d by=%d invitee=%d cp_id=%d",
        call_id,
        current_user.id,
        invitee_id,
        cp.id,
    )
    return {"participant_id": cp.id, "invitee_id": invitee_id, "status": "invited"}


# ── POST /api/calls/{call_id}/participants/{user_id}/accept ───────────────────


@router.post("/{call_id}/participants/{user_id}/accept")
async def accept_group_invite(
    call_id: int,
    user_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if current_user.id != user_id:
        raise ForbiddenException()

    logger.info("[CALL_GROUP][ACCEPT] accept_group_invite ENTER | call_id=%d user=%d", call_id, user_id)

    call = await db.get(Call, call_id)
    if not call or call.status != "active":
        raise NotFoundException()

    result = await db.execute(
        select(CallParticipant)
        .where(
            CallParticipant.call_id == call_id,
            CallParticipant.user_id == user_id,
            CallParticipant.status == "invited",
        )
        .with_for_update()
    )
    cp = result.scalar_one_or_none()
    if not cp:
        raise NotFoundException()

    now = datetime.now(UTC)
    cp.status = "joined"
    cp.joined_at = now
    await db.commit()

    # Track in Redis
    await add_participant_redis(call_id, user_id)

    # Cancel invite timeout task
    pool = get_pool()
    if pool:
        try:
            await pool.abort_job(f"invite_timeout_{call_id}_{user_id}")
        except Exception as e:
            logger.debug("[CALL_GROUP][ACCEPT] abort_job failed (non-fatal): %s", e)

    # Release invite lock
    await release_invite_lock(call_id, user_id)

    # Broadcast joined event to all participants
    await broadcast_to_call_participants(
        call_id,
        {
            "type": ws_types.CALL_PARTICIPANT_JOINED,
            "call_id": call_id,
            "user_id": user_id,
            "username": current_user.username,
            "avatar": current_user.profile_image_thumb_url or current_user.profile_image_url or "",
        },
    )

    participants = await _participant_list_payload(call_id, db)

    logger.info("[CALL_GROUP][ACCEPT] accept OK | call_id=%d user=%d", call_id, user_id)
    return {
        "livekit_token": cp.livekit_token,
        "livekit_url": call.livekit_url or (await orchestrator.allocate_node(ServiceType.MEDIA))["livekit_url"],
        "room_name": call.room_name,
        "participants": participants,
    }


# ── POST /api/calls/{call_id}/participants/{user_id}/reject ───────────────────


@router.post("/{call_id}/participants/{user_id}/reject")
async def reject_group_invite(
    call_id: int,
    user_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if current_user.id != user_id:
        raise ForbiddenException()

    logger.info("[CALL_GROUP][REJECT] reject_group_invite ENTER | call_id=%d user=%d", call_id, user_id)

    result = await db.execute(
        select(CallParticipant)
        .where(
            CallParticipant.call_id == call_id,
            CallParticipant.user_id == user_id,
            CallParticipant.status.in_(["invited", "ringing"]),
        )
        .with_for_update()
    )
    cp = result.scalar_one_or_none()
    if not cp:
        return {"ok": True}  # idempotent

    invited_by = cp.invited_by
    cp.status = "rejected"
    cp.left_at = datetime.now(UTC)
    await db.commit()

    # Cancel timeout task
    pool = get_pool()
    if pool:
        try:
            await pool.abort_job(f"invite_timeout_{call_id}_{user_id}")
        except Exception as e:
            logger.debug("[CALL_GROUP][REJECT] abort_job (non-fatal): %s", e)

    await release_invite_lock(call_id, user_id)

    # Notify inviter
    if invited_by:
        await send_to_user(
            invited_by,
            {
                "type": ws_types.CALL_PARTICIPANT_REJECTED,
                "call_id": call_id,
                "user_id": user_id,
                "username": current_user.username,
            },
        )

    logger.info("[CALL_GROUP][REJECT] reject OK | call_id=%d user=%d invited_by=%s", call_id, user_id, invited_by)
    return {"ok": True}


# ── POST /api/calls/{call_id}/participants/{user_id}/remove ──────────────────


@router.post("/{call_id}/participants/{user_id}/remove")
async def remove_participant(
    call_id: int,
    user_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    logger.info(
        "[CALL_GROUP][REMOVE] remove_participant ENTER | call_id=%d by=%d target=%d", call_id, current_user.id, user_id
    )

    call = await db.get(Call, call_id)
    if not call or call.status != "active":
        raise NotFoundException()

    # Only the initiator (original caller) can remove participants
    if current_user.id != call.caller_id:
        raise ForbiddenException()

    result = await db.execute(
        select(CallParticipant)
        .where(
            CallParticipant.call_id == call_id,
            CallParticipant.user_id == user_id,
            CallParticipant.status == "joined",
        )
        .with_for_update()
    )
    cp = result.scalar_one_or_none()
    if not cp:
        raise NotFoundException()

    now = datetime.now(UTC)
    cp.status = "removed"
    cp.left_at = now
    await db.commit()

    await remove_participant_redis(call_id, user_id)

    removed_user = await db.get(User, user_id)

    # Notify the removed user first (special personal message)
    await send_to_user(
        user_id,
        {
            "type": ws_types.CALL_PARTICIPANT_REMOVED,
            "call_id": call_id,
            "user_id": user_id,
            "removed_by": current_user.id,
            "self_removed": True,
        },
    )

    # Broadcast to remaining participants
    await broadcast_to_call_participants(
        call_id,
        {
            "type": ws_types.CALL_PARTICIPANT_REMOVED,
            "call_id": call_id,
            "user_id": user_id,
            "username": removed_user.username if removed_user else None,
            "removed_by": current_user.id,
            "self_removed": False,
        },
        exclude_user_id=user_id,
    )

    logger.info("[CALL_GROUP][REMOVE] remove OK | call_id=%d target=%d by=%d", call_id, user_id, current_user.id)
    return {"ok": True}


# ── POST /api/calls/{call_id}/participants/{user_id}/leave ────────────────────


@router.post("/{call_id}/participants/{user_id}/leave")
async def leave_group_call(
    call_id: int,
    user_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Davetli kişi grubu kendi isteğiyle terk eder. Aramayı herkes için bitirmez."""
    if current_user.id != user_id:
        raise ForbiddenException()

    logger.info("[CALL_GROUP][LEAVE] leave_group_call ENTER | call_id=%d user=%d", call_id, user_id)

    result = await db.execute(
        select(CallParticipant)
        .where(
            CallParticipant.call_id == call_id,
            CallParticipant.user_id == user_id,
            CallParticipant.status == "joined",
        )
        .with_for_update()
    )
    cp = result.scalar_one_or_none()
    if not cp:
        return {"ok": True}  # idempotent

    cp.status = "left"
    cp.left_at = datetime.now(UTC)
    await db.commit()

    await remove_participant_redis(call_id, user_id)

    call = await db.get(Call, call_id)
    payload = {
        "type": ws_types.CALL_PARTICIPANT_LEFT,
        "call_id": call_id,
        "user_id": user_id,
        "username": current_user.username,
    }

    # Kalan guest'lere bildir
    await broadcast_to_call_participants(call_id, payload, exclude_user_id=user_id)

    # Orijinal 1-on-1 çiftine bildir (Redis SET'inde değiller)
    if call:
        for uid in {call.caller_id, call.callee_id} - {user_id}:
            await send_to_user(uid, payload)

    logger.info("[CALL_GROUP][LEAVE] leave OK | call_id=%d user=%d", call_id, user_id)
    return {"ok": True}


# ── GET /api/calls/{call_id}/participants ─────────────────────────────────────


@router.get("/{call_id}/participants")
async def get_call_participants(
    call_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    call = await db.get(Call, call_id)
    if not call:
        raise NotFoundException()

    # Must be a participant or the call's original caller/callee
    is_authorized = current_user.id in (call.caller_id, call.callee_id) or await is_participant_redis(
        call_id, current_user.id
    )
    if not is_authorized:
        raise ForbiddenException()

    participants = await _participant_list_payload(call_id, db)
    logger.debug(
        "[CALL_GROUP][PARTICIPANTS] get | call_id=%d user=%d count=%d", call_id, current_user.id, len(participants)
    )
    return {"participants": participants}
