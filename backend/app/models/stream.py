from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.enums import StreamStatus


class LiveStream(Base):
    __tablename__ = "live_streams"
    __table_args__ = (
        Index("ix_live_streams_is_live_started_at", "is_live", "started_at"),
        Index("ix_live_streams_host_id_started_at", "host_id", "started_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    room_name: Mapped[str] = mapped_column(String(120), unique=True, index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(60), nullable=False, default="other")
    subcategory: Mapped[str | None] = mapped_column(String(100), nullable=True)
    host_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    is_live: Mapped[bool] = mapped_column(Boolean, default=True)
    viewer_count: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    thumbnail_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    peak_viewer_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(
        String(10), default=StreamStatus.PENDING, nullable=False, server_default="pending"
    )
    total_likes: Mapped[int] = mapped_column(Integer, default=0, nullable=False, server_default="0")
    livekit_url: Mapped[str | None] = mapped_column(
        String(300), nullable=True
    )  # Yayının açıldığı Edge node adresi (Orkestratör tarafından atanmış)
    source_node_id: Mapped[str | None] = mapped_column(
        String(50), nullable=True
    )  # Edge node kimliği (V1.7 failover takibi)

    host: Mapped["User"] = relationship("User", lazy="selectin")
    likes: Mapped[list["StreamLike"]] = relationship(  # type: ignore[name-defined]
        "StreamLike", cascade="all, delete-orphan", passive_deletes=True, lazy="raise"
    )


class LiveStreamViewer(Base):
    __tablename__ = "live_stream_viewers"

    stream_id: Mapped[int] = mapped_column(ForeignKey("live_streams.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    left_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
