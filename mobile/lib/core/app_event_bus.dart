import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../models/user_status.dart';
import '../services/notif_ws_service.dart';
import '../services/ws_service.dart';

// ── Typed domain events ───────────────────────────────────────────────────────

sealed class AppEvent {
  const AppEvent();
}

/// Takip edilen kullanıcının is_live / has_story durumu değişti.
class UserStatusChangedEvent extends AppEvent {
  final UserStatus status;
  const UserStatusChangedEvent(this.status);
}

/// Takip edilen birinin yayını başladı (stream_started bildirimi geldi).
class StreamStartedNotifEvent extends AppEvent {
  final int streamId;
  final String username;
  const StreamStartedNotifEvent({required this.streamId, required this.username});
}

/// İlan entity cache'i geçersizleşti — feed kartını taze veriyle güncelle.
class ListingCacheInvalidatedEvent extends AppEvent {
  final int listingId;
  const ListingCacheInvalidatedEvent(this.listingId);
}

/// Rozet sayısı değişti — UI yenile.
class BadgeRefreshEvent extends AppEvent {
  const BadgeRefreshEvent();
}

/// Ham bildirim WS olayı — banner, navigasyon ve diğer tüketiciler için.
class NotifWsReceivedEvent extends AppEvent {
  final Map<String, dynamic> raw;
  const NotifWsReceivedEvent(this.raw);
}

// ── AppEventBus ───────────────────────────────────────────────────────────────

/// DM WS + bildirim WS'yi tek tip, güçlü tip olay akışında birleştirir.
///
/// Kullanım:
///   bus.on<BadgeRefreshEvent>().listen((_) => refreshBadge());
///   bus.on<UserStatusChangedEvent>().listen((e) => handle(e.status));
///
/// Riverpod entegrasyonu → [appEventBusProvider]
class AppEventBus {
  final _controller = StreamController<AppEvent>.broadcast();
  StreamSubscription<Map<String, dynamic>>? _notifSub;
  StreamSubscription<Map<String, dynamic>>? _wsSub;

  bool _initialized = false;

  /// WS servislerini bağlar. MainViewModel.build() içinde çağrılır.
  void init(WsService ws, NotifWsService notifWs) {
    if (_initialized) return;
    _initialized = true;
    _notifSub = notifWs.messageStream.stream.listen(_onNotifMessage);
    _wsSub = ws.messageStream.stream.listen(_onWsMessage);
  }

  void _onNotifMessage(Map<String, dynamic> data) {
    final type = data['type'] as String?;
    switch (type) {
      case 'user_status_changed':
        if (data['user_id'] != null) {
          _controller.add(UserStatusChangedEvent(UserStatus.fromWs(data)));
        }
      case 'badge_refresh':
        _controller.add(const BadgeRefreshEvent());
      case 'notification':
        _controller.add(NotifWsReceivedEvent(data));
        final notifType = data['notif_type'] as String?;
        if (notifType == 'stream_started') {
          final rawId = data['stream_id'];
          final streamId = rawId is int ? rawId : int.tryParse(rawId?.toString() ?? '');
          if (streamId != null) {
            _controller.add(StreamStartedNotifEvent(
              streamId: streamId,
              username: (data['sender_username'] ?? data['username'] ?? '') as String,
            ));
          }
        }
    }
  }

  void _onWsMessage(Map<String, dynamic> data) {
    if (data['type'] == 'cache_invalidate' && data['scope'] == 'listing') {
      final id = data['id'];
      if (id is int) _controller.add(ListingCacheInvalidatedEvent(id));
    }
  }

  Stream<AppEvent> get stream => _controller.stream;

  /// Belirli bir event tipini filtreleyen akış.
  Stream<T> on<T extends AppEvent>() => stream.where((e) => e is T).cast<T>();

  void dispose() {
    _notifSub?.cancel();
    _wsSub?.cancel();
    _controller.close();
    _initialized = false;
  }
}

// ── Riverpod Provider ─────────────────────────────────────────────────────────

/// Uygulama ömrü boyunca canlı tutulan merkezi olay yolcusu.
/// MainViewModel.build() içinde init() çağrılır.
final appEventBusProvider = Provider<AppEventBus>((ref) {
  final bus = AppEventBus();
  ref.onDispose(bus.dispose);
  return bus;
});
