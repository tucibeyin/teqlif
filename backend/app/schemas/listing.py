from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.schemas.base import BaseSchema


class SellerMiniOut(BaseSchema):
    id: int
    username: str
    full_name: str | None = None
    avatar_url: str | None = None
    profile_image_url: str | None = None
    profile_image_thumb_url: str | None = None
    user_type: str = "standard"
    is_verified: bool = False
    badge: str | None = None
    trust_score: float | None = None
    influence_rank: int | None = None
    is_live: bool = False
    has_story: bool = False
    active_stream_id: int | None = None


class ListingOut(BaseSchema):
    id: int
    title: str
    description: str | None = None
    price: Decimal | None = None
    category: str | None = None
    subcategory: str | None = None
    brand: str | None = None
    condition: str | None = None
    extra_fields: Any | None = None
    image_url: str | None = None
    image_urls: list[str] = Field(default_factory=list)
    thumbnail_url: str | None = None
    video_url: str | None = None
    province: str | None = None
    district: str | None = None
    location: str | None = None
    status: str
    created_at: datetime | None = None
    updated_at: datetime | None = None
    deactivated_at: datetime | None = None
    expires_at: datetime | None = None
    is_highlight: bool = False
    buy_it_now_price: Decimal | None = None
    likes_count: int = 0
    is_liked: bool = False
    is_favorited: bool = False
    impression_count: int = 0
    is_sponsored: bool = False
    campaign_id: int | None = None
    is_trending: bool = False
    user: SellerMiniOut


ListingDetailOut = ListingOut


class ListingOfferCreate(BaseModel):
    amount: float

    @field_validator("amount")
    @classmethod
    def amount_positive(cls, v: float) -> float:
        if v <= 0:
            raise ValueError("Teklif sıfırdan büyük olmalı")
        return v


class ListingOfferResponse(BaseSchema):
    id: int
    listing_id: int
    amount: Decimal
    created_at: datetime
    user_id: int
    username: str
    profile_image_url: str | None = None
