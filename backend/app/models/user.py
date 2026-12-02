from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from pgvector.sqlalchemy import Vector
from sqlalchemy import JSON, Boolean, DateTime, Float, Integer, Numeric, String, func
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.enums import UserStatus


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    username: Mapped[str] = mapped_column(String(50), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(100), nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[UserStatus] = mapped_column(
        SQLEnum(UserStatus, values_callable=lambda obj: [e.value for e in obj]), default=UserStatus.ACTIVE, index=True
    )
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    fcm_token: Mapped[str | None] = mapped_column(String(500), nullable=True)
    voip_token: Mapped[str | None] = mapped_column(String(500), nullable=True)
    voip_token_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    apns_sandbox: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    profile_image_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    profile_image_thumb_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    notification_prefs: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    phone: Mapped[str | None] = mapped_column(String(20), unique=True, nullable=True)
    phone_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, server_default="false")

    @property
    def is_verified(self) -> bool:
        """Tam doğrulama: hem e-posta hem telefon doğrulandıysa True."""
        return self.email_verified and self.phone_verified

    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_shadowbanned: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    preference_embedding: Mapped[Any | None] = mapped_column(Vector(384), nullable=True)
    # 90. yüzdelik fiyat tavanı — ClickHouse'daki son 7 gün etkileşim verisinden hesaplanır
    max_budget: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    user_type: Mapped[str] = mapped_column(String(20), nullable=False, default="standard", server_default="'standard'")
    plan_type: Mapped[str | None] = mapped_column(String(20), nullable=True, default=None)
    premium_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    teqlik_balance: Mapped[int] = mapped_column(Integer, default=200, nullable=False, server_default="200")
    teqlik_locked_balance: Mapped[int] = mapped_column(Integer, default=0, nullable=False, server_default="0")
    bio: Mapped[str | None] = mapped_column(String(150), nullable=True)
    follower_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False, server_default="0")
    website_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    instagram_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    kick_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    twitch_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    facebook_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    youtube_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    tiktok_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    onboarding_completed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, server_default="false")
    referral_code: Mapped[str | None] = mapped_column(String(12), unique=True, index=True, nullable=True)
    referral_code_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pending_referred_by: Mapped[str | None] = mapped_column(String(12), nullable=True, default=None)
    locale: Mapped[str] = mapped_column(String(10), default="tr", nullable=False, server_default="tr")
    locale_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_private: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, server_default="false")
    age_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    cross_border_consent_given: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, server_default="false"
    )
    cross_border_consent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )
    cross_border_consent_version: Mapped[str | None] = mapped_column(String(10), nullable=True, default=None)
    cross_border_consent_revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )
    cross_border_consent_ip: Mapped[str | None] = mapped_column(String(45), nullable=True, default=None)
    cross_border_consent_locale: Mapped[str | None] = mapped_column(String(5), nullable=True, default=None)
    token_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False, server_default="0")
    sub_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sub_grace_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_active_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    store_subscription_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    store_subscription_platform: Mapped[str | None] = mapped_column(String(20), nullable=True)
    pending_refund: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, server_default="false")
    # Subscription V1.1
    auto_renew_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, server_default="true")
    pending_tier: Mapped[str | None] = mapped_column(String(20), nullable=True)
    last_tier: Mapped[str | None] = mapped_column(String(20), nullable=True)
    monthly_stream_minutes_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False, server_default="0")
    monthly_stream_reset_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Teqlik ile satın alınan bonus yayın dakikaları — aylık reset'e dahil değil.
    stream_minutes_bonus: Mapped[int] = mapped_column(Integer, default=0, nullable=False, server_default="0")
