import 'package:flutter/foundation.dart';
import 'dart:async';
import 'dart:convert';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:http/http.dart' as http;

import '../../../core/network/api_client.dart';
import '../../../models/stream.dart';
import '../../../repositories/search_repository.dart';
import '../../../services/analytics_service.dart';
import '../../../services/api_service.dart';
import '../../../services/search_history_service.dart';
import '../../../services/storage_service.dart';
import '../../../services/stream_service.dart';

class SearchState {
  // Search data
  final String query;
  final bool hasQuery;
  final bool isSearching;
  final bool isSemanticSearch;
  final bool showAllUsers;
  final bool isAlertCreating;
  final List<Map<String, dynamic>> userResults;
  final List<Map<String, dynamic>> listingResults;
  final List<StreamOut> streamResults;

  // Explore data
  final bool exploreLoading;
  final bool exploreNetworkError;
  final bool isLoggedIn;
  final List<dynamic> exploreListings; // For You feed — yatay scroll
  final List<dynamic> allPersonalizedListings; // Personalized feed tam buffer (100 ilan)
  final List<dynamic> recentListings; // Görünen dilim (client-side windowing)
  final List<StreamOut> exploreStreams;
  final List<Map<String, dynamic>> suggestedSellers;
  final List<Map<String, dynamic>> suggestedStreamers;

  // Pagination for Explore
  final int forYouPage;
  final bool forYouExhausted;
  final bool forYouLoadingMore;
  final int recentPage;
  final bool recentExhausted;
  final bool recentLoadingMore;
  final Set<int> forYouIds;

  // Search history
  final List<String> searchHistory;

  const SearchState({
    this.query = '',
    this.hasQuery = false,
    this.isSearching = false,
    this.isSemanticSearch = false,
    this.showAllUsers = false,
    this.isAlertCreating = false,
    this.userResults = const [],
    this.listingResults = const [],
    this.streamResults = const [],
    this.exploreLoading = true,
    this.exploreNetworkError = false,
    this.isLoggedIn = false,
    this.exploreListings = const [],
    this.allPersonalizedListings = const [],
    this.recentListings = const [],
    this.exploreStreams = const [],
    this.suggestedSellers = const [],
    this.suggestedStreamers = const [],
    this.forYouPage = 0,
    this.forYouExhausted = false,
    this.forYouLoadingMore = false,
    this.recentPage = 0,
    this.recentExhausted = false,
    this.recentLoadingMore = false,
    this.forYouIds = const {},
    this.searchHistory = const [],
  });

  SearchState copyWith({
    String? query,
    bool? hasQuery,
    bool? isSearching,
    bool? isSemanticSearch,
    bool? showAllUsers,
    bool? isAlertCreating,
    List<Map<String, dynamic>>? userResults,
    List<Map<String, dynamic>>? listingResults,
    List<StreamOut>? streamResults,
    bool? exploreLoading,
    bool? exploreNetworkError,
    bool? isLoggedIn,
    List<dynamic>? exploreListings,
    List<dynamic>? allPersonalizedListings,
    List<dynamic>? recentListings,
    List<StreamOut>? exploreStreams,
    List<Map<String, dynamic>>? suggestedSellers,
    List<Map<String, dynamic>>? suggestedStreamers,
    int? forYouPage,
    bool? forYouExhausted,
    bool? forYouLoadingMore,
    int? recentPage,
    bool? recentExhausted,
    bool? recentLoadingMore,
    Set<int>? forYouIds,
    List<String>? searchHistory,
  }) {
    return SearchState(
      query: query ?? this.query,
      hasQuery: hasQuery ?? this.hasQuery,
      isSearching: isSearching ?? this.isSearching,
      isSemanticSearch: isSemanticSearch ?? this.isSemanticSearch,
      showAllUsers: showAllUsers ?? this.showAllUsers,
      isAlertCreating: isAlertCreating ?? this.isAlertCreating,
      userResults: userResults ?? this.userResults,
      listingResults: listingResults ?? this.listingResults,
      streamResults: streamResults ?? this.streamResults,
      exploreLoading: exploreLoading ?? this.exploreLoading,
      exploreNetworkError: exploreNetworkError ?? this.exploreNetworkError,
      isLoggedIn: isLoggedIn ?? this.isLoggedIn,
      exploreListings: exploreListings ?? this.exploreListings,
      allPersonalizedListings: allPersonalizedListings ?? this.allPersonalizedListings,
      recentListings: recentListings ?? this.recentListings,
      exploreStreams: exploreStreams ?? this.exploreStreams,
      suggestedSellers: suggestedSellers ?? this.suggestedSellers,
      suggestedStreamers: suggestedStreamers ?? this.suggestedStreamers,
      forYouPage: forYouPage ?? this.forYouPage,
      forYouExhausted: forYouExhausted ?? this.forYouExhausted,
      forYouLoadingMore: forYouLoadingMore ?? this.forYouLoadingMore,
      recentPage: recentPage ?? this.recentPage,
      recentExhausted: recentExhausted ?? this.recentExhausted,
      recentLoadingMore: recentLoadingMore ?? this.recentLoadingMore,
      forYouIds: forYouIds ?? this.forYouIds,
      searchHistory: searchHistory ?? this.searchHistory,
    );
  }
}

class SearchViewModel extends AutoDisposeAsyncNotifier<SearchState> {
  StreamSubscription<List<StreamOut>>? _streamsSub;
  Timer? _streamsTimer;
  int _searchToken = 0;
  String? _myUsername;

  static const int _kPersonalizedChunkSize = 12;
  static const Duration _kStreamsPollInterval = Duration(seconds: 30);

  @override
  FutureOr<SearchState> build() async {
    ref.onDispose(() {
      _streamsSub?.cancel();
      _streamsTimer?.cancel();
    });

    debugPrint('[SearchVM] build() start');
    final token = await StorageService.getToken();
    debugPrint('[SearchVM] build() getToken done | loggedIn=${token != null}');
    final loggedIn = token != null;
    if (loggedIn) {
      // getUserInfo() iOS Keychain'de askıda kalabilir; build() bloke etmemeli.
      StorageService.getUserInfo().then((userInfo) {
        _myUsername = userInfo?['username'] as String?;
        debugPrint('[SearchVM] getUserInfo done | username=$_myUsername');
      }).catchError((e) => debugPrint('[SearchVM] getUserInfo error: $e'));
    }

    debugPrint('[SearchVM] build() scheduling _loadExplore microtask');
    Future.microtask(() => _loadExplore());

    debugPrint('[SearchVM] build() awaiting history');
    final history = await SearchHistoryService.getHistory();
    debugPrint('[SearchVM] build() history done | count=${history.length}');
    // _loadExplore() microtask build() beklerken tamamlanmış olabilir; o zaman
    // exploreLoading zaten false'tur — üzerine true yazarak spinner'ı geri getirme.
    final alreadyLoaded = state.valueOrNull?.exploreLoading == false;
    debugPrint('[SearchVM] build() return | alreadyLoaded=$alreadyLoaded');
    return SearchState(isLoggedIn: loggedIn, exploreLoading: !alreadyLoaded, searchHistory: history);
  }

  // --- Explore Load Methods ---
  Future<void> _loadExplore({bool bypassCache = false}) async {
    debugPrint('[SearchVM] _loadExplore start | bypassCache=$bypassCache');
    state = AsyncValue.data(state.value?.copyWith(
      exploreLoading: true,
      exploreNetworkError: false,
      forYouPage: 0,
      forYouExhausted: false,
    ) ?? const SearchState(exploreLoading: true));

    final token = await StorageService.getToken();
    final loggedIn = token != null;
    debugPrint('[SearchVM] _loadExplore loggedIn=$loggedIn');
    state = AsyncValue.data(state.value!.copyWith(isLoggedIn: loggedIn));

    bool firstDataArrived = false;
    void maybeStopLoading() {
      if (!firstDataArrived) {
        firstDataArrived = true;
        final current = state.value;
        if (current != null) {
          state = AsyncValue.data(current.copyWith(exploreLoading: false));
        }
      }
    }

    _loadExploreStreams(bypassCache, maybeStopLoading);

    _loadExploreForYou(
      loggedIn: loggedIn,
      bypassCache: bypassCache,
      onData: maybeStopLoading,
    );

    if (loggedIn) {
      _loadSuggestedSellers();
      ref.read(streamServiceProvider).getSuggestedStreamers().then((streamers) {
        final current = state.value;
        if (current != null) {
          state = AsyncValue.data(current.copyWith(suggestedStreamers: streamers));
        }
      });
      _loadExploreRecent(bypassCache: bypassCache, onData: maybeStopLoading);
    } else {
      maybeStopLoading();
    }
  }

  Future<void> refreshExplore({bool bypassCache = true}) async {
    final current = state.value;
    final token = await StorageService.getToken();
    final loggedIn = token != null;
    
    // Eğer veriler boşsa fallback olarak tam yükleme yap
    if (current == null || 
        (loggedIn && current.exploreListings.isEmpty) || 
        (!loggedIn && current.recentListings.isEmpty)) {
      _loadExplore(bypassCache: bypassCache);
      return;
    }
    
    // Canlı yayınları ve önerilen satıcıları asenkron olarak arka planda yenile
    _loadExploreStreams(bypassCache, () {});
    if (loggedIn) {
      _loadSuggestedSellers();
      ref.read(streamServiceProvider).getSuggestedStreamers().then((streamers) {
        final current = state.value;
        if (current != null) {
          state = AsyncValue.data(current.copyWith(suggestedStreamers: streamers));
        }
      });
      // Personalized grid: SWR ile yenile (stale briefly → taze)
      _loadExploreRecent(bypassCache: false, onData: () {});
    }

    try {
      if (loggedIn) {
        // 1. Delta Fetching: For-You Feed (Giriş yapmış kullanıcılar)
        final sinceId = current.exploreListings.first['id'];
        final resp = await http.get(Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/feed/for-you?since_id=$sinceId'), headers: {
          'Authorization': 'Bearer $token',
        });
        
        if (resp.statusCode == 200) {
          final parsed = jsonDecode(resp.body);
          final delta = parsed is List ? parsed : parsed['listings'] ?? [];
          if (delta.isNotEmpty) {
            final existingIds = state.value!.exploreListings.map((e) => e['id']).toSet();
            final uniqueDelta = (delta as List).where((e) => !existingIds.contains(e['id'])).toList();
            if (uniqueDelta.isNotEmpty) {
              state = AsyncValue.data(state.value!.copyWith(
                exploreListings: [...uniqueDelta, ...state.value!.exploreListings],
              ));
            }
          }
        } else {
           _loadExplore(bypassCache: bypassCache);
        }
      } else {
        // 2. Delta Fetching: Recent Feed (Misafir kullanıcılar)
        final sinceId = current.recentListings.first['id'];
        final resp = await http.get(Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/feed/recent?since_id=$sinceId'));
        
        if (resp.statusCode == 200) {
          final parsed = jsonDecode(resp.body);
          final delta = parsed is List ? parsed : parsed['listings'] ?? [];
          if (delta.isNotEmpty) {
            // Yeni ilanları listenin en üstüne ekle (prepend)
            state = AsyncValue.data(state.value!.copyWith(
              recentListings: [...delta, ...state.value!.recentListings],
            ));
          }
        } else {
           _loadExplore(bypassCache: bypassCache);
        }
      }
    } catch (e) {
      // Herhangi bir ağ hatasında tam yüklemeye fallback yap
      _loadExplore(bypassCache: bypassCache);
    }
  }

  List<StreamOut> _filterMyStream(List<StreamOut> streams) {
    if (_myUsername == null || _myUsername!.isEmpty) return streams;
    return streams.where((s) => s.host.username != _myUsername).toList();
  }

  void _loadExploreStreams(bool bypassCache, void Function() onData) {
    _streamsSub?.cancel();
    _streamsSub = ref.read(streamServiceProvider).getActiveStreamsStream(bypassCache: bypassCache).listen((streams) {
      final current = state.value;
      if (current != null) {
        state = AsyncValue.data(current.copyWith(exploreStreams: _filterMyStream(streams).take(4).toList()));
      }
      onData();
    }, onError: (_) => onData(), onDone: onData);

    _streamsTimer?.cancel();
    _streamsTimer = Timer.periodic(_kStreamsPollInterval, (_) {
      ref.read(streamServiceProvider).getActiveStreams().then((streams) {
        final current = state.value;
        if (current != null) {
          state = AsyncValue.data(current.copyWith(exploreStreams: _filterMyStream(streams).take(4).toList()));
        }
      }).catchError((_) {});
    });
  }

  Future<void> _loadSuggestedSellers() async {
    try {
      final token = await StorageService.getToken();
      if (token == null) return;
      final resp = await http.get(
        Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/users/suggested-sellers'),
        headers: {'Authorization': 'Bearer $token'},
      ).timeout(const Duration(seconds: 5));
      
      if (resp.statusCode == 200) {
        final data = jsonDecode(resp.body) as List;
        final current = state.value;
        if (current != null) {
          state = AsyncValue.data(current.copyWith(suggestedSellers: data.cast<Map<String, dynamic>>()));
        }
      }
    } catch (_) {}
  }

  void _loadExploreForYou({
    required bool loggedIn,
    required bool bypassCache,
    required void Function() onData,
  }) {
    final url = loggedIn ? '${ref.read(apiClientProvider).config.baseUrl}/feed/for-you?page=0' : '${ref.read(apiClientProvider).config.baseUrl}/listings';
    final cacheKey = loggedIn ? 'explore_for_you' : 'explore_listings';
    final ttl = const Duration(minutes: 10);

    debugPrint('[SearchVM] _loadExploreForYou → GET $url');
    ref.read(apiServiceProvider).get<List<dynamic>>(
      url: url,
      cacheKey: cacheKey,
      cacheTtl: ttl,
      bypassCache: bypassCache,
      fromJson: (raw) => raw as List,
    ).listen((data) {
      debugPrint('[SearchVM] _loadExploreForYou onData | count=${data.length}');
      final current = state.value;
      if (current == null) return;

      final ids = data
          .whereType<Map<String, dynamic>>()
          .map((e) => e['id'])
          .whereType<int>()
          .toSet();

      final updatedIds = Set<int>.from(current.forYouIds)..addAll(ids);
      
      state = AsyncValue.data(current.copyWith(
        exploreListings: data,
        forYouIds: updatedIds,
        forYouPage: loggedIn ? 1 : current.forYouPage,
        forYouExhausted: loggedIn ? data.length < 20 : current.forYouExhausted,
      ));

      if (loggedIn && ids.isNotEmpty) {
        ref.read(analyticsServiceProvider).logListingImpressions(
          listingIds: ids.take(10).toList(),
          section: 'for_you',
        );
      }
      onData();
    }, onError: (_) {
      final current = state.value;
      if (current != null) {
        state = AsyncValue.data(current.copyWith(exploreNetworkError: true));
      }
      onData();
    }, onDone: onData);
  }

  void _loadExploreRecent({
    required bool bypassCache,
    required void Function() onData,
  }) {
    final isLoggedIn = state.value?.isLoggedIn == true;
    final url = isLoggedIn
        ? '${ref.read(apiClientProvider).config.baseUrl}/feed/personalized?limit=100'
        : '${ref.read(apiClientProvider).config.baseUrl}/feed/recent?page=0';
    final cacheKey = isLoggedIn ? 'explore_personalized_feed' : 'explore_recent_feed';
    final ttl = isLoggedIn
        ? const Duration(minutes: 15) // Backend Redis affinity TTL ile senkron
        : const Duration(minutes: 10);

    ref.read(apiServiceProvider).get<List<dynamic>>(
      url: url,
      cacheKey: cacheKey,
      cacheTtl: ttl,
      bypassCache: isLoggedIn ? false : bypassCache, // Logged-in her zaman SWR
      fromJson: (raw) => raw as List,
    ).listen((allItems) {
      final current = state.value;
      if (current == null) return;

      if (isLoggedIn) {
        final initialSlice = allItems.take(_kPersonalizedChunkSize).toList();
        state = AsyncValue.data(current.copyWith(
          allPersonalizedListings: allItems,
          recentListings: initialSlice,
          recentPage: 1,
          recentExhausted: allItems.length <= _kPersonalizedChunkSize,
        ));
        final ids = initialSlice
            .whereType<Map<String, dynamic>>()
            .map((e) => e['id'])
            .whereType<int>()
            .take(10)
            .toList();
        if (ids.isNotEmpty) {
          ref.read(analyticsServiceProvider).logListingImpressions(
            listingIds: ids,
            section: 'personalized_grid',
          );
        }
      } else {
        state = AsyncValue.data(current.copyWith(
          recentListings: allItems,
          recentPage: 1,
          recentExhausted: allItems.length < 20,
        ));
        final ids = allItems
            .whereType<Map<String, dynamic>>()
            .map((e) => e['id'])
            .whereType<int>()
            .take(10)
            .toList();
        if (ids.isNotEmpty) {
          ref.read(analyticsServiceProvider).logListingImpressions(
            listingIds: ids,
            section: 'recent',
          );
        }
      }
      onData();
    }, onError: (_) {
      final current = state.value;
      if (current != null) {
        state = AsyncValue.data(current.copyWith(exploreNetworkError: true));
      }
      onData();
    }, onDone: onData);
  }

  Future<void> loadMoreRecentListings() async {
    final current = state.value;
    if (current == null || current.recentExhausted || current.recentLoadingMore || current.hasQuery) return;

    if (current.isLoggedIn) {
      // Client-side windowing — buffer bellekte, API çağrısı yok
      final all = current.allPersonalizedListings;
      final nextCount = current.recentPage * _kPersonalizedChunkSize;
      if (nextCount >= all.length) {
        state = AsyncValue.data(current.copyWith(recentExhausted: true));
        return;
      }
      final nextSlice = all.take(nextCount + _kPersonalizedChunkSize).toList();
      state = AsyncValue.data(current.copyWith(
        recentListings: nextSlice,
        recentPage: current.recentPage + 1,
        recentExhausted: nextSlice.length >= all.length,
      ));
      return;
    }

    // Misafir kullanıcı — /feed/recent API sayfalama
    state = AsyncValue.data(current.copyWith(recentLoadingMore: true));
    try {
      final page = await ref.read(searchRepositoryProvider).loadMoreRecent(
        page:       current.recentPage,
        excludeIds: current.forYouIds,
      );

      final newState = state.value;
      if (newState == null) return;

      state = AsyncValue.data(newState.copyWith(
        recentListings:    [...newState.recentListings, ...page.listings],
        recentPage:        newState.recentPage + 1,
        recentExhausted:   page.exhausted,
        recentLoadingMore: false,
      ));
    } catch (_) {
      final newState = state.value;
      if (newState != null) {
        state = AsyncValue.data(newState.copyWith(recentLoadingMore: false));
      }
    }
  }

  Future<void> loadMoreForYou() async {
    final current = state.value;
    if (current == null || !current.isLoggedIn || current.forYouExhausted || current.forYouLoadingMore || current.hasQuery) {
      return;
    }
    
    state = AsyncValue.data(current.copyWith(forYouLoadingMore: true));
    try {
      final page = await ref.read(searchRepositoryProvider).loadMoreForYou(
        page: current.forYouPage,
      );

      final newState = state.value;
      if (newState == null) return;

      final existingIds = newState.exploreListings.map((e) => e['id']).toSet();
      final unique      = page.listings.where((e) => !existingIds.contains(e['id'])).toList();
      state = AsyncValue.data(newState.copyWith(
        exploreListings:   [...newState.exploreListings, ...unique],
        forYouPage:        newState.forYouPage + 1,
        forYouExhausted:   page.exhausted,
        forYouLoadingMore: false,
      ));
    } catch (_) {
      final newState = state.value;
      if (newState != null) {
        state = AsyncValue.data(newState.copyWith(forYouLoadingMore: false));
      }
    }
  }

  // --- Search Methods ---
  void onQueryChanged(String query) {
    if (query.isEmpty) {
      final current = state.value;
      if (current != null) {
        state = AsyncValue.data(current.copyWith(
          query: '',
          hasQuery: false,
          userResults: [],
          listingResults: [],
          streamResults: [],
          isSemanticSearch: false,
          showAllUsers: false,
        ));
      }
      return;
    }
    
    final current = state.value;
    if (current != null) {
      state = AsyncValue.data(current.copyWith(
        query: query,
        hasQuery: true,
      ));
    }
  }

  Future<void> search(String query) async {
    final myToken = ++_searchToken;
    final current = state.value;
    if (current != null) {
      state = AsyncValue.data(current.copyWith(isSearching: true));
    }

    try {
      final token = await StorageService.getToken();
      final headers = token != null ? {'Authorization': 'Bearer $token'} : <String, String>{};
      final resp = await http.get(
        Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/search/all').replace(queryParameters: {'q': query}),
        headers: headers,
      );

      if (myToken != _searchToken) return;

      final newState = state.value;
      if (newState == null) return;

      if (resp.statusCode != 200) {
        state = AsyncValue.data(newState.copyWith(isSearching: false));
        return;
      }

      final data = jsonDecode(resp.body) as Map<String, dynamic>;
      final listingResults = (data['listings'] as List).cast<Map<String, dynamic>>();
      final userResults = (data['users'] as List).cast<Map<String, dynamic>>();
      final streamResults = (data['streams'] as List)
          .map((s) => StreamOut.fromJson(s as Map<String, dynamic>))
          .toList();

      final resultCount = listingResults.length + userResults.length + streamResults.length;

      state = AsyncValue.data(newState.copyWith(
        userResults: userResults,
        listingResults: listingResults,
        streamResults: streamResults,
        isSemanticSearch: data['search_type'] == 'semantic',
        showAllUsers: false,
        isSearching: false,
      ));

      // Başarılı arama → geçmişe ekle
      await SearchHistoryService.addEntry(query);
      final latestState = state.value;
      if (latestState != null) {
        state = AsyncValue.data(latestState.copyWith(
          searchHistory: await SearchHistoryService.getHistory(),
        ));
      }

      ref.read(analyticsServiceProvider).trackSearch(query: query, resultCount: resultCount);
      if (resultCount == 0) {
        ref.read(analyticsServiceProvider).trackEvent('search_no_results', {'query': query});
      }
    } catch (_) {
      if (myToken == _searchToken) {
        final newState = state.value;
        if (newState != null) {
          state = AsyncValue.data(newState.copyWith(isSearching: false));
        }
      }
    }
  }

  void setShowAllUsers(bool show) {
    final current = state.value;
    if (current != null) {
      state = AsyncValue.data(current.copyWith(showAllUsers: show));
    }
  }

  Future<void> removeHistoryEntry(String query) async {
    await SearchHistoryService.removeEntry(query);
    final current = state.value;
    if (current != null) {
      state = AsyncValue.data(current.copyWith(
        searchHistory: await SearchHistoryService.getHistory(),
      ));
    }
  }

  Future<void> clearHistory() async {
    await SearchHistoryService.clearAll();
    final current = state.value;
    if (current != null) {
      state = AsyncValue.data(current.copyWith(searchHistory: const []));
    }
  }

  Future<bool> createSearchAlert(String query) async {
    final current = state.value;
    if (current != null) {
      state = AsyncValue.data(current.copyWith(isAlertCreating: true));
    }
    bool success = false;
    try {
      final token = await StorageService.getToken();
      final resp = await http.post(
        Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/search-alerts'),
        headers: {
          'Authorization': 'Bearer $token',
          'Content-Type': 'application/json',
        },
        body: jsonEncode({'query': query}),
      );
      success = (resp.statusCode == 201);
    } catch (_) {
      success = false;
    } finally {
      final newState = state.value;
      if (newState != null) {
        state = AsyncValue.data(newState.copyWith(isAlertCreating: false));
      }
    }
    return success;
  }

  Future<void> markNotInterested(int listingId, String section) async {
    try {
      final token = await StorageService.getToken();
      if (token == null) return;
      final resp = await http.post(
        Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/feed/not-interested/$listingId'),
        headers: {'Authorization': 'Bearer $token'},
      );
      if (resp.statusCode == 204) {
        final current = state.value;
        if (current == null) return;

        if (section == 'for_you') {
          final nForYou = List<dynamic>.from(current.exploreListings)..removeWhere((e) => (e as Map)['id'] == listingId);
          final nIds = Set<int>.from(current.forYouIds)..remove(listingId);
          state = AsyncValue.data(current.copyWith(
            exploreListings: nForYou,
            forYouIds: nIds,
          ));
        } else {
          final nRecent = List<dynamic>.from(current.recentListings)..removeWhere((e) => (e as Map)['id'] == listingId);
          state = AsyncValue.data(current.copyWith(recentListings: nRecent));
        }
      }
    } catch (_) {}
  }
}

final searchViewModelProvider =
    AsyncNotifierProvider.autoDispose<SearchViewModel, SearchState>(() {
  return SearchViewModel();
});
