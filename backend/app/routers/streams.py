"""
Canlı yayın router — Clean Router Pattern.

Her endpoint sadece:
  1. Bağımlılıkları (auth, db, background_tasks) alır
  2. StreamService'i instantiate eder
  3. Uygun servis metodunu çağırır ve sonucu döner

İş mantığı, LiveKit token üretimi ve Redis işlemleri tamamen
app.services.stream_service.StreamService'e taşınmıştır.
"""


from fastapi import APIRouter, BackgroundTasks, Depends, File, Query, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.logger import get_logger
from app.core.uow import SqlAlchemyUnitOfWork
from app.database import get_db, get_uow
from app.models.stream import LiveStream
from app.models.user import User
from app.schemas.stream import JoinTokenOut, PeekTokenOut, StreamOut, StreamStart, StreamTokenOut, SwipeLiveConfig
from app.services.subscription.tier import FEED_TOP_TIER_BOOST, TIER_STANDARD, is_top_tier, require_premium
from app.utils.auth import bearer_scheme, decode_token, get_current_user

logger = get_logger(__name__)
import contextlib
from datetime import UTC

from app.use_cases.feed.queries.swipe_live_queries import SwipeLiveQueries
from app.use_cases.streams.commands.cohost_commands import (
    AcceptCohostInviteCommand,
    InviteCohostCommand,
    LeaveCohostCommand,
    RemoveCohostCommand,
)
from app.use_cases.streams.commands.join_stream import JoinStreamCommand
from app.use_cases.streams.commands.peek_stream import PeekStreamQuery
from app.use_cases.streams.commands.lifecycle_commands import CancelPendingStreamCommand, ConfirmLiveCommand
from app.use_cases.streams.commands.misc_commands import EndStreamCommand, UpdateThumbnailCommand
from app.use_cases.streams.commands.start_stream import StartStreamCommand
from app.use_cases.streams.queries.get_commerce_activity import GetCommerceActivityQuery
from app.use_cases.streams.queries.get_viewers import GetViewersQuery
from app.use_cases.streams.queries.misc_queries import GetActiveStreamsQuery, GetFollowedLiveStreamsQuery

router = APIRouter(prefix="/api/streams", tags=["streams"])


class _CohostTargetBody(BaseModel):
    target_username: str


# ── Opsiyonel token çözümleyici (unauthenticated erişim için) ────────────────
async def _optional_user_id(
    credentials=Depends(bearer_scheme),
) -> int | None:
    if not credentials:
        return None
    return decode_token(credentials.credentials)


# ── Endpoints ────────────────────────────────────────────────────────────────


@router.get("/my-history")
async def get_my_stream_history(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    limit: int = 20,
    cursor: str | None = None,
):
    """Kullanıcının geçmiş yayınlarını listeler (ended_at is not null)"""
    from sqlalchemy import func

    from app.models.auction import Auction

    # Yayınları al
    query = select(LiveStream).where(LiveStream.host_id == current_user.id).where(LiveStream.ended_at.is_not(None))
    if cursor:
        from datetime import datetime

        cursor_dt = datetime.fromisoformat(cursor.replace(" ", "+"))
        query = query.where(LiveStream.started_at < cursor_dt)

    query = query.order_by(LiveStream.started_at.desc()).limit(limit)
    result = await db.execute(query)
    streams = result.scalars().all()

    # Her yayın için ciro (revenue) topla
    stream_ids = [s.id for s in streams]
    revenues = {}
    if stream_ids:
        rev_query = (
            select(Auction.stream_id, func.sum(Auction.final_price))
            .where(Auction.stream_id.in_(stream_ids))
            .where(Auction.winner_username.is_not(None))
            .group_by(Auction.stream_id)
        )
        rev_result = await db.execute(rev_query)
        for row in rev_result.all():
            revenues[row[0]] = float(row[1] or 0.0)

    out = []
    for s in streams:
        out.append(
            {
                "id": s.id,
                "title": s.title,
                "category": s.category,
                "started_at": s.started_at,
                "ended_at": s.ended_at,
                "viewer_count": s.viewer_count,
                "revenue": revenues.get(s.id, 0.0),
            }
        )

    return out


@router.get("/{stream_id}/commerce-activity")
async def get_commerce_activity(
    stream_id: int,
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
    current_user: User = Depends(get_current_user),
):
    return await GetCommerceActivityQuery(uow).execute(stream_id)


@router.get("/{stream_id}/check")
async def check_stream_active(
    stream_id: int,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """Yayının hâlâ aktif olup olmadığını kontrol eder."""
    result = await db.execute(select(LiveStream).where(LiveStream.id == stream_id))
    stream = result.scalar_one_or_none()
    return {"active": stream is not None and stream.ended_at is None}


@router.get("/{stream_id}/audience-insights")
async def audience_insights(
    stream_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Pro yayıncıya özel: canlı yayındaki izleyicilerin bütçe segmentasyonu.
    Sadece yayın sahibi erişebilir.

    Segmentler:
      - Yüksek bütçe: max_budget >= 1000 TL
      - Orta bütçe: 250–999 TL
      - Düşük bütçe: < 250 TL
    """
    from sqlalchemy import text as sql_text

    from app.core.exceptions import ForbiddenException, NotFoundException
    from app.utils.redis_client import get_redis

    result = await db.execute(select(LiveStream).where(LiveStream.id == stream_id))
    stream = result.scalar_one_or_none()
    if not stream:
        raise NotFoundException(code="STREAM_NOT_FOUND")
    if stream.host_id != current_user.id:
        raise ForbiddenException(code="STREAM_STATS_FORBIDDEN")

    redis = await get_redis()
    viewer_count_raw = await redis.get(f"live:viewers:{stream_id}")
    realtime_viewer_count = int(viewer_count_raw) if viewer_count_raw else 0

    # Anlık izleyiciler: left_at IS NULL → henüz ayrılmamış kayıtlar (Faz 8 canonical)
    from app.models.stream import LiveStreamViewer

    viewer_id_rows = await db.execute(
        select(LiveStreamViewer.user_id).where(
            LiveStreamViewer.stream_id == stream_id,
            LiveStreamViewer.left_at.is_(None),
        )
    )
    viewer_ids: set[int] = {row.user_id for row in viewer_id_rows}

    # PiP modundakileri ekle (Redis tabanlı, gerçek zamanlı)
    pip_members_raw = await redis.smembers(f"live:pip_viewer_set:{stream_id}")
    for v in pip_members_raw or []:
        with contextlib.suppress(ValueError, TypeError):
            viewer_ids.add(int(v.decode() if isinstance(v, bytes) else v))

    if not viewer_ids:
        return {
            "viewer_count": max(realtime_viewer_count, stream.viewer_count),
            "avg_budget": None,
            "high_value_count": 0,
            "medium_value_count": 0,
            "low_budget_count": 0,
            "ready_buyers_count": 0,
            "segments": [
                {"label": "Yüksek Bütçe (1000₺+)", "count": 0, "color": "#4CAF50"},
                {"label": "Orta Bütçe (250-999₺)", "count": 0, "color": "#2196F3"},
                {"label": "Düşük Bütçe (<250₺)", "count": 0, "color": "#FF9800"},
            ],
        }

    rows = await db.execute(
        sql_text("SELECT id, max_budget, user_type FROM users WHERE id = ANY(:ids) AND status = 'active'"),
        {"ids": list(viewer_ids)},
    )
    user_data = rows.fetchall()
    budgets = [float(r.max_budget) for r in user_data if r.max_budget is not None]
    avg_budget = round(sum(budgets) / len(budgets), 2) if budgets else None
    high_value = sum(1 for b in budgets if b >= 1000)
    medium_value = sum(1 for b in budgets if 250 <= b < 1000)
    low_budget = sum(1 for b in budgets if b < 250)
    ready_buyers = sum(1 for r in user_data if r.user_type != TIER_STANDARD)

    len(pip_members_raw) if pip_members_raw else 0
    return {
        "viewer_count": max(realtime_viewer_count, len(viewer_ids)),
        "avg_budget": avg_budget,
        "high_value_count": high_value,
        "medium_value_count": medium_value,
        "low_budget_count": low_budget,
        "ready_buyers_count": ready_buyers,
        "segments": [
            {"label": "budgetHigh", "count": high_value, "color": "#4CAF50"},
            {"label": "budgetMedium", "count": medium_value, "color": "#2196F3"},
            {"label": "budgetLow", "count": low_budget, "color": "#FF9800"},
        ],
    }


@router.post("/start", response_model=StreamTokenOut, status_code=status.HTTP_201_CREATED)
async def start_stream(
    data: StreamStart,
    background_tasks: BackgroundTasks,
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
    current_user: User = Depends(get_current_user),
):
    return await StartStreamCommand(uow).execute(
        user_id=current_user.id,
        title=data.title,
        category=data.category,
        subcategory=data.subcategory,
        listing_id=getattr(data, "listing_id", None),
        thumbnail_url=getattr(data, "thumbnail_url", None),
    )


@router.get("/{stream_id}/token", response_model=StreamTokenOut)
async def refresh_stream_token(
    stream_id: int,
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
    current_user: User = Depends(get_current_user),
):
    """Reconnect için taze LiveKit token. Stream sona erdiyse 404 döner."""
    from app.use_cases.streams.queries.refresh_stream_token import RefreshStreamTokenQuery

    return await RefreshStreamTokenQuery(uow).execute(stream_id, current_user)


@router.post("/{stream_id}/failover", response_model=StreamTokenOut)
async def failover_stream(
    stream_id: int,
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
    current_user: User = Depends(get_current_user),
):
    """Kural 3: Host NODE_UNAVAILABLE aldığında yeni node'a taşınır."""
    from app.use_cases.streams.commands.failover_stream import FailoverStreamCommand

    return await FailoverStreamCommand(uow).execute(stream_id, current_user.id)


@router.post("/{stream_id}/confirm-live", status_code=status.HTTP_200_OK)
async def confirm_live(
    stream_id: int,
    background_tasks: BackgroundTasks,
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
    current_user: User = Depends(get_current_user),
):
    return await ConfirmLiveCommand(uow).execute(stream_id, current_user, background_tasks)


@router.delete("/{stream_id}/cancel", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_stream(
    stream_id: int,
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
    current_user: User = Depends(get_current_user),
):
    await CancelPendingStreamCommand(uow).execute(stream_id, current_user)


@router.post("/{stream_id}/end", status_code=status.HTTP_200_OK)
async def end_stream(
    stream_id: int,
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
    current_user: User = Depends(get_current_user),
):
    return await EndStreamCommand(uow).execute(stream_id, current_user)


# ── Host arka plan / ön plan sinyalleri ───────────────────────────────────────

_HOST_BG_GRACE_SECONDS = 120  # 2 dk arka planda kalırsa yayın otomatik kapanır
_MIN_STREAM_AGE_SECONDS = 120  # Yeni başlatılan yayınlar için erken kapatmayı engeller


@router.post("/{stream_id}/host-background", status_code=status.HTTP_204_NO_CONTENT)
async def host_background(
    stream_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Host uygulamayı arka plana aldığında çağrılır.

    Yayın en az 2 dk canlıysa arka-plan timestamp'i Redis'e yazar ve
    ARQ worker'ına 2 dk sonra otomatik kapatma görevi zamanlar.
    Yeni başlayan yayınlarda (< 2 dk) görev zamanlanmaz.
    """
    import time
    from datetime import timedelta

    from app.core.task_queue import get_pool
    from app.utils.redis_client import get_redis

    stream = await db.get(LiveStream, stream_id)
    if not stream or not stream.is_live or stream.host_id != current_user.id:
        return

    now_ts = time.time()
    stream_age = now_ts - stream.started_at.timestamp() if stream.started_at else 0
    if stream_age < _MIN_STREAM_AGE_SECONDS:
        return  # Yayın çok yeni — erken kapatmayı engelle

    redis = await get_redis()
    bg_key = f"live:host_bg_at:{stream_id}"
    await redis.set(bg_key, str(now_ts), ex=_HOST_BG_GRACE_SECONDS + 60)

    pool = get_pool()
    if pool:
        await pool.enqueue_job(
            "auto_close_if_host_still_bg_task",
            stream_id,
            now_ts,
            _defer_by=timedelta(seconds=_HOST_BG_GRACE_SECONDS),
            _job_id=f"bg_close_{stream_id}_{int(now_ts)}",
        )


@router.post("/{stream_id}/host-foreground", status_code=status.HTTP_204_NO_CONTENT)
async def host_foreground(
    stream_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Host ön plana döndüğünde çağrılır.

    Redis'teki arka-plan timestamp anahtarını siler → ARQ task çalıştığında
    anahtar yoksa kapatma işlemini atlar.
    """
    from app.utils.redis_client import get_redis

    stream = await db.get(LiveStream, stream_id)
    if not stream or stream.host_id != current_user.id:
        return

    redis = await get_redis()
    await redis.delete(f"live:host_bg_at:{stream_id}")


@router.get("/{stream_id}/recording")
async def get_stream_recording(
    stream_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Canlı yayın kaydı için presigned URL döner. Sadece host erişebilir, 24 saat geçerli.

    expired/archived kayıtlar 14 gün içindeyse ve node2'de onaylanmışsa
    on-demand rehydrate edilir (node2 backup → node1 MinIO → 24h presign).
    """
    from datetime import datetime, timedelta

    from fastapi import HTTPException
    from sqlalchemy import text

    stream = await db.get(LiveStream, stream_id)
    if not stream:
        raise HTTPException(status_code=404, detail={"error": {"code": "STREAM_NOT_FOUND"}})
    if stream.host_id != current_user.id:
        raise HTTPException(status_code=403, detail={"error": {"code": "FORBIDDEN"}})
    if not require_premium(current_user.user_type):
        raise HTTPException(status_code=403, detail={"error": {"code": "PRO_REQUIRED"}})

    # Concat tamamlanmışsa birleşik kayıt önceliklenir; yoksa en son part döner
    row = (
        (
            await db.execute(
                text("""
        SELECT id, status, minio_key, available_at, expires_at,
               node2_confirmed_at, created_at
        FROM stream_recordings
        WHERE stream_id = :stream_id
          AND status IN ('available', 'expired', 'archived')
        ORDER BY is_concat_result DESC, created_at DESC
        LIMIT 1
    """),
                {"stream_id": stream_id},
            )
        )
        .mappings()
        .first()
    )

    if not row:
        raise HTTPException(status_code=404, detail={"error": {"code": "RECORDING_NOT_FOUND"}})

    now = datetime.now(UTC)
    # node1 MinIO ILM: recordings/ 2 günde silinir (Karar K3).
    # created_at < now-2g ise dosya node1'den gitmiş olabilir → rehydrate gerekli.
    _ILM_DAYS = 2
    is_available = (
        row["status"] == "available"
        and (row["expires_at"] is None or row["expires_at"] > now)
        and row["created_at"] >= now - timedelta(days=_ILM_DAYS)
    )
    _node2_eligible = row["node2_confirmed_at"] is not None and row["created_at"] >= now - timedelta(days=14)
    is_rehydratable = _node2_eligible and (
        row["status"] in ("archived", "expired")
        or (  # 'available' ama ILM node1'den sildi (2g+ eski)
            row["status"] == "available"
            and (row["expires_at"] is None or row["expires_at"] > now)
            and row["created_at"] < now - timedelta(days=_ILM_DAYS)
        )
    )

    if not is_available and not is_rehydratable:
        raise HTTPException(status_code=410, detail={"error": {"code": "RECORDING_EXPIRED"}})

    if not row["minio_key"]:
        raise HTTPException(status_code=404, detail={"error": {"code": "RECORDING_NOT_AVAILABLE"}})

    # On-demand rehydrate: node2 backup → node1 MinIO
    if is_rehydratable:
        try:
            from app.services.storage_service import check_exists_on_node1, rehydrate_from_node2

            # Tekrarlı rehydrate'i önle: 24h penceresi içinde tekrar istek gelirse indir atlansın
            _already_on_node1 = await check_exists_on_node1(row["minio_key"])
            if not _already_on_node1:
                await rehydrate_from_node2(row["minio_key"])
                logger.info("[REHYDRATE] Kayıt geri yüklendi: rec_id=%d key=%s", row["id"], row["minio_key"])
            else:
                logger.info("[REHYDRATE] node1'de mevcut, indir atlandı: rec_id=%d key=%s", row["id"], row["minio_key"])

            await db.execute(
                text("""
                UPDATE stream_recordings
                SET status     = 'available',
                    expires_at = NOW() + INTERVAL '24 hours',
                    updated_at = NOW()
                WHERE id = :id
            """),
                {"id": row["id"]},
            )
            await db.commit()
            expires_at_for_presign = now + timedelta(hours=24)
        except FileNotFoundError:
            logger.warning("[REHYDRATE] node2'de bulunamadı: rec_id=%d key=%s", row["id"], row["minio_key"])
            raise HTTPException(status_code=410, detail={"error": {"code": "RECORDING_EXPIRED"}}) from None
        except Exception as exc:
            logger.error("[REHYDRATE] Hata: rec_id=%d | %s", row["id"], exc)
            raise HTTPException(status_code=503, detail={"error": {"code": "REHYDRATE_FAILED"}}) from exc
    else:
        expires_at_for_presign = row["expires_at"]

    try:
        from app.config import settings
        from app.services.storage_service import _get_presign_client

        client = _get_presign_client()
        loop = __import__("asyncio").get_event_loop()
        if expires_at_for_presign:
            remaining = expires_at_for_presign - now
            presign_ttl = max(
                timedelta(minutes=1),
                min(remaining - timedelta(minutes=5), timedelta(hours=25)),
            )
        else:
            presign_ttl = timedelta(hours=1)

        presigned_url = await loop.run_in_executor(
            None,
            lambda: client.presigned_get_object(
                settings.minio_bucket,
                row["minio_key"],
                expires=presign_ttl,
            ),
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail={"error": {"code": "PRESIGN_FAILED"}}) from exc

    return {
        "recording_id": row["id"],
        "url": presigned_url,
        "available_at": row["available_at"],
        "expires_at": expires_at_for_presign,
    }


@router.get("/{stream_id}/recording-summary")
async def get_recording_summary(
    stream_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Detay ekranı için birleşik özet: müzayedeler, direkt satışlar, hediyeler. Sadece host."""
    from fastapi import HTTPException

    from app.config import settings
    from app.use_cases.streams.queries.get_recording_summary import GetRecordingSummaryQuery

    stream = await db.get(LiveStream, stream_id)
    if not stream:
        raise HTTPException(status_code=404, detail={"error": {"code": "STREAM_NOT_FOUND"}})
    if stream.host_id != current_user.id:
        raise HTTPException(status_code=403, detail={"error": {"code": "FORBIDDEN"}})

    return await GetRecordingSummaryQuery(
        db,
        uploads_host=settings.uploads_host,
        host_user_type=current_user.user_type,
    ).execute(stream_id)


@router.get("/{stream_id}/viewers")
async def get_viewers(
    stream_id: int,
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
    current_user: User = Depends(get_current_user),
):
    return await GetViewersQuery(uow).execute(stream_id, current_user)


@router.get("/{stream_id}/peek-token", response_model=PeekTokenOut)
async def peek_stream_token(
    stream_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Ön-bağlantı tokeni. Viewer kaydı oluşturmaz; Redis'te 90s cache'lenir."""
    return await PeekStreamQuery(db).execute(stream_id, current_user)


@router.post("/{stream_id}/join", response_model=JoinTokenOut)
async def join_stream(
    stream_id: int,
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
    current_user: User = Depends(get_current_user),
):
    return await JoinStreamCommand(uow).execute(stream_id, current_user)


@router.post("/{stream_id}/like", status_code=status.HTTP_200_OK)
async def like_stream(
    stream_id: int,
    count: int = Query(1, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Canlı yayına kalp gönder (add-only, toggle yok).
    count: istemci throttle ettiği toplam kalp sayısını tek istekte gönderir (max 50).
    stream_like_ticker tarafından saniyede 1 kez stream_like_batch olarak yayılır.
    """
    from app.use_cases.streams.commands.misc_commands import LikeStreamCommand
    return await LikeStreamCommand(db).execute(stream_id, current_user.id, current_user.username, count=count)


@router.delete("/{stream_id}/leave", status_code=status.HTTP_204_NO_CONTENT)
async def leave_stream(
    stream_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from datetime import datetime

    from app.core.logger import get_logger
    from app.models.stream import LiveStreamViewer

    viewer = await db.scalar(
        select(LiveStreamViewer).where(
            LiveStreamViewer.stream_id == stream_id,
            LiveStreamViewer.user_id == current_user.id,
            LiveStreamViewer.left_at.is_(None),
        )
    )
    if viewer:
        viewer.left_at = datetime.now(UTC)
        await db.commit()

    get_logger(__name__).info("[STREAMS] Yayından ayrılındı | stream_id=%s user_id=%s", stream_id, current_user.id)


@router.post("/{stream_id}/pip-enter", status_code=status.HTTP_204_NO_CONTENT)
async def pip_enter(
    stream_id: int,
    current_user: User = Depends(get_current_user),
):
    """PiP moduna girildiğinde izleyiciyi pip_viewer_set'e ekle (2 saat TTL)."""
    from app.utils.redis_client import get_redis

    redis = await get_redis()
    key = f"live:pip_viewer_set:{stream_id}"
    await redis.sadd(key, str(current_user.id))
    await redis.expire(key, 7200)


@router.delete("/{stream_id}/pip-exit", status_code=status.HTTP_204_NO_CONTENT)
async def pip_exit(
    stream_id: int,
    close: bool = Query(False),
    current_user: User = Depends(get_current_user),
):
    """PiP kapatıldığında izleyiciyi pip_viewer_set'ten çıkar.

    close=True: kullanıcı PiP'i kapattı (tam ekrana dönmedi) → viewer sayacını da düşür.
    close=False (varsayılan): tam ekrana genişletme → sayaç joinStream'de korunur.
    """
    from app.utils.redis_client import get_redis

    redis = await get_redis()
    was_in_pip = await redis.srem(f"live:pip_viewer_set:{stream_id}", str(current_user.id))
    if close and was_in_pip:
        from app.use_cases.chat.commands.chat_commands import ChatCommands
        await ChatCommands().remove_viewer(stream_id, "", current_user.username)


@router.patch("/{stream_id}/thumbnail")
async def update_thumbnail(
    stream_id: int,
    file: UploadFile = File(...),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
    current_user: User = Depends(get_current_user),
):
    return await UpdateThumbnailCommand(uow).execute(stream_id, current_user, file)


@router.post("/{stream_id}/cohost/invite", status_code=status.HTTP_200_OK)
async def invite_cohost(
    stream_id: int,
    body: _CohostTargetBody,
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
    current_user: User = Depends(get_current_user),
):
    return await InviteCohostCommand(uow).execute(stream_id, body.target_username, current_user)


@router.post("/{stream_id}/cohost/accept", response_model=StreamTokenOut)
async def accept_cohost(
    stream_id: int,
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
    current_user: User = Depends(get_current_user),
):
    return await AcceptCohostInviteCommand(uow).execute(stream_id, current_user)


@router.post("/{stream_id}/cohost/remove", status_code=status.HTTP_200_OK)
async def remove_cohost(
    stream_id: int,
    body: _CohostTargetBody,
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
    current_user: User = Depends(get_current_user),
):
    return await RemoveCohostCommand(uow).execute(stream_id, body.target_username, current_user)


@router.post("/{stream_id}/cohost/leave", status_code=status.HTTP_200_OK)
async def leave_cohost(
    stream_id: int,
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
    current_user: User = Depends(get_current_user),
):
    return await LeaveCohostCommand(uow).execute(stream_id, current_user)


@router.get("/suggested-streamers")
async def get_suggested_streamers(
    limit: int = Query(default=15, ge=1, le=30),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Son 90 günde yayın yapmış kullanıcıları kişiselleştirilmiş skorla sıralar.

    Skor bileşenleri (toplam 1.0):
      - Şu an canlı yayında        → +0.35 bonus (sabit)
      - Kategori affinity bonusu   → 0.25  (user_interests'ten top-3 kategori eşleşmesi)
      - Ortalama izleyici          → 0.25  (LOG normalize, platforma göre kalibre)
      - Takipçi sayısı             → 0.15  (LOG normalize)
      - Yayın sıklığı              → 0.10  (LOG normalize)

    Önce takip edilmeyenler (yeni keşif), veri yoksa takip edilenler dahil edilir.
    Sonuçlar 5 dakika Redis'te önbelleklenir (cache:suggested_streamers:{uid}:{limit}).
    """
    import json

    from sqlalchemy import text as sa_text

    from app.core.read_cache import raw_get_or_compute

    _CACHE_TTL = 300  # 5 dakika
    cache_key = f"cache:suggested_streamers:{current_user.id}:{limit}"

    async def _compute():
        # Kullanıcının top-3 ilgi kategorisini skor ile birlikte çek
        interest_result = await db.execute(
            sa_text("""
                SELECT category, score FROM user_interests
                WHERE user_id = :uid
                ORDER BY score DESC
                LIMIT 3
            """),
            {"uid": current_user.id},
        )
        interest_rows = interest_result.fetchall()
        top_cat_scores = [(r[0], float(r[1])) for r in interest_rows]

        # Normalize: en yüksek skoru 1.0'a çek, diğerleri oransal
        max_score = max((s for _, s in top_cat_scores), default=1.0) or 1.0

        # Kategori affinitesini 0.0–1.0 aralığına normalize eden CASE ifadesi.
        # Bind param kullanılır — f-string ile kategori değeri SQL'e gömülmez.
        if top_cat_scores:
            cat_params: dict = {}
            case_parts: list[str] = []
            for i, (cat, score) in enumerate(top_cat_scores):
                cat_params[f"cat{i}"] = cat
                cat_params[f"score{i}"] = round(score / max_score, 4)
                case_parts.append(f"WHEN category = :cat{i} THEN :score{i}")
            cat_affinity_expr = "CASE " + " ".join(case_parts) + " ELSE 0.0 END"
        else:
            cat_params = {}
            cat_affinity_expr = "0.0"

        # follower_count: skaler alt sorgu — tablo geneli GROUP BY yerine
        # yalnızca sonuç setindeki yayıncılar için ix_follows_followed_id kullanır
        base_query = f"""
            WITH streamer_stats AS (
                SELECT
                    u.id,
                    u.username,
                    u.full_name,
                    u.profile_image_url,
                    (u.email_verified AND u.phone_verified) AS is_verified,
                    u.user_type,
                    COUNT(ls.id)                                    AS stream_count,
                    COALESCE(AVG(ls.viewer_count), 0)               AS avg_viewers,
                    (SELECT COUNT(*) FROM follows WHERE followed_id = u.id) AS follower_count,
                    -- Şu an canlı mı? (ended_at IS NULL = aktif yayın)
                    COALESCE(live_now.is_live, FALSE)               AS is_live,
                    -- Kullanıcının ilgi kategorileriyle normalize edilmiş affinity skoru (0.0–1.0)
                    COALESCE(cat_match.cat_affinity_score, 0.0)     AS cat_affinity_score
                FROM users u
                INNER JOIN live_streams ls ON ls.host_id = u.id
                    AND ls.started_at >= NOW() - INTERVAL '90 days'
                LEFT JOIN (
                    SELECT DISTINCT host_id, TRUE AS is_live
                    FROM live_streams
                    WHERE is_live = TRUE
                ) live_now ON live_now.host_id = u.id
                LEFT JOIN (
                    -- En iyi kategori eşleşmesinin affinitesini al (streamer birden fazla kategoride yayın yapabilir)
                    SELECT host_id, COALESCE(MAX({cat_affinity_expr}), 0.0) AS cat_affinity_score
                    FROM live_streams
                    WHERE started_at >= NOW() - INTERVAL '90 days'
                    GROUP BY host_id
                ) cat_match ON cat_match.host_id = u.id
                WHERE u.id != :uid
                  AND u.status = 'active'
                  AND u.id NOT IN (
                      SELECT blocked_id FROM user_blocks WHERE blocker_id = :uid
                      UNION
                      SELECT blocker_id FROM user_blocks WHERE blocked_id = :uid
                  )
                {{follow_filter}}
                GROUP BY u.id, u.username, u.full_name, u.profile_image_url,
                         u.email_verified, u.phone_verified, u.user_type,
                         live_now.is_live, cat_match.cat_affinity_score
                HAVING COUNT(ls.id) >= 1
            )
            SELECT
                id, username, full_name, profile_image_url,
                is_verified, user_type, stream_count, avg_viewers, follower_count, is_live,
                -- Kişiselleştirilmiş kompozit skor
                (
                    CASE WHEN is_live THEN 0.35 ELSE 0.0 END
                    + cat_affinity_score * 0.25
                    + LEAST(LOG(1.0 + avg_viewers) / LOG(51.0), 1.0) * 0.25
                    + LEAST(LOG(1.0 + follower_count) / LOG(1001.0), 1.0) * 0.15
                    + LEAST(LOG(1.0 + stream_count) / LOG(21.0), 1.0) * 0.10
                ) AS score
            FROM streamer_stats
            ORDER BY score DESC, stream_count DESC
            LIMIT :lim
        """

        base_params = {"uid": current_user.id, "lim": limit, **cat_params}

        db_result = await db.execute(
            sa_text(
                base_query.format(
                    follow_filter="AND u.id NOT IN (SELECT followed_id FROM follows WHERE follower_id = :uid)"
                )
            ),
            base_params,
        )
        rows = db_result.fetchall()

        if not rows:
            db_result = await db.execute(
                sa_text(base_query.format(follow_filter="")),
                base_params,
            )
            rows = db_result.fetchall()

        from app.use_cases.listings.queries.listing_utils import fetch_live_story_status
        from app.database import AsyncSessionLocal

        streamer_ids = [row[0] for row in rows]
        async with AsyncSessionLocal() as _db:
            live_story = await fetch_live_story_status(_db, streamer_ids)

        return [
            {
                "id": row[0],
                "username": row[1],
                "full_name": row[2],
                "profile_image_url": row[3],
                "is_verified": row[4],
                "user_type": row[5],
                "stream_count": int(row[6]),
                "avg_viewers": round(float(row[7]), 1),
                "follower_count": int(row[8]),
                "is_live": bool(row[9]),
                "has_story": live_story.get(row[0], {}).get("has_story", False),
                "active_stream_id": live_story.get(row[0], {}).get("active_stream_id"),
            }
            for row in rows
        ]

    return await raw_get_or_compute(cache_key, _compute, ttl=_CACHE_TTL) or []


@router.get("/following/live", response_model=list[StreamOut])
async def get_followed_live_streams(
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    return await GetFollowedLiveStreamsQuery(uow).execute(current_user.id)


@router.get("/recommended", response_model=list[StreamOut])
async def get_recommended_streams(
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    """Category affinity'ye göre kişiselleştirilmiş aktif yayınlar (max 8)."""
    return await GetActiveStreamsQuery(uow).execute(current_user.id)


@router.get("/swipe-live-config", response_model=SwipeLiveConfig)
async def swipe_live_config(
    current_user: User = Depends(get_current_user),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    """
    SwipeLive başlangıcı için kişiselleştirilmiş konfigürasyon.
    Yayınları kullanıcı ilgi + ClickHouse davranış skoruna göre sıralar,
    listings_per_group ve tercih edilen ilan kategorilerini döndürür.
    """
    return await SwipeLiveQueries(uow).get_swipe_live_config(current_user.id)


@router.get("/active", response_model=list[StreamOut])
async def get_active_streams(
    current_user_id: int | None = Depends(_optional_user_id),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
):
    return await GetActiveStreamsQuery(uow).execute(current_user_id)


@router.get("/{stream_id}/raid-targets")
async def get_raid_targets(
    stream_id: int,
    db: AsyncSession = Depends(get_db),
    uow: SqlAlchemyUnitOfWork = Depends(get_uow),
    current_user: User = Depends(get_current_user),
):
    """
    Yayın biterken izleyicilere önerilen diğer aktif yayınlar (Raid/Baskın).

    - Biten yayını (stream_id) sonuçlardan dışlar
    - Sıralama: kullanıcı kategori ilgisi (0.55) + hype_score (0.30) + viewer_count (0.15)
    - Maksimum 3 yayın döner
    """
    import math

    from app.use_cases.feed.queries.feed_queries import FeedQueries
    from app.utils.redis_client import get_redis

    result = await db.execute(
        select(LiveStream)
        .options(selectinload(LiveStream.host))
        .where(LiveStream.is_live, LiveStream.id != stream_id)
    )
    streams = result.scalars().all()

    if not streams:
        return []

    # Kullanıcı kategori ilgi skorları (kişiselleştirme)
    interests: dict[str, float] = await FeedQueries(uow).get_user_interests(current_user.id)

    # Redis'ten anlık izleyici sayılarını + hype skorlarını toplu çek
    redis = await get_redis()
    viewer_keys = [f"live:viewers:{s.id}" for s in streams]
    hype_keys = [f"live:hype:score:{s.id}" for s in streams]
    raw_counts = await redis.mget(*viewer_keys) if viewer_keys else []
    raw_hypes = await redis.mget(*hype_keys) if hype_keys else []
    viewer_map: dict[int, int] = {}
    hype_map: dict[int, float] = {}
    for s, rv, rh in zip(streams, raw_counts, raw_hypes, strict=False):
        viewer_map[s.id] = int(rv) if rv else s.viewer_count
        hype_map[s.id] = float(rh) if rh else 0.0

    # Takip edilen host ID'leri (PREMIUM boost takip dışı yayıncılara uygulanır)
    from sqlalchemy import text as _text

    following_rows = await db.execute(
        _text("SELECT following_id FROM follows WHERE follower_id = :uid"),
        {"uid": current_user.id},
    )
    following_ids: set[int] = {r[0] for r in following_rows.fetchall()}

    def _score(s: LiveStream) -> float:
        affinity = min(interests.get(s.category or "", 0.05), 1.0)
        hype = min(hype_map.get(s.id, 0.0) / 100.0, 1.0)
        viewers = math.log1p(viewer_map.get(s.id, 0)) / 10.0
        base = affinity * 0.55 + hype * 0.30 + viewers * 0.15
        host_type = s.host.user_type if s.host else "standard"
        is_unfollowed = s.host_id not in following_ids
        boost = FEED_TOP_TIER_BOOST if (is_top_tier(host_type) and is_unfollowed) else 0.0
        return base + boost

    top3 = sorted(streams, key=_score, reverse=True)[:3]

    return [
        {
            "stream_id": s.id,
            "room_id": s.id,
            "room_name": s.room_name,
            "title": s.title,
            "host_name": s.host.username if s.host else "",
            "viewer_count": viewer_map.get(s.id, 0),
            "hype_score": round(hype_map.get(s.id, 0.0)),
            "thumbnail_url": s.thumbnail_url,
            "category": s.category,
        }
        for s in top3
    ]
