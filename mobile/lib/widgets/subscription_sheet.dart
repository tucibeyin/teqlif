import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:in_app_purchase/in_app_purchase.dart';
import 'package:url_launcher/url_launcher.dart';
import '../models/subscription_plan.dart';
import '../core/user_tier.dart';
import '../screens/viewmodels/subscription_sheet_view_model.dart';
import '../screens/viewmodels/subscription_view_model.dart';
import '../services/localization_service.dart';

class SubscriptionSheet extends ConsumerStatefulWidget {
  final TranslationPack loc;
  final VoidCallback? onPurchaseSuccess;
  final String? currentUserType;
  final String? initialPlanId;
  final String? activePlanId;

  const SubscriptionSheet({
    super.key,
    required this.loc,
    this.onPurchaseSuccess,
    this.currentUserType,
    this.initialPlanId,
    this.activePlanId,
  });

  @override
  ConsumerState<SubscriptionSheet> createState() => _SubscriptionSheetState();
}

class _SubscriptionSheetState extends ConsumerState<SubscriptionSheet>
    with TickerProviderStateMixin {
  late AnimationController _pulseCtrl;

  @override
  void initState() {
    super.initState();
    _pulseCtrl = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 1300),
    )..repeat(reverse: true);

    // ViewModel'ı sheet parametreleriyle başlat — iş mantığı ViewModelde.
    ref.read(subscriptionSheetProvider.notifier).init(
          currentUserType: widget.currentUserType,
          activePlanId: widget.activePlanId,
          initialPlanId: widget.initialPlanId,
        );
  }

  @override
  void dispose() {
    _pulseCtrl.dispose();
    super.dispose();
  }

  void _onPurchase(PurchaseDetails purchase) {
    if (!mounted) return;
    if (purchase.status == PurchaseStatus.pending) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(widget.loc.t('iapPurchasePending'))),
      );
      return;
    }
    if (purchase.status == PurchaseStatus.purchased ||
        purchase.status == PurchaseStatus.restored) {
      Navigator.pop(context);
      widget.onPurchaseSuccess?.call();
    }
  }

  Future<void> _subscribe(List<ProductDetails> storeProducts, String planId) async {
    if (storeProducts.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(widget.loc.t('iapProductsNotLoaded'))),
      );
      return;
    }
    final product = storeProducts.where((p) => p.id == planId).firstOrNull;
    if (product == null) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(widget.loc.t('iapProductsNotLoaded'))),
      );
      return;
    }
    try {
      await ref.read(subscriptionViewModelProvider.notifier).buy(product);
    } catch (_) {}
  }

  Future<void> _restore() async {
    await ref.read(subscriptionViewModelProvider.notifier).restorePurchases();
  }

  String _priceFor(String productId, List<ProductDetails> products) =>
      products.where((p) => p.id == productId).firstOrNull?.price ?? '—';

  @override
  Widget build(BuildContext context) {
    final sheetState = ref.watch(subscriptionSheetProvider);
    final vm = ref.watch(subscriptionViewModelProvider);

    ref.listen<PurchaseDetails?>(
      subscriptionViewModelProvider.select((s) => s.lastPurchase),
      (prev, next) {
        if (next == null || next == prev) return;
        _onPurchase(next);
      },
    );

    ref.listen<String?>(
      subscriptionViewModelProvider.select((s) => s.error),
      (_, error) {
        if (error == null || !mounted) return;
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(widget.loc.t('iapVerifyFailed'))),
        );
      },
    );

    final loading = vm.isPurchasing;
    final loc = widget.loc;
    final isUpgradeMode = widget.currentUserType != null &&
        UserTier.hasSubscription(widget.currentUserType!);
    final isVip = UserTier.isTier4(widget.currentUserType ?? UserTier.standard);

    return DraggableScrollableSheet(
      expand: false,
      initialChildSize: 0.9,
      minChildSize: 0.0,
      maxChildSize: 0.95,
      snap: true,
      snapSizes: const [0.9],
      shouldCloseOnMinExtent: true,
      builder: (context, scrollController) => Container(
        decoration: const BoxDecoration(
          gradient: LinearGradient(
            colors: [Color(0xFF0F172A), Color(0xFF1E293B)],
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
          ),
          borderRadius: BorderRadius.vertical(top: Radius.circular(28)),
        ),
        child: SingleChildScrollView(
          controller: scrollController,
          physics: const ClampingScrollPhysics(),
          padding: const EdgeInsets.fromLTRB(20, 24, 20, 32),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Row(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  Container(
                    width: 28,
                    height: 28,
                    decoration: BoxDecoration(
                      gradient: const LinearGradient(
                        colors: [Color(0xFFD97706), Color(0xFFFFD700)],
                      ),
                      borderRadius: BorderRadius.circular(7),
                    ),
                    child: const Center(
                      child: FaIcon(FontAwesomeIcons.crown,
                          color: Colors.white, size: 13),
                    ),
                  ),
                  const SizedBox(width: 9),
                  Text(
                    isUpgradeMode
                        ? loc.t('subUpgradeSheetTitle')
                        : loc.t('subSheetTitle'),
                    style: const TextStyle(
                        color: Colors.white,
                        fontSize: 20,
                        fontWeight: FontWeight.w800),
                  ),
                ],
              ),
              const SizedBox(height: 20),

              _TierSelector(
                tiers: kSubscriptionTierOrder,
                selected: sheetState.selectedTier,
                currentUserType: widget.currentUserType,
                onTierChanged: (tier) =>
                    ref.read(subscriptionSheetProvider.notifier).selectTier(tier),
                pulseCtrl: _pulseCtrl,
                loc: loc,
              ),
              const SizedBox(height: 20),

              if (isVip) ...[
                const FaIcon(FontAwesomeIcons.crown,
                    color: Color(0xFFFFD700), size: 32),
                const SizedBox(height: 12),
                Text(
                  loc.t('walletProTopPlanTitle'),
                  style: const TextStyle(
                      color: Colors.white,
                      fontSize: 16,
                      fontWeight: FontWeight.w800),
                ),
                const SizedBox(height: 6),
                Text(
                  loc.t('walletProTopPlanDesc'),
                  textAlign: TextAlign.center,
                  style: const TextStyle(color: Colors.white54, fontSize: 13),
                ),
                const SizedBox(height: 24),
              ] else ...[
                _TierBenefits(tier: sheetState.selectedTier, loc: loc),
                const SizedBox(height: 20),

                if (!sheetState.isSelectedTierLocked &&
                    !sheetState.isSelectedTierLower) ...[
                  ...sheetState.selectedTierPlans.map((plan) => _PlanCard(
                        plan: plan,
                        price: _priceFor(plan.productId, vm.products),
                        selectedTier: sheetState.selectedTier,
                        selected: sheetState.selectedPlanId == plan.productId,
                        isCurrentPlan: sheetState.isPlanActive(plan.productId),
                        onTap: () => ref
                            .read(subscriptionSheetProvider.notifier)
                            .selectPlan(plan.productId),
                        loc: loc,
                      )),
                  const SizedBox(height: 20),

                  Text(
                    loc.t('subAutoRenewNotice'),
                    textAlign: TextAlign.center,
                    style: const TextStyle(
                        color: Colors.white38, fontSize: 10, height: 1.5),
                  ),
                  const SizedBox(height: 16),

                  SizedBox(
                    width: double.infinity,
                    child: FilledButton(
                      onPressed: loading
                          ? null
                          : () => _subscribe(
                              vm.products, sheetState.selectedPlanId),
                      style: FilledButton.styleFrom(
                        backgroundColor:
                            _tierAccent(sheetState.selectedTier),
                        padding: const EdgeInsets.symmetric(vertical: 14),
                        shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(14)),
                      ),
                      child: loading
                          ? const SizedBox(
                              width: 20,
                              height: 20,
                              child: CircularProgressIndicator(
                                  strokeWidth: 2, color: Colors.white),
                            )
                          : Text(
                              _ctaLabel(loc, sheetState.selectedTier),
                              style: const TextStyle(
                                  color: Colors.white,
                                  fontWeight: FontWeight.w800,
                                  fontSize: 16),
                            ),
                    ),
                  ),
                  const SizedBox(height: 10),

                  if (!isUpgradeMode)
                    TextButton(
                      onPressed: loading ? null : _restore,
                      child: Text(
                        loc.t('subRestorePurchases'),
                        style: const TextStyle(
                            color: Colors.white38, fontSize: 12),
                      ),
                    ),
                ] else ...[
                  Container(
                    padding: const EdgeInsets.symmetric(
                        horizontal: 16, vertical: 14),
                    decoration: BoxDecoration(
                      color: Colors.green.withValues(alpha: 0.1),
                      borderRadius: BorderRadius.circular(12),
                      border: Border.all(
                          color: Colors.green.withValues(alpha: 0.3)),
                    ),
                    child: Row(
                      mainAxisAlignment: MainAxisAlignment.center,
                      children: [
                        const Icon(Icons.check_circle_outline,
                            color: Colors.greenAccent, size: 18),
                        const SizedBox(width: 8),
                        Text(
                          sheetState.isSelectedTierLocked
                              ? loc.tOr(
                                  'subPlanCurrentBadge', 'Mevcut Planın')
                              : loc.tOr('subPlanLowerTier',
                                  'Mevcut planın daha yüksek'),
                          style: const TextStyle(
                              color: Colors.greenAccent,
                              fontWeight: FontWeight.w600),
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(height: 20),
                ],

                const SizedBox(height: 4),
                _LegalLinks(loc: loc),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

// ── Yardımcılar (saf sunum) ───────────────────────────────────────────────────

String _tierLabel(TranslationPack loc, String tier) {
  switch (tier) {
    case UserTier.tier4:
      return loc.tOr('tierLabelPremiumPlus', 'PREMIUM +');
    case UserTier.tier3:
      return loc.tOr('tierLabelPremium', 'PREMIUM');
    case UserTier.tier2:
      return loc.tOr('tierLabelProPlus', 'PRO +');
    case UserTier.tier1:
      return loc.tOr('tierLabelPro', 'PRO');
    default:
      return tier.toUpperCase();
  }
}

String _ctaLabel(TranslationPack loc, String tier) {
  switch (tier) {
    case UserTier.tier4:
      return loc.tOr('subCtaTier4', "PREMIUM+'a Geç");
    case UserTier.tier3:
      return loc.tOr('subCtaTier3', "PREMIUM'a Geç");
    case UserTier.tier2:
      return loc.tOr('subCtaTier2', "PRO+'a Geç");
    default:
      return loc.tOr('subCtaTier1', "PRO'ya Geç");
  }
}

Color _tierAccent(String tier) {
  if (UserTier.isTier3OrAbove(tier)) return const Color(0xFF0EA5E9);
  return const Color(0xFFD97706);
}

// ── Tier seçici ───────────────────────────────────────────────────────────────

class _TierSelector extends StatelessWidget {
  final List<String> tiers;
  final String selected;
  final String? currentUserType;
  final ValueChanged<String> onTierChanged;
  final AnimationController pulseCtrl;
  final TranslationPack loc;

  const _TierSelector({
    required this.tiers,
    required this.selected,
    required this.currentUserType,
    required this.onTierChanged,
    required this.pulseCtrl,
    required this.loc,
  });

  Widget _buildBtn(String tier, double p) {
    final sel = selected == tier;
    final accent = _tierAccent(tier);
    return Expanded(
      child: GestureDetector(
        onTap: () => onTierChanged(tier),
        child: AnimatedContainer(
          duration: const Duration(milliseconds: 150),
          padding: const EdgeInsets.symmetric(vertical: 11),
          decoration: BoxDecoration(
            color: sel
                ? accent.withValues(alpha: 0.22)
                : accent.withValues(alpha: 0.04 + 0.08 * p),
            borderRadius: BorderRadius.circular(12),
            border: Border.all(
              color: sel ? accent : accent.withValues(alpha: 0.2 + 0.4 * p),
              width: sel ? 2 : 1,
            ),
            boxShadow: sel
                ? [
                    BoxShadow(
                        color: accent.withValues(alpha: 0.35),
                        blurRadius: 8,
                        offset: const Offset(0, 2))
                  ]
                : null,
          ),
          child: Row(
            mainAxisAlignment: MainAxisAlignment.center,
            mainAxisSize: MainAxisSize.min,
            children: [
              FaIcon(
                FontAwesomeIcons.crown,
                size: 10,
                color: sel ? accent : accent.withValues(alpha: 0.4 + 0.5 * p),
              ),
              const SizedBox(width: 5),
              Text(
                _tierLabel(loc, tier),
                textAlign: TextAlign.center,
                style: TextStyle(
                  color:
                      sel ? accent : accent.withValues(alpha: 0.4 + 0.5 * p),
                  fontWeight: sel ? FontWeight.w800 : FontWeight.w500,
                  fontSize: 13,
                  letterSpacing: 0.5,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: pulseCtrl,
      builder: (context, _) {
        final p = pulseCtrl.value;
        return Column(
          children: [
            Row(children: [
              _buildBtn(tiers[0], p),
              const SizedBox(width: 6),
              _buildBtn(tiers[2], p),
            ]),
            const SizedBox(height: 6),
            Row(children: [
              _buildBtn(tiers[1], p),
              const SizedBox(width: 6),
              _buildBtn(tiers[3], p),
            ]),
          ],
        );
      },
    );
  }
}

// ── Tier'a özel fayda listesi ─────────────────────────────────────────────────

class _TierBenefits extends StatelessWidget {
  final String tier;
  final TranslationPack loc;
  const _TierBenefits({required this.tier, required this.loc});

  @override
  Widget build(BuildContext context) {
    final accent = _tierAccent(tier);

    final benefits = switch (tier) {
      UserTier.tier4 => [
          (Icons.hd_rounded,
            loc.tOr('premiumPlus_benefit1', 'Full HD (1080p) yayın kalitesi')),
          (Icons.percent_rounded,
            loc.tOr('premiumPlus_benefit2', '%100 gelir payı — kesintisiz')),
          (Icons.all_inclusive_rounded,
            loc.tOr('premiumPlus_benefit3', 'Sınırsız yayın süresi')),
          (Icons.auto_awesome_rounded,
            loc.tOr('premiumPlus_benefit4', 'Tüm krediler + öncelikli destek')),
          (Icons.check_circle_outline,
            loc.tOr('subBenefitToolsIncluded', 'teqlif Araçları: Dahil')),
        ],
      UserTier.tier3 => [
          (Icons.hd_rounded,
            loc.tOr('premium_benefit1', 'Full HD (1080p) yayın kalitesi')),
          (Icons.percent_rounded,
            loc.tOr('premium_benefit2', '%100 gelir payı — kesintisiz')),
          (Icons.videocam_outlined,
            loc.tOr('premium_benefit3', '360 saat/ay yayın süresi')),
          (Icons.auto_awesome_rounded,
            loc.tOr('premium_benefit4', 'Tüm krediler + öncelikli destek')),
          (Icons.check_circle_outline,
            loc.tOr('subBenefitToolsIncluded', 'teqlif Araçları: Dahil')),
        ],
      UserTier.tier2 => [
          (Icons.hd_outlined,
            loc.tOr('subPlus_benefit1', 'HD (720p) yayın kalitesi')),
          (Icons.percent_rounded,
            loc.tOr('subPlus_benefit2', '%90 gelir payı')),
          (Icons.videocam_outlined,
            loc.tOr('subPlus_benefit3', '180 saat/ay yayın süresi')),
          (Icons.rocket_launch_outlined,
            loc.tOr('subPlus_benefit4', 'Blast, Boost ve AI Danışman kredileri')),
          (Icons.auto_graph_outlined,
            loc.tOr('subBenefitToolsPartial', 'Satış ve İlan Analizi: Dahil')),
        ],
      _ /* PRO */ => [
          (Icons.hd_outlined,
            loc.tOr('pro_benefit1', 'HD (720p) yayın kalitesi')),
          (Icons.percent_rounded,
            loc.tOr('pro_benefit2', '%75 gelir payı')),
          (Icons.videocam_outlined,
            loc.tOr('pro_benefit3', '90 saat/ay yayın süresi')),
          (Icons.notifications_active_outlined,
            loc.tOr('pro_benefit4', 'Blast kredileri ve analiz araçları')),
          (Icons.auto_graph_outlined,
            loc.tOr('subBenefitToolsPartial', 'Satış ve İlan Analizi: Dahil')),
        ],
    };

    final (int blast, int boost, int ai, int reaktivasyon) = switch (tier) {
      UserTier.tier4 => (50, 15, 50, 15),
      UserTier.tier3 => (30, 10, 30, 10),
      UserTier.tier2 => (20, 6, 15, 6),
      _ => (10, 3, 6, 3),
    };

    final credits = [
      (Icons.campaign_outlined, 'subCreditBlast', 'Blast', blast,
        'subCreditBlastDesc', 'İlanla ilgilenebilecek kullanıcılara toplu bildirim'),
      (Icons.rocket_launch_outlined, 'subCreditBoost', 'Boost', boost,
        'subCreditBoostDesc', 'İlan/yayın öne çıkarma'),
      (Icons.psychology_outlined, 'subCreditAi', 'AI Danışman', ai,
        'subCreditAiDesc', 'Yapay zeka ile ilan açıklaması'),
      (Icons.refresh_rounded, 'subCreditReactivation', 'Reaktivasyon', reaktivasyon,
        'subCreditReactivationDesc', 'Süresi dolan ilanı yeniden aktifleştirme'),
    ];

    final countSuffix = loc.tOr('subCreditCountSuffix', 'adet/ay');
    return Column(
      children: [
        ...benefits.map((b) => Padding(
              padding: const EdgeInsets.symmetric(vertical: 4),
              child: Row(children: [
                Icon(b.$1, color: accent, size: 18),
                const SizedBox(width: 10),
                Expanded(
                    child: Text(b.$2,
                        style: const TextStyle(
                            color: Colors.white70, fontSize: 13))),
              ]),
            )),
        ...credits.map((c) => Padding(
              padding: const EdgeInsets.symmetric(vertical: 4),
              child: Row(children: [
                Icon(c.$1, color: accent, size: 18),
                const SizedBox(width: 10),
                Expanded(
                    child: Text(
                  '${loc.tOr(c.$2, c.$3)}: ${loc.tOr(c.$5, c.$6)}',
                  style: const TextStyle(color: Colors.white70, fontSize: 13),
                )),
                const SizedBox(width: 8),
                Text('${c.$4} $countSuffix',
                    style: TextStyle(
                        color: accent,
                        fontSize: 12,
                        fontWeight: FontWeight.w700)),
              ]),
            )),
      ],
    );
  }
}

// ── Plan kartı ────────────────────────────────────────────────────────────────

class _PlanCard extends StatelessWidget {
  final SubscriptionPlan plan;
  final String price;
  final String selectedTier;
  final bool selected;
  final bool isCurrentPlan;
  final VoidCallback onTap;
  final TranslationPack loc;

  const _PlanCard({
    required this.plan,
    required this.price,
    required this.selectedTier,
    required this.selected,
    required this.onTap,
    required this.loc,
    this.isCurrentPlan = false,
  });

  @override
  Widget build(BuildContext context) {
    final accent = _tierAccent(selectedTier);
    const currentColor = Color(0xFF10B981);
    return GestureDetector(
      onTap: isCurrentPlan ? null : onTap,
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 150),
        margin: const EdgeInsets.only(bottom: 8),
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
        decoration: BoxDecoration(
          color: isCurrentPlan
              ? currentColor.withValues(alpha: 0.08)
              : selected
                  ? accent.withValues(alpha: 0.15)
                  : Colors.white.withValues(alpha: 0.05),
          borderRadius: BorderRadius.circular(14),
          border: Border.all(
            color: isCurrentPlan
                ? currentColor.withValues(alpha: 0.4)
                : (selected ? accent : Colors.white12),
            width: (isCurrentPlan || selected) ? 2 : 1,
          ),
        ),
        child: Row(
          children: [
            Icon(
              isCurrentPlan
                  ? Icons.check_circle_outline
                  : (selected
                      ? Icons.radio_button_checked
                      : Icons.radio_button_off),
              color: isCurrentPlan
                  ? currentColor
                  : (selected ? accent : Colors.white38),
              size: 20,
            ),
            const SizedBox(width: 12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    loc.t(plan.labelKey),
                    style: TextStyle(
                      color: isCurrentPlan
                          ? Colors.white70
                          : (selected ? Colors.white : Colors.white70),
                      fontWeight: (isCurrentPlan || selected)
                          ? FontWeight.w700
                          : FontWeight.w500,
                      fontSize: 14,
                    ),
                  ),
                  if (plan.savingKey != null && !isCurrentPlan)
                    Text(
                      loc.t(plan.savingKey!),
                      style:
                          const TextStyle(color: Color(0xFF6EE7B7), fontSize: 11),
                    ),
                ],
              ),
            ),
            if (isCurrentPlan) ...[
              Container(
                margin: const EdgeInsets.only(right: 8),
                padding:
                    const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                decoration: BoxDecoration(
                  color: currentColor.withValues(alpha: 0.2),
                  borderRadius: BorderRadius.circular(4),
                  border:
                      Border.all(color: currentColor.withValues(alpha: 0.5)),
                ),
                child: Text(
                  loc.tOr('subPlanYourPlanBadge', 'Sizin planınız'),
                  style: const TextStyle(
                      color: currentColor,
                      fontSize: 9,
                      fontWeight: FontWeight.w700),
                ),
              ),
            ] else if (plan.badgeLabelKey != null) ...[
              Container(
                margin: const EdgeInsets.only(right: 8),
                padding:
                    const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                decoration: BoxDecoration(
                  color: plan.highlighted
                      ? const Color(0xFF10B981)
                      : accent,
                  borderRadius: BorderRadius.circular(4),
                ),
                child: Text(
                  loc.t(plan.badgeLabelKey!),
                  style: const TextStyle(
                      color: Colors.white,
                      fontSize: 9,
                      fontWeight: FontWeight.w700),
                ),
              ),
            ],
            Text(
              price,
              style: TextStyle(
                color: isCurrentPlan
                    ? Colors.white38
                    : (selected ? accent : Colors.white54),
                fontWeight: FontWeight.w700,
                fontSize: 15,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

// ── EULA + Privacy Policy satırı (Apple Guideline 3.1.2 zorunlu) ─────────────

class _LegalLinks extends StatelessWidget {
  final TranslationPack loc;
  const _LegalLinks({required this.loc});

  static const _kTermsUrl =
      'https://www.teqlif.com/kullanim-sartlari.html';
  static const _kPrivacyUrl =
      'https://www.teqlif.com/gizlilik-politikasi';

  Future<void> _launch(String url) async {
    final uri = Uri.parse(url);
    if (await canLaunchUrl(uri)) {
      await launchUrl(uri, mode: LaunchMode.externalApplication);
    }
  }

  @override
  Widget build(BuildContext context) {
    const style = TextStyle(color: Colors.white38, fontSize: 10);
    const linkStyle = TextStyle(
      color: Colors.white54,
      fontSize: 10,
      decoration: TextDecoration.underline,
      decorationColor: Colors.white54,
    );
    return Wrap(
      alignment: WrapAlignment.center,
      spacing: 2,
      children: [
        Text(loc.t('subLegalLine'), style: style),
        GestureDetector(
            onTap: () => _launch(_kTermsUrl),
            child: Text(loc.t('subTermsLink'), style: linkStyle)),
        Text(loc.t('subAndLabel'), style: style),
        GestureDetector(
            onTap: () => _launch(_kPrivacyUrl),
            child: Text(loc.t('subPrivacyLink'), style: linkStyle)),
        Text(loc.t('subLegalSuffix'), style: style),
      ],
    );
  }
}
