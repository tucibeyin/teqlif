# coding: utf-8
"""OTA i18n — Share sheet: Instagram label fix + direct sale share text

Revision ID: zzzzzzzzv_share_instagram_fix
Revises: zzzzzzzzu_banner_i18n
Create Date: 2026-12-15

Changes:
- shareInstagramLabel: "Instagram Story" → "Instagram"  (action is native share, not Story-specific)
- shareInstagramSubtitle: updated to reflect generic sharing
- shareDirectSaleText: new key for direct sale share message
"""
from __future__ import annotations

from alembic import op

revision = "zzzzzzzzv_share_instagram_fix"
down_revision = "zzzzzzzzu_banner_i18n"
branch_labels = None
depends_on = None

_UPSERT_TRANSLATIONS: dict[str, dict[str, str]] = {
    "shareInstagramLabel": {
        "tr": "Instagram",
        "en": "Instagram",
        "ar": "إنستغرام",
        "ru": "Инстаграм",
        "de": "Instagram",
    },
    "shareInstagramSubtitle": {
        "tr": "Instagram'da paylaş",
        "en": "Share on Instagram",
        "ar": "شارك على إنستغرام",
        "ru": "Поделиться в Инстаграм",
        "de": "Auf Instagram teilen",
    },
    "shareDirectSaleText": {
        "tr": "{title} — teqlif'te incele",
        "en": "{title} — check it out on teqlif",
        "ar": "{title} — تحقق منه على teqlif",
        "ru": "{title} — посмотрите на teqlif",
        "de": "{title} — auf teqlif ansehen",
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
        import redis as _redis
        import os
        r = _redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
        for lang in _LANGS:
            r.delete(f"i18n:{lang}")
            r.delete(f"i18n:{lang}:version")
    except Exception:
        pass


def downgrade() -> None:
    conn = op.get_bind()
    # Restore original Instagram labels; delete new shareDirectSaleText
    conn.execute(
        __import__("sqlalchemy").text(
            "UPDATE translations SET value = CASE lang "
            "WHEN 'tr' THEN 'Instagram Story' "
            "WHEN 'en' THEN 'Instagram Story' "
            "WHEN 'ar' THEN 'قصة إنستغرام' "
            "WHEN 'ru' THEN 'История Инстаграма' "
            "ELSE 'Instagram Story' END "
            "WHERE key = 'shareInstagramLabel'"
        ),
    )
    conn.execute(
        __import__("sqlalchemy").text(
            "UPDATE translations SET value = CASE lang "
            "WHEN 'tr' THEN 'Story''ne görsel olarak ekle' "
            "WHEN 'en' THEN 'Add visually to your story' "
            "WHEN 'ar' THEN 'أضف بصريًا إلى قصتك' "
            "WHEN 'ru' THEN 'Добавьте в свою историю визуально' "
            "ELSE 'Add visually to your story' END "
            "WHERE key = 'shareInstagramSubtitle'"
        ),
    )
    conn.execute(
        __import__("sqlalchemy").text(
            "DELETE FROM translations WHERE key = 'shareDirectSaleText'"
        ),
    )
