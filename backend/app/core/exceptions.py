"""
Projeye özel Custom Exception sınıfları.

FastAPI'nin HTTPException'ını genişleterek tüm hataların
standart bir JSON formatında (`{"success": false, "error": {...}}`)
dönmesini sağlar. Global exception handler'lar main.py'de bu
sınıfları yakalar.

Kullanım:
    from app.core.exceptions import NotFoundException, DatabaseException

    # 404
    raise NotFoundException()

    # 500 (DB hatası yakalandıktan sonra)
    raise DatabaseException()

    # Forbidden örneği
    raise ForbiddenException(code="LISTING_UPDATE_FORBIDDEN")
"""

from fastapi import HTTPException


class AppException(HTTPException):
    """
    Projeye özel temel istisna sınıfı.
    Global handler bu sınıfı yakalayıp standart hata formatını döner.
    Doğrudan kullanmak yerine alt sınıfları tercih edin.
    """

    def __init__(self, status_code: int, message: str | None = None, code: str | None = None):
        super().__init__(status_code=status_code, detail=message or "")
        self.message = message
        self.error_code = code or f"ERR_{status_code}"


class NotFoundException(AppException):
    """404 — İstenen kayıt bulunamadı."""

    def __init__(self, message: str | None = None, code: str = "NOT_FOUND"):
        super().__init__(status_code=404, message=message, code=code)


class ForbiddenException(AppException):
    """403 — Yetki hatası."""

    def __init__(self, message: str | None = None, code: str = "FORBIDDEN"):
        super().__init__(status_code=403, message=message, code=code)


class EmailNotVerifiedException(AppException):
    """403 — E-posta adresi henüz doğrulanmamış."""

    def __init__(self, message: str | None = None, email: str | None = None):
        super().__init__(status_code=403, message=message, code="EMAIL_NOT_VERIFIED")
        self.email = email


class UnauthorizedException(AppException):
    """401 — Kimlik doğrulama hatası (yanlış şifre, geçersiz token vb.)."""

    def __init__(self, message: str | None = None, code: str = "UNAUTHORIZED"):
        super().__init__(status_code=401, message=message, code=code)


class BadRequestException(AppException):
    """400 — Geçersiz istek / iş kuralı ihlali."""

    def __init__(self, message: str | None = None, code: str = "BAD_REQUEST"):
        super().__init__(status_code=400, message=message, code=code)


class ContentPolicyException(AppException):
    """400 — İçerik politikası ihlali (profanity, NSFW vb.)."""

    def __init__(self, message: str | None = None):
        super().__init__(status_code=400, message=message, code="CONTENT_POLICY_VIOLATION")


class ConflictException(AppException):
    """409 — Çakışma (zaten mevcut kayıt vb.)."""

    def __init__(self, message: str | None = None, code: str = "CONFLICT"):
        super().__init__(status_code=409, message=message, code=code)


class DatabaseException(AppException):
    """
    500 — Veritabanı seviyesinde beklenmeyen hata.
    Bu sınıfı raise etmeden önce:
      - db.rollback() çağrısı yapın
      - logger.error(..., exc_info=True) ile orijinal hatayı loglandırın
      - capture_exception(orijinal_hata) ile Sentry'e gönderin
    """

    def __init__(self, message: str | None = None, code: str = "DB_ERROR"):
        super().__init__(status_code=500, message=message, code=code)


class ServiceException(AppException):
    """
    500 — Dış servis (LiveKit, Firebase, Brevo vb.) hatası.
    DatabaseException ile aynı kurallar geçerli.
    """

    def __init__(self, message: str | None = None, code: str = "SERVICE_ERROR"):
        super().__init__(status_code=500, message=message, code=code)


class TooManyRequestsException(AppException):
    """
    429 — Hız sınırı aşıldı (kullanıcı bazlı aksiyon rate limit).
    retry_after: İstemcinin kaç saniye beklemesi gerektiği.
    """

    def __init__(self, message: str | None = None, retry_after: int = 60, code: str = "RATE_LIMIT_EXCEEDED"):
        super().__init__(status_code=429, message=message, code=code)
        self.retry_after = retry_after


class CooldownException(AppException):
    """429 — Belirli bir aksiyon için bekleme süresi dolmadı (blast, mesaj vb.).
    I18nService seconds_remaining'i okuyarak dile özel süre mesajı üretir.
    """

    def __init__(self, seconds_remaining: int):
        super().__init__(status_code=429, message=None, code="COOLDOWN")
        self.seconds_remaining = seconds_remaining
        self.retry_after = seconds_remaining


class CodeAlreadySentException(AppException):
    """429 — Doğrulama kodu zaten gönderildi, TTL dolmadı."""

    def __init__(self, seconds_remaining: int):
        super().__init__(status_code=429, message=None, code="CODE_ALREADY_SENT")
        self.seconds_remaining = seconds_remaining
        self.retry_after = seconds_remaining


class ListingNotActiveException(AppException):
    """409 — İlan aktif değil, işlem yapılamaz."""

    def __init__(self, message: str | None = None):
        super().__init__(status_code=409, message=message, code="LISTING_NOT_ACTIVE")


class InsufficientFundsException(AppException):
    """402 — Yetersiz teqlik bakiyesi.
    Hint metni I18nService üzerinden INSUFFICIENT_FUNDS_hint kodu ile gelir.
    """

    def __init__(self, message: str | None = None, code: str = "INSUFFICIENT_FUNDS"):
        super().__init__(status_code=402, message=message, code=code)


# ── Direct Sale ────────────────────────────────────────────────────────────────


class DirectSaleNotFoundException(AppException):
    """404 — Direkt satış bulunamadı."""

    def __init__(self, message: str | None = None):
        super().__init__(status_code=404, message=message, code="DIRECT_SALE_NOT_FOUND")


class DirectSaleNotActiveException(AppException):
    """409 — Satış aktif değil, işlem yapılamaz (paused/ended/cancelled)."""

    def __init__(self, message: str | None = None):
        super().__init__(status_code=409, message=message, code="DIRECT_SALE_NOT_ACTIVE")


class DirectSaleSoldOutException(AppException):
    """409 — Stok tükendi."""

    def __init__(self, message: str | None = None):
        super().__init__(status_code=409, message=message, code="DIRECT_SALE_SOLD_OUT")


class DirectSaleInsufficientStockException(AppException):
    """409 — İstenen miktar kalan stoktan fazla."""

    def __init__(self, message: str | None = None):
        super().__init__(status_code=409, message=message, code="DIRECT_SALE_INSUFFICIENT_STOCK")


class DirectSaleAlreadyActiveException(AppException):
    """409 — Bu stream'de zaten aktif/paused bir satış var."""

    def __init__(self, message: str | None = None):
        super().__init__(status_code=409, message=message, code="DIRECT_SALE_ALREADY_ACTIVE")


class DirectSaleSelfPurchaseException(AppException):
    """403 — Satıcı kendi başlattığı satışı satın alamaz."""

    def __init__(self, message: str | None = None):
        super().__init__(status_code=403, message=message, code="SELLER_CANNOT_PURCHASE_OWN_SALE")


# ── AI Servisi ─────────────────────────────────────────────────────────────────


class AIServiceBusyException(AppException):
    """503 — Tüm AI modelleri kota dolduğundan veya erişilemez olduğundan yanıt üretilemedi."""

    def __init__(self, message: str | None = None):
        super().__init__(status_code=503, message=message, code="AI_SERVICE_BUSY")


# ── Stream altyapısı ───────────────────────────────────────────────────────────


class NodeUnavailableException(AppException):
    """503 — Yayının bağlı olduğu LiveKit node sağlıksız; istemci failover başlatmalı."""

    def __init__(self, message: str | None = None):
        super().__init__(status_code=503, message=message, code="NODE_UNAVAILABLE")
