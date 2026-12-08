"""
app/utils/i18n.py
─────────────────
Merkezi çeviri (ARB) yardımcısı.

_get_t(lang) fonksiyonu ilgili dile ait app_<lang>.arb dosyasını
okur ve bir dict olarak döner.  Dosyanın mtime'ı her çağrıda
kontrol edilir; değişmişse cache otomatik yenilenir — sunucu
restart gerektirmez.
"""

import json
import logging
import time

logger = logging.getLogger(__name__)

_MEMORY_CACHE: dict[str, dict[str, str]] = {}
_CACHE_TIME: dict[str, float] = {}
_CACHE_TTL = 300.0  # 5 dakika TTL
_SUPPORTED = {"tr", "en", "ar", "ru", "de"}

_STATIC_SYNC_ENGINE = None


def _get_static_sync_engine():
    """Paylaşımlı static sync SQLAlchemy engine — event loop dışı (script/test) bağlamları için singleton.

    Her çağrıda yeni engine oluşturmak yerine tek bir pool paylaşılır.
    Async bağlamlarda bu fonksiyon yerine AsyncSessionLocal kullanılmalıdır.
    """
    global _STATIC_SYNC_ENGINE
    if _STATIC_SYNC_ENGINE is None:
        from sqlalchemy import create_engine

        from app.config import settings

        sync_db_url = settings.database_url.replace("+asyncpg", "").replace("+aiosqlite", "")
        _STATIC_SYNC_ENGINE = create_engine(
            sync_db_url,
            pool_size=2,
            max_overflow=3,
            pool_pre_ping=True,
            pool_recycle=300,
        )
    return _STATIC_SYNC_ENGINE


def _get_t(lang: str) -> dict:
    """
    Belirtilen dil için çeviri sözlüğünü döner. I/O yapmaz — asyncio event loop'u asla engellemez.

    * TTL geçerliyse bellekten döner.
    * TTL dolmuşsa eski veri varsa stale döner (yenileme preload_i18n_cache + periyodik cron ile yapılır).
    * Hiç veri yoksa tr'ye fallback veya {} döner.
    """
    now = time.time()
    if lang in _MEMORY_CACHE and (now - _CACHE_TIME.get(lang, 0.0)) < _CACHE_TTL:
        return _MEMORY_CACHE[lang]

    # Stale-while-revalidate: TTL dolmuş ama veri varsa hemen dön (I/O yok, event loop engellenmez)
    if _MEMORY_CACHE.get(lang):
        return _MEMORY_CACHE[lang]

    # Hiç veri yok (cold start veya preload başarısız): tr fallback veya {}
    if lang != "tr":
        return _get_t("tr")
    return {}


async def preload_i18n_cache() -> None:
    """
    Uygulama açılışında (FastAPI startup / lifespan) çağrılır.
    Tüm desteklenen dilleri (tr, en, ar, ru) asenkron olarak Redis/DB üzerinden belleğe yükler.
    Böylece ilk isteklerde (cold start) senkron DB/Redis I/O gecikmesi yaşanmaz.
    """
    logger.info("[i18n] Tüm diller için bellek ön belleği (pre-load) başlatılıyor...")
    now = time.time()
    try:
        from app.config import settings
        from app.utils.redis_client import get_redis

        redis = await get_redis()

        # DATABASE_URL yoksa (örn. nodeData) yalnızca Redis üzerinden yükle
        if not settings.database_url:
            for lang in _SUPPORTED:
                try:
                    cached_str = await redis.get(f"i18n:{lang}")
                    if cached_str:
                        _MEMORY_CACHE[lang] = json.loads(cached_str)
                        _CACHE_TIME[lang] = now
                        logger.debug("[i18n] %s dili Redis'ten belleğe yüklendi (%d key)", lang, len(_MEMORY_CACHE[lang]))
                except Exception as e_lang:
                    logger.warning("[i18n] %s dili pre-load edilemedi: %s", lang, e_lang)
            logger.info("[i18n] Pre-load tamamlandı (Redis-only). Bellek: %s", {k: len(v) for k, v in _MEMORY_CACHE.items()})
            return

        from sqlalchemy import text

        from app.database import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            for lang in _SUPPORTED:
                try:
                    cached_str = await redis.get(f"i18n:{lang}")
                    if cached_str:
                        _MEMORY_CACHE[lang] = json.loads(cached_str)
                        _CACHE_TIME[lang] = now
                        logger.debug(
                            "[i18n] %s dili Redis'ten belleğe yüklendi (%d key)", lang, len(_MEMORY_CACHE[lang])
                        )
                        continue

                    # Redis'te yoksa DB'den çek
                    res = await db.execute(
                        text("SELECT key, value FROM translations WHERE lang = :lang"), {"lang": lang}
                    )
                    data = {row.key: row.value for row in res}
                    if data:
                        _MEMORY_CACHE[lang] = data
                        _CACHE_TIME[lang] = now
                        await redis.set(f"i18n:{lang}", json.dumps(data, ensure_ascii=False), ex=90000)
                        logger.debug("[i18n] %s dili DB'den belleğe ve Redis'e yüklendi (%d key)", lang, len(data))
                except Exception as e_lang:
                    logger.warning("[i18n] %s dili pre-load edilemedi: %s", lang, e_lang)
        logger.info("[i18n] Pre-load tamamlandı. Bellek durumu: %s", {k: len(v) for k, v in _MEMORY_CACHE.items()})
    except Exception as e:
        logger.error("[i18n] Pre-load genel hatası: %s", e)


def get_locale(user=None, request=None, default: str = "tr") -> str:
    """
    Öncelik: Accept-Language header > user.locale (DB) > default.

    Request header önce gelir çünkü kullanıcının o andaki uygulama
    dilini yansıtır; DB değeri senkronizasyon gecikmesinden etkilenebilir.
    """
    if request is not None:
        al = request.headers.get("accept-language", "")
        for part in al.replace(",", ";").split(";"):
            lang = part.strip()[:2].lower()
            if lang in _SUPPORTED:
                return lang
    if user:
        loc = getattr(user, "locale", None)
        if loc and loc in _SUPPORTED:
            return loc
    return default


def _msg(request, data, key: str, default: str) -> str:
    lang = getattr(data, "lang", None) if data else None
    if not lang and request:
        lang = get_locale(request=request)
    if not lang:
        lang = "tr"
    return _get_t(lang).get(key, default)


async def invalidate_user_i18n_caches(user_id: int, old_locale: str | None = None) -> None:
    """
    Kullanıcının dili değiştiğinde ilgili önbellekleri temizler:
    - Pazar trendleri ve istatistikler (cache:market_trends_*, cache:sub_insights:{uid}:*)
    - Dile özel feed ve öneri önbellekleri (interests:{uid}, subcat_interests:{uid}, feed:foryou:{uid})
    - Oturum önbelleği (session:user:{uid})
    """
    try:
        from app.utils.redis_client import get_redis

        redis = await get_redis()

        # Kesin tuşları doğrudan sil
        exact_keys = [
            f"session:user:{user_id}",
            f"interests:{user_id}",
            f"subcat_interests:{user_id}",
            f"feed:foryou:{user_id}",
        ]
        await redis.delete(*exact_keys)

        # Desen eşleşen tuşları bul ve sil
        patterns = [
            "cache:market_trends_*",
            f"cache:sub_insights:{user_id}:*",
        ]
        for pattern in patterns:
            keys_to_del = []
            async for key in redis.scan_iter(match=pattern):
                keys_to_del.append(key)
                if len(keys_to_del) >= 100:
                    await redis.delete(*keys_to_del)
                    keys_to_del = []
            if keys_to_del:
                await redis.delete(*keys_to_del)

        logger.info("[I18N] User i18n caches invalidated for user_id=%d (old_locale=%s)", user_id, old_locale)
    except Exception as e:
        logger.warning("[I18N] Failed to invalidate i18n caches for user_id=%d: %s", user_id, e)
