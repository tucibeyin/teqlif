import '../core/user_tier.dart';

/// Abonelik planı — ürün kimliği, tier ve dönem bilgisini bir arada taşır.
class SubscriptionPlan {
  final String productId;
  final String tier;
  final bool isAnnual;
  final String labelKey;
  final String? savingKey;
  final bool highlighted;
  final String? badgeLabelKey;

  const SubscriptionPlan({
    required this.productId,
    required this.tier,
    required this.isAnnual,
    required this.labelKey,
    this.savingKey,
    this.highlighted = false,
    this.badgeLabelKey,
  });

  bool get isMonthly => !isAnnual;
}

/// Tier → [aylık plan, yıllık plan]. Tüm abonelik domain verisinin tek kaynağı.
const kSubscriptionPlansByTier = <String, List<SubscriptionPlan>>{
  UserTier.tier1: [
    SubscriptionPlan(productId: 'teqlif_pro_1m',  tier: UserTier.tier1, isAnnual: false, labelKey: 'subMonthly'),
    SubscriptionPlan(productId: 'teqlif_pro_12m', tier: UserTier.tier1, isAnnual: true,  labelKey: 'subAnnual', savingKey: 'subSave25', highlighted: true, badgeLabelKey: 'subPlanBadgeBest'),
  ],
  UserTier.tier2: [
    SubscriptionPlan(productId: 'teqlif_pro_plus_1m',  tier: UserTier.tier2, isAnnual: false, labelKey: 'subMonthly'),
    SubscriptionPlan(productId: 'teqlif_pro_plus_12m', tier: UserTier.tier2, isAnnual: true,  labelKey: 'subAnnual', savingKey: 'subSave25', highlighted: true, badgeLabelKey: 'subPlanBadgeBest'),
  ],
  UserTier.tier3: [
    SubscriptionPlan(productId: 'teqlif_premium_1m',  tier: UserTier.tier3, isAnnual: false, labelKey: 'subMonthly'),
    SubscriptionPlan(productId: 'teqlif_premium_12m', tier: UserTier.tier3, isAnnual: true,  labelKey: 'subAnnual', savingKey: 'subSave25', highlighted: true, badgeLabelKey: 'subPlanBadgeBest'),
  ],
  UserTier.tier4: [
    SubscriptionPlan(productId: 'teqlif_premium_plus_1m',  tier: UserTier.tier4, isAnnual: false, labelKey: 'subMonthly'),
    SubscriptionPlan(productId: 'teqlif_premium_plus_12m', tier: UserTier.tier4, isAnnual: true,  labelKey: 'subAnnual', savingKey: 'subSave25', highlighted: true, badgeLabelKey: 'subPlanBadgeBest'),
  ],
};

/// Tier sırası — düşükten yükseğe.
const kSubscriptionTierOrder = [
  UserTier.tier1,
  UserTier.tier2,
  UserTier.tier3,
  UserTier.tier4,
];

/// Tier → sıra numarası (karşılaştırma için).
const kSubscriptionTierRank = <String, int>{
  UserTier.standard: 0,
  UserTier.tier1:    1,
  UserTier.tier2:    2,
  UserTier.tier3:    3,
  UserTier.tier4:    4,
};

/// ProductId → SubscriptionPlan (hızlı arama).
final kSubscriptionPlanById = Map<String, SubscriptionPlan>.unmodifiable({
  for (final plans in kSubscriptionPlansByTier.values)
    for (final plan in plans)
      plan.productId: plan,
});

/// ProductId → Tier — kSubscriptionPlansByTier'dan türetilir, elle bakım gerektirmez.
final kProductTierMap = Map<String, String>.unmodifiable({
  for (final entry in kSubscriptionPlansByTier.entries)
    for (final plan in entry.value)
      plan.productId: entry.key,
});
