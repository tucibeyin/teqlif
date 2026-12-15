import re
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field, computed_field, field_validator, model_validator

from app.models.enums import UserStatus


class UserRegister(BaseModel):
    email: EmailStr
    username: str
    full_name: str
    password: str
    phone: str | None = None
    referred_by: str | None = None  # davet kodu (isteğe bağlı)
    lang: str = "tr"
    age_confirmed: bool = False
    cross_border_consent: bool = False
    consent_locale: str | None = None

    @field_validator("username")
    @classmethod
    def username_valid(cls, v: str) -> str:
        if not re.match(r"^[a-z0-9_]{3,50}$", v):
            raise ValueError("USERNAME_INVALID")
        return v

    @field_validator("password")
    @classmethod
    def password_strong(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Şifre en az 8 karakter olmalı")
        return v

    @field_validator("full_name")
    @classmethod
    def full_name_valid(cls, v: str) -> str:
        if len(v.strip()) < 2:
            raise ValueError("Ad soyad en az 2 karakter olmalı")
        return v.strip()


class UserLogin(BaseModel):
    login_identifier: str
    password: str

    @model_validator(mode="before")
    @classmethod
    def _accept_legacy_username(cls, data: dict) -> dict:
        # Accept 'username' or 'email' as aliases for 'login_identifier'.
        # External tools (Postman, Python scripts, monitoring) may use the old
        # field name; silently map them so they get a 200 instead of a 422.
        if isinstance(data, dict) and "login_identifier" not in data:
            for alias in ("username", "email"):
                if alias in data:
                    data = {**data, "login_identifier": data[alias]}
                    break
        return data


class UserMiniOut(BaseModel):
    """Paylaşılan kullanıcı özeti — StoryAuthorOut/BlockedUserOut/StreamHostOut base'i."""

    id: int
    username: str
    full_name: str
    profile_image_url: str | None = None
    profile_image_thumb_url: str | None = None
    is_verified: bool = False
    user_type: str = "standard"
    # Avatar durum alanları — endpoint katmanında populate edilir
    has_story: bool = False
    is_live: bool = False
    active_stream_id: int | None = None

    model_config = {"from_attributes": True}


class UserOut(BaseModel):
    id: int
    email: str
    username: str
    full_name: str
    status: UserStatus
    is_verified: bool
    locale: str | None = None
    locale_updated_at: datetime | None = None
    is_private: bool = False
    phone: str | None = None
    phone_verified: bool = False
    profile_image_url: str | None = None
    profile_image_thumb_url: str | None = None
    created_at: datetime
    user_type: str = "standard"
    wallet_balance: int = Field(default=0, validation_alias="teqlik_balance")
    plan_type: str | None = None
    bio: str | None = None
    website_url: str | None = None
    instagram_url: str | None = None
    kick_url: str | None = None
    twitch_url: str | None = None
    facebook_url: str | None = None
    youtube_url: str | None = None
    tiktok_url: str | None = None
    onboarding_completed: bool = False

    model_config = {"from_attributes": True}


class UserUpdate(BaseModel):
    full_name: str | None = None
    username: str | None = None
    locale: str | None = None
    locale_updated_at: datetime | None = None
    profile_image_url: str | None = None
    profile_image_thumb_url: str | None = None
    bio: str | None = None
    website_url: str | None = None
    instagram_url: str | None = None
    kick_url: str | None = None
    twitch_url: str | None = None
    facebook_url: str | None = None
    youtube_url: str | None = None
    tiktok_url: str | None = None
    is_private: bool | None = None


class TokenOut(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: UserOut


class VerifyEmail(BaseModel):
    email: EmailStr
    code: str


class ConsentOut(BaseModel):
    given: bool
    at: datetime | None = None
    version: str | None = None
    revoked_at: datetime | None = None
    ip: str | None = None
    locale: str | None = None


class ConsentUpdate(BaseModel):
    given: bool


class ResendCode(BaseModel):
    email: EmailStr
    lang: str = "tr"


DEFAULT_NOTIF_PREFS = {
    "messages": True,
    "follows": True,
    "story_likes": True,
    "auction_won": True,
    "stream_started": True,
    "new_listing": True,
    "new_bid": True,
    "outbid": True,
    "smart_alert": True,
    "search_alert": True,
    "ratings": True,
    "gift_received": True,
    "bid_threshold_tl": 0,
    "quiet_hours_enabled": False,
    "quiet_from": "22:00",
    "quiet_to": "08:00",
    "receive_blast_notifications": True,
    "analytics_opt_out": False,
    "block_calls_while_live": True,
    "in_app_banner_enabled": True,
}


class NotificationPrefs(BaseModel):
    messages: bool = True
    follows: bool = True
    story_likes: bool = True
    auction_won: bool = True
    stream_started: bool = True
    new_listing: bool = True
    new_bid: bool = True
    outbid: bool = True
    smart_alert: bool = True
    search_alert: bool = True
    ratings: bool = True
    gift_received: bool = True
    bid_threshold_tl: int = Field(default=0, ge=0, le=50000)
    quiet_hours_enabled: bool = False
    quiet_from: str = "22:00"
    quiet_to: str = "08:00"
    receive_blast_notifications: bool = True
    analytics_opt_out: bool = False
    block_calls_while_live: bool = True
    in_app_banner_enabled: bool = True


class ChangePasswordConfirm(BaseModel):
    current_password: str
    new_password: str
    code: str

    @field_validator("new_password")
    @classmethod
    def password_strong(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Şifre en az 8 karakter olmalı")
        return v


class ForgotPassword(BaseModel):
    email: EmailStr
    lang: str = "tr"


class ResetPassword(BaseModel):
    email: EmailStr
    code: str
    new_password: str

    @field_validator("new_password")
    @classmethod
    def password_strong(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Şifre en az 8 karakter olmalı")
        return v


class CurrentUserDTO(BaseModel):
    """
    Kimlik doğrulama session'ı için hafif Value Object (CACHE-19).

    Redis'ten deserialize edilen kullanıcı verisi SQLAlchemy session'ına
    dahil edilmez; ``db.merge(load=False)`` kaldırıldı.  Bu sayede:
      • Identity map kirliliği (stale snapshot döndürme) ortadan kalkar.
      • DetachedInstanceError riski yoktur — ORM nesnesi değildir.
      • Pydantic v2 datetime/Decimal/Enum dönüşümlerini otomatik yapar;
        manuel kolon tarama (_get_datetime_col_names vb.) gereksizdir.

    Mutasyon gerektiren endpoint'ler taze ORM nesnesi çeker:
        user = await db.get(User, current_user.id)
    """

    model_config = ConfigDict(arbitrary_types_allowed=True, from_attributes=True)

    id: int
    email: str
    username: str
    full_name: str
    hashed_password: str
    status: UserStatus
    email_verified: bool
    fcm_token: str | None = None
    voip_token: str | None = None
    voip_token_updated_at: datetime | None = None
    apns_sandbox: bool | None = None
    profile_image_url: str | None = None
    profile_image_thumb_url: str | None = None
    notification_prefs: Any | None = None
    phone: str | None = None
    phone_verified: bool = False
    is_admin: bool = False
    is_shadowbanned: bool = False
    created_at: datetime
    max_budget: Decimal | None = None
    user_type: str = "standard"
    plan_type: str | None = None
    premium_since: datetime | None = None
    teqlik_balance: int = 500
    bio: str | None = None
    follower_count: int = 0
    website_url: str | None = None
    instagram_url: str | None = None
    kick_url: str | None = None
    twitch_url: str | None = None
    facebook_url: str | None = None
    youtube_url: str | None = None
    tiktok_url: str | None = None
    onboarding_completed: bool = False
    referral_code: str | None = None
    referral_code_expires_at: datetime | None = None
    pending_referred_by: str | None = None
    locale: str = "tr"
    locale_updated_at: datetime | None = None
    is_private: bool = False
    age_confirmed_at: datetime | None = None
    cross_border_consent_given: bool = False
    cross_border_consent_at: datetime | None = None
    cross_border_consent_version: str | None = None
    cross_border_consent_revoked_at: datetime | None = None
    cross_border_consent_ip: str | None = None
    cross_border_consent_locale: str | None = None
    token_version: int = 0
    sub_expires_at: datetime | None = None
    sub_grace_until: datetime | None = None
    last_active_at: datetime | None = None
    store_subscription_id: str | None = None
    store_subscription_platform: str | None = None
    auto_renew_enabled: bool = True
    pending_tier: str | None = None
    last_tier: str | None = None
    monthly_stream_minutes_used: int = 0
    monthly_stream_reset_at: datetime | None = None
    stream_minutes_bonus: int = 0

    @computed_field
    @property
    def is_verified(self) -> bool:
        return self.email_verified and self.phone_verified
