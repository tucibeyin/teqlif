from datetime import datetime
from decimal import Decimal
from typing import Optional

from pydantic import BaseModel, field_validator, model_validator

from app.schemas.base import BaseSchema


class AuctionStart(BaseModel):
    item_name: str | None = None
    start_price: float  # kullanıcı girişi — float kabul edilir
    buy_it_now_price: float | None = None
    listing_id: int | None = None

    @model_validator(mode="after")
    def check_source(self):
        if self.listing_id is None and not self.item_name:
            raise ValueError("Ürün adı girilmeli veya ilan seçilmeli")
        return self

    @field_validator("item_name")
    @classmethod
    def item_name_valid(cls, v: str | None) -> str | None:
        if v is not None:
            v = v.strip()
            if len(v) < 2:
                raise ValueError("Ürün adı en az 2 karakter olmalı")
        return v

    @field_validator("start_price")
    @classmethod
    def price_valid(cls, v: float) -> float:
        if v < 0:
            raise ValueError("Başlangıç fiyatı negatif olamaz")
        return v

    @field_validator("buy_it_now_price")
    @classmethod
    def bin_price_valid(cls, v: float | None) -> float | None:
        if v is not None and v <= 0:
            raise ValueError("Hemen al fiyatı sıfırdan büyük olmalı")
        return v


class BidIn(BaseModel):
    amount: float

    @field_validator("amount")
    @classmethod
    def amount_valid(cls, v: float) -> float:
        if v <= 0:
            raise ValueError("Teklif sıfırdan büyük olmalı")
        return v


class BidOut(BaseSchema):
    bidder_username: str
    amount: Decimal
    created_at: datetime


class AuctionStateOut(BaseSchema):
    status: str
    winner_accepted: bool = False
    item_name: str | None = None
    start_price: Decimal | None = None
    buy_it_now_price: Decimal | None = None
    current_bid: Decimal | None = None
    current_bidder: str | None = None
    bid_count: int = 0
    listing_id: int | None = None
    bin_buyer_username: str | None = None


class EndAuctionIn(BaseModel):
    proof_image_url: str | None = None


class AcceptBidIn(BaseModel):
    proof_image_url: str | None = None
