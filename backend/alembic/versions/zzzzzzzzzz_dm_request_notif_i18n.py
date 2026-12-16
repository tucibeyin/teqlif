# coding: utf-8
"""OTA i18n — Yeni mesaj isteği push bildirim metni

Revision ID: zzzzzzzzzz_dm_request_notif_i18n
Revises: zzzzzzzzz_countdown_i18n
Create Date: 2026-12-16

Changes:
- notifMsgRequest: ilk mesaj isteği gönderildiğinde alıcıya push başlığı
"""

from alembic import op

revision = "zzzzzzzzzz_dm_request_notif_i18n"
down_revision = "zzzzzzzzz_countdown_i18n"
branch_labels = None
depends_on = None

_KEYS: dict[str, dict[str, str]] = {
    "notifMsgRequest": {
        "tr": "@{username} size mesaj isteği gönderdi",
        "en": "@{username} sent you a message request",
        "ar": "أرسل @{username} طلب رسالة إليك",
        "ru": "@{username} отправил(-а) вам запрос на сообщение",
        "de": "@{username} hat dir eine Nachrichtenanfrage gesendet",
    },
}


def upgrade() -> None:
    for key, langs in _KEYS.items():
        for lang, value in langs.items():
            op.execute(
                f"INSERT INTO translations (key, lang, value) "
                f"VALUES ('{key}', '{lang}', '{value}') "
                f"ON CONFLICT (key, lang) DO UPDATE SET value = EXCLUDED.value"
            )


def downgrade() -> None:
    for key in _KEYS:
        op.execute(f"DELETE FROM translations WHERE key = '{key}'")
