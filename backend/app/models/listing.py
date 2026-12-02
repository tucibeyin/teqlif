from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from pgvector.sqlalchemy import Vector
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Numeric, String, Text, func, text
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.enums import ListingStatus


class Listing(Base):
    __tablename__ = "listings"
    __table_args__ = (
        Index("ix_listings_search_vector", "search_vector", postgresql_using="gin"),
        Index(
            "ix_listings_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_listings_feed_organic", "category", "status", text("created_at DESC")),
        Index("ix_listings_feed_recent", "status", text("created_at DESC")),
        Index("ix_listings_user_status", "user_id", "status"),
        Index("ix_listings_subcategory", "subcategory"),
        Index("ix_listings_province", "province"),
        Index("ix_listings_extra_fields_gin", "extra_fields", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    category: Mapped[str | None] = mapped_column(String(50), nullable=True)
    subcategory: Mapped[str | None] = mapped_column(String(100), nullable=True)
    brand: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    model_name: Mapped[str | None] = mapped_column(String(150), nullable=True, index=True)
    condition: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    province: Mapped[str | None] = mapped_column(String(100), nullable=True)
    district: Mapped[str | None] = mapped_column(String(100), nullable=True)
    country_code: Mapped[str] = mapped_column(String(2), nullable=False, server_default="TR")
    location: Mapped[str | None] = mapped_column(String(100), nullable=True)
    extra_fields: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    image_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    image_urls: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    thumbnail_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    video_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    video_thumbnail_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    buy_it_now_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    last_sold_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True, index=True)
    last_start_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    status: Mapped[ListingStatus] = mapped_column(
        SQLEnum(ListingStatus, values_callable=lambda obj: [e.value for e in obj]),
        default=ListingStatus.ACTIVE,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, onupdate=func.now())
    search_vector: Mapped[Any | None] = mapped_column(TSVECTOR, nullable=True)
    embedding: Mapped[Any | None] = mapped_column(Vector(384), nullable=True)

    nsfw_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    quality_score: Mapped[float | None] = mapped_column(Float, nullable=True, index=True)
    nsfw_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_highlight: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    active_room_id: Mapped[int | None] = mapped_column(
        ForeignKey("live_streams.id", ondelete="SET NULL"), nullable=True, index=True
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Otomatik pasife alındığında set edilir; 60 gün sonra ilan silinir.
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Ücretli reaktivasyon anı — feed sıralaması bu alanı kullanır; created_at (orijinal) dokunulmaz.
    reactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    likes: Mapped[list["ListingLike"]] = relationship(  # type: ignore[name-defined]
        "ListingLike", cascade="all, delete-orphan", passive_deletes=True, lazy="raise"
    )
