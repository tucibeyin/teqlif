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
    for key, translations in _NEW_KEYS.items():
        for lang, value in translations.items():
            op.execute(
                f"""
                INSERT INTO translations (key, language, value)
                VALUES ('{key}', '{lang}', '{value}')
                ON CONFLICT (key, language) DO UPDATE SET value = EXCLUDED.value
                """
            )


def downgrade() -> None:
    for key in _NEW_KEYS:
        op.execute(f"DELETE FROM translations WHERE key = '{key}'")
