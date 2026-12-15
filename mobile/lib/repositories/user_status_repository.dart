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

  /// Endpoint seed: HTTP'den gelen is_live/has_story anlık görüntüsü.
  /// Her zaman günceller; WS olayı daha sonra gelirse doğru değeri yazar.
  void seed(int userId, {required bool isLive, required bool hasStory, int? activeStreamId}) {
    final existing = _store[userId];
    final updated = UserStatus(
      userId: userId,
      isLive: isLive,
      hasStory: hasStory,
      activeStreamId: activeStreamId,
      storyExpiresAt: existing?.storyExpiresAt, // timer bozulmasın
    );
    if (existing == updated) return; // gereksiz rebuild'den kaçın
    _store[userId] = updated;
    _controller.add(userId);
  }

  /// WS'ten gelen user_status_changed mesajı.
  void applyWsUpdate(UserStatus incoming) {
    final existing = _store[incoming.userId];

    // hasStory=false gelirse story expire timer'ı iptal et
    if (!incoming.hasStory) {
      _timers.remove(incoming.userId)?.cancel();
    }

    // isLive=false → yayın bitti, activeStreamId'yi temizle (ölü ID kalmaz)
    final effectiveStreamId = incoming.isLive
        ? (incoming.activeStreamId ?? existing?.activeStreamId)
        : null;

    final updated = UserStatus(
      userId: incoming.userId,
      isLive: incoming.isLive,
      hasStory: incoming.hasStory,
      activeStreamId: effectiveStreamId,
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

  /// Logout'ta tüm cache'i temizle — önceki kullanıcının durumları taşınmaz.
  void clear() {
    for (final t in _timers.values) {
      t.cancel();
    }
    _timers.clear();
    _store.clear();
    // Mevcut aboneler dispose olana kadar eski veri yerine default döner
  }

  void dispose() {
    clear();
    _controller.close();
  }
}
