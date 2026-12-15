"""
Story router — Clean Router Pattern.

Her endpoint sadece:
  1. Bağımlılıkları (auth, db) alır
  2. StoryService'i instantiate eder
  3. Uygun servis metodunu çağırır ve sonucu döner

İş mantığı tamamen app.services.story_service.StoryService'e taşınmıştır.
"""


from fastapi import APIRouter, Depends, File, Query, Request, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logger import get_logger
from app.database import get_db
from app.models.user import User
from app.schemas.story import MyStoriesResponse, StoryLikersResponse, StoryLikerOut, StoryViewersResponse, UserStoryGroupResponse
from app.services.like_service import LikeService
from app.services.story_service import StoryService
from app.utils.auth import get_current_user

logger = get_logger(__name__)

router = APIRouter(prefix="/api/stories", tags=["stories"])


@router.get("/following", response_model=list[UserStoryGroupResponse])
async def get_following_stories(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Kullanıcının takip ettiği kişilerin aktif (süresi dolmamış) hikayelerini
    kullanıcı bazlı gruplayarak döner.

    Sıralama: En son hikaye atan kullanıcı başta; her kullanıcının
    kendi hikayeleri en eski → en yeni (created_at ASC).
    """
    return await StoryService(db).get_following_stories(current_user.id)


@router.get("/user/{username}", response_model=UserStoryGroupResponse | None)
async def get_user_stories(
    username: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Belirtilen kullanıcının aktif hikayelerini ve canlı yayınını döner.
    Public profil avatar tap → hikaye/canlı yönlendirmesi için kullanılır.
    """
    return await StoryService(db).get_user_story_group(current_user.id, username)


@router.get("/mine", response_model=MyStoriesResponse)
async def get_my_stories(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Giriş yapan kullanıcının süresi dolmamış aktif hikayelerini döner.
    Tray'de kendi avatar'ını göstermek ve viewer'da kendi içeriklerine erişmek için kullanılır.
    """
    return await StoryService(db).get_my_stories(current_user.id)


@router.post("/upload", status_code=status.HTTP_202_ACCEPTED)
async def upload_story(
    request: Request,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Ham video/görseli MinIO'ya yükler, Story kaydı oluşturur ve HTTP 202 döner.

    Videolar status='processing' olarak kaydedilir; FFmpeg sıkıştırma ve thumbnail
    ARQ video worker'ında (process_story_video_task) arka planda işlenir.
    Görseller status='ready' olarak anında hazır olur.
    """
    story = await StoryService(db).upload_story(current_user.id, file)

    if story.media_type == "video":
        try:
            pool = request.app.state.arq_pool
            await pool.enqueue_job(
                "process_story_video_task",
                story.id,
                story.video_path,
                _queue_name="video",
            )
            logger.info(
                "[STORY UPLOAD] ARQ kuyruğa alındı | story_id=%d | key=%s",
                story.id,
                story.video_path,
            )
        except Exception as exc:
            logger.warning(
                "[STORY UPLOAD] ARQ enqueue başarısız, story işlenmeyecek | story_id=%d | %s",
                story.id,
                exc,
            )

    return {
        "id": story.id,
        "video_url": story.video_url,
        "expires_at": story.expires_at,
        "status": story.status,
    }


@router.delete("/{story_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_story(
    story_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Kullanıcının kendi hikayesini siler.
    Disk'teki video + thumbnail dosyaları ve DB kaydı (+ story_views CASCADE) temizlenir.
    """
    await StoryService(db).delete_story(current_user.id, story_id)


@router.post("/{story_id}/like")
async def toggle_story_like(
    story_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Hikayeyi beğen / beğeniyi kaldır (toggle). Güncel `likes_count` ve `is_liked` döner."""
    return await LikeService(db).toggle_story_like(story_id, current_user.id, current_user.username)


@router.post("/{story_id}/view", status_code=status.HTTP_204_NO_CONTENT)
async def record_story_view(
    story_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Kullanıcının bir hikayeyi gördüğünü kaydeder.
    Hikaye sahibinin kendi görüntülemesi sessizce görmezden gelinir.
    story_id + viewer_id UNIQUE — tekrar çağrılsa 204 döner, kayıt üretmez.
    """
    await StoryService(db).record_story_view(story_id, current_user.id)


@router.get("/{story_id}/viewers", response_model=StoryViewersResponse)
async def get_story_viewers(
    story_id: int,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Belirtilen hikayeyi görüntüleyen kullanıcıların listesini döner.
    Yalnızca hikaye sahibi bu endpoint'i çağırabilir.
    """
    return await StoryService(db).get_story_viewers(story_id, current_user.id, limit=limit, offset=offset)


@router.get("/{story_id}/likers", response_model=StoryLikersResponse)
async def get_story_likers(
    story_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Belirtilen hikayeyi beğenen kullanıcıların listesini döner.
    Yalnızca hikaye sahibi bu endpoint'i çağırabilir.
    """
    rows = await LikeService(db).get_story_likers(story_id, current_user.id)
    return StoryLikersResponse(
        story_id=story_id,
        likers=[StoryLikerOut(**r) for r in rows],
        total=len(rows),
    )


@router.post("/cleanup", status_code=200)
async def cleanup_expired_stories(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Süresi dolan hikayeleri diskten ve DB'den siler.

    ⚠️  Bu endpoint yalnızca admin/internal kullanım içindir.
        Üretimde bir cron job veya ARQ task'e taşınması önerilir.
    """
    if current_user.email != (await _get_admin_email()):
        from app.core.exceptions import ForbiddenException

        raise ForbiddenException()

    deleted = await StoryService.cleanup_expired_stories(db)
    logger.info(
        "[STORY CLEANUP] Manuel tetikleme | tetikleyen=%s | silinen=%d",
        current_user.username,
        deleted,
    )
    return {"deleted": deleted}


async def _get_admin_email() -> str:
    from app.config import settings

    return settings.admin_email
