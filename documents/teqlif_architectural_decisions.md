# Architectural Decisions

Bu dosya, teqlif'teki büyük mimari kararları ve uygulama pattern'lerini tutar.  
**Yeni bir ekranı refactor ederken bu dosyaya bak — her karar burada, neden sorusuyla birlikte.**

**Pilot ekran:** `create_listing_screen.dart` (tüm pattern'lar burada uygulandı, referans al)  
**Son güncelleme:** Aralık 2026 — §70 Merkezi CrowdSec LAPI — nodeMonitor tabanlı çok-node güvenlik mimarisi (tasarım); §69 MinIO IDOR tamamlama, store-notifications DoS, try_amount, CSP onclick; §68 Reflected XSS, OTP brute-force, DM spam; §67 domain constants katmanı (VALID_CATEGORIES/CONDITIONS); §66 ClickHouse injection, MinIO IDOR, Redis flood, scan_iter; §65 SMART bitmask, nginx 429, certs.py dinamik eşik, healer.py eksik servisler, LiveKit WG webhook; §59 SQLAlchemy relationship loading kuralı: lazy="raise" zorunlu, selectinload ihtiyaç noktasında; §58 Çağrı ekranı kapanmama: checkActiveCall connecting state + disconnect timeout; §57 effective_tier domain katmanı + hediye komisyonu staleness fix; §56 Subscription tier tutarlılığı: sorumluluk ayrımı + Apple RENEWAL guard + 15 dk cron; §55 CallPolicy + canlı yayında gelen arama engelleme (54e7a54c); §54 Subscription on-read expiry check + Apple S2S cache invalidation (d8a3ec44); §53 Açık artırma teklif hız sınırı sliding window (63d64a40); Android TeqlifIncomingConnection extras→callData JVM fix (e90b64a6); §52 AntiBotDefender CG-NAT + LiveList double-init (1df60b6c–a45c5327); §51 Android ConnectionService + native FCM receiver (1c985668); §50 Subscription cross-screen sync + Apple S2S downgrade bug fix; §49 Nginx sitemap proxy & MinIO robots disallow; §48 Tier-aware plan mapping + upgrade panel + UI düzeltmeleri (496ee490–b37b6667); §47 Reserved Usernames; §13 node listesi güncellendi

---

## İçindekiler

1. [OTA Localization](#1-ota-localization)
2. [Dinamik Field Konfigürasyonu](#2-dinamik-field-konfigürasyonu)
3. [ML / Analytics / ClickHouse](#3-ml--analytics--clickhouse)
4. [Merkezi Error Handling](#4-merkezi-error-handling)
5. [Async Buton Loading Pattern](#5-async-buton-loading-pattern)
6. [Deploy Pipeline](#6-deploy-pipeline)
7. [Ekran Migration Checklist](#7-ekran-migration-checklist)
8. [Kategori `is_listable` Flag](#8-kategori-is_listable-flag)
9. [Cache Taksonomisi ve Schema-Versioned İnvalidasyon](#9-cache-taksonomisi-ve-schema-versioned-i̇nvalidasyon)
13. [Bir İş Nasıl Yapılır (Development Workflow)](#13-bir-i̇ş-nasıl-yapılır-development-workflow)
18. [AI Proxy Mimarisi — Redis Keşfi](#18-ai-proxy-mimarisi--redis-keşfi)
19. [Stream Recording — aiortc Gizli Abone](#19-stream-recording--aiortc-gizli-abone)
20. [HostStream MVVM Refactor + ICE Retry](#20-hoststream-mvvm-refactor--ice-retry)
22. [Cache V1.1 — Feed Entity Store ve ID-List Mimarisi](#22-cache-v11--feed-entity-store-ve-id-list-mimarisi)
23. [Cache V1.2 — SWR Geçişi ve Repository ADR §22 Uyumu](#23-cache-v12--swr-geçişi-ve-repository-adr-22-uyumu)
24. [feed:recent ZSET Tutarlılık Kuralları](#24-feedrecent-zset-tutarlılık-kuralları)
25. [Chat Dump Güvenilirliği — Kayıp Önleme](#25-chat-dump-güvenilirliği--kayıp-önleme)
26. [Recording Detail V1.5 — Analitik Sekme Dashboard](#26-recording-detail-v15--analitik-sekme-dashboard-commit-c1e66024-d2b17e5e-65101e02)
27. [teqlif-agent Bug Düzeltmeleri — Healer + Watchdog](#27-teqlif-agent-bug-düzeltmeleri--healer--watchdog-commit-afeaf889)
28. [Healer Polkit + Redis Failover + node2 Monitoring Temizliği](#28-healer-polkit--redis-failover--node2-monitoring-temizliği-commit-62c29222)
29. [Stream Recording V1.6 — Dinamik Encode Parallelism](#29-stream-recording-v16--dinamik-encode-parallelism-commit-14e8bd1b-847d991a)
30. [teqlif-agent İzleme Düzeltmeleri — Redis/Backup/Cleaner/PG Replikasyon](#30-teqlif-agent-i̇zleme-düzeltmeleri--redisbackupcleaner-pg-replikasyon-commit-daa72d2b-dd206266-28836f45-9c6ecf18-ef2dcadc)
31. [MinIO ILM Acil Freni + Off-site Sync Altyapısı](#31-minio-ilm-acil-freni--off-site-sync-altyapısı)
40. [Merkezi CreditGate Sistemi — Tek Execution Noktası](#40-merkezi-creditgate-sistemi--tek-execution-noktası-commit-b0071cea)
42. [teqlif-agent İzleme Düzeltmeleri — i18n Key Format + Watchdog Registry Guard](#42-teqlif-agent-i̇zleme-düzeltmeleri--i18n-key-format--watchdog-registry-guard-commit-7e15262a)
43. [Hediye Bildirimleri + Toplu Bildirim Butonu Düzeltmeleri](#43-hediye-bildirimleri--toplu-bildirim-butonu-düzeltmeleri-commit-234e4183-9b999cd9)
44. [Satılmış İlanları Profilde Göster + Satış Detayı Navigasyonu](#44-satılmış-i̇lanları-profilde-göster--satış-detayı-navigasyonu-commit-3a350bd8)
45. [Offsite Felaket Kurtarma: node101](#45--offsite-felaket-kurtarma-node101-restic-rest-server)
46. [Redis Core & MinIO Yaşam Döngüsü İzolasyonu ve Edge Metrics Alarm Histerisisi](#46--redis-core--minio-yaşam-döngüsü-i̇zolasyonu-ve-edge-metrics-alarm-histerisisi)
47. [Reserved Usernames — Kayıtlı Kullanıcı Adı Koruması](#47-reserved-usernames--kayıtlı-kullanıcı-adı-koruması-commit-6ddfc8a0-dd33099b)
48. [Subscription/Tier Model Refactor + Naming Consistency](#48-subscriptiontier-model-refactor--naming-consistency)
50. [Subscription Cross-Screen Sync + Apple S2S Downgrade Bug Fix](#50--subscription-cross-screen-sync--apple-s2s-downgrade-bug-fix)
51. [Android ConnectionService + Native FCM Receiver — Pil Optimizasyonuna Karşı Dayanıklı Çağrı](#51-android-connectionservice--native-fcm-receiver--pil-optimizasyonuna-karşı-dayanıklı-çağrı-commit-1c985668)
52. [AntiBotDefender CG-NAT Eşiği + LiveList Double-Init Race Condition](#52-antibotdefender-cg-nat-eşiği--livelist-double-init-race-condition-commit-1df60b6c-a45c5327)
53. [Açık Artırma Teklif Hız Sınırı — Sliding Window + Auction-Scoped](#53-açık-artırma-teklif-hız-sınırı--sliding-window--auction-scoped-commit-63d64a40)
54. [Subscription On-Read Expiry Check + Apple S2S Cache Invalidation](#54-subscription-on-read-expiry-check--apple-s2s-cache-invalidation-commit-d8a3ec44)
55. [CallPolicy — Canlı Yayında Gelen Arama Engelleme](#55-callpolicy--canlı-yayında-gelen-arama-engelleme-commit-54e7a54c)
56. [Subscription Tier Tutarlılığı: Sorumluluk Ayrımı + Apple RENEWAL Guard + 15 dk Cron](#56-subscription-tier-tutarlılığı-sorumluluk-ayrımı--apple-renewal-guard--15-dk-cron)
57. [effective_tier Domain Katmanına Taşındı; Hediye Komisyonu Staleness Giderildi](#57-effective_tier-domain-katmanına-taşındı-hediye-komisyonu-staleness-giderildi)
58. [Çağrı Ekranı Kapanmama — checkActiveCall connecting State + disconnect Timeout](#58-çağrı-ekranı-kapanmama--checkactivecall-connecting-state--disconnect-timeout)
59. [SQLAlchemy Relationship Loading Kuralı](#59-sqlalchemy-relationship-loading-kuralı)
70. [Merkezi CrowdSec LAPI — nodeMonitor Tabanlı Çok-Node Güvenlik Mimarisi](#70-merkezi-crowdsec-lapi--nodemonitor-tabanli-çok-node-güvenlik-mimarisi)

---

## 1. OTA Localization

### Problem

Flutter'ın ARB/AppLocalizations sistemi çevirileri derleme zamanında uygulamaya gömer. Bir çeviriyi düzeltmek için App Store güncellemesi gerekiyordu.

### Karar

Çeviriler PostgreSQL'de tutulur, API'den serve edilir, client Hive'da cache'ler.  
Uygulama güncellemesi olmadan çeviriler anında değiştirilebilir.

ARB dosyaları **single source of truth** olmaya devam eder — DB'ye elle yazılmaz.  
Deploy pipeline ARB'ı okuyup DB'ye upsert eder.

### Mimari

```
ARB dosyaları (5 dil, git'te)
        │  [deploy: python3 scripts/sync_translations.py]
        ▼
translations(key, lang, value)   — PostgreSQL
        │  GET /api/i18n/{lang}  — Redis cache 1h
        ▼
LocalizationService              — Flutter, Hive cache 24h
        │  ref.watch(localizationProvider)
        ▼
loc.t('key') / loc.tOr('key', fallback)
```

---

### 1.1 Veritabanı

```sql
translations(key VARCHAR(200), lang VARCHAR(10), value TEXT, PRIMARY KEY (key, lang))
```

Key namespace'leri:

| Prefix | Örnek | Kaynak |
|--------|-------|--------|
| *(yok)* | `acceptRequest` | ARB kaynaklı |
| `subcat_` | `subcat_automobile` | Alt kategori isimleri |
| `opt_` | `opt_white`, `opt_gasoline` | Field option label'ları |
| `extraField_` | `extraField_brand` | Extra field label'ları |

---

### 1.2 Backend API

`GET /api/i18n/{lang}` → flat JSON  
`GET /api/i18n/{lang}/version` → MD5 hash (stale check için)

Desteklenen diller: `tr`, `en`, `ar`, `ru`  
Geçersiz lang → `BadRequestException(code="UNSUPPORTED_LANGUAGE")`

---

### 1.3 Flutter: LocalizationService

**Dosya:** `mobile/lib/services/localization_service.dart`

```dart
final localizationProvider =
    StateNotifierProvider<LocalizationService, TranslationPack>(...);
```

`TranslationPack` — iki metod:

```dart
loc.t('fieldCategory')                              // basit key
loc.t('tuciSpent', {'count': n.toString()})         // parametre interpolasyonu
loc.tOr('opt_bmw', 'BMW')                           // key yoksa fallback
```

Cache katmanları:
1. Hive `i18n_cache` box — açılışta anında yüklenir
2. 24h stale check — arka planda `/version` ile MD5 karşılaştırır, farklıysa yeniden çeker
3. Dil değişiminde otomatik yükleme

---

### 1.4 Widget Dönüşüm Pattern'i

```dart
// ÖNCE
class MyScreen extends StatefulWidget { ... }
class _MyScreenState extends State<MyScreen> { ... }

// SONRA
class MyScreen extends ConsumerStatefulWidget { ... }
class _MyScreenState extends ConsumerState<MyScreen> { ... }
```

```dart
// build() içinde — reaktif, dil değişince rebuild tetikler
final loc = ref.watch(localizationProvider);

// async metodlarda — sadece snapshot alır, rebuild tetiklemez
final loc = ref.read(localizationProvider);
```

```dart
// l.xxx  →  loc.t('xxx')
// l.xxx(param)  →  loc.t('xxx', {'param': value.toString()})
```

İç `StatelessWidget`'lar için iki seçenek:
- `ConsumerWidget`'a çevir ve `ref.watch(localizationProvider)` kullan
- Veya parent'tan `loc` parametresi olarak aşağı geçir (daha az değişiklik)

**Kaldırılacaklar:**
- `import '...app_localizations.dart'` — sil
- `import '...field_labels.dart'` — sil
- `final l = AppLocalizations.of(context)!;` — sil

---

### 1.5 Option / Subcategory / Field Label Pattern'leri

```dart
// Option label (dropdown, multiselect)
Text(loc.tOr('opt_${o.value}', o.label))   // opt_white → "White", yoksa o.label

// Subcategory label
loc.tOr('subcat_${s.$1}', s.$2)            // 47-case switch artık gerekmiyor

// Extra field label
loc.t(f.labelKey)                           // f.labelKey zaten "extraField_brand" formatında
```

---

### 1.6 ARB Codegen Tamamen Kaldırıldı — ARB Tek Kaynak

`flutter gen-l10n` pipeline'ı tamamen kaldırıldı. Flutter uygulaması artık hiçbir noktada `AppLocalizations` import etmez.

**Silinen dosyalar:**
- `mobile/l10n.yaml` — codegen config
- `mobile/lib/l10n/app_localizations*.dart` — tüm generated Dart dosyaları
- `mobile/lib/utils/field_labels.dart` — dead code (subcatLabel, AppLocalizations bağımlıydı)
- `pubspec.yaml`'dan `generate: true` kaldırıldı

**`main.dart` değişikliği:**
```dart
// Önce (AppLocalizations delegate):
localizationsDelegates: AppLocalizations.localizationsDelegates,
supportedLocales: AppLocalizations.supportedLocales,

// Sonra (global delegates — RTL/AR desteği korundu):
localizationsDelegates: const [
  GlobalMaterialLocalizations.delegate,
  GlobalWidgetsLocalizations.delegate,
  GlobalCupertinoLocalizations.delegate,
],
supportedLocales: const [Locale('tr'), Locale('en'), Locale('ar'), Locale('ru')],
```

**Background isolate pattern** (`push_notification_service.dart`):  
BuildContext olmayan background isolate'lerde `lookupAppLocalizations` yerine:
```dart
await Hive.initFlutter();
await LocalizationService.initBox();
final pack = LocalizationService.readCacheSync(langCode);
pack.t('callVoiceCall');
```
`Hive.initFlutter()` + `initBox()` tekrar çağrısı güvenli — `_box ??=` guard'ı koruyor.

**ARB dosyalarının rolü:** Artık yalnızca `sync_translations.py → DB` zincirinin kaynağı. Uygulama ARB'yi hiç görmez.

> ⚠️ ARB dosyalarını silme — `sync_translations.py` onları okur ve DB'ye sync'ler.

---

### 1.7 OTA Çeviri Güncelleme Akışı

Çeviriyi değiştirmek için:
1. ARB dosyasında güncelle (TR, EN, AR, RU)
2. Commit + push
3. VPS'te deploy: `git pull && python3 scripts/sync_translations.py && sudo systemctl restart teqlif`
4. Bitti — kullanıcılar bir sonraki uygulama açılışında yeni çeviriyi görür

> ⚠️ DB'ye direkt SQL yazmak **artık yasak** — her zaman ARB → deploy pipeline üzerinden git.

---

### 1.8 Dil Değiştirme UX Pattern'i

**Dosyalar:** `mobile/lib/services/localization_service.dart`, `mobile/lib/widgets/language_switch_overlay.dart`, `mobile/lib/screens/auth/login_screen.dart`, `mobile/lib/screens/profile_screen.dart`

**Sorun:** `localeProvider.setLocale()` anında state güncelliyor (toggle hareket ediyor), ama dil paketi henüz yüklenmemişse UI eski dilde kalıyor. Kullanıcı toggle'ın çalıştığını sanıyor, çalışmıyor.

**Karar:** Dil değiştirme UI'dan soyutlandı — `switchLanguage()` başarısız olursa toggle geri döner, `setLocale()` sadece başarı sonrası çağrılır.

```
Kullanıcı toggle'a basar
  → _displayedLang = newLang (optimistik)
  → _isSwitching = true → LanguageSwitchOverlay (blur + spinner)
  → await switchLanguage(newLang)
      ├── true  → setLocale(newLang) + success toast
      └── false → _displayedLang = prevLang (toggle geri) + error toast
```

**`LocalizationService.switchLanguage(lang) → Future<bool>`:**
- Cache'te varsa: anında pack yükle → `return true`
- Cache'te yoksa: `_fetchAndCache()` → başarıda `return true`, hata/timeout → `return false`
- Başarısızda `_currentLang` değişmez — caller UI'ı revert edebilir

**Ekran pattern'i:**
```dart
late String _displayedLang;   // initState: ref.read(localeProvider).languageCode
bool _isSwitching = false;

Future<void> _onLangChange(String newLang) async {
  if (_isSwitching || newLang == _displayedLang) return;
  final prevLang = _displayedLang;
  setState(() { _isSwitching = true; _displayedLang = newLang; });
  final ok = await ref.read(localizationProvider.notifier).switchLanguage(newLang);
  if (!mounted) return;
  if (ok) {
    await ref.read(localeProvider.notifier).setLocale(Locale(newLang));
    setState(() => _isSwitching = false);
    TeqToast.success(ref.read(localizationProvider).t('langSwitchSuccess'));
  } else {
    setState(() { _isSwitching = false; _displayedLang = prevLang; });
    TeqToast.error(ref.read(localizationProvider).t('langSwitchFailed'));
  }
}
```

**`LanguageSwitchOverlay`:** `BackdropFilter` blur + `CircularProgressIndicator`. Scaffold.body'yi sarar — `isVisible: _isSwitching` ile kontrol edilir.

**SegmentedButton:** `selected: {_displayedLang}` — `localeProvider`'a değil lokal state'e bağlı. `setLocale()` başarı sonrası çağrıldığında `localeProvider` listener'ı pack zaten yüklü olduğundan guard'a takılır (`_currentLang == lang && !state.isEmpty`) ve gereksiz reload yapmaz.

**Yeni ARB key'leri:** `langSwitching`, `langSwitchSuccess`, `langSwitchFailed` — 4 dilde.

---

### 1.9 Soğuk Başlatma — Sıfır Flash Garantisi

**Sorun:** `LocalizationService` ve `LocaleNotifier` senkron default değerlerle başlıyordu (boş pack, `'tr'` locale). Async Hive/SharedPreferences okuması bir tick sonra geliyordu — bu tek tick'te `loc.t('key')` → `'key'` dönüyordu.

**Karar:** `main()` içinde `runApp()` öncesi her ikisi de önyüklenir; provider override'larıyla geçilir.

```dart
// main() — initBox() ve prefs zaten hazır
final savedLang = prefs.getString('app_locale_language_code') ?? 'tr';
final initialPack = LocalizationService.readCacheSync(savedLang); // senkron, 0ms

runApp(ProviderScope(
  overrides: [
    localeProvider.overrideWith((ref) => LocaleNotifier(initial: Locale(savedLang))),
    localizationProvider.overrideWith((ref) => LocalizationService(ref, initialPack: initialPack)),
  ],
  child: const TeqlifApp(),
));
```

**`readCacheSync(lang)`:** Hive box `initBox()` sonrası bellekte — `box.get()` O(1) memory lookup, I/O yok, gerçek 0ms.

**`LocaleNotifier(initial:)`:** `initial` verilirse `_loadSavedLocale()` async çağrısı atlanır.

**`LocalizationService(initialPack:)`:** Pack dolu gelirse `load()` atlanır, sadece arka planda `_checkStale()` çalışır.

**İlk kurulum (Hive boş):** `initialPack.isEmpty` → constructor `_fetchAndCache()` başlatır. `SplashScreen` native splash'i pack hazır olmadan kaldırmaz:

```dart
// SplashScreen._boot()
await ProviderScope.containerOf(context, listen: false)
    .read(localizationProvider.notifier)
    .ready                                     // Completer — pack hazırsa anında
    .timeout(const Duration(seconds: 5), onTimeout: () {});
FlutterNativeSplash.remove();                  // Asla key gösterilmez
```

**`LocalizationService.ready`:** Pack ilk kez dolu hale gelince tamamlanan `Completer<void>`. Cache varsa constructor'da anında complete; yoksa `_fetchAndCache()` bitince complete.

---

### 1.10 Login Sonrası Locale Öncelik Kuralı

**Sorun:** Login ekranında kullanıcı dil değiştirdikten sonra login olduğunda, `AuthService.me()` server'dan eski locale'yi (`user.locale`) getirip `setLocaleLocally()` ile ezerek kullanıcının seçimini geri alıyordu.

**Karar:** Kullanıcının login ekranında bilinçli yaptığı seçim, server'da saklı eski değerden önceliklidir.

```dart
// login_screen.dart — _submit()
bool _userChangedLang = false;  // _onLangChange başarı olunca true

// login sonrası:
if (_userChangedLang) {
  // Kullanıcının tercihi kazanır + server'a PATCH ile sync
  ref.read(localeProvider.notifier).setLocale(Locale(_displayedLang)).ignore();
} else {
  // Bilinçli seçim yok — server tercihi geri yüklenir (multi-device sync)
  ref.read(localeProvider.notifier).setLocaleLocally(Locale(user.locale!));
}
```

**Kural:** `setLocale()` = state + SharedPreferences + backend PATCH. `setLocaleLocally()` = state + SharedPreferences, PATCH yok. Login ekranında kullanıcı değiştirmediyse `setLocaleLocally` ile sunucu tercihi uygulanır.

---

## 2. Dinamik Field Konfigürasyonu (Declarative)

### Problem

Form alanları (marka, yıl, renk, vb.) subkategoriye göre değişiyor. Eskiden bu alanları ve seçeneklerini (options) veritabanına eklemek veya sıralarını (position) değiştirmek için her defasında özel Python "seeder" scriptleri (örn: `seed_emlak_listing_types.py`) yazıp DB'ye manuel kayıt atmak zorundaydık. Bu hem hata yapmaya açık hem de takip edilmesi zor bir yöntemdi.

### Karar

**Declarative (Bildirimsel) JSON Mimarisini** benimsedik.  
Tıpkı OTA çevirilerinde (ARB dosyaları) olduğu gibi, **kategori alanlarının (extra fields) Tek Gerçek Kaynağı (Source of Truth) artık repodaki `documents/categorization/*.json` dosyalarıdır.** Veritabanı manuel olarak düzenlenmez; deploy sırasında bir sync scripti JSON'dan okuyup DB'ye yansıtır.

### Mimari

```
documents/categorization/*.json (Tüm alanlar ve seçenekler, git'te)
      │  [deploy: python3 scripts/sync_category_fields.py]
      ▼
category_fields & field_options (PostgreSQL — Upsert & Soft Delete)
      │
      ▼  GET /api/field-config/{subcategory}  [24h server cache, otomatik silinir]
      │
FieldConfigService.getFields(subcategory)  [Flutter, Hive cache]
      │
ExtraFieldDef(key, labelKey, type, options, dependsOn, ...)
      │
_buildExtraField(f, loc)
      │  loc.t(f.labelKey)                    → "Marka", "Yıl", ...
      │  loc.tOr('opt_${o.value}', o.label)  → "Beyaz", "BMW", ...
      ▼
Form widget (TextField / DropdownButton / MultiSelect)
```

---

### 2.1 Veritabanı Şeması

```
category_fields
  id, subcategory, key, label_key, type, required,
  position, unit, depends_on, is_active

field_options
  id, field_id, value, label, parent_option_value, position, is_active
```

**Alan tipleri:** `text` | `number` | `dropdown` | `multiselect`

**`depends_on`** — hangi alanın değerine bağlı olarak gösterileceği (`f.key`'e referans)  
**`parent_option_value`** — koşullu seçenekler için: `NULL` → her zaman göster; `'bmw'` → sadece parent `bmw` seçilince; `'__excl__'` → multiselect'te exclusive seçenek; `'grp:...'` → grup başlığı

---

### 2.2 Translation Key Convention

| Tablo kolonu | Translations key | Örnek |
|---|---|---|
| `category_fields.label_key` | `extraField_brand` | "Marka" / "Brand" |
| `field_options.value` | `opt_${value}` → `opt_white` | "Beyaz" / "White" |
| Subkategori isimleri | `subcat_${key}` → `subcat_automobile` | "Otomobil" |

Flutter tarafı:
```dart
loc.t(f.labelKey)                    // label_key direkt translation key'i
loc.tOr('opt_${o.value}', o.label)  // opt_ prefix; yoksa DB'deki label fallback
```

**`FieldOption.label`** (DB'deki) — OTA key yoksa kullanılan son fallback. Türkçe veya İngilizce olabilir; production'da her zaman OTA key'i tanımla.

---

### 2.3 FieldConfigService — Cache Katmanları

```
1. In-memory (_cache) — uygulama ömrü boyunca, subkategori başına bir kez çekilir
2. Sunucu cache (24h) — field schema değişmez, admin deploy'da invalidate
3. Offline fallback (_fallback) — kSubcategoryFields Dart sabitleri (listing_fields.dart)
```

> ⚠️ DB'ye eklenen yeni alan offline fallback'te görünmez — bu kabul edilmiş bir trade-off.

---

### 2.4 Yeni Field veya Subkategori Ekleme

1. `category_fields` tablosuna satır ekle (`key`, `label_key`, `type`, `required`, `position`, `subcategory`)
2. Varsa seçenekleri `field_options` tablosuna ekle (`value`, `label`, `field_id`)
3. ARB dosyalarına label_key'i ekle (TR, EN, AR, RU):
   ```
   "extraField_brand": "Marka"   // TR
   "opt_bmw": "BMW"              // tek format, tüm dillerde aynı value
   ```
4. Deploy: `git pull && python3 scripts/sync_translations.py && sudo systemctl restart teqlif`
5. Uygulama güncellemesi **gerekmez** — Flutter `FieldConfigService.getFields()` ve `loc.t()` ile her şeyi dinamik alır

---

### 2.5 Flutter Render Flow

**Dosya:** `mobile/lib/utils/listing_fields.dart` (tipler) + `mobile/lib/services/field_config_service.dart`

```dart
// Subkategori seçilince
Future<void> _updateExtraFields(String subcategoryKey) async {
  final fields = await FieldConfigService.getFields(subcategoryKey);
  setState(() => _currentFields = fields);
}

// Her alan için widget
Widget _buildExtraField(ExtraFieldDef f, TranslationPack loc) {
  final label = loc.t(f.labelKey);               // OTA label

  if (f.dependsOn != null) {                     // koşullu alan
    final parentVal = _extraValues[f.dependsOn!];
    options = f.conditionalOptions?[parentVal] ?? [];
  }

  return switch (f.type) {
    ExtraFieldType.dropdown    => ...,            // loc.tOr('opt_${o.value}', o.label)
    ExtraFieldType.multiselect => ...,
    ExtraFieldType.number      => ...,
    ExtraFieldType.text        => ...,
  };
}
```

---

## 3. Merkezi Error Handling

### Problem

Uygulama genelinde üç farklı error entry point vardı:
- `showErrorSnackbar(context, e)` — context gerektiriyor, AppLocalizations kulllanıyor
- `ErrorDisplay.fromException(context, e)` — context gerektiriyor, sealed class type dispatch
- `handleError(e, loc)` — pilot ekranda OTA ile yazıldı

### Karar

Tek entry point: `handleError(error, TranslationPack loc)` — context yok, BuildContext yok.  
Tüm hata akışı buradan geçer.

### Mimari

```
catch (e) {
  handleError(e, ref.read(localizationProvider));   // her ekranda, her catch bloğunda
}
```

```
handleError(error, loc)
  ├── 401?  →  AuthService.authFailedStream.add(null)  →  return (toast yok)
  │             main_screen bunu dinler → logout + /login
  │
  ├── message = ErrorMapper.toMessage(error, loc)
  │             ├── NetworkException      → loc.t('errorNetworkMessage')
  │             ├── AppException.code     → switch (RATE_LIMIT_EXCEEDED, INSUFFICIENT_FUNDS, ...)
  │             ├── status >= 500         → loc.t('errorServerBusy')
  │             └── fallback              → loc.t('errorGenericRetry')
  │
  ├── TeqToast.error(message)    ← context yok, navigatorKey kullanır
  │
  └── shouldLog? → LoggerService.captureException(error)
                   shouldLog = true eğer statusCode == 0 veya >= 500
```

---

### 2.1 handleError — Dosya ve İmza

**Dosya:** `mobile/lib/utils/error_helper.dart`

```dart
void handleError(Object error, TranslationPack loc) { ... }
```

`TranslationPack loc` → `ref.read(localizationProvider)` ile alınır (async context'te `ref.read`, build'de `ref.watch`).

---

### 2.2 ErrorMapper — Bilinen Hata Kodları

**Dosya:** `mobile/lib/core/error_mapper.dart`

Yeni bir backend hata kodu geldiğinde buraya ekle:

```dart
case 'YENI_KOD': return loc.t('yeniLokKey');
```

Bilinen kodlar: `RATE_LIMIT_EXCEEDED`, `FORBIDDEN`, `CAPTCHA_FAILED`, `CONTENT_POLICY_VIOLATION`,
`PROVINCE_REQUIRED`, `INVALID_CONDITION`, `INVALID_PRICE`, `LISTING_TITLE_REQUIRED`,
`INSUFFICIENT_FUNDS_PRO`, `INSUFFICIENT_FUNDS_STD`, `AI_SERVICE_BUSY`, `AI_SERVICE_TIMEOUT`

---

### 2.3 TeqToast — Context-free Toast

**Dosya:** `mobile/lib/ui_library/components/overlays/teq_toast.dart`

```dart
TeqToast.error(message)    // kırmızı
TeqToast.success(message)  // yeşil
TeqToast.warning(message)  // sarı
TeqToast.info(message)     // mavi
```

- `main.dart`'ta `TeqToast.init(TeqlifApp.navigatorKey)` ile initialize edilmiş
- Yeni toast eskisini anında replace eder
- 3.5 saniye sonra otomatik kapanır
- Aşağı sürükleyince kapanır (swipe-to-dismiss)

---

### 2.4 Form Validasyonu vs API Hatası

**Kural: error location = kullanıcının hatayı nerede düzeltebileceği**

```
Form validator (Flutter FormField)
  → Field altında inline hata
  → handleError ÇAĞRILMAZ

API catch bloğu (network'e giden istek başarısız oldu)
  → handleError(e, loc) → Toast
  → Field altında hata GÖSTERİLMEZ
```

**Neden?** Pilot testte doğrulandı: boş başlık → field altında hata (form validator). AI fiyat butonu (API çağrısı) + boş başlık → Toast (backend LISTING_TITLE_REQUIRED döndü). İkisi çakışmaz, farklı katmanlar.

---

### 2.5 Auth Error Akışı (401)

`handleError` 401 aldığında:
1. `AuthService.authFailedStream.add(null)` — sinyal ver
2. `return` — toast gösterme
3. `main_screen._handleAuthFailed()` stream'i dinler → `AuthService.logout()` → `/login`

**Neden direkt navigate etmiyoruz?** `authFailedStream` zaten `api.dart`'ta refresh başarısız olunca da tetikleniyor. Eğer `handleError` da navigate etseydi çift navigation olurdu.

---

### 2.6 Kaldırılacaklar (Ekran migrate edildikçe)

| Ne | Ne Zaman |
|----|----------|
| `showErrorSnackbar(context, e)` → `handleError(e, loc)` | Her ekran migrate edildiğinde |
| `ErrorDisplay.fromException(context, e)` → `handleError(e, loc)` | Her ekran migrate edildiğinde |
| `ErrorDisplay` sınıfı (dosya) | Son ekran migrate edildikten sonra sil |
| `AppError` sealed class (dosya) | `ErrorDisplay` silindikten sonra sil |

> ⚠️ Bu iki dosyayı henüz silme — 5 ekran hâlâ `ErrorDisplay` kullanıyor (forgot_password, login, register, host_stream, swipe_live).

---

### 2.7 TeqSnackBar — TeqToast'ın Thin Wrapper'ı

`TeqSnackBar` doğrudan `TeqToast`'a delege eder — ayrı bir implementasyon değil.

```dart
// İkisi eşdeğerdir:
TeqSnackBar.show(message: loc.t('saveSuccess'), isSuccess: true);
TeqToast.success(loc.t('saveSuccess'));
```

**Ekranlarda ne kullanmalı?**

| Durum | Kullan |
|-------|--------|
| Hata göstermek | `handleError(e, loc)` — ErrorMapper üzerinden |
| Başarı mesajı | `TeqToast.success(msg)` veya `TeqSnackBar.show(isSuccess: true)` |
| Form validasyon hatası | Flutter `FormField` validator → inline, toast değil |

`TeqSnackBar.show()` context almaz, `loc.t()` kullanır — eski context'li SnackBar pattern değil.

**Kaldırılacak:** `showErrorSnackbar(context, e)` — artık gerekmiyor.  
**Kalacak:** `TeqSnackBar.show()` ve `TeqToast.*` — ikisi aynı şey.

---

### 2.8 Result<T> — Err Tipi Değişikliği

`core/result.dart`'taki `Err<T>` değiştirildi:

```dart
// ÖNCE
class Err<T> extends Result<T> {
  final AppError error;  // <-- UI katmanına sıkı bağlıydı
}

// SONRA
class Err<T> extends Result<T> {
  final Object error;    // herhangi bir exception wrapped edilebilir
}
```

`api.dart` de `AppError.from(e)` sarmalamayı bıraktı:

```dart
// ÖNCE: return Err(AppError.from(e));
// SONRA: return Err(e);           — ham exception Err içine girer
```

**Neden?** `handleError(error, loc)` zaten `Object error` kabul eder.  
`ErrorMapper` `AppException`, `DioException`, vs. type dispatch yapar.  
`AppError` ara katman gereksizleşti.

**Servis çağrısında kullanım:**

```dart
final result = await repo.doSomething();
result.when(
  ok: (data) { ... },
  err: (error) => handleError(error, loc),
);
```

---

### 2.9 Çifte Uyarı Orkestrasyonu (Network Errors)

**Kural: Reaktif state varken, Toast susturulur.**

Eğer kullanıcı cihazında internet kesikse, ana ekranlarda `ConnectivityService` üzerinden tetiklenen kalıcı bir `OfflineBanner` görünür (Reaktif State). Aynı esnada arka planda veya kullanıcının tetiklemesiyle fail olan API çağrıları `NetworkException` fırlatır.

Bu gibi durumlarda kullanıcının aynı anda hem kalıcı Banner'ı hem de geçici Toast pop-up'ını (Redundancy) görmemesi için `handleError` içerisine bir susturma (Supression) mekanizması eklenmiştir:

```dart
if (error is NetworkException && !ConnectivityService.isDeviceOnline) {
  // OfflineBanner zaten görünür olduğu için Toast basma
  return;
}
```

Bu sayede, kullanıcının UI üzerinden aynı anda çifte uyarı görmesi engellenmiş ve kullanıcı deneyimi (UX) pürüzsüz hale getirilmiştir. `OfflineBanner` sadece `main_screen.dart` gibi kök (root) yapıların içinde yer alır, sekme içeriklerine (örneğin `live_list_screen`) tekrar tekrar eklenmez.

---

## 3. ML / Analytics / ClickHouse

### 3.1 ClickHouse Schema Değişikliği: ALTER TABLE

**Karar: `ALTER TABLE ... ADD COLUMN` — yeni tablo açma**

ClickHouse MergeTree'de `ADD COLUMN` non-blocking'dir; mevcut satırlar otomatik olarak sütunun default değerini alır (boş string veya 0). Yeni INSERT'ler sütunu doldurur, eski satırlara backfill gerekmez. Geriye dönük uyumluluk korunur.

> Yeni bir ClickHouse sütunu eklemek için yeni tablo açmaya gerek yok. ALTER + default yeterli.

---

### 3.2 user_interests Subcategory Pattern

**Karar: Ayrı tablo değil, aynı tabloda `subcategory IS NULL` / `NOT NULL` ayrımı**

```sql
user_interests(user_id, category, subcategory, score)
-- subcategory IS NULL     → top-level kategori skoru ("arabalar")
-- subcategory IS NOT NULL → alt kategori skoru ("arabalar | sedan")
```

Feed scoring SQL her iki satır tipini birlikte kullanır — top-level affinity ve subcategory affinity ayrı sütunlardan okunur, backward compat korunur. Yeni subcategory sütunu için migration: `aac_user_interests_subcategory`.

---

### 3.3 ML Model Güncellemelerinde Veri Önce Prensibi

**Karar: ClickHouse'da subcategory verisi birikmeden ML modelleri güncellenmez**

ALS / BPR / K-Means'e subcategory feature enjekte etmek için önce 2-4 hafta gerçek kullanıcı sinyali birikmelidir (`user_events.subcategory`, `feed_analytics.listing_subcategory`). Veri olmadan yapılan model güncellemesi mock veriyle overfitting üretir.

**Eğitim frekansları:**
- BPR: haftada 3x (Pazartesi/Çarşamba/Cumartesi)
- K-Means: haftada 2x (Çarşamba/Pazar)
- Feed ALS + SwipeLive ALS: haftada 1x

---

### 3.4 Subcategory Sinyal Akışı

```
Mobile logInteraction(subcategory)
  → /api/analytics/user-events → user_events.subcategory (ClickHouse)
  → Redis flush (5 dk) → user_interests güncelleme

Mobile feed_telemetry(listingSubcategory)
  → /api/analytics/feed-events → feed_analytics.listing_subcategory

worker.py backfill_listing_embeddings
  → _listing_embed_text() = title + description + category + subcategory + extra_fields
  → listings.embedding (pgvector)

BPR / ALS eğitimi
  → subcategory hard-negative örnekleme
  → Redis: bpr:rec:{uid}, feed:als:user_vec:{uid}

feed_queries._score_and_rank()
  → subcat_affinity_expr CASE (top-8 subcategory, ağırlık 0.08)
  → greedy diversity: MAX_PER_SUBCAT=2
```

---

## 5. Async Buton Loading Pattern

### Problem

Bir butona basıldığında network çağrısı tetikleniyorsa (dialog açmadan önce API, form submit, vb.), API yanıtı gelmeden kullanıcı tekrar tıklayabiliyor. Her tıklama ayrı bir coroutine başlatıyor; birden fazla dialog açılıyor veya istek tekrarlıyor.

Manuel çözüm (`_loading` bool + `setState`) her ekranda yeniden yazılması gereken boilerplate üretiyor.

### Karar

İki katmanlı kural:

| Durum | Kullan |
|-------|--------|
| Yalnızca "çift tıklamayı önle" gerekiyor | `TeqAsyncButton` |
| Loading state başka widget'larda da görünüyorsa **veya** yaşam süresi tek build'i aşıyorsa (cooldown, timer) | `TeqButton` + provider state (`isLoading: notifier.isSending`) |

### TeqAsyncButton

**Dosya:** `mobile/lib/ui_library/components/buttons/teq_async_button.dart`

`onPressed` olarak `Future<void> Function()?` alır. Future süresince butonu otomatik spinner'a alır, çift tıklamayı önler. Future bitince butonu serbest bırakır. Ekranda `_loading` bool veya `setState` yazmaya gerek yok.

```dart
// ÖNCE — ekranda bool + setState
bool _submitLoading = false;

TeqButton(
  onPressed: _submitLoading ? null : () async {
    setState(() => _submitLoading = true);
    try { await _submit(); }
    finally { if (mounted) setState(() => _submitLoading = false); }
  },
  isLoading: _submitLoading,
  text: 'Gönder',
)

// SONRA — TeqAsyncButton
TeqAsyncButton(
  onPressed: _submit,
  text: 'Gönder',
)
```

Props `TeqButton` ile aynıdır (`text`, `type`, `size`, `customColor`, `icon`, `isDisabled`, `isExpanded`). `isLoading` dışarıdan geçilmez — buton kendi yönetir.

### Provider state ne zaman gerekli?

`isMassNotifSending` (Toplu Kitle Bildirimi) örneği:
- Cooldown sayacı başka bir widget'ta da gösteriliyor
- Sealed class state (`MassNotifAvailable`, `MassNotifCooldownActive`) provider'da tutuluyor
- Loading state bir timer ile güncelleniyor — widget build döngüsünü aşıyor

Bu durumlarda `TeqButton(isLoading: ref.watch(...).isSending, onPressed: isSending ? null : handler)` pattern'i korunur.

---

## 6. Deploy Pipeline

### Standart Deploy Komutu

(`/var/www/teqlif.com/backend/` dizininden)

```bash
git pull && python3 scripts/sync_translations.py && sudo systemctl restart teqlif
```

### Migration Varsa

```bash
git pull && alembic upgrade head && python3 scripts/sync_translations.py && sudo systemctl restart teqlif
```

### sync_translations.py Ne Yapar?

- 4 ARB dosyasını okur
- `translations` tablosuna UPSERT eder (7100+ satır)
- Redis `i18n:*` cache'lerini temizler
- Kaç key sync'lendiğini rapor eder

### Backend Error Response Formatı

Tüm hatalar standart JSON formatında döner:

```json
{ "success": false, "error": { "code": "HATA_KODU", "message": "Lokalize mesaj" } }
```

- `AppException` subclass'ları → `app_exception_handler` → doğru `code` ile format
- Düz `HTTPException` → `http_exception_handler` → `code` = `HTTP_{status}` (kaçınılmalı)
- **Kural:** Yeni backend hataları için her zaman `AppException` subclass kullan, düz `HTTPException` yazma

---

## 7. Ekran Migration Checklist

Bir ekranı refactor ederken sırayla bu adımları uygula.

### 4.1 OTA Localization

- [ ] `class MyScreen extends ConsumerStatefulWidget`
- [ ] `class _MyState extends ConsumerState<MyScreen>`
- [ ] `build()` başına `final loc = ref.watch(localizationProvider);` ekle
- [ ] `async` metodlarda `final loc = ref.read(localizationProvider);` kullan
- [ ] `import '...app_localizations.dart'` sil
- [ ] `import '...field_labels.dart'` sil (varsa)
- [ ] `final l = AppLocalizations.of(context)!` sil
- [ ] `l.xxx` → `loc.t('xxx')` (tüm occurrences)
- [ ] `l.xxx(param)` → `loc.t('xxx', {'param': value.toString()})`
- [ ] Option label: `o.label` → `loc.tOr('opt_${o.value}', o.label)`
- [ ] Subcategory label: `subcatLabel(...)` → `loc.tOr('subcat_${s.$1}', s.$2)`
- [ ] Extra field label: `_extraFieldLabel(f.labelKey, l)` → `loc.t(f.labelKey)`
- [ ] İç widget'lar: `ConsumerWidget`'a çevir veya `loc` parametresi geç

### 4.2 Error Handling

- [ ] `showErrorSnackbar(context, e)` → `handleError(e, ref.read(localizationProvider))`
- [ ] `ErrorDisplay.fromException(context, e)` → `handleError(e, ref.read(localizationProvider))`
- [ ] `ErrorDisplay.show(context, appError)` → `handleError(e, ref.read(localizationProvider))`
- [ ] Ekran-spesifik `_mapError()` / `_extractMessage()` metodları → sil
- [ ] `import '...error_display.dart'` → sil
- [ ] `import '...app_error.dart'` → sil
- [ ] `import '...error_helper.dart'` ekle (handleError için)

### 4.3 Async Buton

- [ ] Network veya async iş tetikleyen butonlar `TeqAsyncButton` kullanıyor mu?
- [ ] Ekranda `_xxxLoading` bool + `setState(() => _xxxLoading = ...)` varsa → `TeqAsyncButton`'a migrate et
- [ ] Provider state'e bağlı loading (`isLoading: ref.watch(...).isSending`) gereken durumlarda `TeqButton` korunuyor

### 4.4 Son Kontroller

- [ ] `dart analyze` → 0 error, 0 warning
- [ ] Cihazda 5 dil test: TR / EN / AR / RU / DE
- [ ] Error senaryosu test: network hatası veya API hatası → Toast görünmeli
- [ ] `Result<T>` kullanan servis çağrıları varsa: `Err(:final error)` → `handleError(error, loc)`

---

## Hızlı Başvuru

```dart
// Localization — build()
final loc = ref.watch(localizationProvider);

// Localization — async metod
final loc = ref.read(localizationProvider);

// Error handling — her catch bloğu
} catch (e) {
  handleError(e, ref.read(localizationProvider));
}

// Option label
loc.tOr('opt_${option.value}', option.label)

// Param ile key
loc.t('errorWithCount', {'count': n.toString()})
```

---

## 8. UI ve State Management Mimarisi (MVVM)

Flutter tarafında yeni geliştirilen veya refactor edilen karmaşık ekranlarda (iş mantığının UI ile iç içe geçtiği "Fat View" durumlarında) **MVVM (Model-View-ViewModel)** yaklaşımı uygulanacaktır.

- **Model:** API'den dönen veri yapıları (DTO, Entity) ve repository metodlarıdır.
- **ViewModel (Riverpod `AsyncNotifier` veya `Notifier`):** Sayfanın iş mantığını, API çağrılarını, veri manipülasyonunu ve state yönetimini üstlenir.
  - UI (Widget ağacı) veya `BuildContext` hakkında hiçbir şey bilmemelidir.
  - Sayfanın güncel durumunu (`loading`, `data`, `error` veya state class) kapsüller (encapsulate) ve dışarıya sunar.
- **View (Screen):** Sadece UI çizimi (render) yapar. 
  - `ref.watch(myViewModelProvider)` kullanarak ViewModel'deki duruma (state) göre ekranda ne gösterileceğine (loading spinner, list, error vs.) karar verir.
  - `setState` kullanımından olabildiğince kaçınılmalıdır. Tüm işlevler (butona basılması, pull-to-refresh vb.) doğrudan ViewModel üzerindeki metodlara yönlendirilir (Örn: `ref.read(myViewModelProvider.notifier).fetchData()`).

**`ChangeNotifier` + Navigation Callback Pattern (bc6998ff):**  
`BuildContext` tutamayan ViewModel'lerin navigasyon tetiklemesi gerektiğinde:
1. ViewModel'de `VoidCallback? onNavigateHome` gibi opsiyonel callback field'ları tanımlanır.
2. View `initState`'te bu callback'leri set eder (`_vm.onNavigateToReport = (id, title) { ... }`).
3. ViewModel callback'leri `null` guard ile çağırır; View navigate eder.
4. `ChangeNotifierProvider.autoDispose` ile ViewModel, ekran pop edilince otomatik dispose olur.

**Neden MVVM?**
`messages_screen.dart` ve `profile_screen.dart` gibi karmaşık sayfalardaki iş mantığı Widget'lardan soyutlandığında; kod temizleşir, sayfalar hafifler, test edilebilirlik artar ve aynı state başka widget'lar tarafından da kolaylıkla tüketilebilir hale gelir.

---

## 8. Kategori `is_listable` Flag

### Problem

`chat` gibi bazı ana kategoriler yalnızca canlı yayın / stream sistemi içinde anlam taşır; hiçbir ilan bu kategoriye bağlanamaz. Eski yaklaşımda bu kategori filtre ekranında görünüyor ve kullanıcının seçmesi halinde anlamsız boş sonuçlar üretiyordu.

### Alternatifler Değerlendirildi

| Yaklaşım | Avantaj | Dezavantaj |
|---|---|---|
| Flutter'da sabit slug filtresi (`where key != 'chat'`) | Tek satır, anlık | Yeni sistem kategorisi geldiğinde koda dokunmak şart |
| DB'de `is_listable` flag | Kod değişikliği gerekmez, server-driven | Küçük bir migration gerektirir |

### Karar

`categories` tablosuna `is_listable BOOLEAN NOT NULL DEFAULT TRUE` sütunu eklendi. Yalnızca ilan bağlanamayacak sistem kategorileri `FALSE` yapılır; bu sayede Flutter tarafında hiçbir slug sabit kodlanmaz.

### Uygulama

- **Migration:** `zzzze_add_is_listable_to_categories.py` — sütunu ekler, `chat` kategorisini `FALSE` yapar.
- **Backend:** `category.py` modeli + `/api/catalog` response'u `is_listable` alanını içerir.
- **Flutter:** `CatalogCategory.isListable` alanı; `TeqFilterSheet` dropdown'u `where((c) => c.isListable)` ile filtreler.

### Kural

Gelecekte ilan bağlanamayan yeni bir sistem kategorisi eklendiğinde **kod değişikliği gerekmez.** Yalnızca DB'de `UPDATE categories SET is_listable = FALSE WHERE key = 'yeni_kategori'` çalıştırmak yeterlidir.

---

## 9. Cache Taksonomisi ve Schema-Versioned İnvalidasyon

### Problem

Sistemde çok sayıda farklı doğaya sahip veri cacheleniyordu (fastapi-cache, manuel redis set/zadd, arq vb.). "Servis yeniden başlatıldığında hangi cache silinmeli?" sorusu sürekli karışıklık yaratıyor, yanlışlıkla silinen pahalı cache'ler veya silinmediği için eski kalan statik veriler (`/api/catalog`, `/api/cities` gibi) hatalara yol açıyordu.

### Karar

"Restart'ta ne silinsin?" sorusunun yanlış olduğu, doğru sorunun "Bu veriyi ne tetiklemeli?" olduğuna karar verildi. Sistemdeki tüm cache'ler 5 kategoriye ayrıldı:

1. **SCHEMA_VERSIONED:** Verinin şeması değiştiğinde geçerliliğini yitiren statik veriler. (Catalog, Cities, Fields). Migration ile tetiklenir.
2. **ALGORITHMIC:** Üretilmesi pahalı, periyodik veya olay bazlı güncellenen veriler. Kendi TTL'i ve cron'u vardır. (Trending, Feed).
3. **LIFECYCLE:** Stream veya Auction gibi bir olayın yaşam döngüsüne bağlı veriler. Olayın bitişiyle tetiklenir.
4. **SECURITY_CRITICAL:** Oturum, rate limit gibi güvenlikle veya maddi süreçlerle (Ad Campaign) ilgili veriler. Asla müdahale edilmez.
5. **EPHEMERAL:** Kısa TTL'li geçici veriler.

### Uygulama (Schema-Versioned)

- Redis'te `schema:static_version` adında bir anahtar tutulur.
- FastAPI uygulaması ayağa kalktığında (`init_schema_version()`) bu değeri okur.
- Statik verileri dönen endpoint'ler (`/api/catalog`, `/api/cities`, vs.) `fastapi-cache` key'ini üretirken bu versiyonu namespace olarak ekler (örn: `teqlif:cache:schema:v2:/api/catalog`).
- Veritabanında (Alembic migration) bu verileri değiştiren bir şema güncellemesi yapıldığında `bump_schema_version()` çağrılır. Versiyon 3 olur.
- Yeni gelen API istekleri "v3" aradığı için cache miss olur ve taze veriyi çeker. Eski "v2" verileri TTL (86400) süresince eriyip kaybolur. Manuel hiçbir cache temizleme (örn: `redis-cli DEL`) komutuna gerek kalmaz.

### Kural

Veritabanı şemasını (özellikle `catalog`, `cities` veya `field_config` etkileyen) değiştiren bir migration yazıldığında, mutlaka `upgrade()` ve `downgrade()` metodlarının en sonuna `bump_schema_version()` eklenmelidir.

---

## 10. Commerce WS Altyapısı — `StreamCommerceNotifier<S>`

### Problem

Auction ve Direct Sale sistemlerinin her ikisi de aynı WS kanalını (`/auction/{id}/ws`) kullanıyor; ancak WS bağlantısı, heartbeat ve exponential backoff reconnect mantığı iki ayrı notifier'da (~80 satır) neredeyse birebir kopyalanmış durumda. Her bug veya iyileştirme iki yerde ayrı ayrı düzeltilmek zorunda.

Ek olarak, `auction.py` router doğrudan `direct_sale_redis` domain'ini import ediyordu — Router → Domain Use Case bağımlılığı, Dependency Rule ihlali.

### Karar

**`StreamCommerceNotifier<S>`** abstract base class oluşturuldu. Tüm commerce ViewModel'leri bu class'ı extend eder.

```
StreamCommerceNotifier<S>          ← WS bağlantısı, heartbeat, reconnect, dispose
    ├── AuctionNotifier             ← auction domain logic + onCommerceEvent()
    └── DirectSaleHostNotifier     ← direct sale domain logic + onCommerceEvent()
```

### Kural

**WS altyapısı:** `_channel`, `_sub`, `_heartbeat`, `_connect()`, `_scheduleReconnect()`, `dispose()` yalnızca base class'ta bulunur. Notifier'larda bu kod bloklarına yer yoktur.

**Domain ayrımı:** Alt sınıf `onCommerceEvent(type, json)` metodunu implement eder. Kendi domain'iyle ilgili olmayan event tiplerini `return` ile atar.

**Viewer notifier istisnası:** `DirectSaleViewerNotifier` bu class'ı extend etmez. Viewer tarafı WS bağlantısı açmaz; state'i `DirectSaleHostNotifier`'dan (veya auction notifier üzerinden gelen event'lerden) okur. İkinci bir WS bağlantısı açılması veri tutarsızlığına ve gereksiz kaynak kullanımına yol açar.

**Router temizliği:** WS bağlantısında başlangıç state snapshot'ı `get_stream_commerce_snapshot(stream_id)` use-case fonksiyonu üzerinden alınır. Router hiçbir domain katmanına doğrudan bağımlı değildir.

### 3. Commerce Tipi Eklemek

Flash Sale veya benzeri yeni bir commerce tipi eklemek şu adımlara indirgenir:

**Backend:**
1. `flash_sale_redis.py` — state yönetimi
2. `flash_sale_commands.py` — iş mantığı
3. `commerce_snapshot.py` — flash sale state'ini snapshot'a ekle
4. `commerce_outbox.py` — flash sale event'lerini outbox'a kaydet

**Flutter:**
1. `FlashSaleState` model
2. `FlashSaleNotifier extends StreamCommerceNotifier<FlashSaleState>` — sadece `onCommerceEvent` implement edilir
3. `FlashSalePanel` widget — pure view
4. `CommercePanelWrapper._CommerceMode` enum'una `flashSale` değeri ekle
5. `_resolveMode()` ve `_forceFlashSale` bayrağı ekle

WS altyapısına, router'a veya outbox'ın temel mekanizmasına dokunulmaz.

**Referans:** `documents/commerce/PLAN.md`

---

## 11. Media Pipeline — MediaCompressor

**Referans:** `documents/medium/V2.0/plan.md`  
**Paket:** `ffmpeg_kit_flutter_min` — `video_compress` ve `flutter_image_compress` tamamen kaldırıldı.

### Temel kural

Tüm medya (ses, video, fotoğraf) upload öncesi `MediaCompressor.compress()` üzerinden geçer. İstisnalar yalnızca in-memory capture'lar (`RepaintBoundary.toImage()`).

### Flutter tarafı

**`MediaCompressor`** — `mobile/lib/services/media_compressor.dart`
- Statik class, DI yok.
- `compress(inputPath, MediaCompressType, {onProgress?})` → `CompressedMedia` (bytes + meta)
- Hata: `throw` — caller `handleError(e, loc)` ile yakalar. İptal: `MediaCompressCancelledException` → sessiz return (toast yok).
- `static cancel()` → `_currentSession?.cancel()`. Aynı anda tek session çalışır.
- Output temp dosyasını kendisi siler; caller bytes alır, path almaz.

**Progress state** — `compressionProgressProvider` (`StateProvider<double?>`)
- `null` = sıkıştırma yok, `0.0–1.0` = devam ediyor.
- ViewModel veya Fat View `onProgress` callback'te bu provider'ı günceller.
- `finally` bloğu her zaman `null`'a döndürür.

**`MediaCompressType`** enum: `voice | dmVideo | dmPhoto | listingPhoto | listingVideo | storyPhoto | storyVideo`

### Backend tarafı

**MIME validation** — `media_processor.py` → `VoiceProcessor._ALLOWED_CT`  
Opus `OggS` magic bytes ile otomatik yakalanır; `audio/opus` MIME fallback için `_ALLOWED_CT`'de tutulur.

**İlan videosu upload** — `upload.py` → `_process_listing_video`  
Client CRF23 1080p sıkıştırdığı için backend sadece remux + faststart yapar (`-c:v copy`). Re-encode yok.

**Limitler** (`media_limits.py`):

| Sabit | Değer |
|-------|-------|
| `VOICE_MAX_SECS` | 600 sn |
| `VOICE_MAX_BYTES` | 2 MB |
| `VIDEO_MAX_SECS` | 90 sn |
| `VIDEO_MAX_BYTES` | 30 MB |
| `LISTING_VIDEO_MAX_SECS` | 60 sn |
| `LISTING_VIDEO_MAX_BYTES` | 50 MB |

---

## 12. DNS ve Cloudflare Yapılandırması (V2.1)

### Trafik Akışı

V2.1'de gateway kaldırıldı. Her domain doğrudan hedef node'a işaret eder.

```
Kullanıcı → Cloudflare Edge → node1 (prod) veya node5 (staging)
```

### Cloudflare DNS Kayıtları

| Subdomain | Tip | IP / Hedef | CF Proxy | Node |
|-----------|-----|-----------|----------|------|
| `teqlif.com` | A | 193.70.46.74 | Proxied | node1 |
| `www.teqlif.com` | CNAME | teqlif.com | Proxied | node1 |
| `api.teqlif.com` | A | 193.70.46.74 | Proxied | node1 |
| `uploads.teqlif.com` | A | 193.70.46.74 | DNS only | node1 (MinIO) |
| `staging.teqlif.com` | A | 45.146.252.165 | Proxied | node5 |
| `api-staging.teqlif.com` | A | 45.146.252.165 | Proxied | node5 |
| `staging.uploads.teqlif.com` | A | 45.146.252.165 | DNS only | node5 (MinIO staging) |
| `live-staging.teqlif.com` | A | 45.146.252.165 | DNS only | node5 (LiveKit + TURN staging) |
| `live1.teqlif.com` | A | 135.125.175.223 | DNS only | node4 (LiveKit) |
| `live2.teqlif.com` | A | 51.75.74.124 | DNS only | node3 (LiveKit) |
| `tracking.teqlif.com` | A | 51.91.14.87 | DNS only | nodeData (teqlif-tracking ingestion) |
| `stream3.teqlif.com` | A | 51.75.74.124 | DNS only | node3 (TURN/STUN) |
| `stream4.teqlif.com` | A | 135.125.175.223 | DNS only | node4 (TURN/STUN) |

### Proxy Kararı

- **Proxied:** Web (HTTP/HTTPS) trafiği — Cloudflare WAF, DDoS koruması ve SSL termination sağlar. Origin HTTP alır (port 80).
- **DNS only:** LiveKit, MinIO ve TURN/STUN — UDP/WebRTC/WebSocket trafiği doğrudan IP'ye gider; Cloudflare proxy bu protokollerle uyumlu değil.

### nginx Yapılandırması (V2.1)

**node1** (`deploy/scale/V2.1/node1/resources/nginx/`):
- `cloudflare-real-ip.conf` — CF edge IP bloklarından gerçek istemci IP'sini çeker
- `teqlif.com.conf` — `teqlif.com`, `www.teqlif.com`, `api.teqlif.com` → `127.0.0.1:8000` (prod FastAPI)

**node5** (`deploy/scale/V2.1/node5/resources/nginx/`):
- `cloudflare-real-ip.conf` — aynı CF IP blokları
- `teqlif-staging.conf` — `staging.teqlif.com`, `api-staging.teqlif.com` → `10.10.0.5:8000` (staging FastAPI, WireGuard IP); `live-staging.teqlif.com` → `127.0.0.1:7890` (LiveKit staging, DNS only, Let's Encrypt); `staging.uploads.teqlif.com` → `127.0.0.1:9100` (MinIO staging, DNS only, Let's Encrypt)
- **TURN staging:** `live-staging.teqlif.com:5349/tcp + 3478/udp`, relay `55000-60000/udp` — DNS only, Let's Encrypt cert, UFW açık

### Kural

- `api.teqlif.com/` → `302 https://teqlif.com` (API root web'e yönlenir)
- `api-staging.teqlif.com/` → `302 https://staging.teqlif.com`
- `uploads.*` subdomain'leri nginx'e gelmez — MinIO presigned URL pattern ile direkt erişilir
- Her nginx server block `include /etc/nginx/cloudflare-real-ip.conf;` içermeli — aksi hâlde `$remote_addr` CF edge IP olur

---

## 13. Bir İş Nasıl Yapılır (Development Workflow)

**Temel ilkeler:** Clean architecture, clean code, bu dosyadaki kararlara uyum.  
Her değişiklik öncesinde `teqlif_architectural_decisions.md` okunur.

### Adımlar

1. **Local geliştirme** — Mac'te clean code, clean architecture ve bu dosyadaki kararlara uygun kod yazılır
2. **`git push`** — Mac'ten GitHub'a push edilir
3. **`git pull` (node'da)** — İlgili node'da `git pull` çalıştırılır (git kullanıcısı zaten tanımlı, `sudo` gerekmez)
4. **Config ayarı** — Gerekirse node'da `.env` veya sistem konfigürasyonu düzenlenir (`ssh nodex` ile direkt)
5. **Canlı log izleme** — `sudo journalctl -u <servis> -f` ile loglar izlenir; hata varsa adım 1'e dön
6. **Test onayı** — Kullanıcıdan test onayı alınır
7. **Dokümantasyon** — Yapılan değişiklik bu dosyaya veya ilgili `documents/` dosyasına commit numarasıyla kaydedilir
8. **Node izleme** — Bir süre node hataları gözlemlenir; hata varsa adım 1'e dön
9. **Sistem Mimarisi Güncellemesi** — `teqlif/deploy/scale/` dizini altında yapılanlar ile ilgili güncelleme yapılır
10. **Cleanup** — Geçici dosyalar, test verileri temizlenir; iş tamamlandı

### Servis restart

```bash
sudo teqlif-restart          # node'u otomatik algılar, git pull + pip sync + restart
sudo teqlif-restart --livekit  # node3/node4: LiveKit'i de yeniden başlatır
```

`teqlif-restart` sırası: git pull (tucibeyin kullanıcısıyla) → requirements değişmişse pip install → alembic upgrade head → sync_main.py → servis restart → son loglar.

Servis dosyasında (`teqlif.service`, `teqlif-staging.service`) `ExecStartPre=alembic upgrade head` tanımlıdır — crash restart veya `git pull` sonrası `teqlif-restart` atlandığında migration otomatik uygulanır (head'deyse no-op). `teqlif-restart`'ın kendi alembic adımını kaldırmak **yasak**: `sync_main.py` migration'dan sonra çalışması gerekir.

### Tüm Node'larda Toplu Güncelleme

```bash
for node in node1 node3 node4 node5 node6 node101 nodeMonitor nodeData; do
  ssh $node "sudo -n teqlif-restart 2>&1 | tail -5" &
done
wait
```

| Node | WG IP | Rol | Servis |
|------|-------|-----|--------|
| node1 | 10.10.0.1 | Core — PG, Redis, MinIO, App | `teqlif.service` |
| node2 | 10.10.0.2 | Backup + Mail | `teqlif-agent` |
| node3 | 10.10.0.3 | LiveKit Streaming #1 | `teqlif-agent`, `livekit` |
| node4 | 10.10.0.4 | LiveKit Streaming #2 | `teqlif-agent`, `livekit` |
| node5 | 10.10.0.5 | Staging + AI Secondary | `teqlif-staging.service`, `teqlif-ai-proxy.service` |
| node6 | 10.10.0.6 | AI Primary | `teqlif-ai-proxy.service` |
| nodeMonitor | 10.10.0.99 | Merkezi İzleme | `teqlif-agent` |
| node101 | 10.10.0.101 | Offsite Felaket Kurtarma | `teqlif-agent` (restic-rest-server izler) |
| **nodeData** | **10.10.0.10** | **Data Plane — CH (NVMe), teqlif-tracking, Lambda, ML eğitim, batch compute** | **`teqlif-worker` (WorkerSettingsNodeData), `teqlif-tracking`, `teqlif-agent`** |

### Staging vs Prod

| | Prod (node1) | Staging (node5) |
|---|---|---|
| Servis | `teqlif.service` | `teqlif-staging.service` |
| URL | `https://api.teqlif.com` | `https://api-staging.teqlif.com` |
| DB | `teqlif` | `teqlif_staging` |
| MinIO bucket | `teqlif` | `teqlif-staging` |
| Uploads | `https://uploads.teqlif.com` | `https://staging.uploads.teqlif.com` |
| Flutter define | `dart_defines/release.json` | `dart_defines/staging.json` |

### Kurallar

- `git pull` asla `sudo` ile çalıştırılmaz — tucibeyin kullanıcısının SSH key'i var, root'un yok
- Her restart'ta `sync_main.py` otomatik çalışır (kategori, lokasyon, çeviri sync)
- **Servis restart için her zaman `sudo teqlif-restart` kullanılır** — direkt `systemctl restart` asla kullanılmaz; script requirements.txt farkına göre pip sync yapar, direkt restart bunu atlar
- Staging DB'yi sıfırlamak için: `TRUNCATE TABLE users CASCADE;` (ilişkili tüm tablolar temizlenir)
- Staging admin yapmak için: `UPDATE users SET is_admin = true WHERE email = '...';`

---

## 14. Mail Server (Stalwart)

### Problem

Birden fazla domain için (`teqlif.com` vb.) kişisel/kurumsal mail adresleri (`info@`, `support@` vb.) gerekiyor. Ücretli servis kullanılmak istenmiyor; gizlilik ve tam kontrol öncelikli.

### Karar

**Stalwart Mail Server** node2'de self-host edildi.

**Modoboa ve diğer alternatiflere göre avantajları:**
- Tek Rust binary — Postfix + Dovecot + Django + MySQL gibi hareketli parça yok
- `stalwart-cli` ile tam CLI yönetimi, web UI zorunlu değil
- Dahili spam filtresi, ACME, rate limiting — ayrıca servis kurulmuyor
- node2 HDD RAID üzerinde çalışır, mail için yeterli I/O
- 50–100 MB RAM kullanımı (Modoboa ~500 MB)

### Mimari Özeti

```
Stalwart (node2:135.125.223.43)
  ├── SMTP    :25   (MTA-to-MTA)
  ├── Sub     :587  (istemci, STARTTLS)
  ├── Sub     :465  (istemci, TLS)
  ├── IMAP    :993  (istemci okuma, TLS)
  └── Admin   :8080 (WireGuard 10.10.0.2 only)

Depolama: RocksDB + filesystem blobs
TLS: Let's Encrypt ACME (tls-alpn-01)
```

### Yönetim Komutları

```bash
export STALWART_URL=http://10.10.0.2:8080
export STALWART_CREDENTIALS="admin:<SIFRE>"

stalwart-cli domain create yenidomain.com
stalwart-cli dkim generate rsa yenidomain.com mail
stalwart-cli account create info@yenidomain.com --name "Info"
stalwart-cli alias create destek@yenidomain.com info@yenidomain.com
stalwart-cli account list
```

### Config Yönetimi

- Şablon: `deploy/scale/V2.1/node2/resources/stalwart/config.toml` (repoda)
- Çalışan config: `/project/teqlif/config/stalwart/config.toml` (sunucuda)
- Secrets: `/project/teqlif/config/.env.mail` (sunucuda, repoya girmez)
- DKIM anahtarları: `/project/teqlif/config/stalwart/dkim/` (repoya girmez)

### Güvenlik Kuralları

- Admin HTTP portu (8080) dışarıya asla açılmaz — sadece WireGuard
- DKIM anahtarları ve `.env.mail` repoya commit edilmez
- Her yeni domain için SPF + DKIM + DMARC DNS kayıtları zorunlu
- OVH panelinden PTR kaydı `mail.teqlif.com`'a işaret etmeli
- IP reputation monitoring: `mxtoolbox.com/blacklists` ile periyodik kontrol

### Kurulum

```bash
sudo bash /var/www/teqlif.com/deploy/scale/V2.1/node2/resources/stalwart/setup.sh
```

Detaylı kurulum adımları: `deploy/scale/V2.1/documents/01_architecture.md §10`

---

## 15. Webmail (Snappymail)

### Problem

Stalwart Mail Server'ın webadmin arayüzü 443'te çalışıyor; `webmail.teqlif.com` aynı porta yönlendirilirse Stalwart webadmin'i açılır.

### Karar

Snappymail v2.38.2 — PHP-FPM + nginx port 80 üzerinden Cloudflare Flexible SSL ile sunulur.

### Trafik Akışı

```
Kullanıcı → Cloudflare (Proxied, HTTPS)
  → [Configuration Rule: SSL=Flexible]
  → [Origin Rule: port=80]
  → node2: nginx :80 → PHP-FPM → Snappymail
  → Snappymail → Stalwart IMAP :993 (127.0.0.1 via /etc/hosts)
```

### Cloudflare Kuralları (manuel)

| Kural | Tip | Koşul | Değer |
|-------|-----|-------|-------|
| webmail-ssl | Configuration Rule | Hostname = webmail.teqlif.com | SSL: Flexible |
| webmail-port | Origin Rule | Hostname = webmail.teqlif.com | Dest. Port: 80 |

### Kritik: Domain Config `type` Alanı

Snappymail `ConnectionSecurityType`: `SSL=1`, `STARTTLS=2`. Port 993 (IMAPS) ve 465 (SMTPS) implicit TLS olduğundan **`type=1`** kullanılır. `type=2` (STARTTLS) bu portlarda TLS el sıkışması başlamadan plaintext bekler — 60s timeout ile sonuçlanır.

### Hairpin NAT Önlemi

`/etc/hosts` üzerinde `127.0.0.1 mail.teqlif.com` tanımlanır; Snappymail→Stalwart bağlantısı public IP'ye çıkmadan loopback üzerinden gider. PHP-FPM'nin DNS cache'ini temizlemek için `hosts` değişikliğinin ardından `systemctl restart php8.4-fpm` gerekir.

### Kurulum

```bash
sudo bash /var/www/teqlif.com/deploy/scale/V2.1/node2/resources/webmail/setup.sh
```

### Kural

- Snappymail domain config dosyası: `/var/www/webmail/data/_data_/_default_/domains/teqlif.com.json`
- `type` değeri **asla 2 (STARTTLS) yapılmaz**; 993/465 için her zaman `1` (SSL)
- `/etc/hosts` değişikliğinden sonra mutlaka `systemctl restart php8.4-fpm`

---

## 16. SwipeLive UX — Geçiş Animasyonları

### Problem

- Canlı yayına geçişte sadece spinner gösteriliyordu; içerik hakkında bilgi yoktu.
- İlan sayfalarında video yüklenene kadar beyaz flash / ani geçiş oluşuyordu.

### Karar

**Canlı yayın bekleme ekranı (`_buildStreamLoadingScreen`):**
Bağlantı kurulmadan önce `BackdropFilter + ImageFilter.blur` ile bulanık thumbnail arka plan; üstünde host avatar, `@username`, yayın başlığı, kategori rozeti (CategoryService), izleyici sayısı, `liveBadgeLabel` (OTA lokalize) ve ince spinner.

**Fade geçişleri (`AnimatedSwitcher`):**
- Canlı yayın arka planı (`_buildLiveBackground`): `ValueKey` ile keyed widget, 700ms fade — thumbnail → video akışı geçişi
- İlan video/thumbnail (`_buildListingBackground`): 500ms fade — thumbnail varken spinner gizlenir, video hazır olunca fade ile geçer

### Kurallar

- Tüm OTA string'ler `loc.t(key)` ile çekilir; hardcode `'LIVE'` gibi sabit string yasaktır
- Renk sabitleri `withValues(alpha:)` kullanır (`withOpacity` Flutter 3.27+'da deprecated)
- `AnimatedSwitcher` içindeki widget'lar farklı `ValueKey` taşımalı; aksi halde Flutter aynı widget tipi olduğunda geçiş animasyonu tetiklemez
- Kategori label için **`CategoryService.localizedLabelFor(loc, key)`** kullanılır — `labelFor(key, locale:)` API cache'e bağımlıdır, cache dolmamışsa ham key döner ve OTA uyumsuz olur

---

## 17. nodeMonitor — Merkezi İzleme Altyapısı

### Problem

- node2 HDD RAID-1 (~70 MB/s, ~440 IOPS) Prometheus TSDB için kritik yavaştı; write amplification sorunu.
- Monitoring stack node2'de çalışıyorken node2 donanımsal bir sorun yaşarsa hem backup hem izleme aynı anda devre dışı kalıyordu.
- node2 OVH kaynaklı; tek sağlayıcı bağımlılığı azaltmak gerekiyordu.

### Karar

**Ayrı, bağımsız bir VPS** (nodeMonitor — Netcup Karlsruhe DE) üzerinde tüm monitoring stack çalıştırılır:
- Farklı sağlayıcı → provider-level failure izolasyonu
- SSD disk → Prometheus TSDB için yeterli IOPS
- Küçük, ucuz VPS (2GB RAM, 60GB SSD) — monitoring workload için yeterli

### nodeMonitor Teknik Özellikleri

| Özellik | Değer |
|---------|-------|
| WireGuard IP | 10.10.0.99 |
| Public IP | 94.16.105.135 |
| Sağlayıcı | Netcup Karlsruhe DE |
| RAM | 2GB |
| Disk | 60GB SSD |
| OS | Debian 12 Bookworm |
| SSH | 2FA (key + Google Authenticator) |

### Stack Bileşenleri

| Bileşen | Port | Veri Dizini | Config |
|---------|------|-------------|--------|
| Prometheus 2.x | 10.10.0.99:9090 | `/opt/monitor/teqlif/prometheus/data/` | `deploy/.../nodeMonitor/config/teqlif/prometheus.yml` |
| Loki 3.x | 10.10.0.99:3100 | `/opt/monitor/teqlif/loki/data/` | `deploy/.../nodeMonitor/config/teqlif/loki.yml` |
| Alertmanager 0.x | 127.0.0.1:9093 | `/opt/monitor/teqlif/alertmanager/data/` | `/project/teqlif/config/alertmanager.yml` (Telegram token — repoya girmez) |
| Grafana 11.x | 10.10.0.99:3000 | `/opt/monitor/shared/grafana/data/` | `/project/shared/config/grafana.ini` |
| Uptime Kuma | 10.10.0.99:3001 | `/opt/monitor/shared/uptime-kuma/data/` | `/project/shared/config/uptime-kuma.env` |
| MariaDB | 127.0.0.1:3306 | sistem default | Uptime Kuma backend DB |

### node-exporter (Tüm Node'larda)

Her node'da `teqlif-node-exporter.service` (`deploy/scale/V2.1/common/systemd/node-exporter.service`) çalışır:

```ini
ExecStart=/bin/bash -c 'exec /usr/local/bin/node_exporter \
  --web.listen-address=$(ip -4 addr show wg0 | grep -oP "(?<=inet )[\d.]+" | head -1):9100'
```

- WireGuard IP'yi **dinamik** tespit eder — aynı servis dosyası tüm node'larda çalışır
- `wg-quick@wg0.service` gerektir — WG hazır olmadan başlamaz
- UFW: `allow proto tcp from 10.10.0.0/24 to any port 9100` (tüm node'lar)
- node1/node2: `Anywhere on wg0 ALLOW 10.10.0.0/24` stili kural yeterliydi; node3–6 için port 9100'ü explicit açmak gerekti

### Grafana Kritik Notlar

**override.conf zorunlu alanlar:**
```ini
EnvironmentFile=/etc/default/grafana-server        # GF_* env'leri için
cfg:default.paths.bundled_plugins=/usr/share/grafana/plugins-bundled  # Prometheus plugin kaydı
```

`bundled_plugins` path verilmezse Prometheus datasource `Plugin not registered` hatası verir.

**`/etc/grafana/` izin sorunu:** Grafana `grafana` user'ına ait kurulur, `User=tucibeyin` ile çalışınca:
```bash
chmod o+rx /etc/grafana
chmod -R o+rX /etc/grafana/
```

**Grafana provisioning:** Datasource'lar repodaki YAML'dan otomatik yüklenir:
- `deploy/scale/V2.1/nodeMonitor/config/shared/grafana-provisioning/datasources/datasources.yml`
- `grafana.ini` → `provisioning =` bu dizine işaret eder

### Loki Kritik Not

`retention_enabled: true` ise `compactor.delete_request_store: filesystem` **zorunlu** — yoksa Loki başlamaz.

### Alertmanager Konfigürasyonu

`/project/teqlif/config/alertmanager.yml` repoya girmez (Telegram Bot Token içerir). Template:
`deploy/scale/V2.1/nodeMonitor/config/teqlif/alertmanager.yml.template`

### Uptime Kuma — MariaDB Backend

SQLite yerine MariaDB seçildi (gelecekteki multi-project expansion için).

```
DATABASE=mariadb
DB_HOSTNAME=127.0.0.1
DB_PORT=3306
DB_USERNAME=uptime_kuma
DB_NAME=uptime_kuma
DB_PASSWORD=<secret>  → /project/shared/config/uptime-kuma.env
```

**13 Monitör:**

| Grup | Monitor | Tip |
|------|---------|-----|
| Production API | api.teqlif.com/health | HTTP |
| Production API | api.teqlif.com WebSocket | TCP |
| Storage | uploads.teqlif.com/minio/health/live | HTTP |
| Streaming | node3 nginx :443 | TCP |
| Streaming | node4 nginx :443 | TCP |
| Staging | api-staging.teqlif.com/health | HTTP |
| AI Proxy | node6 AI Proxy :8001 | TCP |
| AI Proxy | node5 AI Proxy :8001 | TCP |
| Mail | mail.teqlif.com SMTP :25 | TCP |
| Mail | mail.teqlif.com IMAP :993 | TCP |
| Internal | node1 nginx :80 | TCP |
| Internal | node5 nginx :80 | TCP |
| Internal | nodeMonitor Prometheus :9090 | TCP |

**Not:** node1/node5'te nginx 80→443 redirect yaptığından ve HTTPS sertifikası public IP'ye değil domain'e ait olduğundan, bu node'lar için HTTP yerine TCP Port check kullanılır.

### Kurallar

- Alertmanager config (`alertmanager.yml`) asla repoya commit edilmez — Telegram credentials içerir
- `uptime-kuma.env` ve `grafana.ini` içindeki `admin_password` placeholder kaldığında repoya girmesi sorun olmaz; production değerleri `/project/shared/config/` altında 600 perm ile saklanır
- Monitoring portları (3000, 3001, 3100, 9090, 9093) dışarıya **asla** açılmaz — WireGuard erişim yeterli
- Grafana Node Exporter Full dashboard'u **template variable'ları** (job, instance) ilk açılışta manuel seçilmeli; Grafana 11 URL state'i sonraki açılışlarda korur
- Yeni node eklendiğinde: `prometheus.yml`'a scrape target ekle, node'a `node-exporter.service` kur, `ufw allow port 9100` ver


---

## 18. AI Proxy Mimarisi — Redis Keşfi

### Karar: Statik URL yerine Redis tabanlı servis keşfi

**Durum:** node6 AI Proxy birincil, node5 ikincil olarak `ai_proxy_url` / `ai_proxy_fallback_url` config alanlarıyla tanımlanıyordu. node6'dan AI işleri node5'e taşındı; gelecekte yeni AI node'ları eklenebilir.

**Karar:** `ai_proxy_client.py` Core Redis'teki `edge:metrics:*` anahtarlarını okuyarak sağlıklı AI proxy node'larını keşfeder. Statik config alanları kaldırıldı.

### Keşif Mantığı

```
Core Redis (node1:6379)
  edge:metrics:node5  → { ai_proxy_url, ai_proxy_priority: 10, services.ai_proxy.healthy: true }
  edge:metrics:nodeX  → { ai_proxy_url, ai_proxy_priority: 20, services.ai_proxy.healthy: true }

ai_proxy_client._discover_ai_proxy_urls()
  → healthy node'ları filtrele (services.ai_proxy.healthy == true)
  → ai_proxy_priority ile sırala (küçük = önce)
  → 30 saniyelik in-process cache (Redis yükü minimumda)

generate_via_proxy()
  → her sağlıklı node sırayla denenir
  → tümü erişilemezse lokal llm_service.py'e fallback
```

### Yeni Node Ekleme (Plug & Play)

1. Node'da `teqlif-ai-proxy` ve `teqlif-metrics-agent` servislerini kur
2. `.env.metrics-agent` içinde `NODE_SERVICES=ai_proxy`, `EDGE_AI_PROXY_URL=http://<ip>:8001`, `EDGE_AI_PROXY_PRIORITY=<öncelik>` set et (küçük değer = önce denenir)
3. Servis sağlıklı hale gelince Core Redis'e yazar; `ai_proxy_client` sonraki 30 saniye içinde onu keşfeder
4. `config.py` veya `.env.production` değişikliği gerekmez

### Config Değişiklikleri

- **Kaldırıldı:** `ai_proxy_url`, `ai_proxy_fallback_url` (`config.py`)
- **Korundu:** `ai_proxy_internal_token` (shared bearer token — tüm proxy node'larında aynı değer)
- **Eklendi:** `EDGE_AI_PROXY_PRIORITY` env var (`edge_metrics_agent.py`, varsayılan: 100)

### Staging'de AI Proxy Keşfi

Staging backend `CORE_REDIS_URL=redis://…@127.0.0.1:6379/0` (staging Redis) okur.  
Ana `teqlif-metrics-agent` ise `10.10.0.1:6379` (prod Redis) yazar → staging backend'de keşif yoktu.

**Çözüm (51df667e):** node5'te ayrı `teqlif-metrics-agent-staging.service` eklendi.  
Config: `deploy/scale/V2.1/node5/resources/.env.metrics-agent-staging.template`  
`CORE_REDIS_URL` olarak staging Redis URL'i kullanır; servis `PartOf=teqlif-staging.service`.

### Mevcut Durum (2026-10-12)

| Node | Rol | Öncelik | Durum |
|------|-----|---------|-------|
| node6 | AI Proxy Primary | 10 | Aktif (Virginia US, Gemini kısıtsız + Groq) |
| node5 | AI Proxy Secondary | 20 | Aktif (EU, Groq + Gemini limitli) |

---

## 19. Stream Recording — livekit-rtc Gizli Abone

**Commit:** `51df667e` (ilk tasarım) → `c92afc02` (livekit-rtc migration, Ekim 2026)

### Problem

FFmpeg'in `whep://` demuxer'ı Debian paketinde yok; LiveKit `/rooms/{room}/whep` endpoint'i de mevcut değil.  
livekit-egress Docker tabanlı — kabul edilmedi.  
LiveKit DTLS/SRTP şifreli WebRTC kullandığından ağ tapı mümkün değil; yalnızca odaya WebRTC katılımcısı olarak girmek kayıt için çalışır.

**livekit-rtc migration (Ekim 2026):** aiortc, yayın süresiyle doğrusal büyüyen bellek sızıntısı sergiledi (~167 MB/dak). Resmi LiveKit Python SDK (`livekit` paketi, Rust tabanlı) ile değiştirildi: RSS ~98 MB sabit, sızıntı yok.

### Karar: livekit-rtc ile gizli WebRTC abone

Her canlı yayın başladığında `teqlif-agent`, `livekit_subscriber.py`'yi subprocess olarak başlatır.  
Script resmi `livekit.rtc` SDK'sı ile odaya `hidden=True, recorder=True` JWT'siyle girer, VP8 + Opus MKV dosyasına kaydeder.

### Tetikleme: Event-Driven + Fallback Poll

```
ConfirmLiveCommand.execute()               (yayın canlıya alınınca — anında)
  → stream.status = LIVE → commit
  → background: redis.publish("teqlif:recording:stream_started",
                               {stream_id, room_name, host_id})

RecordingManager._pubsub_loop()            (arka planda sürekli çalışır)
  → Redis SUBSCRIBE teqlif:recording:stream_started
  → mesaj gelince → _event_queue.put(data)

RecordingManager.run() — her 60s cycle
  → _drain_event_queue()                   (pub/sub eventi varsa anında işle)
      → DB'de kayıt yok mu? → _start_recording()
  → _sync_recordings()                     (fallback poll — event kaçırma güvencesi)
      → live_streams.status = 'live' AND stream_recordings yok
      → asyncio.create_subprocess_exec(livekit_subscriber.py ...)
  → _reap_finished()
      → returncode == 0 → status='encoding' + db.mark_ok("recorder.<node_id>")
      → returncode != 0 → status='failed'  + db.mark_fail("recorder.<node_id>")

livekit_subscriber.py
  → rtc.Room.connect(ws_url, token)
  → on_track_subscribed: publication.set_video_quality(HIGH)   ← dynacast HIGH layer iste
  → _open_when_ready(): çözünürlük 500ms sabit kalınca container aç (max 3s timeout)
  → _record_video: VideoStream(BGRA) → numpy → av.VideoFrame → VP8 encode → MKV
  → _record_audio: AudioStream → av.AudioFrame → Opus encode → MKV
  → stop_evt (room disconnect | SIGTERM) → tüm task'ler cancel → vs.aclose()/ast.aclose()
  → writer.close() → room.disconnect() → çıkış kodu 0

EncoderManager
  → MKV → MP4 (FFmpeg encode) → MinIO transfer
```

### Simulcast ve Kayıt Kalitesi

Yayıncı telefon `dynacast: true` ile yayın yapar — SFU yalnızca aktif izlenen katmanları iletir.  
Recorder bağlandığında `set_video_quality(HIGH)` ile HIGH katmanı talep eder (~500ms–2s içinde gelir).  
`_open_when_ready()` ilk frame'den itibaren çözünürlüğün 500ms sabit kalmasını bekler; bu sayede  
container LOW (~360p) yerine doğru kalitede (yayıncı desteklediği max) açılır.

Yayın sırasında izleyici katılımıyla çözünürlük yükselebilir (dynacast); bu durumda  
frame encoder boyutuna `reformat()` ile ölçeklenir — container yeniden açılmaz.

### Sağlık İzleme

`RecordingManager._reap_finished()`, her kayıt bitişinde `AgentDB.mark_ok` / `mark_fail` çağırır:

| Durum | Çağrı | Etki |
|-------|-------|------|
| Başarılı (exit 0) | `mark_ok("recorder.<node_id>", expected_every_m=10080)` | fail_count sıfırlanır |
| Hatalı (exit ≠ 0) | `mark_fail("recorder.<node_id>", expected_every_m=10080)` | fail_count artar |

`job_health` tablosu gossip ile tüm node'lara replike olur; Grafana'dan sorgulanabilir.  
`expected_every_m=10080` (1 hafta) — kayıtsız dönemlerde false stale alert engellenmiş olur.

### Redis Topolojisi

**Prod (node3/4):** Backend (node1) → Core Redis (`127.0.0.1:6379`) `PUBLISH`.  
Agent (node3/4) → Core Redis (`10.10.0.1:6379`) `SUBSCRIBE`. Aynı instance — sorunsuz.

**Staging (node5):** Staging backend → Staging Redis (`127.0.0.1:6379`) `PUBLISH`.  
Agent → Staging Redis (`127.0.0.1:6379`) `SUBSCRIBE` — `redis_url_env: STAGING_REDIS_URL`.

`cluster.yaml`'daki `redis_url_env` pattern'i `pg_dsn_env` ile aynı: `/etc/teqlif-agent/env` dosyasına  
`STAGING_REDIS_URL=redis://:<pass>@127.0.0.1:6379/0` eklenir. `setup_node.sh` bu değeri otomatik tarar.

### Bant Genişliği

Subscriber `ws://127.0.0.1:7880` (loopback) üzerinden bağlanır.  
ICE de loopback adayları tercih eder — dış trafik sıfır.  
Yüzlerce viewer'dan bağımsız: recorder tek sabit subscriber.

### Python Paket Gereksinimleri

```
livekit==1.1.20     # rtc SDK (Rust tabanlı, livekit.rtc modülü)
livekit-api>=1.2.0  # JWT token üretimi
av>=17.0.0          # VP8/Opus encode (PyAV)
numpy>=2.0          # BGRA frame buffer işleme
```

Kurulum: `sudo bash deploy/scale/V2.1/node5/setup/setup_recorder.sh`  
(Script tüm recording node'ları için geçerlidir: node3, node4, node5)

### Dosyalar

| Dosya | Açıklama |
|-------|----------|
| `deploy/scale/V2.1/teqlif-agent/livekit_subscriber.py` | livekit-rtc kayıt script (VP8+Opus MKV) |
| `deploy/scale/V2.1/teqlif-agent/modules/recorder.py` | Subprocess yönetimi, DB tracking, job_health |
| `deploy/scale/V2.1/cluster.yaml` | `livekit_ws_url`, MinIO staging port düzeltmesi (9000→9100) |
| `backend/alembic/versions/zzzzzn_recording_egress.py` | `egress_id TEXT` kolonu (ileride kullanım için) |
| `deploy/scale/V2.1/node5/setup/setup_recorder.sh` | livekit + numpy + av kurulum scripti (tüm node'lar) |

### Çalıştığı Node'lar

`cluster.yaml`'da `recording.services` altında tanımlı servis adı ile çalışan agent node'ları:

| Servis | Node | WS URL |
|--------|------|--------|
| `teqlif-livekit` | node3, node4 | `ws://127.0.0.1:7880` |
| `teqlif-livekit-staging` | node5 | `ws://127.0.0.1:7890` |

### Video PTS Kaynağı — Server-Side Monotonic Clock

**Commit:** `<sonraki commit>`  
**Sorun:** Video PTS, `event.timestamp_us` (gönderenin RTP saatinden türetilen telefon tarafı timestamp) ile hesaplanıyordu. Telefon RTP saati 90 kHz'de çalışır; microsaniyeye dönüştürme sırasında sender clock drift'i veya livekit-rtc'nin sistematik sapması PTS değerlerini sıkıştırarak kaydın gerçek zamandan daha kısa sürede oynatılmasına neden oluyordu.

**Karar:** PTS her zaman `time.monotonic()` (server-side duvar saati, microsaniye) ile hesaplanır.

```python
# livekit_subscriber.py — _record_video
ts_us = int(time.monotonic() * 1_000_000)
```

`event.timestamp_us` artık kullanılmaz. Server monotonic clock, network burst veya kısa kesinti ardından toplu gelen frame'lerde küçük PTS sıkışması yaratabilir; ancak kayıt doğruluğu (gerçek zamana yakın süre) için sender clock bağımsızlığı daha kritiktir.

---

## 20. HostStream MVVM Refactor + ICE Retry

**Commit:** `bc6998ff` — Ekim 2026

### Problem

`host_stream_screen.dart` "Fat View" anti-pattern'ına düşmüştü:  
- 12+ field (`Room`, `LocalVideoTrack`, `ConnectionQuality`, hata state'i, mic/kamera durumu) doğrudan View'da tutuluyordu.  
- Tek bir transient ICE timeout (örn. stream 417), `cancelStream()` → `delete_livekit_room` → "Yayına bağlanılamadı" zincirini tetikliyordu.  
- `_connect()`, `_reconnect()`, `_scheduleReconnect()`, `_handleHostBackground()` gibi iş mantığı metodları View'da yaşıyordu.

### Karar

`HostStreamViewModel extends ChangeNotifier` oluşturuldu (`ChangeNotifierProvider.autoDispose`).  
View'da yalnızca gerçek UI state kaldı: `_wasBackgrounded`, thumbnail timer, zoom.

**Navigation callback pattern:** ViewModel `BuildContext` tutmaz; View `initState`'te  
`_vm.onNavigateToReport` / `_vm.onNavigateHome` set eder (bkz. §8).

**3-retry ICE connect:** `connect()` içinde `_kMaxInitialConnectAttempts = 3` döngüsü;  
- Attempt 1: anında  
- Attempt 2: 1s gecikme  
- Attempt 3: 2s gecikme  
- `_ConfirmLiveFailure` sentinel: `confirmLive()` başarısızlığını ICE hatasından ayırır, retry yapılmaz.  
- Tüm denemeler başarısızsa → `cancelStream()` + `loc.tOr('streamConnectFailed', ...)` error state.

**Exponential backoff reconnect:** 2,4,8,16,30,30,30s (~120s toplam), tamamen ViewModel'de.

### Kural

- Yeni canlı yayın özellikleri `HostStreamViewModel`'e eklenir; View sadece `ref.watch` ile tüketir.  
- `_attemptConnect()` her başarısızlıkta Room'u temizler (disconnect) ve tekrar throw eder — bağlantı state'i tutarsız kalmaz.  
- `ChangeNotifierProvider.autoDispose` sayesinde ekran pop edilince Room ve listener otomatik dispose olur.

### Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `mobile/lib/screens/live/host_stream_screen.dart` | 12 field → ViewModel; `_connect`, `_reconnect`, `_scheduleReconnect`, `_waitForTrack` silindi |
| `mobile/lib/screens/live/viewmodels/host_stream_view_model.dart` | `ChangeNotifier` tam yeniden yazım; 3-retry + exponential backoff |
| `mobile/lib/widgets/direct_sale_panel.dart` | 2-adım satın alma onayı ("Onayla" dialog) + analytics event |

---

## 21. Backup Sistemi Sertleştirmesi (P0/P1/P2)

**Commit:** `3e6fff2d` (P0), `69d558db` (P1/P2)  
**Tarih:** 2026-10-13  
**Analiz:** `documents/backup/V1.0/01_findings.md`

### Sorunlar ve Düzeltmeler

| Öncelik | Bileşen | Sorun | Düzeltme |
|---|---|---|---|
| P0 | `mail_backup.sh` | `trap` yok — `tar` başarısız olunca mail servisi kapalı kalır | `trap 'sudo systemctl start stalwart-mail' EXIT` |
| P0 | `clickhouse_backup.sh` | `cmd \|\| cmd \|\| subshell` zinciri her durumda exit 0 — watchdog yanlış pozitif | `if/elif/else` yapısı; fallback `exit 2` ile çıkar, HSET önceden yazılır |
| P0 | Tüm 9 backup servisi | `OnFailure=` yok — hata ~25 saate kadar sessiz kalır | `teqlif-backup-failed@.service` template + Telegram notification |
| P0 | `teqlif-clickhouse-backup.*` | `resources/systemd/` altında (yanlış dizin), `WantedBy=multi-user.target` | `node2/systemd/` taşındı, `WantedBy=timers.target` |
| P1 | `pg_dump.sh` | Dump doğrudan `$DEST`'e — yarım dump geçerli backup gibi görünür | `${DEST}.tmp` → `pg_restore --list` → `mv` |
| P1 | `minio_backup.sh` | Retry yok — WireGuard kopukluğu job'ı öldürür | 3x retry, 120s backoff |
| P1 | `health.py` | `clickhouse_backup` ve `pg_basebackup` Katman B'de izlenmiyor | `_BACKUP_MAX_MIN` + `_backup_ages` + `blabel` güncellendi |
| P2 | `redis_backup.sh` | `sleep 5` — yoğun I/O'da eski RDB kopyalanabilir | `rdb_bgsave_in_progress` polling (maks 60s) |
| P2 | `schedule.yaml` | `mail_backup` 03:45, `minio_backup` 04:00 — timer gerçeğiyle uyuşmuyor | 06:15 ve 05:30 olarak güncellendi |
| P2 | `teqlif-pg-basebackup.timer` | Description "02:00 UTC" kalıntısı | "08:30 UTC" düzeltildi |

### Bildirim Mimarisi

`teqlif-backup-failed@.service`: systemd `OnFailure=` tetiklenince `notify_backup_failed.sh` çalışır. Script `.env.backup`'tan `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID` okur, journalctl son 5 satırıyla Telegram mesajı gönderir. Watchdog (Katman A) + filesystem yaşı (Katman B) + anlık OnFailure bildirim (Katman C) — 3 bağımsız izleme katmanı.

---

## 22. Cache V1.1 — Feed Entity Store ve ID-List Mimarisi

**Commit:** `2e974c21` (S7), `d3bf5728` (S2), `fb711758` (S4), `aeb12557` (S6)  
**Tarih:** 2026-10-14  
**Analiz:** `documents/cache/V1.1/01_findings.md`

### Feed Cache Mimarisi

Feed cache'ler artık tam JSON değil, yalnızca ID listesi saklar. Listing verisi `entity_listing_{id}` anahtarıyla `api_cache` Hive box'unda tek kayıtta tutulur.

```
api_cache (Hive)
  entity_listing_42  → { id, title, price, status, ... }   ← tek kaynak
  entity_listing_17  → { ... }

  homeCache (ayrı box)
  home_feed_recent   → [42, 17, 98, ...]                    ← yalnızca ID listesi
```

**Kurallar:**
- `HomeRepository.saveFeed(List)` → her listing'i `CacheService.saveEntity('listing', id, data)` ile yazar, homeCache'e ID listesi saklar
- `HomeRepository.loadCache()` → ID listesini okur, her ID için `CacheService.getEntity('listing', id)` çağırır
- `SearchRepository._appendCache()` → aynı entity store'a yazar
- `entityProvider` Riverpod family → widget'lar entity'yi reaktif okur: `ref.watch(entityProvider(('listing', id)))`
- Bir entity güncellendiğinde tüm feed görünümleri (home, explore, public profile) otomatik tutarlı kalır

### Migration

`CacheService.init()` içinde `_kApiCacheVersion = 2` kontrolü bulunur. Uygulama güncellenince eski tam-JSON `api_cache` içeriği otomatik silinir; `homeCache._kCacheVersion = 3` ile eski ID-list-öncesi homeCache de sıfırlanır. İlk açılışta network fetch tetiklenir, entity store dolar.

### Image Cache (S2)

Tüm `CachedNetworkImage` / `CachedNetworkImageProvider` widget'larında:
- `cacheManager: TeqlifCacheManager()` — 2 günlük disk TTL, maks 300 dosya
- `cacheKey: 'listing_{id}_photo_{i}'` / `'user_{id}_avatar'` / `'stream_{id}_thumb'` — presigned URL rotasyonunda disk hit korunur
- `memCacheWidth` — decode-time boyut ipucu; avatar 88–240px, listing card 144–400px, full screen 800px

### Repository Katmanı (S4 — ADR §8)

ViewModel `http.get()` ve `StorageService.getToken()` çağıramaz. Tüm API çağrıları `HomeRepository` / `SearchRepository` üzerinden geçer. `loadMore()` başarılı yanıtı disk cache'e merge eder (maks 60 ilan).

### Prefetch (S6 — ADR §8)

`PublicProfileViewModel.warmup(username)` fire-and-forget; `_warming` Set guard eş zamanlı in-flight'ı engeller. Feed kartı long-press anında seller profili ön-ısıtılır.

---

## 23. Cache V1.2 — SWR Geçişi ve Repository ADR §22 Uyumu

**Commit:** `b2486884`  
**Tarih:** 2026-10-14  
**Analiz:** `documents/cache/V1.2/01_findings.md`

### SWR (Stale-While-Revalidate) Geçişi

Uygulama genelinde `CacheService.getData()` → `getWithStaleness()` geçişi yapıldı.

| Davranış | getData() (eski) | getWithStaleness() (yeni) |
|----------|-----------------|--------------------------|
| TTL dolmuşsa | `null` → spinner | stale data → hemen göster |
| Arka plan refresh | sadece boş gelince | her zaman |
| Spinner | her TTL dolmasında | ilk açılışta (cache yoksa) |

Etkilenen sayfalar: Mesajlar, Bildirimler, İstekler, Engellenen kullanıcılar, Takip listesi, Bildirim tercihleri, Puanlar, Herkese açık profil, Ana sayfa, Profil, Pro Araçları (Rakip Radar + Talep Trendleri).

### async build() Race Condition Düzeltmesi

`MessagesTabViewModel`, `RequestsTabViewModel` — `async build()` + `Future.microtask(() => load())` kombinasyonu race condition'a yol açıyordu: Riverpod state `AsyncLoading` kalır, microtask `state.hasValue == false` iken ateşlenir, `load()` early-return yapar. **Düzeltme:** `build()` senkron; `StorageService.currentUserIdSync` getter eklendi (JWT sync parse, `_cachedToken`'dan).

### Repository Katmanı — ADR §22 Tam Uyum

V1.1'de yalnızca `HomeRepository` / `SearchRepository` vardı. V1.2'de 5 ViewModel'deki doğrudan `http.get()` + `StorageService.getToken()` çağrıları temizlendi:

| Repository | Kapsam |
|-----------|--------|
| `UserRepository` | Engellenen kullanıcılar, takip listesi, follow toggle |
| `RatingsRepository` | Alınan/verilen puanlar, yanıt, puan gönderme |
| `NotificationPrefsRepository` | Bildirim tercihleri okuma/yazma |
| `ListingService` (genişletildi) | `getMyActiveListings()` — Competitor Radar için |

**Kural (ADR §8 eki):**
- Query: `ApiService.get<T>()` SWR stream — cache → network, ETag/304 destekli
- Mutation: `ApiClient.call()` — token refresh, 429 rate-limit, 5xx retry korumalı
- ViewModel `CacheService`'e doğrudan erişmez; Repository `getCached()` senkron metodu expose eder
- Her mutation başarı durumunda `clearData(key)` ile cache'i invalidate eder

### StreamSubscription Pattern

`build()` senkron kalır; `ApiService.get()` stream'i `StreamSubscription` ile tüketilir. `ref.onDispose(() => _sub?.cancel())` ile disposed notifier hatası ve bellek sızıntısı önlenir. `await for` kullanılmaz — `build()` async yapardı.

### Pro Tools Cache

Competitor Radar (`cache_competitor_radar_listings`, `cache_radar_{id}`, `cache_velocity_{id}`) ve Talep Trendleri (`cache_demand_trends_{cat}_{subcat}`) 30dk TTL ile cache'lenir. Filtre değişiminde ilgili anahtar türetilir; `build()` içinde static `_keyFor()` helper kullanılır (state'e erişim yoktur).

---

## 24. feed:recent ZSET Tutarlılık Kuralları

**Commit:** `41fe789e` (kısmi fallback), `042f38bf` (leak fix), `3654b949` (post-filter supplement — geçici), temiz mimari: bu commit  
**Tarih:** 2026-10-15 → 2026-10-16

### Problem

`feed:recent` Redis ZSET yalnızca `create_listing` / `update_listing` use case'lerinden besleniyordu. `toggle_listing`, `auction_commands` (BIN + accept_bid) ve doğrudan SQL ile eklenen ilanlar ZSET'i güncellemiyordu. Sonuç: ZSET'te `active` olmayan stale entry'ler birikti; `get_mixed_recent_feed` page=0'da sadece 4–6 ilan döndürdü. Kök neden: servis başlangıcında ZSET hiç doldurulmuyordu.

### Karar — Üç Katmanlı Sorumluluk

**1. Startup Warm-up (`sync_feed_cache.py` + `sync_main.py`)** — _yetkili kaynak_  
`ExecStartPre` adımında `sync_main.py` çalışır; bu script `warm_feed_cache()` çağırır. Her seferinde `DEL feed:recent` + `zadd` ile DB'deki tüm `status='active'` ilan ID'lerini (max 2000, score=id) yeniden inşa eder. Stale entry kalmaz, eksik entry oluşmaz.

**2. Real-time Güncellemeler (tüm status-change path'leri)** — _güncel tutar_  
Her status değişimi ZSET'i anında günceller:

| Durum | Çağrılacak |
|-------|-----------|
| `create_listing` → active | `push_to_recent_feed_cache(listing)` |
| `update_listing` → active | `push_to_recent_feed_cache(listing)` |
| `update_listing` → passive/deleted | `remove_from_recent_feed_cache(id)` |
| `toggle_listing` → active (reactivate) | `cache_listing(listing)` + `push_to_recent_feed_cache(listing)` |
| `toggle_listing` → passive | `cleanup_listing_redis(id)` (içinde `remove_from_recent_feed_cache`) |
| `auction BIN / accept_bid` → passive | `remove_from_recent_feed_cache(id)` |
| `delete_listing` | `invalidate_listing(id)` (içinde `remove_from_recent_feed_cache`) |

**Toggle düzeltmesi:** Daha önce reactivating'de `cleanup_listing_redis` çağrılıyordu — bu ZSET'ten çıkarıyordu. Düzeltme: `cache_listing` + `push_to_recent_feed_cache`.

**3. Query Katmanı (`feed_queries.py`)** — _güvenlik ağı_  
`get_mixed_recent_feed` tam `_RECENT_PAGE_SIZE` (20) ID çeker. ZSET boş veya yetersizse DB fallback devreye girer. Buffer veya post-filter supplement **yoktur** — bunlar startup warm-up'ın görevidir.

### Lazy Cache Refill

DB fallback tetiklendiğinde (`feed:recent` eksikse veya yetersizse) bulunan active ID'ler `zadd "feed:recent"` ile ZSET'e eklenir. Startup warm-up'tan sonra bu yol nadiren tetiklenir.

---

## 25. Chat Dump Güvenilirliği — Kayıp Önleme

**Commit:** `14219db0`  
**Tarih:** 2026-10-16  
**Analiz:** `documents/backup/V1.1/01_findings.md`

### Problem

`finalize_stream` içinde `_dump_chat_to_db` hata durumunda `None` dönüyor, `finalize_stream` sonucu kontrol etmiyordu. Step 6'da chat key her koşulda siliniyordu. DB bağlantı hatası veya asyncpg zaman aşımında mesajlar kalıcı olarak kayboluyordu.

### Karar

**1. `dump_chat_to_db(stream_id, db) -> bool`**  
`_` prefix kaldırıldı — worker da çağırıyor. `bool` döner: `True` başarı, `False` hata. Hata durumunda `db.rollback()` + `capture_exception`. Boş chat başarı sayılır.

**2. İdempotency: DELETE + INSERT**  
`stream_chat_messages` tablosunda `id BIGSERIAL` dışında unique constraint yok — `on_conflict_do_nothing` etkisiz. Aynı transaction'da önce `sa_delete`, ardından `pg_insert`. Retry her zaman temiz bir slate'e yazar. Migration gerekmez.

**3. `finalize_stream` step 6 koşullu**  
`dump_ok = await dump_chat_to_db(stream.id, db)`. Chat key yalnızca `dump_ok is True` iken silinir; diğer 8 Redis key etkilenmez. Başarısız dump 24 saatlik TTL boyunca Redis'te kalır.

**4. `retry_failed_chat_dumps_task` (ARQ default worker, her 30 dk)**  
Son 2 saat içinde biten stream'leri DB'den sorgular, Redis'te `chat_key()` varlığını kontrol eder, mevcutsa `dump_chat_to_db` çağırır. 2 saatlik pencere = maksimum 4 retry. `chat_key()` import'u string literal değil — format coupling yok.

**5. Watchdog**  
`_CONTINUOUS_REGISTRY["retry_failed_chat_dumps_task"] = 30`

### Kural

- `dump_chat_to_db` tek sorumluluk: sadece dump yapar, Redis key silmez, stream state değiştirmez.
- Worker Redis key formatına değil `chat_utils.chat_key()` fonksiyonuna bağımlı.

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `backend/app/use_cases/streams/stream_finalizer.py` | `dump_chat_to_db` rename + bool return + DELETE+INSERT + rollback + `capture_exception` |
| `backend/app/worker.py` | `retry_failed_chat_dumps_task` + `WorkerSettings.functions` + cron (30 dk) |
| `deploy/scale/V2.1/teqlif-agent/modules/watchdog.py` | `_CONTINUOUS_REGISTRY` kaydı |

---

## 26. Recording Detail V1.5 — Analitik Sekme Dashboard (commit `c1e66024`, `d2b17e5e`, `65101e02`)

### Problem

`recording_detail_screen.dart` mevcut haliyle (1730 satır, monolitik) yalnızca video oynatıcı ve temel yayın özetini gösteriyordu. Müzayede, satış, hediye ve katılımcı verisi `GET /api/streams/{id}/recording-summary` endpoint'inden zaten geliyordu; ancak UI'da gösterilmiyordu.

### Karar

Backend değişikliği yapılmadan Flutter katmanında 4 sekmeli analitik dashboard oluşturuldu. Monolitik dosya SRP'ye uygun 15+ widget dosyasına bölündü.

### Sekme Yapısı

```
[Özet] [Müzayedeler] [Satış & Hediye] [Katılımcılar]
                                              ↓
                          [Genel] [Teklif] [Alışveriş] [Hediye] [Chat]
```

Dış `TabBarView`: `NeverScrollableScrollPhysics` — iç swipe ile çakışmayı önler.  
İç `TabBarView` (Katılımcılar): `ClampingScrollPhysics` — yatay swipe ile 5 alt sekme arasında geçiş.

### Scrollable Tab Bar + Yanıp Sönen Ok

Her iki tab bar da `isScrollable: true, tabAlignment: TabAlignment.start` ile yapılandırılır. Tab isimleri tam görünür; kesilme olmaz.

Görünür alanın dışında sekme varken sağ kenarda `FadeTransition` + gradient + `Icons.chevron_right_rounded` yanıp söner. Son sekme seçilince kaybolur.

```dart
AnimationController _tabHintPulse = AnimationController(
  vsync: this, duration: const Duration(milliseconds: 700))
  ..repeat(reverse: true);

bool get _hasMoreRight => controller.index < tabs.length - 1;
```

### Fiyat ve Teqliq Formatlama Kuralları

**`rd_formatters.dart`** (`mobile/lib/screens/recording_detail/widgets/`) tüm recording detail bileşenlerinde kullanılan helper dosyasıdır:

```dart
String rdPrice(num amount, String lang)   // → '₺1.234,56'  (locale-aware)
String rdTeqliq(num amount, String lang)  // → '1.234 teqliq'
```

- `toStringAsFixed()` bu ekranda kullanılmaz; her fiyat `rdPrice()`, her teqliq değeri `rdTeqliq()` üzerinden geçer.
- Yazım kuralı: her zaman `teqliq` (küçük harf). `Teqlik`, `TQL`, `Teqliq` kullanılmaz.
- `TeqNumberFormatter.format(amount, locale: rdLocale(lang))` binlik ayraç ve virgül/nokta tercihini locale'ye göre otomatik ayarlar.

### Katılımcı Aggregation (ViewModel Katmanı)

`_buildParticipants(RecordingDetail)` → `List<RecordingParticipantActivity>` ViewModel'da (`recording_detail_view_model.dart`) çalışır. View salt okuma yapar.

Aggregation mantığı: `auctions[].bids`, `directSales[].orders`, `gifts.events`, `chatMessages` → userId bazında haritada biriktirilir → `monetaryTotal` azalana göre sıralanır → `RecordingDetailState.participants` olarak state'e yazılır.

`RecordingParticipantActivity.timeline`: `late final` ile bir kez hesaplanır; her build'de yeniden sıralanmaz (jank önlemi).

### Dosya Yapısı

```
mobile/lib/screens/recording_detail/
  overview_tab.dart
  auctions_tab.dart
  sales_gifts_tab.dart
  participants_tab.dart
  participants/
    overall_sub_tab.dart
    bids_sub_tab.dart
    shopping_sub_tab.dart
    gifts_sub_tab.dart
    chat_sub_tab.dart
  widgets/
    rd_formatters.dart        ← rdPrice / rdTeqliq / rdLocale
    metric_grid.dart
    activity_timeline.dart
    price_curve_painter.dart
    gift_bars_painter.dart
    podium_widget.dart
    stacked_avatars.dart
    participant_card.dart
    modal_sheet.dart
```

### Arama Kutusu (commit `65101e02`)

`AuctionsTab` ve `ParticipantsTab`'a `TeqSearchField` eklendi.

- `AuctionsTab`: ürün adına göre filtreler (`a.itemName.toLowerCase().contains(q)`); sort + search birleşik `_filtered` getter'da.
- `ParticipantsTab`: kullanıcı adına göre filtreler; filtrelenmiş `p` listesi 5 alt tab'ın tamamına (`OverallSubTab`, `BidsSubTab`, `ShoppingSubTab`, `GiftsSubTab`, `ChatSubTab`) geçirilir.
- ARB: `recordingSearchAuctions`, `recordingSearchParticipants` (5 dil).

### Kural

- `rd_formatters.dart` sadece bu ekrana özeldir; global util'e taşınmaz.
- Yeni tab ya da widget eklenirken `loc` (veya `loc.lang`) parametre olarak geçirilir; `context` üzerinden `InheritedWidget` ile çekilmez.
- `GiftBarsChart`, `ParticipantCard` gibi widget'lar `lang` parametresi alır; daha üst seviyede `loc.lang` olarak beslenir.
- Tam plan ve tüm implementasyon detayları: `documents/stream/V1.5/01_findings.md`

---

## 27. teqlif-agent Bug Düzeltmeleri — Healer + Watchdog (commit `afeaf889`)

### Bug A — Healer: Hatalı Servis Adları + `systemctl show` Davranışı

**Problem:**  
`_SERVICES_TO_WATCH` listesinde 6 hatalı unit adı vardı (`teqlif-app`, `teqlif-livekit-sfu`, `redis`, `postgres` vb.).  
`_get_active_state` yalnızca `ActiveState` property'sini okuyordu; ancak `systemctl show` kurulu olmayan servisler için `ActiveState=inactive` döndürür — "not-found" **asla** `ActiveState`'de görünmez.  
Bu nedenle healer tüm bilinmeyen servisleri "bu node'da kurulu değil" sanarak sessizce atlıyordu.

**Düzeltme (`healer.py`):**
- `_SERVICES_TO_WATCH` gerçek systemd unit adlarıyla güncellendi.
- `_get_active_state` artık `--property=LoadState,ActiveState` ile her iki property'yi okur; `LoadState=not-found` kontrolüyle kurulu olmayan servisler atlanır, `ActiveState=inactive` false-negative vermez.

### Bug B — Watchdog: Redis Timestamp Göz Ardı Ediliyordu

**Problem:**  
`_sync_from_redis` Redis'ten `hgetall("teqlif:agent:job_ok")` ile `{job_name: iso_timestamp}` çekiyordu; ancak `mark_ok(job_name, expected_every_m=expected)` çağrısında `ts` iletilmiyordu. `AgentDB.mark_ok` içinde `_now()` kullanıldığından `last_ok_at` her zaman agent'ın okuma anına yazılıyordu; gerçek iş bitim zamanı kayboluyordu.

**Düzeltme (`watchdog.py` + `db.py`):**
- `mark_ok` çağrısına `last_ok_at=ts` eklendi.
- `AgentDB.mark_ok` imzasına `last_ok_at: str | None = None` parametresi eklendi; `ok_time = last_ok_at or now` mantığıyla Redis'ten gelen gerçek zaman kullanılıyor.

### Kural

- `systemctl show` ile servis varlığı sorgularken mutlaka `--property=LoadState,ActiveState` çift çekilmeli; `LoadState=not-found` kontrolü yapılmalıdır.
- ARQ worker'ların yazdığı `HSET teqlif:agent:job_ok <name> <ts>` değerindeki timestamp, agent'a iletilmeli; `_now()` fallback olarak kalır (Redis boş ise).

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `deploy/scale/V2.1/teqlif-agent/modules/healer.py` | `_SERVICES_TO_WATCH` düzeltildi, `_get_active_state` LoadState kontrolü eklendi |
| `deploy/scale/V2.1/teqlif-agent/modules/watchdog.py` | `mark_ok` çağrısına `last_ok_at=ts` eklendi |
| `deploy/scale/V2.1/teqlif-agent/db.py` | `mark_ok` imzasına `last_ok_at: str | None = None` parametresi eklendi |

---

## 28. Healer Polkit + Redis Failover + node2 Monitoring Temizliği (commit `62c29222`)

### Healer Yetki — Polkit Kuralı

**Problem:**
`healer.py` bare `systemctl start/reset-failed` çağırıyor ancak `teqlif-agent` kullanıcısı yetkisiz. Servis dosyasında `NoNewPrivileges=true` olduğundan `sudo` da çalışmıyor. Sudoers kuralı yazılmıştı ama kod hiç `sudo` çağırmıyordu — kural kullanılmıyordu. Ayrıca `postgresql@17-main`, `clickhouse-server`, `haproxy`, `stalwart-mail` sudoers kapsamı dışındaydı.

**Karar:**
`sudo` yerine Polkit kuralı. `systemctl` D-Bus üzerinden polkit'e başvurur; `NoNewPrivileges=true` bunu engellemez. Kod değişmeden (bare `systemctl`) çalışır.

`setup_node.sh` artık `/etc/polkit-1/rules.d/50-teqlif-agent.rules` oluşturuyor:
- Kapsam: `teqlif-*`, `postgresql@17-main.service`, `clickhouse-server.service`, `haproxy.service`, `stalwart-mail.service`, `livekit-*`
- Eylemler: `manage-units`, `reload-or-restart-unit`

### Redis Failover

**Problem:** Dokümantasyonda "redis-failover.timer her 10s çalışır" yazıyordu ama dosya hiç yoktu.

**Implementasyon (`node2/resources/scripts/redis_failover.sh`):**
- Her 10s `10.10.0.1:6379`'a PING atar
- 3 ardışık başarısızlık → `REPLICAOF NO ONE` (promote)
- `promoted_flag` dosyası çift-promote'u önler
- Telegram bildirimi gönderir
- Failback: `REPLICAOF 10.10.0.1 6379` + flag sil

**Timer:** `OnActiveSec=30`, `OnUnitActiveSec=10s`, `AccuracySec=1s`

### node2 Monitoring Temizliği

`bootstrap_node2.sh`'dan Prometheus/Grafana/Loki/Alertmanager kurulumu kaldırıldı.
Canonical monitoring host: **nodeMonitor (10.10.0.99)**. node2'de sadece Promtail + node_exporter kalır (veri gönderici rol).

### Kural

- `teqlif-agent` kullanıcısına systemd yetkisi her zaman polkit ile verilir, sudoers ile değil.
- `NoNewPrivileges=true` servislerde `sudo` çalışmaz; polkit ve D-Bus çalışır.
- Her node'da monitoring stack çalıştırılmaz — sadece Promtail + node_exporter (veri toplama).

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `deploy/scale/V2.1/teqlif-agent/setup/setup_node.sh` | Sudoers → polkit kuralı |
| `deploy/scale/V2.1/node2/resources/scripts/redis_failover.sh` | Yeni — failover scripti |
| `deploy/scale/V2.1/node2/systemd/teqlif-redis-failover.service` | Yeni |
| `deploy/scale/V2.1/node2/systemd/teqlif-redis-failover.timer` | Yeni — 10s interval |
| `deploy/scale/V2.1/scripts/bootstrap_node2.sh` | Monitoring stack kaldırıldı, redis_failover eklendi |

---

## 29. Stream Recording V1.6 — Dinamik Encode Parallelism (commit `14e8bd1b`, `847d991a`)

### Sorun

`EncoderManager._MAX_PARALLEL = 1` sabitti. Bakım penceresinde sıra birikiyordu; aktif yayın olmadığında CPU boşta bekletiliyordu. Ayrıca aktif kayıt durumu her 60 saniyede PostgreSQL'e TCP sorgusu atılarak öğreniliyordu.

### Karar

**`_resolve_max_parallel(rec_cfg, svc_cfg)`** metodu eklendi (`847d991a`: `encoded_dir` `svc_cfg`'den alınır — cluster.yaml'de servis konfigürasyonu altında tanımlı):

| Durum | N |
|-------|---|
| Aktif kayıt var (`len(recording_procs) > 0`) | 1 |
| Disk acil (`< disk_emergency_gb`) | 4 |
| Bakım penceresi (`transfer_window_start_utc` – `transfer_window_end_utc`) | 4 |
| Normal atıl | 2 |

**PostgreSQL anti-pattern kaldırıldı:** `RecordingManager._procs` sözlüğünün referansı `agent.py`'de dependency injection ile `EncoderManager`'a geçirildi. Aktif kayıt sayısı `len(self._recording_procs)` ile sıfır ağ gecikmesiyle okunuyor.

**`nice -n 19`:** FFmpeg komutu `["nice", "-n", "19", "ffmpeg", ...]` biçimine getirildi. N=1 senaryosunda Linux scheduler encoding'i LiveKit SFU'nun arkasına iterek CPU rekabetini engeller.

### Disk Emergency Önceliği

Aktif kayıt kontrolü disk emergency kontrolünden önce gelir. Aktif yayın varken disk acilse N=1 korunur — N=4 VP8 subscriber'ın CPU'sunu çalar ve kaydı bozar. Yayın bittikten sonra bir sonraki döngüde N=4 tetiklenir.

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `deploy/scale/V2.1/teqlif-agent/modules/encoder.py` | `_MAX_PARALLEL` kaldırıldı, `_resolve_max_parallel` + `nice -n 19` eklendi |
| `deploy/scale/V2.1/teqlif-agent/agent.py` | `recording_procs=rec_mgr._procs` dependency injection |
| `documents/stream/V1.6/01_findings.md` | Mimari analiz belgesi oluşturuldu |

---

## 30. teqlif-agent İzleme Düzeltmeleri — Redis/Backup/Cleaner/PG Replikasyon (commit `daa72d2b`, `dd206266`, `28836f45`, `9c6ecf18`, `ef2dcadc`)

### 1. Redis Servis Adı Yanlışlığı — `health.py` (`daa72d2b`)

**Problem:** `_ALL_SERVICES` listesinde `"redis-server"` ve `"livekit"` vardı. Ubuntu paketi `/lib/systemd/system/redis-server.service` dosyası tüm node'larda mevcut (inactive/disabled) olduğundan health check her node'da "Redis çöktü" false alarmı üretiyordu.

**Karar:** Doğru servis adları rol bazında ayrıştırıldı:
- `"teqlif-redis-core"` → node1
- `"teqlif-redis-replica"` → node2
- `"teqlif-redis-staging"` → node5
- `"teqlif-livekit"` → node3/node4

**Kural:** Systemd servis adı her zaman `/etc/systemd/system/<ad>.service` dosyasının base adıdır; Ubuntu paket kurulumunun `/lib/systemd/system/` altında bıraktığı dosya adı değil.

### 2. ScheduledCleaner "permission denied" — `zzzzzt_agent_select_grant` (`dd206266`)

**Problem:** `DELETE FROM table WHERE col = val` sorgusu `SELECT` yetkisi olmadan çalışmaz. PostgreSQL, `WHERE` koşulundaki kolon değerlerine erişmek için `SELECT` ister (docs: "SELECT privilege is also needed to reference existing column values in UPDATE, DELETE, or MERGE"). 10 tablo için `DELETE` grant'ı vardı, `SELECT` yoktu.

**Karar:** `zzzzzt_agent_select_grant` migration: `GRANT SELECT ON {10 tablo} TO teqlif_agent`.

**Kural:** `teqlif_agent`'a `DELETE` grant verirken aynı tablo için `SELECT` da verilmelidir.

### 3. `pg:replication` False Alarm — `certs.py` (`28836f45`)

**Problem:** `pg_stat_replication` view'ı `teqlif_agent` kullanıcısı için (pg_monitor üyesi olsa da) doğrudan bağlantıda boş dönüyor. Replication çalışmasına rağmen "aktif replica yok" alarmı 6 saatte bir tetikleniyordu.

**Karar:** `pg_stat_replication` boş dönünce çapraz doğrulama: `pg_stat_activity WHERE backend_type = 'walsender'` > 0 ise alarm verilmez.

**Kural:** PostgreSQL 17'de `pg_stat_replication` bazı bağlantı rollerinde boş dönebilir; WAL sender varlığını `pg_stat_activity` ile doğrula.

### 4. Backup Yaşı False Alarmları — Sentinel Dosyaları (`9c6ecf18`)

**Problem:** `rsync -a` kaynak dosya mtime'ını korur. Boş MinIO bucket'ta `mc mirror` hiç dosya yazmaz. Health check dizindeki en yeni dosyanın mtime'ını ölçüyordu — her ikisinde de gerçek backup zamanını yansıtmıyordu.

**Karar:** Her backup script başarı sonrası `touch "${BACKUP_DIR}/.last_backup_ok"` çalıştırır. Health check bu sentinel dosyanın mtime'ını okur — dizin taraması yerine.

**Etkilenen scriptler:** `minio_backup.sh`, `uptime_kuma_backup.sh`, `nodemonitor_config_backup.sh`  
**health.py:** `minio_backup` `backup_dirs`'tan `sentinel_dirs`'e taşındı; `elif p.is_dir()` bloğu kaldırıldı.

**Kural:** Backup sağlığı her zaman sentinel dosya mtime'ı ile ölçülür; rsync/mirror çalıştıktan sonra `touch .last_backup_ok` zorunludur.

### 5. `teqlif-restart` Agent Sync — Git Hash Bazlı (`ef2dcadc`)

**Problem:** `rsync --checksum` (rsync 3.5.0) double-pull korumasında (`BEFORE==AFTER` senaryosu) farklı dosyaları tespit edemiyordu — agent kodu değişse bile sync atlandı.

**Karar:** Deploy sonrası `echo "$AFTER" > "$agent_dst/.git_hash"` yazılır. Double-pull protection `rsync --checksum` yerine bu hash'i HEAD ile karşılaştırır.

**Kural:** rsync version'a bağımlı checksum yerine git hash dosyası güvenilir deploy marker'dır.

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `deploy/scale/V2.1/teqlif-agent/modules/health.py` | Redis servis adları düzeltildi; minio_backup sentinel'e taşındı; `elif p.is_dir()` bloğu kaldırıldı |
| `deploy/scale/V2.1/teqlif-agent/modules/certs.py` | pg:replication WAL sender çapraz doğrulama |
| `deploy/scale/V2.1/node2/resources/scripts/minio_backup.sh` | `touch .last_backup_ok` eklendi |
| `deploy/scale/V2.1/node2/resources/scripts/uptime_kuma_backup.sh` | `touch .last_backup_ok` eklendi |
| `deploy/scale/V2.1/node2/resources/scripts/nodemonitor_config_backup.sh` | `touch .last_backup_ok` eklendi |
| `deploy/scale/V2.1/scripts/teqlif-restart.sh` | Double-pull protection git hash bazlı; self-update bloğu eklendi |
| `backend/alembic/versions/zzzzzt_agent_select_grant.py` | GRANT SELECT ON 10 tablo TO teqlif_agent |

---

## 31. MinIO ILM Acil Freni + Off-site Sync Altyapısı

### Sorun

Mimari analizi 3 kritik risk ortaya çıkardı:
1. MinIO ILM (2 gün) ile minio_backup 3×retry arasındaki race condition: 2 ardışık başarısız backup → veri kalıcı kayıp
2. Off-site backup yok: tüm veriler tek fiziksel lokasyon (node2, Saarbrücken)
3. Pazar ML bloku + pg_basebackup çakışma riski (>50K kullanıcı eşiğinde)

### Karar

**MinIO ILM retention 2→4 gün:** `mc ilm edit --id db3tiuskndq8as06c0e0 --expiry-days 4 node1minio/teqlif`. 4 günlük buffer; 3×retry günlük → ardışık 3 başarısız gün bile ILM'in önünde kalır.

**ILM acil freni (`minio_backup.sh`):** Bucket mirror başarısız → `mc ilm edit --expiry-days 7` (acil, 7 gün). Başarılı → `mc ilm edit --expiry-days 4` (normal). `set -euo pipefail` yerine bucket başarıları ayrı izleniyor (`teqlif_ok`, `teqlif_dm_ok`).

**Off-site sync altyapısı hazırlandı:** `offsite_sync.sh` artık gerçek bir rclone template içeriyor. Aktif etmek için `.env.backup`'a `RCLONE_REMOTE` ve `RCLONE_BUCKET` eklemek ve timer'ı enable etmek yeterli. Timer hâlâ disabled — hedef belirlenince enable edilmeli. Önerilen: Hetzner Storage Box veya Backblaze B2, rclone crypt remote ile şifreli.

**Pazar ML süre riski belgelendi:** `schedule.yaml`'a uyarı eklendi. Şu anki `watchdog_m` yalnızca "hiç çalışmadı mı?" sorusunu yanıtlar; süre aşımını yakalamaz. >50K kullanıcıda `max_duration_m` alanı + Redis task_start/end key'leri ile agent alarm verebilmeli.

### Kural

- MinIO ILM ID değişirse `minio_backup.sh`'daki `MINIO_ILM_ID` ve node1'deki ILM kuralı senkron tutulmalıdır.
- Off-site sync için her zaman rclone crypt remote kullanılır — şifresiz bulut transferi yapılmaz.
- `teqlif-offsite-sync.timer` enable edilmeden önce `rclone lsd <REMOTE>:<BUCKET>` ile erişim doğrulanmalıdır.

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `deploy/scale/V2.1/node2/resources/scripts/minio_backup.sh` | ILM acil freni: başarısızlıkta 7g, başarıda 4g; bucket başarı ayrı izleniyor |
| `deploy/scale/V2.1/node2/resources/scripts/offsite_sync.sh` | Boş stub → rclone template; RCLONE_REMOTE/BUCKET env desteği |
| `deploy/scale/V2.1/schedule.yaml` | Pazar ML ölçek riski notu eklendi |
| MinIO node1 (canlı) | `teqlif/recordings/` ILM retention 2→4 gün (`db3tiuskndq8as06c0e0`) |

### Açık Görevler

- [x] Off-site hedef seç → **node101** (DELUXHOST Kerkrade NL, `restic-rest-server`) ✅ — §45'te belgelendi
- [x] `teqlif-offsite-sync.timer`'ı enable et → **Restic** ile değiştirildi; rclone yaklaşımı bırakıldı ✅
- [ ] >50K kullanıcıda ML task süre izleme: `max_duration_m` + Redis key'ler

---

## §32 — Çapraz Denetim Düzeltmeleri: Yedekleme, İzleme ve Servis Konfigürasyonu

**Commit:** `f3c82ca5` | **Tarih:** Ekim 2026

### Problem

Çapraz denetim taraması 9 kritik hata/tutarsızlık tespit etti; büyük çoğunluğu sessiz çöküş üretiyor ve sıfır alarm veriyor.

### Yapılan Değişiklikler

**`mail_backup.sh` — sentinel yol hatası:**
`touch "${BACKUP_DIR}/../.last_mail_backup_ok"` → `touch "${BACKUP_DIR}/.last_mail_backup_ok"`.
Fazladan `/../` bir üst dizine yazıyordu; health.py `stalwart/` altındaki dosyayı arıyordu → yalancı alarm.

**`clickhouse_backup.sh` — veritabanı adı uyuşmazlığı:**
Script `teqlif_analytics` adını kullanıyordu; gerçek DB `teqlif_prod_analytics`. Tüm üç yerde (`--tables`, `BACKUP DATABASE`, `FROM`) düzeltildi. Bu hata etkin olduğu süre boyunca ClickHouse yedekleri sıfır tablo ile sessizce başarısız sayılıyordu.

**`uptime_kuma_backup.sh` — SQLite → MariaDB dump:**
Uptime Kuma `kuma.db` (SQLite) değil, MariaDB kullanıyor (`DATABASE=mariadb`). Script `rsync kuma.db` yerine `MYSQL_PWD` env ile SSH üzerinden `mysqldump` çalıştıracak şekilde yeniden yazıldı. `UPTIME_KUMA_DB_PASS` `.env.backup`'a eklenmeli (bkz. `secrets.env.template`). Arşiv uzantısı `.db.gz` → `.sql.gz`.

**`certs.py` — LiveKit domain tutarsızlığı:**
İzleme `live1/live2.teqlif.com` kontrol ediyordu; gerçek prod domainler `stream3/stream4.teqlif.com`. stream3/stream4 sertifikası expire olsa alarm gelmiyordu.

**`livekit-staging.yaml` — yanlış Redis şifresi:**
`<core_redis_pass>` → `<staging_redis_pass>`. Node5 staging Redis kendi `staging_redis_pass` ile korumalı; core pass ile WRONGPASS hatası alırdı.

**`teqlif-staging.service` — WireGuard boot race condition:**
`After=network.target` → `After=network.target wg-quick@wg0.service`. Uvicorn `10.10.0.5` (WireGuard IP) dinliyor; tünel hazır olmadan uvicorn "Cannot assign requested address" ile çökebilir.

**`clickhouse/users.d/teqlif.xml` — grant DB adı:**
Bootstrap kılavuzundaki SQL şablonu `teqlif_analytics.*` grant içeriyordu; `teqlif_prod_analytics.*` olarak güncellendi. Eski şablon ile kurulumda Access Denied alınırdı.

**`nodemonitor_config_backup.sh` — Prometheus/Loki data hariç tutma:**
`/opt/monitor/teqlif/` tüm ağacı rsync ediliyordu. Prometheus TSDB (`prometheus/data/`, 30 günlük) ve Loki chunk/compactor dizinleri (`loki/data/`) `--exclude` ile kapsam dışına alındı. Config dosyaları (`.yml`, `.ini`) zaten git repo'sunda sürüm kontrolünde.

**`backend/app/config.py` — MinIO endpoint varsayılanı:**
`http://10.10.0.8:9000` (V2.0 mirası) → `http://10.10.0.1:9000` (V2.1 node1). `.env.production` override ederdi ama varsayılan doğru değil, yeni kurulumda hata kaynağı olabilirdi.

### Kural

- Backup script'lerinde `touch sentinel` her zaman backup dosyasının yazıldığı dizinde yapılır; `/../` veya başka göreli sıçramalar kullanılmaz.
- ClickHouse DB adı `teqlif_prod_analytics` — backup script, grant şablonu ve backend config senkron tutulmalıdır.
- MariaDB/MySQL backup'ı şifreyi komut satırına değil `MYSQL_PWD` ortam değişkenine koyar (ps gizleme).
- Systemd servis `--host <WireGuard-IP>` dinliyorsa mutlaka `After=wg-quick@wg0.service` içermelidir.
- `nodemonitor_config_backup.sh` kapsam kuralı: runtime secrets ve Grafana state → evet; Prometheus TSDB / Loki chunks → hayır (loki_backup ile yönetilmeli).

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `deploy/scale/V2.1/node2/resources/scripts/mail_backup.sh` | Sentinel yol: `/../` kaldırıldı |
| `deploy/scale/V2.1/node2/resources/scripts/clickhouse_backup.sh` | DB adı `teqlif_analytics` → `teqlif_prod_analytics` (3 yerde) |
| `deploy/scale/V2.1/node2/resources/scripts/uptime_kuma_backup.sh` | SQLite rsync → mysqldump (MariaDB) |
| `deploy/scale/V2.1/node2/resources/scripts/nodemonitor_config_backup.sh` | `--exclude prometheus/data/ loki/data/` eklendi |
| `deploy/scale/V2.1/node2/resources/clickhouse/users.d/teqlif.xml` | Grant DB adı düzeltildi |
| `deploy/scale/V2.1/teqlif-agent/modules/certs.py` | LiveKit domain: live1/live2 → stream3/stream4 |
| `deploy/scale/V2.1/node5/resources/livekit/livekit-staging.yaml` | Redis password: core → staging |
| `deploy/scale/V2.1/node5/systemd/teqlif-staging.service` | `After=wg-quick@wg0.service` eklendi |
| `deploy/scale/V2.1/secrets.env.template` | `uptime_kuma_db_pass` değişkeni eklendi |
| `backend/app/config.py` | MinIO default endpoint 10.10.0.8 → 10.10.0.1 |

### Açık Görevler

- [x] nodeMonitor'da `UPTIME_KUMA_DB_PASS` değerini al ve node2 `.env.backup`'a ekle ✅
- [ ] node5'te `teqlif-staging-livekit.service` varsa `apply_secrets` ile `livekit-staging.yaml` yeniden uygula

---

## §33 — ClickHouse Veritabanı Yeniden Adlandırma

**Tarih:** Ekim 2026

### Problem

`teqlif_analytics` adı prod/staging ayrımını yansıtmıyordu; `teqlif_analytics_staging` ile simetri eksikti. `config.py` varsayılanı `teqlif_prod_analytics` yazıyordu ama gerçek DB `teqlif_analytics`'ti — isim tutarsızlığı.

### Yapılan Değişiklikler

ClickHouse'da `RENAME DATABASE` komutu olmadığından tablo bazlı atomik migration uygulandı:

```sql
-- Prod
CREATE DATABASE IF NOT EXISTS teqlif_prod_analytics;
RENAME TABLE teqlif_analytics.* TO teqlif_prod_analytics.*;  -- 5 tablo, atomik
DROP DATABASE teqlif_analytics;

-- Staging
CREATE DATABASE IF NOT EXISTS teqlif_staging_analytics;
RENAME TABLE teqlif_analytics_staging.* TO teqlif_staging_analytics.*;
DROP DATABASE teqlif_analytics_staging;
```

Migration sırasında prod ve staging servisleri kısa süre durduruldu (aktif kullanıcı yok).

Env dosyaları yerinde güncellendi:
- node1: `CLICKHOUSE_DB=teqlif_prod_analytics`
- node5: `CLICKHOUSE_DB=teqlif_staging_analytics`

### Kural

- ClickHouse DB adlandırma: `teqlif_prod_analytics` (prod) / `teqlif_staging_analytics` (staging)
- `RENAME TABLE` yöntemi tercih edilir (atomik, veri kopyası gerektirmez)
- Yeni tablo migration'larında her iki DB'ye aynı anda uygulanmalı

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `deploy/scale/V2.1/node2/resources/scripts/clickhouse_backup.sh` | `teqlif_prod_analytics` (§32'de yapılmıştı, şimdi doğru DB'ye karşılık geliyor) |
| `deploy/scale/V2.1/node2/resources/clickhouse/users.d/teqlif.xml` | Grant şablonu `teqlif_prod_analytics.*` |
| `backend/app/config.py` | `clickhouse_db` varsayılanı `teqlif_prod_analytics` |
| `deploy/scale/V2.1/node1/resources/.env.production.template` | `CLICKHOUSE_DB=teqlif_prod_analytics` |
| `deploy/scale/V2.1/node5/resources/.env.staging.template` | `CLICKHOUSE_DB=teqlif_staging_analytics` |
| node1 `.env.production` (git dışı) | `CLICKHOUSE_DB=teqlif_prod_analytics` |
| node5 `.env.staging` (git dışı) | `CLICKHOUSE_DB=teqlif_staging_analytics` |


---

## §34 — Veri Yaşam Döngüsü ve Yedekleme Yapısal Düzeltmeleri

**Tarih:** Ekim 2026

### Problem

Derin mimari analizde tespit edilen 5 yapısal uyumsuzluk: gizlilik sızıntısı, PITR çöküşü, yedek zamanlama hatası, rsync mantık paradoksu ve MinIO ILM gün uyuşmazlığı.

### Yapılan Değişiklikler

**1. DM Arşivi — Gizlilik Sızıntısı (KRİTİK)**
`dm_archive_tasks.py:91` `storage.upload_bytes()` kullanıyordu → public `teqlif` bucket'a yazıyordu.
`uploads.teqlif.com/dm-archive/...` üzerinden anonim erişim riski vardı.
Düzeltme: `storage.upload_bytes_dm()` → private `teqlif-dm` bucket.

**2. WAL / pg_basebackup PITR Uyumsuzluğu (YÜKSEK)**
`pg_basebackup.sh` 2 haftalık yedek (RETENTION_COUNT=2) tutarken `pg_wal_cleanup.sh` 7 günlük WAL siliyordu.
2. basebackup'tan PITR matematiksel olarak imkansızdı.
Düzeltme: `pg_wal_cleanup.sh` RETENTION_DAYS=7 → 14.

**3. Offsite Sync Zamanlama Hatası (YÜKSEK)**
`teqlif-offsite-sync.timer` 04:00 UTC'de çalışıyor, MinIO yedek 05:30, mail yedek 06:15.
Offsite'a her zaman bir önceki günün yedekleri gidiyordu.
Düzeltme: Timer 04:00 → 07:00 UTC.

**4. Loki Rsync Paradoksu (ORTA)**
`loki_backup.sh` `--ignore-existing` + `--delete-after` birlikte kullanılıyordu.
nodeMonitor'da 30 günde silinen chunk'lar node2 backup'ından da siliniyordu → 90 gün değil 30 gün saklama.
Düzeltme: `--delete-after` kaldırıldı; silme `find -mtime +90 -delete`'e bırakıldı.

**5. MinIO ILM Normal Gün Uyuşmazlığı (DÜŞÜK)**
`minio_backup.sh` başarılı backup sonrası ILM'yi 4 güne basıyordu.
`archive_recordings_task` 2 günlük tetikleyicisiyle 2 günlük fazla video node1 NVMe'de birikiyordu.
Düzeltme: MINIO_ILM_NORMAL_DAYS=4 → 2.

### Kural

- DM arşiv yüklemelerinde her zaman `upload_bytes_dm()` kullanılır (private bucket)
- WAL retention ≥ basebackup age — her zaman eşleştirilmeli
- Offsite sync yedeklerin tamamlanma saatinden sonra zamanlanmalı
- rsync'te `--delete-after` ve `--ignore-existing` birlikte kullanılmaz; silme her zaman `find -mtime` ile yapılır
- MinIO ILM süreleri: normal=2 gün, emergency=7 gün

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `backend/app/tasks/dm_archive_tasks.py` | `upload_bytes()` → `upload_bytes_dm()` |
| `deploy/scale/V2.1/node2/resources/scripts/pg_wal_cleanup.sh` | `RETENTION_DAYS=7` → `14` |
| `deploy/scale/V2.1/node2/systemd/teqlif-offsite-sync.timer` | `04:00` → `07:00 UTC` |
| `deploy/scale/V2.1/node2/resources/scripts/loki_backup.sh` | `--delete-after` kaldırıldı |
| `deploy/scale/V2.1/node2/resources/scripts/minio_backup.sh` | `MINIO_ILM_NORMAL_DAYS=4` → `2` |

---

## §35 — Forensic Bulgular: DM Medya Orphan, Redis Eviction, Backup Kapsamı

**Tarih:** Ekim 2026

### Problem

§34 sonrası ikinci tur derin analizde tespit edilen 5 yeni yapısal hata.

### Yapılan Değişiklikler

**1. DM Medya Yetim Nesne Sızıntısı (KRİTİK)**
`worker.py:751-753` cleanup_old_media_messages_task içinde `storage.delete_object()` (public bucket) çağrılıyordu.
DM medyaları `teqlif-dm` private bucket'ta olduğu için hiç silinmiyordu; DB referansı kopuyor, MinIO'da orphan object birikiyordu.
Düzeltme: `delete_object()` → `delete_object_dm()`.

**2. Redis Bellek Tahliye Politikası (YÜKSEK)**
`redis-core.conf` `allkeys-lru` kullanıyordu.
Bu politika bellek dolunca ARQ kuyrukları ve canlı açık artırma state'ini sessizce silebilirdi.
Düzeltme: `allkeys-lru` → `volatile-lru` — yalnızca TTL'i olan önbellek anahtarları evict edilir, TTL'siz kuyruklar/state'ler korunur.

**3. ClickHouse Backup Retention Eksikliği (ORTA)**
`clickhouse_backup.sh` temizlikte yalnızca `*.tar.gz` arıyordu.
Yöntem 1 (dizin snapshot) ve Yöntem 2 (`.zip`) dosyaları birikerek node2 HDD'yi dolduracaktı.
Düzeltme: `*.zip` ve `-type d` temizliği eklendi.

**4. Off-site Sync Eksik Yedekler (ORTA)**
`offsite_sync.sh` `uptime_kuma` ve `nodemonitor_config` dizinlerini buluta göndermiyordu.
Düzeltme: İki yeni `sync_dir` satırı eklendi.

**5. pg_basebackup Pazar Canlı Trafik Çakışması (ORTA)**
Timer 08:30 UTC = 11:30 TR — pazar sabahı trafiğin tavan yaptığı saat.
`--checkpoint=fast` + streaming sıkıştırma node1 NVMe ve ağını yükleyerek API p99 latency artışına yol açacaktı.
Düzeltme: Timer 08:30 UTC → 02:00 UTC (ML eğitimleri bitmeden önce, trafik yokken).

### Kural

- DM ile ilgili her storage işlemi `_dm` sonekli fonksiyonla yapılır (`upload_bytes_dm`, `delete_object_dm`)
- Redis konfigürasyonunda ARQ/açık artırma state paylaşan bir örnekte `allkeys-lru` yasak — `volatile-lru` zorunlu
- Backup temizliğinde script tüm çıktı formatlarını (`.tar.gz`, `.zip`, dizin) kapsamalıdır
- Off-site sync listesi tüm backup dizinlerini içermelidir; yeni backup scripti eklenince `offsite_sync.sh` güncellenir
- pg_basebackup gece 02:00 UTC sabitlenidir — canlı trafik saatine yaklaştırılmaz

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `backend/app/worker.py` | `delete_object()` → `delete_object_dm()` (DM medya cleanup) |
| `deploy/scale/V2.1/node1/resources/redis/redis-core.conf` | `allkeys-lru` → `volatile-lru` |
| `deploy/scale/V2.1/node2/resources/scripts/clickhouse_backup.sh` | `.zip` ve dizin temizliği eklendi |
| `deploy/scale/V2.1/node2/resources/scripts/offsite_sync.sh` | `uptime_kuma`, `nodemonitor_config` eklendi |
| `deploy/scale/V2.1/node2/systemd/teqlif-pg-basebackup.timer` | `08:30` → `02:00 UTC` |

---

## §37 — Forensic Bulgular: Cüzdan Atomik Transfer, Açık Artırma Downgrade, LiveKit HAProxy, PgBouncer IaC

**Tarih:** Ekim 2026

### Problem

Kapsamlı mimari inceleme sonrası tespit edilen 4 yeni bulgu.

### Yapılan Değişiklikler

**1. Cüzdan Transferi Bakiye Güncellemesi Eksikliği (KRİTİK)**
`transfer_teqlik.py` kullanıcılar arası transferde yalnızca `TeqlikTransaction` log kaydı yazıyor, `users.teqlik_balance` kolonunu hiç güncellemiyordu.
Gönderenin bakiyesi düşmüyor, alıcının bakiyesi artmıyordu — gizli bir double-spend açığıydı.
Düzeltme: `AND teqlik_balance >= :amt RETURNING` koşullu atomik UPDATE + alıcı UPDATE eklendi (`toggle_listing.py` ve `wallet.py:gift` ile aynı pattern).

**2. Açık Artırma Race Condition Sync Downgrade (YÜKSEK)**
`auction_commands.py` race condition handler'ında Redis `execute_bid` başarısız olunca DB'deki `last_bid` Redis'e yazılıyordu.
Eğer DB'ye daha geç commit olan düşük teklif `created_at` sıralamasında önce gelirse, Redis'teki yüksek teklif ezilerek downgrade olabiliyordu.
Düzeltme: `update_bid_state` çağrısı öncesinde `get_state()` ile Redis'teki mevcut değer okunur; yalnızca `last_bid > redis_current` ise yazılır.

**3. LiveKit HAProxy Olmayan 127.0.0.1:6379 (YÜKSEK)**
`node3/4 livekit.yaml` `127.0.0.1:6379` ile "HAProxy local proxy" aracılığıyla Redis'e bağlanacağını varsayıyordu.
Bootstrap scriptlerinde HAProxy kurulumu yoktu; sıfırdan kurulan node3/4'te LiveKit başlar başlamaz crash loop'a girerdi.
Düzeltme: `127.0.0.1:6379` → `10.10.0.1:6379` (WireGuard üzerinden doğrudan); Redis `bind 127.0.0.1 10.10.0.1` zaten WG IP'de dinliyor, node1 UFW wg0 mesh trafiğine izin veriyor.
Operasyonel not: Node1 tamamen çöker ve `redis_failover.sh` Node2'yi master yaparsa, operatör livekit.yaml'ı `10.10.0.2:6379` yapıp LiveKit'i yeniden başlatmalıdır.

**4. PgBouncer IaC Borcu (DÜŞÜK)**
Canlı Node1'de `pgbouncer.service` aktif çalışıyor (`/etc/pgbouncer/pgbouncer.ini` mevcut) ama konfigürasyon şablonu repoda yoktu.
Düzeltme: Canlı dosyadan `deploy/scale/V2.1/node1/resources/pgbouncer/pgbouncer.ini` oluşturuldu.
Yapılandırma: `transaction` pool modu, `max_client_conn=200`, `default_pool_size=20`, `scram-sha-256` auth, port 6432.

### Kural

- Teqlik bakiye değişimi (transfer, hediye, ödeme) her zaman `AND balance >= :cost RETURNING` atomik SQL pattern'ı ile yapılır
- Race condition sync handler'larında mevcut state kontrol edilmeden üzerine yazılmaz
- Yeni node bootstrap'ta bağımlılıklar (HAProxy, PgBouncer vb.) açıkça kurulur veya direkt adres kullanılır
- Canlıda çalışan her servis konfigürasyonu repoda şablon olarak bulunur

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `backend/app/use_cases/wallet/commands/transfer_teqlik.py` | Atomik bakiye UPDATE eklendi |
| `backend/app/use_cases/auctions/commands/auction_commands.py` | Sync handler'a `redis_current` karşılaştırması eklendi |
| `deploy/scale/V2.1/node3/resources/livekit/livekit.yaml` | `127.0.0.1:6379` → `10.10.0.1:6379` |
| `deploy/scale/V2.1/node4/resources/livekit/livekit.yaml` | `127.0.0.1:6379` → `10.10.0.1:6379` |
| `deploy/scale/V2.1/node1/resources/pgbouncer/pgbouncer.ini` | Canlıdan alınan şablon repoya eklendi |

---

## §38 — Güvenlik Hardening: 9 Kod Düzeyinde Açık Kapatıldı

**Tarih:** Ekim 2026  
**Tetikleyici:** Bağımsız güvenlik analizi — 10 bulgu, 9'u kod düzeyinde düzeltilebilir, 1'i altyapı (belgelenip ertelenmiştir)

### Sorun

Kapsamlı bir güvenlik incelemesi sonucunda aşağıdaki bulgular tespit edildi:

| # | Açık | Etki |
|---|------|------|
| S1 | **SSRF** — `nsfw_service.py` kullanıcı sağlanan URL'yi doğrulamadan httpx ile fetch ediyordu | RFC1918 iç ağ erişimi, metadata servisleri |
| S2 | **2FA Bypass** — `verify_password` çağrısı Google adımı tamamlanmadan yapılabiliyordu | Admin paneline tek adımda erişim |
| S3 | **IDOR** — `/calls/{id}/status` sahiplik kontrolü yoktu | Herhangi bir kullanıcının arama durumu okunabilir |
| S4 | **WS token_version eksikliği** — 3 WS endpoint (messages, notifications, chat) token_version kontrol etmiyordu | Revoke edilmiş token geçerliydi |
| S5 | **Ban cache gecikmesi** — Ban/delete sonrası Redis session cache temizlenmiyordu | Banlı kullanıcı API'ye erişmeye devam edebilirdi |
| S6 | **Log injection** — JWT `sub` alanı doğrulanmadan loglara yazılıyordu | Log sahteciliği |
| S7 | **Metrics spoofing** — `/metrics` IP kontrolü `x-forwarded-for` header'ından alınıyordu | Header manipülasyonuyla bypass |
| S8 | **DM presign TTL fazla uzun** — 7 günlük presigned URL cache'leniyordu | URL sızması halinde uzun geçerlilik penceresi |
| S9 | **Nginx hidden file** — `.git`, `.env` gibi gizli dosyalara erişim engellenmiyor | Kaynak kodu / konfigürasyon ifşası |

### Çözüm

**S1 — SSRF Koruması** (`nsfw_service.py`):
- `_is_safe_url(url)` fonksiyonu eklendi
- Yalnızca `http`/`https` şeması kabul edilir
- `settings.uploads_host` ve `settings.minio_public_base` whitelist'i
- `ipaddress` modülü ile RFC1918, loopback, link-local, reserved IP bloklandı
- `localhost`, `metadata.google`, `169.254.x.x` hostname'leri bloklandı
- `follow_redirects=False` — yönlendirme ile bypass engellendi

**S2 — 2FA Step Ticket** (`admin_auth.py`):
- `verify_google` başarısında Redis'e `admin_step1:{ticket}` key'i yazılır (120s TTL)
- `verify_password` bu ticket'ı `Body(...)` olarak alır, Redis'te doğrular ve siler
- Ticket olmadan `verify_password` çağrısı `401` döner

**S3 — IDOR Düzeltmesi** (`calls.py`):
- `/calls/{id}/status` endpoint'ine sahiplik kontrolü eklendi:
  `if current_user.id not in (call.caller_id, call.callee_id): raise ForbiddenException()`

**S4 — WS token_version** (`messages.py`, `notifications.py`, `chat.py`):
- 3 WS handler'a da DB'den alınan `user.token_version` ile `_decode_token_version(token)` karşılaştırması eklendi
- Uyuşmazlıkta `4001` ile bağlantı kesilir

**S5 — Ban Cache Temizleme** (`admin_data.py`):
- `update_user_info`: status → PASSIVE olduğunda `token_version++` + `invalidate_user_session_cache()`
- `delete_user`: `token_version++` + `invalidate_user_session_cache()`
- Her iki fonksiyon da cache temizleme hatasını sessizce yutar (Redis down toleransı)

**S6 — Log Injection** (`middleware_context.py`):
- `raw_sub = payload.get("sub")` alındıktan sonra `str(raw_sub).isdigit()` kontrolü
- Sayı olmayan `sub` değerleri log context'ine yazılmaz

**S7 — Metrics IP Kontrolü** (`main.py`):
- `x-forwarded-for` header'ı yerine `request.client.host` kullanılıyor
- Cloudflare arkasında çalışan serviste `client.host` her zaman Cloudflare IP'sidir — ek nginx `real_ip_from` konfigürasyonu gerektirir (bkz. infra notu)

**S8 — DM Presign TTL** (`get_messages_query.py`):
- `_PRESIGN_TTL`: `timedelta(days=7)` → `timedelta(minutes=30)`
- `_CACHE_TTL_SECS`: `6 * 24 * 3600` → `25 * 60`

**S9 — Nginx Hidden File** (`teqlif.com.conf`):
```nginx
location ~ /\. {
    deny all;
}
```

### Ertelenen Altyapı Değişiklikleri (Kod Dışı)

| Açık | Durum | Not |
|------|-------|-----|
| Webmail HTTP-only + CF Flexible | Ertelenmiş | Port 443 Stalwart'ta, refactor gerektirir |
| CF Origin bypass (UFW) | Ertelenmiş | UFW'ye Cloudflare IP range kuralları eklenmeli |

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `backend/app/services/ml/nsfw_service.py` | `_is_safe_url()` eklendi, `follow_redirects=False` |
| `backend/app/routers/admin_auth.py` | Redis step-ticket 2FA flow |
| `backend/app/routers/calls.py` | IDOR ownership check |
| `backend/app/routers/messages.py` | token_version WS check |
| `backend/app/routers/notifications.py` | token_version WS check |
| `backend/app/routers/chat.py` | token_version WS check |
| `backend/app/routers/admin_data.py` | ban/delete token_version++ + cache invalidation |
| `backend/app/security/middleware_context.py` | sub isdigit() validation |
| `backend/main.py` | metrics client.host |
| `backend/app/use_cases/messages/queries/get_messages_query.py` | presign TTL 30 dakika |
| `deploy/scale/V2.1/node1/resources/nginx/teqlif.com.conf` | hidden file deny |

---

## §39 — ClickHouse V1.1 Optimizasyonları (commit 0e1d1c32 + a635adec)

### Bağlam

node2 (D-2123IT, 8C HDD 442 IOPS) ClickHouse için kritik bir darboğaz. Her CH query thread yüksek RAM kullanıyordu ve OLAP sorgularında query-level sınır yoktu.

### Uygulanan Değişiklikler

**1. CH Config — `max_threads` + `max_execution_time`**

`deploy/scale/V2.1/node2/resources/clickhouse/users.d/teqlif.xml`:
- `default` profili: `max_threads=2`, `max_memory_usage=4GB`
- `teqlif` profili: `max_threads=2`, `max_memory_usage=6GB`, `max_memory_usage_for_all_queries=8GB`, `max_execution_time=30`

8 core'lu sunucuda 2 thread ile arka plan merge thread'lerinin CPU'ya erişimi korunur. 30 sn timeout runaway sorguları öldürür.

**2. toString() Gereksiz Cast'ler Kaldırıldı**

`database_clickhouse.py` `get_direct_sale_suggestions()`:
```python
# Önce (gereksiz string cast):
toFloat64OrNull(toString(viewer_count))   # UInt32
toFloat64OrNull(toString(quantity))       # UInt8
toFloat64OrNull(toString(unit_price))     # Nullable(Decimal)

# Sonra (doğrudan):
toFloat64(viewer_count)
toFloat64(quantity)
toFloat64OrNull(unit_price)
```

**3. UNION Sorgusunda UInt32 Tutarlılığı**

`analytics.py` `get_stream_report()` benzersiz izleyici sorgusu:
- `toString(user_id)` → `user_id` (UInt32, cast yok)
- `countDistinct(uid)` → `uniq(uid)` (UInt32 için daha hızlı HyperLogLog)
- `IS NOT NULL / != ''` → `!= 0` (UInt32 için doğru karşılaştırma)

**4. compute_seller_badges_task — Tek CH Sorgusu**

İki ayrı 30-günlük `user_events` taraması → bir sorgu + Python'da p75/p50 hesaplama:
```python
convs = sorted(r[1]/r[2] for r in rows if r[2] > 0)
totals = sorted(int(r[2]) for r in rows)
trusted_threshold = max(convs[int(len(convs) * 0.75)], 0.50)
active_threshold  = max(totals[len(totals) // 2], 3)
```

**5. mv_listing_events_daily — AggregatingMergeTree MV**

`database_clickhouse.py`'e MV tanımı eklendi; `init_clickhouse()`'da oluşturulur:
```sql
CREATE MATERIALIZED VIEW IF NOT EXISTS mv_listing_events_daily
ENGINE = AggregatingMergeTree()
ORDER BY (day, item_id)
AS
SELECT toDate(timestamp) AS day, item_id,
    countIfState(event_type = 'view')                       AS views_state,
    countIfState(event_type = 'detail_dwell')               AS dwells_state,
    uniqIfState(user_id, event_type = 'bid_hesitation')     AS hesitations_state,
    countIfState(event_type = 'listing_sold')               AS sales_state,
    uniqState(user_id)                                      AS unique_users_state
FROM user_events WHERE item_type = 'listing'
GROUP BY day, item_id
```

`pro_insights_use_case.py` funnel sorgusu raw `user_events` taraması yerine MV'yi okur:
```sql
SELECT countIfMerge(views_state), countIfMerge(dwells_state), uniqIfMerge(hesitations_state)
FROM mv_listing_events_daily
WHERE item_id IN ({ids}) AND day >= today() - 30
```

**6. XML Placeholder Fix**

`users.d/teqlif.xml`'deki `<password_sha256_hex><default_password_sha256></password_sha256_hex>` placeholder'ı geçersiz XML'di — ClickHouse restart'ta SAXParseException veriyordu. `<password></password>` olarak düzeltildi. Default user `127.0.0.1` ile kısıtlandığından boş şifre güvenlidir.

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `deploy/scale/V2.1/node2/resources/clickhouse/users.d/teqlif.xml` | max_threads=2, max_execution_time=30, XML fix |
| `backend/app/database_clickhouse.py` | toString() cast fix + mv_listing_events_daily MV |
| `backend/app/routers/analytics.py` | UNION UInt32 + uniq() |
| `backend/app/worker.py` | compute_seller_badges 2 sorgu → 1 + Python quantile |
| `backend/app/use_cases/analytics/pro_insights_use_case.py` | funnel → MV |
| `backend/app/use_cases/analytics/hot_leads_use_case.py` | heat score sorgusu → MV (maxState eklendi) |

---

## 32. Stream V1.7 — Multi-Node Fan-Out, Relay, Failover, Concat (commit `4b10cac6`)

### Sorun

Tek LiveKit node tüm izleyicilere video dağıtıyordu. Ağ çıkışı (net_tx_mbps) dar boğaz oluşturuyordu. Node çöktüğünde host ve izleyiciler yayını kaybediyordu.

### Kararlar

**1. On-Demand Relay (Kural 1)**  
Source node `net_tx_mbps > 800` eşiğini 15s boyunca aşarsa `live:relay:needed:{room}` Redis key yazar → relay node aynı room'u başka bir LiveKit node'dan yayınlar (`{room}_relay_{relay_node_id}`). İlk video frame sonrası `live:relay:ready:{room}` yazar (TTL=30s, 10s heartbeat). `resolve_stream_endpoint()` izleyicileri bu relay'e yönlendirir.

**2. Failover (Kural 3)**  
Source node çöküp `edge:metrics:{node_id}` Redis key'i kaybolursa `RefreshStreamTokenQuery` `NODE_UNAVAILABLE` (503) döner. Flutter host `_doFailover()` çalıştırır: `failoverStream()` → yeni node + yeni room `{base}_p{N}` → kamera/mikrofon ile yeniden bağlanır.

**3. Co-host Relay**  
Co-host viewer'dan publisher'a geçişte LiveKit `ParticipantNotFound` (relay room) hatasını `AcceptCohostInviteCommand` yakalar → source token döner → Flutter relay→source reconnect yapar. `live:cohost:joined/left:{stream_id}` pub/sub ile RelayManager co-host için ayrı relay subprocess başlatır.

**4. Dağıtık Concat (Kural 2)**  
`stream_concat_task` ARQ cron (2dk) tüm node'larda çalışır. `nx=True` Redis kilit ile yalnızca bir node parçaları birleştirir. `is_concat_result=True` kayıt birleşik dosyayı işaret eder.

### DB Değişiklikleri (`zzzzzu_v17_stream_multi_node`)

- `live_streams.source_node_id VARCHAR(50)` — kaynak LiveKit node
- `stream_recordings.is_concat_result BOOLEAN DEFAULT FALSE` — N-parçalı birleşik kayıt
- `stream_recordings.part_number SMALLINT` — failover sırası
- `GRANT DELETE ON stream_recordings TO teqlif_agent`

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `backend/app/services/edge_orchestrator.py` | `is_node_healthy`, `allocate_node(exclude_node_id)`, `resolve_stream_endpoint` |
| `backend/app/use_cases/streams/commands/start_stream.py` | `source_node_id` kaydediliyor |
| `backend/app/use_cases/streams/commands/join_stream.py` | Relay routing |
| `backend/app/use_cases/streams/commands/lifecycle_commands.py` | `source_node_id` pub/sub payload'a eklendi |
| `backend/app/use_cases/streams/commands/cohost_commands.py` | `ParticipantNotFound` relay geçişi; cohost joined/left pub/sub |
| `backend/app/use_cases/streams/commands/failover_stream.py` | Yeni — node seçimi + `{base}_p{N}` room |
| `backend/app/use_cases/streams/queries/refresh_stream_token.py` | Yeni — `NodeUnavailableException` node sağlık kontrolü |
| `backend/app/tasks/stream_concat_task.py` | Yeni — ARQ cron, nx=True dağıtık kilit |
| `backend/app/routers/streams.py` | `GET /{id}/token` → RefreshStreamTokenQuery; `POST /{id}/failover` |
| `backend/app/routers/webhooks.py` | `_relay_` oda adları filtreleniyor |
| `backend/app/worker.py` | `stream_concat_task` cron kaydı |
| `backend/app/core/exceptions.py` | `NodeUnavailableException` (503) |
| `deploy/scale/V2.1/teqlif-agent/livekit_relay.py` | Yeni — source→relay subprocess, H3 HIGH kalite, Redis heartbeat |
| `deploy/scale/V2.1/teqlif-agent/modules/relay.py` | Yeni — RelayManager, tx izleme, devre kesici, co-host subprocess, H6 warmup |
| `deploy/scale/V2.1/teqlif-agent/livekit_subscriber.py` | `--host-identity` ile host ayrılınca dur |
| `deploy/scale/V2.1/teqlif-agent/modules/recorder.py` | `--host-identity` subprocess'e iletiliyor; `_sync_recordings` `source_node_id` dahil |
| `deploy/scale/V2.1/teqlif-agent/agent.py` | `RelayManager` modül yükleniyor |
| `mobile/lib/services/stream_service.dart` | `failoverStream`, `refreshStreamToken` |
| `mobile/lib/services/stream_connection_manager.dart` | `upgradeToCoHost` relay→source reconnect |
| `mobile/lib/screens/live/viewmodels/host_stream_view_model.dart` | `NODE_UNAVAILABLE` → `_doFailover` |
| `mobile/lib/screens/live/viewmodels/swipe_live_view_model.dart` | `acceptAndUpgradeCoHost` (MVVM ihlali giderildi) |
| `backend/alembic/versions/zzzzzu_v17_stream_multi_node.py` | Migration |

---

## 40. Merkezi CreditGate Sistemi — Tek Execution Noktası (commit `b0071cea`)

### Problem

Boost, Blast, AI Açıklama ve Reaktivasyon özelliklerinin kredi/TEQlik mantığı; `listing_detail_screen.dart`, `create_listing_screen.dart` ve `profile_screen.dart` içinde dağınık HTTP çağrıları, ayrı `AlertDialog` widget'ları ve tekrarlanan bakiye/limit hesapları olarak bulunuyordu. Bir maliyet veya limit değişikliği 3 ekranda ayrı ayrı güncelleme gerektiriyordu.

### Karar

Tüm kredili feature'lar için **tek bir onay kapısı (CreditGate)** mimarisi kuruldu:
- Backend: `credit_service.py` tüm limit/maliyet/Redis mantığının tek kaynağı
- Mobile: `CreditGateService` tüm feature execution'ların tek noktası
- Ekranlar yalnızca `CreditGateSheet.show(feature:, listingId:)` çağırır

### Mimari

```
Ekranlar (listing_detail / create_listing / profile)
    │  CreditGateSheet.show(feature: CreditFeature.boost, listingId: id)
    ▼
CreditGateSheet (ConsumerStatefulWidget)
    │  initState → notifier.loadData(feature, listingId, service)
    │  confirm   → notifier.confirm(() => service.execute(feature, ...))
    ▼
CreditGateNotifier (AutoDisposeNotifier<CreditGateState>)
    │  isLoadingData / loadError / data / isConfirming / selectedCount
    │  freeUsed / paidCount / teqlikCost  ← blast maliyet hesabı burada
    ▼
CreditGateService
    │  fetchData(feature)     → analytics_service.fetchCreditGateData()
    │  execute(feature, ...)  → feature'a özgü endpoint
    │    boost        → POST /ads/campaigns
    │    blast        → analytics.sendMassNotificationForListing()
    │    reactivation → PATCH /listings/{id}/toggle
    │    aiDesc       → CreditGateResult.success()  (server-side deduction)
    ▼
CreditGateResult { success, errorKey, payload }
```

### Backend Kontrat

Her credit endpoint (`/ads/boost-credits`, `/leads/blast-credits`,
`/listings/ai-desc-credits`, `/analytics/reactivation-credits`) artık
`cost_teqlik` alanını döndürür. `/leads/blast-credits` hem `per_op_cap`
hem `per_blast_cap` (geriye dönük uyumluluk) döndürür.

### Güvenlik Düzeltmeleri

| Kod | Sorun | Düzeltme |
|-----|-------|----------|
| A-01 | `ai_desc` kredi düşürme exception'ı yutuluyordu (sessiz bakiye kaçağı) | `raise` eklendi — düşürme başarısızsa 500, açıklama teslim edilmez |
| A-02 | Standart kullanıcı `increment()` çağrılmıyordu — Redis'te iz yok | Tüm user type'lar için `increment()` çağrısı, abuse detection mümkün |
| A-03 | `get_used()` / `increment()` Redis hatası sessiz `return 0` | `logger.warning` + docstring'de fail-open kararı belgelendi |

### aiDesc Kasıtlı Asimetrisi

`CreditGateService.execute(aiDesc)` `CreditGateResult.success()` döner — execution ekranda yapılır.
Kredi düşümü generate endpoint'inde server-side gerçekleştiği ve `aiDescProvider` state machine'i
(streaming, typing animasyonu) generate'i yönettiği için bu kasıtlı bir trade-off'tur.

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `backend/app/services/credit_service.py` | CreditFeature enum, _PREMIUM_TYPES, tüm limit/maliyet/Redis mantığı |
| `backend/app/routers/ads.py` | cost_teqlik eklendi, CreditFeature enum |
| `backend/app/routers/leads.py` | cost_teqlik + per_op_cap eklendi |
| `backend/app/routers/listings.py` | cost_teqlik eklendi, ai_desc A-01 fix |
| `backend/app/routers/analytics.py` | cost_teqlik eklendi |
| `backend/app/use_cases/listings/commands/toggle_listing.py` | CreditFeature enum |
| `backend/app/use_cases/listings/queries/get_reactivation_cost.py` | CreditFeature enum |
| `mobile/lib/models/credit_gate_data.dart` | CreditFeature, CreditGateData, CreditGateResult, fallbackCostTeqlik |
| `mobile/lib/services/credit_gate_service.dart` | Yeni — 4 feature execution |
| `mobile/lib/screens/viewmodels/credit_gate_view_model.dart` | Yeni — CreditGateState + CreditGateNotifier |
| `mobile/lib/ui_library/components/overlays/credit_gate_sheet.dart` | Yeni imza; dahili loading + blast selector |
| `mobile/lib/screens/listing_detail_screen.dart` | _boostListing + _sendMassNotification → yeni API; _MassNotificationDialog silindi |
| `mobile/lib/screens/profile_screen.dart` | reactivation → CreditGateSheet.show |
| `mobile/lib/screens/create_listing_screen.dart` | ai_desc gate → CreditGateSheet.show |
| `mobile/lib/services/analytics_service.dart` | fetchCreditGateData + fallbackCostTeqlik |
| `documents/language/app_*.arb` | creditGate* key'leri (5 dil) |

---

## 41. CreditGate `fetchCreditGateData` Hata Düzeltmesi (`2798f516`)

### Problem

Tüm CreditGate feature'ları (boost, blast, aiDesc, reactivation) açılışta "Bir hata oluştu" gösteriyordu. `CreditGateSheet` loading aşamasında `fetchCreditGateData` null döndürüyordu.

**Kök neden 1 (Flutter):** `analytics_service.dart:646` — `/users/me` çağrısı backend'de `/api/users/{username}` route'una eşleşiyordu (`username="me"`). Bu kullanıcı adında kayıt yok → USER_NOT_FOUND 404 → `fetchCreditGateData` null → `loadError: 'errorGeneric'`.

**Kök neden 2 (Backend):** `UserOut` şemasında `wallet_balance` alanı yoktu. `/api/auth/me` doğru endpoint olsa bile TEQlik bakiyesi dönmediğinden `teqlikBalance` her zaman 0 görünüyor, `canAfford` = false → ücretli boost/blast mümkün olmuyordu.

### Karar

1. **Flutter:** `/users/me` → `/auth/me` (tek satır) — authenticated kullanıcı endpoint'i.
2. **Backend `UserOut`:** `wallet_balance: int = Field(default=0, validation_alias='teqlik_balance')` eklendi — ORM alanı `teqlik_balance`, JSON key `wallet_balance`.

**Kapsam:** `UserOut` yalnızca auth endpoint'lerinde (`/api/auth/me`, `/api/auth/me` PATCH, login token response) kullanılıyor. Public profil endpoint'i farklı response döndürüyor — başka kullanıcının bakiyesi sızmıyor.

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `mobile/lib/services/analytics_service.dart:646` | `/users/me` → `/auth/me` |
| `backend/app/schemas/user.py` | `UserOut`'a `wallet_balance` eklendi |

---

## 42. teqlif-agent İzleme Düzeltmeleri — i18n Key Format + Watchdog Registry Guard (commit `7e15262a`)

### Problem

İki ayrı sahte alarm kaynağı:

**1. i18n "pack eksik" uyarıları:** `certs.py._check_i18n()` eski `pack:{lang}` ve `version:{lang}` key'lerini arıyordu. Backend (`i18n.py`) çok önce `i18n:{lang}` (TTL 25 saat) formatına geçmişti. `pack:*` hiçbir zaman yazılmadığından her kontrol döngüsünde uyarı tetikleniyordu.

**2. "Job yanıt vermiyor" uyarıları:** Wallet cron job'ları schedule.yaml'a 24 Ekim commit'iyle eklendi (`2504e505`) ama agent'lar `sudo teqlif-restart` olmadan güncellenmedi. Eski schedule.yaml bu job'ları içermediğinden `_load_batch_registry()` onları döndürmüyor; `_sync_from_redis()` her job için `registry.get(job_name, 60)` → default `expected_every_m=60` DB'ye yazıldı. 90 dakika sonra stale eşiği aşıldı. Redis restart (~03:40 UTC 25 Ekim) sırasında node2 geçici lider oldu → "her 60 dk" uyarısı gönderildi.

Yapısal sorun: registry'de olmayan job'lar yine de `expected_every_m=60` ile DB'ye kaydediliyordu.

### Karar

**certs.py:** `pack:{lang}` → `i18n:{lang}`, `version:{lang}` kontrolü kaldırıldı.

**watchdog.py:** `_sync_from_redis()` artık registry'de olmayan job'ları atlar — `expected_every_m` yalnızca schedule.yaml'da tanımlı job'lar için yazılır.

```python
# ÖNCE — her job için default 60 yazılıyor
expected = registry.get(job_name, 60)
await self._db.mark_ok(job_name, last_ok_at=ts, expected_every_m=expected)

# SONRA — registry dışı job'lar atlanıyor
expected = registry.get(job_name)
if expected is None:
    logger.debug("Registry'de tanımsız job atlandı: %s", job_name)
    continue
await self._db.mark_ok(job_name, last_ok_at=ts, expected_every_m=expected)
```

**verify_purchase_command.py:** IAP velocity limit fallback fiyat tablosu (`_PRODUCT_TRY_PRICES`) gerçek App Store fiyatlarıyla eşlendi (₺149.99/349.99/599.99/999.99). Önceki değerler ~3× düşüktü; `try_amount=0` gelen direkt API çağrılarında velocity limit etkin olmayabiliyordu.

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `deploy/scale/V2.1/teqlif-agent/modules/certs.py` | `pack:{lang}` → `i18n:{lang}`, `version:{lang}` kaldırıldı |
| `deploy/scale/V2.1/teqlif-agent/modules/watchdog.py` | Registry dışı job'lar DB'ye yazılmıyor |
| `backend/app/use_cases/wallet/commands/verify_purchase_command.py` | Fallback fiyatlar güncellendi |

---

## 43. Hediye Bildirimleri + Toplu Bildirim Butonu Düzeltmeleri (commit `234e4183` `9b999cd9`)

### Problem 1 — Hediye Push Bildirimleri Boş

8 hediye tier'ına (clap/tea/fire/diamond/crown/golden_hammer/rocket/trophy) genişletme sonrası push bildirimleri tamamen boş geliyordu. Backend `wallet.py` `push_notification()` çağrısında `title` ve `body` hiç set edilmiyordu: `i18n` dict olmadan `notif.get("title", "") → ""`.

**Karar:**

`wallet.py send_gift` endpoint'ine `i18n` dict eklendi:
```python
_gift_arb_key = "giftName" + "".join(p.title() for p in body.gift_name.split("_"))
# golden_hammer → giftNameGoldenHammer
"i18n": {
    "title_key": "notifGiftReceivedTitle",
    "body_key": "notifGiftReceivedBody",
    "body_params": {"sender": ..., "gift_name": _gift_arb_key, "teqlik": ...},
}
```

`notification_service.py _fmt` resolver'ı `giftName*` prefix değerlerini `cat_*` gibi ARB'den çözecek şekilde genişletildi. 5 dil ARB'e (`app_tr/en/de/ar/ru.arb`) `notifGiftReceivedTitle` + `notifGiftReceivedBody` eklendi.

### Problem 2 — Toplu Kitle Bildirimi Butonu Pasif İlan Aktifleşince Güncellenmiyordu

`GET /listings/{id}` 60 saniyelik Redis cache (`cqrs:listing:{id}:*`) kullanıyor. `ToggleListingCommand` ilan durumunu DB'de güncelliyordu ama bu cache'i **asla silmiyordu**. Kullanıcı ilanı aktif ettikten hemen sonra `_refreshListingData()` cache'den bayat `status: "passive"` alıyordu → `massNotifEligibility → MassNotifUnavailable` → buton pasif kalıyordu.

**Karar:**

`toggle_listing.py`'de commit sonrası `invalidate_cache(f"listing:{listing_id}")` eklendi — hem aktif→pasif hem pasif→aktif geçişte detail cache temizleniyor.

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `backend/app/routers/wallet.py` | `send_gift`: `i18n` dict + gift ARB key hesaplama |
| `backend/app/services/notification_service.py` | `_fmt`: `giftName*` prefix resolver eklendi |
| `documents/language/app_{tr,en,de,ar,ru}.arb` | `notifGiftReceivedTitle` + `notifGiftReceivedBody` eklendi |
| `backend/app/use_cases/listings/commands/toggle_listing.py` | Toggle sonrası `invalidate_cache(f"listing:{id}")` |

## 44. Satılmış İlanları Profilde Göster + Satış Detayı Navigasyonu (commit `3a350bd8`)

### Problem

Public profil ekranında başka bir kullanıcı, `tucibeyin`'in satılmış ilanlarını hiç göremiyordu (2/15). Sahip kendi profilinde 15 görüyordu çünkü `GetMyListingsQuery` tüm statüleri döndürüyor; `SearchListingsQuery` ise yalnızca `ACTIVE` filtreliyordu. Satılmış ilanların `Satıldı` badge'i yoktu ve detay ekranında satış kaydına giden bir yol da yoktu.

### Karar

**Profil görünümünde** (`user_id` verildiğinde) `SearchListingsQuery` artık hem `ACTIVE` hem `SOLD` ilanları döndürüyor.  
Satılmış ilanlar için `DirectSale` tablosundan `sale_id` batch lookup yapılıyor ve response'a ekleniyor.

`GET /listings/{id}/sale-reference` yeni endpoint'i, satılmış ilanın kaydını arar (önce DirectSale, sonra Auction) ve type+data döndürür — mobile, `DirectSaleDetailScreen` veya `SaleDetailScreen`'e navigate eder.

### UI Değişiklikleri

| Yer | Değişiklik |
|-----|------------|
| `PublicProfileScreen` grid | Satılmış ilan üzerine kırmızı `Satıldı` overlay banner |
| `ListingDetailScreen` AppBar | Sold durumda edit/toggle butonları gizlenir; delete her zaman görünür |
| `ListingDetailScreen` bottom bar | Sold + isMine iken `🧾 Satış Detayına Git` (mor, TeqButton) |
| `_statusChipRow` | Sold → kırmızı chip, `listingStatusSold` ARB key |

### ARB Anahtarları (5 dil)

`listingStatusSold`, `listingSoldBadge`, `listingSoldGoToSaleDetail`

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|------------|
| `backend/app/use_cases/listings/queries/search_listings_query.py` | SOLD dahil; sale_id batch lookup |
| `backend/app/use_cases/listings/queries/get_listing.py` | SOLD ise sale_id döndür |
| `backend/app/routers/listings.py` | `GET /{id}/sale-reference` endpoint eklendi |
| `mobile/lib/providers/listing_detail_provider.dart` | `isSold` getter |
| `mobile/lib/screens/public_profile_screen.dart` | Satıldı banner overlay |
| `mobile/lib/screens/listing_detail_screen.dart` | sold UI, _openSaleDetail, bottom bar butonu |
| `documents/language/app_{tr,en,de,ar,ru}.arb` | 3 yeni key |

---

## §45 — Offsite Felaket Kurtarma: node101 (Restic REST Server)

**Tarih:** Kasım 2026

### Problem

§31'de belgelenen off-site backup eksikliği: tüm yedekler OVH Saarbrücken'deki node2'de tutuluyordu. node1 + node2'nin aynı anda çökmesi halinde veri kurtarma imkansızdı.

### Karar

**node101** (DELUXHOST, Kerkrade NL) — farklı sağlayıcı, farklı lokasyon — `restic-rest-server` ile offsite backup hedefi olarak devreye alındı. rclone yaklaşımı bırakıldı; Restic şifreli pack blokları (32 MiB) HDD'ye yazar (senkron `fdatasync` yavaş ama kabul edilebilir).

### Teknik Özellikler

| Özellik | Değer |
|---------|-------|
| Public IP | 195.206.234.142 |
| WG IP | 10.10.0.101 |
| Sağlayıcı | DELUXHOST, Kerkrade NL |
| Depolama | 10 GB SSD (sistem) + 1 TB HDD `/mnt/data` (backup hedef) |
| RAM | 2.9 GiB |
| Gossip peerleri | nodeMonitor, node2 |
| İzlenen servis | `restic-rest-server` |
| Redis | Yok (gossip-only) |

### RPO/RTO Senaryoları

| Senaryo | Kayıp | RTO | Yöntem |
|---------|-------|-----|--------|
| A — yalnız node2 | 0 (node1 canlı) | ~2 saat | bootstrap_node2 + offsite restore |
| B — yalnız node1 | ~1 dk | ~1 saat | `runbook.sh` (node2 → node1) |
| C — node1 + node2 | ~1 saat | ~4 saat | Bu runbook: node101 → yeni node1 |
| D — node1 + node2 + node101 | Offline hazırlık | — | Manuel gpg decrypt + pg_restore |

### Dosyalar

| Dosya | Açıklama |
|-------|----------|
| `deploy/scale/V2.1/node101/specs.md` | Donanım benchmark (YABS + fio) |
| `deploy/scale/V2.1/node101/resources/offsite_restore_runbook.md` | Felaket kurtarma adımları |
| `deploy/scale/V2.1/teqlif-agent/configs/node101.yaml` | Agent config (gossip-only, restic-rest-server izleme) |

### Kurallar

- node101 teqlif-restart döngüsüne dahildir: `for node in node1 node3 node4 node5 node6 node101 nodeMonitor`
- node101'de Redis yok; `job_ok` gossip ile nodeMonitor/node2'ye iletilir
- Restic reposu şifreli tutulur — şifresi `secrets.env`'de saklanır, repoya girmez

---

## §46 — Redis Core & MinIO Yaşam Döngüsü İzolasyonu ve Edge Metrics Alarm Histerisisi

**Tarih:** Kasım 2026

### Problem

1. **Stateful Servislerin Uygulama Bağımlılığı (Systemd Propagated Restarts):**  
   `teqlif-redis-core.service` ve `teqlif-minio.service` systemd unit dosyalarında `PartOf=teqlif.service` tanımlanmıştı. Bu sebeple rutin kod dağıtımlarında (`teqlif-restart` veya `systemctl restart teqlif.service`) FastAPI uygulamasıyla birlikte Core Redis ve MinIO da zorla yeniden başlatılıyordu.
   - **`Connection closed by server`:** Redis aniden kapatıldığında `node1`, `node3`, `node4`, `node6` ve worker havuzlarındaki tüm istemci TCP soketleri koptu.
   - **`BusyLoadingError: Redis is loading the dataset in memory`:** Redis yeniden açılırken RDB dump dosyasını belleğe yüklediği 1-3 saniyelik aralıkta tüm sorgular reddedildi.
   - **`redis-vip-check` Failover Riski:** Edge sunuculardaki VIP kontrolü (`redis_vip_check.sh`), `10.10.0.1:6379` portuna erişemeyince failover sayaçlarını artırdı ve gereksiz failover tetikleme riski oluştu.
2. **AlertManager Aşırı Hassasiyeti (False-Positive Alarmlar):**  
   `edge_metrics_agent.py` içindeki `AlertManager`, servis kontrollerinde en ufak bir kesintide (örneğin Uvicorn'un 1-2 saniyelik reload/restart süresi) anında `🔴 DOWN` ve ardından hemen `✅ kurtarıldı` bildirimleri gönderiyor, Loki ve Telegram'ı gürültüye boğuyordu.
3. **Core Redis Kesintilerinde Log Spam'i:**  
   Metrik ajanının `r.set` döngüsü Redis kesintilerinde her 5 saniyede bir tam traceback fırlatarak Loki'yi dolduruyordu.
4. **Nginx .well-known Bloklaması (RFC 8615 & Mobil Deep Linking):**  
   Nginx genel dotfile kuralı (`location ~ /\. { deny all; }`), `.git` ve `.env` dosyalarını korumak isterken kaza ile `frontend/.well-known/` dizinini de `.` ile başladığı için engelliyordu (`403 Forbidden`). Bu durum Android App Links (`assetlinks.json`) ve iOS Universal Links (`apple-app-site-association`) doğrulamasının yapılamamasına sebep oluyordu.

### Karar

1. **Systemd Yaşam Döngüsü İzolasyonu (Decoupling):**
   - `deploy/scale/V2.1/node1/systemd/teqlif-redis-core.service` ve `teqlif-minio.service` dosyalarından `PartOf=teqlif.service` kaldırıldı.
   - `deploy/scale/V2.1/node1/systemd/teqlif.service` içindeki katı `Requires=teqlif-redis-core.service` yerine `Wants=postgresql.service teqlif-redis-core.service teqlif-minio.service` kullanılarak bağımlılık yumuşatıldı.
   - Artık kod dağıtımlarında ve `teqlif.service` yeniden başlatıldığında Redis Core ve MinIO kesinlikle etkilenmez; kesintisiz çalışmaya devam eder.
2. **AlertManager Histerisis ve Ardışık Başarısızlık Eşiği:**
   - `edge_metrics_agent.py` içindeki `AlertManager` sınıfına ardışık hata eşiği (`fail_threshold`, varsayılan 3 döngü = ~15 saniye) eklendi.
   - Servisler yeniden başlatılırken ilk 1-2 kontroldeki geçici bağlantı reddedilmeleri (`Connection refused`) sadece `INFO` düzeyinde loglanır; `🔴 DOWN` alarmı yalnızca sorun 3 kontrol boyunca sürerse üretilir.
   - Kurtarıldı alarmı (`✅ kurtarıldı`), cooldown engeline takılmadan garantili ve tek seferlik iletilir.
3. **Core Redis Dayanıklılığı (Transient Exception Resilience):**
   - Metrik ajanındaki Redis istemcisine `retry_on_timeout=True`, `health_check_interval=30`, `socket_connect_timeout=3` eklendi.
   - `r.set(...)` çağrısı `(ConnectionError, BusyLoadingError, TimeoutError)` istisnalarını tek satırlık uyarı ile yakalar, Loki'ye kontrolsüz traceback dökmez. Bağlantı tekrar kurulduğunda tek satır bilgi logu basar.
4. **RFC 8615 .well-known Desteği (Nginx):**
   - `location ^~ /.well-known/ { allow all; }` kuralı eklenerek genel dotfile regex'inin önüne geçirildi. `.git`, `.env` gibi hassas dosyalar `403` ile korunmaya devam ederken Android App Links ve iOS Universal Links doğrudan ve en yüksek hızda (zero-copy) sunulur hale getirildi.

### Dosyalar

| Dosya | Değişiklik |
|-------|------------|
| `deploy/scale/V2.1/node1/systemd/teqlif-redis-core.service` | `PartOf=teqlif.service` kaldırıldı |
| `deploy/scale/V2.1/node1/systemd/teqlif-minio.service` | `PartOf=teqlif.service` kaldırıldı |
| `deploy/scale/V2.1/node1/systemd/teqlif.service` | `Requires=` kaldırıldı, `Wants=` standardize edildi |
| `backend/scripts/edge_metrics_agent.py` | Histerisis alarm eşiği (`fail_threshold=3`) + Redis hata toleransı |
| `backend/scripts/test_alert_manager.py` | AlertManager histerisis, cooldown ve kurtarma birim testleri |
| `deploy/scale/V2.1/node1/resources/nginx/conf.d/teqlif.conf` | RFC 8615 `location ^~ /.well-known/` izni eklendi |


## §47 Reserved Usernames — Kayıtlı Kullanıcı Adı Koruması (commit 6ddfc8a0 dd33099b)

**Tarih:** Kasım 2026

### Problem

Belirli kullanıcı adlarının (`admin`, `teqlif`, `mert` vb.) sıradan kullanıcılar tarafından kaydedilmesini engelleyen bir mekanizma yoktu. Bu durum:
- Marka adlarının (`teqlif`, `destek`, `support`) başkası tarafından alınma riskini doğuruyordu.
- Sistem hesaplarını taklit eden adların (`admin`, `root`, `api`) oluşturulabilmesine izin veriyordu.
- Belirli kişilere ileride atanmak üzere önceden rezerve edilecek adlar için altyapı bulunmuyordu.

### Karar

`users` tablosunda placeholder kullanıcı oluşturma yaklaşımı yerine `reserved_usernames` adında bağımsız bir tablo tercih edildi.

**Neden placeholder user değil?**
- Kullanıcı tablosunda anlamsız fake kayıtlar bırakmaz.
- `reason` ve `note` ile rezervasyon amacı açıkça belgelenebilir.
- İleride ACL, audit log veya lisans mantığına genişletilebilir.

### Mimari

```
reserved_usernames (id, username UNIQUE, reason, note, reserved_at)
       │
       ├── auth.py: _create_user_and_send_code() → kayıt akışında kontrol
       └── auth.py: check_username endpoint → müsaitlik sorgusunda kontrol
```

İki kontrol noktası da aynı hata mesajı döndürür (`apiErrUsernameTaken`) — hangi adın rezerve olduğu dışarıya sızdırılmaz.

### Seed Listesi (22 isim)

| reason | isimler |
|--------|---------|
| brand  | teqlif, support, destek, help, yardim, info, iletisim, moderator, mod, official, resmi |
| system | admin, administrator, root, api, app, www, mail, bot, server |
| person | mert (ilerisi için rezerve) |

### Dosyalar

| Dosya | Değişiklik |
|-------|------------|
| `backend/alembic/versions/zzzzzzzf_reserved_usernames.py` | Tablo oluştur + 22 seed |
| `backend/app/routers/auth.py` | `_create_user_and_send_code` + `check_username` → reserved kontrol |

## §48 — CrowdSec Cloudflare Bouncer: Dual-Layer Edge Koruma (2026-11-20)

### Bağlam

CrowdSec, node1'de iptables (`crowdsec-firewall-bouncer`) üzerinden IP banları uyguluyordu. Ancak `teqlif.com` ve `api.teqlif.com` Cloudflare'ın arkasında (Proxied) çalıştığı için kötü IP'ler önce Cloudflare edge'ine ulaşıyor, oradan node1'e geliyordu. iptables kuralları gerçek istemci IP'sini engelliyor fakat Cloudflare edge'inde hiçbir filtreleme yoktu.

Ek sorun: Tüm node'larda `apache2` CrowdSec koleksiyonu etkinleştirilmişti; oysa sistem nginx kullanıyor.

### Karar

**Dual bouncer mimarisi:**

```
Kötü IP
  │
  ├─→ teqlif.com / api.teqlif.com (CF Proxied)
  │     └─→ Cloudflare WAF Custom Rule: (ip.src in $crowdsec_block) → Block  ← YENİ
  │           └─→ [geçerse] node1 iptables (crowdsec-firewall-bouncer)
  │
  └─→ uploads.teqlif.com / minio.teqlif.com (DNS only)
        └─→ node1 iptables (crowdsec-firewall-bouncer)
```

- `crowdsec-cloudflare-bouncer` (node1): CrowdSec ban kararlarını Cloudflare Account-level IP listesi `crowdsec_block`'a push eder
- `crowdsec-firewall-bouncer` (tüm node'lar): iptables/nftables katmanı, paralel çalışmaya devam eder
- `apache2` koleksiyonu tüm node'lardan kaldırıldı (sistem nginx kullanıyor)

### Cloudflare Firewall Rules API Deprecation

`crowdsec-cloudflare-bouncer` v0.3.0, zone-level kural oluşturmak için eski `/zones/{id}/firewall/rules` endpoint'ini kullanıyordu. Cloudflare bu API'yi kapattı (error 10020: `firewallrules.api.deprecated`). Config'deki `zones` bloğu kaldırıldı:

- Bouncer yalnızca Account-level IP listesini (`crowdsec_block`) yönetir
- Zone-level bloklama: Cloudflare WAF Custom Rule ile sağlanır (dashboard'dan manuel oluşturuldu)
- Rule: `(ip.src in $crowdsec_block)` → Block, Execution order: First

### Uygulama Notları

- `cscli bouncers add` komutundaki `--length` flag'i deprecated → `tail -1` ile key satırı alınır
- `CLOUDFLARE_ZONE_ID` artık `secrets.env`'de gerekmez; yalnızca `CLOUDFLARE_ACCOUNT_ID` + `CLOUDFLARE_TOKEN`
- Token izinleri: Account Filter Lists:Edit + Zone Firewall Services:Edit
- Rulesets API (`/zones/{id}/rulesets/...`) için Zone WAF:Edit izni gerekir (mevcut token kapsamıyor) — WAF Custom Rule dashboard'dan oluşturuldu

### Dosyalar

| Dosya | Değişiklik |
|-------|------------|
| `deploy/scale/V2.1/node1/resources/crowdsec/crowdsec-cloudflare-bouncer.yaml` | `zones` bloğu kaldırıldı; WAF Custom Rule adımı belgelendi |
| `deploy/scale/V2.1/scripts/_common.sh` | `setup_crowdsec_cloudflare_bouncer()` eklendi; `--length` → `tail -1` |
| `deploy/scale/V2.1/scripts/bootstrap_node1.sh` | CF bouncer kurulum adımı + `apply_secrets` entegrasyonu |

---

## 48. Subscription/Tier Model Refactor + Naming Consistency

### Commits

| Commit | İçerik |
|--------|--------|
| `78c8d629` | Apple + Google IAP verifier whitelist — tüm 8 ürün ID eklendi |
| `b5088ba6` | quarterly/biannual legacy kodu kaldırıldı; tier model temizlendi |
| `9bc92592` | Subscription sheet kredi satırları yeniden tasarlandı |
| `8026c53e` | PREMIUM+ (tier4) kredi limitleri tier3'ten farklılaştırıldı |
| `221dc9d8` | 17 eksik ARB key 5 dile eklendi |
| `e8d3616b` | Blast açıklaması düzeltildi — takipçiler → ilgili kullanıcılar |
| `6adbeff7` | subSave25 sadeleştirildi — %25 hesaplama yerine "3 ay bedava" |
| `5bcdc963` | Subscription sheet subtitle kaldırıldı |
| `92cb0bab` | ÜYELİK tab `_buildPurchase()` → `_TeqlikPacksTab` layout'una yeniden tasarlandı |
| `9890c0e9` | teqlif Araçları açıklaması düzeltildi (Blast değil analitik araçlar) |
| `d0c081ee` | membershipSubtitle %95 referansı kaldırıldı |
| `13ac6c5e` | ARB naming: Reaktivasyon→Yeniden Yayınla, Blast dialog, Bildirim Merkezi |
| `a7e12a13` | `retargeting_screen.dart` hardcoded `'Retargeting'` → ARB key |
| `1084735e` | `profile_screen.dart` `_TeqlikPacksTab`+`_TeqlikBenefits` → ARB-OTA uyumlu |
| `dfae0bcf` | Paywall metinlerinde PRO referansları kaldırıldı (5 dil, 11 key) |
| `78090be3` | subUnlockTitle PRO referansı kaldırıldı — 5 dil |

### Tier Modeli

```
standard  → UserTier.standard  (ücretsiz)
tier1     → PRO         (teqlif_pro_1m / teqlif_pro_12m)
tier2     → PRO+        (teqlif_pro_plus_1m / teqlif_pro_plus_12m)
tier3     → PREMIUM     (teqlif_premium_1m / teqlif_premium_12m)
tier4     → PREMIUM+    (teqlif_premium_plus_1m / teqlif_premium_plus_12m)
```

IAP ürün ID'leri: `teqlif_{pro,pro_plus,premium,premium_plus}_{1m,12m}` — toplam 8 ürün.  
Her iki verifier (Apple + Google) `VALID_SUBSCRIPTION_IDS` / `_SUBSCRIPTION_IDS` whitelist'inde tüm 8 ID bulunmalıdır.

### Kredi Limitleri (CREDIT_FREE_LIMITS — tier.py ile subscription_sheet.dart senkron olmalı)

| Özellik | standard | tier1 | tier2 | tier3 | tier4 |
|---------|----------|-------|-------|-------|-------|
| blast | 3 | 10 | 20 | 30 | **50** |
| boost | 0 | 3 | 6 | 10 | **15** |
| ai_desc | 0 | 6 | 15 | 30 | **50** |
| reactivation | 0 | 3 | 6 | 10 | **15** |

### Naming Kuralları (kullanıcıya dönük)

| Teknik isim | Kullanıcıya dönük Türkçe | Not |
|-------------|--------------------------|-----|
| Blast | **Blast** | Yayın başlatma anında toplu push bildirimi |
| Boost | **Boost** | İlanı "Sana Özel" akışında öne çıkarma |
| Retargeting | **Bildirim Merkezi** | İlanı görüp almayan kişilere hatırlatma |
| Reaktivasyon | **Yeniden Yayınla** | Süresi dolmuş ilanı tekrar yayına alma |
| PRO Feature | **Üyeliğe Özel Araç** | Paywall başlığı |
| PRO'ya geçin | **Üyelik Seçin** | Paywall CTA ve açıklamalar |
| PRO araçları kilidi aç | **Üyelik araçlarının kilidini aç** | subUnlockTitle |

### ÜYELİK Tab (_buildPurchase) Layout

`_ProTab._buildPurchase()` artık `_TeqlikPacksTab` ile aynı yapıyı kullanır:
- Altın gradient badge → büyük başlık + alt yazı
- Section header ("Üyelik Avantajları")
- 7 avantaj satırı: renkli ikon kutusu (36×36) + isim + açıklama + "Aktif" badge
- Sabit alt CTA butonu

Tüm metinler `loc.tOr(key, fallback)` ile OTA uyumlu. 21 yeni ARB key 5 dile eklendi (`membership*` prefix).

### Dosyalar

| Dosya | Değişiklik |
|-------|------------|
| `backend/app/services/store/apple_verifier.py` | `VALID_SUBSCRIPTION_IDS` — tüm 8 ürün |
| `backend/app/services/store/google_play_verifier.py` | `_SUBSCRIPTION_IDS` — tüm 8 ürün |
| `backend/app/services/subscription/tier.py` | `CREDIT_FREE_LIMITS` tier4 değerleri güncellendi |
| `backend/app/use_cases/wallet/queries/get_wallet_summary_query.py` | quarterly/biannual kaldırıldı |
| `mobile/lib/widgets/subscription_sheet.dart` | Kredi satırları yeniden tasarlandı, subtitle kaldırıldı |
| `mobile/lib/screens/profile_screen.dart` | ÜYELİK tab yeniden tasarlandı; `_TeqlikPacksTab`+`_TeqlikBenefits` ARB-OTA uyumlu |
| `mobile/lib/screens/retargeting_screen.dart` | Hardcoded `'Retargeting'` → ARB key |
| `mobile/lib/widgets/subscription_paywall.dart` | `subUpgradeTitle` key kullanılıyor |
| `documents/language/app_{tr,en,de,ru,ar}.arb` | 60+ key güncellendi/eklendi |
| `mobile/lib/screens/subscription_tools_screen.dart` | Araç erişim uyarı banner'ı kaldırıldı (her araç kartı zaten gerekli tier'ı gösteriyor) |

### Tier-Aware Plan Mapping Düzeltmeleri (commit `496ee490–b37b6667`)

| Commit | İçerik |
|--------|--------|
| `496ee490` | tier4 (PREMIUM+) eksikliklerini düzelt — plan mapping, crown, data sync |
| `061b6492` | Tier-aware subscription transaction labels + ÜYELİK tab simplification |
| `5d1a3187` | Tier crown ikonu + purchase sonrası data sync |
| `57864f60` | İsim satırından tier crown kaldırıldı — avatar yeterli |
| `0b6fd8a6` | `_kDbToIapPlan` → `_planIdFor(userType, rawPlan)`: PREMIUM+ aylık için boş upgrade modal sorunu giderildi |
| `b37b6667` | Araç erişim uyarı paneli kaldırıldı |

**`_planIdFor()` pattern:** Tier ve plan_type birlikte kullanılarak doğru IAP product ID döndürülür. `_kDbToIapPlan` static map'i yalnızca PRO ürünlerini kapsıyordu; tüm tier'lar için `_planIdFor(userType, rawPlan)` kullanılmalıdır.

**`isAnnual` kontrolü:** `activePlanType == 'teqlif_pro_12m'` sabit karşılaştırması yerine `activePlanType?.endsWith('12m') ?? false` kullanılmalıdır — tüm tier'lar için geçerlidir.

**Upgrade panel kuralı:** tier4 (PREMIUM+) her zaman VIP gurur kartı gösterir. Diğer tier'lar için yıllık product ID tier'a göre hesaplanır (`switch (userType)` ile).

## §49 — Edge Ingress ve Arama Motoru İzolasyonu: Nginx Sitemap Proxy & MinIO Robots Disallow (2026-11-25)

### Bağlam

1. **`sitemap.xml` 404:** `teqlif.com/robots.txt` endpoint'i (FastAPI `backend/main.py`) arama motorlarına `Sitemap: https://teqlif.com/sitemap.xml` direktifi veriyordu. Ancak Nginx `teqlif.conf` dosyasında `location = /ads.txt` ve `location = /robots.txt` için proxy tanımları varken `location = /sitemap.xml` eksikti. Bu nedenle crawler'lar Nginx `try_files` üzerinden 404 alıyordu; oysa FastAPI backend'inde Redis önbellekli ve dinamik ilanları çeken `/sitemap.xml` motoru zaten mevcuttu.
2. **`uploads.teqlif.com` 403 (MinIO Bot Gürültüsü):** Web tarayıcıları ve botlar `uploads.teqlif.com/robots.txt` adresini taradığında Nginx isteği MinIO'ya (`:9000`) iletiyordu. MinIO `/robots.txt` yolunu bir S3 bucket adı olarak algılayıp `403 AccessDenied` (299 byte XML) dönüyordu. Bu durum Loki loglarında sahte alarm ve log kirliliği yaratıyordu.

### Karar

1. **FastAPI-Owned Sitemap Proxy:** `teqlif.conf` (node1), `teqlif-staging.conf` (node5) ve `teqlif-dr.conf` (node2) yapılandırmalarındaki `# FastAPI-owned root-level files` bloğuna `location = /sitemap.xml` eklendi. İstekler doğrudan FastAPI'ye yönlendirilerek mevcut dinamik sitemap devreye alındı.
2. **MinIO Edge Ingress Koruması:** `minio.conf` (node1) ve `teqlif-staging.conf` (node5 staging uploads) bloklarına `location = /robots.txt { default_type text/plain; return 200 "User-agent: *\nDisallow: /\n"; }` eklendi. Botlar MinIO nesne depolama katmanına hiç iletilmeden Nginx Ingress seviyesinde karşılandı; medya dosyalarının taranması engellendi ve 403 alarmları sıfırlandı.

### Dosyalar

| Dosya | Değişiklik |
|-------|------------|
| `deploy/scale/V2.1/node1/resources/nginx/conf.d/teqlif.conf` | `location = /sitemap.xml` proxy kuralı eklendi |
| `deploy/scale/V2.1/node1/resources/nginx/conf.d/minio.conf` | `uploads.teqlif.com` için `location = /robots.txt` (Disallow: /) eklendi |
| `deploy/scale/V2.1/node5/resources/nginx/conf.d/teqlif-staging.conf` | Staging için sitemap proxy ve staging.uploads için robots disallow eklendi |
| `deploy/scale/V2.1/node2/resources/nginx/conf.d/teqlif-dr.conf` | DR standby için sitemap proxy eklendi |
| `documents/teqlif_architectural_decisions.md` | ADR §49 belgelendi |

## §50 — Subscription Cross-Screen Sync + Apple S2S Downgrade Bug Fix

### Bağlam

1. **Cross-screen sync eksikliği:** Kullanıcı üyelik satın aldığında "teqlif Cüzdanım", "Profilim", "Ayarlar" ve "teqlif Araçları" ekranları anında güncellenmiyordu. Kullanıcı üyeliğini yükseltememiş hissi yaşıyordu.
2. **Apple S2S DOWNGRADE dead code:** `apple_handler.py`'de `DID_CHANGE_RENEWAL_PREF + DOWNGRADE` koşulu iki kez yazılmıştı. İlk eşleşme sadece `logger.info` çağırıp dönüyordu; `_handle_downgrade_pref` çağrısı (pending_tier kayıt) dead code'da kalıyordu. Bu durumda kullanıcı Apple'dan downgrade seçtiğinde `pending_tier` sütunu hiç güncellenmiyordu, bir sonraki `DID_RENEW`'da tier düşmüyordu.

### Kararlar

**1. EventBus `UserTypeChangedEvent` — Cross-Screen Sync**

`eventBus.fire(UserTypeChangedEvent(userType))` pattern'i benimsendi. `_WalletScreenState._load()` tier değişikliğini algılayıp event yayınlar; 4 ekran dinler:

| Dinleyici | Aksiyon |
|-----------|---------|
| `ProfileScreenState` | `profileViewModelProvider.load(bypassCache: true)` |
| `_SettingsScreenState` | `_loadPremiumStatus()` |
| `_AccountInfoScreenState` | `accountInfoProvider.notifier.reload(silent: true)` — 5 dk debounce'u bypass eder |
| `SubscriptionToolsViewModel` | `verifyPremium()` + `cleanup()`'ta cancel |

Tüm `StreamSubscription` nesneleri `dispose()`/`cleanup()`'ta iptal edilir.

**2. Backend `transaction_type` — Tier Bilgisi**

`verify_purchase_command.py`'de `subscription_{plan_type}` → `subscription_{tier}_{plan_type}` (örn. `subscription_tier4_monthly`). Flutter `_resolveTxnLabel()` hem eski (`subscription_monthly`) hem yeni (`subscription_tier4_monthly`) formatı destekler.

**3. Apple S2S Downgrade Bug Fix**

`apple_handler.py` satır 82-84: `elif notification_type == "DID_CHANGE_RENEWAL_PREF" and subtype == "DOWNGRADE"` bloğu `logger.info` yerine `_handle_downgrade_pref(user_id, tx_claims)` çağrısına düzeltildi. Duplicate dead code elif bloğu (satır 94-96) kaldırıldı.

### Dosyalar

| Dosya | Değişiklik |
|-------|------------|
| `mobile/lib/core/event_bus.dart` | `UserTypeChangedEvent` eklendi |
| `mobile/lib/screens/profile_screen.dart` | `_WalletScreenState` event yayınlar; `ProfileScreenState` + `_SettingsScreenState` dinler; `_resolveTxnLabel()` + `_formatTryPrice()` |
| `mobile/lib/screens/account_info_screen.dart` | `_userTypeSub` ile debounce bypass |
| `mobile/lib/screens/viewmodels/subscription_tools_view_model.dart` | `_userTypeSub` → `verifyPremium()` |
| `backend/app/use_cases/wallet/commands/verify_purchase_command.py` | `tx_type` → `subscription_{tier}_{plan}` |
| `backend/app/services/store/notifications/apple_handler.py` | DOWNGRADE dead code bug fix |
| `documents/language/app_{tr,en,de,ru,ar}.arb` | `notifRecordingUpsellBody` PRO referansı kaldırıldı |

---

## 51. Android ConnectionService + Native FCM Receiver — Pil Optimizasyonuna Karşı Dayanıklı Çağrı (commit 1c985668)

### Problem

Samsung, Xiaomi/MIUI ve diğer OEM cihazlarda "pil optimizasyonu" veya "MIUI pil tasarrufu" etkin olduğunda Android, `FlutterFirebaseMessagingBackgroundService`'in Flutter Dart isolate'ini başlatmasını engeller. FCM yüksek öncelikli mesaj sistem düzeyinde teslim edilir; ancak OEM katmanı FGS'yi başlatmadan önce öldürür. Sonuç:

- ACK (12 saniye timeout) gönderilmez → backend `call_unreachable` döner
- Kullanıcı gelen arama bildirimi almaz
- `setForegroundServiceBehavior(FOREGROUND_SERVICE_IMMEDIATE)` ilgisizdir (flutter_callkit_incoming v3.1.3 bunu kullanmaz)

**Neden önceden çalışıyordu?** Çalışmıyordu — pil optimizasyonu her zaman sorunluydu. Ağustos 2026'da commit `2a854e7e` muafiyet isteği ekledi; kullanıcılar bunu reddedince sorun görünür hale geldi.

### Karar

Android'in yerleşik telefon altyapısını (`ConnectionService` / `TelecomManager`) kullanarak çağrıyı OS düzeyinde kayıt altına al. OEM pil optimizasyonu bu API'yi engelleyemez çünkü sistem kendi yerleşik arama altyapısı ile aynı zinciri kullanır.

**Mimari:** `TeqlifFcmReceiver` (öncelik=1, `BroadcastReceiver`) → `TeqlifCallHandlerService` (kısa ömürlü FGS) → ACK + `TelecomManager.addNewIncomingCall()` + callkit bildirimi. Dart isolate yedek olarak çalışır; flag kontrol ederek çift bildirim önlenir.

### Mimari Özeti

```
FCM yüksek öncelikli mesaj
        │
        ▼
TeqlifFcmReceiver (priority=1, önce çalışır)
        │  incoming_call + app background?
        │  → SharedPreferences'a flag yaz (FlutterSharedPreferences, flutter.native_handled_<id>)
        ▼
TeqlifCallHandlerService (FGS, foregroundServiceType=phoneCall)
        │
        ├─ Thread: HTTP ACK → /call/<id>/ack (12s timeout'u karşılar)
        ├─ MainLooper: TelecomManager.addNewIncomingCall()
        │        └─→ TeqlifConnectionService.onCreateIncomingConnection()
        │                └─→ TeqlifIncomingConnection (setRinging)
        └─ MainLooper: CallkitNotificationManager.showIncomingNotification()

Flutter Dart isolate (yedek)
        │  SharedPreferences.getInt('native_handled_<id>') kontrol
        │  < 30s → return (native halletti)
        └─ ≥ 30s veya yoksa → Dart fallback (orijinal akış)
```

**SharedPreferences köprüsü:** Kotlin `FlutterSharedPreferences` dosyasına `"flutter.native_handled_<callId>"` key'i ile `Long` (timestamp ms) yazar (`.commit()` — sync). Dart `SharedPreferences.getInt('native_handled_<callId>')` ile okur; Flutter tüm key'lere `"flutter."` prefix ekler, bu yüzden eşleşir.

**baseUrl kalıcılığı:** Flutter `initEarly()`'de `setBaseUrl` MethodChannel çağrısı yapar → `MainActivity` `"flutter.native_base_url"` key'i ile `FlutterSharedPreferences`'a yazar → `TelecomHelper.baseUrl()` bu değeri okur, fallback `"https://api.teqlif.com/api"`.

### Dosyalar

| Dosya | Değişiklik |
|-------|------------|
| `mobile/android/app/src/main/kotlin/.../TeqlifFcmReceiver.kt` | YENİ — FCM BroadcastReceiver, priority=1; flag yazar; `TeqlifCallHandlerService.start()` çağırır |
| `mobile/android/app/src/main/kotlin/.../TeqlifCallHandlerService.kt` | YENİ — kısa ömürlü FGS (phoneCall); background thread: ACK + TelecomManager + callkit |
| `mobile/android/app/src/main/kotlin/.../TelecomHelper.kt` | YENİ — PhoneAccount kaydı, `addNewIncomingCall()`, `sendAck()`, `baseUrl()` singleton |
| `mobile/android/app/src/main/kotlin/.../TeqlifConnectionService.kt` | YENİ — `ConnectionService` impl; `onCreateIncomingConnection()` → `TeqlifIncomingConnection` |
| `mobile/android/app/src/main/kotlin/.../TeqlifIncomingConnection.kt` | YENİ — `Connection` impl; `onAnswer/onReject/onDisconnect`; `AtomicBoolean` guard |
| `mobile/android/app/src/main/AndroidManifest.xml` | `MANAGE_OWN_CALLS`, `FOREGROUND_SERVICE_PHONE_CALL` izinleri; 4 bileşen kaydı |
| `mobile/android/app/src/main/kotlin/.../MainActivity.kt` | `TelecomHelper.registerPhoneAccount()`; `setBaseUrl` MethodChannel |
| `mobile/lib/services/push_notification_service.dart` | `initEarly()`: `setBaseUrl` çağrısı; background handler: flag kontrol + yedek akış |

---

## 52. AntiBotDefender CG-NAT Eşiği + LiveList Double-Init Race Condition (commit 1df60b6c–a45c5327)

### Problem

**1. AntiBotDefender IP eşiği (backend)**

`AntiBotMiddleware` dakikada 300 istek IP eşiği production'da CG-NAT kullanıcılarını bloke ediyordu. Flutter uygulaması açılışta ~43 paralel API isteği atar. Türkiye'de Türk Telekom, Vodafone TR ve Türkcell mobil aboneleri CG-NAT arkasında olduğundan aynı IP'yi yüzlerce kullanıcı paylaşır.

```
7 kullanıcı eş zamanlı app açışı: 7 × 43 = 301 istek → IP 10 dakika bloke 🔴
```

Bloke edilen IP'den gelen tüm istekler (kimlik doğrulamalı dahil) `[guest]` olarak loglanır çünkü `AntiBotMiddleware` Starlette middleware katmanında JWT decode'dan önce çalışır.

**2. LiveList Double-Init Race Condition (mobile)**

iOS network-interface activation event'i uygulama açılışında her zaman atılır. `ConnectivityService.onConnectivityChanged` → `online=true` geldiği anda `LiveListViewModel.build()` hâlâ `state.isLoading && !state.hasValue` durumundaysa (`_loadInitial` gen=1 Riverpod state'i henüz çözümlememişken) zombie guard tetiklenir → gen=2 başlar → ~43 istek daha.

```
Normal açılış: ~43 istek (gen=1)
Bug durumu:  ~86 istek (gen=1 + gen=2) — DEFENDER eşiğine 2× hızlı ulaşılır
```

### Kararlar

**1. `defender_ip_limit` env-configurable + default 1500**

`Settings.defender_ip_limit` eklendi; `AntiBotMiddleware` bu değeri kullanır. Default 300'den 1500'e yükseltildi.

```
1500/dk = CG-NAT'ta 34 kullanıcının eş zamanlı açılışını kaldırır
DDoS botu > 5000/dk atar → hâlâ bloke edilir ✅
Staging: DEFENDER_IP_LIMIT=2000 (.env.staging)
```

**2. `_startedOffline` guard**

`LiveListViewModel._loadInitial()` başında `_startedOffline = !isOnline` set edilir. Connectivity listener yalnızca `_startedOffline == true` iken `invalidateSelf()` çağırır.

```dart
// Önce (bug): her network event restart tetikliyordu
if (online && state.isLoading && !state.hasValue)

// Sonra (fix): yalnızca offline başlayan load yeniden başlar
if (online && _startedOffline && state.isLoading && !state.hasValue)
```

Zombie logic yaşıyor — yalnızca gerçek offline→online geçişi için çalışır.

### Dosyalar

| Dosya | Değişiklik |
|-------|------------|
| `backend/app/config.py` | `defender_ip_limit: int = 1500` — env-configurable, CG-NAT-safe default |
| `backend/app/core/defender.py` | `_GLOBAL_IP_LIMIT = settings.defender_ip_limit` |
| `mobile/lib/screens/live/viewmodels/live_list_view_model.dart` | `_startedOffline` flag + guard koşulu |

---

## 53. Açık Artırma Teklif Hız Sınırı — Sliding Window + Auction-Scoped (commit 63d64a40)

### Problem

Açık artırma teklif endpoint'i (`POST /api/auction/{stream_id}/bid`) iki yapısal sorun taşıyordu:

1. **Fixed-window burst**: `@limiter.limit("10/minute")` — pencere başında 10 teklif 1 saniyede verilebiliyor, ardından ~59 saniye bloke. Rekabetçi bir açık artırmada gerçek kullanıcılar anlamsız 429 alıyordu.
2. **Global key**: Rate limit key'i `user_id:bid` — farklı açık artırmalardaki teklifler birbirini tüketiyor. A artırmasında 10 teklif versen B artırmasında hiç teklif veremiyorsun.
3. **İdempotency TTL 30 saniye**: Kullanıcı aynı X-Idempotency-Key ile 30 saniye boyunca bloklanıyordu. Rekabetçi teklifte 30 saniye uzun.

### Karar

**Sliding window + auction-scoped rate limit**, backend'de direkt uygulandı:

- `check_sliding_window_rate(user_id, "bid", limit=20, window=60, scope=str(stream_id))` — Redis sorted set, mikrosaniye üyeler
- Limit: 20 teklif/dakika (eski 10'dan 2× artırıldı)
- Scope: `stream_id` — her açık artırma bağımsız sayaç
- idempotency TTL: 30 → 2 saniye

Flutter tarafında ek kısıtlama **eklenmedi**. `_placeBid()` fonksiyonundaki `if (_loading) return;` guard'ı in-flight istek sırasında çift tıklamayı zaten engeller. Ekstra cooldown = gereksiz engel.

### Sliding Window Mekanizması

```
Redis sorted set: slide_rate:{user_id}:bid:{stream_id}
Üye: mikrosaniye timestamp (str) — üye çakışmasını önler
Score: mikrosaniye timestamp (float)

Her istekte (pipeline, atomik):
  ZREMRANGEBYSCORE key "-inf" (now - 60s)  → eski kayıtları temizle
  ZADD key {now_us: now_us}                 → yeni kaydı ekle
  ZCARD key                                 → penceredeki toplam
  EXPIRE key 61                             → TTL garantisi

count > 20 ise:
  ZREM key str(now_us)                      → eklediğimizi geri al
  ZRANGE key 0 0 WITHSCORES                → en eski kayıt
  retry_after = (oldest_us + 60s - now_us) / 1_000_000
```

Fixed-window farkı: kullanıcı her zaman son 60 saniyedeki teklif sayısına göre değerlendirilir. Pencere sıfırlamasında burst yok.

### WhatNot Karşılaştırması

| Özellik | Önce | Sonra | WhatNot |
|---------|------|-------|---------|
| Algoritma | Fixed-window | Sliding window | Token bucket |
| Limit | 10/dak | 20/dak | ~30/dak (tahmin) |
| Scope | Global | Auction-scoped | Auction-scoped |
| İdempotency TTL | 30 s | 2 s | ~1-3 s |
| Client debounce | Yok | `_loading` guard | 300-500 ms |

### Dosyalar

| Dosya | Değişiklik |
|-------|------------|
| `backend/app/core/action_guard.py` | `check_sliding_window_rate()` eklendi (sorted set, microsecond precision) |
| `backend/app/routers/auction.py` | `@limiter.limit` kaldırıldı; sliding window + scope + TTL 2s |



---

## 54. Subscription On-Read Expiry Check + Apple S2S Cache Invalidation (commit d8a3ec44)

### Problem

Staging'de `teqlif` test kullanıcısı aynı build'in farklı açılışlarında bazen "PREMIUM", bazen "PRO" olarak görünüyordu. İnceleme üç yapısal kusur ortaya koydu:

1. **On-read expiry yok**: `auth/me`, Redis session cache'inden (`session:user:{id}`, TTL=15dk) `user_type` değerini doğrudan dönüyordu. `sub_expires_at` geçmiş olsa bile 15 dakika boyunca eski tier servis ediliyordu.
2. **Apple S2S handler cache'i temizlemiyordu**: `EXPIRED`/`REVOKE` event'lerinde DB `user_type = 'standard'` yazılıyordu, ancak Redis session key silinmiyordu. Sonuç: DB ile cache arasında 15 dakikaya kadar tutarsızlık.
3. **Cron-only reconciliation**: Günlük `check_expired_pro_users_task` (03:10) tek güvenlik katmanıydı. Cron çalışana kadar süresi dolmuş kullanıcılar premium tier ile işlem yapabiliyordu.

Neden PRO/PREMIUM arasında geçiş: Apple sandbox, saniyeler arayla birbiriyle çelişen S2S event'leri gönderdi (SUBSCRIBED tier3 sonra tier1 renewal). Her `auth/me` çağrısı farklı bir cache state'e denk geliyordu.

### Karar

**3-katman savunma tamamlandı.** L1 ve L2 mevcut, eksik olan L3 eklendi:

| Katman | Mekanizma | Gecikme | Güvenilirlik |
|--------|-----------|---------|--------------|
| L1 | Apple S2S event (EXPIRED/REVOKE) → DB + cache invalidate | Anlık | Düşük (sandbox unreliable) |
| L2 | Daily cron 03:10 — `check_expired_pro_users_task` | 0–24 saat | Yüksek |
| L3 | **On-read expiry check** — `auth/me`'de `sub_expires_at` kontrol | Anlık | Çok Yüksek |

### L3: `_effective_user_type()`

`backend/app/utils/auth.py`'e eklendi:

```python
def _effective_user_type(user_type, sub_expires_at, sub_grace_until) -> str:
    if user_type not in SUBSCRIPTION_TIERS:
        return user_type          # standard veya bilinmeyen — dokunma
    if sub_expires_at is None:
        return user_type          # süresiz (gelecekte kullanılabilir)
    now = datetime.now(timezone.utc)
    if sub_expires_at > now:
        return user_type          # hâlâ geçerli
    if sub_grace_until and sub_grace_until > now:
        return user_type          # grace period aktif
    return TIER_STANDARD          # süresi dolmuş — downgrade
```

İki noktada uygulanır:
- **Redis cache'e yazarken**: `data["user_type"] = _effective_user_type(...)` — cache'e doğrudan stale tier yazılmaz.
- **ORM'den DTO üretirken**: `dto.model_copy(update={"user_type": effective})` — DB güncellemesi beklenilmeksizin doğru tier döner.

Cache hit path'inde (en sık path) ek kontrol **yoktur** — cache'e zaten doğru tier yazıldığından tekrar kontrol gerekmez. Bu kasıtlı: her request'te `sub_expires_at` parse etmek cache'in amacını zayıflatır.

### L1 Güçlendirme: Apple S2S Cache Invalidation

`backend/app/services/store/notifications/apple_handler.py`'e eklendi:

```python
@staticmethod
async def _invalidate_cache(user_id: int) -> None:
    try:
        from app.utils.auth import invalidate_user_session_cache
        await invalidate_user_session_cache(user_id)
    except Exception as exc:
        logger.warning("[AppleNotif] session cache invalidate başarısız | user=%s | %s", ...)
```

`_handle_expired()` ve `_handle_revoke()` içinde DB UPDATE'ten hemen sonra çağrılır. Fail-safe: cache silinmese de L3 on-read check devreye girer.

### Tasarım Notları

- **Cache hit path'inde kontrol yok** — kasıtlı. `sub_expires_at` değeri cache'e yazılırken zaten efektif tier ile yazılıyor; her okumada tekrar parse etmek gereksiz overhead.
- **Fail-open** — `_invalidate_cache()` exception yakalar ve devam eder; L3 ikincil güvencedir.
- **Grace period korunur** — `sub_grace_until > now` ise tier düşürülmez. Apple DID_FAIL_TO_RENEW+GRACE_PERIOD event'ı bunu sağlar.
- **Non-subscription tier'lar dokunulmaz** — `SUBSCRIPTION_TIERS` frozenset dışındaki değerler (örn. `'standard'`) olduğu gibi döner.

### Dosyalar

| Dosya | Değişiklik |
|-------|------------|
| `backend/app/utils/auth.py` | `_effective_user_type()` eklendi; cache write + DTO return'da uygulandı |
| `backend/app/services/store/notifications/apple_handler.py` | `_invalidate_cache()` eklendi; `_handle_expired` + `_handle_revoke`'da çağrıldı |

---

## 55. CallPolicy — Canlı Yayında Gelen Arama Engelleme (commit 54e7a54c)

### Problem

Canlı yayın yapan bir kullanıcıya arama geldiğinde mevcut sistem bunu yönetmiyordu:
- `is_busy()` fonksiyonu `"live_streaming"` durumunu kapsamıyordu.
- `call_presence` stream başlangıcında veya sonunda güncellenmiyordu.
- Arama başlatma router'ı doğrudan meşgul kontrolüne geçiyordu; başka çağrılamama sebepleri için genişletmek zordu.

Ek olarak, bu özelliğin ücretli kullanıcılar tarafından Bildirim Ayarları ekranından açılıp kapatılabilir olması istendi.

### Karar

**CallPolicy servis katmanı** eklendi. Pre-flight check mantığı router'dan ayrıldı; tek sorumluluk ilkesi ve test edilebilirlik sağlandı.

#### Veri akışı

```
ConfirmLiveCommand.execute()
  → Redis stream:is_live:{id} SET
  → call_presence.set_presence(host_id, "live_streaming", stream_id, [])

start_call() (calls router)
  → CallPolicy.check_callee_callable(callee)
       → is_live_streaming(callee.id)
       → prefs.block_calls_while_live → true ise 409 USER_LIVE_BUSY

finalize_stream() (stream_finalizer)
  → Redis stream:is_live DEL
  → call_presence.clear_presence(host_id)
```

#### CallPolicy (backend/app/services/call_policy.py)

```python
class CallPolicy:
    async def check_callee_callable(self, callee) -> None:
        from app.services.call_presence import is_live_streaming
        prefs = callee.notification_prefs or {}
        if await is_live_streaming(callee.id):
            block = prefs.get("block_calls_while_live", True)
            if block:
                raise AppException(status_code=409, code="USER_LIVE_BUSY",
                                   message="User is live streaming")
```

Varsayılan `True` — özellik kapatılmadıkça tüm kullanıcılar (ücretli/ücretsiz ayrımı olmaksızın) korunur. Ayarı değiştirme ise subscription gerektirir.

#### call_presence güncellemeleri

```python
async def is_live_streaming(uid: int) -> bool:
    p = await get_presence(uid)
    return p is not None and p.get("status") == "live_streaming"

async def is_busy(uid: int) -> bool:
    p = await get_presence(uid)
    return p is not None and p.get("status") in ("ringing", "in_call", "live_streaming")
```

`is_busy()` artık `"live_streaming"` durumunu da kapsar — arka plan işlemleri için geriye dönük uyumlu.

#### Tier guard (auth router)

`block_calls_while_live` alanını değiştirmek subscription gerektirir:

```python
if data.model_fields_set & {"block_calls_while_live"}:
    if current_user.user_type not in SUBSCRIPTION_TIERS:
        raise ForbiddenException(code="FEATURE_REQUIRES_SUBSCRIPTION")
```

Okuma/varsayılan değer subscription gerektirmez — tüm kullanıcılar özelliği alır, sadece kapatma/açma ücretli.

#### Flutter (Bildirim Ayarları ekranı)

`_ProSection`'a yeni toggle kartı eklendi:
- Ücretsiz kullanıcı: `Icons.lock_outline` ile kilitli kart (varsayılan `true` ile çalışır)
- Subscription kullanıcı: Switch açık/kapalı

ARB anahtarları: `notifCallsWhileLiveTitle` / `notifCallsWhileLiveDesc` — tr/en/ar/ru/de.

### Hata kodu

| Kod | HTTP | Anlam |
|-----|------|-------|
| `USER_LIVE_BUSY` | 409 | Aranan kişi canlı yayında ve arama engelleme açık |
| `USER_BUSY` | 409 | Aranan kişi başka bir çağrıda |

İki ayrı kod, caller tarafında farklı UX mesajı gösterilmesini sağlar.

### Tasarım Notları

- **Fail-safe**: `ConfirmLiveCommand` ve `finalize_stream` içindeki `call_presence` çağrıları try/except ile sarılmıştır — başarısız olursa stream akışı bozulmaz.
- **Tek temizlik noktası**: `finalize_stream()` tüm stream bitiş yollarını (EndStreamCommand, force_close, admin_end) kapsar; `clear_presence` buraya eklendi, başka yere eklenmedi.
- **Varsayılan güvenli**: `block_calls_while_live` varsayılanı `True` — kullanıcı hiç ayar yapmasa da yayın sırasında aramalar engellenir.
- **CallPolicy genişletilebilir**: Gelecekte "arama engelleme (kullanıcı tarafından)" veya "sadece takip edilmeyenlerden engelle" gibi kurallar buraya eklenebilir, router değişmez.

### Dosyalar

| Dosya | Değişiklik |
|-------|------------|
| `backend/app/services/call_policy.py` | Yeni — `CallPolicy.check_callee_callable()` |
| `backend/app/services/call_presence.py` | `is_live_streaming()` eklendi; `is_busy()` live_streaming kapsar |
| `backend/app/use_cases/streams/commands/lifecycle_commands.py` | `ConfirmLiveCommand`: stream başlayınca presence yaz |
| `backend/app/use_cases/streams/stream_finalizer.py` | `finalize_stream`: stream bitince presence temizle |
| `backend/app/schemas/user.py` | `DEFAULT_NOTIF_PREFS` + `NotificationPrefs`'e `block_calls_while_live: bool = True` |
| `backend/app/routers/auth.py` | `update_notification_prefs`: tier guard |
| `backend/app/routers/calls.py` | `start_call`: `CallPolicy().check_callee_callable(callee)` |
| `mobile/lib/screens/viewmodels/notification_settings_view_model.dart` | `blockCallsWhileLive` state + `setBlockCallsWhileLive()` |
| `mobile/lib/screens/notification_settings_screen.dart` | `_ProSection`'a yeni toggle kartı |
| `documents/language/app_*.arb` (5 dosya) | `notifCallsWhileLiveTitle` + `notifCallsWhileLiveDesc` |


---

## 56. Subscription Tier Tutarlılığı: Sorumluluk Ayrımı + Apple RENEWAL Guard + 15 dk Cron

### Problem

§55 sonrası staging analizi üç ayrı yapısal kusur ortaya koydu:

**1. `GetWalletSummaryQuery` sorumluluk sızıntısı**
`GET /wallet/summary` endpoint'i `user_type`'ı doğrudan DB'den ham okuyordu:
```python
# Önceki — tehlikeli
user_type = u[1] if u else "standard"   # sub_expires_at kontrolü yok
```
§54'ün `_effective_user_type()` on-read check'i yalnızca `get_current_user` akışında uygulanıyordu. `wallet/summary` bu akıştan geçmediği için DB'deki stale `user_type = tier4`'ü doğrudan döndürüyor, cüzdan "PREMIUM+" gösterirken uygulamanın her yeri "standart" diyordu.

**2. Apple S2S RENEWAL handler geçmiş tarihli `expiresDate` yazıyor**
Apple Sandbox'ta (ve nadiren prodda) S2S RENEWAL bildirimleri gecikmiş teslim edilebiliyor. Bildirimdeki `expiresDate` geçmişte bir tarih olabilir. Önceki handler bu tarihi koşulsuz yazıyordu:
```sql
UPDATE users SET sub_expires_at = :exp   -- geçmiş tarih yazılabilir
```
Sonuç: aktif aboneliği olan kullanıcı gecikmiş S2S nedeniyle stale `sub_expires_at` alıyor.

**3. Expiry cron günde 1 çalışıyordu**
`check_expired_pro_users_task` gece 03:10'da çalışıyordu. Gece yarısında dolmuş bir abonelik 27 saate kadar DB'de stale kalabiliyordu.

### Karar

Üç bağımsız fix, birbirini tamamlayan katmanlar olarak uygulandı:

#### Fix 1 — Sorumluluk ayrımı: router compose eder

**Mimari ilke:** Tier hesaplama auth katmanının sorumluluğudur. Data query katmanı finansal veri okur, iş kuralı hesaplamaz.

`wallet_summary` endpoint'i `current_user` bağımlılığına sahip. `current_user.user_type`, `get_current_user` → `_fetch_and_cache_user()` → `_effective_user_type()` zincirinden geçerek hesaplanmış efektif tier'dir. Query bu hesaplamayı tekrarlamak zorunda değil:

```python
# wallet.py router
result = await GetWalletSummaryQuery(db).execute(current_user.id)
result["user_type"] = current_user.user_type   # auth katmanından, DB'den değil
return result
```

`GetWalletSummaryQuery.execute()` artık `user_type` okumaz. Auth katmanı tier hesaplar, data katmanı finansal veri okur, router compose eder — tek sorumluluk ilkesi.

#### Fix 2 — Apple RENEWAL handler: `GREATEST` guard

```sql
-- Önceki
sub_expires_at = :exp

-- Yeni
sub_expires_at = GREATEST(COALESCE(sub_expires_at, :exp), :exp)
```

`GREATEST()` garantisi: `sub_expires_at` asla geri taşınmaz. Gecikmiş bir S2S bildirimi eski `expiresDate` ile gelirse, DB'deki daha yeni tarih korunur.

Bu aynı zamanda idempotent: aynı bildirim birden fazla kez gelse de sonuç değişmez.

#### Fix 3 — Cron 15 dakikaya

`schedule.yaml`:
```yaml
# Önceki
- name: check_expired_pro_users_task
  hour: 3
  minute: 10
  watchdog_m: 1440

# Yeni
- name: check_expired_pro_users_task
  minute: [0, 15, 30, 45]   # her saat başı 4 kez = 15 dakikada bir
  watchdog_m: 20
```

Staleness penceresi: 24 saat → 15 dakika.

### Katman mimarisi — §56 sonrası

| Katman | Mekanizma | Gecikme | Açıklama |
|--------|-----------|---------|----------|
| L1 | Apple S2S EXPIRED/REVOKE → DB + cache invalidate | Anlık | RENEWAL'da GREATEST guard |
| L2 | 15 dk cron — `check_expired_pro_users_task` | ≤15 dk | Eskiden 24 saat |
| L3 | On-read check — `_effective_user_type()` | Anlık | Son savunma; auth akışında |
| L4 | **Sorumluluk ayrımı** — router injection | - | Her endpoint auth'tan tier alır |

L4 yeni katman değil, L3'ün tutarlı uygulanması. §54, L3'ü `auth/me` yoluna ekledi; §56, L3'ün tüm endpoint'lerde geçerli olmasını garanti altına aldı.

### Neden workaround değil

**Workaround olsaydı:** `GetWalletSummaryQuery.execute()`'ya `_effective_user_type()` çağrısı eklenirdi. Tier hesaplama mantığı query katmanına sızar, aynı mantık iki yerde bulunurdu.

**Clean architecture:** Query katmanı hesaplama yapmaz. `current_user.user_type` auth katmanında bir kez hesaplanır, ihtiyaç duyan tüm endpoint'lere dependency injection ile ulaşır.

### Tasarım Notları

- **§54 on-read check'i kaldırılmadı** — L3 olarak kalır. L2 (cron) + L4 (router injection) birlikte L3'ü "son savunma" konumuna taşıdı; "birincil mekanizma" değil.
- **GREATEST idempotency** — Apple'ın aynı RENEWAL bildirimini birden fazla kez teslim etmesi (sandbox'ta yaygın) `sub_expires_at`'i değiştirmez.
- **watchdog_m: 20** — 15 dk cron için watchdog toleransı 20 dakika. Bir çalışma atlanırsa Telegram uyarısı gönderilir.
- **Google Play uygulaması yok** — `google_handler.py` RENEWAL mantığı farklı; Google Play S2S gecikmeli bildirim sorunu daha az ciddi. Ayrı ADR gerekirse eklenebilir.

### Dosyalar

| Dosya | Değişiklik |
|-------|------------|
| `deploy/scale/V2.1/schedule.yaml` | `check_expired_pro_users_task`: günlük 03:10 → `minute: [0,15,30,45]`, `watchdog_m: 20` |
| `backend/app/services/store/notifications/apple_handler.py` | `_handle_did_renew()`: `GREATEST(COALESCE(sub_expires_at, :exp), :exp)` |
| `backend/app/routers/wallet.py` | `wallet_summary`: `result["user_type"] = current_user.user_type` |
| `backend/app/use_cases/wallet/queries/get_wallet_summary_query.py` | `user_type` DB'den okunmuyor; dönen dict'ten çıkarıldı |


---

## 57. effective_tier Domain Katmanına Taşındı; Hediye Komisyonu Staleness Giderildi

### Problem

§56, `wallet/summary` endpoint'inde `user_type` DB stale sorununu router injection ile çözdü. Ancak aynı staleness riski `send_gift_command.py`'da da mevcuttu ve farklı bir mimari kusurla birleşiyordu:

**1. `send_gift_command` stale `user_type` okuyordu**

```python
# Önceki — tehlikeli
"SELECT id, user_type FROM users WHERE username = :uname ..."
receiver_id, receiver_type = receiver
host_share_pct = int(commission_rate(receiver_type) * 100)
```

`receiver_type` DB'den ham okunuyor, `effective_tier()` çağrılmıyordu. Süresi dolmuş aboneliği olan bir yayıncı Apple S2S gecikmesinde %75–%100 komisyon almaya devam edebilirdi.

**2. `_effective_user_type()` yanlış katmandaydı**

Mantığı saf domain işlemi (I/O yok, zaman kontrolü): "bu user_type + sub_expires_at + sub_grace_until bileşimi efektif hangi tier?" sorusunu yanıtlar. Ancak `app.utils.auth`'ta tanımlıydı — delivery/auth katmanı.

`send_gift_command.py` (use case katmanı) bu mantığa ihtiyaç duyuyor. Use case → auth bağımlılığı Clean Architecture'ın dependency rule'unu ihlal eder:

```
Delivery (auth.py)        ← use case buraya bağlanmamalı
      ↑
Application (use case)
      ↑
Domain (tier.py)          ← doğru bağımlılık yönü
```

### Karar

#### Fix 1 — `effective_tier()` domain katmanına taşındı

`tier.py` tek kaynak ilkesini sürdürür; tüm tier mantığı buradadır.

```python
# tier.py — yeni public fonksiyon
def effective_tier(
    user_type: str,
    sub_expires_at: Optional[datetime],
    sub_grace_until: Optional[datetime],
) -> str:
    if user_type not in SUBSCRIPTION_TIERS:
        return user_type
    if sub_expires_at is None:
        return user_type
    now = datetime.now(timezone.utc)
    if sub_expires_at > now:
        return user_type
    if sub_grace_until and sub_grace_until > now:
        return user_type
    return TIER_STANDARD
```

#### Fix 2 — `auth._effective_user_type` delege eder

```python
# auth.py — delivery katmanı domain'e delege eder
def _effective_user_type(user_type, sub_expires_at, sub_grace_until):
    from app.services.subscription.tier import effective_tier
    return effective_tier(user_type, sub_expires_at, sub_grace_until)
```

Mevcut çağrı noktaları (`get_current_user` akışı) değişmez; yalnızca body delege eder.

#### Fix 3 — `send_gift_command` efektif tier hesaplar

```python
# Önceki
"SELECT id, user_type FROM users ..."
receiver_id, receiver_type = receiver

# Yeni
"SELECT id, user_type, sub_expires_at, sub_grace_until FROM users ..."
receiver_id, raw_type, sub_exp, sub_grace = receiver
receiver_type = effective_tier(raw_type, sub_exp, sub_grace)
```

Use case artık domain katmanından `effective_tier` import eder — dependency rule korunur.

### Dependency haritası — §57 sonrası

```
tier.py (domain)
  effective_tier()
        ↑              ↑
auth.py             send_gift_command.py
(delivery)          (use case)
_effective_user_type → delege
```

Her iki caller da domain katmanına bağlanır. Çapraz bağımlılık (use case → delivery) ortadan kalktı.

### Tasarım Notları

- **`_effective_user_type` kaldırılmadı** — `auth.py` içi call site'lar bu private fonksiyonu kullanıyor. Body'si artık `effective_tier`'a delege eder; bu bir adapter, gereksiz duplikasyon değil.
- **Staleness penceresi** — `send_gift_command` için §56'nın L2 cron (15 dk) ve L3 on-read check devreye girmez (alıcı `current_user` değil). `effective_tier()` bu boşluğu kapatır: hediye anında alıcının gerçek tier'ı hesaplanır.
- **`i18n` tutarsızlıkları** — Aynı inceleme döngüsünde ARB string'leri kod gerçeğiyle eşitlendi: `subSheetSubtitle`, `walletEarningsProBadge` (dinamik `{rate}`), `membershipFeatureRevenueDesc`, `tierProPlusDesc` (1080p → 720p), `listingReactivateProUpsell` (5 → 3). Detay bu ADR'nin kapsamı dışı; commit `66ce6f82`.

### Dosyalar

| Dosya | Değişiklik |
|-------|------------|
| `backend/app/services/subscription/tier.py` | `effective_tier(user_type, sub_expires_at, sub_grace_until)` eklendi |
| `backend/app/utils/auth.py` | `_effective_user_type`: mantık kaldırıldı, `tier.effective_tier`'a delege |
| `backend/app/use_cases/wallet/commands/send_gift_command.py` | `SELECT` + `sub_expires_at`/`sub_grace_until`; `effective_tier()` çağrısı |

---

## 58. Çağrı Ekranı Kapanmama — checkActiveCall connecting State + disconnect Timeout

### Problem

iOS "tucibeyin" → Android "teqlif" araması: çağrı başladı, iOS arayan çağrıyı bitirdi, ancak Android'de çağrı ekranı kapanmadı. Timer saymıyor, çağrı bitmedi mesajı yok — zombie ekran.

**Kök Neden 1 — `checkActiveCall()` `connecting` state'ini atlıyor**

`call_ended` gibi terminal WS olayları backend'de replay store'a **yazılmaz** (bilerek: `if event_type not in ("call_ended", "call_rejected", ...):`). WS bağlantısı kesilip yeniden bağlandığında `call_ended` replay edilmez.

`checkActiveCall()` WS `connected` olayında (yeniden bağlanma) çağrılır ve bağlantıyı backend'e karşı doğrular. Ancak eski kodu yalnızca `active` ve `reconnecting` state'leri kontrol ediyordu:

```dart
// Önceki — hatalı
if (currentStatus == CallStatus.active || currentStatus == CallStatus.reconnecting) {
```

Callee `call_accepted` → `acceptCall()` akışında `CallStatus.connecting` state'ine girer (LiveKit odaya katılıyor). Bu state WS kesilmesiyle bertaraf edilirse callee, `ended` çağrı ile `connecting` state'inde kalır — sonsuza kadar.

**Kök Neden 2 — `_disconnectRoom()` askıya alınabilir**

`_hangUpLocally()` → `await _disconnectRoom()` → `await _roomAdapter.disconnect()` → `await _room!.disconnect()` zinciri `connect()` uçuştayken bloke olabilir. `_connectingTimeoutTimer` bu `await` öncesinde iptal edildiğinden yedek mekanizma kalmaz — state transition kalıcı olarak bloke olur.

### Karar

#### Fix 1 — `checkActiveCall()` `connecting` state'ini kapsar

```dart
// call_service.dart — checkActiveCall()
if (currentStatus == CallStatus.active ||
    currentStatus == CallStatus.reconnecting ||
    currentStatus == CallStatus.connecting) {
  final activeCallId = state.value.callId;
  if (activeCallId != null) {
    try {
      final backendStatus = await _repository.getCallStatus(activeCallId);
      _cpLog('RECOVERY', 'checkActiveCall (${currentStatus.name}) → backendStatus=$backendStatus callId=$activeCallId');
      if (backendStatus == 'ended' || backendStatus == 'rejected' || backendStatus == 'missed') {
        _cpLog('RECOVERY', 'checkActiveCall → stale ${currentStatus.name} cleared | callId=$activeCallId backendStatus=$backendStatus');
        await _notif.endAllCalls();
        await _hangUpLocally(status: CallStatus.ended, endReason: EndReason.remote);
      }
    } catch (e) {
      _cpLog('RECOVERY', 'checkActiveCall ${currentStatus.name}-verify FAILED | $e (non-fatal)');
    }
  }
  return;
}
```

Bu bir eksik case tamamlamasıdır — workaround değil. Mevcut recovery mekanizması `connecting` state'ini kapsamamaktaydı.

#### Fix 2 — `_disconnectRoom()` timeout

```dart
// call_service.dart — _hangUpLocally()
await _disconnectRoom().timeout(
  const Duration(seconds: 6),
  onTimeout: () {
    _cpLog('END', '_disconnectRoom TIMEOUT (6s) — proceeding with state transition (room cleanup in background)');
  },
);
```

LiveKit üçüncü taraf kütüphanesi `connect()` uçuştayken `disconnect()` bloke edebilir; bu kütüphane içinden düzeltilemez. Dart'ta third-party async bloklanmalarına karşı `.timeout()` standart pattern — pragma değil, kabul edilebilir pragmatizm. Oda cleanup arka planda devam eder; state transition 6 saniye sonra ilerler.

### Tasarım Notları

- **Fix 1 clean fix'tir.** `checkActiveCall()` WS replay'in kapsamadığı durumlar için vardır. `connecting` bu kapsamın doğal parçası — `active`/`reconnecting` ile aynı backend doğrulama bloğu çalışır.
- **Fix 2 pragmatik defensive measure'dır.** Alternatifler (CancellationToken, Completer bazlı custom adapter) soruna orantısız karmaşıklık getirir. Kabul edilebilir trade-off: 6 saniyelik timeout penceresi karşısında zombie ekran.
- **`RoomDisconnectedEvent` yolu** (LiveKit odası silindiğinde `endCall()` trigger eder) Fix 1 tetiklenmeden önce de kurtarabilir; Fix 1 bu yolun çalışmadığı (WS kesilmesi + LiveKit silme gecikmesi) senaryoyu kapatır.

### Dosyalar

| Dosya | Değişiklik |
|-------|------------|
| `mobile/lib/services/call_service.dart` | `checkActiveCall()`: `connecting` state eklendi; `_hangUpLocally()`: `_disconnectRoom().timeout(6s)` |

---

## 59. SQLAlchemy Relationship Loading Kuralı

**Tarih:** 2026-12-04  
**Referans:** `documents/optimization/V1.0/SQLAlchemy.md`

### Kural

**Her yeni SQLAlchemy relationship `lazy="raise"` ile tanımlanır.**  
Eager loading ihtiyaç duyulan sorgu noktasında `options(selectinload(...))` veya `options(joinedload(...))` ile açılır.

```python
# ✅ Doğru — model tanımı
likes: Mapped[list["ListingLike"]] = relationship(
    "ListingLike", cascade="all, delete-orphan", lazy="raise"
)

# ✅ Doğru — ihtiyaç noktasında açık eager loading
result = await db.execute(
    select(LiveStream)
    .options(selectinload(LiveStream.host))
    .where(LiveStream.is_live)
)

# ❌ Yanlış — model genelinde lazy="selectin" veya lazy="select"
host: Mapped["User"] = relationship("User", lazy="selectin")  # her yüklemede tetiklenir
```

### Neden

SQLAlchemy varsayılanı `lazy="select"` — ilişkiye erişildiğinde otomatik SELECT fırlatır. Async context'te bu `MissingGreenlet` hatasına yol açar; sync context'te sessizce N+1 yapılır. `lazy="raise"` bu ikisini de önler: ilişkiye kazara erişilirse `InvalidRequestError` fırlatılır, sorun görünür hale gelir.

### Dosyalar

| Dosya | Durum |
|-------|-------|
| `backend/app/models/listing.py:81` | ✅ `lazy="raise"` |
| `backend/app/models/story.py:35` | ✅ `lazy="raise"` |
| `backend/app/models/stream.py:42` | ✅ `lazy="raise"` |
| `backend/app/models/stream.py:40` | ✅ `lazy="raise"` (eski: selectin) |
| `backend/app/routers/streams.py` | ✅ `selectinload(LiveStream.host)` eklendi |
| `backend/app/use_cases/streams/queries/misc_queries.py` | ✅ `selectinload(LiveStream.host)` eklendi |
| `backend/app/use_cases/search/queries/search_all_query.py` | ✅ `selectinload(LiveStream.host)` eklendi |
| `backend/app/use_cases/search/queries/explore_query.py` | ✅ `selectinload(LiveStream.host)` eklendi (2 sorgu) |

---

## 60. nodeData Entegrasyonu + Lambda Architecture (commit 149989f6)

**Tarih:** 2026-12-08

### Problem

1. **ClickHouse performansı:** node2 HDD (~440 IOPS 4k) üzerinde CH, tüm analytics sorgularını yavaşlatıyordu. ML training + pre-compute sırasında tahmin edilemeyen gecikme.
2. **Tracking bypass yok:** Mobil analytics eventleri node1 üzerinden geçiyor, gereksiz yük yaratıyordu.
3. **Lambda verisi yok:** `hesitations`, `engagement`, `hot_leads`, `similar` gibi algoritmik veriler sadece istek anında CH'dan hesaplanıyor (pahalı), pre-compute edilmiyordu.
4. **PG'siz node worker sorunsalı:** `WorkerSettings` tüm 108+ ARQ fonksiyonunu yüklüyor, `DATABASE_URL` boş node'da PG-bağımlı cron job'lar crash veriyordu.

### Karar

**nodeData** (OVH Gravelines FR, bare metal, NVMe RAID-0) tüm analytics + batch compute + ML workload'ını taşıdı. node1 saf serving plane olarak kaldı.

1. **ClickHouse nodeData'ya taşındı** — 265k IOPS 4k, AVX-512 SIMD; node2 CH kaldırıldı, sadece backup hedefi.
2. **teqlif-tracking servisi** nodeData'da çalışır, `tracking.teqlif.com` DNS Only → nodeData:443.
3. **WorkerSettingsNodeData** sınıfı: 4 faz, 24 fonksiyon (lambda × 6, compute × 10, ML × 8).
4. **Lambda pre-compute** gece 00:05–00:50 UTC: 6 task → Redis `lambda:*` keys (TTL 25h/5h).
5. **Compute batch** 02:30–04:20 UTC: analytics CH cache (PHASE 1) + 9 PG compute task (PHASE 2).
   PostgreSQL → node1 (10.10.0.1:5432) üzerinden WireGuard.
6. **ML eğitim** 05:00–06:30 UTC (PHASE 3): BPR, item2vec, KMeans, GBR, churn; model dosyaları
   `model_sync.sh` ile rsync → node1 (`MODEL_SYNC_TARGET` env'inden okunur, hardcode değil).
7. **Mtime-based hot-reload**: node1'deki ML service'ler yeni model dosyasını process restart gerektirmeden yükler.

### Lambda Task Tablosu

| Task | UTC | Redis Key Pattern | TTL |
|------|-----|------------------|-----|
| `precompute_lambda_hesitations_task` | 00:05 | `lambda:hesitations:{listing_id}` | 25h |
| `precompute_lambda_engagement_task` | 00:10 | `lambda:engagement:{listing_id}` | 25h |
| `precompute_lambda_audience_task` | 00:20 | `lambda:audience:{user_id}` | 25h |
| `precompute_lambda_seller_stats_task` | 00:30 | `lambda:seller:{user_id}` | 25h |
| `precompute_lambda_hot_leads_task` | 00:40 | `lambda:hot_leads` (max 500) | 5h |
| `precompute_lambda_ds_suggestions_task` | 00:50 | `lambda:similar:{listing_id}` (max 20) | 25h |

### Kural

- nodeData worker `WorkerSettingsNodeData` kullanır, asla `WorkerSettings` değil.
- `WorkerSettings` (node1) ML eğitim + lambda task'larını içermez — bunlar `WorkerSettingsNodeData`'ya özgüdür.
- nodeData `DATABASE_URL` = `postgresql+asyncpg://<user>:<pass>@10.10.0.1:5432/<db>` (WireGuard). `.env.production`'da tanımlı.
- `MODEL_SYNC_TARGET` env'i boş olan node'larda `_sync_models_to_target()` no-op — node-bağımlı kod yok.
- `preload_i18n_cache` ve benzeri utility'ler `settings.database_url` guard ile Redis-only moda geçer.
- `teqlif-restart` nodeData'da çalışır (pip_sync + sync_services + tracking + worker restart).
- ClickHouse backup: node2'deki `clickhouse_backup.sh` WG:9000 üzerinden nodeData'ya bağlanır (UFW: `allow proto tcp from 10.10.0.0/24 to any port 9000`).
- `populate_foryou_feed_task` ve `rebuild_faiss_index_task` node1'de kalır — pgvector + FAISS index node1 RAM'inde.

### Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `backend/app/worker.py` | `WorkerSettingsNodeData` genişletildi: lambda×6, compute×10, ML×8; `_sync_models_to_target()` configurable rsync |
| `backend/app/config.py` | `model_sync_target: str = ""` eklendi |
| `backend/app/schedule_loader.py` | `EDGE_NODE_ID` filtresi — `node:` field ile nodeData'ya özel cron |
| `backend/app/database.py` | `DATABASE_URL` boşsa `engine=None`, `AsyncSessionLocal` → RuntimeError stub |
| `backend/app/utils/i18n.py` | `preload_i18n_cache` Redis-only mod (`DATABASE_URL` yoksa) |
| `backend/app/services/ml/item2vec_service.py` | mtime-based hot-reload |
| `backend/app/services/ml/bpr_service.py` | mtime-based hot-reload |
| `backend/app/services/ml/kmeans_service.py` | mtime-based hot-reload |
| `backend/app/services/ml/quality_service.py` | mtime-based hot-reload (model + scaler) |
| `backend/app/services/ml/churn_ml_service.py` | singleton cache + mtime-based hot-reload |
| `deploy/scale/V2.1/nodeData/systemd/teqlif-worker.service` | MemoryHigh=12G / Max=16G, CPUWeight=768 |
| `deploy/scale/V2.1/nodeData/resources/.env.production.template` | `DATABASE_URL`, `MODEL_SYNC_TARGET`, `MODEL_SYNC_USER` |
| `deploy/scale/V2.1/nodeData/resources/scripts/model_sync.sh` | `MODEL_SYNC_TARGET` env'inden hedef okur |
| `deploy/scale/V2.1/scripts/teqlif-restart.sh` | nodeData açıklaması eklendi, nodeData case güncellendi |
| `deploy/scale/V2.1/schedule.yaml` | 14 task `node: nodeData` + faz yorum başlıkları |
| `deploy/scale/V2.1/node2/resources/scripts/cluster_secrets_backup.sh` | nodeData eklendi |
| `deploy/scale/V2.1/teqlif-agent/configs/nodeData.yaml` | monitor_services: tracking + clickhouse-server |

---

## 61. WsReconnectPolicy + Mobil Cache Kalitesi (commit bbf3a214+)

**Tarih:** 2026-12-13

### Problem

Birden fazla bağımsız sorun tespit edildi:

1. **WS thundering herd:** `WsService._scheduleReconnect` sabit 3s, `NotifWsService._scheduleReconnect` sabit 5s gecikme kullanıyordu. Sunucu bakım/restart durumunda tüm istemciler aynı anda yeniden bağlanmaya çalışır — backend anlık spike yaşar.

2. **DRY ihlali (§10 benzeri):** Her iki WS servisinde özdeş reconnect mantığı bulunuyordu. §10'da `StreamCommerceNotifier<S>` ile çözülen sorunun aynısı.

3. **NotifWS `connected` event eksikliği:** `WsService` bağlantı kurunca `{type: connected}` yayınlıyor, `NotifWsService` yayınlamıyordu. `NotificationsTabViewModel` yeniden bağlantıda stale kalıyordu.

4. **MessagesTabViewModel `connected` event dinlemiyordu:** DM WS yeniden bağlandığında konuşma listesi HTTP yenilemesi tetiklenmiyordu — kullanıcı offline dönemde gelen mesajları göremiyordu (tab değiştirmeden).

5. **search_history logout'ta silinmiyordu:** `StorageService._clearAllLocalBoxes()` yeni `SearchHistoryService` box'ını (`search_history`) bilmiyordu — farklı kullanıcıya önceki kullanıcının arama geçmişi sızıyordu.

6. **Ana feed `cacheExtent` eksikliği:** `CustomScrollView` varsayılan 0px ön-render yapıyor, hızlı scroll'da görsel placeholder takılıyor.

### Karar

**WsReconnectPolicy** sınıfı çıkarıldı (`ws_reconnect_policy.dart`):
- **Exponential backoff + %25 jitter:** 1→2→4→8→16→30s max
- Her iki WS servisi bu sınıfı inject ederek kullanır — DRY
- Jitter: her istemci farklı zamanda bağlanır, sunucu spike'ı önlenir
- `reset()`: başarılı bağlantıda sayaç sıfırlanır
- `4008` (rate limited) → caller 15s sabit gecikme geçer; policy devreye girmez

**NotifWsService:** bağlantı kurulunca `{type: connected}` yayınlar.

**MessagesTabViewModel:** `type == 'connected'` → `load(silent: true)`.

**NotificationsTabViewModel:** `type == 'connected'` → `load(silent: true)`.

**StorageService._clearAllLocalBoxes():** `search_history` Hive box eklendi.

**HomeScreen CustomScrollView:** `cacheExtent: 1500` — 1.5 ekran aşağısı ön-render (scroll jank azalır).

### Kural

- WS reconnect gecikmesi için daima `WsReconnectPolicy.next()` kullanılır; sabit `Duration` yazılmaz.
- Yeni Hive box açan servis, `StorageService._clearAllLocalBoxes()` metoduna da eklenmelidir.
- `NotifWsService` yeni WS event tipi eklenirse `{type: connected}` gibi dahili olaylar `messageStream`'e eklenmemelidir (`connected` özeldir).

### Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `mobile/lib/services/ws_reconnect_policy.dart` | **YENİ** — exponential backoff + jitter policy |
| `mobile/lib/services/ws_service.dart` | `_reconnectPolicy: WsReconnectPolicy` inject; inline backoff kaldırıldı |
| `mobile/lib/services/notif_ws_service.dart` | `WsReconnectPolicy` + `{type: connected}` emit |
| `mobile/lib/screens/viewmodels/messages_view_model.dart` | `connected` → `load(silent:true)` (MessagesTab + NotificationsTab) |
| `mobile/lib/services/storage_service.dart` | `_clearAllLocalBoxes`: `search_history` eklendi |
| `mobile/lib/screens/home_screen.dart` | `cacheExtent: 1500` |

---

## ADR §62 — Backup Güvenilirlik Düzeltmeleri (2026-12-13)

### Problem

Kod incelemesi 7 somut bug/risk ortaya koydu:

1. `pg_wal_cleanup` (06:30) ve `offsite_sync` (06:30) aynı WAL dizinini eşzamanlı okuyup siliyordu → restic `ENOENT` ile çökebilir.
2. `financial_worm_backup.sh`: psql bağlantı hatası `2>/dev/null || true` ile yutuluyordu → boş JSONL + geçerli SHA-256 + restic snapshot + `job_ok` → sessiz veri kaybı.
3. `clickhouse_backup.sh` (nodeData): `rsync ... || echo "WARN"` sonrası `echo "rsync → node2 OK"` koşulsuz yazılıyordu → `OnFailure` hiç tetiklenmiyordu.
4. `offsite_sync.sh` ve `offsite_wal_sync.sh`'ta `--retry-lock` yoktu; eşzamanlı restic çalışmalarına karşı `flock` da yoktu → prune sırasında lock çakışması.
5. `offsite_sync.sh` yedek listesinde `monitor-config` (Prometheus/Loki/Alertmanager) eksikti.
6. `redis_backup.sh`: BGSAVE polling döngüsü timeout'ta durumu doğrulamadan `cp` yapıyordu → tamamlanmamış RDB kopyalanabilir.
7. `offsite-prune.service`: 3 ayrı `--prune` → her biri HDD üzerinde ayrı exclusive lock → toplam lock süresi 3×; ardından gelen `offsite_wal_sync` lock alamıyor.
8. `pg_wal` restic tag retention: `--keep-within 7d`; `pg_basebackup` 2 haftalık set tutuyor → eski basebackup'a dönmek için WAL yok.

### Karar

Her düzeltme fail-fast + sessiz hata yok prensibine göre yapıldı:

- `pg_wal_cleanup` timer 07:15'e alındı (her iki offsite script biter, WAL dizini sakin).
- `financial_worm_backup.sh`: Script başına `psql -c "SELECT 1"` fail-fast kontrolü; `|| true` kaldırıldı.
- `clickhouse_backup.sh` (nodeData): `rsync` sonucu `if/else` ile ayrıldı; başarısızda `exit 1`.
- `offsite_sync.sh` + `offsite_wal_sync.sh`: Paylaşımlı `flock -w 1800` (`.restic-offsite.lock`) + restic `--retry-lock 30m`.
- `offsite_sync.sh`: `monitor-config` yolu eklendi.
- `redis_backup.sh`: Loop sonrası `rdb_bgsave_in_progress=0` ve `rdb_last_bgsave_status=ok` doğrulaması; başarısızda `exit 1`.
- `offsite-prune.service`: 3×`forget --prune` → 3×`forget` (prune'suz) + 1×`restic prune`; `pg_wal` retention `7d` → `15d`.

### Kural

- Backup scriptlerinde bağlantı veya I/O hatalarını `|| true` ile yutmak yasaktır; fail-fast ile `exit 1` dön.
- Aynı restic reposuna yazan scriptler: (a) paylaşımlı `flock` ile eşzamanlılığı engelle, (b) `--retry-lock 30m` ile prune kilidini bekle.
- Yeni backup hedefi eklendiğinde `offsite_sync.sh` yol listesi de güncellenir.
- `pg_basebackup` retention artırılırsa `offsite-prune.service`'teki `pg_wal --keep-within` senkron tutulur.

### Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `deploy/scale/V2.1/node2/systemd/teqlif-pg-wal-cleanup.timer` | 06:30 → 07:15 |
| `deploy/scale/V2.1/node2/resources/scripts/financial_worm_backup.sh` | Fail-fast bağlantı kontrolü; `\|\| true` kaldırıldı |
| `deploy/scale/V2.1/nodeData/resources/scripts/clickhouse_backup.sh` | rsync `if/else` + `exit 1` |
| `deploy/scale/V2.1/node2/resources/scripts/offsite_sync.sh` | `flock` + `--retry-lock 30m` + `monitor-config` yolu |
| `deploy/scale/V2.1/node2/resources/scripts/offsite_wal_sync.sh` | `flock` + `--retry-lock 30m` |
| `deploy/scale/V2.1/node101/systemd/teqlif-offsite-prune.service` | 3×`--prune` → 1×`prune`; `pg_wal` 7d → 15d |
| `deploy/scale/V2.1/node2/resources/scripts/redis_backup.sh` | BGSAVE durum doğrulaması + `exit 1` |

---

## ADR §63 — İzleme, Güvenlik ve Systemd Güvenilirlik Düzeltmeleri (2026-12-13)

### Bağlam

Üçüncü mimari inceleme dört alan belirledi: Prometheus alert kural hataları, Cloudflare WAF bypass açığı, `BindsTo=` systemd kaskad restart riski ve konfigürasyon tutarsızlıkları (PgBouncer listen_addr, Redis maxmemory).

### Problem

1. **Alert kural hataları (4 adet)**:
   - `Node101ResticServerDown`: Yalnızca `node_exporter up==0` kontrol ediliyordu; restic-rest-server process crash edilince ölü bölge oluşuyordu.
   - `PgBouncerPoolExhausted`: `sv_idle_count==0` koşulu düşük trafikte sıfır olabilir — yanlış alarm üretiyordu.
   - `NVMeAvailableSpare Low`: Alert adında boşluk → promtool parse hatası.
   - node1 NVMe ve node2 HDD için SMART izlemesi yoktu.

2. **WAF bypass açığı**: node1 nginx'e direkt IP erişimi Cloudflare WAF'ı (rate limit, IP reputation, bot score) devre dışı bırakıyordu.

3. **ARQ worker `BindsTo=teqlif.service`**: FastAPI yeniden başlatıldığında üç ARQ worker da stop/start geçiyor; aktif job'lar kesiliyordu. `BindsTo` yerine `After` yeterli.

4. **PgBouncer `listen_addr`**: `pgbouncer.ini` sadece `127.0.0.1` dinliyordu; `01_architecture.md` ve node2 bağlantısı `10.10.0.1:6432` bekliyordu.

5. **Redis maxmemory dokümantasyon hatası**: `01_architecture.md` `4GB` yazıyordu, gerçek değer `8GB`.

### Karar

- Alert kuralları fail-fast + doğru PromQL metriği prensibine göre düzeltildi.
- Cloudflare Authenticated Origin Pulls (zone-level mTLS) ile direkt IP erişimi engellendi.
- ARQ worker servislerinden `BindsTo=` kaldırıldı; `After=` korundu (sıralama korunur, kaskad restart kalmaz).
- PgBouncer `listen_addr` WireGuard adresini kapsayacak şekilde genişletildi.
- Mimari dokümantasyon güncellendi (Redis 8GB).

### Kural

- Prometheus alert adlarında boşluk yasaktır; promtool-compatible CamelCase kullanılır.
- Alert koşulları prod davranışını test eden metrikle yazılır (`cl_waiting_count` → havuz tıkandı; `sv_idle_count==0` → düşük trafikte normal).
- Yeni disk/node eklendiğinde `smart_health` alert grubuna SMART kuralları eklenir.
- Cloudflare WAF'ı bypass edebilecek her server bloğuna `cloudflare-origin-pull.conf` include edilir. `uploads.teqlif.com` (MinIO presigned URL) istisna.
- `BindsTo=` yalnızca bağımlı servis durduğunda bu servisin de durması **zorunlu** olduğunda kullanılır. Çalışmaya devam etmesi gereken worker'larda `After=` yeterlidir.

### Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `deploy/scale/V2.1/nodeMonitor/config/teqlif/alert_rules.yml` | Node101ResticServerDown OR koşulu; PgBouncerPoolExhausted → `cl_waiting_count`; NVMeAvailableSpareLow (boşluk kaldırıldı); node1 NVMe + node2 HDD SMART alertleri eklendi |
| `deploy/scale/V2.1/node1/resources/nginx/cloudflare-origin-pull.conf` | YENİ — Cloudflare CA + `ssl_verify_client on` |
| `deploy/scale/V2.1/node1/resources/nginx/conf.d/teqlif.conf` | `teqlif.com` + `api.teqlif.com` bloklarına `include cloudflare-origin-pull.conf` eklendi |
| `deploy/scale/V2.1/node1/systemd/teqlif-worker.service` | `BindsTo=teqlif.service` kaldırıldı |
| `deploy/scale/V2.1/node1/systemd/teqlif-worker-critical.service` | `BindsTo=teqlif.service` kaldırıldı |
| `deploy/scale/V2.1/node1/systemd/teqlif-worker-video.service` | `BindsTo=teqlif.service` kaldırıldı |
| `deploy/scale/V2.1/node1/resources/pgbouncer/pgbouncer.ini` | `listen_addr = 127.0.0.1` → `127.0.0.1,10.10.0.1` |
| `deploy/scale/V2.1/documents/01_architecture.md` | Redis maxmemory 4GB → 8GB |

---

## ADR §64 — nginx Miras Hataları, SMART Collector, Alertmanager Inhibit Daraltması (2026-12-13)

### Bağlam

Dördüncü mimari inceleme dört alan belirledi: nginx `proxy_set_header` ve `add_header` miras hataları, SMART alert'lerin hiç tetiklenmemesi (collector eksikliği), Alertmanager inhibit_rules'un root-cause warning'leri gizlemesi ve tanımlı ama atanmamış `auth_limit` zone.

### Problem

1. **nginx proxy_set_header mirası**: `api.teqlif.com` server bloğundaki `Host/X-Real-IP/X-Forwarded-For/X-Forwarded-Proto` satırları, `location` bloklarında başka `proxy_set_header` yazıldığı için siliniyordu. FastAPI'ye gerçek IP gitmiyordu.
2. **nginx add_header mirası**: `teqlif.com`'da `/static/` lokasyonunun `add_header Cache-Control` yazması, server bloğundaki HSTS/nosniff güvenlik header'larını o lokasyon için siliyordu.
3. **SMART collector eksikliği**: ADR §63'te node1 ve node2 için 9 SMART alert eklendi; ancak her iki node'da da `textfile_collector` flag'i ve `teqlif-smart-collect.timer` yoktu — metrikler hiç üretilmiyordu.
4. **Alertmanager inhibit_rules gereğinden geniş**: `source_matchers: [severity="critical"]` herhangi bir critical alarm tetiklendiğinde tüm warning'leri susturuyordu. HTTP5xx veya PgReplication critical alarmı çalarken DiskSpaceLow, HighMemory gibi root-cause warning'ler görünmez kalıyordu.
5. **auth_limit zone atanmamış**: `nginx.conf`'ta `rate=5r/m` tanımlı `auth_limit` zone hiçbir location bloğuna bağlanmamıştı; login/register brute-force koruması işlevsizdi.

### Karar

- nginx `location` bloklarında miras kesilen tüm header'lar her blokta tekrarlandı; `api.teqlif.com` ve teqlif.com etkilenen lokasyonları düzeltildi.
- `/static/` lokasyonunda güvenlik header'ları (`add_header Cache-Control` yanına) eklendi.
- `common/scripts/smart_collect.sh` oluşturuldu — NVMe + SATA/HDD destek (iki ayrı döngü; mevcut olmayan disk tipi için döngü boş geçer). node1 ve node2 için `node-exporter-override.conf` ve `teqlif-smart-collect.timer` eklendi.
- Alertmanager `inhibit_rules` kaynağı `alertname="NodeDown"` ile daraltıldı.
- `/api/auth/` uç noktalarına `auth_limit` (5r/m, burst=3) atandı; hem `teqlif.com` hem `api.teqlif.com`'a eklendi.

### Kural

- nginx `location` bloğunda herhangi bir `proxy_set_header` yazılırsa parent `server` bloğundaki **tüm** `proxy_set_header` silinir. Yeni location açılırken tüm gerekli header'lar o blokta da tekrarlanır.
- `add_header` için aynı miras kuralı geçerlidir — parent güvenlik header'larının lokasyonda kaybolmaması için tekrarlanır.
- Alert kuralları eklenmeden önce ilgili exporter/collector'ın kurulu olup olmadığı kontrol edilir; yoksa aynı commit'te kurulur.
- Alertmanager `inhibit_rules` kaynağı mümkün olduğunca dar tutulur — `alertname="NodeDown"` tercih edilir, `severity="critical"` değil.
- `limit_req_zone` tanımlandığında aynı commit'te ilgili location bloğuna atanır.

### Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `deploy/scale/V2.1/node1/resources/nginx/conf.d/teqlif.conf` | `api.teqlif.com` WS + API lokasyonlarına proxy header tekrarı; `/static/` güvenlik header'ları; auth_limit location blokları |
| `deploy/scale/V2.1/nodeMonitor/config/teqlif/alertmanager.yml` | inhibit_rules: `severity="critical"` → `alertname="NodeDown"` |
| `deploy/scale/V2.1/common/scripts/smart_collect.sh` | YENİ — NVMe + SATA/HDD textfile_collector feeder |
| `deploy/scale/V2.1/node1/systemd/node-exporter-override.conf` | YENİ — `--collector.textfile.directory` |
| `deploy/scale/V2.1/node1/systemd/teqlif-smart-collect.service` | YENİ |
| `deploy/scale/V2.1/node1/systemd/teqlif-smart-collect.timer` | YENİ — 15 dakikada bir |
| `deploy/scale/V2.1/node2/systemd/node-exporter-override.conf` | `--collector.textfile.directory` eklendi |
| `deploy/scale/V2.1/node2/systemd/teqlif-smart-collect.service` | YENİ |
| `deploy/scale/V2.1/node2/systemd/teqlif-smart-collect.timer` | YENİ — 15 dakikada bir |
| `deploy/scale/V2.1/node1/resources/setup_exporters.sh` | SMART kurulum adımları eklendi |
| `deploy/scale/V2.1/node2/resources/setup_exporters.sh` | SMART kurulum adımları eklendi |
| `deploy/scale/V2.1/documents/01_architecture.md` | §4.1/§4.2 node-exporter + SMART; §4.7 inhibit_rules; §8.2 CF Origin Pull + auth_limit; §12.2 SMART timer satırları |

---

## ADR §65 — SMART Bitmask, nginx 429, certs.py Dinamik Eşik, healer.py Eksik Servisler, LiveKit WireGuard Webhook (2026-12-14)

### Bağlam

Beşinci mimari inceleme beş alan belirledi: `smart_collect.sh` çıkış kodu yanlış yorumu, nginx rate limit yanıt kodu, `teqlif-agent/modules/certs.py` dört hata, `healer.py` eksik servisler ve LiveKit webhook URL'sinin Cloudflare üzerinden geçmesi.

### Problem

1. **`smart_collect.sh` `|| continue` hatası**: `smartctl` çıkış kodu bir bitmask'tır — bit 3 (8) = SMART FAIL, bit 6 (64) = error log var. `|| continue` herhangi bir sıfır-dışı kodda diski atlıyor; tam uyarı üretilmesi gereken kritik durumda metrik yok.

2. **nginx rate limit 503 → 429**: `limit_req_status` ve `limit_conn_status` tanımsız — nginx varsayılan olarak 503 döndürüyor. 503 `Http5xxRateHigh` Prometheus alert'ini yanlış patlatıyor; RFC 6585'e göre doğru kod 429.

3. **`certs.py` dört hata**:
   - `_REDIS_MEM_WARN = 3.8 GB` sabit kodlu; Redis maxmemory 8GB'a yükseltilmişti (ADR §63) ama eşik güncellenmedi. Alert mesajında hâlâ `"maxmemory 4 GB"` yazıyordu.
   - `_STATIC_PORT_MAP`'te `teqlif-tracking` (8300) ve `clickhouse-server` (8123) yok; `monitor_services`'e eklenmiş ama port map'te yoktu → hiç izlenmiyordu.
   - `tracking.teqlif.com` `_DOMAINS` listesinde yoktu → TLS sertifikası izlenmiyordu.
   - `_CERT_WARN_DAYS = [30, 7]`: ilk eşleşen 30 olduğundan 3 gün kalan sertifika "eşik: 30 gün" mesajı üretiyor; 7-gün eşiğine hiç ulaşılmıyordu.

4. **`healer.py` eksik servisler**: `pgbouncer.service`, `nginx.service`, `teqlif-pg-receivewal.service`, `teqlif-tracking.service` `_SERVICES_TO_WATCH`'ta yoktu; bu servisler failed duruma geçse healer müdahale etmiyordu.

5. **LiveKit webhook Cloudflare üzerinden**: `https://www.teqlif.com/api/webhooks/livekit` public internet + Cloudflare WAF üzerinden geçiyor. Cloudflare Bot Fight Mode veya IP reputation bloğu webhook teslimini kesebilir; ayrıca gereksiz RTT ekliyor.

### Karar

1. **smartctl bitmask**: `|| continue` → `rc=0; ... || rc=$?; (( (rc & 3) != 0 )) && continue`. Bit 0 (komut-satırı hatası) ve bit 1 (aygıt açılamadı) gerçek hata olarak kabul edilir, diğer bit'ler (SMART fail, attribute fail, error log) metriklerin üretilmesini engellemez.

2. **nginx 429**: `nginx.conf` http{} bloğuna `limit_req_status 429;` ve `limit_conn_status 429;` eklendi.

3. **`auth_limit` `/refresh` çıkarıldı**: `/refresh` JWT yenileme CGNAT'ta tüm aktif oturumların aynı anda çağırdığı endpoint — 5r/m'de meşru kullanıcı oturumları düşüyordu. Brute-force riski `register|login|forgot-password` ile sınırlı.

4. **`certs.py` düzeltmeleri**:
   - `_REDIS_MEM_WARN` sabit kaldırıldı → `_REDIS_MEM_WARN_RATIO = 0.85`; `maxmemory` INFO'dan dinamik okunuyor.
   - `_STATIC_PORT_MAP`'e `"teqlif-tracking": [("127.0.0.1", 8300)]` ve `"clickhouse-server": [("127.0.0.1", 8123)]` eklendi.
   - `_DOMAINS`'e `"tracking.teqlif.com"` eklendi.
   - `_CERT_WARN_DAYS = [7, 30]` — küçükten büyüğe; ilk eşleşen eşik mesajda görünür (3 gün kalan sertifika "eşik: 7 gün" üretir).

5. **`healer.py` eksik servisler**: `pgbouncer.service`, `teqlif-pg-receivewal.service`, `clickhouse-server.service` (zaten vardı), `teqlif-tracking.service`, `nginx.service` eklendi. `LoadState=not-found` mekanizması bu servislerin olmadığı node'larda atlanmasını zaten sağlıyor.

6. **LiveKit webhook WireGuard**: `https://www.teqlif.com/api/webhooks/livekit` → `http://10.10.0.1:8000/api/webhooks/livekit`. node3/node4 → node1 WireGuard üzerinden doğrudan FastAPI'ye (port 8000 WG-only açık). Cloudflare bağımlılığı sıfır, RTT daha düşük.

### Kural

- `smartctl` çıkış kodu her zaman bitmask olarak işlenir; `|| continue` yasaktır, `(( (rc & 3) != 0 ))` kullanılır.
- nginx `limit_req_zone` ve `limit_conn_zone` tanımlandığında `limit_req_status 429;` ve `limit_conn_status 429;` http{} bloğuna eklenir.
- Rate limit zone'una dahil edilecek endpointler brute-force riski taşıyan kimlik doğrulama uç noktalarıdır; yüksek sıklıklı ve meşru olan (`/refresh`) listeye alınmaz.
- `certs.py` eşikleri hiçbir zaman sabit kodlanamaz; her zaman Redis INFO veya node config'den dinamik hesaplanır.
- `_CERT_WARN_DAYS` listeleri küçükten büyüğe sıralanır — ilk eşleşen en spesifik eşiği verir.
- Node servis keşfi `LoadState=not-found` mekanizmasına dayanır; healer listesine servis eklemek diğer node'ları etkilemez.
- Node'lar arası event/webhook trafiği mümkün olduğunca WireGuard mesh üzerinden taşınır (public internet bypass).

### Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `deploy/scale/V2.1/common/scripts/smart_collect.sh` | `|| continue` → bitmask `(( (rc & 3) != 0 )) && continue` (NVMe + HDD iki loop) |
| `deploy/scale/V2.1/nodeData/resources/scripts/smart_collect.sh` | Aynı bitmask düzeltmesi |
| `deploy/scale/V2.1/node1/resources/nginx/nginx.conf` | `limit_req_status 429;` + `limit_conn_status 429;` http{} bloğuna eklendi |
| `deploy/scale/V2.1/node1/resources/nginx/conf.d/teqlif.conf` | `auth_limit` regex'inden `refresh` çıkarıldı (teqlif.com + api.teqlif.com) |
| `deploy/scale/V2.1/teqlif-agent/modules/certs.py` | `_CERT_WARN_DAYS [7,30]`; `tracking.teqlif.com` eklendi; `teqlif-tracking`/`clickhouse-server` port map'e eklendi; Redis eşiği dinamik `%85` |
| `deploy/scale/V2.1/teqlif-agent/modules/healer.py` | `pgbouncer`, `nginx`, `teqlif-pg-receivewal`, `teqlif-tracking` servisleri eklendi |
| `deploy/scale/V2.1/node3/resources/livekit/livekit.yaml` | webhook URL → `http://10.10.0.1:8000/api/webhooks/livekit` |
| `deploy/scale/V2.1/node4/resources/livekit/livekit.yaml` | webhook URL → `http://10.10.0.1:8000/api/webhooks/livekit` |
| `deploy/scale/V2.1/documents/01_architecture.md` | §4.1 nginx 429 + auth_limit; §4.5 LiveKit WG webhook; §5.3 certs.py dinamik eşik; §12.1 healer servisleri |

---

## ADR §66 — Güvenlik: ClickHouse İnjection, MinIO IDOR, Redis Flood, scan_iter (2026-12-14, commit `789c5fcb`)

### Problem

Bağımsız güvenlik incelemesi beş bulgu tespit etti:

1. **ClickHouse Second-Order SQL Injection** (`sub_metrics_use_case.py`): `category` değeri `create_listing.py`'de doğrulanıyordu ancak `update_listing.py`'de doğrulama yoktu. `UPDATE` sonrası `category` f-string CH sorgusuna (`cats_str = "','".join(categories)`) eklenerek `search_events` tablosunda kategoriye göre arama yapıyordu. Kötü niyetli kullanıcı ilanına `'; DROP TABLE search_events; --` gibi bir kategori yazabilirdi.

2. **MinIO IDOR** (`update_listing.py`): `image_urls` ve `video_url` güncelleme sırasında sahiplik doğrulanmıyordu. Saldırgan başka bir kullanıcının medya URL'sini kendi ilanına ekleyebilir; `deactivate_expired_listings_task` veya `delete_expired_inactive_listings_task` bu URL üzerinden MinIO silme işlemi tetikleyebilirdi.

3. **Redis Cache Key Flood** (`routers/analytics.py`): `start_date`, `end_date`, `category` doğrulanmadan doğrudan cache key'e yazılıyordu. Geçersiz tarih → `strptime` çağrısından önce key üretiliyordu → HTTP 500 + keyspace kirliliği. Saldırgan rastgele key üretebilirdi.

4. **Blocking `r.keys()`** (`ai_proxy_client.py`): `r.keys("edge:metrics:*")` tüm Redis keyspace'ini tarar, bloklar. Node sayısı arttıkça gecikme büyür; büyük keyspace'de RTT spiki üretir.

5. **`create_listing.py` / `update_listing.py` doğrulama eksikliği**: `update_listing.py`'de `category` ve `price <= 0` kontrol yoktu.

### Karar

1. **ClickHouse Parameterized Query**: f-string `cats_str` kaldırıldı; `{cats:Array(String)}` placeholder + `parameters={"cats": list}` kullanıldı (clickhouse-connect native parameterized query). Öncesinde `VALID_CATEGORIES` ile defensive filter eklendi (`[c for c in categories if c in VALID_CATEGORIES]`).

2. **MinIO IDOR**: Upload endpoint'i (`routers/upload.py`) artık her medyayı `listings/{user_id}/{uuid}.ext` prefix'iyle kaydediyor. `UpdateListing` yeni eklenen URL'lerin bu prefix'e uyup uymadığını doğruluyor; uymayan URL `ForbiddenException(code="MEDIA_OWNERSHIP_VIOLATION")` fırlatıyor.

3. **Cache Key Flood**: Her analytics endpoint'inde (`video_roi`, `gallery_stats`, `video_perf`, `demand_radar`, `sub_insights`) tarih parse işlemi cache key oluşturulmadan önce yapılıyor; geçersiz tarih `BadRequestException(code="INVALID_DATE_RANGE")` döndürüyor. `category` whitelist'te yoksa boş string veya `None` olarak kullanılıyor.

4. **scan_iter**: `r.keys(...)` → `[k async for k in r.scan_iter(...)]` — non-blocking cursor tabanlı tarama.

5. **Validation**: `update_listing.py`'e `price <= 0` ve `category not in VALID_CATEGORIES` kontrolleri eklendi.

### Kural

- ClickHouse sorguları hiçbir zaman f-string veya string concatenation ile oluşturulmaz; `{param:Type}` + `parameters={}` kullanılır.
- Medya URL sahiplik doğrulaması: kullanıcının her yüklediği medya `listings/{user_id}/` prefix'ini taşır; `UPDATE` sırasında yeni URL'ler bu prefix'e göre doğrulanır.
- Redis cache key oluşturulmadan önce tüm kullanıcı girdileri validate edilir.
- `r.keys()` hiçbir zaman production kodunda kullanılmaz; `r.scan_iter()` tercih edilir.
- Domain validasyon kuralları (VALID_CATEGORIES, VALID_CONDITIONS) domain katmanında tanımlanır — bkz. ADR §67.

### Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `backend/app/use_cases/analytics/sub_metrics_use_case.py` | f-string CH sorgusu → parameterized `{cats:Array(String)}` + defensive category filter |
| `backend/app/use_cases/listings/commands/update_listing.py` | `price <= 0` + `category` validasyonu; `_owns_upload_url()` IDOR koruması |
| `backend/app/routers/analytics.py` | Tüm analytics endpoint'lerinde tarih parse cache key öncesine alındı; `BadRequestException` eklendi; category whitelist guard |
| `backend/app/routers/upload.py` | Upload key: `{uuid}.ext` → `listings/{user_id}/{uuid}.ext`; video: `listings/video/{uuid}.mp4` → `listings/video/{user_id}/{uuid}.mp4` |
| `backend/app/services/ml/ai_proxy_client.py` | `r.keys(...)` → `r.scan_iter(...)` |

---

## ADR §67 — Domain Constants Katmanı: VALID_CATEGORIES / VALID_CONDITIONS (2026-12-14, commit `d9760518`)

### Problem

`VALID_CATEGORIES` ve `VALID_CONDITIONS` üç farklı yerde tanımlıydı:

1. `app/use_cases/listings/commands/create_listing.py` — use case komut katmanı (orijinal tanım)
2. `app/schemas/stream.py` — schema katmanı (kendi `VALID_CATEGORIES` = listing kategorileri + "chat")
3. `app/routers/onboarding.py` — router katmanı (yerel `_VALID_CATEGORIES`)

Hem `app/routers/analytics.py` hem `app/use_cases/analytics/sub_metrics_use_case.py` bu sabitleri `create_listing.py`'den import ediyordu. Clean Architecture kuralına göre router ve analytics use case'lerin bir listing use case komutuna bağımlı olmaması gerekir; bu katmanlar arası bağımlılık bir ihlaldir.

### Karar

`app/constants/listing.py` oluşturuldu — domain sabitleri için özel bir modül:

```python
VALID_CATEGORIES: frozenset[str] = frozenset({
    "electronics", "vehicles", "real_estate", "fashion",
    "home", "sports", "books", "other",
})
VALID_CONDITIONS: frozenset[str] = frozenset({
    "new", "like_new", "used", "damaged", "refurbished",
})
```

- **`create_listing.py`**: inline set tanımları kaldırıldı, `constants.listing`'ten import edildi. `__all__` ile geçici uyumluluk korunmadı — doğrudan import adresi değiştirildi.
- **`update_listing.py`**: `create_listing`'ten → `constants.listing`'ten import.
- **`sub_metrics_use_case.py`**: aynı.
- **`analytics.py`**: aynı.
- **`onboarding.py`**: yerel `_VALID_CATEGORIES` kaldırıldı, `constants.listing`'ten import.
- **`schemas/stream.py`**: yerel `VALID_CATEGORIES` kaldırıldı; `VALID_STREAM_CATEGORIES: frozenset[str] = VALID_CATEGORIES | {"chat"}` olarak yeniden tanımlandı (stream'e özgü "chat" eklentisi korundu).

### Kural

- Domain sabitleri (enum benzeri değer kümeleri) `app/constants/` katmanında tanımlanır.
- Use case komutları, router'lar veya schema'lar kendi inline set'lerini tanımlamaz; `app/constants/`'tan import eder.
- `frozenset` kullanımı: sabitlerin yanlışlıkla mutasyona uğramasını önler, `in` operatörü O(1) garantilidir.
- Stream'e özgü genişletme (`| {"chat"}`) aynı katmanda yapılır; `VALID_STREAM_CATEGORIES = VALID_CATEGORIES | {"chat"}` şeklinde türetme kabul edilebilir.

### Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `backend/app/constants/listing.py` | Yeni — `VALID_CATEGORIES`, `VALID_CONDITIONS` frozenset |
| `backend/app/use_cases/listings/commands/create_listing.py` | Inline set → `constants.listing` import |
| `backend/app/use_cases/listings/commands/update_listing.py` | `create_listing` import → `constants.listing` import |
| `backend/app/use_cases/analytics/sub_metrics_use_case.py` | `create_listing` import → `constants.listing` import |
| `backend/app/routers/analytics.py` | `create_listing` import → `constants.listing` import |
| `backend/app/routers/onboarding.py` | Yerel `_VALID_CATEGORIES` kaldırıldı → `constants.listing` import |
| `backend/app/schemas/stream.py` | Yerel `VALID_CATEGORIES` → `VALID_STREAM_CATEGORIES = VALID_CATEGORIES | {"chat"}` |

---

## ADR §68 — Güvenlik: Reflected XSS, OTP Brute-Force, DM Spam (2026-12-14, commit `TBD`)

### Problem

Bağımsız güvenlik incelemesi auth ve mesajlaşma katmanında üç sertleştirme noktası belirledi:

1. **Reflected XSS — Telefon Doğrulama Onay Sayfası** (`auth.py` `_phone_verify_confirm_page`): `GET /api/auth/phone-verify/confirm?token=...&action=...` HTML yanıtında `action` ve `token` parametreleri `html.escape` uygulanmadan f-string ile `<form action="...?action={action}">` ve `<input value="{token}">` içine yazılıyordu. `action="><script>...</script>` ile XSS mümkündü.

2. **`/verify` OTP Deneme Kilidi Eksik** (`auth.py`): E-posta doğrulama koduna yönelik yanlış girişler sayılmıyordu — yalnızca IP bazlı 5/dk slowapi limiti vardı. `reset-password`'daki `reset_fail:{email}` mekanizması `/verify`'da yoktu. Ayrıca `stored_code != data.code` string karşılaştırması zamanlama saldırısına açıktı.

3. **`/messages/send` Kullanıcı Bazlı Rate Limit Eksik** (`messages.py`): `/upload` endpoint'inde `@limiter.limit("30/minute", key_func=get_user_id_or_ip)` vardı; `/send`'de yoktu — bir hesap sınırsız hızda DM spam atabiliyordu.

### Karar

1. **XSS Fix**: `_phone_verify_confirm_page` fonksiyonuna `action_safe = "yes" if action == "yes" else "no"` ve `token_safe = html.escape(token, quote=True)` eklendi. Template'de `{action}` → `{action_safe}`, `{token}` → `{token_safe}`.

2. **OTP Brute-Force**: `/verify` endpoint'ine `verify_fail:{email}` sayacı eklendi (aynı pattern: `redis.incr` → `expire` → `>= 5` olunca kodu sil). `stored_code != data.code` → `not hmac.compare_digest(stored_code, data.code)` (constant-time). Başarılı doğrulamada `fail_key` temizlendi.

3. **DM Spam**: `/messages/send`'e `@limiter.limit("30/minute", key_func=get_user_id_or_ip)` + `request: Request` parametresi eklendi.

### Kural

- HTML endpoint'lerine yansıyan tüm kullanıcı girdileri `html.escape(value, quote=True)` ile escape edilir.
- Kod karşılaştırmaları `hmac.compare_digest` kullanır — string `==` zamanlama saldırısına açıktır.
- OTP / doğrulama kodu endpointleri hesap bazlı (`{type}_fail:{email}`) başarısız girişim sayacı taşır; 5 hatada kod silinir.
- Kullanıcı tarafından tetiklenen tüm yazma endpointleri (`/send`, `/upload`, vb.) kullanıcı bazlı rate limit taşır.

### Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `backend/app/routers/auth.py` | `import hmac`, `import html as _html`; `_phone_verify_confirm_page`: `action_safe` + `token_safe`; `/verify`: `hmac.compare_digest` + `verify_fail:{email}` sayacı |
| `backend/app/routers/messages.py` | `/send`: `@limiter.limit("30/minute")` + `request: Request` |

---

## ADR §69 — Güvenlik: MinIO IDOR Tamamlama, Store Notification DoS, try_amount, CSP onclick (2026-12-14, commit `TBD`)

### Problem

Dört bulgu:

1. **MinIO IDOR — Video Prefix Eksikliği + create_listing kontrolsüz + files_to_delete sahiplik yok**: `_owns_upload_url` yalnızca `/uploads/listings/{user_id}/` kontrol ediyordu; `/uploads/listings/video/{user_id}/` kabul edilmiyordu → kendi videosunu güncelleyen kullanıcı 403 aldı. `create_listing.py`'de medya URL'lerine `owns_upload_url` kontrolü yoktu → saldırgan `create`'e başkasının URL'sini yazıp ardından `update` ile kaldırınca `files_to_delete` sahiplik kontrolü yapmadan `delete_object()` çağırıyordu. `_owns_upload_url` içinde `..` path traversal kontrolü yoktu.

2. **Store Notification DoS**: `POST /api/wallet/store-notifications/{platform}` unauthenticated, rate limit yok, `signedPayload` için `max_length` yok. Redis ARQ kuyruğuna yazma + nginx `client_max_body_size 60m` → OOM saldırısı.

3. **try_amount istemciden**: `verify_purchase_command.py`'de `try_amount if try_amount > 0` → istemci istediği değeri WORM muhasebe kaydına yazabiliyordu.

4. **hesabim-page.js inline onclick**: `onclick="unblockUser('${escHtml(u.username)}', ...)"` → CSP `unsafe-inline` gerektirir; JS string bağlamı ikinci XSS yüzeyi.

### Karar

1. **MinIO IDOR**: `app/utils/media.py` oluşturuldu — `owns_upload_url(url, user_id)` paylaşılan utility. `..` → False; hem `/uploads/listings/{user_id}/` hem `/uploads/listings/video/{user_id}/` kabul. `update_listing.py` ve `create_listing.py` buradan import eder. `files_to_delete` döngüsüne `owns_upload_url` koşulu eklendi (eski URL'ler de doğrulanıyor). Video silme satırına aynı koşul eklendi.

2. **Store Notification DoS**: `signedPayload: str = Field(..., max_length=65536)`; `@limiter.limit("60/minute", key_func=get_user_id_or_ip)`; JWS format ön kontrolü (`count(".") < 2` → sessiz 200 dön, kuyruğa yazma).

3. **try_amount**: `PurchaseVerifyRequest`'ten `try_amount` alanı kaldırıldı. `execute()` imzasından parametre kaldırıldı. Her zaman sunucu tarafı `_PRODUCT_TRY_PRICES.get(result.product_id, 0.0)` kullanılıyor.

4. **CSP onclick**: `onclick="unblockUser(...)"` → `data-username` + `data-user-id` attribute; `document.addEventListener('click', e => e.target.closest('.btn-unblock'))` event delegation.

### Bağımsız Tarama Sonuçları

| Kontrol | Sonuç |
|---------|-------|
| `handle_store_refund_command.py:218` f-string IN | ✅ Güvenli — `str(int_id)` iç DB değeri, kullanıcı girdisi yok |
| `recommendation_service.py:383` f-string SELECT | ✅ Güvenli — `{tablesample}` sabit, `{w}` sadece `:param` referansları |
| `streams.py:688` f-string `{cat_affinity_expr}` | ✅ Güvenli — yalnızca `:cat{i}` bind param placeholder'ları içeriyor |
| Tüm subprocess (`create_subprocess_exec`) | ✅ Güvenli — argüman listeli, shell=True yok, kullanıcı girdisi arg'e girmiyor |
| Pickle (`quality_service.py`, `churn_ml_service.py`) | ✅ Güvenli — sunucu tarafı ML model dosyaları, kullanıcı girdisi yok |
| `webhooks.py` aiohttp + `stream.livekit_url` | ✅ Güvenli — URL sunucu tarafından set ediliyor, kullanıcı girdisi değil |
| Open redirect | ✅ Yok |
| Template injection | ✅ Güvenli — `.format()` çağrıları sabit veya çeviri string'leri ile |

### Kural

- Medya URL sahiplik doğrulaması `app/utils/media.py::owns_upload_url` aracılığıyla yapılır; inline `startswith` yasaklanır.
- `owns_upload_url` her yeni medya prefix eklendiğinde güncellenir.
- Store notification endpoint'leri (Apple/Google S2S webhook): her zaman `max_length` + rate limit + format ön kontrolü içerir.
- İstemciden gelen finansal parametreler (`try_amount`, `price` vb.) sunucu tarafındaki yetkili tabloyla her zaman doğrulanır veya tamamen görmezden gelinir.
- Event listener'lar HTML attribute inline'da değil JS'de tanımlanır (CSP uyumluluk).

### Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `backend/app/utils/media.py` | Yeni — `owns_upload_url` paylaşılan utility, `..` + video prefix |
| `backend/app/use_cases/listings/commands/update_listing.py` | `_owns_upload_url` kaldırıldı → `media.owns_upload_url`; `files_to_delete` ve video silme sahiplik koşulu |
| `backend/app/use_cases/listings/commands/create_listing.py` | `owns_upload_url` IDOR koruması eklendi (image_urls, image_url, video_url) |
| `backend/app/routers/wallet.py` | `signedPayload` max_length; `@limiter.limit("60/minute")`; JWS format kontrolü; `try_amount` kaldırıldı |
| `backend/app/use_cases/wallet/commands/verify_purchase_command.py` | `try_amount` parametresi kaldırıldı; her zaman `_PRODUCT_TRY_PRICES` |
| `frontend/static/js/hesabim-page.js` | `onclick` → `data-username`/`data-user-id` + event delegation |

## ADR §70 — Subscription Tool Access Control: ToolAccessPolicy (2026-12-14, commit `TBD`)

### Problem

Araç erişim mantığı (hangi araç hangi tier'ı gerektirir) üç farklı yerde tutuluyordu:

1. `subscription_tools_screen.dart` → `_ToolCard.requiredTier` (hardcoded `UserTier.tier1` / `UserTier.tier3`)
2. Her araç ekranının `build()` metodu → `UserTier.isTier3OrAbove(...)` / `UserTier.hasSubscription(...)` doğrudan çağrısı
3. Backend router'ları → `require_premium()` / `has_subscription()` guard'ları

Bu duplication şu riskleri yaratıyordu:
- Bir araç tier'ı değiştiğinde 3 noktada güncelleme gerekiyor
- `CompetitorRadarScreen` backend'de `require_premium` (tier3+) iken Flutter'da `hasSubscription` (tier1+) kullanıyordu → guard uyumsuzluğu
- View katmanı doğrudan `UserTier` business logic'ini çağırıyordu → MVVM ihlali

### Karar

`mobile/lib/core/tool_access_policy.dart` oluşturuldu — Flutter tarafında araç→tier mapping için **tek kaynak**.

```dart
abstract class ToolAccessPolicy {
  static const subInsights        = 'subInsights';    // tier1+
  static const listingAnalytics   = 'listingAnalytics'; // tier1+
  static const conversionBreakdown = 'conversionBreakdown'; // tier3+
  // ... 10 araç

  static bool canAccess(String toolKey, String userType) =>
      UserTier.tierLevel(userType) >= UserTier.tierLevel(requiredTierFor(toolKey));
}
```

**Neden ViewModel'e değil Core'a?**  
ViewModels `AutoDisposeNotifier` (family değil) — `userType` almıyorlar. Family'ye dönüştürmek tüm provider'ları etkileyecek kırıcı bir refactor. `ToolAccessPolicy`, `core/` katmanında domain nesnesi olarak yaşar; View policy nesnesini sorgular (business logic değil policy query). Bu MVVM'de kabul edilebilir.

**Bir sonraki adım (ayrı ADR):** Etkilenen ViewModels'i family provider'a dönüştürüp `state.canAccess` expose etmek.

### Kural

- Yeni araç eklendiğinde `ToolAccessPolicy._policy` tablosunu ve ilgili backend route guard'ını birlikte güncelle.
- Screen'ler `UserTier.isTier3OrAbove` / `UserTier.hasSubscription` yerine `ToolAccessPolicy.canAccess(toolKey, userType)` kullanır.
- `ToolCard.requiredTier` = `ToolAccessPolicy.requiredTierFor(toolKey)` — hardcoded tier string yasak.
- `CompetitorRadarScreen` hatası düzeltildi: `hasSubscription` → `canAccess(competitorRadar, ...)` = tier3+.

### Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `mobile/lib/core/tool_access_policy.dart` | Yeni — 10 araç için tier policy tablosu + `canAccess` / `requiredTierFor` API |
| `mobile/lib/screens/subscription_tools_screen.dart` | `requiredTier:` hardcoded → `ToolAccessPolicy.requiredTierFor(key)` |
| `mobile/lib/screens/sub_insights_screen.dart` | `hasSubscription` → `canAccess(subInsights, ...)` |
| `mobile/lib/screens/listing_analytics_screen.dart` | `hasSubscription` → `canAccess(listingAnalytics, ...)` (3 yer) |
| `mobile/lib/screens/market_intelligence_screen.dart` | `isTier3OrAbove` → `canAccess(marketIntelligence, ...)` (3 yer) |
| `mobile/lib/screens/demand_trends_screen.dart` | `_hasSubscription` getter kaldırıldı → `canAccess(demandTrends, ...)` |
| `mobile/lib/screens/competitor_radar_screen.dart` | `hasSubscription` (hatalı) → `canAccess(competitorRadar, ...)` = tier3+ **bug fix** |
| `mobile/lib/screens/sub_stream_analytics_screen.dart` | `isTier3OrAbove` → `canAccess(bestStreamTime/conversionBreakdown, ...)` (2 yer) |
| `mobile/lib/screens/retargeting_screen.dart` | `isTier3OrAbove` → `canAccess(retargeting, ...)` |
| `mobile/lib/screens/live_stream_history_screen.dart` | `isTier3OrAbove` → `canAccess(streamAnalytics, ...)` |
| `mobile/lib/screens/my_recordings_screen.dart` | `isTier3OrAbove` → `canAccess(myRecordings, ...)` |


---

## §71 — Canlı Yayın Arka Plan Yönetimi: Kamera/Ses Dondurma Düzeltmesi + Otomatik Yayın Kapatma

**Tarih:** 2026-12-14  
**Durum:** Uygulandı

### Problem

Yayıncı yayın sırasında uygulamayı arka plana aldığında (GSM araması, uygulama değiştirme):

1. **Kamera donması (iOS):** `handleBackground()` kamerayı kapatıp `cameraEnabled = false` setliyordu. `recheckPermissionsAfterResume()` guard'ı `wasBackgrounded && cameraEnabled && ...` şeklindeydi; ön plana dönünce `cameraEnabled` zaten `false` olduğundan restart cycle'ı hiç çalışmıyordu → kamera açık görünüyordu ama görüntü gitmiyor.

2. **Ses donması (iOS):** iOS audio session, uygulama arka plana geçince interrupt eder. Ses track'i LiveKit seviyesinde `enabled = true` kalır ama OS tarafı dondurulur. `setMicrophoneEnabled` toggle'ı olmadan ses kaynağı hiç kurtarılmıyordu.

3. **Ölü yayın (auto-close gecikmesi):** iOS, WebRTC bağlantısını arka planda dakikalarca ayakta tutar. `participant_left` webhook gecikiyor → mevcut 120 sn grace period bu gecikmeden sonra başlıyor → host telefona bakıp dönmeden yayın sonlanmıyor.

### Karar

#### Flutter ViewModel (`host_stream_view_model.dart`)

- `_cameraWasEnabledBeforeBackground` alanı eklendi — arka plandan önce kameranın durumunu saklar.
- `handleBackground()`: kamera kapatılmadan önce `_cameraWasEnabledBeforeBackground = cameraEnabled` saklanır; `_stream.reportHostBackground(streamId)` fire-and-forget çağrısı yapılır.
- `recheckPermissionsAfterResume()`: `cameraEnabled` yerine `_cameraWasEnabledBeforeBackground` guard'ı; `cameraEnabled = true` restore; `restartCameraTrack()` çağrısı; `restartMicTrack()` yeni çağrısı; `_stream.reportHostForeground(streamId)` çağrısı.
- `restartMicTrack()` yeni metod: `setMicrophoneEnabled(false)` → 300 ms → `setMicrophoneEnabled(true, AudioCaptureOptions(...))` ile iOS audio session freeze çözülür.

#### Flutter `StreamService`

- `reportHostBackground(int streamId)`: fire-and-forget, hata sessizce yutulur.
- `reportHostForeground(int streamId)`: fire-and-forget, hata sessizce yutulur.

#### Backend `routers/streams.py`

- `POST /{stream_id}/host-background`: yayın ≥ 2 dk canlıysa `live:host_bg_at:{stream_id}` Redis anahtarı yazar; `auto_close_if_host_still_bg_task`'ı 120 sn defer ile ARQ kuyruğuna ekler. Yeni yayınlarda (< 2 dk) görev zamanlanmaz.
- `POST /{stream_id}/host-foreground`: `live:host_bg_at:{stream_id}` anahtarını siler → çalışan ARQ task kapatmayı atlar.

#### Backend `worker.py`

- `auto_close_if_host_still_bg_task(stream_id, bg_started_at)`: Redis anahtarı yoksa iptal eder; timestamp farkı > 5 sn ise farklı oturum olarak iptal eder; hâlâ canlıysa `force_close_stream` ile kapatır. `functions` listesine kayıt edildi.

### Neden iki ayrı mekanizma?

Mevcut `auto_close_stream_if_host_absent_task` **LiveKit disconnect** sinyaline dayanır (gecikmeli). Yeni `auto_close_if_host_still_bg_task` **mobil uygulama lifecycle** sinyaline dayanır (anında). İkisi bağımsız — birinin gecikmesi diğerini etkilemez. Her ikisi de Redis tabanlı iptal mekanizmasına sahiptir.

### Kural

- Yeni track donma senaryolarında (iOS version değişiklikleri vb.) `restartMicTrack` / `restartCameraTrack` pattern'ini izle: disable → 300 ms → enable cycle.
- `reportHostBackground` yalnızca `_token != null` olduğunda (yayın başlatılmış) çağrılır.
- Otomatik kapatma yalnızca `stream_age >= 120 sn` için tetiklenir — test/demo yayınlarını korur.

### Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `mobile/lib/screens/live/viewmodels/host_stream_view_model.dart` | `_cameraWasEnabledBeforeBackground` alanı; `handleBackground()` güncellendi; `recheckPermissionsAfterResume()` guard düzeltildi; `restartMicTrack()` eklendi |
| `mobile/lib/services/stream_service.dart` | `reportHostBackground()` ve `reportHostForeground()` eklendi |
| `backend/app/routers/streams.py` | `host-background` ve `host-foreground` endpoint'leri eklendi |
| `backend/app/worker.py` | `auto_close_if_host_still_bg_task` eklendi ve `functions` listesine kayıt edildi |

## ADR §72 — Session Persistence: Endüstriyel Token TTL ve Proaktif Refresh

**Tarih:** 2026-12-15  
**Durum:** Uygulandı

### Problem

Kullanıcılar her yeni build kurulumunda ya da uzun süre uygulamayı açmadıktan sonra yeniden giriş yapmak zorunda kalıyordu. Üç ayrı katmanda eksiklik vardı:

1. **Access token süresi kısa (30 dk):** Kullanıcı uygulamayı 30+ dakika arka planda bırakıp döndüğünde ilk API isteği 401 → reactive refresh → retry zinciri oluşuyordu. Görünmez gecikme ve nadir ağ hatalarında kullanıcı logout oluyordu.
2. **Refresh token süresi kısa (30 gün):** 30 günden fazla uygulamayı açmayan kullanıcı logout oluyordu. Endüstri standardı 60-90 gün.
3. **Proaktif refresh yok:** App resume'da token kontrolü yapılmıyordu; sadece reactive (401 gelince) refresh vardı.

### Karar

**Backend token TTL'leri güncellendi:**
- Access token: 30 dk → **60 dk** (Instagram/Spotify standardı)
- Refresh token: 30 gün → **60 gün** (mevcut aktif kullanıcıların büyük çoğunluğunu kapsar)

**Mobile proaktif refresh eklendi:**
- `StorageService.isTokenExpiringSoon(token, {thresholdMinutes: 5})`: Token 5 dk içinde dolacaksa `true` döner.
- `main_screen.dart` → `didChangeAppLifecycleState(resumed)`: Her ön plana dönüşte `_maybeProactiveTokenRefresh()` çağrılır. Token 5 dk içinde dolacaksa arka planda `tryRefresh()` tetiklenir (fire-and-forget, UI bloke olmaz).

### Neden Bu Değerler?

| Parametre | Eski | Yeni | Endüstri Standardı |
|-----------|------|------|---------------------|
| Access token | 30 dk | 60 dk | 1-2 saat |
| Refresh token | 30 gün | 60 gün | 60-90 gün |
| Proaktif eşik | — | 5 dk | 5-10 dk |

60 dk access: Güvenlik (kısa ömür) ile UX (gereksiz network round-trip önleme) dengesi. 60 gün refresh: Türkiye'deki ortalama uygulama açma sıklığı (~2-3 haftada bir pasif kullanıcılar dahil) gözetildi; 90 gün güvenlik riski daha yüksek.

### Mimari Notlar

- Mevcut oturumlar etkilenmez; yeni login'lerde uzun TTL verilir.
- Refresh rotation zaten aktif: her refresh'te yeni çift üretilir, eski token Redis'ten silinir.
- `security/tokens.py` → `TokenManager` production'da kullanılmıyor (`utils/auth.py` asıl yol); TTL sabitleri orada güncellenmedi.

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `backend/app/config.py` | `access_token_expire_minutes: 30 → 60` |
| `backend/app/utils/auth.py` | `REFRESH_TOKEN_TTL: 30 gün → 60 gün` |
| `mobile/lib/services/storage_service.dart` | `isTokenExpiringSoon()` eklendi |
| `mobile/lib/screens/main_screen.dart` | `_maybeProactiveTokenRefresh()` eklendi, resume'da çağrılıyor |

## ADR §73 — İlan Analizleri: Tekrarlayan Zaman Kontrolünü Kaldır

**Tarih:** 2026-12-15  
**Durum:** Uygulandı

### Problem

"İlan Analizleri" ekranında iki ayrı zaman aralığı kontrolü vardı:

1. `TeqFilterBar` → `dateFrom`/`dateTo` tarih aralığı seçici (listing analitik verileri için)
2. `_FeedStatsCard` → 7G / 30G / 90G `SegmentedButton` (feed performans verileri için)

Bu durum üç sorun yaratıyordu:
- **DRY ihlali:** Kullanıcı aynı ekranda iki farklı zaman kontrolüyle muhatap oluyordu.
- **Layout bozukluğu:** `SegmentedButton` + başlık tek bir `Row`'da dar ekranlarda overflow yaratıyordu.
- **Tutarsız UX:** Tarih filtresi değiştiğinde listing verileri güncelleniyor ama feed stats değişmiyordu; kullanıcı için karmaşık bir bağımlılık modeli.

### Karar

**7G / 30G / 90G butonları kaldırıldı.** `_FeedStatsCard`, `listingAnalyticsProvider`'ın filtresi ile senkronize edildi:

- `feedStatsProvider` → `FutureProvider.family<..., int>` → **`FutureProvider.autoDispose`**
- Provider içinde `ref.watch(listingAnalyticsProvider).filter` izleniyor; `dateFrom`/`dateTo` varsa API'ye gönderiliyor, yoksa backend 30 günlük varsayılan kullanıyor.
- `_FeedStatsCard` → `ConsumerStatefulWidget` → **`ConsumerWidget`** (kendi state'i kalmadı).

Backend `GET /analytics/my-feed-stats`:
- `days: int` → opsiyonel, default 30, sadece tarih yoksa kullanılır.
- `start_date: date | None` ve `end_date: date | None` eklendi.
- ClickHouse sorgusu: tarih varsa `timestamp >= start_date AND timestamp < end_date + 1 gün`, yoksa `timestamp >= now() - INTERVAL 30 DAY`.

### Sonuç

Kullanıcı filterbar'da tarih seçtiğinde hem listing analitikleri hem de feed performans kartı aynı aralıkla güncellenir. Tarih seçilmezse feed stats son 30 günü gösterir (endüstri standardı varsayılan).

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `backend/app/routers/analytics.py` | `my_feed_stats` endpoint'e `start_date`/`end_date` parametresi |
| `mobile/lib/services/analytics_service.dart` | `getFeedStats(days)` → `getFeedStats(startDate, endDate)` |
| `mobile/lib/screens/viewmodels/listing_analytics_view_model.dart` | `feedStatsProvider` family → autoDispose, filter bağlantısı |
| `mobile/lib/screens/listing_analytics_screen.dart` | `_FeedStatsCard` SegmentedButton kaldırıldı; StatefulWidget → Widget |

---

## §74 — Android minSdk 21 → 24 + firebase_core 5.x KGP Fix

**Commit:** 2d91d0a3  
**Tarih:** Aralık 2026

### Bağlam

`flutter build apk --release` çıktısında 6 adet KGP (Kotlin Gradle Plugin) uyarısı bulunuyordu. Bu uyarılar Flutter'ın gelecek sürümlerinde build hatasına dönüşecek. `firebase_core 5.x` ve `firebase_messaging 17.x`, "Built-in Kotlin" migrasyonunu içeren versiyonlardır — ancak minSdk ≥ 24 (Android 7.0) gerektirir.

### Karar

- `firebase_core ^4.5.0 → ^5.0.0` (5.3.0 çözümlendi)
- `firebase_messaging ^16.1.2 → ^17.0.0` (17.2.0 çözümlendi)
- `android/app/build.gradle.kts`: `minSdk = flutter.minSdkVersion` → `minSdk = 24`
- `pubspec.yaml`: `flutter_launcher_icons.min_sdk_android: 21 → 24`

**Trade-off:** Android 5.0–6.x (API 21–23) desteği kaldırıldı. Türkiye Android marketinde bu segment ~%0.5-1'in altında ve projede sıfıra yakın aktif kullanıcı.

**Kalan KGP uyarıları (düzeltilemiyor):**

| Paket | Neden |
|-------|-------|
| `video_compress` | KGP-fix'li sürüm yok |
| `flutter_webrtc` | KGP-fix'li sürüm livekit_client ile incompatible |
| `flutter_callkit_incoming` | KGP-fix'li sürüm yok |
| `flutter_image_compress_common` | KGP-fix'li sürüm yok |
| `sentry_flutter 10.x` | minSdk 26 + iOS CocoaPods→SPM migration gerektirir; maliyet çok yüksek |

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `mobile/pubspec.yaml` | firebase_core + firebase_messaging constraint bump; min_sdk_android 21→24 |
| `mobile/pubspec.lock` | Bağımlılık güncellemesi |
| `mobile/android/app/build.gradle.kts` | `minSdk = 24` |


---

## §75 — Redis `user:status:{uid}` Cache + Follower WS Push + UserStatusRepository (2026-12-15)

### Bağlam

Avatar bileşenleri `is_live` ve `has_story` durumunu HTTP endpoint'ten alıyordu. Yayın başlama/bitişi veya hikaye değişikliğinde tüm sayfanın yeniden yüklenmesi gerekiyordu.

### Karar

**Backend:**
- `user:status:{uid}` → `{is_live, has_story, active_stream_id}` JSON, TTL=300s, Redis
- `_write_status(uid, patch)` → **atomik Lua scripti** ile GET+MERGE+SET (eş zamanlı yazmalarda alan kaybı yok)
- `_push_full_snapshot(uid, fallback)` → `_write_status` sonrası tam Redis snapshot'ı okuyup takipçilere push eder (partial payload clobber önlenir)
- Trigger noktaları: `on_stream_started`, `on_stream_ended`, `on_story_ready`, `on_story_removed`
- `story_service.py`: fotoğraf hikayeleri, `cleanup_expired_stories`, `delete_story` → `on_story_ready`/`on_story_removed` hook'ları eklendi
- Push: `_push_to_followers` — **O(1) Redis**: local `subscriber_count` check (I/O yok) → MGET batch (tek round trip) → pipeline XADD (tek round trip)
- `set_cached_status_bulk(statuses)`: public API; `listing_utils.py` cache-miss yazımları için tek pipeline write (private `_write_status` import kaldırıldı)

**Mobile:**
- `UserStatusRepository`: singleton, `Map<int, UserStatus>` in-memory store
  - `seed()`: HTTP verisiyle başlangıç değeri atar (guard kaldırıldı — her zaman günceller)
  - `applyWsUpdate()`: WS push gelince günceller; `is_live=false` → `activeStreamId=null` (dead-value fix)
  - `clear()`: logout'ta temizler
- `userStatusProvider`: `StreamProvider.autoDispose.family<UserStatus, int>` — bellek sızıntısı giderildi
- `TeqAvatar`: `userId` verildiğinde repository'yi izler; WS push → rebuild → glow animasyonu `ref.listen` ile tetiklenir (build() side-effect yok); `build()` doğrudan `ref.watch(...).valueOrNull` kullanır — `_effectiveIsLive`/`_effectiveHasStory` getter'lar kaldırıldı (single-source)

**TTL clobber çözümü:** 300s TTL dolmuşsa Lua'nın `{is_live:false, has_story:false}` varsayılanı yanlış push üretir (ör. 10dk canlı yayındayken hikaye atılınca `is_live:false` gider). `_write_status` önce `redis.exists` denetler; miss ise `_fetch_status_from_db` ile `LiveStream.is_live` + `Story.status=ready` sorgusundan gerçek tabanı çeker ve `NX=True` ile önbelleğe alır; sonra Lua patch'i güvenle uygular.

**`clear()` çağrı noktaları:** `profile_screen.dart` logout butonu + `main_view_model.dart` `_authFailedSub` → her iki logout yolu için repository temizlenir.

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `backend/app/services/user_status_cache.py` | Lua atomik write, `_push_full_snapshot`, `on_story_removed` |
| `backend/app/services/story_service.py` | Photo story hook, cleanup RETURNING user_id, delete hook |
| `backend/app/constants/ws_types.py` | `USER_STATUS_CHANGED`, `BADGE_REFRESH` sabitleri |
| `mobile/lib/repositories/user_status_repository.dart` | seed guard kaldırma, dead-value fix, clear() |
| `mobile/lib/providers/user_status_provider.dart` | autoDispose.family |
| `mobile/lib/ui_library/components/avatars/teq_avatar.dart` | ref.listen glow yönetimi, _effectiveStreamId kaldırıldı |

---

## §76 — AppEventBus + AppEventPublisher: Polling Timer'lardan Event-Driven Mimariye (2026-12-15)

### Bağlam

Rozet sayısı 30s Timer, canlı yayın listesi 30s Timer ile yenileniyordu. Farklı ekranlar aynı WS stream'ini ayrı ayrı subscribe ediyordu. Bu yaklaşım gereksiz ağ isteği, duplicate kod ve ölçeklenemez bağımlılık grafiği yaratıyordu.

### Karar

**Backend — `AppEventPublisher`:**
- `push_badge_refresh(user_id)` → `notif:{user_id}` kanalına `{type: badge_refresh}` push
- `push_to_notif_channel(user_id, payload)` → genel facade; `notification_service.py`'da her bildirim sonrası çağrılır
- Tüm hardcoded `{"type": "badge_refresh"}` push'ları facade ile değiştirildi

**Mobile — `AppEventBus`:**
- `AppEventBus.init(ws, notifWs)`: her iki WS bağlantısını tek typed event akışında birleştirir
- `on<T extends AppEvent>()`: `stream.where((e) => e is T).cast<T>()` ile tip güvenli subscribe

**Sealed event hierarchy:**
| Event | Kaynak | Tüketici |
|-------|--------|----------|
| `UserStatusChangedEvent` | notifWs `user_status_changed` | live/story providers, search VM |
| `BadgeRefreshEvent` | notifWs `badge_refresh` | main VM |
| `NotifWsReceivedEvent` | notifWs (tüm tipler) | home VM, notif tab VM, in-app banner |
| `StreamStartedNotifEvent` | notifWs `notification/stream_started` | live list VM |
| `StreamEndedWsEvent` | ws `stream_ended` | live list VM |
| `StreamThumbnailUpdatedEvent` | ws `stream_thumbnail_updated` | live list VM |
| `ListingCacheInvalidatedEvent` | ws `cache_invalidate` | main VM, home VM |
| `CallWsEvent` | ws `call_*`, `incoming_*`, `connected` | incoming call overlay |
| `DmWsEvent` | ws `message`, `connected`, `typing`, vb. | messages screen, conversations VM |

**Kaldırılan Timer'lar:**
- `main_view_model.dart`: `Timer? _badgeTimer` (30s polling)
- `search_view_model.dart`: `Timer? _streamsTimer` (30s polling)

**Tam migration tamamlandı (tüm dosyalar):** `home_view_model`, `live_list_view_model`, `in_app_notif_banner`, `incoming_call_overlay`, `messages_view_model` (3 VM), `messages_screen`.

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `backend/app/services/app_event_publisher.py` | Yeni — badge_refresh + notif push facade |
| `mobile/lib/core/app_event_bus.dart` | Yeni — sealed events + AppEventBus + provider |
| `mobile/lib/screens/viewmodels/main_view_model.dart` | Timer kaldırma, AppEventBus subscribe |
| `mobile/lib/screens/viewmodels/search_view_model.dart` | Timer kaldırma, debounce+SWR |
| `mobile/lib/screens/viewmodels/home_view_model.dart` | NotifWsReceivedEvent migration |
| `mobile/lib/screens/live/viewmodels/live_list_view_model.dart` | StreamEndedWsEvent + StreamThumbnailUpdatedEvent + StreamStartedNotifEvent |
| `mobile/lib/widgets/in_app_notif_banner.dart` | NotifWsReceivedEvent migration |
| `mobile/lib/widgets/incoming_call_overlay.dart` | CallWsEvent migration |
| `mobile/lib/screens/viewmodels/messages_view_model.dart` | DmWsEvent + NotifWsReceivedEvent migration |
| `mobile/lib/screens/messages_screen.dart` | DmWsEvent migration |
| `mobile/lib/providers/live_stream_provider.dart` | UserStatusChangedEvent migration |
| `mobile/lib/providers/story_provider.dart` | UserStatusChangedEvent migration |

---

## 70. Merkezi CrowdSec LAPI — nodeMonitor Tabanlı Cluster Güvenlik Mimarisi

> **Durum:** Tasarım onaylandı — uygulama bekliyor

### Bağlam

**Mevcut sorun — cluster geneli:**  
teqlif cluster'ında birden fazla internet-yüzlü node var ve her biri bağımsız CrowdSec instance barındırıyor (ya da hiç barındırmıyor). Bu mimari şu sorunlara yol açıyor:

1. **Yalıtılmış kararlar** — node3'te tespit edilen TURN scanner, node1'de HTTP saldırısı yapıyorsa orada bloklanmıyor; tersine de geçerli
2. **Cloudflare entegrasyonu eksik** — node1'de `crowdsec-cf-sync.service` var; merkezi LAPI olmadan diğer node'lardan gelen banlar Cloudflare'e ulaşmıyor
3. **Görünürlük yok** — tüm cluster'ın güvenlik durumunu tek bir yerden izlemek mümkün değil
4. **Yatay büyüme zorluğu** — yeni node eklendiğinde tam bir kurulum gerekiyor

**Tespit edilen spesifik olay:**  
Dış IP `66.132.224.90` node3'teki TURN portunu (5349) eski TLS versiyonlarıyla (`[302 301]`, `[301]`, `[]`) taramaya başladı. CrowdSec bu logları okuyamadığı için (LiveKit JSON parser yok) blok üretemedi. Üstelik bu IP node1/node6'da da saldırı yapıyor olabilirdi ve yine de diğer node'lara yayılmazdı.

**Neden nodeMonitor?**
- WireGuard üzerinden tüm cluster'a erişimi var (10.10.0.99)
- CrowdSec kurulu ama **inactive** — boş sayfa, reconfigure ihtiyacı yok
- **İnternet erişimi var** (IPv4: 94.16.105.135 + IPv6 — `api.crowdsec.net` test edildi, bağlantı başarılı)
- Prometheus/Grafana barındırıyor — güvenlik metriklerini de buradan izlemek mantıklı
- Dedicated infrastructure node: API trafiği taşımıyor, LAPI yükü minimal

---

### Hedef Mimari

```
                                        ┌──────────────┐
                                        │  CAPI        │
                                        │ crowdsec.net │
                                        └──────┬───────┘
                                               │ (IPv4/IPv6)
                    ┌──────────────────────────▼──────────────────┐
                    │             nodeMonitor  (Central LAPI)      │
                    │          (10.10.0.99 / 94.16.105.135)        │
                    │                                              │
                    │  ┌──────────────────────────────────────┐   │
                    │  │  CrowdSec Central LAPI               │   │
                    │  │  Dinleme: 10.10.0.99:8080            │   │
                    │  │  (WireGuard subnet only)             │   │
                    │  └──────────────────────────────────────┘   │
                    │  Prometheus + Grafana (mevcut)               │
                    └──────────────────┬───────────────────────────┘
                                       │ WireGuard 10.10.0.0/24
         ┌─────────────────────────────┼───────────────────────────────┐
         │                             │                               │
┌────────▼──────────┐       ┌──────────▼──────┐             ┌─────────▼──────┐
│      node1         │       │  node3 / node4   │             │     node6      │
│  (10.10.0.1)      │       │  (10.10.0.3/4)  │             │  (10.10.0.6)  │
│                   │       │                  │             │                │
│ CS Agent          │       │  CS Agent        │             │  CS Agent      │
│  nginx parser     │       │   + LiveKit      │             │   ai-proxy     │
│  fastapi parser   │       │     TURN parser  │             │   parser (tbd) │
│ CS Bouncer        │       │  CS Bouncer      │             │  CS Bouncer    │
│  (nftables)       │       │   (nftables)     │             │   (nftables)   │
│ crowdsec-cf-sync  │       │                  │             │                │
│  → Cloudflare ◄───┼───────┼── ban yayılır ──┼─────────────┘                │
└───────────────────┘       └──────────────────┘
      ↑ sinyal                    ↑ sinyal
      └────────── kararlar anında tüm node'lara + Cloudflare'e ──────────────┘
```

**Kritik çarpan etkisi — `crowdsec-cf-sync`:**  
node1'deki `crowdsec-cf-sync.service` ban kararlarını Cloudflare WAF'a yazar. Merkezi LAPI ile **herhangi bir node'dan** gelen ban → node1'deki bouncer → Cloudflare blok. TURN scanner'ı HTTP katmanında da bloklanır.

---

### Node Rolleri

| Node | İnternet Yüzü | CS Rolü | Parser İhtiyacı |
|------|--------------|---------|----------------|
| **node1** | ✅ Cloudflare + direkt | Agent + Bouncer + cf-sync | nginx, FastAPI |
| **node2** | ❌ internal | Opsiyonel agent | - |
| **node3** | ✅ TURN direkt | Agent + Bouncer | **livekit-turn** (yeni) |
| **node4** | ✅ TURN direkt | Agent + Bouncer | **livekit-turn** (yeni) |
| **node5** | ✅ staging | Agent + Bouncer | nginx, FastAPI |
| **node6** | ✅ ai-proxy | Agent + Bouncer | tbd |
| **nodeData** | ❌ internal | Opsiyonel agent | - |
| **nodeMonitor** | ❌ internal (internet var) | **Central LAPI** | - |
| **node101** | ❌ internal | Opsiyonel agent | - |

---

### Bileşenler

#### A) nodeMonitor — Central LAPI

| Bileşen | Detay |
|---------|-------|
| Dinleme adresi | `10.10.0.99:8080` (WireGuard IP) |
| Dış erişim | `94.16.105.135` (IPv4) + IPv6 — internet var |
| Erişim kısıtlaması | nftables: 8080 sadece `10.10.0.0/24` subnet'ten; internet'ten engelli |
| CAPI bağlantısı | nodeMonitor üzerinden — IPv4/IPv6 test edildi, bağlantı başarılı |
| Hub update | `cscli hub upgrade` — tüm paketler `🏠 local` durumda, güncelleme gerekli |

#### B) İnternet-Yüzlü Node'lar — Agent + Bouncer

| Bileşen | Mevcut | Hedef |
|---------|--------|-------|
| CrowdSec LAPI | `127.0.0.1:8080` (lokal) | ~~kaldırılır~~ — merkezi LAPI |
| CS Agent | `localhost` LAPI'ya bağlı | `10.10.0.99:8080` LAPI'ya bağlı |
| CS Bouncer | `localhost` LAPI'dan karar çeker | `10.10.0.99:8080` LAPI'dan karar çeker |
| LiveKit parser | ❌ yok (node3/4) | ✅ `parsers/s01-parse/livekit-turn-logs.yaml` |
| LiveKit scenario | ❌ yok (node3/4) | ✅ `scenarios/livekit-turn-scan.yaml` |
| Acquisition | SSH + nginx logları | + LiveKit journald (node3/4) |

#### C) LiveKit TURN Parser — `livekit-turn-logs.yaml`

LiveKit pion/turn, hataları JSON formatında journald'a yazar:
```json
{"level":"error","logger":"livekit.pion.turn","msg":"Failed to close conn: ...write tcp 51.75.74.124:5349->66.132.224.90:36758: write: connection reset by peer"}
```

Parser, `type: livekit-turn` etiketli journald akışında `->IP:PORT:` formatındaki mesajlardan kaynak IP'yi çıkarır.  
**Not:** Sadece `Failed to close conn` loglarında IP var — `TLS handshake failed` loglarında IP yer almıyor.

#### D) LiveKit TURN Scenario — `livekit-turn-scan.yaml`

| Parametre | Değer | Gerekçe |
|-----------|-------|---------|
| type | `leaky` | Zaman bazlı burst tespiti |
| capacity | `5` | 5 başarısız bağlantı eşiği |
| leakspeed | `60s` | Her 60 saniyede 1 token sızdırır |
| blackhole | `10m` | Eşiği tekrar geçene kadar bekleme |
| labels.remediation | `true` | Bouncer bu olayı blokla |

---

### Repo Yapısı

```
deploy/crowdsec/
  nodemonitor/
    install-lapi.sh          # nodeMonitor'de bir kez çalıştırılır
  livekit/
    acquis.d/
      livekit-turn.yaml      # journald kaynak tanımı (teqlif-livekit.service)
    parsers/
      s01-parse/
        livekit-turn-logs.yaml
    scenarios/
      livekit-turn-scan.yaml
    install-agent.sh         # Her LiveKit node'da (node3, node4, gelecek nodeX)
  common/
    install-agent.sh         # node1, node5, node6 gibi node'lar için generic
```

Her script idempotent olmalı: tekrar çalıştırıldığında güvenli.

---

### Migration Adımları

```
1. nodeMonitor → install-lapi.sh
   - crowdsec.service aktif et
   - /etc/crowdsec/config.yaml: listen_uri = 10.10.0.99:8080
   - nftables: 10.10.0.0/24'ten 8080'e izin ver; internet'ten engelle
   - cscli hub upgrade (tüm paketleri güncelle)
   - CAPI kaydı: cscli capi register

2. node3 → livekit/install-agent.sh
   - /etc/crowdsec/local_api_credentials.yaml → 10.10.0.99:8080
   - nodeMonitor'de machine kaydı: cscli machines add node3
   - Bouncer → merkezi LAPI: cscli bouncers add node3-fw
   - Lokal LAPI devre dışı
   - LiveKit parser/scenario/acquis kopyala
   - crowdsec reload

3. node4 → aynı adımlar (livekit/install-agent.sh)

4. node1 → common/install-agent.sh
   - Lokal LAPI'yı merkezi'ye çevir
   - crowdsec-cf-sync bouncer'ı da merkezi LAPI'ya yönlendir
   - crowdsec reload

5. node6 → common/install-agent.sh (ai-proxy)

6. Doğrulama
   - node3'te test ban: sudo cscli decisions add --ip 1.2.3.4 --duration 1m
   - node4'te kontrol: sudo cscli decisions list → 1.2.3.4 görünmeli
   - nodeMonitor'de de görünmeli: sudo cscli decisions list
   - node1 nftables'ında bloklandığını doğrula
   - Temizle: sudo cscli decisions delete --ip 1.2.3.4

7. Yeni node ekleme (gelecekte)
   - WireGuard peer eklendikten sonra: install-agent.sh <nodeX> → 5 dakikada hazır
```

---

### Güvenlik Notları

- **LAPI portu internet'e açılmaz** — 8080 sadece WireGuard `10.10.0.0/24` subnet'ten; nftables kuralı bunu zorlar
- **API key'ler per-node** — her agent ve bouncer kendine ait key'le kaydolur; bir node ele geçirilirse diğerleri etkilenmez
- **CAPI nodeMonitor üzerinden** — tek noktadan; tüm agent'lar artık CAPI'ye doğrudan bağlanmaz
- **crowdsec-cf-sync node1'de kalır** — bu bir bouncer; sadece LAPI adresini güncellenir, Cloudflare entegrasyonu bozulmaz
- **Hub paketleri** — mevcut kurulum `🏠 local` (güncellenmemiş); migration sırasında `cscli hub upgrade`

---

### Etkilenen Dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `deploy/crowdsec/nodemonitor/install-lapi.sh` | Yeni — nodeMonitor merkezi LAPI kurulum scripti |
| `deploy/crowdsec/livekit/acquis.d/livekit-turn.yaml` | Yeni — LiveKit journald acquisition |
| `deploy/crowdsec/livekit/parsers/s01-parse/livekit-turn-logs.yaml` | Yeni — JSON parser, kaynak IP çıkarma |
| `deploy/crowdsec/livekit/scenarios/livekit-turn-scan.yaml` | Yeni — TURN port scan tespiti |
| `deploy/crowdsec/livekit/install-agent.sh` | Yeni — LiveKit node agent kurulum scripti |
| `deploy/crowdsec/common/install-agent.sh` | Yeni — Generic node agent kurulum scripti |
| `/etc/crowdsec/config.yaml` (nodeMonitor) | listen_uri: 127.0.0.1 → 10.10.0.99:8080 |
| `/etc/crowdsec/local_api_credentials.yaml` (tüm agent node'lar) | LAPI URL: 10.10.0.99:8080 |

---

## 71. sync_nginx yalnızca değiştirdiği dosyaları geri alır

**Tarih:** 2026-12-23

**Sorun:** `teqlif-restart.sh` içindeki `sync_nginx`, `nginx -t` başarısız olduğunda `conf.d` altındaki bütün teqlif dosyalarını geri almaya çalışıyordu. O çalıştırmada hiç dokunulmamış dosyalar siliniyor veya eski bir `.bak` sürümüne dönüyordu. Hata başka bir dosyadan (aynı node'daki başka bir projenin conf'u) kaynaklandığında da teqlif config'i bozuluyordu.

**Karar:** Yalnızca o çalıştırmada değiştirilen dosyalar geri alınır: güncellenen dosya `.bak`'tan döner, yeni eklenen dosya silinir. Diğer dosyalara karışılmaz.

**Test:** Sahte `nginx`/`systemctl` ile izole dizinde (bash 3.2 ve node5 bash 5.2); gerçek nginx üzerinde hata senaryosu denenmedi.

**Etkilenen dosya:** `deploy/scale/V2.1/scripts/teqlif-restart.sh`
