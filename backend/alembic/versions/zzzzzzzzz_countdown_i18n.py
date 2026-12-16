# coding: utf-8
"""OTA i18n — Yayıncı geri sayım butonu ve izleyici overlay metinleri

Revision ID: zzzzzzzzz_countdown_i18n
Revises: zzzzzzzzy_viewers_modal_i18n
Create Date: 2026-12-16

Changes:
- countdownStartBtn: geri sayım başlat butonu etiketi
- countdownCancelTitle: iptal dialog başlığı
- countdownCancelBody: iptal dialog içeriği
- countdownCancelConfirm: iptal onay butonu
- countdownResume: devam et butonu
"""
from __future__ import annotations

from alembic import op

revision = "zzzzzzzzz_countdown_i18n"
down_revision = "zzzzzzzzy_viewers_modal_i18n"
branch_labels = None
depends_on = None

_LANGS = ("tr", "en", "ar", "ru", "de")

_NEW_KEYS: dict[str, dict[str, str]] = {
    "countdownStartBtn": {
        "tr": "Geri Sayım Başlat",
        "en": "Start Countdown",
        "ar": "بدء العد التنازلي",
        "ru": "Начать обратный отсчёт",
        "de": "Countdown starten",
    },
    "countdownCancelTitle": {
        "tr": "Geri Sayımı İptal Et?",
        "en": "Cancel Countdown?",
        "ar": "إلغاء العد التنازلي؟",
        "ru": "Отменить отсчёт?",
        "de": "Countdown abbrechen?",
    },
    "countdownCancelBody": {
        "tr": "Geri sayım durdurulacak ve sıfırlanacak.",
        "en": "The countdown will be stopped and reset.",
        "ar": "سيتم إيقاف العد التنازلي وإعادة تعيينه.",
        "ru": "Обратный отсчёт будет остановлен и сброшен.",
        "de": "Der Countdown wird gestoppt und zurückgesetzt.",
    },
    "countdownCancelConfirm": {
        "tr": "İptal Et",
        "en": "Cancel It",
        "ar": "إلغاء",
        "ru": "Отменить",
        "de": "Abbrechen",
    },
    "countdownResume": {
        "tr": "Devam Et",
        "en": "Continue",
        "ar": "متابعة",
        "ru": "Продолжить",
        "de": "Weiter",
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
