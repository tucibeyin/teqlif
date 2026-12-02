import 'dart:async';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../repositories/search_alert_repository.dart';

class SearchAlertSettingsState {
  final List<SearchAlertItem> alerts;
  final String searchQuery;

  const SearchAlertSettingsState({
    this.alerts = const [],
    this.searchQuery = '',
  });

  List<SearchAlertItem> get filtered {
    if (searchQuery.isEmpty) return alerts;
    final q = searchQuery.toLowerCase();
    return alerts.where((a) {
      final inName = (a.name ?? '').toLowerCase().contains(q);
      final inQuery = (a.query ?? '').toLowerCase().contains(q);
      final inCategory = (a.category ?? '').toLowerCase().contains(q);
      return inName || inQuery || inCategory;
    }).toList();
  }

  SearchAlertSettingsState copyWith({
    List<SearchAlertItem>? alerts,
    String? searchQuery,
  }) =>
      SearchAlertSettingsState(
        alerts: alerts ?? this.alerts,
        searchQuery: searchQuery ?? this.searchQuery,
      );
}

class SearchAlertSettingsViewModel
    extends AutoDisposeAsyncNotifier<SearchAlertSettingsState> {
  StreamSubscription<List<SearchAlertItem>>? _sub;

  @override
  FutureOr<SearchAlertSettingsState> build() {
    final repo = ref.read(searchAlertRepositoryProvider);
    _sub?.cancel();
    _sub = repo.getAlerts().listen(
      (alerts) {
        if (state.hasValue) {
          state = AsyncValue.data(
            state.value!.copyWith(alerts: alerts),
          );
        }
      },
      onError: (_) {},
    );
    ref.onDispose(() => _sub?.cancel());
    return const SearchAlertSettingsState();
  }

  void setSearchQuery(String q) {
    final current = state.value;
    if (current == null) return;
    state = AsyncValue.data(current.copyWith(searchQuery: q));
  }

  Future<void> renameAlert(int id, String? name) async {
    final current = state.value;
    if (current == null) return;
    // Optimistic update
    final updated = current.alerts.map((a) {
      return a.id == id
          ? SearchAlertItem(
              id: a.id,
              name: name?.trim().isEmpty == true ? null : name?.trim(),
              category: a.category,
              query: a.query,
              maxPrice: a.maxPrice,
              createdAt: a.createdAt,
            )
          : a;
    }).toList();
    state = AsyncValue.data(current.copyWith(alerts: updated));
    try {
      await ref.read(searchAlertRepositoryProvider).renameAlert(
            id,
            name?.trim().isEmpty == true ? null : name?.trim(),
          );
    } catch (_) {
      state = AsyncValue.data(current);
    }
  }

  Future<void> deleteAlert(int id) async {
    final current = state.value;
    if (current == null) return;
    // Optimistic update
    final updated = current.alerts.where((a) => a.id != id).toList();
    state = AsyncValue.data(current.copyWith(alerts: updated));
    try {
      await ref.read(searchAlertRepositoryProvider).deleteAlert(id);
    } catch (_) {
      state = AsyncValue.data(current);
    }
  }
}

final searchAlertSettingsProvider = AsyncNotifierProvider.autoDispose<
    SearchAlertSettingsViewModel, SearchAlertSettingsState>(
  () => SearchAlertSettingsViewModel(),
);
