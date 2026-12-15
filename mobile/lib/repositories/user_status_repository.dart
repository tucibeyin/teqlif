import 'dart:async';

import '../models/user_status.dart';

/// In-memory kullanıcı durumu deposu.
///
/// WS'ten gelen user_status_changed mesajlarını ve endpoint seed verilerini
/// birleştirir. Durumlar Timer ile otomatik expire edilir (story_expires_at).
class UserStatusRepository {
  final _store = <int, UserStatus>{};
  final _timers = <int, Timer>{};

  // Değişiklik akışı — provider'lar dinler
  final _controller = StreamController<int>.broadcast();

  Stream<int> get onChange => _controller.stream;

  UserStatus? get(int userId) => _store[userId];

  /// Endpoint seed: ilk yüklemede gelen is_live/has_story değeri.
  /// WS'ten daha önce veri geldiyse override etmez (WS daha taze).
  void seed(int userId, {required bool isLive, required bool hasStory, int? activeStreamId}) {
    if (_store.containsKey(userId)) return; // WS verisi öncelikli
    _store[userId] = UserStatus(
      userId: userId,
      isLive: isLive,
      hasStory: hasStory,
      activeStreamId: activeStreamId,
    );
    _controller.add(userId);
  }

  /// WS'ten gelen user_status_changed mesajı.
  void applyWsUpdate(UserStatus incoming) {
    final existing = _store[incoming.userId];

    // hasStory=false gelirse story expire timer'ı iptal et
    if (!incoming.hasStory) {
      _timers.remove(incoming.userId)?.cancel();
    }

    final updated = UserStatus(
      userId: incoming.userId,
      isLive: incoming.isLive,
      hasStory: incoming.hasStory,
      activeStreamId: incoming.activeStreamId ?? existing?.activeStreamId,
      storyExpiresAt: incoming.storyExpiresAt ?? existing?.storyExpiresAt,
    );

    _store[incoming.userId] = updated;
    _controller.add(incoming.userId);

    // story_expires_at var → otomatik expire
    if (incoming.storyExpiresAt != null && incoming.hasStory) {
      _scheduleStoryExpiry(incoming.userId, incoming.storyExpiresAt!);
    }
  }

  /// stream_started bildirimi geldiğinde is_live güncelle.
  void markLive(int userId, int streamId) {
    final existing = _store[userId] ?? UserStatus(userId: userId);
    _store[userId] = existing.copyWith(isLive: true, activeStreamId: streamId);
    _controller.add(userId);
  }

  void _scheduleStoryExpiry(int userId, DateTime expiresAt) {
    _timers.remove(userId)?.cancel();
    final delay = expiresAt.difference(DateTime.now());
    if (delay.isNegative) {
      _expireStory(userId);
      return;
    }
    _timers[userId] = Timer(delay, () => _expireStory(userId));
  }

  void _expireStory(int userId) {
    final existing = _store[userId];
    if (existing == null || !existing.hasStory) return;
    _store[userId] = existing.copyWith(hasStory: false, clearStoryExpiry: true);
    _controller.add(userId);
  }

  void dispose() {
    for (final t in _timers.values) {
      t.cancel();
    }
    _timers.clear();
    _controller.close();
  }
}
