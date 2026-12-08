"""
Teqlif Tracking Service — PG-free, port 8300.
Olayları Redis buffer'a yazar; nodeData worker her 30s flush eder.
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Header, Request
from pydantic import BaseModel, Field

from app.core.ip_utils import mask_ip
from app.database_clickhouse import (
    buffer_search_event,
    buffer_user_event,
    close_clickhouse,
    init_clickhouse,
)
from app.utils.auth import decode_token

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_clickhouse()
    yield
    await close_clickhouse()


app = FastAPI(title="teqlif-tracking", version="1.0.0", lifespan=lifespan)


# ── request models ───────────────────────────────────────────────────────────

class UserEventIn(BaseModel):
    event_type: str
    item_id: int
    item_type: str
    price_point: float | None = None
    duration_seconds: float | None = None
    subcategory: str = ""


class UserEventBatchIn(BaseModel):
    events: list[UserEventIn] = Field(..., max_length=100)


class SearchEventIn(BaseModel):
    query: str
    category: str = ""
    result_count: int = 0
    intent: str = ""
    subcategory: str = ""


# ── helpers ──────────────────────────────────────────────────────────────────

def _user_id(authorization: str | None) -> int | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    return decode_token(token)


def _client_ip(request: Request) -> str | None:
    cf = request.headers.get("CF-Connecting-IP")
    if cf:
        return mask_ip(cf)
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return mask_ip(forwarded.split(",")[0].strip())
    if request.client:
        return mask_ip(request.client.host)
    return None


# ── endpoints ────────────────────────────────────────────────────────────────

@app.get("/health")
async def health() -> dict[str, Any]:
    from app.utils.redis_client import get_redis
    redis = await get_redis()
    await redis.ping()
    return {"status": "ok"}


@app.post("/e/u", status_code=202)
async def user_event(
    body: UserEventIn,
    request: Request,
    authorization: str | None = Header(default=None),
) -> dict[str, str]:
    user_id = _user_id(authorization)
    await buffer_user_event(
        event_type=body.event_type,
        item_id=body.item_id,
        item_type=body.item_type,
        user_id=user_id,
        price_point=body.price_point,
        duration_seconds=body.duration_seconds,
        subcategory=body.subcategory,
    )
    return {"status": "queued"}


@app.post("/e/ub", status_code=202)
async def user_event_batch(
    body: UserEventBatchIn,
    request: Request,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    user_id = _user_id(authorization)
    for ev in body.events:
        await buffer_user_event(
            event_type=ev.event_type,
            item_id=ev.item_id,
            item_type=ev.item_type,
            user_id=user_id,
            price_point=ev.price_point,
            duration_seconds=ev.duration_seconds,
            subcategory=ev.subcategory,
        )
    return {"status": "queued", "count": len(body.events)}


@app.post("/e/s", status_code=202)
async def search_event(
    body: SearchEventIn,
    request: Request,
    authorization: str | None = Header(default=None),
) -> dict[str, str]:
    user_id = _user_id(authorization)
    await buffer_search_event(
        user_id=user_id,
        query=body.query,
        category=body.category,
        result_count=body.result_count,
        intent=body.intent,
        subcategory=body.subcategory,
    )
    return {"status": "queued"}
