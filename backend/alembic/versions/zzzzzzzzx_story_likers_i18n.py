# coding: utf-8
"""OTA i18n — Story likers: Kim Beğendi? sheet string'leri

Revision ID: zzzzzzzzx_story_likers_i18n
Revises: zzzzzzzzw_pub_profile_i18n
Create Date: 2026-12-16

Changes:
- storyWhoLiked: Kim Beğendi? sheet başlığı
- storyNoLikersYet: henüz beğeni yok mesajı
- storyLikersLoadFailed: beğenenler yüklenemedi hatası
"""
from __future__ import annotations

from alembic import op

revision = "zzzzzzzzx_story_likers_i18n"
down_revision = "zzzzzzzzw_pub_profile_i18n"
branch_labels = None
depends_on = None

_UPSERT_TRANSLATIONS: dict[str, dict[str, str]] = {
    "storyWhoLiked": {
        "tr": "Kim Beğendi?",
        "en": "Who Liked?",
        "ar": "من أعجب؟",
        "ru": "Кто оценил?",
        "de": "Wer hat gefallen?",
    },
    "storyNoLikersYet": {
        "tr": "Henüz kimse beğenmedi",
        "en": "No one has liked this yet",
        "ar": "لم يعجب أحد بعد",
        "ru": "Это ещё никто не оценил",
        "de": "Noch keine Gefällt mir",
    },
    "storyLikersLoadFailed": {
        "tr": "Beğenenler yüklenemedi",
        "en": "Could not load likers",
        "ar": "تعذّر تحميل المعجبين",
        "ru": "Не удалось загрузить лайки",
        "de": "Liker konnten nicht geladen werden",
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
