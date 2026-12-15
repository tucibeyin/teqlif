import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../models/user_status.dart';
import '../repositories/user_status_repository.dart';

// ── Singleton repository ──────────────────────────────────────────────────────

final userStatusRepositoryProvider = Provider<UserStatusRepository>((ref) {
  final repo = UserStatusRepository();
  ref.onDispose(repo.dispose);
  return repo;
});

// ── Tek kullanıcı durumu (TeqAvatar bunu izler) ──────────────────────────────

// autoDispose: avatar ekrandan çıkınca provider serbest bırakılır, bellek sızıntısı olmaz
// async* ile repo'daki mevcut değer anında yield edilir — mount sonrası AsyncLoading kalmaz.
final userStatusProvider = StreamProvider.autoDispose.family<UserStatus, int>((ref, userId) async* {
  final repo = ref.watch(userStatusRepositoryProvider);
  final initial = repo.get(userId);
  if (initial != null) yield initial;
  yield* repo.onChange
      .where((id) => id == userId)
      .map((_) => repo.get(userId) ?? UserStatus(userId: userId));
});

// ── Seed helper (endpoint verisi geldiğinde çağrılır) ────────────────────────

extension UserStatusRepositoryExt on UserStatusRepository {
  void seedFromMap(int userId, Map<String, dynamic> data) {
    seed(
      userId,
      isLive: data['is_live'] as bool? ?? false,
      hasStory: data['has_story'] as bool? ?? false,
      activeStreamId: (data['active_stream_id'] as num?)?.toInt(),
    );
  }
}
