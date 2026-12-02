from sqlalchemy import Boolean, Integer, String
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.enums import CategoryStatus


class Category(Base):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(50), unique=True, nullable=False, index=True)
    label: Mapped[str] = mapped_column(String(100), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[CategoryStatus] = mapped_column(
        SQLEnum(CategoryStatus, values_callable=lambda obj: [e.value for e in obj]),
        default=CategoryStatus.ACTIVE,
        index=True,
    )
    is_listable: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
