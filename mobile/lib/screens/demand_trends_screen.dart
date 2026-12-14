import "package:flutter_riverpod/flutter_riverpod.dart";
import "package:flutter/material.dart";
import "../services/localization_service.dart";
import '../ui_library/components/cards/teq_card.dart';

import '../config/app_colors.dart';
import '../config/theme.dart';
import '../ui_library/components/filters/teq_filter_bar.dart';
import 'viewmodels/demand_trends_view_model.dart';
import '../widgets/subscription_paywall.dart';
import '../core/tool_access_policy.dart';
import '../core/user_tier.dart';

class DemandTrendsScreen extends ConsumerWidget {
  final String userType;
  const DemandTrendsScreen({super.key, this.userType = UserTier.standard});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final loc = ref.watch(localizationProvider);

    if (!ToolAccessPolicy.canAccess(ToolAccessPolicy.demandTrends, userType)) {
      return Scaffold(
        backgroundColor: AppColors.bg(context),
        appBar: AppBar(
          backgroundColor: AppColors.bg(context),
          elevation: 0,
          title: Text(loc.t('demandTrendsTitle'), style: const TextStyle(fontWeight: FontWeight.w800)),
        ),
        body: Stack(children: [
          const ProLockedPlaceholder(),
          SubscriptionPaywall(
            icon: Icons.trending_up_outlined,
            gradientColors: const [Color(0xFF10B981), Color(0xFF059669)],
            descKey: 'demandPaywallDesc',
          ),
        ]),
      );
    }

    final state = ref.watch(demandTrendsProvider);
    final viewModel = ref.read(demandTrendsProvider.notifier);
    
    final loading = state.loading;
    final error = state.error;
    final trends = state.trends;
    final filter = state.filter;

    List<Map<String, dynamic>> filteredTrends() {
      if (filter.category == null) return trends;
      return trends.where((t) => 
        t['category'] == filter.category &&
        (filter.subcategory == null || t['subcategory'] == filter.subcategory)
      ).toList();
    }

    final filtered = filteredTrends();
    return Scaffold(
      appBar: AppBar(
        title: Text(loc.t("demandTrendsTitle")),
        centerTitle: false,
      ),
      body: loading
          ? const Center(child: CircularProgressIndicator(color: kPrimary))
          : error != null || trends.isEmpty
              ? _Empty(loc: loc, onRetry: () => viewModel.load())
              : RefreshIndicator(
                  color: kPrimary,
                  onRefresh: () => viewModel.load(),
                  child: ListView(
                    padding: const EdgeInsets.all(16),
                    children: [
                      Text(
                        loc.t("demandTrendsSubtitle"),
                        style: TextStyle(fontSize: 13, color: AppColors.textSecondary(context)),
                      ),
                      const SizedBox(height: 10),
                      TeqFilterBar(
                        filter: filter,
                        onChanged: (f) => viewModel.updateFilter(f),
                        showSearchBar: false,
                        showExtraFields: false,
                        showCity: false,
                        showCondition: false,
                        showSort: false,
                        showPriceRange: false,
                      ),
                      const SizedBox(height: 12),
                      if (filtered.isEmpty)
                        Center(
                          child: Padding(
                            padding: const EdgeInsets.symmetric(vertical: 32),
                            child: Text(loc.t("demandTrendsEmptyLabel"),
                                style: TextStyle(color: AppColors.textSecondary(context))),
                          ),
                        )
                      else
                        ...filtered.map((t) => _TrendCard(trend: t, loc: loc)),
                    ],
                  ),
                ),
    );
  }
}

class _Empty extends ConsumerWidget {
  final TranslationPack loc;
  final VoidCallback onRetry;
  const _Empty({required this.loc, required this.onRetry});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Center(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(Icons.bar_chart_outlined, size: 56, color: AppColors.textTertiary(context)),
          const SizedBox(height: 12),
          Text(loc.t("demandTrendsEmptyLabel"),
              style: TextStyle(fontSize: 15, color: AppColors.textSecondary(context))),
          const SizedBox(height: 16),
          TextButton.icon(
            onPressed: onRetry,
            icon: const Icon(Icons.refresh),
            label: const Text('Yenile'),
          ),
        ],
      ),
    );
  }
}

class _TrendCard extends ConsumerWidget {
  final Map<String, dynamic> trend;
  final TranslationPack loc;

  const _TrendCard({required this.trend, required this.loc});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final category = trend['category'] as String? ?? '';
    final direction  = trend['direction'] as String? ?? 'stable';
    final pct        = (trend['pct_change_8w'] as num?)?.toStringAsFixed(1) ?? '0';
    final supplyGap  = trend['supply_gap'] as bool? ?? false;
    final weekly     = (trend['weekly'] as List?)?.cast<Map<String, dynamic>>() ?? [];

    final (dirIcon, dirColor, dirLabel) = switch (direction) {
      'up'   => (Icons.trending_up, const Color(0xFF10B981), loc.t("demandTrendsUpLabel")),
      'down' => (Icons.trending_down, const Color(0xFFEF4444), loc.t("demandTrendsDownLabel")),
      _      => (Icons.trending_flat, const Color(0xFF6B7280), loc.t("demandTrendsStableLabel")),
    };

    final maxCount = weekly.isEmpty
        ? 1
        : weekly.map((w) => (w['count'] as num?)?.toInt() ?? 0).reduce((a, b) => a > b ? a : b);

    final trCat = loc.t('cat_$category');
    final displayCat = trCat == 'cat_$category' ? category : trCat;

    return TeqCard(
      margin: const EdgeInsets.only(bottom: 12),

      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    displayCat,
                    style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700),
                  ),
                ),
                Icon(dirIcon, color: dirColor, size: 20),
                const SizedBox(width: 4),
                Text(
                  dirLabel,
                  style: TextStyle(color: dirColor, fontSize: 13, fontWeight: FontWeight.w600),
                ),
              ],
            ),
            const SizedBox(height: 6),
            Row(
              children: [
                Text(
                  loc.t("demandTrendsChangeLabel", {"pct": pct}),
                  style: TextStyle(fontSize: 12, color: AppColors.textSecondary(context)),
                ),
                if (supplyGap) ...[
                  const SizedBox(width: 8),
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                    decoration: BoxDecoration(
                      color: const Color(0xFFFEF3C7),
                      borderRadius: BorderRadius.circular(20),
                    ),
                    child: Text(
                      loc.t("demandTrendsSupplyGapLabel"),
                      style: const TextStyle(
                        fontSize: 11,
                        color: Color(0xFFD97706),
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ),
                ],
              ],
            ),
            if (weekly.isNotEmpty) ...[
              const SizedBox(height: 10),
              _MiniBarChart(weekly: weekly, maxCount: maxCount, dirColor: dirColor),
            ],
          ],
        ),
      ),
    );
  }
}

class _MiniBarChart extends ConsumerWidget {
  final List<Map<String, dynamic>> weekly;
  final int maxCount;
  final Color dirColor;

  const _MiniBarChart({
    required this.weekly,
    required this.maxCount,
    required this.dirColor,
  });

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    const barHeight = 36.0;
    return SizedBox(
      height: barHeight + 14,
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.end,
        children: weekly.map((w) {
          final count = (w['count'] as num?)?.toInt() ?? 0;
          final ratio = maxCount > 0 ? count / maxCount : 0.0;
          final height = (ratio * barHeight).clamp(2.0, barHeight);
          return Expanded(
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 1.5),
              child: Column(
                mainAxisAlignment: MainAxisAlignment.end,
                children: [
                  Container(
                    height: height,
                    decoration: BoxDecoration(
                      color: dirColor.withValues(alpha: 0.75),
                      borderRadius: const BorderRadius.vertical(top: Radius.circular(3)),
                    ),
                  ),
                ],
              ),
            ),
          );
        }).toList(),
      ),
    );
  }
}
