import 'dart:async';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../repositories/message_repository.dart';
import '../../services/cache_service.dart';
import '../../services/notif_ws_service.dart';
import '../../services/notification_service.dart';
import '../../services/push_notification_service.dart';
import '../../services/storage_service.dart';
import '../../services/ws_service.dart';

// ─── Messages Screen View Model ──────────────────────────────────────────────

class MessagesUiState {
  final int unreadNotifs;
  final int requestCount;

  const MessagesUiState({this.unreadNotifs = 0, this.requestCount = 0});

  MessagesUiState copyWith({int? unreadNotifs, int? requestCount}) {
    return MessagesUiState(
      unreadNotifs: unreadNotifs ?? this.unreadNotifs,
      requestCount: requestCount ?? this.requestCount,
    );
  }
}

class MessagesScreenViewModel extends AutoDisposeAsyncNotifier<MessagesUiState> {
  StreamSubscription<void>? _badgeSub;
  StreamSubscription<Map<String, dynamic>>? _fcmSub;
  StreamSubscription<Map<String, dynamic>>? _wsSub;

  @override
  FutureOr<MessagesUiState> build() async {
    // .ignore(): fire-and-forget Future'lar unhandled error olarak Riverpod
    // zone'una gitmez → AsyncError state set edilmez.
    _badgeSub = PushNotificationService.badgeRefreshNeeded.stream.listen((_) => _loadCounts().ignore());
    _fcmSub = PushNotificationService.notificationStream.stream.listen((_) => _loadCounts().ignore());
    _wsSub = ref.read(wsServiceProvider).messageStream.stream.listen((data) {
      if (data['type'] == 'message') _loadCounts().ignore();
    });

    ref.onDispose(() {
      _badgeSub?.cancel();
      _fcmSub?.cancel();
      _wsSub?.cancel();
    });

    final results = await Future.wait([
      ref.read(notificationServiceProvider).getUnreadNotifCount(),
      ref.read(notificationServiceProvider).getMessageRequests(),
    ]);
    return MessagesUiState(
      unreadNotifs: results[0] as int,
      requestCount: (results[1] as List).length,
    );
  }

  Future<void> _loadCounts() async {
    try {
      final results = await Future.wait([
        ref.read(notificationServiceProvider).getUnreadNotifCount(),
        ref.read(notificationServiceProvider).getMessageRequests(),
      ]);
      if (state.hasValue) {
        state = AsyncValue.data(state.value!.copyWith(
          unreadNotifs: results[0] as int,
          requestCount: (results[1] as List).length,
        ));
      }
    } catch (_) {}
  }

  Future<void> markAllRead() async {
    await ref.read(notificationServiceProvider).markAllRead();
    if (state.hasValue) {
      state = AsyncValue.data(state.value!.copyWith(unreadNotifs: 0));
      PushNotificationService.badgeRefreshNeeded.add(null);
    }
  }
}

final messagesScreenViewModelProvider = AutoDisposeAsyncNotifierProvider<MessagesScreenViewModel, MessagesUiState>(
  () => MessagesScreenViewModel(),
);

// ─── Messages Tab View Model ──────────────────────────────────────────────────

class ConversationsUiState {
  final List<dynamic> conversations;
  final bool loading;
  final bool hasError;
  final int? myUserId;

  const ConversationsUiState({
    this.conversations = const [],
    this.loading = true,
    this.hasError = false,
    this.myUserId,
  });

  ConversationsUiState copyWith({
    List<dynamic>? conversations,
    bool? loading,
    bool? hasError,
    int? myUserId,
  }) {
    return ConversationsUiState(
      conversations: conversations ?? this.conversations,
      loading: loading ?? this.loading,
      hasError: hasError ?? this.hasError,
      myUserId: myUserId ?? this.myUserId,
    );
  }
}

class MessagesTabViewModel extends AutoDisposeAsyncNotifier<ConversationsUiState> {
  CacheService get _cache => ref.read(cacheServiceProvider);

  // Conversation listesi ve thread içerikleri 7 gün tutulur.
  // WS olayları (_updateConversationInMemory, appendToCache vb.) veriyi canlı
  // tutuduğu için TTL yalnızca "uygulama kapalıyken" saklama süresidir.
  static const _kConvCacheTtl = Duration(days: 7);

  // İlk N konuşmayı açılışta arka planda ısıtır (offline erişim için).
  static const _kPreWarmCount = 5;
  StreamSubscription<Map<String, dynamic>>? _fcmSub;
  StreamSubscription<Map<String, dynamic>>? _wsSub;
  bool _loadInProgress = false;

  @override
  FutureOr<ConversationsUiState> build() {
    _fcmSub = PushNotificationService.notificationStream.stream.listen((_) => load(silent: true).ignore());
    _wsSub = ref.read(wsServiceProvider).messageStream.stream.listen((data) {
      final type = data['type'] as String?;
      if (type == 'connected') {
        // WS yeniden bağlandı: offline süreçte gelen mesajları yakala
        load(silent: true).ignore();
      } else if (type == 'message') {
        _updateConversationInMemory(data);
        PushNotificationService.badgeRefreshNeeded.add(null);
      }
    });

    ref.onDispose(() {
      _fcmSub?.cancel();
      _wsSub?.cancel();
    });

    final myUserId = StorageService.currentUserIdSync;

    final _msgKey = StorageService.cacheMessages;
    final result = _msgKey != null ? _cache.getWithStaleness(_msgKey) : null;
    final cached = result?.data;

    Future.microtask(() => load(silent: true));

    return ConversationsUiState(
      myUserId: myUserId,
      conversations: cached != null ? (cached as List) : [],
      loading: cached == null,
    );
  }

  Future<void> load({bool silent = false}) async {
    if (_loadInProgress || !state.hasValue) return;
    _loadInProgress = true;
    
    if (!silent) {
      state = AsyncValue.data(state.value!.copyWith(loading: true));
    }

    try {
      final data = await ref.read(notificationServiceProvider).getConversations();
      final _msgKey2 = StorageService.cacheMessages;
      if (_msgKey2 != null) await _cache.saveData(_msgKey2, data, ttl: _kConvCacheTtl);
      state = AsyncValue.data(state.value!.copyWith(
        conversations: data,
        loading: false,
        hasError: false,
        myUserId: state.value!.myUserId ?? StorageService.currentUserIdSync,
      ));
      _preWarmTopThreads(data);
    } catch (e) {
      state = AsyncValue.data(state.value!.copyWith(
        hasError: true,
        loading: false,
      ));
    } finally {
      _loadInProgress = false;
    }
  }

  void _updateConversationInMemory(Map<String, dynamic> data) {
    if (!state.hasValue) return;
    final currentState = state.value!;
    final senderId = data['sender_id'] as int?;
    final receiverId = data['receiver_id'] as int?;
    final createdAt = data['created_at'] as String?;
    final otherId = senderId == currentState.myUserId ? receiverId : senderId;

    if (otherId == null || currentState.myUserId == null) {
      load(silent: true);
      return;
    }

    final idx = currentState.conversations.indexWhere((c) => (c['user_id'] as int?) == otherId);
    if (idx < 0) {
      load(silent: true);
      return;
    }

    final updated = List<dynamic>.from(currentState.conversations);
    final conv = Map<String, dynamic>.from(updated[idx] as Map);
    
    final ct = data['content_type'] as String? ?? 'text';
    String lastMsg = (data['content'] as String?) ?? '';
    
    if (ct != 'text') {
      conv['last_message_type'] = ct; 
    } else {
      conv['last_message'] = lastMsg;
      conv['last_message_type'] = 'text';
    }
    
    conv['last_at'] = createdAt;
    if (senderId != currentState.myUserId) {
      conv['unread_count'] = ((conv['unread_count'] as int?) ?? 0) + 1;
    }
    updated..removeAt(idx)..insert(0, conv);
    state = AsyncValue.data(currentState.copyWith(conversations: updated));
    final _msgKey3 = StorageService.cacheMessages;
    if (_msgKey3 != null) _cache.saveData(_msgKey3, updated, ttl: _kConvCacheTtl).ignore();
  }

  /// İlk [_kPreWarmCount] konuşmayı arka planda cache'ler.
  /// Cache zaten doluysa [MessageRepository.preWarmThread] erken çıkar — 0 ağ isteği.
  void _preWarmTopThreads(List<dynamic> conversations) {
    final repo = ref.read(messageRepositoryProvider);
    final myId = StorageService.currentUserIdSync ?? 0;
    conversations
        .take(_kPreWarmCount)
        .map((c) => c['user_id'] as int?)
        .whereType<int>()
        .forEach((userId) => repo.preWarmThread(userId, myId).ignore());
  }

  /// Thread açılınca konuşma satırındaki okunmamış sayacını sıfırlar.
  void resetConversationUnread(int otherUserId) {
    if (!state.hasValue) return;
    final current = state.value!;
    final idx = current.conversations.indexWhere((c) => (c['user_id'] as int?) == otherUserId);
    if (idx < 0) return;
    final updated = List<dynamic>.from(current.conversations);
    final conv = Map<String, dynamic>.from(updated[idx] as Map);
    if ((conv['unread_count'] as int?) == 0) return;
    conv['unread_count'] = 0;
    updated[idx] = conv;
    state = AsyncValue.data(current.copyWith(conversations: updated));
    final key = StorageService.cacheMessages;
    if (key != null) _cache.saveData(key, updated, ttl: _kConvCacheTtl).ignore();
  }

  Future<bool> deleteConversation(int otherId) async {
    final ok = await ref.read(notificationServiceProvider).deleteConversation(otherId);
    if (ok && state.hasValue) {
      final updated = List<dynamic>.from(state.value!.conversations);
      updated.removeWhere((c) => (c['user_id'] as int?) == otherId);
      state = AsyncValue.data(state.value!.copyWith(conversations: updated));
    }
    return ok;
  }
}

final messagesTabViewModelProvider = AutoDisposeAsyncNotifierProvider<MessagesTabViewModel, ConversationsUiState>(
  () => MessagesTabViewModel(),
);

// ─── Notifications Tab View Model ─────────────────────────────────────────────

class NotificationsUiState {
  final List<dynamic> notifications;
  final bool loading;
  final bool hasError;

  const NotificationsUiState({
    this.notifications = const [],
    this.loading = true,
    this.hasError = false,
  });

  NotificationsUiState copyWith({
    List<dynamic>? notifications,
    bool? loading,
    bool? hasError,
  }) {
    return NotificationsUiState(
      notifications: notifications ?? this.notifications,
      loading: loading ?? this.loading,
      hasError: hasError ?? this.hasError,
    );
  }
}

class NotificationsTabViewModel extends AutoDisposeAsyncNotifier<NotificationsUiState> {
  CacheService get _cache => ref.read(cacheServiceProvider);

  StreamSubscription<Map<String, dynamic>>? _sub;
  StreamSubscription<Map<String, dynamic>>? _notifWsSub;

  @override
  FutureOr<NotificationsUiState> build() {
    // FCM / tap tabanlı yenileme (arka planda gelinen push)
    _sub = PushNotificationService.notificationStream.stream.listen((_) => load(silent: true).ignore());
    // Foreground WS bildirimi: optimistic prepend → arka planda tam yenileme
    _notifWsSub = ref.read(notifWsServiceProvider).messageStream.stream.listen((data) {
      final type = data['type'] as String?;
      if (type == 'connected') {
        // NotifWS yeniden bağlandı: offline süreçte gelen bildirimleri yakala
        load(silent: true).ignore();
      } else if (type == 'notification') {
        _prependNotification(data);
      }
    });
    ref.onDispose(() {
      _sub?.cancel();
      _notifWsSub?.cancel();
    });

    final _notifKey = StorageService.cacheNotifications;
    final result = _notifKey != null ? _cache.getWithStaleness(_notifKey) : null;
    final cached = result?.data;

    Future.microtask(() => load(silent: true));

    return NotificationsUiState(
      notifications: cached != null ? (cached as List) : [],
      loading: cached == null,
    );
  }

  Future<void> load({bool silent = false}) async {
    if (!state.hasValue) return;
    if (!silent) {
      state = AsyncValue.data(state.value!.copyWith(loading: true));
    }

    try {
      final data = await ref.read(notificationServiceProvider).getNotifications();
      final _notifKey2 = StorageService.cacheNotifications;
      if (_notifKey2 != null) await _cache.saveData(_notifKey2, data, ttl: const Duration(hours: 1));
      state = AsyncValue.data(state.value!.copyWith(
        notifications: data,
        loading: false,
        hasError: false,
      ));
    } catch (e) {
      state = AsyncValue.data(state.value!.copyWith(
        hasError: true,
        loading: false,
      ));
    }
  }

  /// WS bildirim gelince listeye anında ekle; arka planda tam yenileme de yap.
  void _prependNotification(Map<String, dynamic> data) {
    if (!state.hasValue) return;
    final current = state.value!;
    final notif = <String, dynamic>{
      'id': data['id'],
      'type': data['notif_type'] ?? '',
      'title': data['title'] ?? '',
      'body': data['body'],
      'related_id': data['related_id'],
      'is_read': false,
      'created_at': data['created_at'] ?? DateTime.now().toIso8601String(),
    };
    // Duplicate guard: aynı id zaten listede varsa ekleme.
    if (notif['id'] != null &&
        current.notifications.any((n) => (n as Map)['id'] == notif['id'])) return;
    final updated = [notif, ...current.notifications];
    state = AsyncValue.data(current.copyWith(notifications: updated));
    final key = StorageService.cacheNotifications;
    if (key != null) _cache.saveData(key, updated, ttl: const Duration(hours: 1)).ignore();
    // Arka planda tam yenileme: sırayı ve okunmuş durumları doğru al.
    load(silent: true).ignore();
  }

  void markAsRead(int index) {
    if (state.hasValue) {
      final updated = List<dynamic>.from(state.value!.notifications);
      if (index >= 0 && index < updated.length) {
        final notif = Map<String, dynamic>.from(updated[index] as Map);
        notif['is_read'] = true;
        updated[index] = notif;
        state = AsyncValue.data(state.value!.copyWith(notifications: updated));
        final _notifKey3 = StorageService.cacheNotifications;
        if (_notifKey3 != null) _cache.saveData(_notifKey3, updated, ttl: const Duration(hours: 1)).ignore();
      }
    }
  }
}

final notificationsTabViewModelProvider = AutoDisposeAsyncNotifierProvider<NotificationsTabViewModel, NotificationsUiState>(
  () => NotificationsTabViewModel(),
);

// ─── Requests Tab View Model ──────────────────────────────────────────────────

class RequestsTabViewModel extends AutoDisposeAsyncNotifier<ConversationsUiState> {
  CacheService get _cache => ref.read(cacheServiceProvider);

  StreamSubscription<Map<String, dynamic>>? _fcmSub;
  StreamSubscription<Map<String, dynamic>>? _wsSub;
  bool _loadInProgress = false;

  @override
  FutureOr<ConversationsUiState> build() {
    _fcmSub = PushNotificationService.notificationStream.stream.listen((_) => load(silent: true).ignore());
    _wsSub = ref.read(wsServiceProvider).messageStream.stream.listen((data) {
      if (data['type'] == 'message') load(silent: true).ignore();
    });
    ref.onDispose(() {
      _fcmSub?.cancel();
      _wsSub?.cancel();
    });

    final _reqKey = StorageService.cacheMessageRequests;
    final result = _reqKey != null ? _cache.getWithStaleness(_reqKey) : null;
    final cached = result?.data;

    Future.microtask(() => load(silent: true));

    return ConversationsUiState(
      conversations: cached != null ? (cached as List) : [],
      loading: cached == null,
    );
  }

  Future<void> load({bool silent = false}) async {
    if (_loadInProgress || !state.hasValue) return;
    _loadInProgress = true;
    if (!silent) {
      state = AsyncValue.data(state.value!.copyWith(loading: true));
    }
    try {
      final data = await ref.read(notificationServiceProvider).getMessageRequests();
      final _reqKey2 = StorageService.cacheMessageRequests;
      if (_reqKey2 != null) await _cache.saveData(_reqKey2, data, ttl: const Duration(hours: 1));
      state = AsyncValue.data(state.value!.copyWith(
        conversations: data,
        loading: false,
        hasError: false,
      ));
    } catch (e) {
      state = AsyncValue.data(state.value!.copyWith(
        hasError: true,
        loading: false,
      ));
    } finally {
      _loadInProgress = false;
    }
  }
}

final requestsTabViewModelProvider = AutoDisposeAsyncNotifierProvider<RequestsTabViewModel, ConversationsUiState>(
  () => RequestsTabViewModel(),
);
