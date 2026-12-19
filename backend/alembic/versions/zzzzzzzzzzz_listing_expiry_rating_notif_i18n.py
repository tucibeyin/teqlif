# coding: utf-8
"""OTA i18n — İlan bitiş uyarısı ve satış sonrası puan hatırlatma bildirimleri

Revision ID: zzzzzzzzzzz_listing_expiry_rating_notif_i18n
Revises: zzzzzzzzzz_dm_request_notif_i18n
Create Date: 2026-12-20

Changes:
- notifRatingNudgeTitle       : puan hatırlatma başlığı
- notifRatingNudgeBuyerBody   : alıcıya gönderilen puan hatırlatma metni
- notifRatingNudgeSellerBody  : satıcıya gönderilen puan hatırlatma metni
- notifListingExpiry48hTitle  : ilan 48 saat içinde bitiyor başlığı
- notifListingExpiry48hBody   : ilan 48 saat içinde bitiyor metni
- notifListingExpiry24hTitle  : ilan 24 saat içinde bitiyor başlığı
- notifListingExpiry24hBody   : ilan 24 saat içinde bitiyor metni
"""

from alembic import op

revision = "zzzzzzzzzzz_listing_expiry_rating_notif_i18n"
down_revision = "zzzzzzzzzz_dm_request_notif_i18n"
branch_labels = None
depends_on = None

_KEYS: dict[str, dict[str, str]] = {
    "notifRatingNudgeTitle": {
        "tr": "Değerlendirme zamanı!",
        "en": "Time to rate!",
        "ar": "حان وقت التقييم!",
        "ru": "Пора оставить отзыв!",
        "de": "Zeit für eine Bewertung!",
    },
    "notifRatingNudgeBuyerBody": {
        "tr": "Alışveriş yaptığınız @{username} kullanıcısını değerlendirin. Nasıldı?",
        "en": "Rate @{username} you bought from. How was it?",
        "ar": "قيّم @{username} الذي اشتريت منه. كيف كانت تجربتك؟",
        "ru": "Оцените @{username}, у которого вы купили. Как всё прошло?",
        "de": "Bewerten Sie @{username}, von dem Sie gekauft haben. Wie war es?",
    },
    "notifRatingNudgeSellerBody": {
        "tr": "Satış yaptığınız @{username} kullanıcısını değerlendirin. Nasıldı?",
        "en": "Rate @{username} you sold to. How was it?",
        "ar": "قيّم @{username} الذي بعت له. كيف كانت تجربتك؟",
        "ru": "Оцените @{username}, которому вы продали. Как всё прошло?",
        "de": "Bewerten Sie @{username}, an den Sie verkauft haben. Wie war es?",
    },
    "notifListingExpiry48hTitle": {
        "tr": "İlanınızın süresi bitiyor!",
        "en": "Your listing is expiring!",
        "ar": "مدة إعلانك على وشك الانتهاء!",
        "ru": "Срок действия объявления скоро истечёт!",
        "de": "Die Laufzeit Ihres Inserats läuft ab!",
    },
    "notifListingExpiry48hBody": {
        "tr": '"{title}" ilanınızın süresi 2 gün içinde dolacak.',
        "en": 'Your listing "{title}" expires in 2 days.',
        "ar": 'ينتهي إعلانك "{title}" خلال يومين.',
        "ru": 'Объявление "{title}" истекает через 2 дня.',
        "de": 'Ihr Inserat "{title}" läuft in 2 Tagen ab.',
    },
    "notifListingExpiry24hTitle": {
        "tr": "İlanınız yarın bitiyor!",
        "en": "Your listing expires tomorrow!",
        "ar": "إعلانك ينتهي غداً!",
        "ru": "Объявление истекает завтра!",
        "de": "Ihr Inserat läuft morgen ab!",
    },
    "notifListingExpiry24hBody": {
        "tr": '"{title}" ilanınızın süresi 24 saat içinde dolacak.',
        "en": 'Your listing "{title}" expires in 24 hours.',
        "ar": 'ينتهي إعلانك "{title}" خلال 24 ساعة.',
        "ru": 'Объявление "{title}" истекает через 24 часа.',
        "de": 'Ihr Inserat "{title}" läuft in 24 Stunden ab.',
    },
}


def upgrade() -> None:
    for key, langs in _KEYS.items():
        for lang, value in langs.items():
            escaped = value.replace("'", "''")
            op.execute(
                f"INSERT INTO translations (key, lang, value) "
                f"VALUES ('{key}', '{lang}', '{escaped}') "
                f"ON CONFLICT (key, lang) DO UPDATE SET value = EXCLUDED.value"
            )


def downgrade() -> None:
    for key in _KEYS:
        op.execute(f"DELETE FROM translations WHERE key = '{key}'")
