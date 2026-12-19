import 'dart:async';
import 'package:app_badge_plus/app_badge_plus.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/app_event_bus.dart';
import '../../../providers/user_status_provider.dart';
import '../../../services/analytics_service.dart';
import '../../../services/auth_service.dart';
import '../../../services/cache_service.dart';
import '../../../services/deep_link_service.dart';
import '../../../services/listing_service.dart';
import '../../../services/notification_service.dart';
import '../../../services/push_notification_service.dart';
import '../../../services/storage_service.dart';
import '../../../services/stream_service.dart';
import '../../../services/ws_service.dart';
import '../../../services/notif_ws_service.dart';
import '../../../services/call_service.dart';
import 'home_view_model.dart';
import '../../../widgets/in_app_notif_banner.dart';

enum MainNavigationEvent {
  none,
  toLiveStream,
  toListing,
  toNotificationsTab,
  toProfile,
  toDirectChat,
  toFollowRequests,
  toLogin,
  toDirectSaleDetail,
  toRecordingDetail,
  toProHub,
  toMyRecordings,
  toWallet,
  toPurchaseDetail,
  toRateUser,
}

class MainNavigationData {
  final MainNavigationEvent event;
  final dynamic payload;

  const MainNavigationData({this.event = MainNavigationEvent.none, this.payload});
}

class MainState {
  final int unreadMessages;
  final int unreadNotifs;
  final MainNavigationData navigationData;

  const MainState({
    this.unreadMessages = 0,
    this.unreadNotifs = 0,
    this.navigationData = const MainNavigationData(),
  });

  MainState copyWith({
    int? unreadMessages,
    int? unreadNotifs,
    MainNavigationData? navigationData,
  }) {
    return MainState(
      unreadMessages: unreadMessages ?? this.unreadMessages,
      unreadNotifs: unreadNotifs ?? this.unreadNotifs,
      navigationData: navigationData ?? const MainNavigationData(), // Reset navigation on copy if not explicitly set
    );
  }
}

class MainViewModel extends AutoDisposeAsyncNotifier<MainState> {
  StreamSubscription<RemoteMessage>? _fcmSub;
  StreamSubscription<Map<String, dynamic>>? _notifStreamSub;
  StreamSubscription<void>? _badgeRefreshSub;
  StreamSubscription<Uri>? _deepLinkSub;
  StreamSubscription<void>? _authFailedSub;
  // AppEventBus subscriptions (WS event-driven, timer yerine)
  StreamSubscription<AppEvent>? _badgeEventSub;
  StreamSubscription<AppEvent>? _listingCacheEventSub;
  StreamSubscription<AppEvent>? _userStatusEventSub;
  StreamSubscription<AppEvent>? _notifWsConnectedSub;
  
  DateTime _sessionStart = DateTime.now();

  @override
  FutureOr<MainState> build() {
    _initListeners();
    _refreshBadges();
    
    // Check pending deep links / notifs on boot
    Future.microtask(() {
      final pending = DeepLinkService.consumePending();
      if (pending != null) handleDeepLink(pending);

      final pendingNotif = PushNotificationService.consumePendingNavigation();
      if (pendingNotif != null && (pendingNotif['type'] as String? ?? '').isNotEmpty) {
        handleNotifNavigation(pendingNotif);
      }
    });

    ref.read(notifWsServiceProvider).connect();

    ref.onDispose(() {
      _fcmSub?.cancel();
      _notifStreamSub?.cancel();
      _badgeRefreshSub?.cancel();
      _deepLinkSub?.cancel();
      _authFailedSub?.cancel();
      _badgeEventSub?.cancel();
      _listingCacheEventSub?.cancel();
      _userStatusEventSub?.cancel();
      _notifWsConnectedSub?.cancel();
      ref.read(notifWsServiceProvider).disconnect();
    });
    
    return const MainState();
  }

  void _initListeners() {
    final bus = ref.read(appEventBusProvider);

    // FCM ön plan — badge + analitik (FCM yolu, timer değil)
    _fcmSub = FirebaseMessaging.onMessage.listen((msg) {
      _refreshBadges();
      ref.read(analyticsServiceProvider).trackEvent('push_received', {
        'notification_type': msg.data['type'] ?? 'unknown',
      });
    });

    // FCM arka plan tap → badge + navigasyon
    // Foreground FCM: in-app banner göster (WS kapalıysa FCM düşer, banner tetiklenmezdi)
    _notifStreamSub = PushNotificationService.notificationStream.stream.listen((data) {
      _refreshBadges();
      final isForegroundReceive = data['is_foreground_receive'] == true;
      if (isForegroundReceive) {
        _showForegroundFcmBanner(data);
        return;
      }
      if (data['type'] != null && (data['type'] as String).isNotEmpty) {
        handleNotifNavigation(data);
      }
    });

    _authFailedSub = ref.read(authServiceProvider).authFailedStream.stream.listen((_) {
      ref.read(userStatusRepositoryProvider).clear();
      ref.read(authServiceProvider).logout().then((_) {
        state = AsyncValue.data(state.value!.copyWith(
          navigationData: const MainNavigationData(event: MainNavigationEvent.toLogin),
        ));
      });
    });

    _badgeRefreshSub = PushNotificationService.badgeRefreshNeeded.stream.listen((_) {
      _refreshBadges();
    });

    _deepLinkSub = DeepLinkService.uriStream.listen(handleDeepLink);

    // BADGE-PUSH: BE badge_refresh WS olayı → 30s timer yerine anlık rozet güncelleme
    _badgeEventSub = bus.on<BadgeRefreshEvent>().listen((_) => _refreshBadges());

    // CACHE-23: WS cache_invalidate → entity cache temizle + feed kartını taze veriyle güncelle
    _listingCacheEventSub = bus.on<ListingCacheInvalidatedEvent>().listen((event) {
      ref.read(cacheServiceProvider).clearData('entity_listing_${event.listingId}');
      _patchFeedWithFreshListing(event.listingId).ignore();
    });

    // USER-STATUS: BE'den gelen is_live/has_story → UserStatusRepository (avatar güncelleme)
    _userStatusEventSub = bus.on<UserStatusChangedEvent>().listen((event) {
      ref.read(userStatusRepositoryProvider).applyWsUpdate(event.status);
    });

    // RECONNECT: notifWs yeniden bağlandığında kopukluğu telafi et
    _notifWsConnectedSub = bus.on<NotifWsReceivedEvent>().listen((e) {
      if (e.raw['type'] == 'connected') _refreshBadges();
    });
  }

  /// WS invalidate sonrası API'den taze ilan verisini çekip entity cache'e yazar,
  /// ardından HomeViewModel state'indeki kart verisini günceller.
  Future<void> _patchFeedWithFreshListing(int id) async {
    try {
      final data = await ref.read(listingServiceProvider).getListingById(id);
      if (data == null) return;
      await ref.read(cacheServiceProvider).saveEntity(
        'listing', id, data,
        ttl: const Duration(hours: 24),
      );
      if (ref.exists(homeViewModelProvider)) {
        ref.read(homeViewModelProvider.notifier).patchListing(data);
      }
    } catch (_) {}
  }

  Future<void> _refreshBadges() async {
    final token = await StorageService.getToken();
    if (token == null) return;
    try {
      final msgs = await ref.read(notificationServiceProvider).getUnreadMessageCount();
      final notifs = await ref.read(notificationServiceProvider).getUnreadNotifCount();
      
      final current = state.value ?? const MainState();
      state = AsyncValue.data(current.copyWith(
        unreadMessages: msgs,
        unreadNotifs: notifs,
      ));
      
      final total = msgs + notifs;
      final supported = await AppBadgePlus.isSupported();
      if (supported) {
        await AppBadgePlus.updateBadge(total);
      }
    } catch (_) {}
  }
  
  void refreshBadgesNow() {
    _refreshBadges();
  }
  
  void handleLifecycleResumed() {
    AppBadgePlus.isSupported().then((ok) {
      if (ok) AppBadgePlus.updateBadge(0);
    });
    _refreshBadges();
    ref.read(wsServiceProvider).connect();
    PushNotificationService.notificationStream.add({});
    // CACHE-23: resume'da arka planda değişmiş olabilecek listing cache'ini temizle.
    CacheService.clearEntitiesByType('listing').ignore();
    _sessionStart = DateTime.now();
    _maybeProactiveTokenRefresh();
  }

  static const _kCallTypes = {
    'incoming_call', 'call_ended', 'call_missed', 'call_rejected',
    'call_accepted', 'incoming_call_auto_accept',
  };

  void _showForegroundFcmBanner(Map<String, dynamic> data) {
    final type = data['type'] as String? ?? '';
    if (type.isEmpty || _kCallTypes.contains(type)) return;
    final title = data['title'] as String? ?? '';
    if (title.isEmpty) return;
    ref.read(inAppNotifProvider.notifier).show(InAppNotif(
      id: 0,
      notifType: type,
      title: title,
      body: data['body'] as String?,
      streamId: int.tryParse(data['stream_id']?.toString() ?? ''),
      senderUsername: data['username'] as String? ?? data['sender_username'] as String?,
    ));
  }

  Future<void> _maybeProactiveTokenRefresh() async {
    final token = await StorageService.getToken();
    if (token == null) return;
    if (StorageService.isTokenExpiringSoon(token)) {
      ref.read(authServiceProvider).tryRefresh().ignore();
    }
  }
  
  void handleLifecyclePausedOrDetached(String currentTabName) {
    final durationSec = DateTime.now().difference(_sessionStart).inSeconds;
    if (durationSec > 2) {
      ref.read(analyticsServiceProvider).trackEvent('session_end', {
        'duration_sec': durationSec,
        'active_tab': currentTabName,
      });
    }
  }

  void handleDeepLink(Uri uri) {
    if (!DeepLinkService.shouldHandle(uri)) return;

    final segments = uri.scheme == 'teqlif'
        ? [if (uri.host.isNotEmpty) uri.host, ...uri.pathSegments.where((s) => s.isNotEmpty)]
        : uri.pathSegments.where((s) => s.isNotEmpty).toList();

    if (segments.length < 2) return;

    final type = segments[0];
    final param = segments[1];

    switch (type) {
      case 'profil':
        _navigate(MainNavigationEvent.toProfile, param);
        break;
      case 'ilan':
        final id = int.tryParse(param);
        if (id != null) {
          _navigate(MainNavigationEvent.toListing, id);
        }
        break;
      case 'yayin':
        final id = int.tryParse(param);
        if (id != null) {
          _navigate(MainNavigationEvent.toLiveStream, id);
        }
        break;
      case 'direct-sale':
        final id = int.tryParse(param);
        if (id != null) {
          _navigate(MainNavigationEvent.toDirectSaleDetail, id);
        }
        break;
      case 'kayit':
        final id = int.tryParse(param);
        if (id != null) {
          _navigate(MainNavigationEvent.toRecordingDetail, id);
        }
        break;
    }
  }

  void handleNotifNavigation(Map<String, dynamic> data) {
    final type = data['type'] as String? ?? '';

    // listing_id veya related_id (sender_id olarak iletilir) — hangisi varsa
    int? listingId() =>
        int.tryParse(data['listing_id']?.toString() ?? '') ??
        int.tryParse(data['sender_id']?.toString() ?? '');

    // stream_id veya related_id (sender_id olarak iletilir) — hangisi varsa
    int? streamId() =>
        int.tryParse(data['stream_id']?.toString() ?? '') ??
        int.tryParse(data['sender_id']?.toString() ?? '');

    switch (type) {
      case 'stream_started':
        // stream_started → is_live cache güncelle (user_status_changed gelmeden önce)
        // stream_id her zaman gerekli; sender_id'yi fallback olarak KULLANMA (farklı anlam taşır)
        final streamStartedUserId = int.tryParse(data['sender_id']?.toString() ?? '');
        final streamStartedId = int.tryParse(data['stream_id']?.toString() ?? '');
        if (streamStartedUserId != null && streamStartedId != null) {
          ref.read(userStatusRepositoryProvider).markLive(streamStartedUserId, streamStartedId);
        }
        if (StreamService.isHosting) break;
        final sidStarted = streamId();
        if (sidStarted != null) _navigate(MainNavigationEvent.toLiveStream, sidStarted);
        break;
      case 'outbid':
      case 'smart_auction_alert':
      case 'new_bid':
        if (StreamService.isHosting) break;
        final sid = streamId();
        if (sid != null) _navigate(MainNavigationEvent.toLiveStream, sid);
        break;

      case 'auction_won':
        final auctionId = int.tryParse(data['auction_id']?.toString() ?? '');
        if (auctionId != null) {
          _navigate(MainNavigationEvent.toPurchaseDetail, {'id': auctionId, 'type': 'auction'});
        } else {
          _navigate(MainNavigationEvent.toNotificationsTab, null);
        }
        break;

      case 'new_listing':
      case 'search_alert':
      case 'budget_match':
      case 'price_drop_alert':
      case 'churn_airdrop_buyer':
      case 'churn_airdrop_seller':
        final lid = listingId();
        if (lid != null) {
          _navigate(MainNavigationEvent.toListing, lid);
        } else {
          _navigate(MainNavigationEvent.toNotificationsTab, null);
        }
        break;

      case 'lead_blast':
        final campaignIdRaw = data['campaign_id'];
        if (campaignIdRaw != null) {
          final campaignId = int.tryParse(campaignIdRaw.toString());
          if (campaignId != null) {
            ref.read(analyticsServiceProvider).trackCampaignClick(campaignId);
            ref.read(analyticsServiceProvider).trackEvent('push_click', {'campaign_id': campaignId});
          }
        }
        
        final lid = listingId();
        final sid = streamId();
        
        if (sid != null && !StreamService.isHosting) {
          _navigate(MainNavigationEvent.toLiveStream, sid);
        } else if (lid != null) {
          _navigate(MainNavigationEvent.toListing, lid);
        } else {
          _navigate(MainNavigationEvent.toNotificationsTab, null);
        }
        break;

      case 'message':
        final senderId = int.tryParse(data['sender_id']?.toString() ?? '');
        if (senderId != null) {
          _navigate(MainNavigationEvent.toDirectChat, data);
        } else {
          _navigate(MainNavigationEvent.toNotificationsTab, null);
        }
        break;

      case 'follow_accepted':
      case 'follow':
      case 'story_liked':
        final username = data['sender_username'] as String? ?? '';
        if (username.isNotEmpty) {
          _navigate(MainNavigationEvent.toProfile, username);
        } else {
          _navigate(MainNavigationEvent.toNotificationsTab, null);
        }
        break;

      case 'follow_request':
        _navigate(MainNavigationEvent.toFollowRequests, null);
        break;

      case 'incoming_call':
      case 'call_incoming':
        if (ref.read(callServiceProvider).state.value.status == CallStatus.idle &&
            data['call_id'] != null) {
          ref.read(callServiceProvider).onIncomingCall(data);
        }
        break;

      case 'call_accepted':
      case 'call_rejected':
      case 'call_ended':
      case 'call_missed':
        final username = data['caller_username'] as String?;
        if (username != null && username.isNotEmpty) {
          _navigate(MainNavigationEvent.toProfile, username);
        }
        break;

      case 'recording_available':
        _navigate(MainNavigationEvent.toMyRecordings, null);
        break;

      case 'recording_upsell':
        _navigate(MainNavigationEvent.toProHub, null);
        break;

      case 'pending_earnings':
        _navigate(MainNavigationEvent.toWallet, null);
        break;

      case 'direct_sale_purchased':
        final orderId = int.tryParse(data['order_id']?.toString() ?? '');
        if (orderId != null) {
          _navigate(MainNavigationEvent.toPurchaseDetail, {'id': orderId, 'type': 'direct'});
        } else {
          _navigate(MainNavigationEvent.toNotificationsTab, null);
        }
        break;

      case 'listing_removed':
      case 'listing_deactivated':
      case 'listing_deleted':
        _navigate(MainNavigationEvent.toNotificationsTab, null);
        break;

      case 'rating_nudge':
        final username = data['sender_username'] as String? ?? '';
        if (username.isNotEmpty) {
          _navigate(MainNavigationEvent.toRateUser, username);
        } else {
          _navigate(MainNavigationEvent.toNotificationsTab, null);
        }
        break;

      case 'listing_expiry_48h':
      case 'listing_expiry_24h':
        final lid = int.tryParse(data['listing_id']?.toString() ?? '');
        if (lid != null) {
          _navigate(MainNavigationEvent.toListing, lid);
        } else {
          _navigate(MainNavigationEvent.toNotificationsTab, null);
        }
        break;

      default:
        if (type.isNotEmpty) _navigate(MainNavigationEvent.toNotificationsTab, null);
        break;
    }
  }

  void _navigate(MainNavigationEvent event, dynamic payload) {
    final current = state.value ?? const MainState();
    state = AsyncValue.data(current.copyWith(
      navigationData: MainNavigationData(event: event, payload: payload),
    ));
  }
  
  void clearNavigation() {
    final current = state.value ?? const MainState();
    state = AsyncValue.data(current.copyWith(
      navigationData: const MainNavigationData(event: MainNavigationEvent.none),
    ));
  }
}

final mainViewModelProvider =
    AsyncNotifierProvider.autoDispose<MainViewModel, MainState>(() {
  return MainViewModel();
});
