import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_native_splash/flutter_native_splash.dart';
import 'package:firebase_core/firebase_core.dart';
import 'package:sentry_flutter/sentry_flutter.dart';
import 'config/theme.dart';
import 'core/logger_service.dart';
import 'core/network/api_client.dart';
import 'firebase_options.dart';
import 'providers/locale_provider.dart';
import 'providers/theme_provider.dart';
import 'screens/auth/login_screen.dart';
import 'screens/main_screen.dart';
import 'screens/splash_screen.dart';
import 'services/analytics_service.dart';
import 'services/cache_service.dart';
import 'services/storage_service.dart';
import 'services/feed_telemetry_service.dart';
import 'services/offline_queue_service.dart';
import 'services/push_notification_service.dart';
import 'services/background_audio_handler.dart';
import 'services/localization_service.dart';
import 'services/catalog_service.dart';
import 'services/dm_database.dart';
import 'services/iap_service.dart';
import 'ui_library/components/overlays/teq_toast.dart';
import 'widgets/global_keyboard_accessory.dart';
import 'widgets/global_call_overlay.dart';
import 'widgets/incoming_call_overlay.dart';
import 'widgets/in_app_notif_banner.dart';
import 'utils/call_route_observer.dart';
import 'package:shared_preferences/shared_preferences.dart';

late final ProviderContainer providerContainer;

void main() async {
  // --- SENTRY + GLOBAL HATA YAKALAMA ENTEGRASYONU ---
  // NOT: ensureInitialized ve runApp aynı zone'da çağrılmalı.
  // SentryFlutter.init appRunner'ı kendi zone'unda çalıştırır; bu nedenle
  // tüm başlatma işlemleri appRunner içine taşındı.
  await SentryFlutter.init(
    (options) {
      options.dsn = 'https://d9535262385699cee49c13cc02add8f2@o4511052861538304.ingest.us.sentry.io/4511053904478208';
      // Üretim ortamı için performansı artırmak adına oranı düşürebilirsiniz (örn: 0.2)
      options.tracesSampleRate = 1.0;
      options.debug = false;
      options.diagnosticLevel = SentryLevel.fatal;
    },
    appRunner: () async {
      // ensureInitialized ve runApp aynı (Sentry) zone'unda çalışır
      WidgetsBinding widgetsBinding = WidgetsFlutterBinding.ensureInitialized();
      FlutterNativeSplash.preserve(widgetsBinding: widgetsBinding);

      // Image cache default 100MB/1000 görsel — SwipeLive ilan görselleri hızla doldurur.
      // 25MB / 150 görsel: LRU garantisi, uzun oturumlarda heap şişmez.
      // OS bellek uyarısında didHaveMemoryPressure() her iki sınırı da sıfırlar.
      PaintingBinding.instance.imageCache.maximumSizeBytes = 25 * 1024 * 1024;
      PaintingBinding.instance.imageCache.maximumSize = 150;

      // Flutter/UI katmanındaki yakalanmamış hataları yakala
      PlatformDispatcher.instance.onError = (error, stack) {
        LoggerService.instance.captureException(
          error,
          stackTrace: stack,
          tag: 'PlatformDispatcher',
        );
        return true; // hatayı "işlendi" olarak işaretle, uygulama çökmez
      };

      // (Removed custom debugPrint filter to allow all logs)

      final sw = Stopwatch()..start();
      debugPrint('[STARTUP][${DateTime.now().toIso8601String()}] main() appRunner start');

      // iOS'ta Keychain uygulama silinse de korunur; SharedPreferences silinir.
      // Fresh install tespiti: SharedPreferences'ta flag yoksa → stale Keychain'i temizle.
      final prefs = await SharedPreferences.getInstance();
      debugPrint('[STARTUP][${DateTime.now().toIso8601String()}] SharedPreferences done | ${sw.elapsedMilliseconds}ms');

      // Hive'ı fresh install kontrolünden ÖNCE başlat; StorageService.clear()
      // içindeki _clearHiveBoxes() aksi takdirde HiveError üretir.
      await CacheService.init();
      await LocalizationService.initBox();
      await CatalogService.initBox();

      if (prefs.getBool('app_installed') != true) {
        await StorageService.clear();
        await prefs.setBool('app_installed', true);
      }
      // Pre-load locale + translation pack before runApp so providers start
      // with correct values — eliminates the first-render flash of keys.
      final savedLang = prefs.getString('app_locale_language_code') ?? 'tr';
      final initialLocale = Locale(savedLang);
      final initialPack = LocalizationService.readCacheSync(savedLang);
      // We must override the providers in the global container before runApp
      providerContainer = ProviderContainer(overrides: [
        localeProvider.overrideWith((ref) => LocaleNotifier(ref.watch(apiClientProvider), initial: initialLocale)),
        localizationProvider.overrideWith((ref) => LocalizationService(ref, initialPack: initialPack)),
      ]);
      CatalogService.readCacheSync();
      TeqToast.init(TeqlifApp.navigatorKey);
      debugPrint('[STARTUP][${DateTime.now().toIso8601String()}] CacheService.init done | ${sw.elapsedMilliseconds}ms');
      // Süresi dolmuş Hive kayıtlarını arka planda temizle — startup'ı bloke etme
      CacheService.clearExpired().ignore();
      await StorageService.restoreAvatarUrl();
      // CACHE-02: _cachedToken'ı startup'ta doldur.
      // currentUserIdSync, ViewModel.build() içinde user-scoped cache key
      // üretirken token'a senkron erişir. Warm-up olmadan ilk build'da
      // 'anon' döner ve kullanıcıya ait cache ilk açılışta yüklenmez.
      await StorageService.getToken();
      debugPrint('[STARTUP][${DateTime.now().toIso8601String()}] StorageService.restoreAvatarUrl done | ${sw.elapsedMilliseconds}ms');
      await OfflineQueueService.init();
      debugPrint('[STARTUP][${DateTime.now().toIso8601String()}] OfflineQueueService.init done | ${sw.elapsedMilliseconds}ms');
      await DmDatabase.init();
      debugPrint('[STARTUP][${DateTime.now().toIso8601String()}] DmDatabase.init done | ${sw.elapsedMilliseconds}ms');
      OfflineQueueService.startDrainOnReconnect();
      await Firebase.initializeApp(options: DefaultFirebaseOptions.currentPlatform);
      debugPrint('[STARTUP][${DateTime.now().toIso8601String()}] Firebase.initializeApp done | ${sw.elapsedMilliseconds}ms');
      await ThemeProvider.instance.load();
      debugPrint('[STARTUP][${DateTime.now().toIso8601String()}] ThemeProvider.load done | ${sw.elapsedMilliseconds}ms');
      // await: setForegroundNotificationPresentationOptions(alert:false) iOS'ta
      // ilk bildirimden önce aktif olmalı — race condition kapanıyor.
      await PushNotificationService.initEarly();
      debugPrint('[STARTUP][${DateTime.now().toIso8601String()}] PushNotificationService.initEarly done | ${sw.elapsedMilliseconds}ms');
      FeedTelemetryService.instance.init();
      await IAPService().init();
      await initBackgroundAudio();
      debugPrint('[STARTUP][${DateTime.now().toIso8601String()}] initBackgroundAudio done | ${sw.elapsedMilliseconds}ms');

      debugPrint('[STARTUP][${DateTime.now().toIso8601String()}] runApp starting | totalMs=${sw.elapsedMilliseconds}ms');
      // Sentry appRunner zaten runZonedGuarded ile sarılı olduğundan
      // async hataları da Sentry tarafından yakalanır.
      runApp(UncontrolledProviderScope(
        container: providerContainer,
        child: const TeqlifApp(),
      ));
      CatalogService.checkAndRefresh().ignore();
    },
  );
  // --- SENTRY + GLOBAL HATA YAKALAMA ENTEGRASYONU SONU ---
}

class TeqlifApp extends ConsumerStatefulWidget {
  static final GlobalKey<NavigatorState> navigatorKey = GlobalKey<NavigatorState>();

  const TeqlifApp({super.key});

  @override
  ConsumerState<TeqlifApp> createState() => _TeqlifAppState();
}

class _TeqlifAppState extends ConsumerState<TeqlifApp> {
  late final AnalyticsLifecycleObserver _lifecycleObserver;
  late final AnalyticsRouteObserver _routeObserver;
  final _callRouteObserver = CallRouteObserver();

  @override
  void initState() {
    super.initState();
    final analytics = ref.read(analyticsServiceProvider);
    _lifecycleObserver = AnalyticsLifecycleObserver(analytics);
    _routeObserver = AnalyticsRouteObserver(analytics);
    WidgetsBinding.instance.addObserver(_lifecycleObserver);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(_lifecycleObserver);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final locale = ref.watch(localeProvider);
    return ListenableBuilder(
      listenable: ThemeProvider.instance,
      builder: (context, _) => MaterialApp(
        title: 'teqlif',
        theme: appTheme,
        darkTheme: darkTheme,
        debugShowCheckedModeBanner: false,
        themeMode: ThemeProvider.instance.themeMode,
        locale: locale,
        localizationsDelegates: const [
          GlobalMaterialLocalizations.delegate,
          GlobalWidgetsLocalizations.delegate,
          GlobalCupertinoLocalizations.delegate,
        ],
        supportedLocales: const [
          Locale('tr'),
          Locale('en'),
          Locale('ar'),
          Locale('ru'),
        ],
        navigatorKey: TeqlifApp.navigatorKey,
        navigatorObservers: [_routeObserver, _callRouteObserver],
        builder: (context, child) {
          return InAppNotifBanner(
            child: IncomingCallOverlay(
              navigatorKey: TeqlifApp.navigatorKey,
              child: GlobalCallOverlay(
                navigatorKey: TeqlifApp.navigatorKey,
                child: GlobalKeyboardAccessory(child: child!),
              ),
            ),
          );
        },
        home: const SplashScreen(),
        routes: {
          '/login': (_) => const LoginScreen(),
          '/home': (_) => const MainScreen(),
        },
      ),
    );
  }
}

