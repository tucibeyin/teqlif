import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../core/user_tier.dart';
import '../../models/subscription_plan.dart';

@immutable
class SubscriptionSheetState {
  final String selectedTier;
  final String selectedPlanId;
  final String? currentUserType;
  final String? activePlanId;

  const SubscriptionSheetState({
    required this.selectedTier,
    required this.selectedPlanId,
    this.currentUserType,
    this.activePlanId,
  });

  /// Seçili tier'ın planları — kSubscriptionPlansByTier tek kaynak.
  List<SubscriptionPlan> get selectedTierPlans =>
      kSubscriptionPlansByTier[selectedTier] ??
      kSubscriptionPlansByTier[UserTier.tier1]!;

  /// Seçili tier kilitli mi?
  /// Kural (ADR): aynı tier VE YILLIK plan sahibi olunduğunda.
  /// Aylık plan sahibi aynı tier'a bakınca yıllık kart seçilebilir kalır.
  bool get isSelectedTierLocked =>
      currentUserType == selectedTier &&
      (activePlanId?.endsWith('12m') ?? false);

  /// Seçili tier mevcut tier'dan düşük mü?
  bool get isSelectedTierLower =>
      (kSubscriptionTierRank[currentUserType ?? UserTier.standard] ?? 0) >
      (kSubscriptionTierRank[selectedTier] ?? 0);

  /// Verilen productId kullanıcının aktif planı mı?
  bool isPlanActive(String productId) => productId == activePlanId;

  SubscriptionSheetState copyWith({
    String? selectedTier,
    String? selectedPlanId,
  }) =>
      SubscriptionSheetState(
        selectedTier: selectedTier ?? this.selectedTier,
        selectedPlanId: selectedPlanId ?? this.selectedPlanId,
        currentUserType: currentUserType,
        activePlanId: activePlanId,
      );
}

class SubscriptionSheetViewModel
    extends AutoDisposeNotifier<SubscriptionSheetState> {
  @override
  SubscriptionSheetState build() => const SubscriptionSheetState(
        selectedTier: UserTier.tier1,
        selectedPlanId: 'teqlif_pro_12m',
      );

  /// Sheet parametreleriyle başlatır — View'ın initState'inde çağrılır.
  void init({
    String? currentUserType,
    String? activePlanId,
    String? initialPlanId,
  }) {
    if (initialPlanId != null) {
      final plan = kSubscriptionPlanById[initialPlanId];
      if (plan != null && kSubscriptionTierOrder.contains(plan.tier)) {
        state = SubscriptionSheetState(
          selectedTier: plan.tier,
          selectedPlanId: initialPlanId,
          currentUserType: currentUserType,
          activePlanId: activePlanId,
        );
        return;
      }
    }

    // Varsayılan: kullanıcının mevcut tier'ının bir üstü, minimum PRO
    final currentRank =
        kSubscriptionTierRank[currentUserType ?? UserTier.standard] ?? 0;
    final defaultTier = kSubscriptionTierOrder.firstWhere(
      (t) => (kSubscriptionTierRank[t] ?? 0) > currentRank,
      orElse: () => UserTier.tier1,
    );
    final plans = kSubscriptionPlansByTier[defaultTier]!;
    final defaultPlan =
        plans.firstWhere((p) => p.highlighted, orElse: () => plans.first);

    state = SubscriptionSheetState(
      selectedTier: defaultTier,
      selectedPlanId: defaultPlan.productId,
      currentUserType: currentUserType,
      activePlanId: activePlanId,
    );
  }

  void selectTier(String tier) {
    final plans = kSubscriptionPlansByTier[tier]!;
    final preferred =
        plans.firstWhere((p) => p.highlighted, orElse: () => plans.first);
    state = state.copyWith(
      selectedTier: tier,
      selectedPlanId: preferred.productId,
    );
  }

  void selectPlan(String planId) {
    state = state.copyWith(selectedPlanId: planId);
  }
}

final subscriptionSheetProvider = AutoDisposeNotifierProvider<
    SubscriptionSheetViewModel, SubscriptionSheetState>(
  SubscriptionSheetViewModel.new,
);
