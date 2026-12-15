# coding: utf-8
"""OTA i18n — Kim İzliyor modal: boş durum ipucu string'i

Revision ID: zzzzzzzzy_viewers_modal_i18n
Revises: zzzzzzzzx_story_likers_i18n
Create Date: 2026-12-16

Changes:
- liveNoViewersTip: izleyici yokken paylaşım ipucu
"""
from __future__ import annotations

from alembic import op

revision = "zzzzzzzzy_viewers_modal_i18n"
down_revision = "zzzzzzzzx_story_likers_i18n"
branch_labels = None
depends_on = None

_LANGS = ("tr", "en", "ar", "ru", "de")

_NEW_KEYS: dict[str, dict[str, str]] = {
    "liveNoViewersTip": {
        "tr": "Yayını paylaşarak izleyici çekin!",
        "en": "Share your stream to attract viewers!",
        "ar": "شارك بثك لجذب المشاهدين!",
        "ru": "Поделитесь трансляцией, чтобы привлечь зрителей!",
        "de": "Teile deinen Stream, um Zuschauer zu gewinnen!",
    },
}


def upgrade() -> None:
    conn = op.get_bind()
    rows = []
    for key, translations in _NEW_KEYS.items():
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


def downgrade() -> None:
    conn = op.get_bind()
    for key in _NEW_KEYS:
        conn.execute(
            __import__("sqlalchemy").text("DELETE FROM translations WHERE key = :key"),
            {"key": key},
        )
