from datetime import UTC, datetime, timezone

from sqlalchemy import Column, DateTime, String

from app.database import Base


class AppConfig(Base):
    __tablename__ = "app_configs"

    # key is something like 'ios_min_version', 'ios_latest_version', 'android_min_version', 'android_latest_version'
    key = Column(String, primary_key=True, index=True)
    value = Column(String, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC))
