import 'dart:async';
import 'dart:convert';
import 'package:flutter/foundation.dart' show debugPrint;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:http/http.dart' as http;
import '../../core/network/api_client.dart';
import '../../services/cache_service.dart';
import '../../services/storage_service.dart';
import '../../services/notification_service.dart';
import '../../models/listing_filter_state.dart';

class PublicProfileArgs {
  final String username;
  final int? userId;
  const PublicProfileArgs({required this.username, this.userId});

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is PublicProfileArgs &&
          runtimeType == other.runtimeType &&
          username == other.username &&
          userId == other.userId;

  @override
  int get hashCode => username.hashCode ^ userId.hashCode;
}

class PublicProfileState {
  final Map<String, dynamic>? user;
  final List<dynamic> listings;
  final bool isOwnProfile;
  final String followStatus;
  final bool isPrivate;
  final bool isBlocked;
  final Map<String, dynamic>? ratingSummary;
  final ListingFilterState filter;
  final bool followLoading;

  const PublicProfileState({
    this.user,
    this.listings = const [],
    this.isOwnProfile = false,
    this.followStatus = 'none',
    this.isPrivate = false,
    this.isBlocked = false,
    this.ratingSummary,
    this.filter = const ListingFilterState(),
    this.followLoading = false,
  });

  PublicProfileState copyWith({
    Map<String, dynamic>? user,
    List<dynamic>? listings,
    bool? isOwnProfile,
    String? followStatus,
    bool? isPrivate,
    bool? isBlocked,
    Map<String, dynamic>? ratingSummary,
    ListingFilterState? filter,
    bool? followLoading,
  }) {
    return PublicProfileState(
      user: user ?? this.user,
      listings: listings ?? this.listings,
      isOwnProfile: isOwnProfile ?? this.isOwnProfile,
      followStatus: followStatus ?? this.followStatus,
      isPrivate: isPrivate ?? this.isPrivate,
      isBlocked: isBlocked ?? this.isBlocked,
      ratingSummary: ratingSummary ?? this.ratingSummary,
      filter: filter ?? this.filter,
      followLoading: followLoading ?? this.followLoading,
    );
  }
}

class PublicProfileViewModel extends AutoDisposeFamilyAsyncNotifier<PublicProfileState, PublicProfileArgs> {
  CacheService get _cache => ref.read(cacheServiceProvider);
  final _warming = <String>{};

  Future<Map<String, String>> _authHeaders() async {
    final token = await StorageService.getToken();
    return {
      'Content-Type': 'application/json',
      if (token != null) 'Authorization': 'Bearer $token',
    };
  }

  String _profileKey(String username) => 'public_profile_$username';
  String _listingsKey(String username) => 'public_listings_$username';
  String _ratingsKey(String username) => 'public_ratings_$username';

  @override
  FutureOr<PublicProfileState> build(PublicProfileArgs arg) async {
    // SWR: mevcut cache varsa hemen göster, arka planda taze veri çek
    _emitCachedIfAvailable(arg);

    try {
      return await _fetchFresh(arg);
    } catch (e, st) {
      // Cache gösterilmişse ağ hatasını yut, kullanıcı bayat veriyi görmeye devam etsin
      if (state.value != null) {
        debugPrint('[PublicProfile] Ağ hatası — cache korunuyor: $e');
        return state.value!;
      }
      Error.throwWithStackTrace(e, st);
    }
  }

  void _emitCachedIfAvailable(PublicProfileArgs arg) {
    final cachedUser = _cache.getWithStaleness(_profileKey(arg.username))?.data;
    if (cachedUser == null) return;
    final userMap = Map<String, dynamic>.from(cachedUser as Map);
    final cachedListings = _cache.getWithStaleness(_listingsKey(arg.username))?.data;
    final cachedRatings = _cache.getWithStaleness(_ratingsKey(arg.username))?.data;

    // isOwnProfile: cache'deki user id ile giriş yapan kullanıcının id'si karşılaştırılır (sync)
    final currentUid = StorageService.currentUserIdSync;
    final cachedUid = userMap['id'];
    final isOwn = currentUid != null &&
        cachedUid != null &&
        cachedUid.toString() == currentUid;

    state = AsyncValue.data(PublicProfileState(
      user: userMap,
      listings: (cachedListings as List?) ?? const [],
      ratingSummary: cachedRatings != null
          ? Map<String, dynamic>.from(cachedRatings as Map)
          : null,
      // Hassas alanlar cache'deki user datasından okunur —
      // default değerlerle başlaması yanlış UI durumuna (gizli profil açık, "Ekle" butonu) yol açıyordu.
      followStatus: isOwn ? 'none' : (userMap['follow_status'] as String? ?? 'none'),
      isPrivate: isOwn ? false : (userMap['is_private'] as bool? ?? false),
      isBlocked: isOwn ? false : (userMap['is_blocked'] as bool? ?? false),
      isOwnProfile: isOwn,
    ));
  }

  Future<PublicProfileState> _fetchFresh(PublicProfileArgs arg) async {
    final data = await ref.read(notificationServiceProvider).getUserByUsername(arg.username);
    final info = await StorageService.getUserInfo();
    final isOwn = info != null && info['username'] == arg.username;

    List<dynamic> listings = [];
    String followStatus = 'none';
    bool isPrivate = false;
    bool isBlocked = false;
    Map<String, dynamic>? ratingSummary;

    if (data != null) {
      final userId = data['id'] as int;
      final headers = await _authHeaders();

      try {
        final resp = await http.get(
          Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/listings?user_id=$userId'),
          headers: headers,
        );
        if (resp.statusCode == 200) {
          final decoded = jsonDecode(resp.body) as List;
          listings = decoded;
          await _cache.saveData(_listingsKey(arg.username), decoded,
              ttl: const Duration(minutes: 10));
        }
      } catch (_) {}

      if (!isOwn && info != null) {
        followStatus = (data['follow_status'] as String?) ?? 'none';
        isPrivate = (data['is_private'] as bool?) ?? false;
        isBlocked = (data['is_blocked'] as bool?) ?? false;
      }

      try {
        final resp = await http.get(
          Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/ratings/$userId/summary'),
          headers: headers,
        );
        if (resp.statusCode == 200) {
          final decoded = jsonDecode(resp.body) as Map<String, dynamic>;
          ratingSummary = decoded;
          await _cache.saveData(_ratingsKey(arg.username), decoded,
              ttl: const Duration(minutes: 30));
        }
      } catch (_) {}

      await _cache.saveData(_profileKey(arg.username), data,
          ttl: const Duration(minutes: 15));
    }

    return PublicProfileState(
      user: data,
      listings: listings,
      isOwnProfile: isOwn,
      followStatus: followStatus,
      isPrivate: isPrivate,
      isBlocked: isBlocked,
      ratingSummary: ratingSummary,
    );
  }

  // §12.7 — fire-and-forget prefetch; View beklemez.
  Future<void> warmup(String username) async {
    if (_warming.contains(username)) return;
    if (_cache.getWithStaleness(_profileKey(username))?.data != null) return;
    _warming.add(username);
    try {
      await _fetchFresh(PublicProfileArgs(username: username));
    } catch (_) {
    } finally {
      _warming.remove(username);
    }
  }

  void updateFilter(ListingFilterState filter) {
    final current = state.value;
    if (current != null) {
      state = AsyncValue.data(current.copyWith(filter: filter));
    }
  }

  Future<void> reloadRatingSummary() async {
    final current = state.value;
    if (current == null || current.user == null) return;
    final userId = current.user!['id'] as int;
    final username = current.user!['username'] as String? ?? arg.username;

    try {
      final headers = await _authHeaders();
      final resp = await http.get(
        Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/ratings/$userId/summary'),
        headers: headers,
      );
      if (resp.statusCode == 200) {
        final decoded = jsonDecode(resp.body) as Map<String, dynamic>;
        state = AsyncValue.data(current.copyWith(ratingSummary: decoded));
        await _cache.saveData(_ratingsKey(username), decoded,
            ttl: const Duration(minutes: 30));
      }
    } catch (_) {}
  }

  Future<void> toggleFollow() async {
    final current = state.value;
    if (current == null || current.user == null) return;
    
    state = AsyncValue.data(current.copyWith(followLoading: true));
    
    final userId = current.user!['id'] as int;
    try {
      final headers = await _authHeaders();
      String newStatus = current.followStatus;
      if (current.followStatus != 'none') {
        await http.delete(
          Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/follows/$userId'),
          headers: headers,
        );
        newStatus = 'none';
      } else {
        final resp = await http.post(
          Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/follows/$userId'),
          headers: headers,
        );
        if (resp.statusCode == 200) {
          final body = jsonDecode(resp.body);
          newStatus = body['status'] as String? ?? 'accepted';
        }
      }
      
      final fresh = await ref.read(notificationServiceProvider).getUserByUsername(arg.username);
      
      final st = state.value;
      if (st != null) {
        state = AsyncValue.data(st.copyWith(
          followStatus: newStatus,
          user: fresh,
          followLoading: false,
        ));
      }
    } catch (_) {
      final st = state.value;
      if (st != null) {
        state = AsyncValue.data(st.copyWith(followLoading: false));
      }
    }
  }

  Future<void> toggleBlock() async {
    final current = state.value;
    if (current == null || current.user == null) return;
    
    try {
      final headers = await _authHeaders();
      if (current.isBlocked) {
        await http.delete(
          Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/users/${Uri.encodeComponent(arg.username)}/block'),
          headers: headers,
        );
        state = AsyncValue.data(current.copyWith(isBlocked: false));
      } else {
        await http.post(
          Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/users/${Uri.encodeComponent(arg.username)}/block'),
          headers: headers,
        );
        state = AsyncValue.data(current.copyWith(isBlocked: true));
      }
    } catch (_) {
      throw Exception('Block toggle failed');
    }
  }

  Future<void> saveRating(int score, String comment) async {
    final current = state.value;
    if (current == null || current.user == null) return;
    final userId = current.user!['id'] as int;
    
    final headers = await _authHeaders();
    final resp = await http.post(
      Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/ratings/$userId'),
      headers: headers,
      body: jsonEncode({
        'score': score,
        'comment': comment.isEmpty ? null : comment,
      }),
    );
    if (resp.statusCode != 200) {
      throw Exception('Failed to save rating');
    }
  }
}

final publicProfileProvider = AsyncNotifierProvider.autoDispose.family<PublicProfileViewModel, PublicProfileState, PublicProfileArgs>(
  () => PublicProfileViewModel(),
);

class RatingsListArgs {
  final int userId;
  const RatingsListArgs(this.userId);
  @override bool operator ==(Object other) => identical(this, other) || other is RatingsListArgs && userId == other.userId;
  @override int get hashCode => userId.hashCode;
}

final ratingsListProvider = FutureProvider.autoDispose.family<List<dynamic>, RatingsListArgs>((ref, arg) async {
  final token = await StorageService.getToken();
  final headers = {
    'Content-Type': 'application/json',
    if (token != null) 'Authorization': 'Bearer $token',
  };
  final resp = await http.get(Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/ratings/${arg.userId}'), headers: headers);
  if (resp.statusCode == 200) {
    return jsonDecode(resp.body) as List<dynamic>;
  }
  return [];
});
