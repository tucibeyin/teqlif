import asyncio
import uuid

from fastapi import APIRouter, Depends, File, Request, UploadFile

from app.constants.media_limits import IMAGE_MAX_BYTES, LISTING_VIDEO_MAX_BYTES
from app.core.exceptions import BadRequestException
from app.core.logger import capture_exception, get_logger
from app.core.rate_limit import limiter
from app.core.task_queue import get_pool
from app.models.user import User
from app.services import storage_service as storage
from app.utils.auth import get_current_user
from app.utils.media_processor import (
    IMAGE_CONTENT_TYPES as _IMAGE_CONTENT_TYPES,
)
from app.utils.media_processor import (
    detect_image_type as _detect_image_type,
)
from app.utils.media_processor import (
    detect_video_type as _detect_video_type,
)
from app.utils.media_processor import (
    make_thumbnail as _make_thumbnail,
)

logger = get_logger(__name__)

router = APIRouter(prefix="/api/upload", tags=["upload"])

_CHUNK = 65536  # 64 KB


async def _read_streaming(file: UploadFile, max_bytes: int) -> bytes:
    """Chunk okuyarak max_bytes kontrolü yapar — tam dosyayı belleğe almadan."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(_CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise BadRequestException(code="FILE_TOO_LARGE")
        chunks.append(chunk)
    return b"".join(chunks)


async def _extract_video_first_frame(data: bytes, video_key: str) -> str | None:
    """Video baytlarından ilk kareyi (frame 0) çıkarıp MinIO'ya yükler, URL döner.

    Hafif işlem (~50-100ms) — HTTP isteği içinde synchronous çalışır.
    Hata durumunda None döner, sessizce geçer.
    """
    import os
    import shutil
    import tempfile

    if not shutil.which("ffmpeg"):
        return None
    try:
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "src.mp4")
            dst = os.path.join(tmp, "vthumb.jpg")
            with open(src, "wb") as f:
                f.write(data)
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg",
                "-y",
                "-i",
                src,
                "-ss",
                "0",
                "-frames:v",
                "1",
                "-q:v",
                "2",
                dst,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(proc.communicate(), timeout=15)
            if not os.path.exists(dst):
                return None
            with open(dst, "rb") as f:
                thumb_bytes = f.read()
        key_stem = video_key.rsplit(".", 1)[0]
        thumb_key = f"{key_stem}_vthumb.jpg"
        return await storage.upload_bytes_async(thumb_key, thumb_bytes, "image/jpeg")
    except Exception as exc:
        logger.warning("[UPLOAD] Video ilk kare çıkarılamadı | key=%s | %s", video_key, exc)
        return None


@router.post("/listing-video")
@limiter.limit("10/minute")
async def upload_listing_video(
    request: Request,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
):
    # Content-Length early rejection
    cl = request.headers.get("content-length")
    if cl and int(cl) > LISTING_VIDEO_MAX_BYTES:
        raise BadRequestException(code="VIDEO_TOO_LARGE")

    data = await _read_streaming(file, LISTING_VIDEO_MAX_BYTES)

    if _detect_video_type(data) is None:
        raise BadRequestException(code="INVALID_VIDEO_FORMAT")

    # Ham videoyu MinIO'ya yükle — FFmpeg işlemi HTTP bağlantısını tutmaz
    video_key = f"listings/video/{current_user.id}/{uuid.uuid4().hex}.mp4"
    video_url = await storage.upload_bytes_async(video_key, data, "video/mp4")

    # İlk kareyi sync çıkar (~50-100ms) — mobile anında alır, timing race yok
    thumb_url = await _extract_video_first_frame(data, video_key)

    # ARQ video kuyruğuna devret: remux + AAC + faststart arka planda işlenir
    pool = get_pool()
    if pool:
        await pool.enqueue_job(
            "process_listing_video_task",
            video_key,
            _queue_name="video",
            _job_id=f"proc_video:{video_key}",
        )

    logger.info(
        "[UPLOAD] İlan videosu yüklendi | user_id=%s | key=%s | thumb=%s",
        current_user.id,
        video_key,
        thumb_url is not None,
    )
    return {"video_url": video_url, "thumb_url": thumb_url}


@router.post("")
@limiter.limit("20/minute")
async def upload_image(
    request: Request,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
):
    # Content-Length early rejection
    cl = request.headers.get("content-length")
    if cl and int(cl) > IMAGE_MAX_BYTES:
        raise BadRequestException(code="FILE_TOO_LARGE")

    data = await _read_streaming(file, IMAGE_MAX_BYTES)

    ext = _detect_image_type(data)
    if ext is None:
        raise BadRequestException(code="INVALID_IMAGE_FORMAT")

    base_name = uuid.uuid4().hex
    filename = f"listings/{current_user.id}/{base_name}.{ext}"
    thumb_ext = "jpg" if ext in ("jpg", "webp", "gif") else "png"
    thumb_filename = f"listings/{current_user.id}/{base_name}_thumb.{thumb_ext}"

    url = await storage.upload_bytes_async(filename, data, _IMAGE_CONTENT_TYPES[ext])

    try:
        thumb_data = await asyncio.to_thread(_make_thumbnail, data, ext)
        thumb_url = await storage.upload_bytes_async(
            thumb_filename,
            thumb_data,
            "image/jpeg" if thumb_ext == "jpg" else "image/png",
        )
    except Exception as e:
        logger.error("Thumbnail oluşturulamadı: %s", str(e), exc_info=True)
        capture_exception(e)
        return {"url": url, "thumb_url": None}

    logger.info("[UPLOAD] Resim yüklendi | user_id=%s | url=%s", current_user.id, url)
    return {"url": url, "thumb_url": thumb_url}
