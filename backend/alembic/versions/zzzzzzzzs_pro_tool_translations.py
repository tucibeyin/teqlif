# coding: utf-8
"""OTA i18n — Add missing proTool* / proSection* / proKpi* screen keys

Revision ID: zzzzzzzzs_pro_tool_translations
Revises: zzzzzzzzr_dm_is_delivered
Create Date: 2026-12-14

Adds 51 translation keys required by pro tool screens
(sub_insights_screen, listing_analytics_screen, market_intelligence_screen,
live_stream_history_screen, sub_stream_analytics_screen, retargeting_screen,
demand_trends_screen, my_recordings_screen).

After upsert, Redis i18n cache is cleared so the OTA pack refreshes
immediately on next client request (no server restart needed).
"""
from __future__ import annotations

from alembic import op

revision = "zzzzzzzzs_pro_tool_translations"
down_revision = "zzzzzzzzr_dm_is_delivered"
branch_labels = None
depends_on = None

_NEW_TRANSLATIONS: dict[str, dict[str, str]] = {
    "proToolSalesTitle":         {"tr": "Satış ve Kitle Raporu",           "en": "Sales & Audience Report",          "ar": "تقرير المبيعات والجمهور",          "ru": "Отчёт о продажах и аудитории",   "de": "Verkaufs- und Zielgruppenbericht"},
    "proToolListingsTitle":      {"tr": "İlan Analizleri",                  "en": "Listing Analytics",                 "ar": "تحليلات الإعلانات",                 "ru": "Аналитика объявлений",           "de": "Inserate-Analytik"},
    "proToolBestTimeTitle":      {"tr": "En İyi Yayın Saati",               "en": "Best Stream Time",                  "ar": "أفضل وقت للبث",                     "ru": "Лучшее время для трансляции",    "de": "Beste Sendezeit"},
    "proToolConversionTitle":    {"tr": "Dönüşüm Analizi",                  "en": "Conversion Analysis",               "ar": "تحليل التحويلات",                   "ru": "Анализ конверсий",               "de": "Konversionsanalyse"},
    "proToolMarketTitle":        {"tr": "Pazar Bilgisi",                    "en": "Market Intelligence",               "ar": "معلومات السوق",                     "ru": "Анализ рынка",                   "de": "Marktintelligenz"},
    "proToolStreamHistoryTitle": {"tr": "Geçmiş Yayınlarım",                "en": "My Past Streams",                   "ar": "بثوثي السابقة",                     "ru": "Мои прошлые трансляции",         "de": "Meine vergangenen Streams"},
    "proToolStreamHistoryEmpty": {"tr": "Henüz tamamlanmış bir yayınınız yok.", "en": "No completed streams yet.",    "ar": "لا توجد بثوث مكتملة بعد.",         "ru": "Завершённых трансляций пока нет.", "de": "Noch keine abgeschlossenen Streams."},
    "proSectionOverview":        {"tr": "Genel Bakış",                      "en": "Overview",                          "ar": "نظرة عامة",                         "ru": "Обзор",                          "de": "Übersicht"},
    "proSectionFunnel":          {"tr": "Satış Hunisi",                     "en": "Sales Funnel",                      "ar": "قمع المبيعات",                      "ru": "Воронка продаж",                 "de": "Verkaufstrichter"},
    "proSectionTips":            {"tr": "Akıllı İpuçları",                  "en": "Smart Tips",                        "ar": "نصائح ذكية",                        "ru": "Умные подсказки",                "de": "Smarte Tipps"},
    "proSectionHotLeads":        {"tr": "Sıcak Adaylar",                    "en": "Hot Leads",                         "ar": "العملاء المحتملون",                 "ru": "Горячие лиды",                   "de": "Heiße Leads"},
    "proSectionPriceIntel":      {"tr": "Fiyat İstihbaratı",                "en": "Price Intelligence",                "ar": "معلومات الأسعار",                   "ru": "Анализ цен",                     "de": "Preisintelligenz"},
    "proSectionStreamPerf":      {"tr": "Yayın Performansı",                "en": "Stream Performance",                "ar": "أداء البث",                         "ru": "Эффективность трансляций",       "de": "Stream-Leistung"},
    "proSectionPeakHours":       {"tr": "Zirve Saatler",                    "en": "Peak Hours",                        "ar": "ساعات الذروة",                      "ru": "Пиковые часы",                   "de": "Spitzenstunden"},
    "proSectionAIMetrics":       {"tr": "AI Metrikleri",                    "en": "AI Metrics",                        "ar": "مقاييس الذكاء الاصطناعي",          "ru": "AI-метрики",                     "de": "KI-Metriken"},
    "proKpiRevenue30d":          {"tr": "Son 30 Gün Gelir",                 "en": "Revenue (30d)",                     "ar": "الإيرادات (30 يوم)",                "ru": "Доход за 30 дней",               "de": "Umsatz (30T)"},
    "proKpiSales":               {"tr": "Satışlar",                         "en": "Sales",                             "ar": "المبيعات",                          "ru": "Продажи",                        "de": "Verkäufe"},
    "proKpiItemUnit":            {"tr": "ürün",                             "en": "item",                              "ar": "عنصر",                              "ru": "товар",                          "de": "Artikel"},
    "proKpiLast30d":             {"tr": "Son 30 gün",                       "en": "Last 30 days",                      "ar": "آخر 30 يومًا",                      "ru": "Последние 30 дней",              "de": "Letzte 30 Tage"},
    "proKpiBids":                {"tr": "Teklifler",                        "en": "Bids",                              "ar": "العطاءات",                          "ru": "Ставки",                         "de": "Gebote"},
    "proKpiBidUnit":             {"tr": "teklif",                           "en": "bid",                               "ar": "عطاء",                              "ru": "ставка",                         "de": "Gebot"},
    "proKpiActiveListings":      {"tr": "Aktif İlanlar",                    "en": "Active Listings",                   "ar": "الإعلانات النشطة",                  "ru": "Активные объявления",            "de": "Aktive Inserate"},
    "proKpiListingUnit":         {"tr": "ilan",                             "en": "listing",                           "ar": "إعلان",                             "ru": "объявл.",                        "de": "Inserat"},
    "proKpiTotalUnit":           {"tr": "toplam",                           "en": "total",                             "ar": "الإجمالي",                          "ru": "итого",                          "de": "gesamt"},
    "proFunnelViews":            {"tr": "Görüntülemeler",                   "en": "Views",                             "ar": "مشاهدات",                           "ru": "Просмотры",                      "de": "Aufrufe"},
    "proFunnelDwells":           {"tr": "İlgilenme",                        "en": "Engaged",                           "ar": "التفاعل",                           "ru": "Вовлечённость",                  "de": "Interessen"},
    "proFunnelHesitation":       {"tr": "Kararsızlık",                      "en": "Hesitation",                        "ar": "التردد",                            "ru": "Колебание",                      "de": "Zögern"},
    "proFunnelBid":              {"tr": "Teklif",                           "en": "Bid",                               "ar": "عطاء",                              "ru": "Ставка",                         "de": "Gebot"},
    "proFunnelSale":             {"tr": "Satış",                            "en": "Sale",                              "ar": "بيع",                               "ru": "Продажа",                        "de": "Verkauf"},
    "proFunnelViewToBid":        {"tr": "Görüntülemeden Teklife",           "en": "View → Bid",                        "ar": "مشاهدة ← عطاء",                    "ru": "Просмотр → Ставка",              "de": "Aufruf → Gebot"},
    "proFunnelBidToSale":        {"tr": "Tekliften Satışa",                 "en": "Bid → Sale",                        "ar": "عطاء ← بيع",                       "ru": "Ставка → Продажа",               "de": "Gebot → Verkauf"},
    "proHotLeadsDesc":           {"tr": "Bu kişiler ilanlarınızı inceledi ama henüz satın almadı.", "en": "These people viewed your listings but haven't bought yet.", "ar": "هؤلاء شاهدوا إعلاناتك ولم يشتروا بعد.", "ru": "Эти люди просматривали ваши объявления, но ещё не купили.", "de": "Diese Personen haben Ihre Inserate angesehen, aber noch nicht gekauft."},
    "proPriceIntelDesc":         {"tr": "Fiyatınız rakiplere kıyasla nerede? Fırsatları kaçırmayın.", "en": "How does your price compare to competitors? Don't miss opportunities.", "ar": "كيف تقارن أسعارك بالمنافسين؟ لا تفوّت الفرص.", "ru": "Как ваша цена сравнивается с конкурентами? Не упустите возможности.", "de": "Wie schneidet Ihr Preis im Vergleich zu Mitbewerbern ab?"},
    "proPeakHoursDesc":          {"tr": "Bu saatlerde yayına çıkarak daha fazla alıcıya ulaşın.", "en": "Go live during these hours to reach more buyers.", "ar": "ابثّ خلال هذه الساعات للوصول إلى المزيد من المشترين.", "ru": "Выходите в эфир в эти часы, чтобы охватить больше покупателей.", "de": "Gehen Sie zu diesen Zeiten live, um mehr Käufer zu erreichen."},
    "proNoStreams":              {"tr": "Henüz tamamlanmış yayın yok.",     "en": "No completed streams yet.",         "ar": "لا توجد بثوث مكتملة بعد.",         "ru": "Завершённых трансляций пока нет.", "de": "Noch keine abgeschlossenen Streams."},
    "proStreamTotal":            {"tr": "Toplam Yayın",                     "en": "Total Streams",                     "ar": "إجمالي البثوث",                     "ru": "Всего трансляций",               "de": "Streams gesamt"},
    "proStreamThisMonth":        {"tr": "Bu Ay",                            "en": "This Month",                        "ar": "هذا الشهر",                         "ru": "В этом месяце",                  "de": "Diesen Monat"},
    "proStreamAvgViewers":       {"tr": "Ort. İzleyici",                    "en": "Avg. Viewers",                      "ar": "متوسط المشاهدين",                   "ru": "Сред. зрители",                  "de": "Ø Zuschauer"},
    "proStreamPeak":             {"tr": "Zirve İzleyici",                   "en": "Peak Viewers",                      "ar": "ذروة المشاهدين",                    "ru": "Пиковые зрители",                "de": "Max. Zuschauer"},
    "proStreamAvgDuration":      {"tr": "Ort. {dur} dk",                    "en": "Avg. {dur} min",                    "ar": "متوسط {dur} د",                     "ru": "Сред. {dur} мин",                "de": "Ø {dur} min"},
    "proStreamRowStats":         {"tr": "{viewers} izleyici · {bids} teklif · {dur} dk", "en": "{viewers} viewers · {bids} bids · {dur} min", "ar": "{viewers} مشاهد · {bids} عطاء · {dur} د", "ru": "{viewers} зрит. · {bids} ставок · {dur} мин", "de": "{viewers} Zuschauer · {bids} Gebote · {dur} min"},
    "proEngagements":            {"tr": "etkileşim",                        "en": "engagements",                       "ar": "تفاعل",                             "ru": "взаимодействий",                 "de": "Interaktionen"},
    "proMetricAvgDwell":         {"tr": "Ort. Bekleme Süresi",              "en": "Avg. Dwell Time",                   "ar": "متوسط وقت التأمل",                  "ru": "Сред. время просмотра",          "de": "Ø Verweildauer"},
    "proMetricBestHour":         {"tr": "En Çok Görüntülenme Saati",        "en": "Best View Hour",                    "ar": "أفضل ساعة مشاهدة",                  "ru": "Лучший час для просмотров",      "de": "Beste Anzeigenstunde"},
    "proMetricReturnViewers":    {"tr": "Geri Dönen İzleyici",              "en": "Return Viewers",                    "ar": "المشاهدون العائدون",                "ru": "Вернувшиеся зрители",            "de": "Wiederkehrende Zuschauer"},
    "proMetricSearchVisibility": {"tr": "Arama Görünürlüğü",                "en": "Search Visibility",                 "ar": "ظهور البحث",                        "ru": "Видимость в поиске",             "de": "Suchsichtbarkeit"},
    "proSearchCount":            {"tr": "{count} kez arandı",               "en": "searched {count} times",            "ar": "بُحث {count} مرة",                  "ru": "искали {count} раз",             "de": "{count}× gesucht"},
    "proShowAll":                {"tr": "{count} tanesini daha gör",        "en": "Show {count} more",                 "ar": "عرض {count} آخرين",                 "ru": "Показать ещё {count}",           "de": "Weitere {count} anzeigen"},
    "proShowLess":               {"tr": "Daha az gör",                      "en": "Show less",                         "ar": "عرض أقل",                           "ru": "Скрыть",                         "de": "Weniger anzeigen"},
    "proLoadError":              {"tr": "Veri yüklenemedi:",                "en": "Failed to load data:",              "ar": "فشل تحميل البيانات:",               "ru": "Не удалось загрузить данные:",   "de": "Daten konnten nicht geladen werden:"},
    "proLoadFailed":             {"tr": "Veri yüklenemedi.",                "en": "Failed to load data.",              "ar": "فشل تحميل البيانات.",               "ru": "Не удалось загрузить данные.",   "de": "Daten konnten nicht geladen werden."},
}

_LANGS = ("tr", "en", "ar", "ru", "de")


def upgrade() -> None:
    conn = op.get_bind()
    rows = []
    for key, translations in _NEW_TRANSLATIONS.items():
        for lang in _LANGS:
            value = translations.get(lang, translations["tr"])
            rows.append({"key": key, "lang": lang, "value": value})

    # Upsert — INSERT … ON CONFLICT (key, lang) DO UPDATE so re-runs are safe.
    conn.execute(
        __import__("sqlalchemy").text(
            "INSERT INTO translations (key, lang, value) VALUES (:key, :lang, :value) "
            "ON CONFLICT (key, lang) DO UPDATE SET value = EXCLUDED.value"
        ),
        rows,
    )

    # Flush Redis i18n cache for all affected langs so OTA clients get fresh pack.
    try:
        import redis as _redis
        import os
        r = _redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
        for lang in _LANGS:
            r.delete(f"i18n:{lang}")
            r.delete(f"i18n:{lang}:version")
    except Exception:
        pass  # Non-fatal: TTL-based expiry handles it in ≤1 hour


def downgrade() -> None:
    conn = op.get_bind()
    keys = list(_NEW_TRANSLATIONS.keys())
    conn.execute(
        __import__("sqlalchemy").text(
            "DELETE FROM translations WHERE key = ANY(:keys)"
        ),
        {"keys": keys},
    )
