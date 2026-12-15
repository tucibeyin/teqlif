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

/// WS stream_ended olayı — canlı yayın listesinden kaldır.
class StreamEndedWsEvent extends AppEvent {
  final int streamId;
  const StreamEndedWsEvent(this.streamId);
}

/// WS stream_thumbnail_updated olayı — thumbnail güncelle.
class StreamThumbnailUpdatedEvent extends AppEvent {
  final int streamId;
  final String thumbnailUrl;
  const StreamThumbnailUpdatedEvent({required this.streamId, required this.thumbnailUrl});
}

/// Arama WS olayı — incoming_call, call_accepted, call_ended vb. + connected (kurtarma).
class CallWsEvent extends AppEvent {
  final String type;
  final Map<String, dynamic> raw;
  const CallWsEvent(this.type, this.raw);
}

/// DM WS olayı — message, connected, messages_read, typing, typing_stopped,
/// message_deleted, relationship_changed.
class DmWsEvent extends AppEvent {
  final String type;
  final Map<String, dynamic> raw;
  const DmWsEvent(this.type, this.raw);
}

/// Hikaye beğenisi toggle edildi — story viewer ve story tray in-memory state'ini senkronize eder.
class StoryLikeUpdatedEvent extends AppEvent {
  final int storyId;
  final bool isLiked;
  final int likesCount;
  const StoryLikeUpdatedEvent({
    required this.storyId,
    required this.isLiked,
    required this.likesCount,
  });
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
      default:
        // notification, connected ve diğer tüm notifWs mesajları → ham olay
        _controller.add(NotifWsReceivedEvent(data));
        if (type == 'notification') {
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
  }

  void _onWsMessage(Map<String, dynamic> data) {
    final type = data['type'] as String?;
    if (type == null) return;
    switch (type) {
      case 'cache_invalidate':
        if (data['scope'] == 'listing') {
          final id = data['id'];
          if (id is int) _controller.add(ListingCacheInvalidatedEvent(id));
        }
      case 'stream_ended':
        final streamId = data['stream_id'];
        if (streamId is int) _controller.add(StreamEndedWsEvent(streamId));
      case 'stream_thumbnail_updated':
        final streamId = data['stream_id'];
        final thumbUrl = data['thumbnail_url'] as String?;
        if (streamId is int && thumbUrl != null) {
          _controller.add(StreamThumbnailUpdatedEvent(streamId: streamId, thumbnailUrl: thumbUrl));
        }
      case 'connected':
        // Hem arama kurtarma hem DM yeniden bağlanma için iki event yayınla.
        _controller.add(CallWsEvent(type, data));
        _controller.add(DmWsEvent(type, data));
      case 'message':
      case 'messages_read':
      case 'typing':
      case 'typing_stopped':
      case 'message_deleted':
      case 'relationship_changed':
        _controller.add(DmWsEvent(type, data));
      default:
        if (type.startsWith('call') || type.startsWith('incoming')) {
          _controller.add(CallWsEvent(type, data));
        }
    }
  }

  Stream<AppEvent> get stream => _controller.stream;

  /// Belirli bir event tipini filtreleyen akış.
  Stream<T> on<T extends AppEvent>() => stream.where((e) => e is T).cast<T>();

  /// Domain kodu tarafından event yayınlamak için kullanılır.
  void fire(AppEvent event) => _controller.add(event);

  void dispose() {
    _notifSub?.cancel();
    _wsSub?.cancel();
    _controller.close();
    _initialized = false;
  }
}

// ── Riverpod Provider ─────────────────────────────────────────────────────────

/// Uygulama ömrü boyunca canlı tutulan merkezi olay yolcusu.
/// WS servislerine provider içinde bağlanır — MainViewModel lifecycle'ına bağımlılık yok.
final appEventBusProvider = Provider<AppEventBus>((ref) {
  final bus = AppEventBus();
  bus.init(ref.read(wsServiceProvider), ref.read(notifWsServiceProvider));
  ref.onDispose(bus.dispose);
  return bus;
});
