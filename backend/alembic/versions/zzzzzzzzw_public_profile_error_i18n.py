# coding: utf-8
"""OTA i18n — Public profile: kullanıcı bulunamadı ve yükleme hatası string'leri

Revision ID: zzzzzzzzw_public_profile_error_i18n
Revises: zzzzzzzzv_share_instagram_fix
Create Date: 2026-12-15

Changes:
- pubProfileUserNotFound: kullanıcı silinmiş / engellenmiş / mevcut değil
- pubProfileLoadError: ağ/sunucu hatası sonrası profil yüklenemedi
"""
from __future__ import annotations

from alembic import op

revision = "zzzzzzzzw_public_profile_error_i18n"
down_revision = "zzzzzzzzv_share_instagram_fix"
branch_labels = None
depends_on = None

_UPSERT_TRANSLATIONS: dict[str, dict[str, str]] = {
    "pubProfileUserNotFound": {
        "tr": "Bu kullanıcı artık mevcut değil.",
        "en": "This user no longer exists.",
        "ar": "هذا المستخدم لم يعد موجوداً.",
        "ru": "Этот пользователь больше не существует.",
        "de": "Dieser Benutzer existiert nicht mehr.",
    },
    "pubProfileLoadError": {
        "tr": "Profil yüklenemedi. Lütfen tekrar deneyin.",
        "en": "Failed to load profile. Please try again.",
        "ar": "تعذّر تحميل الملف الشخصي. يرجى المحاولة مجدداً.",
        "ru": "Не удалось загрузить профиль. Пожалуйста, попробуйте снова.",
        "de": "Profil konnte nicht geladen werden. Bitte versuche es erneut.",
    },
}

_LANGS = ("tr", "en", "ar", "ru", "de")


def upgrade() -> None:
    conn = op.get_bind()
    rows = []
    for key, translations in _UPSERT_TRANSLATIONS.items():
        for lang in _LANGS:
            value = translations.get(lang, translations["tr"])
            rows.append({"key": key, "lang": lang, "value": value})

    conn.execute(
        __import__("sqlalchemy").text(
            "INSERT INTO translations (key, lang, value) VALUES (:key, :lang, :value) "
            "ON CONFLICT (key, lang) DO UPDATE SET value = EXCLUDED.value"
        ),
        rows,
    )

    try:
        import os
        import redis as _redis
        r = _redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
        for lang in _LANGS:
            r.delete(f"i18n:{lang}")
            r.delete(f"i18n:{lang}:version")
    except Exception:
        pass


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        __import__("sqlalchemy").text(
            "DELETE FROM translations WHERE key = ANY(:keys)"
        ),
        {"keys": list(_UPSERT_TRANSLATIONS.keys())},
    )
