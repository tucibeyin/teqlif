import asyncio
import contextlib
import json
import os
import tempfile
from datetime import UTC

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants.media_limits import FILE_MAX_BYTES, IMAGE_MAX_BYTES, VIDEO_MAX_BYTES, VOICE_MAX_BYTES
from app.constants.ws_types import MSG_DELIVERED
from app.models.message import DirectMessage
from app.core.defender import MAX_CONCURRENT_SESSIONS, register_ws_session, release_ws_session
from app.core.exceptions import (  # BadRequestException imported above
    BadRequestException,
    ForbiddenException,
    NotFoundException,
)
from app.core.log_context import user_id_var
from app.core.logger import fire_and_forget, get_logger
from app.core.rate_limit import get_user_id_or_ip, limiter
from app.core.uow import SqlAlchemyUnitOfWork
from app.core.ws_manager import ws_manager
from app.database import AsyncSessionLocal, get_db, get_uow
from app.models.enums import UserStatus
from app.models.message_thread import MessageThread
from app.models.user import User
from app.schemas.message import ConversationOut, MediaContentType, MessageOut, MessageRequestOut, SendMessageIn
from app.schemas.notification import UnreadCountOut
from app.services.dm_broadcast import DM_CHANNEL, broadcast_dm
from app.services.relationship_service import RelationshipStateService
from app.use_cases.messages.commands.accept_message_request_command import AcceptMessageRequestCommand
from app.use_cases.messages.commands.decline_message_request_command import DeclineMessageRequestCommand
from app.use_cases.messages.commands.delete_conversation_command import DeleteConversationCommand
from app.use_cases.messages.commands.delete_message_command import DeleteMessageCommand
from app.use_cases.messages.commands.dismiss_message_request_command import DismissMessageRequestCommand
from app.use_cases.messages.commands.flag_message import FlagMessageCommand
from app.use_cases.messages.commands.mark_messages_read_command import MarkMessagesReadCommand
from app.use_cases.messages.commands.send_direct_message import SendDirectMessageCommand
from app.use_cases.messages.commands.send_media_message_command import SendMediaMessageCommand
from app.use_cases.messages.queries.get_conversations_query import GetConversationsQuery
from app.use_cases.messages.queries.get_messages_query import GetMessagesQuery
from app.use_cases.messages.queries.get_thread_status_query import GetThreadStatusQuery
from app.use_cases.messages.queries.get_unread_count_query import GetUnreadCountQuery
from app.use_cases.messages.queries.list_message_requests_query import ListMessageRequestsQuery
from app.utils.auth import _decode_token_version, decode_token, get_current_user

logger = get_logger(__name__)
router = APIRouter(prefix="/api/messages", tags=["messages"])


# ── Teslim alındısı yardımcıları ─────────────────────────────────────────────

async def _fanout_pending_deliveries(receiver_id: int) -> None:
    """Alıcı WS'e bağlandığında teslim edilmemiş mesajları işaretler ve gönderene bildirir."""
    try:
        async with AsyncSessionLocal() as db:
            rows = await db.execute(
                select(DirectMessage.id, DirectMessage.sender_id).where(
                    DirectMessage.receiver_id == receiver_id,
                    DirectMessage.is_delivered.is_(False),
                    DirectMessage.is_hidden.is_(False),
                ).limit(200)
            )
            msgs = rows.fetchall()
            if not msgs:
                return
            ids = [m.id for m in msgs]
            await db.execute(
                update(DirectMessage)
                .where(DirectMessage.id.in_(ids))
                .values(is_delivered=True)
            )
            await db.commit()
            # Her gönderici için gruplama; tek mesaj yerine toplu ids gönder
            sender_groups: dict[int, list[int]] = {}
            for m in msgs:
                sender_groups.setdefault(m.sender_id, []).append(m.id)
            for sender_id, msg_ids in sender_groups.items():
                await broadcast_dm(sender_id, {"type": MSG_DELIVERED, "ids": msg_ids})
    except Exception as exc:
        logger.warning("[DM] _fanout_pending_deliveries hata | receiver=%s | %s", receiver_id, exc)


async def _deliver_if_online(msg_id: int, receiver_id: int, sender_id: int) -> None:
    """Gönderim anında alıcı online ise mesajı hemen teslim edildi olarak işaretle."""
    if not await ws_manager.is_dm_online(receiver_id):
        return
    try:
        async with AsyncSessionLocal() as db:
            await db.execute(
                update(DirectMessage)
                .where(DirectMessage.id == msg_id)
                .values(is_delivered=True)
            )
            await db.commit()
        await broadcast_dm(sender_id, {"type": MSG_DELIVERED, "ids": [msg_id]})
    except Exception as exc:
        logger.warning("[DM] _deliver_if_online hata | msg=%s | %s", msg_id, exc)


async def dm_pubsub_listener() -> None:
    from app.core.stream_listener import stream_listener

    async def _on_message(data: dict) -> None:
        topic = data.pop("_topic")
        fire_and_forget(ws_manager.broadcast_local(topic, data))

    await stream_listener(DM_CHANNEL, _on_message)


# ── Conversations ─────────────────────────────────────────────────────────────


@router.get("/conversations", response_model=list[ConversationOut])
async def list_conversations(
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    return await GetConversationsQuery(uow).execute(current_user.id)


@router.get("/unread-count", response_model=UnreadCountOut)
async def unread_dm_count(
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    count = await GetUnreadCountQuery(uow).execute(current_user.id)
    return UnreadCountOut(count=count)


@router.get("/thread/{other_user_id}/status")
async def get_thread_status(
    other_user_id: int,
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    return await GetThreadStatusQuery(uow).execute(current_user.id, other_user_id)


@router.get("/requests", response_model=list[MessageRequestOut])
async def list_message_requests(
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    return await ListMessageRequestsQuery(uow).execute(current_user.id)


# ── Messages ──────────────────────────────────────────────────────────────────


@router.get("/{other_user_id}", response_model=list[MessageOut])
async def get_messages(
    other_user_id: int,
    before_id: int | None = Query(None),
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    return await GetMessagesQuery(uow).execute(current_user.id, other_user_id, before_id)


@router.post("/{other_user_id}/read")
async def mark_messages_read(
    other_user_id: int,
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    await MarkMessagesReadCommand(uow).execute(current_user.id, other_user_id)
    return {"ok": True}


@router.post("/send", response_model=MessageOut)
@limiter.limit("30/minute", key_func=get_user_id_or_ip)
async def send_message(
    request: Request,
    data: SendMessageIn,
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    msg = await SendDirectMessageCommand(uow).execute(
        sender_id=current_user.id,
        receiver_id=data.receiver_id,
        content=data.content,
        listing_id=data.listing_id,
        sender_username=current_user.username,
    )
    fire_and_forget(_deliver_if_online(msg.id, data.receiver_id, current_user.id))
    return msg


_CONTENT_TYPE_LIMITS = {
    "voice": VOICE_MAX_BYTES,
    "image": IMAGE_MAX_BYTES,
    "video": VIDEO_MAX_BYTES,
    "file": FILE_MAX_BYTES,
}
_CHUNK = 65536  # 64 KB


async def _stream_to_tmpfile(file: UploadFile, max_bytes: int) -> tuple[str, int]:
    """Chunk okuyarak temp dosyaya yazar — RAM'e tampon almaz."""
    with tempfile.NamedTemporaryFile(delete=False, suffix=".bin") as tmp:
        tmp_path = tmp.name
        total = 0
        try:
            while True:
                chunk = await file.read(_CHUNK)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise BadRequestException(code="FILE_TOO_LARGE")
                tmp.write(chunk)
        except Exception:
            with contextlib.suppress(OSError):
                os.unlink(tmp_path)
            raise
    return tmp_path, total


@router.post("/upload", response_model=MessageOut)
@limiter.limit("30/minute", key_func=get_user_id_or_ip)
async def upload_media_message(
    request: Request,
    receiver_id: int = Form(...),
    content_type_field: MediaContentType = Form(..., alias="content_type"),
    duration_secs: int | None = Form(None),
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    # Content-Length early rejection — istek gövdesini okumadan önce
    cl = request.headers.get("content-length")
    if cl:
        max_bytes = _CONTENT_TYPE_LIMITS.get(content_type_field, FILE_MAX_BYTES)
        if int(cl) > max_bytes:
            raise BadRequestException(code="FILE_TOO_LARGE")

    max_bytes = _CONTENT_TYPE_LIMITS.get(content_type_field, FILE_MAX_BYTES)
    tmp_path, file_size = await _stream_to_tmpfile(file, max_bytes)
    try:
        msg = await SendMediaMessageCommand(uow).execute(
            sender_id=current_user.id,
            receiver_id=receiver_id,
            content_type_field=content_type_field,
            file_path=tmp_path,
            file_size=file_size,
            file_content_type=file.content_type or "",
            original_filename=file.filename or "",
            duration_secs=duration_secs,
            sender_username=current_user.username,
        )
        fire_and_forget(_deliver_if_online(msg.id, receiver_id, current_user.id))
        return msg
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp_path)


# ── Delete ────────────────────────────────────────────────────────────────────


@router.delete("/{message_id}", status_code=204)
@limiter.limit("10/minute", key_func=get_user_id_or_ip)
async def delete_message(
    request: Request,
    message_id: int,
    scope: str = Query("everyone", pattern="^(me|everyone)$"),
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    await DeleteMessageCommand(uow).execute(message_id, current_user.id, scope)


@router.post("/{message_id}/flag", status_code=204)
@limiter.limit("20/minute", key_func=get_user_id_or_ip)
async def flag_message(
    request: Request,
    message_id: int,
    reason: str = Query(..., pattern="^(spam|harassment|inappropriate|scam|other)$"),
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    await FlagMessageCommand(uow).execute(message_id, reason, current_user.id)


@router.delete("/conversation/{other_user_id}", status_code=204)
@limiter.limit("5/minute", key_func=get_user_id_or_ip)
async def delete_conversation(
    request: Request,
    other_user_id: int,
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    await DeleteConversationCommand(uow).execute(current_user.id, other_user_id)


# ── Message Requests ──────────────────────────────────────────────────────────


@router.post("/requests/{requester_id}/accept", status_code=204)
async def accept_message_request(
    requester_id: int,
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    await AcceptMessageRequestCommand(uow).execute(current_user.id, requester_id, current_user.username)


@router.post("/requests/{requester_id}/decline", status_code=204)
async def decline_message_request(
    requester_id: int,
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    await DeclineMessageRequestCommand(uow).execute(current_user.id, requester_id)


@router.delete("/requests/{requester_id}", status_code=204)
async def dismiss_message_request(
    requester_id: int,
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    await DismissMessageRequestCommand(uow).execute(current_user.id, requester_id)


class _CallPermissionBody(BaseModel):
    call_allowed: bool


@router.get("/{other_user_id}/archive", response_model=list[MessageOut])
async def get_archived_messages(
    other_user_id: int,
    current_user: User = Depends(get_current_user),
):
    """1 yıldan eski arşivlenmiş metin mesajlarını MinIO DM bucket'tan getirir."""
    import gzip
    from datetime import datetime

    from app.services import storage_service as storage

    uid = current_user.id
    user_a = min(uid, other_user_id)
    user_b = max(uid, other_user_id)
    prefix = f"dm-archive/{user_a}_{user_b}/"

    try:
        keys = await storage.list_object_keys_dm(prefix)
    except Exception as exc:
        logger.error("[ARCHIVE] DM listing başarısız: prefix=%s | %s", prefix, exc)
        raise HTTPException(status_code=502, detail="Arşiv listesi alınamadı") from exc

    all_messages: list[MessageOut] = []
    for key in sorted(keys):
        try:
            raw = await storage.get_object_bytes_dm(key)
            if not raw:
                continue
            msgs = json.loads(gzip.decompress(raw))
            for m in msgs:
                created_at = datetime.fromisoformat(m["created_at"])
                if created_at.tzinfo is None:
                    created_at = created_at.replace(tzinfo=UTC)
                all_messages.append(
                    MessageOut(
                        id=m["id"],
                        sender_id=m["sender_id"],
                        receiver_id=m["receiver_id"],
                        sender_username="",
                        content=m["content"],
                        content_type="text",
                        is_read=True,
                        created_at=created_at,
                    )
                )
        except Exception as exc:
            logger.error("[ARCHIVE] DM nesne okunamadı: key=%s | %s", key, exc)
            raise HTTPException(status_code=502, detail="Arşiv verisi alınamadı") from exc

    all_messages.sort(key=lambda x: x.created_at)
    return all_messages


@router.patch("/thread/{other_user_id}/call-permission", status_code=200)
async def update_call_permission(
    other_user_id: int,
    body: _CallPermissionBody,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    user_a = min(current_user.id, other_user_id)
    user_b = max(current_user.id, other_user_id)
    thread = await db.scalar(
        select(MessageThread).where(
            MessageThread.user_a_id == user_a,
            MessageThread.user_b_id == user_b,
            MessageThread.status == "accepted",
        )
    )
    if not thread:
        raise NotFoundException(code="THREAD_NOT_FOUND")
    if thread.initiator_id == current_user.id:
        raise ForbiddenException(code="CALL_PERMISSION_NOT_YOURS")

    thread.call_allowed = body.call_allowed
    await db.commit()

    state = await RelationshipStateService.recompute_and_cache(user_a, user_b, db)
    RelationshipStateService.broadcast(state)

    return {"call_allowed": thread.call_allowed}


# ── WebSocket (infrastructure — router'da kalır) ──────────────────────────────


@router.websocket("/ws")
async def messages_ws(websocket: WebSocket):
    try:
        await websocket.accept()
    except Exception as exc:
        logger.error("[DM WS] accept() başarısız | %s", exc, exc_info=True)
        return

    since_ts: float | None = None
    try:
        raw = await asyncio.wait_for(websocket.receive_json(), timeout=5.0)
        token = raw.get("token", "") if isinstance(raw, dict) else ""
        if isinstance(raw, dict) and "since_ts" in raw:
            try:
                since_ts = float(raw["since_ts"])
            except (ValueError, TypeError):
                since_ts = None
    except WebSocketDisconnect:
        return
    except (TimeoutError, Exception):
        with contextlib.suppress(Exception):
            await websocket.close(code=4001)
        return

    user_id = decode_token(token)
    if not user_id:
        logger.warning("[DM WS] Geçersiz token, bağlantı kapatıldı")
        with contextlib.suppress(Exception):
            await websocket.close(code=4001)
        return
    user_id_var.set(str(user_id))

    try:
        async with AsyncSessionLocal() as db:
            result = await db.execute(select(User).where(User.id == user_id))
            user = result.scalar_one_or_none()
            if not user or user.status != UserStatus.ACTIVE:
                with contextlib.suppress(Exception):
                    await websocket.close(code=4001)
                return
            if _decode_token_version(token) != user.token_version:
                logger.warning("[DM WS] Geçersiz token_version | user_id=%s", user_id)
                with contextlib.suppress(Exception):
                    await websocket.close(code=4001)
                return
    except Exception as exc:
        logger.error("[DM WS] DB doğrulama hatası | user_id=%s | %s", user_id, exc, exc_info=True)
        with contextlib.suppress(Exception):
            await websocket.close(code=1011)
        return

    session_count = await register_ws_session(user_id)
    if session_count > MAX_CONCURRENT_SESSIONS:
        await release_ws_session(user_id)
        with contextlib.suppress(Exception):
            await websocket.close(code=4008)
        logger.warning(
            "[DM WS] Eş zamanlı oturum limiti aşıldı | user_id=%s | count=%s limit=%s",
            user_id,
            session_count,
            MAX_CONCURRENT_SESSIONS,
        )
        return

    ws_manager.connect(websocket, f"dm:{user_id}")
    ws_manager.connect(websocket, "global")
    await ws_manager.mark_dm_online(user_id)
    logger.info("[DM WS] BAĞLANDI | user_id=%s since_ts=%s", user_id, since_ts)
    fire_and_forget(_fanout_pending_deliveries(user_id))

    if since_ts is not None:
        try:
            replayed = await ws_manager.replay_call_events(websocket, user_id, since_ts)
            if replayed > 0:
                logger.info(
                    "[CALL_PROCESS][STATE] WS event replay | user_id=%s since_ts=%s replayed=%s",
                    user_id,
                    since_ts,
                    replayed,
                )
        except Exception as _replay_exc:
            logger.warning("[DM WS] call event replay failed | user_id=%s | %s", user_id, _replay_exc)

    try:
        while True:
            try:
                text = await asyncio.wait_for(websocket.receive_text(), timeout=40.0)
                if text.strip() == "ping":
                    await websocket.send_text("pong")
                    await ws_manager.mark_dm_online(user_id)
                else:
                    try:
                        msg = json.loads(text)
                        if isinstance(msg, dict):
                            msg_type = msg.get("type")
                            if msg_type == "typing":
                                target_id = msg.get("target_user_id")
                                if isinstance(target_id, int):
                                    await broadcast_dm(
                                        target_id,
                                        {
                                            "type": "typing",
                                            "sender_id": user_id,
                                        },
                                    )
                            elif msg_type == "typing_stopped":
                                target_id = msg.get("target_user_id")
                                if isinstance(target_id, int):
                                    await broadcast_dm(
                                        target_id,
                                        {
                                            "type": "typing_stopped",
                                            "sender_id": user_id,
                                        },
                                    )
                            elif msg_type == "call_incoming_ack":
                                call_id = msg.get("call_id")
                                ack_token = msg.get("ack_token", "")
                                if call_id is not None:
                                    with contextlib.suppress(ValueError, TypeError):
                                        await ws_manager.store_call_ack(int(call_id), str(ack_token))
                    except (ValueError, TypeError):
                        pass
            except TimeoutError:
                logger.warning("[DM WS] İstemci ping timeout | user_id=%s", user_id)
                break
            except WebSocketDisconnect:
                break
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.warning("[DM WS] HATA | user_id=%s | %s", user_id, exc)
    finally:
        ws_manager.disconnect(websocket, f"dm:{user_id}", "global")
        await ws_manager.mark_dm_offline(user_id)
        await release_ws_session(user_id)
