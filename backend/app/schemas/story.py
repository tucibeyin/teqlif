from datetime import datetime

from pydantic import BaseModel

from app.schemas.user import UserMiniOut


class StoryAuthorOut(UserMiniOut):
    """Hikayenin sahibine ait özet kullanıcı bilgisi."""


class StoryItemOut(BaseModel):
    """
    Tek bir story öğesi — video hikayesi veya canlı yayın yönlendirmesi.

    story_type:
      'video'         → normal video hikayesi; video_url, expires_at, created_at dolu.
      'live_redirect' → kullanıcı şu an canlı; stream_id dolu, video alanları None.
    """

    id: int
    story_type: str  # 'video' | 'live_redirect'
    video_url: str | None = None
    thumbnail_url: str | None = None
    expires_at: datetime | None = None
    created_at: datetime | None = None
    stream_id: int | None = None
    likes_count: int = 0
    is_liked: bool = False
    views_count: int = 0
    status: str = "ready"  # 'processing' | 'ready'

    model_config = {"from_attributes": True}


class UserStoryGroupResponse(BaseModel):
    """
    Kullanıcı bazlı gruplanmış hybrid story listesi.

    Sıralama garantileri (service katmanında uygulanır):
      - `items` listesi: video hikayeleri created_at ASC, en sona live_redirect (varsa).
      - Grup listesi: en son aksiyonu (hikaye veya canlı yayın) olan kullanıcı başta.
    """

    user: StoryAuthorOut
    items: list[StoryItemOut]
    latest_activity_at: datetime


class StoryViewerOut(BaseModel):
    """Bir hikayeyi görüntüleyen kullanıcı özeti."""

    user_id: int
    username: str
    full_name: str
    profile_image_thumb_url: str | None = None
    viewed_at: datetime

    model_config = {"from_attributes": True}


class StoryViewersResponse(BaseModel):
    """Bir hikayeyi görüntüleyen kullanıcıların listesi."""

    story_id: int
    viewers: list[StoryViewerOut]
    total: int


class StoryLikerOut(BaseModel):
    """Bir hikayeyi beğenen kullanıcı özeti."""

    user_id: int
    username: str
    full_name: str
    profile_image_thumb_url: str | None = None
    liked_at: datetime

    model_config = {"from_attributes": True}


class StoryLikersResponse(BaseModel):
    """Bir hikayeyi beğenen kullanıcıların listesi."""

    story_id: int
    likers: list[StoryLikerOut]
    total: int


class MyStoriesResponse(BaseModel):
    """Giriş yapan kullanıcının kendi aktif hikayelerinin listesi."""

    items: list[StoryItemOut]
    total: int


# Geriye dönük uyumluluk — eski kod StoryOut adını kullanıyorsa import kırılmasın
StoryOut = StoryItemOut
