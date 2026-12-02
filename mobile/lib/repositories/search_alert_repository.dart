import 'dart:convert';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:http/http.dart' as http;
import '../core/network/api_client.dart';
import '../services/api_service.dart';
import '../services/cache_service.dart';
import '../services/storage_service.dart';

class SearchAlertItem {
  final int id;
  final String? name;
  final String? category;
  final String? query;
  final double? maxPrice;
  final String? createdAt;

  const SearchAlertItem({
    required this.id,
    this.name,
    this.category,
    this.query,
    this.maxPrice,
    this.createdAt,
  });

  factory SearchAlertItem.fromJson(Map<String, dynamic> j) => SearchAlertItem(
        id: j['id'] as int,
        name: j['name'] as String?,
        category: j['category'] as String?,
        query: j['query'] as String?,
        maxPrice: (j['max_price'] as num?)?.toDouble(),
        createdAt: j['created_at'] as String?,
      );
}

class SearchAlertRepository {
  final ApiClient _client;
  final ApiService _api;
  final CacheService _cache;

  SearchAlertRepository(this._client, this._api, this._cache);

  String get _baseUrl => '${_client.config.baseUrl}/search-alerts';

  Stream<List<SearchAlertItem>> getAlerts() => _api.get<List<SearchAlertItem>>(
        url: _baseUrl,
        cacheKey: StorageService.cacheSearchAlerts,
        fromJson: (raw) => (raw as List)
            .cast<Map<String, dynamic>>()
            .map(SearchAlertItem.fromJson)
            .toList(),
        cacheTtl: const Duration(minutes: 5),
      );

  Future<void> renameAlert(int id, String? name) async {
    final token = await StorageService.getToken();
    final headers = await _client.buildApiHeaders(token, json: true);
    await _client.call(
      () => http.patch(
        Uri.parse('$_baseUrl/$id'),
        headers: headers,
        body: jsonEncode({'name': name}),
      ),
    );
    _invalidateCache();
  }

  Future<void> deleteAlert(int id) async {
    final token = await StorageService.getToken();
    final headers = await _client.buildApiHeaders(token, json: true);
    await _client.call(
      () => http.delete(Uri.parse('$_baseUrl/$id'), headers: headers),
    );
    _invalidateCache();
  }

  void _invalidateCache() {
    final key = StorageService.cacheSearchAlerts;
    if (key != null) _cache.clearData(key);
  }
}

final searchAlertRepositoryProvider = Provider<SearchAlertRepository>(
  (ref) => SearchAlertRepository(
    ref.watch(apiClientProvider),
    ref.watch(apiServiceProvider),
    ref.watch(cacheServiceProvider),
  ),
);
