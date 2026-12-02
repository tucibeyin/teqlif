from decimal import Decimal
from typing import Optional

from app.schemas.base import BaseSchema
from app.schemas.user import UserOut


class InitOut(BaseSchema):
    user: UserOut
    wallet_balance: Decimal | None = None
    notifications_unread: int
    messages_unread: int


class CommerceItemOut(BaseSchema):
    type: str
    id: int
    sale_id: int | None = None
    item_name: str | None = None
    unit_price: float | None = None
    quantity: int | None = None
    final_price: float
    seller_username: str | None = None
    image_url: str | None = None
    proof_image_url: str | None = None
    order_status: str
    is_bought_it_now: bool | None = None
    ended_at: str | None = None


class CommerceSaleOut(BaseSchema):
    type: str
    id: int
    item_name: str | None = None
    total_revenue: float
    total_quantity_sold: int | None = None
    order_count: int | None = None
    buyer_username: str | None = None
    image_url: str | None = None
    ended_at: str | None = None
    end_reason: str | None = None
    orders_voided: bool | None = None
