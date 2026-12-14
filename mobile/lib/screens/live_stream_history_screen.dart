import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import '../config/app_colors.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../services/localization_service.dart';
import '../ui_library/components/filters/teq_filter_bar.dart';
import 'viewmodels/live_stream_history_view_model.dart';
import 'live_stream_analytics_screen.dart';
import '../widgets/subscription_paywall.dart';
import '../core/tool_access_policy.dart';
import '../core/user_tier.dart';

class LiveStreamHistoryScreen extends ConsumerStatefulWidget {
  final String userType;
  final bool isEmbedded;
  const LiveStreamHistoryScreen({super.key, this.userType = UserTier.standard, this.isEmbedded = false});

  @override
  ConsumerState<LiveStreamHistoryScreen> createState() =>
      _LiveStreamHistoryScreenState();
}

class _LiveStreamHistoryScreenState extends ConsumerState<LiveStreamHistoryScreen> {
  final ScrollController _scrollController = ScrollController();

  @override
  void initState() {
    super.initState();
    _scrollController.addListener(() {
      if (_scrollController.position.pixels >= _scrollController.position.maxScrollExtent - 50) {
        final state = ref.read(liveStreamHistoryProvider);
        if (!state.isLoading && !state.isLoadingMore && state.hasMore) {
          ref.read(liveStreamHistoryProvider.notifier).fetchHistory(loadMore: true);
        }
      }
    });
  }

  @override
  void dispose() {
    _scrollController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final loc = ref.watch(localizationProvider);

    if (!ToolAccessPolicy.canAccess(ToolAccessPolicy.streamAnalytics, widget.userType) && !widget.isEmbedded) {
      return Scaffold(
        backgroundColor: AppColors.bg(context),
        appBar: AppBar(
          backgroundColor: AppColors.bg(context),
          elevation: 0,
          title: Text(loc.t('subToolStreamAnalyticsTitle'), style: const TextStyle(fontWeight: FontWeight.w800)),
        ),
        body: Stack(children: [
          const ProLockedPlaceholder(),
          SubscriptionPaywall(
            icon: Icons.stream_outlined,
            gradientColors: const [Color(0xFF14B8A6), Color(0xFF0D9488)],
            descKey: 'streamHistPaywallDesc',
          ),
        ]),
      );
    }

    final state = ref.watch(liveStreamHistoryProvider);
    final viewModel = ref.read(liveStreamHistoryProvider.notifier);

    Widget bodyContent;
    if (state.isLoading) {
      bodyContent = const Center(child: CircularProgressIndicator());
    } else if (state.hasError) {
      bodyContent = Center(
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            Icon(
              Icons.error_outline,
              size: 48,
              color: AppColors.textSecondary(context),
            ),
            const SizedBox(height: 16),
            Text(
              loc.t("proLoadError"),
              style: TextStyle(color: AppColors.textSecondary(context)),
            ),
            const SizedBox(height: 16),
            FilledButton(onPressed: () => viewModel.fetchHistory(), child: Text(loc.t("btnRetry"))),
          ],
        ),
      );
    } else if (state.streams.isEmpty) {
      bodyContent = Center(
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            Icon(
              Icons.history_toggle_off,
              size: 64,
              color: AppColors.textSecondary(context).withValues(alpha: 0.5),
            ),
            const SizedBox(height: 16),
            Text(
              loc.t("proToolStreamHistoryEmpty"),
              style: TextStyle(color: AppColors.textSecondary(context)),
            ),
          ],
        ),
      );
    } else {
      int totalViewers = 0;
      double totalRev = 0;
      for (var s in state.streams) {
        totalViewers += (s['viewer_count'] as int? ?? 0);
        totalRev += (s['revenue'] as num? ?? 0);
      }

      final filtered = viewModel.filteredStreams;

      bodyContent = Column(
        children: [
          Padding(
            padding: const EdgeInsetsDirectional.fromSTEB(16, 12, 16, 0),
            child: TeqFilterBar(
              filter: state.filter,
              onChanged: (f) => viewModel.updateFilter(f),
              showExtraFields: false,
              showCity: false,
              showCondition: false,
              showSort: false,
              showPriceRange: false,
            ),
          ),
          const SizedBox(height: 8),
          // Horizontal Carousel
          SizedBox(
            height: 100,
            child: ListView.builder(
              controller: _scrollController,
              scrollDirection: Axis.horizontal,
              padding: const EdgeInsets.symmetric(horizontal: 16),
              itemCount: filtered.length + 1 + (state.hasMore ? 1 : 0),
              itemBuilder: (context, index) {
                if (index == 0) {
                  final isSelected = state.selectedStreamId == null;
                  return GestureDetector(
                    onTap: () => viewModel.selectStream(null),
                    child: Container(
                      width: 90,
                      margin: const EdgeInsetsDirectional.only(end: 12),
                      decoration: BoxDecoration(
                        color: isSelected
                            ? const Color(0xFF8B5CF6).withValues(alpha: 0.1)
                            : AppColors.card(context),
                        borderRadius: BorderRadius.circular(16),
                        border: Border.all(
                          color: isSelected
                              ? const Color(0xFF8B5CF6)
                              : AppColors.border(context),
                          width: isSelected ? 2 : 1,
                        ),
                      ),
                      alignment: Alignment.center,
                      child: Column(
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: [
                          Icon(
                            Icons.podcasts,
                            color: isSelected
                                ? const Color(0xFF8B5CF6)
                                : AppColors.textSecondary(context),
                          ),
                          const SizedBox(height: 8),
                          Text(
                            loc.t("liveAllCategory"),
                            style: TextStyle(
                              color: isSelected
                                  ? const Color(0xFF8B5CF6)
                                  : AppColors.textPrimary(context),
                              fontWeight: isSelected
                                  ? FontWeight.bold
                                  : FontWeight.w600,
                              fontSize: 13,
                            ),
                            textAlign: TextAlign.center,
                          ),
                        ],
                      ),
                    ),
                  );
                }

                if (index == filtered.length + 1) {
                  return Container(
                    width: 50,
                    alignment: Alignment.center,
                    child: const SizedBox(
                      width: 24,
                      height: 24,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    ),
                  );
                }

                final s = filtered[index - 1];
                final sid = s['id'] as int;
                final isSelected = state.selectedStreamId == sid;
                final title = s['title'] as String? ?? 'Untitled';

                return GestureDetector(
                  onTap: () => viewModel.selectStream(sid),
                  child: Container(
                    width: 140,
                    margin: const EdgeInsetsDirectional.only(end: 12),
                    padding: const EdgeInsets.all(12),
                    decoration: BoxDecoration(
                      color: isSelected
                          ? const Color(0xFF8B5CF6).withValues(alpha: 0.1)
                          : AppColors.card(context),
                      borderRadius: BorderRadius.circular(16),
                      border: Border.all(
                        color: isSelected
                            ? const Color(0xFF8B5CF6)
                            : AppColors.border(context),
                        width: isSelected ? 2 : 1,
                      ),
                    ),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Icon(
                          Icons.play_circle_outline,
                          size: 20,
                          color: AppColors.textSecondary(context),
                        ),
                        const Spacer(),
                        Text(
                          title,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            fontSize: 12,
                            fontWeight: isSelected
                                ? FontWeight.bold
                                : FontWeight.w500,
                            color: AppColors.textPrimary(context),
                          ),
                        ),
                      ],
                    ),
                  ),
                );
              },
            ),
          ),
          const SizedBox(height: 16),

          // Details Area
          Expanded(
            child: state.selectedStreamId != null
                ? LiveStreamAnalyticsScreen(
                    streamId: state.selectedStreamId!,
                    isEmbedded: true,
                  )
                : Column(
                    children: [
                      Padding(
                        padding: const EdgeInsets.symmetric(horizontal: 16),
                        child: Row(
                          children: [
                            Expanded(
                              child: _buildSummaryCard(
                                loc.t("analyticsRevenue"),
                                '${NumberFormat('#,##0', 'tr_TR').format(totalRev)} teqlik',
                                Icons.monetization_on,
                                const Color(0xFF22C55E),
                                context,
                              ),
                            ),
                            const SizedBox(width: 12),
                            Expanded(
                              child: _buildSummaryCard(
                                loc.t("audienceTotalViewers"),
                                '$totalViewers',
                                Icons.visibility,
                                const Color(0xFF8B5CF6),
                                context,
                              ),
                            ),
                          ],
                        ),
                      ),
                      const SizedBox(height: 16),
                      Expanded(
                        child: ListView.builder(
                          padding: const EdgeInsets.symmetric(horizontal: 16),
                          itemCount: filtered.length,
                          itemBuilder: (context, index) {
                            final s = filtered[index];
                            final startedAtStr = s['started_at'] as String?;
                            final title = s['title'] as String? ?? 'Untitled';
                            final viewers = s['viewer_count'] as int? ?? 0;
                            final rev = s['revenue'] as num? ?? 0;

                            String dateStr = '';
                            if (startedAtStr != null) {
                              try {
                                final dt = DateTime.parse(
                                  startedAtStr,
                                ).toLocal();
                                dateStr = DateFormat(
                                  'dd MMM yyyy HH:mm',
                                ).format(dt);
                              } catch (_) {}
                            }

                            return Container(
                              margin: const EdgeInsets.only(bottom: 12),
                              decoration: BoxDecoration(
                                color: AppColors.card(context),
                                borderRadius: BorderRadius.circular(16),
                                border: Border.all(
                                  color: AppColors.border(context),
                                ),
                                boxShadow: [
                                  BoxShadow(
                                    color: Colors.black.withValues(alpha: 0.05),
                                    blurRadius: 10,
                                    offset: const Offset(0, 4),
                                  ),
                                ],
                              ),
                              child: Material(
                                color: Colors.transparent,
                                child: InkWell(
                                  borderRadius: BorderRadius.circular(16),
                                  onTap: () => viewModel.selectStream(s['id']),
                                  child: Padding(
                                    padding: const EdgeInsets.all(16),
                                    child: Row(
                                      children: [
                                        Container(
                                          width: 48,
                                          height: 48,
                                          decoration: BoxDecoration(
                                            gradient: const LinearGradient(
                                              colors: [
                                                Color(0xFF8B5CF6),
                                                Color(0xFF6366F1),
                                              ],
                                            ),
                                            borderRadius: BorderRadius.circular(
                                              12,
                                            ),
                                          ),
                                          child: const Icon(
                                            Icons.podcasts,
                                            color: Colors.white,
                                          ),
                                        ),
                                        const SizedBox(width: 16),
                                        Expanded(
                                          child: Column(
                                            crossAxisAlignment:
                                                CrossAxisAlignment.start,
                                            children: [
                                              Text(
                                                title,
                                                style: const TextStyle(
                                                  fontWeight: FontWeight.w700,
                                                  fontSize: 16,
                                                ),
                                                maxLines: 1,
                                                overflow: TextOverflow.ellipsis,
                                              ),
                                              const SizedBox(height: 4),
                                              Text(
                                                dateStr,
                                                style: TextStyle(
                                                  color:
                                                      AppColors.textSecondary(
                                                        context,
                                                      ),
                                                  fontSize: 12,
                                                ),
                                              ),
                                            ],
                                          ),
                                        ),
                                        Column(
                                          crossAxisAlignment:
                                              CrossAxisAlignment.end,
                                          children: [
                                            Text(
                                              '${NumberFormat('#,##0', 'tr_TR').format(rev)} teqlik',
                                              style: const TextStyle(
                                                fontWeight: FontWeight.w800,
                                                color: Color(0xFF22C55E),
                                              ),
                                            ),
                                            const SizedBox(height: 4),
                                            Row(
                                              children: [
                                                const Icon(
                                                  Icons.visibility,
                                                  size: 12,
                                                  color: Colors.grey,
                                                ),
                                                const SizedBox(width: 4),
                                                Text(
                                                  '$viewers',
                                                  style: const TextStyle(
                                                    fontSize: 12,
                                                    color: Colors.grey,
                                                  ),
                                                ),
                                              ],
                                            ),
                                          ],
                                        ),
                                      ],
                                    ),
                                  ),
                                ),
                              ),
                            );
                          },
                        ),
                      ),
                    ],
                  ),
          ),
        ],
      );
    }

    if (widget.isEmbedded) {
      return bodyContent;
    }

    return Scaffold(
      backgroundColor: AppColors.bg(context),
      appBar: AppBar(
        title: Text(
          loc.t("proToolStreamHistoryTitle"),
          style: const TextStyle(fontWeight: FontWeight.w700),
        ),
        backgroundColor: AppColors.bg(context),
        elevation: 0,
        actions: [
          IconButton(icon: const Icon(Icons.refresh), onPressed: () => viewModel.fetchHistory()),
        ],
      ),
      body: bodyContent,
    );
  }
  Widget _buildSummaryCard(
    String title,
    String value,
    IconData icon,
    Color color,
    BuildContext context,
  ) {
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: AppColors.card(context),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: AppColors.border(context)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(icon, size: 16, color: color),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  title,
                  style: TextStyle(
                    color: AppColors.textSecondary(context),
                    fontSize: 12,
                    fontWeight: FontWeight.w600,
                  ),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Text(
            value,
            style: TextStyle(
              color: AppColors.textPrimary(context),
              fontSize: 18,
              fontWeight: FontWeight.w800,
            ),
          ),
        ],
      ),
    );
  }
}
