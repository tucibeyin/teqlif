from datetime import datetime

from pydantic import BaseModel, field_validator

from app.constants.listing import VALID_CATEGORIES
from app.schemas.user import UserMiniOut

VALID_STREAM_CATEGORIES: frozenset[str] = VALID_CATEGORIES | {"chat"}


class StreamStart(BaseModel):
    title: str
    category: str
    subcategory: str | None = None

    @field_validator("title")
    @classmethod
    def title_valid(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 3:
            raise ValueError("Başlık en az 3 karakter olmalı")
        if len(v) > 200:
            raise ValueError("Başlık en fazla 200 karakter olabilir")
        return v

    @field_validator("category")
    @classmethod
    def category_valid(cls, v: str) -> str:
        v = v.strip().lower()
        if v not in VALID_STREAM_CATEGORIES:
            raise ValueError(f"Geçersiz kategori. Geçerli değerler: {', '.join(VALID_STREAM_CATEGORIES)}")
        return v


class StreamHostOut(UserMiniOut):
    pass


class StreamOut(BaseModel):
    id: int
    room_name: str
    title: str
    category: str
    subcategory: str | None = None
    host: StreamHostOut
    viewer_count: int
    started_at: datetime
    thumbnail_url: str | None = None
    likes_count: int = 0
    model_config = {"from_attributes": True}


class StreamTokenOut(BaseModel):
    stream_id: int
    room_name: str
    livekit_url: str
    token: str
    category: str
    video_quality_profile: str = "standard"  # "tier1"|"tier2"|"tier3" | "standard"


class JoinTokenOut(BaseModel):
    stream_id: int
    room_name: str
    livekit_url: str
    token: str
    title: str
    category: str
    host_username: str
    host_livekit_identity: str  # LiveKit token identity = str(host.id)


class PeekTokenOut(BaseModel):
    """Viewer kaydı oluşturmadan ön-bağlantı için hafif token."""
    stream_id: int
    room_name: str
    livekit_url: str
    token: str
    title: str
    category: str
    host_username: str
    host_livekit_identity: str


class SwipeLiveConfig(BaseModel):
    """
    SwipeLive başlangıcında mobil uygulamaya gönderilen kişiselleştirme konfigürasyonu.
    streams: kullanıcıya göre sıralanmış aktif yayınlar
    listings_per_group: yayınlar arası gösterilecek ilan sayısı (0-3)
    preferred_listing_categories: ilan havuzu önceliklendirme için top kategoriler
    """

    streams: list[StreamOut]
    listings_per_group: int
    preferred_listing_categories: list[str] = []
