import secrets

from fastapi import APIRouter, Body, Depends, Request
from google.auth.transport import requests
from google.oauth2 import id_token
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.exceptions import ForbiddenException, NotFoundException, UnauthorizedException
from app.core.logger import get_logger
from app.core.rate_limit import limiter
from app.database import get_db
from app.models.user import User
from app.utils.auth import create_access_token
from app.utils.redis_client import get_redis

logger = get_logger(__name__)
router = APIRouter(prefix="/api/admin-auth", tags=["admin-auth"])

_STEP1_TTL = 120  # Google onay bileti 2 dakika geçerli


@router.post("/verify-google")
@limiter.limit("5/minute")
async def verify_google(request: Request, token: str = Body(..., embed=True), db: AsyncSession = Depends(get_db)):
    try:
        idinfo = id_token.verify_oauth2_token(
            token,
            requests.Request(),
            settings.google_client_id,
        )
    except ValueError:
        raise UnauthorizedException("Geçersiz Google Token.") from None

    if idinfo["email"] != settings.admin_email:
        raise ForbiddenException("Bu alan sadece sistem yöneticisine özeldir.")

    result = await db.execute(select(User).where(User.email == settings.admin_email))
    admin = result.scalar_one_or_none()
    if not admin or not admin.is_admin:
        raise ForbiddenException("Bu alan sadece sistem yöneticisine özeldir.")

    ticket = secrets.token_urlsafe(32)
    try:
        redis = await get_redis()
        await redis.set(f"admin_step1:{ticket}", "1", ex=_STEP1_TTL)
    except Exception as exc:
        logger.error("[ADMIN AUTH] Redis step1 ticket yazılamadı: %s", exc)
        raise UnauthorizedException("Geçici sistem hatası.") from exc

    return {"status": "google_ok", "email": idinfo["email"], "ticket": ticket}


from app.security.auth import AdminSecurity


@router.post("/verify-password")
@limiter.limit("3/minute")
async def verify_password(
    request: Request,
    password: str = Body(..., embed=True),
    ticket: str = Body(..., embed=True),
    db: AsyncSession = Depends(get_db),
):
    try:
        redis = await get_redis()
        ticket_key = f"admin_step1:{ticket}"
        valid = await redis.get(ticket_key)
        if not valid:
            raise UnauthorizedException("Google doğrulaması gerekli.")
        await redis.delete(ticket_key)
    except UnauthorizedException:
        raise
    except Exception as exc:
        logger.error("[ADMIN AUTH] Redis ticket doğrulaması başarısız: %s", exc)
        raise UnauthorizedException("Geçici sistem hatası.") from exc

    admin_security = AdminSecurity()
    is_valid = admin_security.verify_admin_password(password)

    if not is_valid:
        raise UnauthorizedException("Yönetici şifresi hatalı.")

    result = await db.execute(select(User).where(User.email == settings.admin_email))
    user = result.scalar_one_or_none()
    if not user:
        raise NotFoundException("Admin kullanıcısı veritabanında bulunamadı.")

    access_token = create_access_token(user_id=user.id, token_version=user.token_version)
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "message": "Backoffice erişimi onaylandı",
    }
