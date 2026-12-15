# coding: utf-8
"""OTA i18n — in_app_banner_enabled notification settings labels

Revision ID: zzzzzzzzu_in_app_banner_translations
Revises: zzzzzzzzt_ctr_label_translations
Create Date: 2026-12-15

Adds notifInAppBannerTitle / notifInAppBannerDesc keys used by
notification_settings_screen _ProSection toggle card.
"""
from __future__ import annotations

from alembic import op

revision = "zzzzzzzzu_in_app_banner_translations"
down_revision = "zzzzzzzzt_ctr_label_translations"
branch_labels = None
depends_on = None

_UPSERT_TRANSLATIONS: dict[str, dict[str, str]] = {
    "notifInAppBannerTitle": {
        "tr": "Uygulama İçi Bildirim",
        "en": "In-App Notification",
        "ar": "إشعار داخل التطبيق",
        "ru": "Уведомление в приложении",
        "de": "In-App-Benachrichtigung",
    },
    "notifInAppBannerDesc": {
        "tr": "Uygulama açıkken bildirimleri banner olarak göster",
        "en": "Show notifications as a banner while the app is open",
        "ar": "اعرض الإشعارات كبانر عند فتح التطبيق",
        "ru": "Показывать уведомления в виде баннера, пока приложение открыто",
        "de": "Benachrichtigungen als Banner anzeigen, wenn die App geöffnet ist",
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
        {"keys": list(_UPSERT_TRANSLATIONS.keys())},
    )
