from fastapi import UploadFile
from sqlalchemy import select, text

from app.constants import ws_types as WS
from app.core.exceptions import BadRequestException, ForbiddenException, NotFoundException
from app.core.logger import get_logger
from app.core.uow import AbstractUnitOfWork
from app.models.enums import StreamStatus
from app.models.stream import LiveStream
from app.models.user import User

logger = get_logger(__name__)


class EndStreamCommand:
    def __init__(self, uow: AbstractUnitOfWork):
        self.uow = uow

    async def execute(self, stream_id: int, user: User) -> dict:
        highlight_video_urls: list[str] = []
        async with self.uow:
            stream = await self.uow.session.scalar(select(LiveStream).where(LiveStream.id == stream_id))
            if not stream:
                raise NotFoundException(code="STREAM_NOT_FOUND")
            if stream.host_id != user.id:
                raise ForbiddenException(code="STREAM_END_FORBIDDEN")

            if stream.status != StreamStatus.LIVE:
                return {"message": "Yayın zaten sonlandırılmış"}

            # Clear highlights — video URL'leri commit öncesi topla (MinIO temizliği için)
            try:
                rows = await self.uow.session.execute(
                    text("SELECT video_url FROM listings WHERE active_room_id = :rid AND is_highlight = TRUE"),
                    {"rid": stream_id},
                )
                highlight_video_urls = [r[0] for r in rows if r[0]]
                await self.uow.session.execute(
                    text("DELETE FROM listings WHERE active_room_id = :rid AND is_highlight = TRUE"),
                    {"rid": stream_id},
                )
            except Exception:
                pass

            from app.use_cases.streams.stream_finalizer import finalize_stream

            await finalize_stream(stream, self.uow.session)

        # Commit sonrası: MinIO'dan highlight videolarını sil
        for url in highlight_video_urls:
            try:
                from app.services import storage_service as storage

                await storage.delete_object(url)
                logger.info("[EndStream] MinIO highlight silindi | url=%s", url)
            except Exception as exc:
                logger.warning("[EndStream] MinIO highlight silinemedi | url=%s | %s", url, exc)

        return {"message": "Yayın sonlandırıldı"}


class UpdateThumbnailCommand:
    def __init__(self, uow: AbstractUnitOfWork):
        self.uow = uow

    async def execute(self, stream_id: int, user: User, file: UploadFile) -> dict:
        from app.utils.media_processor import detect_image_type as _detect_image_type

        async with self.uow:
            stream = await self.uow.session.scalar(select(LiveStream).where(LiveStream.id == stream_id))
            if not stream:
                raise NotFoundException(code="STREAM_NOT_FOUND")
            if stream.host_id != user.id:
                raise ForbiddenException(code="STREAM_UPDATE_FORBIDDEN")
            if not stream.is_live:
                raise BadRequestException(code="LISTING_NOT_ACTIVE")

            data = await file.read()
            if len(data) > 10 * 1024 * 1024:
                raise BadRequestException(code="FILE_TOO_LARGE")

            ext = _detect_image_type(data)
            if ext is None:
                raise BadRequestException(code="INVALID_IMAGE_FORMAT")

            import uuid

            from app.services import storage_service as storage

            _CONTENT_TYPES = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
            filename = f"thumb_{uuid.uuid4().hex}.{ext}"
            thumbnail_url = await storage.upload_bytes(filename, data, _CONTENT_TYPES[ext])

            stream.thumbnail_url = thumbnail_url

        try:
            from app.core.ws_manager import ws_manager

            await ws_manager.publish(
                "chat_broadcast",
                "global",
                {"type": WS.STREAM_THUMBNAIL_UPDATED, "stream_id": stream_id, "thumbnail_url": thumbnail_url},
            )
        except Exception:
            pass  # WS bildirimi isteğe bağlı — thumbnail DB'de kaydedildi

        return {"thumbnail_url": thumbnail_url}


class LikeStreamCommand:
    def __init__(self, db):
        self._db = db

    async def execute(self, stream_id: int, user_id: int, username: str, count: int = 1):
        from app.services.like_service import LikeService
        return await LikeService(self._db).add_stream_like(stream_id, user_id, username, count=count)
