"""
Story servisi — Hybrid (Video + Canlı Yayın) paketleme.

Sağlanan metodlar:
  get_following_stories   — takip edilen kullanıcıların video hikayelerini ve
                            aktif canlı yayınlarını kullanıcı bazlı gruplar.
  upload_story            — video dosyasını diske kaydeder, DB kaydı oluşturur.
  cleanup_expired_stories — süresi dolan hikayeleri diskten ve DB'den siler.

Harmanlama Kuralı (get_following_stories):
  Her kullanıcı için items listesi:
    1. Video hikayeleri  → created_at ASC
    2. Live redirect     → listenin EN SONUNA (varsa), stream_id dolu

Hata Yönetimi:
  DB hataları   → logger.error + capture_exception → DatabaseException (500)
  Disk hataları → FileNotFoundError sessizce yutulur, OSError loglanır
"""

import contextlib
import os
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from fastapi import UploadFile
from sqlalchemy import delete as sql_delete
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BadRequestException, DatabaseException, ForbiddenException, NotFoundException
from app.core.logger import capture_exception, get_logger
from app.models.block import UserBlock
from app.models.follow import Follow
from app.models.notification import Notification
from app.models.story import Story, StoryView
from app.models.stream import LiveStream
from app.models.user import User
from app.schemas.story import (
    MyStoriesResponse,
    StoryAuthorOut,
    StoryItemOut,
    StoryViewerOut,
    StoryViewersResponse,
    UserStoryGroupResponse,
)
from app.services.like_service import LikeService
from app.utils.media_processor import detect_image_type, detect_video_type

logger = get_logger(__name__)


class StoryService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # ── Hybrid: Video hikayeleri + Canlı yayın harmanlama ────────────────────

    async def get_following_stories(self, current_user_id: int) -> list[UserStoryGroupResponse]:
        """
        Takip edilen kullanıcıların aktif video hikayelerini ve aktif canlı
        yayınlarını tek sorguda çekip kullanıcı bazlı birleştirir.

        Adım A — Video sorgusu:
          stories JOIN users JOIN follows WHERE expires_at > now()
          ORDER BY created_at ASC (her grubun içi kronolojik)

        Adım B — Canlı yayın sorgusu:
          live_streams JOIN users JOIN follows WHERE is_live = True

        Adım C — Python tarafı gruplama (defaultdict):
          Her user_id için ayrı bir grup tutulur.
          Videolar created_at ASC sırasında eklenir (Adım A zaten sıralı döner).
          Kullanıcı canlı yayındaysa, grubun sonuna story_type='live_redirect' eklenir.
          latest_activity_at = max(son video created_at, stream started_at)
          Gruplar latest_activity_at DESC sırasına sokulur.
        """
        # ── Adım A: Video hikayeleri ──────────────────────────────────────────
        try:
            _blocked_users = (
                select(UserBlock.blocked_id)
                .where(UserBlock.blocker_id == current_user_id)
                .union_all(select(UserBlock.blocker_id).where(UserBlock.blocked_id == current_user_id))
            )
            video_query = (
                select(Story, User)
                .join(User, User.id == Story.user_id)
                .join(Follow, Follow.followed_id == Story.user_id)
                .where(
                    Follow.follower_id == current_user_id,
                    Follow.status == "accepted",
                    Story.expires_at > func.now(),
                    Story.status == "ready",
                    Story.user_id.not_in(_blocked_users),
                )
                .order_by(Story.created_at.asc())
            )
            video_result = await self.db.execute(video_query)
            video_rows = video_result.all()
        except Exception as exc:
            logger.error(
                "[STORY] Video hikayeleri getirilemedi | user_id=%s | %s",
                current_user_id,
                exc,
                exc_info=True,
            )
            capture_exception(exc)
            raise DatabaseException(code="STORY_LOAD_FAILED") from exc

        # ── Adım B: Aktif canlı yayınlar ─────────────────────────────────────
        try:
            live_query = (
                select(LiveStream, User)
                .join(User, User.id == LiveStream.host_id)
                .join(Follow, Follow.followed_id == LiveStream.host_id)
                .where(
                    Follow.follower_id == current_user_id,
                    Follow.status == "accepted",
                    LiveStream.is_live,
                    LiveStream.host_id.not_in(_blocked_users),
                )
            )
            live_result = await self.db.execute(live_query)
            live_rows = live_result.all()
        except Exception as exc:
            logger.error(
                "[STORY] Canlı yayınlar getirilemedi | user_id=%s | %s",
                current_user_id,
                exc,
                exc_info=True,
            )
            capture_exception(exc)
            raise DatabaseException(code="STORY_LOAD_FAILED") from exc

        # ── Adım C: Kullanıcı bazlı gruplama (defaultdict) ───────────────────
        # Yapı: { user_id: { "user": User, "video_stories": [Story,...],
        #                    "live_stream": LiveStream | None,
        #                    "latest_at": datetime | None } }
        groups: dict[int, dict] = defaultdict(
            lambda: {
                "user": None,
                "video_stories": [],
                "live_stream": None,
                "latest_at": None,
            }
        )

        # Videoları gruba ekle — sorgu zaten created_at ASC döndürdü
        for story, user in video_rows:
            g = groups[user.id]
            g["user"] = user
            g["video_stories"].append(story)
            if g["latest_at"] is None or story.created_at > g["latest_at"]:
                g["latest_at"] = story.created_at

        # Canlı yayınları gruba ekle — kullanıcı henüz video atmamış olabilir
        for stream, user in live_rows:
            g = groups[user.id]
            if g["user"] is None:
                g["user"] = user
            g["live_stream"] = stream
            # Canlı yayın başlangıcını da latest_at hesabına kat
            stream_start = stream.started_at
            if g["latest_at"] is None or (stream_start is not None and stream_start > g["latest_at"]):
                g["latest_at"] = stream_start

        # Grupları latest_activity_at DESC sırala
        sorted_groups = sorted(
            [g for g in groups.values() if g["user"] is not None],
            key=lambda g: g["latest_at"] or datetime.min.replace(tzinfo=UTC),
            reverse=True,
        )

        # ── Batch likes (video hikayeler için) ───────────────────────────────
        all_story_ids = [s.id for g in sorted_groups for s in g["video_stories"]]
        like_counts, liked_set = await LikeService.batch_story_likes(self.db, all_story_ids, current_user_id)

        # ── Batch view counts (yalnızca kendi hikayeler için) ─────────────────
        my_story_ids = [
            s.id
            for g in sorted_groups
            for s in g["video_stories"]
            if g["user"] is not None and g["user"].id == current_user_id
        ]
        view_counts: dict[int, int] = {}
        if my_story_ids:
            try:
                vc_result = await self.db.execute(
                    select(StoryView.story_id, func.count().label("cnt"))
                    .where(StoryView.story_id.in_(my_story_ids))
                    .group_by(StoryView.story_id)
                )
                view_counts = {row.story_id: row.cnt for row in vc_result}
            except Exception as exc:
                logger.warning("[STORY] View count batch başarısız | %s", exc)

        # ── Response inşası ───────────────────────────────────────────────────
        response: list[UserStoryGroupResponse] = []
        for g in sorted_groups:
            user_obj: User = g["user"]
            items: list[StoryItemOut] = []

            # 1. Video hikayeleri (created_at ASC — sorgu sırası korundu)
            for story in g["video_stories"]:
                items.append(
                    StoryItemOut(
                        id=story.id,
                        story_type=story.media_type,
                        video_url=story.video_url,
                        thumbnail_url=story.thumbnail_url,
                        expires_at=story.expires_at,
                        created_at=story.created_at,
                        stream_id=None,
                        likes_count=like_counts.get(story.id, 0),
                        is_liked=story.id in liked_set,
                        views_count=view_counts.get(story.id, 0),
                    )
                )

            # 2. Canlı yayın yönlendirmesi — listenin EN SONUNA
            if g["live_stream"] is not None:
                stream = g["live_stream"]
                items.append(
                    StoryItemOut(
                        id=stream.id,
                        story_type="live_redirect",
                        stream_id=stream.id,
                        thumbnail_url=stream.thumbnail_url,
                    )
                )

            live_stream: LiveStream | None = g["live_stream"]
            response.append(
                UserStoryGroupResponse(
                    user=StoryAuthorOut(
                        id=user_obj.id,
                        username=user_obj.username,
                        full_name=user_obj.full_name,
                        profile_image_url=user_obj.profile_image_url,
                        profile_image_thumb_url=user_obj.profile_image_thumb_url,
                        is_verified=getattr(user_obj, "is_verified", False),
                        user_type=user_obj.user_type,
                        has_story=bool(g["video_stories"]),
                        is_live=live_stream is not None,
                        active_stream_id=live_stream.id if live_stream is not None else None,
                    ),
                    items=items,
                    latest_activity_at=g["latest_at"] or datetime.min.replace(tzinfo=UTC),
                )
            )

        logger.info(
            "[STORY] Hybrid hikayeler listelendi | user_id=%s | grup_sayısı=%d",
            current_user_id,
            len(response),
        )
        return response

    # ── Tekil kullanıcı hikaye grubu ──────────────────────────────────────────

    async def get_user_story_group(
        self, current_user_id: int, target_username: str
    ) -> UserStoryGroupResponse | None:
        """
        Belirtilen kullanıcının aktif hikayelerini ve canlı yayınını döner.

        Gizlilik kuralları:
          - Bilateral block varsa → NotFoundException(USER_NOT_FOUND)
          - Hesap private AND takipçi değilse → NotFoundException(USER_NOT_FOUND)
          - Hikaye ve canlı yayın yoksa → None
        """
        # Hedef kullanıcıyı bul
        target_result = await self.db.execute(
            select(User).where(User.username == target_username)
        )
        target_user = target_result.scalar_one_or_none()
        if target_user is None:
            raise NotFoundException(code="USER_NOT_FOUND")

        # Bilateral block kontrolü
        block_result = await self.db.execute(
            select(func.count())
            .select_from(UserBlock)
            .where(
                UserBlock.blocker_id.in_([current_user_id, target_user.id]),
                UserBlock.blocked_id.in_([current_user_id, target_user.id]),
                UserBlock.blocker_id != UserBlock.blocked_id,
            )
        )
        if block_result.scalar():
            raise NotFoundException(code="USER_NOT_FOUND")

        # Gizli hesap → takipçi kontrolü
        if target_user.is_private and target_user.id != current_user_id:
            follow_result = await self.db.execute(
                select(func.count())
                .select_from(Follow)
                .where(
                    Follow.follower_id == current_user_id,
                    Follow.followed_id == target_user.id,
                    Follow.status == "accepted",
                )
            )
            if not follow_result.scalar():
                raise NotFoundException(code="USER_NOT_FOUND")

        # Video hikayeleri
        video_result = await self.db.execute(
            select(Story)
            .where(
                Story.user_id == target_user.id,
                Story.expires_at > func.now(),
                Story.status == "ready",
            )
            .order_by(Story.created_at.asc())
        )
        video_stories = list(video_result.scalars().all())

        # Aktif canlı yayın
        live_result = await self.db.execute(
            select(LiveStream)
            .where(LiveStream.host_id == target_user.id, LiveStream.is_live)
            .limit(1)
        )
        live_stream = live_result.scalar_one_or_none()

        if not video_stories and live_stream is None:
            return None

        # Like'lar
        story_ids = [s.id for s in video_stories]
        like_counts, liked_set = await LikeService.batch_story_likes(
            self.db, story_ids, current_user_id
        )

        items: list[StoryItemOut] = []
        latest_at: datetime | None = None
        for story in video_stories:
            items.append(
                StoryItemOut(
                    id=story.id,
                    story_type=story.media_type,
                    video_url=story.video_url,
                    thumbnail_url=story.thumbnail_url,
                    expires_at=story.expires_at,
                    created_at=story.created_at,
                    stream_id=None,
                    likes_count=like_counts.get(story.id, 0),
                    is_liked=story.id in liked_set,
                    views_count=0,
                )
            )
            if latest_at is None or story.created_at > latest_at:
                latest_at = story.created_at

        if live_stream is not None:
            items.append(
                StoryItemOut(
                    id=live_stream.id,
                    story_type="live_redirect",
                    stream_id=live_stream.id,
                    thumbnail_url=live_stream.thumbnail_url,
                )
            )
            if live_stream.started_at and (latest_at is None or live_stream.started_at > latest_at):
                latest_at = live_stream.started_at

        return UserStoryGroupResponse(
            user=StoryAuthorOut(
                id=target_user.id,
                username=target_user.username,
                full_name=target_user.full_name,
                profile_image_url=target_user.profile_image_url,
                profile_image_thumb_url=target_user.profile_image_thumb_url,
                is_verified=getattr(target_user, "is_verified", False),
                user_type=target_user.user_type,
                has_story=bool(video_stories),
                is_live=live_stream is not None,
                active_stream_id=live_stream.id if live_stream is not None else None,
            ),
            items=items,
            latest_activity_at=latest_at or datetime.min.replace(tzinfo=UTC),
        )

    # ── Video yükleme ─────────────────────────────────────────────────────────

    async def upload_story(self, user_id: int, file: UploadFile) -> Story:
        """
        Ham video/görseli MinIO'ya yükler, Story DB kaydı oluşturur ve döner.

        Video hikayeleri status='processing' ile oluşturulur; FFmpeg sıkıştırması
        ARQ video worker'ına (process_story_video_task) delege edilir.
        Görseller doğrudan status='ready' ile hazır olur.

        Çağıran (router) video ise story.video_path kullanarak ARQ'yu tetikler.
        """
        _MAX_BYTES = 20 * 1024 * 1024  # 20 MB

        raw = await file.read()
        if len(raw) > _MAX_BYTES:
            raise BadRequestException(code="STORY_FILE_TOO_LARGE")

        # Magic-byte doğrulaması — client header/uzantısına güvenilmez (SVG/HTML XSS)
        _img_ext = detect_image_type(raw)
        _vid_ext = detect_video_type(raw)
        if _img_ext:
            is_image = True
            ext = f".{_img_ext}"
            content_type = "image/jpeg"
            media_type = "image"
        elif _vid_ext:
            is_image = False
            ext = f".{_vid_ext}"
            content_type = "video/mp4"
            media_type = "video"
        else:
            raise BadRequestException(code="INVALID_MEDIA_FORMAT")

        import tempfile

        from app.services import storage_service as storage

        filename = f"{uuid.uuid4().hex}{ext}"
        minio_key = f"stories/{filename}"

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = os.path.join(tmp_dir, filename)
            with open(tmp_path, "wb") as fh:
                fh.write(raw)
            try:
                video_url = await storage.upload_file(minio_key, tmp_path, content_type)
            except Exception as exc:
                logger.error(
                    "[STORY UPLOAD] MinIO yükleme başarısız | user_id=%s | %s",
                    user_id,
                    exc,
                    exc_info=True,
                )
                capture_exception(exc)
                raise DatabaseException(code="STORY_LOAD_FAILED") from exc

        expires_at = datetime.now(UTC) + timedelta(hours=24)
        # Görseller hemen hazır; videolar ARQ işleyene kadar 'processing' olarak kalır
        initial_status = "ready" if is_image else "processing"

        story = Story(
            user_id=user_id,
            media_type=media_type,
            video_path=minio_key,
            video_url=video_url,
            status=initial_status,
            expires_at=expires_at,
        )
        try:
            self.db.add(story)
            await self.db.commit()
            await self.db.refresh(story)
        except Exception as exc:
            await storage.delete_object(minio_key)
            logger.error(
                "[STORY UPLOAD] DB kaydı oluşturulamadı | user_id=%s | %s",
                user_id,
                exc,
                exc_info=True,
            )
            capture_exception(exc)
            raise DatabaseException("Hikaye kaydedilemedi") from exc

        logger.info(
            "[STORY UPLOAD] Kabul edildi | story_id=%d | user_id=%s | status=%s | key=%s",
            story.id,
            user_id,
            initial_status,
            minio_key,
        )

        # Görsel hikayeler işleme beklemez — anında ready, cache + WS push gerekli.
        # Videolar video_tasks.py içinde on_story_ready() çağırır.
        if is_image:
            from app.services.user_status_cache import on_story_ready

            await on_story_ready(user_id, story.expires_at.isoformat())

        return story

    # ── Kendi hikayelerim ─────────────────────────────────────────────────────

    async def get_my_stories(self, user_id: int) -> MyStoriesResponse:
        """
        Giriş yapan kullanıcının süresi dolmamış video hikayelerini döner.
        En yeniden en eskiye (created_at DESC) sıralar.
        """
        try:
            query = (
                select(Story)
                .where(Story.user_id == user_id, Story.expires_at > func.now())
                .order_by(Story.created_at.desc())
            )
            result = await self.db.execute(query)
            stories = result.scalars().all()
        except Exception as exc:
            logger.error(
                "[STORY] Kendi hikayeler getirilemedi | user_id=%s | %s",
                user_id,
                exc,
                exc_info=True,
            )
            capture_exception(exc)
            raise DatabaseException(code="STORY_LOAD_FAILED") from exc

        story_ids = [s.id for s in stories]
        vc_map: dict[int, int] = {}
        if story_ids:
            try:
                vc_res = await self.db.execute(
                    select(StoryView.story_id, func.count().label("cnt"))
                    .where(StoryView.story_id.in_(story_ids))
                    .group_by(StoryView.story_id)
                )
                vc_map = {row.story_id: row.cnt for row in vc_res}
            except Exception as exc:
                logger.warning("[STORY] get_my_stories view count batch başarısız | %s", exc)

        like_counts, _ = await LikeService.batch_story_likes(self.db, story_ids, user_id)

        items = [
            StoryItemOut(
                id=s.id,
                story_type=s.media_type,
                video_url=s.video_url,
                thumbnail_url=s.thumbnail_url,
                expires_at=s.expires_at,
                created_at=s.created_at,
                stream_id=None,
                status=s.status,
                likes_count=like_counts.get(s.id, 0),
                views_count=vc_map.get(s.id, 0),
            )
            for s in stories
        ]
        logger.info(
            "[STORY] Kendi hikayeler listelendi | user_id=%s | adet=%d",
            user_id,
            len(items),
        )
        return MyStoriesResponse(items=items, total=len(items))

    # ── Hikaye görüntüleme kaydı ──────────────────────────────────────────────

    async def record_story_view(self, story_id: int, viewer_id: int) -> None:
        """
        Hikayeyi görüntüleyen kullanıcıyı story_views tablosuna kaydeder.
        story_id + viewer_id UNIQUE — aynı kişi birden fazla kayıt üretmez.
        Hikaye sahibinin kendi görüntülemesi sessizce görmezden gelinir.
        """
        # Hikayenin var olup olmadığını ve sahibini kontrol et
        try:
            result = await self.db.execute(select(Story.user_id).where(Story.id == story_id))
            row = result.scalar_one_or_none()
        except Exception as exc:
            logger.error(
                "[STORY VIEW] Hikaye sorgulanamadı | story_id=%s | %s",
                story_id,
                exc,
                exc_info=True,
            )
            capture_exception(exc)
            raise DatabaseException(code="STORY_VIEW_FAILED") from exc

        if row is None:
            raise NotFoundException(code="STORY_NOT_FOUND")

        # Kendi hikayesini görüntüleme → kayıt üretme
        if row == viewer_id:
            return

        try:
            await self.db.execute(
                # INSERT ... ON CONFLICT DO NOTHING — yarış güvenli tekil kayıt
                text(
                    "INSERT INTO story_views (story_id, viewer_id) "
                    "VALUES (:story_id, :viewer_id) "
                    "ON CONFLICT ON CONSTRAINT uq_story_viewer DO NOTHING"
                ),
                {"story_id": story_id, "viewer_id": viewer_id},
            )
            await self.db.commit()
        except Exception as exc:
            logger.error(
                "[STORY VIEW] Kayıt oluşturulamadı | story_id=%s | viewer_id=%s | %s",
                story_id,
                viewer_id,
                exc,
                exc_info=True,
            )
            capture_exception(exc)
            raise DatabaseException(code="STORY_VIEW_FAILED") from exc

        logger.info(
            "[STORY VIEW] Kaydedildi | story_id=%s | viewer_id=%s",
            story_id,
            viewer_id,
        )

    # ── Hikaye görüntüleyenler listesi ────────────────────────────────────────

    async def get_story_viewers(
        self,
        story_id: int,
        owner_id: int,
        limit: int = 50,
        offset: int = 0,
    ) -> StoryViewersResponse:
        """
        Belirtilen hikayeyi kimler gördü? Yalnızca hikaye sahibi görebilir.
        Görüntülemeleri en yeni → en eski (viewed_at DESC) sıralar.
        Sayfalama: limit/offset ile; total tüm görüntüleme sayısını döner.
        """
        # Sahiplik kontrolü
        try:
            result = await self.db.execute(select(Story.user_id).where(Story.id == story_id))
            row = result.scalar_one_or_none()
        except Exception as exc:
            logger.error(
                "[STORY VIEWERS] Hikaye sorgulanamadı | story_id=%s | %s",
                story_id,
                exc,
                exc_info=True,
            )
            capture_exception(exc)
            raise DatabaseException(code="STORY_LOAD_FAILED") from exc

        if row is None:
            raise NotFoundException(code="STORY_NOT_FOUND")

        if row != owner_id:
            raise ForbiddenException(code="STORY_VIEWERS_FORBIDDEN")

        # Toplam görüntülenme sayısı (sayfalama için)
        try:
            count_result = await self.db.execute(select(func.count()).where(StoryView.story_id == story_id))
            total = count_result.scalar_one()
        except Exception as exc:
            logger.error(
                "[STORY VIEWERS] Sayım getirilemedi | story_id=%s | %s",
                story_id,
                exc,
                exc_info=True,
            )
            capture_exception(exc)
            raise DatabaseException(code="STORY_LOAD_FAILED") from exc

        # Sayfalanmış sorgu — yalnızca ihtiyaç duyulan kolonlar seçilir
        try:
            query = (
                select(
                    StoryView.viewed_at,
                    User.id.label("user_id"),
                    User.username,
                    User.full_name,
                    User.profile_image_thumb_url,
                )
                .join(User, User.id == StoryView.viewer_id)
                .where(StoryView.story_id == story_id)
                .order_by(StoryView.viewed_at.desc(), StoryView.id.desc())
                .limit(limit)
                .offset(offset)
            )
            result = await self.db.execute(query)
            rows = result.all()
        except Exception as exc:
            logger.error(
                "[STORY VIEWERS] Görüntüleyenler getirilemedi | story_id=%s | %s",
                story_id,
                exc,
                exc_info=True,
            )
            capture_exception(exc)
            raise DatabaseException(code="STORY_LOAD_FAILED") from exc

        viewers = [
            StoryViewerOut(
                user_id=row.user_id,
                username=row.username,
                full_name=row.full_name,
                profile_image_thumb_url=row.profile_image_thumb_url,
                viewed_at=row.viewed_at,
            )
            for row in rows
        ]
        logger.info(
            "[STORY VIEWERS] Listelendi | story_id=%s | owner_id=%s | offset=%d | adet=%d | total=%d",
            story_id,
            owner_id,
            offset,
            len(viewers),
            total,
        )
        return StoryViewersResponse(story_id=story_id, viewers=viewers, total=total)

    # ── Hikaye silme (kullanıcı isteği) ───────────────────────────────────────

    async def delete_story(self, user_id: int, story_id: int) -> None:
        """
        Kullanıcının kendi hikayesini siler.
          - Sahiplik kontrolü: story.user_id != user_id → ForbiddenException
          - Disk: video + thumbnail dosyaları silinir (bulunamazsa sessizce geçer)
          - DB: story kaydı silinir; story_views CASCADE ile otomatik temizlenir
        """
        try:
            result = await self.db.execute(select(Story).where(Story.id == story_id))
            story = result.scalar_one_or_none()
        except Exception as exc:
            logger.error("[STORY DELETE] Sorgu hatası | story_id=%d | %s", story_id, exc, exc_info=True)
            capture_exception(exc)
            raise DatabaseException(code="STORY_LOAD_FAILED") from exc

        if story is None:
            raise NotFoundException(code="STORY_NOT_FOUND")
        if story.user_id != user_id:
            raise ForbiddenException(code="STORY_DELETE_FORBIDDEN")

        # MinIO referanslarını commit öncesinde kaydet — session expunge'dan önce
        video_path = story.video_path
        thumbnail_url = story.thumbnail_url

        # Önce DB'yi commit et; MinIO hatası DB tutarlılığını bozmamalı
        try:
            await self.db.execute(
                sql_delete(Notification).where(
                    Notification.type == "story_liked",
                    Notification.related_id == story_id,
                )
            )
            await self.db.delete(story)
            await self.db.commit()
        except Exception as exc:
            logger.error("[STORY DELETE] DB silme hatası | story_id=%d | %s", story_id, exc, exc_info=True)
            capture_exception(exc)
            raise DatabaseException("Hikaye silinemedi") from exc

        # DB commit başarılı — MinIO nesnelerini sil
        # Hata durumunda arka planda çalışan cleanup görevi yetim dosyaları temizler
        from app.services import storage_service as storage

        if video_path:
            if video_path.startswith("/"):
                # Eski disk path (migration öncesi kayıtlar)
                with contextlib.suppress(FileNotFoundError, OSError):
                    os.remove(video_path)
            else:
                try:
                    await storage.delete_object(video_path)
                    logger.info("[STORY DELETE] video silindi | story_id=%d", story_id)
                except Exception as exc:
                    logger.warning("[STORY DELETE] MinIO video silinemedi | story_id=%d | %s", story_id, exc)

        if thumbnail_url:
            try:
                await storage.delete_object(storage.url_to_key(thumbnail_url))
            except Exception as exc:
                logger.warning("[STORY DELETE] MinIO thumbnail silinemedi | story_id=%d | %s", story_id, exc)

        logger.info("[STORY DELETE] Silindi | story_id=%d | user_id=%d", story_id, user_id)

        # Kullanıcının başka aktif hikayesi kalmadıysa has_story=False push et
        remaining = await self.db.scalar(
            select(func.count()).where(
                Story.user_id == user_id,
                Story.status == "ready",
                Story.expires_at > func.now(),
            )
        )
        if not remaining:
            from app.services.user_status_cache import on_story_removed

            await on_story_removed(user_id)

    # ── Süresi dolan hikayelerin temizlenmesi ─────────────────────────────────

    @staticmethod
    async def cleanup_expired_stories(db: AsyncSession) -> tuple[int, list[str]]:
        """
        expires_at < now() olan tüm hikayeleri iki aşamada temizler:

          1. Faz — DB (hızlı, < 5 ms):
             DELETE ... RETURNING ile hikayeleri ve story_liked bildirimlerini
             tek bir transaction'da atomik olarak siler; commit hemen yapılır.
             story_views, StoryLike ve story_views CASCADE ON DELETE ile otomatik
             silinir — açık transaction'da N×MinIO çağrısı yok.

          2. Faz — MinIO (transaction dışı, arayan halleder):
             Silinen nesnelere ait MinIO key listesi döner. DB session kapandıktan
             sonra arayan bu key'leri background'da siler (batch_delete_minio_objects_task).

        Dönüş: (silinen_hikaye_sayısı, minio_key_listesi)
        """
        from app.services import storage_service as storage

        try:
            # Atomik DELETE — story_views ve StoryLike DB CASCADE ile silinir
            result = await db.execute(
                text("DELETE FROM stories WHERE expires_at < NOW() RETURNING id, user_id, video_path, thumbnail_url")
            )
            rows = result.fetchall()
        except Exception as exc:
            logger.error("[STORY CLEANUP] DELETE RETURNING başarısız | %s", exc, exc_info=True)
            capture_exception(exc)
            raise DatabaseException(code="STORY_LOAD_FAILED") from exc

        if not rows:
            return 0, []

        story_ids = [r.id for r in rows]
        minio_keys: list[str] = []
        disk_paths: list[str] = []

        for r in rows:
            if r.video_path:
                if r.video_path.startswith("/"):
                    disk_paths.append(r.video_path)
                else:
                    minio_keys.append(r.video_path)
            if r.thumbnail_url:
                key = storage.url_to_key(r.thumbnail_url)
                if key:
                    minio_keys.append(key)

        # story_liked bildirimleri aynı transaction'da temizlenir
        try:
            await db.execute(
                sql_delete(Notification).where(
                    Notification.type == "story_liked",
                    Notification.related_id.in_(story_ids),
                )
            )
        except Exception as exc:
            logger.error("[STORY CLEANUP] Bildirim temizleme hatası | %s", exc, exc_info=True)
            capture_exception(exc)

        try:
            await db.commit()  # Hızlı commit — MinIO çağrısı yok
        except Exception as exc:
            logger.error("[STORY CLEANUP] Commit başarısız | %s", exc, exc_info=True)
            capture_exception(exc)
            raise DatabaseException(code="STORY_LOAD_FAILED") from exc

        # Eski disk path'leri commit sonrası sil (migration öncesi kayıtlar)
        for path in disk_paths:
            with contextlib.suppress(FileNotFoundError, OSError):
                os.remove(path)

        logger.info(
            "[STORY CLEANUP] DB fazı tamamlandı | silinen=%d | minio_key=%d | disk=%d",
            len(rows),
            len(minio_keys),
            len(disk_paths),
        )

        # Hikayesi silinen kullanıcılar için has_story=False push et
        # (sadece başka aktif hikayesi olmayanlar için)
        affected_user_ids = {r.user_id for r in rows}
        if affected_user_ids:
            from app.services.user_status_cache import on_story_removed

            remaining_rows = await db.execute(
                select(Story.user_id).where(
                    Story.user_id.in_(affected_user_ids),
                    Story.status == "ready",
                    Story.expires_at > func.now(),
                )
            )
            users_with_stories = {uid for (uid,) in remaining_rows.fetchall()}
            for uid in affected_user_ids - users_with_stories:
                await on_story_removed(uid)

        return len(rows), minio_keys
