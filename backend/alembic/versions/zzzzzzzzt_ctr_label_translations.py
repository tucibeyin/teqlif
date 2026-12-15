# coding: utf-8
"""OTA i18n — Replace 'CTR' jargon with plain-language labels

Revision ID: zzzzzzzzt_ctr_label_translations
Revises: zzzzzzzzs_pro_tool_translations
Create Date: 2026-12-15

Adds feedStatCtr key (listing_analytics_screen chip label)
and updates adMetricDailyTrend to remove the technical 'CTR' term.
"""
from __future__ import annotations

from alembic import op

revision = "zzzzzzzzt_ctr_label_translations"
down_revision = "zzzzzzzzs_pro_tool_translations"
branch_labels = None
depends_on = None

_UPSERT_TRANSLATIONS: dict[str, dict[str, str]] = {
    "feedStatCtr": {
        "tr": "Tıklama Oranı",
        "en": "Click Rate",
        "ar": "معدل النقر",
        "ru": "Кликаемость",
        "de": "Klickrate",
    },
    "adMetricDailyTrend": {
        "tr": "Günlük Tıklama Trendi",
        "en": "Daily Click Trend",
        "ar": "اتجاه النقرات اليومية",
        "ru": "Ежедневный тренд кликов",
        "de": "Täglicher Klick-Trend",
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
    conn.execute(
        __import__("sqlalchemy").text(
            "DELETE FROM translations WHERE key = ANY(:keys)"
        ),
        {"keys": ["feedStatCtr"]},
    )
    # adMetricDailyTrend değeri aad_translations_table.py'deki orijinal değere geri döner.
    conn.execute(
        __import__("sqlalchemy").text(
            "INSERT INTO translations (key, lang, value) VALUES (:key, :lang, :value) "
            "ON CONFLICT (key, lang) DO UPDATE SET value = EXCLUDED.value"
        ),
        [
            {"key": "adMetricDailyTrend", "lang": "tr", "value": "Günlük CTR Trendi"},
            {"key": "adMetricDailyTrend", "lang": "en", "value": "Daily CTR Trend"},
            {"key": "adMetricDailyTrend", "lang": "ar", "value": "اتجاه CTR اليومي"},
            {"key": "adMetricDailyTrend", "lang": "ru", "value": "Ежедневный тренд CTR"},
            {"key": "adMetricDailyTrend", "lang": "de", "value": "Täglicher CTR-Trend"},
        ],
    )
