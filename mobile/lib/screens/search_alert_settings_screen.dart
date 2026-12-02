import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../config/app_colors.dart';
import '../config/theme.dart';
import '../services/localization_service.dart';
import '../ui_library/components/overlays/teq_snackbar.dart';
import '../repositories/search_alert_repository.dart';
import 'viewmodels/notification_settings_view_model.dart';
import 'viewmodels/search_alert_settings_view_model.dart';

class SearchAlertSettingsScreen extends ConsumerStatefulWidget {
  const SearchAlertSettingsScreen({super.key});

  @override
  ConsumerState<SearchAlertSettingsScreen> createState() =>
      _SearchAlertSettingsScreenState();
}

class _SearchAlertSettingsScreenState
    extends ConsumerState<SearchAlertSettingsScreen> {
  final _searchController = TextEditingController();
  bool _searchVisible = false;

  @override
  void dispose() {
    _searchController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final loc = ref.watch(localizationProvider);
    final alertsAsync = ref.watch(searchAlertSettingsProvider);
    final notifState = ref.watch(notificationSettingsProvider);
    final notifEnabled = notifState.value?.prefs['search_alert'] ?? true;

    return Scaffold(
      backgroundColor: AppColors.bg(context),
      appBar: AppBar(
        backgroundColor: AppColors.navBar(context),
        foregroundColor: AppColors.textPrimary(context),
        elevation: 0,
        title: _searchVisible
            ? _SearchBar(
                controller: _searchController,
                hint: loc.t('searchAlertSettingsSearchHint'),
                onChanged: (q) => ref
                    .read(searchAlertSettingsProvider.notifier)
                    .setSearchQuery(q),
              )
            : Text(
                loc.t('searchAlertSettingsTitle'),
                style: TextStyle(
                  fontSize: 16,
                  fontWeight: FontWeight.w600,
                  color: AppColors.textPrimary(context),
                ),
              ),
        actions: [
          IconButton(
            icon: Icon(
              _searchVisible ? Icons.close : Icons.search,
              color: AppColors.textPrimary(context),
            ),
            onPressed: () {
              setState(() => _searchVisible = !_searchVisible);
              if (!_searchVisible) {
                _searchController.clear();
                ref
                    .read(searchAlertSettingsProvider.notifier)
                    .setSearchQuery('');
              }
            },
          ),
        ],
      ),
      body: alertsAsync.when(
        data: (state) => _Body(
          notifEnabled: notifEnabled,
          state: state,
          onDelete: (id) => _confirmDelete(context, loc, id),
          onRename: (id, currentName) =>
              _showRenameDialog(context, loc, id, currentName),
        ),
        loading: () => const Center(child: CircularProgressIndicator()),
        error: (e, _) => Center(
          child: Text(
            loc.t('errorGenericRetry'),
            style: TextStyle(color: Theme.of(context).colorScheme.error),
          ),
        ),
      ),
    );
  }

  Future<void> _confirmDelete(
      BuildContext context, TranslationPack loc, int id) async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: AppColors.card(context),
        title: Text(
          loc.t('searchAlertDeleteConfirm'),
          style: TextStyle(
            fontSize: 15,
            color: AppColors.textPrimary(context),
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: Text(
              loc.t('btnCancel'),
              style: TextStyle(color: AppColors.textSecondary(context)),
            ),
          ),
          TextButton(
            onPressed: () => Navigator.pop(ctx, true),
            child: Text(
              loc.t('btnDelete'),
              style: const TextStyle(color: Colors.red),
            ),
          ),
        ],
      ),
    );
    if (confirmed == true && mounted) {
      await ref.read(searchAlertSettingsProvider.notifier).deleteAlert(id);
      if (mounted) {
        TeqSnackBar.show(
          message: loc.t('searchAlertCreated').contains('✓')
              ? '✓ Alarm silindi'
              : 'Alarm silindi',
          type: TeqSnackBarType.success,
        );
      }
    }
  }

  Future<void> _showRenameDialog(
    BuildContext context,
    TranslationPack loc,
    int id,
    String? currentName,
  ) async {
    final controller = TextEditingController(text: currentName ?? '');
    final newName = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: AppColors.card(context),
        title: Text(
          loc.t('searchAlertRenameTitle'),
          style: TextStyle(
            fontSize: 15,
            fontWeight: FontWeight.w600,
            color: AppColors.textPrimary(context),
          ),
        ),
        content: TextField(
          controller: controller,
          autofocus: true,
          maxLength: 100,
          style: TextStyle(color: AppColors.textPrimary(context)),
          decoration: InputDecoration(
            hintText: loc.t('searchAlertRenameHint'),
            hintStyle: TextStyle(color: AppColors.textSecondary(context)),
            counterStyle: TextStyle(color: AppColors.textTertiary(context)),
            enabledBorder: UnderlineInputBorder(
              borderSide: BorderSide(color: AppColors.border(context)),
            ),
            focusedBorder: const UnderlineInputBorder(
              borderSide: BorderSide(color: kPrimary),
            ),
          ),
          onSubmitted: (v) => Navigator.pop(ctx, v),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx),
            child: Text(
              loc.t('btnCancel'),
              style: TextStyle(color: AppColors.textSecondary(context)),
            ),
          ),
          TextButton(
            onPressed: () => Navigator.pop(ctx, controller.text),
            child: Text(
              loc.t('btnSave'),
              style: const TextStyle(color: kPrimary),
            ),
          ),
        ],
      ),
    );
    controller.dispose();
    if (newName != null && mounted) {
      await ref
          .read(searchAlertSettingsProvider.notifier)
          .renameAlert(id, newName);
    }
  }
}

// ── Body ──────────────────────────────────────────────────────────────────────

class _Body extends ConsumerWidget {
  final bool notifEnabled;
  final SearchAlertSettingsState state;
  final void Function(int id) onDelete;
  final void Function(int id, String? currentName) onRename;

  const _Body({
    required this.notifEnabled,
    required this.state,
    required this.onDelete,
    required this.onRename,
  });

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final loc = ref.watch(localizationProvider);
    final alerts = state.filtered;

    return ListView(
      padding: const EdgeInsets.symmetric(vertical: 12),
      children: [
        // ── Bildirim toggle ──────────────────────────────────────────────────
        _SectionHeader(loc.t('notifSettingsSearchAlertTitle')),
        const SizedBox(height: 6),
        _ToggleTile(
          icon: Icons.notifications_outlined,
          label: loc.t('notifSettingsSearchAlertTitle'),
          subtitle: loc.t('notifSettingsSearchAlertDesc'),
          value: notifEnabled,
          onChanged: (v) => ref
              .read(notificationSettingsProvider.notifier)
              .togglePref('search_alert', v),
        ),
        const SizedBox(height: 20),
        // ── Alarm listesi ────────────────────────────────────────────────────
        Row(
          crossAxisAlignment: CrossAxisAlignment.center,
          children: [
            Expanded(
              child: _SectionHeader(
                '${loc.t('searchAlertSettingsTitle')} (${state.alerts.length}/5)',
              ),
            ),
          ],
        ),
        const SizedBox(height: 6),
        if (alerts.isEmpty)
          _EmptyState(
            message: state.searchQuery.isNotEmpty
                ? loc.t('errorGenericRetry')
                : loc.t('searchAlertSettingsEmpty'),
            isSearch: state.searchQuery.isNotEmpty,
          )
        else
          ...alerts.map(
            (alert) => _AlertTile(
              key: Key('alert_${alert.id}'),
              alert: alert,
              noNameLabel: loc.t('searchAlertNoName'),
              onDelete: () => onDelete(alert.id),
              onRename: () => onRename(alert.id, alert.name),
            ),
          ),
        const SizedBox(height: 8),
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 16),
          child: Text(
            loc.t('searchAlertLimitHint'),
            style: TextStyle(
              fontSize: 12,
              color: AppColors.textTertiary(context),
            ),
          ),
        ),
        const SizedBox(height: 24),
      ],
    );
  }
}

// ── Section header ────────────────────────────────────────────────────────────

class _SectionHeader extends StatelessWidget {
  final String text;
  const _SectionHeader(this.text);

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.symmetric(horizontal: 16),
        child: Text(
          text,
          style: TextStyle(
            fontSize: 13,
            fontWeight: FontWeight.w600,
            color: AppColors.textSecondary(context),
            letterSpacing: 0.3,
          ),
        ),
      );
}

// ── Toggle tile ───────────────────────────────────────────────────────────────

class _ToggleTile extends StatelessWidget {
  final IconData icon;
  final String label;
  final String subtitle;
  final bool value;
  final ValueChanged<bool> onChanged;

  const _ToggleTile({
    required this.icon,
    required this.label,
    required this.subtitle,
    required this.value,
    required this.onChanged,
  });

  @override
  Widget build(BuildContext context) => Container(
        margin: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
        decoration: BoxDecoration(
          color: AppColors.card(context),
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: AppColors.border(context)),
        ),
        child: ListTile(
          contentPadding:
              const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
          leading: Icon(
            icon,
            color: value ? kPrimary : AppColors.iconColor(context),
            size: 22,
          ),
          title: Text(
            label,
            style: TextStyle(
              fontSize: 14,
              fontWeight: FontWeight.w500,
              color: AppColors.textPrimary(context),
            ),
          ),
          subtitle: Text(
            subtitle,
            style: TextStyle(
              fontSize: 12,
              color: AppColors.textSecondary(context),
            ),
          ),
          trailing: Switch(
            value: value,
            activeThumbColor: kPrimary,
            onChanged: onChanged,
          ),
        ),
      );
}

// ── Alert tile ────────────────────────────────────────────────────────────────

class _AlertTile extends StatelessWidget {
  final SearchAlertItem alert;
  final String noNameLabel;
  final VoidCallback onDelete;
  final VoidCallback onRename;

  const _AlertTile({
    super.key,
    required this.alert,
    required this.noNameLabel,
    required this.onDelete,
    required this.onRename,
  });

  String _buildContent() {
    final parts = <String>[];
    if (alert.query?.isNotEmpty == true) parts.add('"${alert.query}"');
    if (alert.category?.isNotEmpty == true) parts.add(alert.category!);
    if (alert.maxPrice != null) {
      parts.add('≤ ₺${alert.maxPrice!.toStringAsFixed(0)}');
    }
    return parts.join(' · ');
  }

  @override
  Widget build(BuildContext context) {
    final displayName =
        alert.name?.isNotEmpty == true ? alert.name! : noNameLabel;
    final content = _buildContent();

    return Container(
      margin: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
      decoration: BoxDecoration(
        color: AppColors.card(context),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: AppColors.border(context)),
      ),
      child: ListTile(
        contentPadding:
            const EdgeInsets.symmetric(horizontal: 16, vertical: 6),
        leading: Container(
          width: 36,
          height: 36,
          decoration: BoxDecoration(
            color: kPrimary.withOpacity(0.1),
            borderRadius: BorderRadius.circular(10),
          ),
          child: const Icon(Icons.saved_search_outlined,
              color: kPrimary, size: 18),
        ),
        title: Text(
          displayName,
          style: TextStyle(
            fontSize: 14,
            fontWeight: FontWeight.w600,
            color: AppColors.textPrimary(context),
          ),
        ),
        subtitle: content.isNotEmpty
            ? Text(
                content,
                style: TextStyle(
                  fontSize: 12,
                  color: AppColors.textSecondary(context),
                ),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
              )
            : null,
        trailing: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            IconButton(
              icon: Icon(
                Icons.edit_outlined,
                size: 18,
                color: AppColors.iconColor(context),
              ),
              onPressed: onRename,
              splashRadius: 20,
            ),
            IconButton(
              icon: const Icon(Icons.delete_outline, size: 18, color: Colors.red),
              onPressed: onDelete,
              splashRadius: 20,
            ),
          ],
        ),
      ),
    );
  }
}

// ── Empty state ───────────────────────────────────────────────────────────────

class _EmptyState extends StatelessWidget {
  final String message;
  final bool isSearch;

  const _EmptyState({required this.message, required this.isSearch});

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.symmetric(horizontal: 32, vertical: 24),
        child: Column(
          children: [
            Icon(
              isSearch ? Icons.search_off_outlined : Icons.notifications_none,
              size: 48,
              color: AppColors.textTertiary(context),
            ),
            const SizedBox(height: 12),
            Text(
              message,
              textAlign: TextAlign.center,
              style: TextStyle(
                fontSize: 14,
                color: AppColors.textSecondary(context),
                height: 1.5,
              ),
            ),
          ],
        ),
      );
}

// ── AppBar search bar ─────────────────────────────────────────────────────────

class _SearchBar extends StatelessWidget {
  final TextEditingController controller;
  final String hint;
  final ValueChanged<String> onChanged;

  const _SearchBar({
    required this.controller,
    required this.hint,
    required this.onChanged,
  });

  @override
  Widget build(BuildContext context) => TextField(
        controller: controller,
        autofocus: true,
        onChanged: onChanged,
        style: TextStyle(
          color: AppColors.textPrimary(context),
          fontSize: 15,
        ),
        decoration: InputDecoration(
          hintText: hint,
          hintStyle: TextStyle(color: AppColors.textSecondary(context)),
          border: InputBorder.none,
        ),
      );
}
