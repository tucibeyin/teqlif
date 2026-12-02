"""
Referral (Davet) Motoru — iş mantığı katmanı.

Sorumluluklar:
  - Benzersiz referral_code üretimi
  - Davet kodu uygulaması (apply_referral)
  - teqlik ödül transferi (referrer +50, referred +50)
"""

import random

from sqlalchemy import select
from sqlalchemy import text as sql_text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BadRequestException, NotFoundException
from app.core.logger import get_logger
from app.models.referral import Referral
from app.models.teqlik_transaction import TeqlikTransaction
from app.models.user import User
from app.utils.auth import invalidate_user_session_cache
from app.utils.i18n import _get_t

logger = get_logger(__name__)

# Okunabilir alfanumerik — karışan karakterler (I, O, 0, 1) çıkarıldı
_SAFE_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_CODE_LEN = 7

REFERRER_BONUS = 150  # davet eden
REFERRED_BONUS = 150  # davet edilen


from datetime import UTC, datetime, timedelta


def generate_referral_code() -> str:
    return "".join(random.choices(_SAFE_CHARS, k=_CODE_LEN))


async def ensure_valid_referral_code(db: AsyncSession, user: User) -> dict:
    """
    Kullanıcının geçerli bir davet kodu var mı kontrol eder.
    Yoksa veya süresi dolmuşsa yeni bir tane üretir (3 gün geçerli).
    """
    now = datetime.now(UTC)
    if user.referral_code and user.referral_code_expires_at and user.referral_code_expires_at > now:
        return {"code": user.referral_code, "expires_at": user.referral_code_expires_at.isoformat()}

    for _ in range(10):
        code = generate_referral_code()
        existing = await db.scalar(select(User).where(User.referral_code == code))
        if not existing:
            # Kullanıcıya ata ve süresini 3 gün sonrası yap
            user.referral_code = code
            user.referral_code_expires_at = now + timedelta(days=3)
            db.add(user)
            await db.commit()
            await db.refresh(user)
            return {"code": user.referral_code, "expires_at": user.referral_code_expires_at.isoformat()}
    raise RuntimeError("Benzersiz referral kodu üretilemedi")


async def apply_referral(db: AsyncSession, current_user: User, referral_code: str, lang: str = "tr") -> dict:
    """
    Davet kodunu uygular:
      1. Kullanıcı daha önce kod kullanmamışsa devam et.
      2. Kodu bulan referrer'ı bul ve süresinin dolmadığından emin ol.
      3. Kullanıcı tam onaylı değilse (E-posta + Telefon) kodu pending_referred_by olarak kaydet ve bekle.
      4. Tam onaylıysa referrals tablosuna kayıt ekle, ödülleri dağıt, FCM bildirimi at.
    """
    from app.services.firebase_service import send_push

    t = _get_t(lang)
    code = referral_code.strip().upper()

    # Daha önce bu kullanıcı bir kod kullandı mı?
    already = await db.scalar(select(Referral).where(Referral.referred_id == current_user.id))
    if already:
        raise BadRequestException(code="REFERRAL_ALREADY_USED")

    # Kendi kodunu giremez
    if current_user.referral_code and current_user.referral_code.upper() == code:
        raise BadRequestException(code="REFERRAL_SELF_USE")

    # Kodu bul
    referrer = await db.scalar(select(User).where(User.referral_code == code))
    if not referrer:
        raise NotFoundException(code="REFERRAL_INVALID")

    now = datetime.now(UTC)
    if not referrer.referral_code_expires_at or referrer.referral_code_expires_at < now:
        raise BadRequestException(code="REFERRAL_EXPIRED")

    # Tam doğrulanmamışsa (e-posta + telefon): kodu pending olarak kaydet ve çık
    if not current_user.is_verified:
        current_user.pending_referred_by = code
        db.add(current_user)
        await db.commit()
        return {"ok": True, "is_pending": True, "message": t.get("apiMsgReferralSavedVerify", "")}

    # Eşzamanlı çift kullanımı önlemek için kullanıcı satırını kilitle ve tekrar kontrol et
    await db.execute(select(User).where(User.id == current_user.id).with_for_update())
    if await db.scalar(select(Referral).where(Referral.referred_id == current_user.id)):
        raise BadRequestException(code="REFERRAL_ALREADY_USED")

    # Eğer tam onaylıysa ve kodu başarıyla kullanıyorsa pending'i temizle
    if current_user.pending_referred_by == code:
        current_user.pending_referred_by = None
        db.add(current_user)

    # Kayıt ekle
    referral = Referral(
        referrer_id=referrer.id,
        referred_id=current_user.id,
        status="completed",
    )
    db.add(referral)

    # Referrer +150 teqlik (doğrulanmamışsa locked)
    referrer_verified = referrer.email_verified and referrer.phone_verified
    if referrer_verified:
        await db.execute(
            sql_text("UPDATE users SET teqlik_balance = teqlik_balance + :amt WHERE id = :uid"),
            {"amt": REFERRER_BONUS, "uid": referrer.id},
        )
    else:
        await db.execute(
            sql_text("UPDATE users SET teqlik_locked_balance = teqlik_locked_balance + :amt WHERE id = :uid"),
            {"amt": REFERRER_BONUS, "uid": referrer.id},
        )
    db.add(
        TeqlikTransaction(
            user_id=referrer.id,
            amount=REFERRER_BONUS,
            transaction_type="referral_bonus",
        )
    )

    # Referred +10 teqlik
    await db.execute(
        sql_text("UPDATE users SET teqlik_balance = teqlik_balance + :amt WHERE id = :uid"),
        {"amt": REFERRED_BONUS, "uid": current_user.id},
    )
    db.add(
        TeqlikTransaction(
            user_id=current_user.id,
            amount=REFERRED_BONUS,
            transaction_type="welcome_bonus",
        )
    )

    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise BadRequestException(code="REFERRAL_ALREADY_USED") from exc
    await db.refresh(current_user)

    # Bakiye değişikliği Redis oturum önbelleğine yansısın
    try:
        await invalidate_user_session_cache(referrer.id)
        await invalidate_user_session_cache(current_user.id)
    except Exception as _ce:
        logger.warning("[REFERRAL] Session cache invalidate failed: %s", _ce)

    logger.info(
        "[REFERRAL] referrer=%s referred=%s | referrer+%d referred+%d teqlik",
        referrer.id,
        current_user.id,
        REFERRER_BONUS,
        REFERRED_BONUS,
    )

    # Referans sahibine bildirim gönder
    if referrer.fcm_token:
        try:
            import asyncio

            t_ref = _get_t(referrer.locale or "tr")
            asyncio.create_task(
                send_push(
                    token=referrer.fcm_token,
                    title=t_ref.get("notifReferralTitle", ""),
                    body=t_ref.get("notifReferralBody", "").format(
                        username=current_user.username, bonus=REFERRER_BONUS
                    ),
                    notif_type="referral_bonus",
                )
            )
        except Exception as e:
            logger.error(f"[REFERRAL] Push notification failed for referrer {referrer.id}: {e}")

    # Davet edilene (yeni kullanıcıya) bildirim gönder
    if current_user.fcm_token:
        try:
            import asyncio

            t_cur = _get_t(current_user.locale or "tr")
            asyncio.create_task(
                send_push(
                    token=current_user.fcm_token,
                    title=t_cur.get("notifReferralTitle", ""),
                    body=t_cur.get("apiMsgReferralSuccess", "").format(
                        referrer_username=referrer.username, your_bonus=REFERRED_BONUS
                    ),
                    notif_type="welcome_bonus",
                )
            )
        except Exception as e:
            logger.error(f"[REFERRAL] Push notification failed for referred user {current_user.id}: {e}")

    return {
        "ok": True,
        "is_pending": False,
        "referrer_username": referrer.username,
        "referrer_bonus": REFERRER_BONUS,
        "your_bonus": REFERRED_BONUS,
        "new_balance": current_user.teqlik_balance,
        "message": t.get("apiMsgReferralSuccess", "").format(
            referrer_username=referrer.username, your_bonus=REFERRED_BONUS
        ),
    }
