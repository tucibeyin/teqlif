import 'dart:async';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../models/enums.dart';
import '../models/mass_notif_eligibility.dart';
import '../services/listing_service.dart';

class ListingDetailState {
  final int id;
  final ListingStatus status;
  final bool isLoading;
  final String? error;
  final bool isInitialized;
  final int cooldownSeconds;
  final bool isMassNotifSending;
  // Beğeni/favori state — ViewModel tek kaynak, View doğrudan mutate etmez
  final bool isLiked;
  final int likesCount;
  final bool likingInProgress;

  ListingDetailState({
    required this.id,
    this.status = ListingStatus.active,
    this.isLoading = false,
    this.error,
    this.isInitialized = false,
    this.cooldownSeconds = 0,
    this.isMassNotifSending = false,
    this.isLiked = false,
    this.likesCount = 0,
    this.likingInProgress = false,
  });

  ListingDetailState copyWith({
    ListingStatus? status,
    bool? isLoading,
    String? error,
    bool? isInitialized,
    int? cooldownSeconds,
    bool? isMassNotifSending,
    bool? isLiked,
    int? likesCount,
    bool? likingInProgress,
  }) {
    return ListingDetailState(
      id: id,
      status: status ?? this.status,
      isLoading: isLoading ?? this.isLoading,
      error: error,
      isInitialized: isInitialized ?? this.isInitialized,
      cooldownSeconds: cooldownSeconds ?? this.cooldownSeconds,
      isMassNotifSending: isMassNotifSending ?? this.isMassNotifSending,
      isLiked: isLiked ?? this.isLiked,
      likesCount: likesCount ?? this.likesCount,
      likingInProgress: likingInProgress ?? this.likingInProgress,
    );
  }

  // isInitialized guard: ilk frame'de default active state ile yanlış karar verilmesini önler
  bool get canReceiveOffers => isInitialized && status == ListingStatus.active;
  bool get isPassive => isInitialized && status == ListingStatus.passive;
  bool get isSold => isInitialized && status == ListingStatus.sold;

  MassNotifEligibility get massNotifEligibility {
    if (!isInitialized || status != ListingStatus.active) {
      return const MassNotifUnavailable(MassNotifUnavailableReason.listingNotActive);
    }
    if (cooldownSeconds > 0) {
      return MassNotifCooldownActive(cooldownSeconds);
    }
    return const MassNotifAvailable();
  }
}

class ListingDetailNotifier extends StateNotifier<ListingDetailState> {
  final ListingService _listingService;
  ListingDetailNotifier(int listingId, this._listingService) : super(ListingDetailState(id: listingId));

  Timer? _cooldownTimer;

  @override
  void dispose() {
    _cooldownTimer?.cancel();
    super.dispose();
  }

  /// İlan verisiyle state'i günceller. Beğeni uçuştaysa like/count alanlarını ezme.
  void initFromData(Map<String, dynamic> data) {
    state = state.copyWith(
      status: ListingStatusExtension.fromJson(data),
      isInitialized: true,
      // likingInProgress iken stale network verisi beğeni state'ini ezmez
      isLiked: state.likingInProgress
          ? null
          : (data['is_liked'] as bool? ?? data['is_favorited'] as bool? ?? state.isLiked),
      likesCount: state.likingInProgress
          ? null
          : (data['likes_count'] as int? ?? state.likesCount),
    );
  }

  /// Optimistic beğeni toggle. Başarısız olursa önceki state'e döner.
  /// Çakışan çağrıları (hızlı çift tap) önlemek için guard var.
  Future<void> toggleLike() async {
    if (state.likingInProgress) return;
    final prevLiked = state.isLiked;
    final prevCount = state.likesCount;
    state = state.copyWith(
      likingInProgress: true,
      isLiked: !prevLiked,
      likesCount: prevLiked ? prevCount - 1 : prevCount + 1,
    );
    try {
      final result = await _listingService.toggleFavoriteAndLike(state.id, prevLiked);
      final confirmedLiked = result['is_liked'] as bool? ?? result['is_favorited'] as bool? ?? !prevLiked;
      final confirmedCount = result['likes_count'] as int? ?? state.likesCount;
      state = state.copyWith(
        likingInProgress: false,
        isLiked: confirmedLiked,
        likesCount: confirmedCount,
      );
    } catch (e) {
      state = state.copyWith(
        likingInProgress: false,
        isLiked: prevLiked,
        likesCount: prevCount,
      );
      rethrow;
    }
  }

  Future<void> refreshStatus() async {
    state = state.copyWith(isLoading: true, error: null);
    try {
      final data = await _listingService.getListingById(state.id);
      if (data != null) {
        initFromData(data);
        state = state.copyWith(isLoading: false);
      } else {
        state = state.copyWith(isLoading: false, error: "Listing not found");
      }
    } catch (e) {
      state = state.copyWith(isLoading: false, error: e.toString());
    }
  }

  void setStatus(ListingStatus newStatus) {
    state = state.copyWith(status: newStatus);
  }

  void setSending(bool sending) {
    state = state.copyWith(isMassNotifSending: sending);
  }

  /// Cooldown'u başlatır ve her saniye state'i günceller.
  void startCooldown(int seconds) {
    _cooldownTimer?.cancel();
    state = state.copyWith(cooldownSeconds: seconds, isMassNotifSending: false);
    if (seconds <= 0) return;
    _cooldownTimer = Timer.periodic(const Duration(seconds: 1), (_) {
      final remaining = state.cooldownSeconds - 1;
      if (remaining <= 0) {
        _cooldownTimer?.cancel();
        state = state.copyWith(cooldownSeconds: 0);
      } else {
        state = state.copyWith(cooldownSeconds: remaining);
      }
    });
  }

  void clearCooldown() {
    _cooldownTimer?.cancel();
    state = state.copyWith(cooldownSeconds: 0);
  }
}

final listingDetailProvider =
    StateNotifierProvider.family.autoDispose<ListingDetailNotifier, ListingDetailState, int>(
  (ref, id) => ListingDetailNotifier(id, ref.watch(listingServiceProvider)),
);
