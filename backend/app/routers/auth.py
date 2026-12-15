import contextlib
import hmac
import html as _html
import re
import secrets
from datetime import UTC, datetime

from fastapi import APIRouter, Cookie, Depends, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import exists, func, or_, select
from sqlalchemy import text as sa_text
from sqlalchemy import update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.exceptions import (
    BadRequestException,
    CodeAlreadySentException,
    ConflictException,
    EmailNotVerifiedException,
    ForbiddenException,
    NotFoundException,
    ServiceException,
    UnauthorizedException,
)
from app.core.logger import capture_exception, fire_and_forget, get_logger
from app.core.rate_limit import limiter
from app.database import get_db
from app.models.enums import UserStatus
from app.models.user import User
from app.schemas.commerce import CommerceItemOut, CommerceSaleOut, InitOut
from app.schemas.user import (
    DEFAULT_NOTIF_PREFS,
    ChangePasswordConfirm,
    ConsentOut,
    ConsentUpdate,
    ForgotPassword,
    NotificationPrefs,
    ResendCode,
    ResetPassword,
    TokenOut,
    UserLogin,
    UserOut,
    UserRegister,
    UserUpdate,
    VerifyEmail,
)
from app.services import storage_service as storage
from app.services.subscription.tier import TIER_STANDARD
from app.utils.auth import (
    REFRESH_COOKIE,
    REFRESH_TOKEN_TTL,
    clear_auth_cookies,
    create_access_token,
    create_refresh_token,
    get_current_user,
    get_current_user_optional,
    hash_password,
    invalidate_user_session_cache,
    set_auth_cookies,
    verify_password,
)
from app.utils.email import send_phone_verification_email, send_reset_password_email, send_verification_code
from app.utils.i18n import _msg, get_locale
from app.utils.redis_client import get_redis

logger = get_logger(__name__)
router = APIRouter(prefix="/api/auth", tags=["auth"])

VERIFY_CODE_TTL = 600  # 10 dakika
_VERIFY_CODE_MIN = 100_000  # 6 haneli kod alt sınırı
_VERIFY_CODE_RANGE = 900_000  # üretilecek kod aralığı (100000–999999)
_USERNAME_RE = re.compile(r"^[a-z0-9_]{3,50}$")
_PHONE_VERIFY_TOKEN_TTL = 1800  # 30 dakika
_SUPPORTED_LANGS = {"tr", "en", "ar", "ru", "de"}


def _get_client_ip(request: Request) -> str:
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        return forwarded_for.split(",")[0].strip()
    return request.client.host if request.client else ""


async def _send_verification_email(
    request: Request,
    email: str,
    full_name: str,
    code: str,
    *,
    raise_on_failure: bool = False,
    has_phone: bool = False,
    lang: str = "tr",
) -> None:
    """Doğrulama e-postasını ARQ kuyruğu üzerinden gönderir; başarısız olursa doğrudan gönderir.

    raise_on_failure=True ise doğrudan gönderim de başarısız olursa ServiceException fırlatır.
    """
    try:
        await request.app.state.arq_pool.enqueue_job(
            "send_verification_email_task", email, full_name, code, has_phone, lang
        )
    except Exception as e:
        logger.warning("ARQ enqueue başarısız, direkt gönderilecek [%s]: %s", email, str(e))
        try:
            await send_verification_code(email, full_name, code, has_phone=has_phone, lang=lang)
        except Exception as e2:
            logger.error("Doğrulama e-postası gönderilemedi [%s]: %s", email, str(e2), exc_info=True)
            capture_exception(e2)
            if raise_on_failure:
                raise ServiceException(
                    _msg(
                        request if "request" in locals() else None,
                        locals().get("data"),
                        "apiErrEmailFailed",
                        "E-posta gönderilemedi",
                    )
                ) from e2


async def _create_user_and_send_code(request: Request, data: UserRegister, db: AsyncSession) -> None:
    """Yeni kullanıcıyı oluşturur, doğrulama kodunu Redis'e kaydeder ve e-posta gönderir."""
    result = await db.execute(select(User).where(User.email == data.email))
    if result.scalar_one_or_none():
        raise BadRequestException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrEmailTaken",
                "Bu e-posta adresi zaten kullanılıyor",
            )
        )

    if not _USERNAME_RE.match(data.username):
        raise BadRequestException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "validUsernameChars",
                "Kullanıcı adı yalnızca a-z, 0-9 ve _ içerebilir",
            )
        )

    result = await db.execute(select(User).where(User.username == data.username))
    if result.scalar_one_or_none():
        raise BadRequestException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrUsernameTaken",
                "Bu kullanıcı adı zaten alınmış",
            )
        )

    reserved = await db.execute(
        sa_text("SELECT 1 FROM reserved_usernames WHERE username = :u LIMIT 1"), {"u": data.username}
    )
    if reserved.scalar():
        raise BadRequestException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrUsernameTaken",
                "Bu kullanıcı adı zaten alınmış",
            )
        )

    if data.phone:
        result = await db.execute(select(User).where(User.phone == data.phone))
        if result.scalar_one_or_none():
            raise ConflictException(
                _msg(
                    request if "request" in locals() else None,
                    locals().get("data"),
                    "apiErrPhoneTaken",
                    "Bu telefon numarası zaten kayıtlı",
                )
            )

    now = datetime.now(UTC)
    user = User(
        email=data.email,
        username=data.username,
        full_name=data.full_name,
        hashed_password=hash_password(data.password),
        email_verified=False,
        phone=data.phone or None,
        referral_code=None,
        pending_referred_by=data.referred_by.strip().upper() if data.referred_by else None,
        age_confirmed_at=now if data.age_confirmed else None,
        user_type=TIER_STANDARD,
        cross_border_consent_given=data.cross_border_consent,
        cross_border_consent_at=now if data.cross_border_consent else None,
        cross_border_consent_version="v1" if data.cross_border_consent else None,
        cross_border_consent_ip=_get_client_ip(request) if data.cross_border_consent else None,
        cross_border_consent_locale=data.consent_locale if data.cross_border_consent else None,
    )
    db.add(user)
    await db.commit()

    code = str(_VERIFY_CODE_MIN + secrets.randbelow(_VERIFY_CODE_RANGE))
    redis = await get_redis()
    await redis.setex(f"verify:{data.email}", VERIFY_CODE_TTL, code)
    lang = get_locale(request=request)
    await _send_verification_email(request, data.email, data.full_name, code, has_phone=bool(data.phone), lang=lang)


@router.post("/register", status_code=status.HTTP_201_CREATED)
@limiter.limit("5/minute")
async def register(request: Request, data: UserRegister, db: AsyncSession = Depends(get_db)):
    await _create_user_and_send_code(request, data, db)

    # Telegram Bildirimi (Asenkron)
    try:
        phone_line = "\n📱 Telefon: var" if data.phone else ""
        msg = f"👤 Yeni kayıt — @{data.username}{phone_line}"
        await request.app.state.arq_pool.enqueue_job("send_telegram_notification_task", msg)
    except Exception as exc:
        logger.error("[Register] Telegram bildirimi kuyruğa eklenemedi: %s", exc)

    return {
        "message": _msg(
            request if "request" in locals() else None,
            locals().get("data"),
            "apiMsgRegisterSuccess",
            "Kayıt başarılı. E-posta adresinize doğrulama kodu gönderdik.",
        )
    }


@router.post("/verify", response_model=TokenOut)
@limiter.limit("5/minute")
async def verify(request: Request, data: VerifyEmail, response: Response, db: AsyncSession = Depends(get_db)):
    redis = await get_redis()
    stored_code = await redis.get(f"verify:{data.email}")
    fail_key = f"verify_fail:{data.email}"

    if not stored_code or not hmac.compare_digest(stored_code, data.code):
        if stored_code:
            attempts = await redis.incr(fail_key)
            await redis.expire(fail_key, VERIFY_CODE_TTL)
            if attempts >= 5:
                await redis.delete(f"verify:{data.email}", fail_key)
        raise BadRequestException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrCodeInvalid",
                "Kod hatalı veya süresi dolmuş",
            )
        )
    await redis.delete(fail_key)

    result = await db.execute(select(User).where(User.email == data.email))
    user = result.scalar_one_or_none()
    if not user:
        raise NotFoundException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrUserNotFound",
                "Kullanıcı bulunamadı",
            )
        )

    user.email_verified = True
    await db.commit()
    await db.refresh(user)
    await redis.delete(f"verify:{data.email}")

    if user.pending_referred_by and user.is_verified:
        try:
            from app.services.referral_service import apply_referral

            await apply_referral(db, user, user.pending_referred_by)
        except Exception:
            pass  # Geçersiz/süresi dolmuş kod — doğrulamayı engelleme
    # E-posta + telefon zaten doğrulanmışsa locked teqlikleri ana bakiyeye taşı
    if user.is_verified and user.teqlik_locked_balance > 0:
        try:
            from app.models.teqlik_transaction import TeqlikTransaction

            locked = user.teqlik_locked_balance
            await db.execute(
                sa_text(
                    "UPDATE users "
                    "SET teqlik_balance = teqlik_balance + :locked, "
                    "    teqlik_locked_balance = 0 "
                    "WHERE id = :uid"
                ),
                {"locked": locked, "uid": user.id},
            )
            db.add(TeqlikTransaction(user_id=user.id, amount=locked, transaction_type="verification_release"))
            await db.commit()
            await db.refresh(user)
            await invalidate_user_session_cache(user.id)
        except Exception as _le:
            logger.warning("[Auth] locked balance release başarısız | user=%s | %s", user.id, _le)

    lang = get_locale(request=request)
    try:
        await request.app.state.arq_pool.enqueue_job(
            "send_welcome_email_task",
            user.email,
            user.full_name,
            bool(user.phone),
            lang,
        )
    except Exception as exc:
        logger.warning("[WELCOME] Kuyruğa alınamadı, direkt gönderiliyor | %s", exc)
        try:
            from app.utils.email import send_welcome_email

            await send_welcome_email(user.email, user.full_name, has_phone=bool(user.phone), lang=lang)
        except Exception as exc2:
            logger.error("[WELCOME] Gönderilemedi | %s", exc2)

    # Telegram Bildirimi (Asenkron)
    try:
        msg = f"✅ Kayıt tamamlandı — @{user.username} (#{user.id})"
        await request.app.state.arq_pool.enqueue_job("send_telegram_notification_task", msg)
    except Exception as exc:
        logger.error("[Verify] Telegram bildirimi kuyruğa eklenemedi: %s", exc)

    token = create_access_token(user.id, user.token_version)
    refresh = create_refresh_token()
    await redis.setex(f"refresh:{refresh}", REFRESH_TOKEN_TTL, f"{user.id}:{user.token_version}")
    set_auth_cookies(response, token, refresh)
    return TokenOut(access_token=token, refresh_token=refresh, user=UserOut.model_validate(user))


@router.post("/login", response_model=TokenOut)
@limiter.limit("5/minute")
async def login(request: Request, data: UserLogin, response: Response, db: AsyncSession = Depends(get_db)):
    stmt = select(User).where(
        or_(
            func.lower(User.email) == data.login_identifier.lower(),
            func.lower(User.username) == data.login_identifier.lower(),
        )
    )
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()

    if not user or not verify_password(data.password, user.hashed_password):
        raise UnauthorizedException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrInvalidCredentials",
                "E-posta veya şifre hatalı",
            ),
            code="INVALID_CREDENTIALS",
        )

    if user.status != UserStatus.ACTIVE:
        raise ForbiddenException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrAccountDisabled",
                "Hesabınız devre dışı",
            )
        )

    if not user.email_verified:
        raise EmailNotVerifiedException(email=user.email)

    if not user.onboarding_completed:
        from app.models.user_interest import UserInterest

        has_interests = await db.scalar(select(exists().where(UserInterest.user_id == user.id)))
        if has_interests:
            user.onboarding_completed = True
            await db.execute(sa_update(User).where(User.id == user.id).values(onboarding_completed=True))
            await db.commit()
            await invalidate_user_session_cache(user.id)

    # ForYou filtresi için son giriş zamanını güncelle
    await db.execute(sa_update(User).where(User.id == user.id).values(last_active_at=datetime.now(UTC)))
    await db.commit()

    redis = await get_redis()
    token = create_access_token(user.id, user.token_version)
    refresh = create_refresh_token()
    await redis.setex(f"refresh:{refresh}", REFRESH_TOKEN_TTL, f"{user.id}:{user.token_version}")
    set_auth_cookies(response, token, refresh)
    return TokenOut(access_token=token, refresh_token=refresh, user=UserOut.model_validate(user))


@router.post("/resend-code")
@limiter.limit("5/minute")
async def resend_code(request: Request, data: ResendCode, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(User.email == data.email))
    user = result.scalar_one_or_none()
    if not user or user.email_verified:
        raise BadRequestException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrInvalidRequest",
                "Geçersiz istek",
            )
        )

    redis = await get_redis()
    ttl = await redis.ttl(f"verify:{data.email}")
    if ttl > 0:
        raise CodeAlreadySentException(seconds_remaining=ttl)

    code = str(_VERIFY_CODE_MIN + secrets.randbelow(_VERIFY_CODE_RANGE))
    await redis.setex(f"verify:{data.email}", VERIFY_CODE_TTL, code)
    lang = data.lang if hasattr(data, "lang") and data.lang else get_locale(request=request)
    await _send_verification_email(request, data.email, user.full_name, code, raise_on_failure=True, lang=lang)
    return {
        "message": _msg(
            request if "request" in locals() else None,
            locals().get("data"),
            "apiMsgCodeResent",
            "Kod tekrar gönderildi",
        )
    }


@router.post("/forgot-password")
@limiter.limit("3/minute")
async def forgot_password(request: Request, data: ForgotPassword, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(User.email == data.email))
    user = result.scalar_one_or_none()

    # We return 200 even if user doesn't exist to prevent email enumeration
    if not user:
        return {
            "message": _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiMsgResetEmailSent",
                "Şifre sıfırlama e-postası gönderildi",
            )
        }

    redis = await get_redis()
    ttl = await redis.ttl(f"reset_pwd:{data.email}")
    if ttl > 0:
        raise CodeAlreadySentException(seconds_remaining=ttl)

    code = str(_VERIFY_CODE_MIN + secrets.randbelow(_VERIFY_CODE_RANGE))
    await redis.setex(f"reset_pwd:{data.email}", VERIFY_CODE_TTL, code)

    lang = data.lang if hasattr(data, "lang") and data.lang else get_locale(request=request)
    try:
        await send_reset_password_email(data.email, user.full_name, code, lang)
    except Exception as e:
        logger.error("Reset password email failed for %s: %s", data.email, e)
        capture_exception(e)
        raise ServiceException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrEmailFailedLater",
                "E-posta gönderilemedi, lütfen daha sonra tekrar deneyin.",
            )
        ) from e

    return {
        "message": _msg(
            request if "request" in locals() else None,
            locals().get("data"),
            "apiMsgResetEmailSent",
            "Şifre sıfırlama e-postası gönderildi",
        )
    }


@router.post("/reset-password")
@limiter.limit("5/minute")
async def reset_password(request: Request, data: ResetPassword, db: AsyncSession = Depends(get_db)):
    redis = await get_redis()
    key = f"reset_pwd:{data.email}"
    fail_key = f"reset_fail:{data.email}"
    stored_code = await redis.get(key)

    if not stored_code:
        raise BadRequestException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrCodeInvalidOrExpired",
                "Geçersiz veya süresi dolmuş kod",
            )
        )

    if stored_code != data.code:
        attempts = await redis.incr(fail_key)
        await redis.expire(fail_key, VERIFY_CODE_TTL)
        if attempts >= 5:
            await redis.delete(key, fail_key)
        raise BadRequestException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrCodeInvalidOrExpired",
                "Geçersiz veya süresi dolmuş kod",
            )
        )

    result = await db.execute(select(User).where(User.email == data.email))
    user = result.scalar_one_or_none()

    if not user:
        raise BadRequestException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrCodeInvalidOrExpired",
                "Geçersiz veya süresi dolmuş kod",
            )
        )

    user.hashed_password = hash_password(data.new_password)
    await db.execute(sa_update(User).where(User.id == user.id).values(token_version=User.token_version + 1))
    await db.commit()
    await invalidate_user_session_cache(user.id)
    await redis.delete(key, fail_key)

    return {
        "message": _msg(
            request if "request" in locals() else None,
            locals().get("data"),
            "apiMsgPasswordReset",
            "Şifreniz başarıyla sıfırlandı",
        )
    }


@router.get("/check-username")
@limiter.limit("30/minute")
async def check_username(
    request: Request,
    username: str = "",
    exclude_id: int | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User | None = Depends(get_current_user_optional),
):
    if not _USERNAME_RE.match(username):
        return {"available": False, "reason": "format"}
    if exclude_id is not None and (current_user is None or current_user.id != exclude_id):
        exclude_id = None
    q = select(User).where(User.username == username)
    if exclude_id is not None:
        q = q.where(User.id != exclude_id)
    result = await db.execute(q)
    taken = result.scalar_one_or_none() is not None
    if not taken:
        reserved = await db.execute(
            sa_text("SELECT 1 FROM reserved_usernames WHERE username = :u LIMIT 1"), {"u": username}
        )
        taken = reserved.scalar() is not None
    return {"available": not taken}


@router.get("/me", response_model=UserOut)
async def me(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if not current_user.onboarding_completed:
        from app.models.user_interest import UserInterest

        has_interests = await db.scalar(select(exists().where(UserInterest.user_id == current_user.id)))
        if has_interests:
            await db.execute(sa_update(User).where(User.id == current_user.id).values(onboarding_completed=True))
            await db.commit()
            await invalidate_user_session_cache(current_user.id)
            # DTO immutable: onboarding tamamlandıysa güncel değeri response'a yansıt
            return current_user.model_copy(update={"onboarding_completed": True})
    return current_user


@router.get("/init", response_model=InitOut)
async def init_context(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Single endpoint that returns user + wallet balance + unread counts.
    Used by the frontend to reduce page-load API calls from 4 to 1."""
    from app.models.message import DirectMessage
    from app.models.notification import Notification

    # Tek AsyncSession üzerinde asyncio.gather yasak — IllegalStateChangeError verir
    notif_count = await db.scalar(
        select(func.count()).where(
            Notification.user_id == current_user.id,
            ~Notification.is_read,
            Notification.type != "message",
        )
    )
    msg_count = await db.scalar(
        select(func.count()).where(
            DirectMessage.receiver_id == current_user.id,
            ~DirectMessage.is_read,
        )
    )

    return {
        "user": UserOut.model_validate(current_user),
        "wallet_balance": current_user.teqlik_balance,
        "notifications_unread": notif_count,
        "messages_unread": msg_count,
    }


async def _auto_accept_pending_follows(user_id: int) -> None:
    """
    Kullanıcı private→public geçişinde tüm pending follow'ları kabul eder,
    ilgili pending message thread'leri accepted'e çeker ve her çift için
    relationship_changed WS event'i yayar.
    """
    from sqlalchemy import and_, or_, select
    from sqlalchemy import update as sa_update

    from app.database import AsyncSessionLocal
    from app.models.follow import Follow
    from app.models.message_thread import MessageThread
    from app.services.relationship_service import RelationshipStateService
    from app.utils.redis_client import get_redis

    async with AsyncSessionLocal() as session:
        rows = await session.execute(
            select(Follow.follower_id).where(
                Follow.followed_id == user_id,
                Follow.status == "pending",
            )
        )
        follower_ids = [row[0] for row in rows.all()]
        if not follower_ids:
            return

        await session.execute(
            sa_update(Follow).where(Follow.followed_id == user_id, Follow.status == "pending").values(status="accepted")
        )

        pending_threads_result = await session.execute(
            select(MessageThread).where(
                or_(
                    and_(MessageThread.user_a_id == user_id, MessageThread.user_b_id.in_(follower_ids)),
                    and_(MessageThread.user_b_id == user_id, MessageThread.user_a_id.in_(follower_ids)),
                ),
                MessageThread.status == "pending",
                MessageThread.initiator_id != user_id,
            )
        )
        pending_threads = pending_threads_result.scalars().all()
        for t in pending_threads:
            t.status = "accepted"

        await session.commit()

        if pending_threads:
            redis = await get_redis()
            await redis.decrby(f"msg:unread:request:{user_id}", len(pending_threads))

        for follower_id in follower_ids:
            ua, ub = min(follower_id, user_id), max(follower_id, user_id)
            state = await RelationshipStateService.recompute_and_cache(ua, ub, session)
            RelationshipStateService.broadcast(state)


@router.patch("/me", response_model=UserOut)
async def update_me(
    data: UserUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Taze ORM nesnesi: DTO'yu session'a merge etmek yerine DB'den çek (CACHE-19).
    user = await db.get(User, current_user.id)
    if user is None:
        raise BadRequestException("Kullanıcı bulunamadı")

    going_public = data.is_private is not None and current_user.is_private is True and data.is_private is False
    if data.is_private is not None:
        user.is_private = data.is_private

    if data.full_name is not None:
        data.full_name = data.full_name.strip()
        if len(data.full_name) < 2:
            raise BadRequestException(
                _msg(
                    request if "request" in locals() else None,
                    locals().get("data"),
                    "apiErrNameShort",
                    "Ad soyad en az 2 karakter olmalı",
                )
            )
        user.full_name = data.full_name

    if data.username is not None:
        if not _USERNAME_RE.match(data.username):
            raise BadRequestException(
                _msg(
                    request if "request" in locals() else None,
                    locals().get("data"),
                    "apiErrUsernameFormat",
                    "Kullanıcı adı 3-50 karakter, sadece küçük harf/rakam/alt çizgi",
                )
            )
        result = await db.execute(select(User).where(User.username == data.username, User.id != current_user.id))
        if result.scalar_one_or_none():
            raise BadRequestException(
                _msg(
                    request if "request" in locals() else None,
                    locals().get("data"),
                    "apiErrUsernameTaken",
                    "Bu kullanıcı adı zaten alınmış",
                )
            )
        user.username = data.username

    if data.profile_image_url is not None:
        user.profile_image_url = data.profile_image_url

    if data.profile_image_thumb_url is not None:
        user.profile_image_thumb_url = data.profile_image_thumb_url

    if data.bio is not None:
        bio = data.bio.strip()
        if len(bio) > 60:
            raise BadRequestException(
                _msg(
                    request if "request" in locals() else None,
                    locals().get("data"),
                    "apiErrBioLong",
                    "Biyografi en fazla 60 karakter olabilir",
                )
            )
        user.bio = bio or None

    if data.website_url is not None:
        url = data.website_url.strip()
        if url and not url.startswith(("http://", "https://")):
            raise BadRequestException(
                _msg(
                    request if "request" in locals() else None,
                    locals().get("data"),
                    "apiErrLinkFormat",
                    "Link http:// veya https:// ile başlamalı",
                )
            )
        user.website_url = url or None

    _social_fields = ("instagram_url", "kick_url", "twitch_url", "facebook_url", "youtube_url", "tiktok_url")
    for _field in _social_fields:
        _val = getattr(data, _field, None)
        if _val is not None:
            setattr(user, _field, _val.strip() or None)

    locale_changed = False
    old_locale = current_user.locale
    if data.locale is not None:
        new_locale = data.locale.strip()
        new_updated_at = getattr(data, "locale_updated_at", None)

        # Stale request koruması: Eğer DB'deki zaman damgası gelen zaman damgasından daha yeniyse yoksay.
        should_update = True
        if current_user.locale_updated_at is not None and new_updated_at is not None and new_updated_at < current_user.locale_updated_at:
            should_update = False
            logger.info(
                "[CALL_PROCESS][LOCALE] Stale locale update ignored for user=%d | db_time=%s req_time=%s",
                current_user.id,
                current_user.locale_updated_at,
                new_updated_at,
            )

        if should_update:
            if current_user.locale != new_locale:
                locale_changed = True
            user.locale = new_locale
            user.locale_updated_at = new_updated_at or datetime.now(UTC)

    await db.commit()
    await db.refresh(user)

    if going_public:
        fire_and_forget(_auto_accept_pending_follows(user.id))

    if locale_changed:
        from app.utils.i18n import invalidate_user_i18n_caches

        await invalidate_user_i18n_caches(user.id, old_locale)
    else:
        await invalidate_user_session_cache(user.id)

    try:
        from app.core.read_cache import invalidate_user_profile_cache

        await invalidate_user_profile_cache(user.username)
    except Exception:
        pass

    return user


@router.get("/me/purchases")
async def my_purchases(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Kullanıcının açık artırmada kazandığı ürünlerin geçmişi (son 50 kayıt)."""
    from app.models.auction import Auction
    from app.models.listing import Listing as ListingModel
    from app.models.stream import LiveStream
    from app.models.user import User

    result = await db.execute(
        select(
            Auction.id,
            Auction.item_name,
            Auction.start_price,
            Auction.final_price,
            Auction.is_bought_it_now,
            Auction.bid_count,
            Auction.started_at,
            Auction.ended_at,
            Auction.listing_id,
            Auction.stream_id,
            Auction.proof_image_url,
            ListingModel.image_url,
            ListingModel.category,
            ListingModel.thumbnail_url,
            User.username.label("seller_username"),
            func.coalesce(LiveStream.host_id, ListingModel.user_id).label("seller_id"),
        )
        .join(ListingModel, ListingModel.id == Auction.listing_id, isouter=True)
        .join(LiveStream, LiveStream.id == Auction.stream_id, isouter=True)
        .join(User, User.id == LiveStream.host_id, isouter=True)
        .where(
            Auction.winner_id == current_user.id,
            Auction.status == "completed",
        )
        .order_by(Auction.ended_at.desc())
        .limit(50)
    )
    rows = result.fetchall()
    return [
        {
            "auction_id": r.id,
            "stream_id": r.stream_id,
            "item_name": r.item_name,
            "start_price": r.start_price,
            "final_price": r.final_price,
            "is_bought_it_now": r.is_bought_it_now,
            "bid_count": r.bid_count,
            "started_at": r.started_at.isoformat() if r.started_at else None,
            "ended_at": r.ended_at.isoformat() if r.ended_at else None,
            "listing_id": r.listing_id,
            "image_url": r.image_url,
            "thumbnail_url": r.thumbnail_url,
            "proof_image_url": r.proof_image_url,
            "category": r.category,
            "seller_username": r.seller_username,
            "seller_id": r.seller_id,
        }
        for r in rows
    ]


@router.get("/me/sales")
async def my_sales(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Kullanıcının (Host) sattığı ürünlerin geçmişi (son 50 kayıt)."""
    from app.models.auction import Auction
    from app.models.listing import Listing as ListingModel
    from app.models.stream import LiveStream
    from app.models.user import User

    # The seller is either the stream host or the listing user
    result = await db.execute(
        select(
            Auction.id,
            Auction.item_name,
            Auction.start_price,
            Auction.final_price,
            Auction.is_bought_it_now,
            Auction.bid_count,
            Auction.started_at,
            Auction.ended_at,
            Auction.listing_id,
            Auction.stream_id,
            Auction.proof_image_url,
            ListingModel.image_url,
            ListingModel.category,
            ListingModel.thumbnail_url,
            User.username.label("buyer_username"),
            Auction.winner_id.label("buyer_id"),
        )
        .join(ListingModel, ListingModel.id == Auction.listing_id, isouter=True)
        .join(LiveStream, LiveStream.id == Auction.stream_id, isouter=True)
        .join(User, User.id == Auction.winner_id, isouter=True)
        .where(
            # the current user is the host of the stream where it was sold
            # OR the current user is the owner of the listing
            or_(LiveStream.host_id == current_user.id, ListingModel.user_id == current_user.id),
            Auction.status == "completed",
            Auction.winner_id.is_not(None),
        )
        .order_by(Auction.ended_at.desc())
        .limit(50)
    )
    rows = result.fetchall()
    return [
        {
            "auction_id": r.id,
            "stream_id": r.stream_id,
            "item_name": r.item_name,
            "start_price": r.start_price,
            "final_price": r.final_price,
            "is_bought_it_now": r.is_bought_it_now,
            "bid_count": r.bid_count,
            "started_at": r.started_at.isoformat() if r.started_at else None,
            "ended_at": r.ended_at.isoformat() if r.ended_at else None,
            "listing_id": r.listing_id,
            "image_url": r.image_url,
            "thumbnail_url": r.thumbnail_url,
            "proof_image_url": r.proof_image_url,
            "category": r.category,
            "buyer_username": r.buyer_username,
            "buyer_id": r.buyer_id,
        }
        for r in rows
    ]


@router.get("/me/commerce/purchases", response_model=list[CommerceItemOut])
async def my_commerce_purchases(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Açık artırma + direkt satış alımlarını birleştirerek döndürür (son 50)."""
    from app.models.auction import Auction
    from app.models.direct_sale import DirectSale, DirectSaleOrder
    from app.models.listing import Listing as ListingModel
    from app.models.stream import LiveStream
    from app.models.user import User as UserModel

    # Açık artırma kazanımları
    auction_rows = (
        await db.execute(
            select(
                Auction.id,
                Auction.item_name,
                Auction.final_price,
                Auction.is_bought_it_now,
                Auction.ended_at,
                Auction.proof_image_url,
                ListingModel.image_url,
                ListingModel.thumbnail_url,
                UserModel.username.label("seller_username"),
            )
            .join(ListingModel, ListingModel.id == Auction.listing_id, isouter=True)
            .join(LiveStream, LiveStream.id == Auction.stream_id, isouter=True)
            .join(UserModel, UserModel.id == LiveStream.host_id, isouter=True)
            .where(Auction.winner_id == current_user.id, Auction.status == "completed")
            .order_by(Auction.ended_at.desc())
            .limit(50)
        )
    ).fetchall()

    # Direkt satış siparişleri
    ds_rows = (
        await db.execute(
            select(
                DirectSaleOrder.id,
                DirectSaleOrder.sale_id,
                DirectSaleOrder.quantity,
                DirectSaleOrder.unit_price,
                DirectSaleOrder.status.label("order_status"),
                DirectSaleOrder.created_at,
                DirectSale.title.label("item_name"),
                DirectSale.proof_image_url,
                DirectSale.product_image_url.label("image_url"),
                UserModel.username.label("seller_username"),
            )
            .join(DirectSale, DirectSale.id == DirectSaleOrder.sale_id)
            .join(UserModel, UserModel.id == DirectSaleOrder.seller_id)
            .where(DirectSaleOrder.buyer_id == current_user.id)
            .order_by(DirectSaleOrder.created_at.desc())
            .limit(50)
        )
    ).fetchall()

    items = []
    for r in auction_rows:
        items.append(
            {
                "type": "auction",
                "id": r.id,
                "sale_id": None,
                "item_name": r.item_name,
                "unit_price": None,
                "quantity": None,
                "final_price": float(r.final_price) if r.final_price else 0.0,
                "seller_username": r.seller_username,
                "image_url": r.thumbnail_url or r.image_url,
                "proof_image_url": r.proof_image_url,
                "order_status": "completed",
                "is_bought_it_now": r.is_bought_it_now,
                "ended_at": r.ended_at.isoformat() if r.ended_at else None,
            }
        )
    for r in ds_rows:
        total = float(r.unit_price * r.quantity) if r.unit_price else 0.0
        items.append(
            {
                "type": "direct",
                "id": r.id,
                "sale_id": r.sale_id,
                "item_name": r.item_name,
                "unit_price": float(r.unit_price) if r.unit_price else None,
                "quantity": r.quantity,
                "final_price": total,
                "seller_username": r.seller_username,
                "image_url": r.image_url,
                "proof_image_url": r.proof_image_url,
                "order_status": r.order_status,
                "is_bought_it_now": None,
                "ended_at": r.created_at.isoformat() if r.created_at else None,
            }
        )

    items.sort(key=lambda x: x["ended_at"] or "", reverse=True)
    return items[:50]


@router.get("/me/commerce/sales", response_model=list[CommerceSaleOut])
async def my_commerce_sales(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Açık artırma + direkt satış satışlarını birleştirerek döndürür (son 50)."""
    from app.models.auction import Auction
    from app.models.direct_sale import DirectSale, DirectSaleOrder
    from app.models.listing import Listing as ListingModel
    from app.models.stream import LiveStream
    from app.models.user import User as UserModel

    # Açık artırma satışları (host)
    auction_rows = (
        await db.execute(
            select(
                Auction.id,
                Auction.item_name,
                Auction.final_price,
                Auction.is_bought_it_now,
                Auction.ended_at,
                Auction.proof_image_url,
                ListingModel.image_url,
                ListingModel.thumbnail_url,
                UserModel.username.label("buyer_username"),
            )
            .join(ListingModel, ListingModel.id == Auction.listing_id, isouter=True)
            .join(LiveStream, LiveStream.id == Auction.stream_id, isouter=True)
            .join(UserModel, UserModel.id == Auction.winner_id, isouter=True)
            .where(
                or_(LiveStream.host_id == current_user.id, ListingModel.user_id == current_user.id),
                Auction.status == "completed",
                Auction.winner_id.is_not(None),
            )
            .order_by(Auction.ended_at.desc())
            .limit(50)
        )
    ).fetchall()

    # Direkt satışlar (host) — satış başına özet
    ds_rows = (
        await db.execute(
            select(
                DirectSale.id,
                DirectSale.title.label("item_name"),
                DirectSale.product_image_url.label("image_url"),
                DirectSale.ended_at,
                DirectSale.end_reason,
                DirectSale.orders_voided,
                func.coalesce(func.sum(DirectSaleOrder.unit_price * DirectSaleOrder.quantity), 0).label(
                    "total_revenue"
                ),
                func.coalesce(func.sum(DirectSaleOrder.quantity), 0).label("total_quantity_sold"),
                func.count(DirectSaleOrder.id).label("order_count"),
            )
            .join(DirectSaleOrder, DirectSaleOrder.sale_id == DirectSale.id, isouter=True)
            .where(
                DirectSale.host_id == current_user.id,
                DirectSale.status.in_(["ended", "cancelled", "sold_out"]),
            )
            .group_by(DirectSale.id)
            .order_by(DirectSale.ended_at.desc())
            .limit(50)
        )
    ).fetchall()

    items = []
    for r in auction_rows:
        items.append(
            {
                "type": "auction",
                "id": r.id,
                "item_name": r.item_name,
                "total_revenue": float(r.final_price) if r.final_price else 0.0,
                "total_quantity_sold": None,
                "order_count": None,
                "buyer_username": r.buyer_username,
                "image_url": r.thumbnail_url or r.image_url,
                "ended_at": r.ended_at.isoformat() if r.ended_at else None,
                "end_reason": None,
                "orders_voided": None,
            }
        )
    for r in ds_rows:
        items.append(
            {
                "type": "direct",
                "id": r.id,
                "item_name": r.item_name,
                "total_revenue": float(r.total_revenue) if r.total_revenue else 0.0,
                "total_quantity_sold": int(r.total_quantity_sold) if r.total_quantity_sold else 0,
                "order_count": int(r.order_count) if r.order_count else 0,
                "buyer_username": None,
                "image_url": r.image_url,
                "ended_at": r.ended_at.isoformat() if r.ended_at else None,
                "end_reason": r.end_reason,
                "orders_voided": r.orders_voided,
            }
        )

    items.sort(key=lambda x: x["ended_at"] or "", reverse=True)
    return items[:50]


@router.get("/me/auction/{auction_id}")
async def my_auction_context(
    auction_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Bir açık artırmanın detayını döndürür.
    Çağıran kullanıcı alıcıysa 'purchase' rolü, satıcıysa 'sale' rolü döner.
    Mesajlardaki teqlif://auction/{id} linklerinde kullanılır.
    """
    from app.models.auction import Auction
    from app.models.listing import Listing as ListingModel
    from app.models.stream import LiveStream
    from app.models.user import User as UserModel

    uid = current_user.id

    # Alıcı mı? (winner_id == current_user.id)
    result = await db.execute(
        select(
            Auction.id,
            Auction.item_name,
            Auction.start_price,
            Auction.final_price,
            Auction.is_bought_it_now,
            Auction.bid_count,
            Auction.started_at,
            Auction.ended_at,
            Auction.listing_id,
            Auction.stream_id,
            Auction.proof_image_url,
            ListingModel.image_url,
            ListingModel.category,
            ListingModel.thumbnail_url,
            UserModel.username.label("seller_username"),
            func.coalesce(LiveStream.host_id, ListingModel.user_id).label("seller_id"),
        )
        .join(ListingModel, ListingModel.id == Auction.listing_id, isouter=True)
        .join(LiveStream, LiveStream.id == Auction.stream_id, isouter=True)
        .join(UserModel, UserModel.id == LiveStream.host_id, isouter=True)
        .where(Auction.id == auction_id, Auction.winner_id == uid)
    )
    buyer_row = result.fetchone()
    if buyer_row:
        return {
            "role": "buyer",
            "data": {
                "auction_id": buyer_row.id,
                "stream_id": buyer_row.stream_id,
                "item_name": buyer_row.item_name,
                "start_price": buyer_row.start_price,
                "final_price": buyer_row.final_price,
                "is_bought_it_now": buyer_row.is_bought_it_now,
                "bid_count": buyer_row.bid_count,
                "started_at": buyer_row.started_at.isoformat() if buyer_row.started_at else None,
                "ended_at": buyer_row.ended_at.isoformat() if buyer_row.ended_at else None,
                "listing_id": buyer_row.listing_id,
                "image_url": buyer_row.image_url,
                "thumbnail_url": buyer_row.thumbnail_url,
                "proof_image_url": buyer_row.proof_image_url,
                "category": buyer_row.category,
                "seller_username": buyer_row.seller_username,
                "seller_id": buyer_row.seller_id,
            },
        }

    # Satıcı mı? (stream host veya listing sahibi)
    result2 = await db.execute(
        select(
            Auction.id,
            Auction.item_name,
            Auction.start_price,
            Auction.final_price,
            Auction.is_bought_it_now,
            Auction.bid_count,
            Auction.started_at,
            Auction.ended_at,
            Auction.listing_id,
            Auction.stream_id,
            Auction.proof_image_url,
            ListingModel.image_url,
            ListingModel.category,
            ListingModel.thumbnail_url,
            UserModel.username.label("buyer_username"),
            Auction.winner_id.label("buyer_id"),
        )
        .join(ListingModel, ListingModel.id == Auction.listing_id, isouter=True)
        .join(LiveStream, LiveStream.id == Auction.stream_id, isouter=True)
        .join(UserModel, UserModel.id == Auction.winner_id, isouter=True)
        .where(
            Auction.id == auction_id,
            or_(LiveStream.host_id == uid, ListingModel.user_id == uid),
        )
    )
    seller_row = result2.fetchone()
    if seller_row:
        return {
            "role": "seller",
            "data": {
                "auction_id": seller_row.id,
                "stream_id": seller_row.stream_id,
                "item_name": seller_row.item_name,
                "start_price": seller_row.start_price,
                "final_price": seller_row.final_price,
                "is_bought_it_now": seller_row.is_bought_it_now,
                "bid_count": seller_row.bid_count,
                "started_at": seller_row.started_at.isoformat() if seller_row.started_at else None,
                "ended_at": seller_row.ended_at.isoformat() if seller_row.ended_at else None,
                "listing_id": seller_row.listing_id,
                "image_url": seller_row.image_url,
                "thumbnail_url": seller_row.thumbnail_url,
                "proof_image_url": seller_row.proof_image_url,
                "category": seller_row.category,
                "buyer_username": seller_row.buyer_username,
                "buyer_id": seller_row.buyer_id,
            },
        }

    from app.core.exceptions import NotFoundException

    raise NotFoundException(
        _msg(
            request if "request" in locals() else None,
            locals().get("data"),
            "apiErrAuctionNotFound",
            "Bu açık artırma bulunamadı veya erişim izniniz yok",
        )
    )


@router.post("/refresh")
@limiter.limit("60/minute")
async def refresh_token(
    request: Request,
    response: Response,
    payload: dict | None = None,
    cookie_refresh: str | None = Cookie(default=None, alias=REFRESH_COOKIE),
    db: AsyncSession = Depends(get_db),
):
    # Cookie öncelikli (web), body fallback (mobile)
    if payload is None:
        payload = {}
    token = cookie_refresh or payload.get("refresh_token", "")
    if not token:
        raise BadRequestException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrTokenRequired",
                "refresh_token gerekli",
            )
        )

    import json as _json

    redis = await get_redis()

    # Grace period: eşzamanlı refresh isteği daha önce işlendiyse üretilen çifti döndür.
    # Mobil uygulama aynı anda birden fazla 401 alınca birden fazla refresh tetikler;
    # ilk istek token'ı tüketir, sonrakiler bu cache'ten yanıt alır (30 sn TTL).
    used_cached = await redis.get(f"refresh:used:{token}")
    if used_cached:
        cached = _json.loads(used_cached)
        set_auth_cookies(response, cached["access_token"], cached["refresh_token"])
        return {
            "access_token": cached["access_token"],
            "refresh_token": cached["refresh_token"],
            "token_type": "bearer",
        }

    # GET önce: token varlığını ve içeriğini doğrula — henüz silme.
    # Yeni tokenler Redis'e yazıldıktan SONRA eski token silinir; böylece
    # servis restart'ı GETDEL ile setex arasına girip session'ı kalıcı
    # tüketmez (crash-resilient token rotation).
    raw_data = await redis.get(f"refresh:{token}")
    if not raw_data:
        raise UnauthorizedException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrTokenInvalid",
                "Geçersiz veya süresi dolmuş refresh token",
            )
        )

    # Format: "{user_id}:{token_version}" — version ile imzalandı
    parts = raw_data.split(":", 1)
    user_id_str = parts[0]
    stored_version = int(parts[1]) if len(parts) == 2 else None

    result = await db.execute(select(User).where(User.id == int(user_id_str)))
    user = result.scalar_one_or_none()
    if not user or user.status != UserStatus.ACTIVE:
        raise UnauthorizedException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrUserNotFound",
                "Kullanıcı bulunamadı",
            )
        )

    # token_version uyuşmazlığı → token şifre sıfırlama/oturum düşürme sonrası revoke edildi
    if stored_version is not None and user.token_version != stored_version:
        logger.warning(
            "[AUTH] Token version mismatch on refresh | user=%s (token=%s db=%s)",
            user.id,
            stored_version,
            user.token_version,
        )
        raise UnauthorizedException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrTokenInvalid",
                "Oturum süresi doldu, tekrar giriş yapın",
            ),
            code="TOKEN_REVOKED",
        )

    new_access = create_access_token(user.id, user.token_version)
    new_refresh = create_refresh_token()
    # Yeni tokenler önce Redis'e yazılır; ardından eski token atomik olarak silinir.
    # Bu sıra crash-resilient: restart yeni token'ı zaten kayıtlı bırakır.
    await redis.setex(f"refresh:{new_refresh}", REFRESH_TOKEN_TTL, f"{user.id}:{user.token_version}")
    # Eşzamanlı istekler için 30 saniyelik grace period — üretilen çift cache'lenir.
    await redis.setex(
        f"refresh:used:{token}", 30, _json.dumps({"access_token": new_access, "refresh_token": new_refresh})
    )
    # Eski token şimdi silinir — yeni çift zaten Redis'te güvende.
    await redis.delete(f"refresh:{token}")
    set_auth_cookies(response, new_access, new_refresh)

    # ForYou filtresi: aktif mobil kullanıcılar da izlenir — günde 1x DB write (throttle)
    throttle_key = f"last_active:throttle:{user.id}"
    if not await redis.exists(throttle_key):
        await redis.setex(throttle_key, 86400, "1")
        await db.execute(sa_update(User).where(User.id == user.id).values(last_active_at=datetime.now(UTC)))
        await db.commit()

    return {"access_token": new_access, "refresh_token": new_refresh, "token_type": "bearer"}


@router.post("/logout")
async def logout(
    response: Response,
    payload: dict | None = None,
    cookie_refresh: str | None = Cookie(default=None, alias=REFRESH_COOKIE),
    db: AsyncSession = Depends(get_db),
    current_user: User | None = Depends(get_current_user_optional),
):
    """Refresh token'ı iptal eder, token_version'ı artırır, cookie'leri temizler.
    Web: refresh_token cookie'den okunur. Mobile: body'de {'refresh_token': '...'} gönderilir.
    Refresh token yoksa access token'ın sahibi (current_user) üzerinden de geçersiz kılar.
    """
    if payload is None:
        payload = {}
    refresh = cookie_refresh or (payload or {}).get("refresh_token", "")
    user_id: int | None = None
    if refresh:
        redis = await get_redis()
        raw_logout = await redis.getdel(f"refresh:{refresh}")
        if raw_logout:
            user_id = int(raw_logout.split(":", 1)[0])
    if user_id is None and current_user is not None:
        user_id = current_user.id
    if user_id is not None:
        await db.execute(sa_update(User).where(User.id == user_id).values(token_version=User.token_version + 1))
        await db.commit()
        await invalidate_user_session_cache(user_id)
    clear_auth_cookies(response)
    return {"message": "Çıkış yapıldı"}


@router.get("/me/consent", response_model=ConsentOut)
async def get_consent(current_user: User = Depends(get_current_user)):
    """Kullanıcının mevcut yurt dışı veri aktarım rızası durumunu döndürür."""
    return ConsentOut(
        given=current_user.cross_border_consent_given,
        at=current_user.cross_border_consent_at,
        version=current_user.cross_border_consent_version,
        revoked_at=current_user.cross_border_consent_revoked_at,
        ip=current_user.cross_border_consent_ip,
        locale=current_user.cross_border_consent_locale,
    )


@router.patch("/me/consent", response_model=ConsentOut)
async def update_consent(
    data: ConsentUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Kullanıcının yurt dışı veri aktarım rızasını günceller (verme veya geri alma)."""
    # Taze ORM nesnesi (CACHE-19); eksik invalidation SRE-146 kök nedeniydi.
    user = await db.get(User, current_user.id)
    if user is None:
        raise BadRequestException("Kullanıcı bulunamadı")
    now = datetime.now(UTC)
    if data.given:
        user.cross_border_consent_given = True
        user.cross_border_consent_at = now
        user.cross_border_consent_version = "v1"
        user.cross_border_consent_revoked_at = None
    else:
        user.cross_border_consent_given = False
        user.cross_border_consent_revoked_at = now
    await db.commit()
    await db.refresh(user)
    await invalidate_user_session_cache(user.id)
    return ConsentOut(
        given=user.cross_border_consent_given,
        at=user.cross_border_consent_at,
        version=user.cross_border_consent_version,
        revoked_at=user.cross_border_consent_revoked_at,
        ip=user.cross_border_consent_ip,
        locale=user.cross_border_consent_locale,
    )


@router.post("/change-password/send-code")
async def change_password_send_code(
    current_user: User = Depends(get_current_user),
):
    redis = await get_redis()
    ttl = await redis.ttl(f"chpwd:{current_user.id}")
    if ttl > 0:
        raise CodeAlreadySentException(seconds_remaining=ttl)

    code = str(_VERIFY_CODE_MIN + secrets.randbelow(_VERIFY_CODE_RANGE))
    await redis.setex(f"chpwd:{current_user.id}", VERIFY_CODE_TTL, code)
    try:
        await send_verification_code(current_user.email, current_user.full_name, code)
    except Exception as e:
        logger.error(
            "Şifre değişim kodu e-postası gönderilemedi [user_id=%s]: %s", current_user.id, str(e), exc_info=True
        )
        capture_exception(e)
        raise ServiceException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrEmailFailed",
                "E-posta gönderilemedi",
            )
        ) from e
    return {
        "message": _msg(
            request if "request" in locals() else None,
            locals().get("data"),
            "apiMsgVerifyEmailSent",
            "Doğrulama kodu e-posta adresinize gönderildi",
        )
    }


@router.post("/change-password/confirm")
async def change_password_confirm(
    data: ChangePasswordConfirm,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not verify_password(data.current_password, current_user.hashed_password):
        raise BadRequestException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrCurrentPasswordInvalid",
                "Mevcut şifreniz hatalı",
            )
        )
    redis = await get_redis()
    stored_code = await redis.get(f"chpwd:{current_user.id}")
    if not stored_code or stored_code != data.code:
        raise BadRequestException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrVerifyCodeInvalid",
                "Doğrulama kodu hatalı veya süresi dolmuş",
            )
        )
    # Taze ORM nesnesi (CACHE-19): hashed_password mutasyonu session-managed nesnede yapılır.
    user = await db.get(User, current_user.id)
    if user is None:
        raise BadRequestException("Kullanıcı bulunamadı")
    user.hashed_password = hash_password(data.new_password)
    await db.execute(sa_update(User).where(User.id == current_user.id).values(token_version=User.token_version + 1))
    await db.commit()
    await invalidate_user_session_cache(current_user.id)
    await redis.delete(f"chpwd:{current_user.id}")
    return {
        "message": _msg(
            request if "request" in locals() else None,
            locals().get("data"),
            "apiMsgPasswordChanged",
            "Şifreniz başarıyla değiştirildi",
        )
    }


@router.get("/notification-prefs", response_model=NotificationPrefs)
async def get_notification_prefs(current_user: User = Depends(get_current_user)):
    prefs = current_user.notification_prefs or {}
    merged = {**DEFAULT_NOTIF_PREFS, **prefs}
    return NotificationPrefs(**merged)


@router.patch("/notification-prefs", response_model=NotificationPrefs)
async def update_notification_prefs(
    data: NotificationPrefs,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.core.exceptions import ForbiddenException
    from app.services.subscription.tier import SUBSCRIPTION_TIERS

    _member_only_fields = {"block_calls_while_live", "in_app_banner_enabled"}
    if data.model_fields_set & _member_only_fields and current_user.user_type not in SUBSCRIPTION_TIERS:
        raise ForbiddenException(code="FEATURE_REQUIRES_SUBSCRIPTION")
    current_user.notification_prefs = data.model_dump()
    await db.commit()
    await db.refresh(current_user)
    await invalidate_user_session_cache(current_user.id)
    return data


class _EmailChangeRequest(BaseModel):
    new_email: str


class _EmailChangeVerify(BaseModel):
    new_email: str
    code: str


@router.post("/email-change/request", status_code=status.HTTP_202_ACCEPTED)
async def request_email_change(
    data: _EmailChangeRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Yeni e-postaya doğrulama kodu gönderir."""
    import json as _json

    from pydantic import validate_email

    # Temel format kontrolü
    try:
        validate_email(data.new_email)
    except Exception as exc:
        raise BadRequestException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrEmailInvalid",
                "Geçersiz e-posta adresi",
            )
        ) from exc

    new_email = data.new_email.lower().strip()

    if new_email == current_user.email:
        raise BadRequestException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrEmailSame",
                "Bu zaten mevcut e-posta adresiniz",
            )
        )

    existing = await db.scalar(select(User).where(User.email == new_email))
    if existing:
        raise BadRequestException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrEmailTaken",
                "Bu e-posta adresi zaten kullanılıyor",
            )
        )

    redis = await get_redis()
    ttl = await redis.ttl(f"email_change:{current_user.id}")
    if ttl > 0:
        raise CodeAlreadySentException(seconds_remaining=ttl)

    code = str(_VERIFY_CODE_MIN + secrets.randbelow(_VERIFY_CODE_RANGE))
    await redis.setex(
        f"email_change:{current_user.id}",
        VERIFY_CODE_TTL,
        _json.dumps({"new_email": new_email, "code": code}),
    )

    try:
        await send_verification_code(new_email, current_user.full_name, code)
    except Exception as exc:
        logger.error("[EMAIL_CHANGE] Kod gönderilemedi | user_id=%s | %s", current_user.id, exc)
        raise BadRequestException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrEmailRetry",
                "E-posta gönderilemedi, lütfen tekrar deneyin",
            )
        ) from exc

    return {
        "message": _msg(
            request if "request" in locals() else None,
            locals().get("data"),
            "apiMsgCodeSent",
            "Doğrulama kodu gönderildi",
        )
    }


@router.post("/email-change/verify")
async def verify_email_change(
    data: _EmailChangeVerify,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Doğrulama kodunu kontrol edip e-postayı günceller."""
    import json as _json

    redis = await get_redis()
    raw = await redis.get(f"email_change:{current_user.id}")
    if not raw:
        raise BadRequestException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrVerifyCodeNotFound",
                "Doğrulama kodu bulunamadı veya süresi doldu",
            )
        )

    stored = _json.loads(raw)
    if stored["code"] != data.code.strip():
        raise BadRequestException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrVerifyCodeWrong",
                "Doğrulama kodu hatalı",
            )
        )
    if stored["new_email"] != data.new_email.lower().strip():
        raise BadRequestException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrEmailMismatch",
                "E-posta adresi eşleşmiyor",
            )
        )

    # Çakışma son kontrolü
    existing = await db.scalar(select(User).where(User.email == stored["new_email"], User.id != current_user.id))
    if existing:
        raise BadRequestException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrEmailUsed",
                "Bu e-posta adresi başka bir hesapta kullanılıyor",
            )
        )

    current_user.email = stored["new_email"]
    await db.commit()
    await invalidate_user_session_cache(current_user.id)
    await redis.delete(f"email_change:{current_user.id}")

    logger.info("[EMAIL_CHANGE] E-posta güncellendi | user_id=%s → %s", current_user.id, stored["new_email"])
    return {
        "message": _msg(
            request if "request" in locals() else None,
            locals().get("data"),
            "apiMsgEmailUpdated",
            "E-posta adresiniz başarıyla güncellendi",
        )
    }


class _PhoneVerifyRequest(BaseModel):
    phone: str


@router.post("/phone-verify/request", status_code=status.HTTP_202_ACCEPTED)
async def request_phone_verification(
    data: _PhoneVerifyRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Telefon numarasını kaydedip doğrulama e-postası gönderir."""

    from app.security.validation import SecureInputValidator

    valid, err = SecureInputValidator.validate_phone(data.phone)
    if not valid:
        raise BadRequestException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrPhoneFormat",
                "Geçersiz telefon numarası formatı",
            )
        )

    # Başka bir kullanıcıda doğrulanmış numaraysa reddet (unverified claim'ler engellememez)
    existing = await db.scalar(
        select(User).where(
            User.phone == data.phone,
            User.id != current_user.id,
            User.phone_verified,
        )
    )
    if existing:
        raise BadRequestException(
            _msg(
                request if "request" in locals() else None,
                locals().get("data"),
                "apiErrPhoneUsed",
                "Bu telefon numarası başka bir hesapta kayıtlı",
            )
        )

    redis = await get_redis()
    ttl = await redis.ttl(f"phone_verify_req:{current_user.id}")
    if ttl > 0:
        raise CodeAlreadySentException(seconds_remaining=ttl)

    # Token üret ve Redis'e kaydet (telefon yalnızca onaylandığında DB'ye yazılır)
    token = secrets.token_urlsafe(32)
    await redis.setex(f"phone_verify_req:{current_user.id}", VERIFY_CODE_TTL, "1")
    import json as _json

    await redis.setex(
        f"phone_verify:{token}",
        _PHONE_VERIFY_TOKEN_TTL,
        _json.dumps({"user_id": current_user.id, "phone": data.phone}),
    )

    base_url = settings.site_url.rstrip("/")
    yes_url = f"{base_url}/api/auth/phone-verify/confirm?token={token}&action=yes"
    no_url = f"{base_url}/api/auth/phone-verify/confirm?token={token}&action=no"

    try:
        await send_phone_verification_email(
            email=current_user.email,
            full_name=current_user.full_name,
            phone=data.phone,
            yes_url=yes_url,
            no_url=no_url,
        )
    except Exception as exc:
        logger.error("[PHONE_VERIFY] E-posta gönderilemedi | user_id=%s | %s", current_user.id, exc)

    logger.info("[PHONE_VERIFY] Doğrulama e-postası gönderildi | user_id=%s phone=%s", current_user.id, data.phone)
    return {
        "message": _msg(
            request if "request" in locals() else None,
            locals().get("data"),
            "apiMsgVerifyEmailSent2",
            "Doğrulama e-postası gönderildi",
        )
    }


@router.get("/phone-verify/confirm")
async def confirm_phone_verification_page(
    token: str | None = None,
    action: str | None = None,
):
    """E-posta linki: onay sayfası gösterir. Gerçek işlem POST ile yapılır.
    Email prefetcher'ları GET atar ama POST atamaz — token korunmuş olur."""
    from fastapi.responses import HTMLResponse

    if not token:
        return HTMLResponse(
            _phone_verify_html(
                "Geçersiz Bağlantı",
                "Bu doğrulama bağlantısı geçersiz.",
                "#64748b",
                False,
            ),
            status_code=400,
        )
    redis = await get_redis()
    if not await redis.exists(f"phone_verify:{token}"):
        return HTMLResponse(
            _phone_verify_html(
                "Bağlantı Kullanılamaz",
                "Bu doğrulama bağlantısı daha önce kullanılmış ya da süresi dolmuş.",
                "#64748b",
                False,
            )
        )
    return HTMLResponse(_phone_verify_confirm_page(token, action or "yes"))


@router.post("/phone-verify/confirm")
async def confirm_phone_verification(
    request: Request,
    action: str,
    db: AsyncSession = Depends(get_db),
):
    """Kullanıcı onay butonuna bastığında çağrılır. Token bu noktada tüketilir.
    Token form body'den okunur (HTML'de görünmez → email tarayıcı POST atamaz)."""
    import json as _json

    from fastapi.responses import HTMLResponse

    # Token yalnızca form field'ında — query string'de yok (scanner koruması)
    form = await request.form()
    token = form.get("token")
    if not token:
        return HTMLResponse(
            _phone_verify_html(
                "Geçersiz İstek",
                "Token bulunamadı.",
                "#ef4444",
                False,
            )
        )

    redis = await get_redis()
    raw = await redis.get(f"phone_verify:{token}")

    if not raw:
        return HTMLResponse(
            _phone_verify_html(
                "Bağlantı Geçersiz",
                "Bu doğrulama bağlantısı geçersiz ya da süresi dolmuş (30 dk geçerlidir).",
                "#ef4444",
                False,
            )
        )

    data = _json.loads(raw)
    user_id = data["user_id"]
    phone = data["phone"]

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        await redis.delete(f"phone_verify:{token}")
        return HTMLResponse(
            _phone_verify_html(
                "Hata",
                "Kullanıcı bulunamadı.",
                "#ef4444",
                False,
            )
        )

    if action == "yes":
        # Race condition koruması: başka kullanıcı bu numarayı doğrulamışsa reddet
        verified_by_other = await db.scalar(
            select(User).where(
                User.phone == phone,
                User.id != user_id,
                User.phone_verified,
            )
        )
        if verified_by_other:
            await redis.delete(f"phone_verify:{token}")
            return HTMLResponse(
                _phone_verify_html(
                    "Numara Kullanımda",
                    "Bu telefon numarası başka bir hesapta doğrulanmış.",
                    "#ef4444",
                    False,
                )
            )
        # Doğrulanmamış sahipsiz talepleri temizle (unique constraint koruması)
        await db.execute(
            sa_update(User)
            .where(
                User.phone == phone,
                User.id != user_id,
                not User.phone_verified,
            )
            .values(phone=None)
        )
        user.phone = phone
        user.phone_verified = True
        await db.commit()
        await db.refresh(user)
        await invalidate_user_session_cache(user.id)
        if user.pending_referred_by and user.email_verified:
            try:
                from app.services.referral_service import apply_referral

                await apply_referral(db, user, user.pending_referred_by)
            except Exception:
                pass
        # Daha önce locked olan teqlikler (promo/airdrop/referral bonus) ana bakiyeye taşı
        if user.teqlik_locked_balance > 0:
            try:
                from app.models.teqlik_transaction import TeqlikTransaction

                locked = user.teqlik_locked_balance
                await db.execute(
                    sa_text(
                        "UPDATE users "
                        "SET teqlik_balance = teqlik_balance + :locked, "
                        "    teqlik_locked_balance = 0 "
                        "WHERE id = :uid"
                    ),
                    {"locked": locked, "uid": user.id},
                )
                db.add(TeqlikTransaction(user_id=user.id, amount=locked, transaction_type="verification_release"))
                await db.commit()
                await db.refresh(user)
                await invalidate_user_session_cache(user.id)
            except Exception as _le:
                logger.warning("[Auth] locked balance release başarısız | user=%s | %s", user.id, _le)
        await redis.delete(f"phone_verify:{token}")
        return HTMLResponse(
            _phone_verify_html(
                "Telefon Doğrulandı ✓",
                f"<strong>{phone}</strong> numarası başarıyla doğrulandı. Uygulamaya dönebilirsiniz.",
                "#0d9488",
                True,
            )
        )
    else:
        # Telefon DB'ye hiç yazılmamıştı — token sil, DB değişikliği yok
        await redis.delete(f"phone_verify:{token}")
        return HTMLResponse(
            _phone_verify_html(
                "Numara Reddedildi",
                "İstek iptal edildi. Uygulamaya dönebilirsiniz.",
                "#f59e0b",
                False,
            )
        )


def _phone_verify_confirm_page(token: str, action: str) -> str:
    """GET ile açılan onay sayfası — kullanıcı butona basana kadar hiçbir şey olmaz.
    JS auto-submit yok: link prefetcher / Mail Privacy Protection koruması."""
    action_safe = "yes" if action == "yes" else "no"
    token_safe = _html.escape(token, quote=True)
    if action == "yes":
        icon = "📱"
        heading = "Telefon Numaranızı Doğrulayın"
        desc = "Bu telefon numarasını hesabınıza eklemek istediğinizi onaylayın."
        btn_text = "Evet, Bu Numara Benim"
        btn_color = "#0d9488"
    else:
        icon = "🚫"
        heading = "Telefon Numarasını Reddet"
        desc = "Bu numarayı siz eklemediyseniz aşağıdaki butona basın; numara hesabınızdan kaldırılacak."
        btn_text = "Bu Numara Benim Değil"
        btn_color = "#ef4444"

    return f"""<!DOCTYPE html>
<html lang="tr">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>teqlif — Telefon Doğrulama</title>
  <style>
    *{{box-sizing:border-box;margin:0;padding:0;}}
    body{{background:#0f172a;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Arial,sans-serif;
         display:flex;align-items:center;justify-content:center;min-height:100vh;padding:16px;}}
    .card{{background:#1e293b;border-radius:24px;padding:40px 28px;max-width:400px;width:100%;
           text-align:center;box-shadow:0 8px 40px #00000080;}}
    .brand{{color:#06b6d4;font-weight:800;font-size:24px;letter-spacing:-0.5px;margin-bottom:24px;}}
    .icon{{font-size:48px;margin-bottom:16px;}}
    h2{{color:#f1f5f9;font-size:20px;font-weight:700;margin-bottom:12px;}}
    p{{color:#94a3b8;font-size:14px;line-height:1.6;margin-bottom:28px;}}
    .btn{{display:block;width:100%;padding:15px;background:{btn_color};color:#fff;
          border:none;border-radius:14px;font-size:16px;font-weight:700;
          cursor:pointer;text-decoration:none;}}
    .btn:hover{{opacity:0.9;}}
  </style>
</head>
<body>
  <div class="card">
    <div class="brand">teqlif</div>
    <div class="icon">{icon}</div>
    <h2>{heading}</h2>
    <p>{desc}</p>
    <form method="POST" action="/api/auth/phone-verify/confirm?action={action_safe}">
      <input type="hidden" name="token" value="{token_safe}">
      <button type="submit" class="btn">{btn_text}</button>
    </form>
  </div>
</body>
</html>"""


def _phone_verify_html(title: str, body: str, color: str, success: bool) -> str:
    icon = "✓" if success else "✕"
    btn = (
        f'<a href="teqlif://profile" style="display:inline-block;margin-top:24px;background:{color};color:#fff;text-decoration:none;padding:14px 32px;border-radius:12px;font-weight:700;font-size:15px;">Uygulamaya Dön</a>'
        if success
        else ""
    )
    return f"""<!DOCTYPE html>
<html lang="tr">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>teqlif — {title}</title>
  <style>
    *{{box-sizing:border-box;margin:0;padding:0;}}
    body{{background:#0f172a;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Arial,sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh;padding:16px;}}
    .card{{background:#1e293b;border-radius:24px;padding:40px 28px;max-width:400px;width:100%;text-align:center;box-shadow:0 8px 40px #00000080;}}
    .brand{{color:#06b6d4;font-weight:800;font-size:24px;letter-spacing:-0.5px;margin-bottom:32px;}}
    .icon{{width:80px;height:80px;border-radius:50%;background:{color}20;border:2px solid {color}60;display:flex;align-items:center;justify-content:center;margin:0 auto 24px;font-size:36px;color:{color};}}
    h2{{color:#f1f5f9;margin:0 0 14px;font-size:22px;font-weight:700;}}
    p{{color:#94a3b8;line-height:1.7;font-size:15px;}}
    .hint{{margin-top:20px;font-size:13px;color:#475569;}}
  </style>
</head>
<body>
  <div class="card">
    <div class="brand">teqlif</div>
    <div class="icon">{icon}</div>
    <h2>{title}</h2>
    <p>{body}</p>
    {btn}
    <p class="hint">Bu sayfayı kapatıp uygulamaya dönebilirsiniz.</p>
  </div>
</body>
</html>"""


@router.post("/device-tokens")
async def save_device_tokens(
    request: Request,
    payload: dict,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    FCM ve/veya VoIP token güncellemesi.
    iOS'ta PKPushRegistry delegate'i her iki token'ı da bu endpoint'e göndermelidir.
    voip_token alanı payload'da mevcutsa güncellenir; None gönderilirse silinir.
    """
    token = payload.get("token")
    voip_token_sent = "voip_token" in payload
    voip_token = payload.get("voip_token")  # None ise explicit silme isteği
    apns_sandbox = payload.get("apns_sandbox")  # bool | None — per-token APNs ortamı
    lang = get_locale(request=request)

    values: dict = {}
    if token:
        values["fcm_token"] = token
    if voip_token_sent:
        # Explicit None gönderilirse DB'den siliyoruz; dolu değer ise güncelliyoruz
        values["voip_token"] = voip_token or None
        # Token güncellenince yaşını da kaydet (None ise silme — timestamp da temizle)
        values["voip_token_updated_at"] = datetime.now(UTC) if voip_token else None
    if isinstance(apns_sandbox, bool):
        values["apns_sandbox"] = apns_sandbox

    if not token and not voip_token_sent:
        logger.warning(
            "[CALL_PROCESS][TOKEN] /device-tokens called with NO token fields | user=%d",
            current_user.id,
        )

    if values:
        voip_status = "CLEAR" if (voip_token_sent and not voip_token) else ("SET" if voip_token else "UNCHANGED")
        logger.info(
            "[CALL_PROCESS][TOKEN] /device-tokens update | user=%d fcm=%s voip=%s locale=%s fcmLen=%s voipLen=%s",
            current_user.id,
            "SET" if token else "UNCHANGED",
            voip_status,
            lang,
            len(token) if token else "-",
            len(voip_token) if voip_token else "-",
        )
        await db.execute(sa_update(User).where(User.id == current_user.id).values(**values))

        # user_devices — FCM token'ı cihaz tablosuna upsert et (çoklu cihaz desteği)
        if token:

            platform = payload.get("platform", "unknown") or "unknown"
            _sandbox = apns_sandbox if isinstance(apns_sandbox, bool) else None
            await db.execute(
                sa_text("""
                    INSERT INTO user_devices (user_id, fcm_token, platform, apns_sandbox, last_active_at)
                    VALUES (:uid, :tok, :plat, :sandbox, NOW())
                    ON CONFLICT (fcm_token)
                    DO UPDATE SET user_id = :uid, platform = :plat, apns_sandbox = :sandbox, last_active_at = NOW()
                """),
                {"uid": current_user.id, "tok": token, "plat": platform, "sandbox": _sandbox},
            )

        await db.commit()
        await invalidate_user_session_cache(current_user.id)
    return {"ok": True}


class DeleteAccountRequest(BaseModel):
    password: str


@router.delete("/delete-account")
async def delete_account(
    body: DeleteAccountRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Kullanıcı hesabını siler: kimlik bilgilerini anonimize eder, ilanları pasife alır, push token'larını temizler."""
    from app.models.listing import Listing

    if not verify_password(body.password, current_user.hashed_password):
        raise BadRequestException(code="INVALID_PASSWORD")

    if current_user.status == UserStatus.DELETED:
        raise ConflictException(code="USER_ALREADY_DELETED")

    uid = current_user.id
    old_avatar = current_user.profile_image_url
    old_thumb = current_user.profile_image_thumb_url

    # Bakiye ve çekim kilidi (K5)
    from app.models.user_wallet_earnings import UserWalletEarnings
    from app.models.withdrawal_request import WithdrawalRequest

    earnings = await db.get(UserWalletEarnings, uid)
    if earnings and (earnings.pending > 0 or earnings.available > 0):
        raise ConflictException(code="ACTIVE_BALANCE_OR_WITHDRAWAL_PENDING")

    has_open_wr = await db.scalar(
        select(
            exists().where(
                WithdrawalRequest.user_id == uid,
                WithdrawalRequest.status.in_(["pending", "approved"]),
            )
        )
    )
    if has_open_wr:
        raise ConflictException(code="ACTIVE_BALANCE_OR_WITHDRAWAL_PENDING")

    current_user.email = f"purged_{uid}@deleted.invalid"
    current_user.username = f"deleted_{uid}"
    current_user.full_name = "Deleted Account"
    current_user.phone = None
    current_user.phone_verified = False
    current_user.hashed_password = ""
    current_user.profile_image_url = None
    current_user.profile_image_thumb_url = None
    current_user.bio = None
    current_user.website_url = None
    current_user.instagram_url = None
    current_user.kick_url = None
    current_user.twitch_url = None
    current_user.facebook_url = None
    current_user.youtube_url = None
    current_user.tiktok_url = None
    current_user.fcm_token = None
    current_user.voip_token = None
    # user_devices: CASCADE yok (status=DELETED, satır kalıyor) — açık sil
    from sqlalchemy import delete as sa_delete

    from app.models.user_device import UserDevice

    await db.execute(sa_delete(UserDevice).where(UserDevice.user_id == uid))
    current_user.preference_embedding = None
    current_user.max_budget = None
    current_user.user_type = TIER_STANDARD
    current_user.plan_type = None
    current_user.referral_code = None
    current_user.pending_referred_by = None
    current_user.status = UserStatus.DELETED
    current_user.token_version = (current_user.token_version or 0) + 1

    await db.execute(
        sa_update(Listing).where(Listing.user_id == uid, Listing.status == "active").values(status="passive")
    )
    await db.commit()

    with contextlib.suppress(Exception):
        await invalidate_user_session_cache(uid)

    try:
        if old_avatar:
            await storage.delete_object(storage.url_to_key(old_avatar))
        if old_thumb:
            await storage.delete_object(storage.url_to_key(old_thumb))
    except Exception:
        pass

    try:
        redis = await get_redis()
        await redis.delete(
            f"interests:{uid}",
            f"feed:{uid}:0",
            f"shadowban:{uid}",
            f"condition_pref:{uid}",
            f"seller:badge:{uid}",
        )
    except Exception:
        pass

    return Response(status_code=204)


@router.post("/fcm-token", deprecated=True)
async def save_fcm_token(
    request: Request,
    payload: dict,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Deprecated: /api/auth/device-tokens kullanın."""
    return await save_device_tokens(request=request, payload=payload, current_user=current_user, db=db)
