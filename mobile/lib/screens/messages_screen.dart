import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'package:flutter/services.dart';
import 'package:audioplayers/audioplayers.dart';
import 'package:cached_network_image/cached_network_image.dart';
import '../services/image_cache_manager.dart';
import 'package:file_picker/file_picker.dart';
import 'package:flutter/gestures.dart';
import "package:flutter_riverpod/flutter_riverpod.dart";
import "package:flutter/material.dart";
import "../services/localization_service.dart";
import '../services/media_compressor.dart';
import '../providers/compression_progress_provider.dart';
import 'package:http/http.dart' as http;
import 'package:http_parser/http_parser.dart';
import 'package:image_picker/image_picker.dart';
import 'package:open_filex/open_filex.dart';
import 'package:path_provider/path_provider.dart';
import 'package:permission_handler/permission_handler.dart';
import 'package:record/record.dart';
import 'package:video_player/video_player.dart';
import 'package:teqlif/core/network/api_client.dart';
import '../config/app_colors.dart';
import '../config/theme.dart';
import '../utils/number_formatter.dart';
import '../services/connectivity_service.dart';
import '../services/notification_service.dart';
import '../services/offline_queue_service.dart';
import '../services/storage_service.dart';
import '../services/push_notification_service.dart';
import '../core/app_event_bus.dart';
import '../services/ws_service.dart';
import 'public_profile_screen.dart';
import 'follow_requests_screen.dart';
import '../ui_library/components/avatars/teq_avatar.dart';
import 'listing_detail_screen.dart';
import 'direct_sale_detail_screen.dart';
import 'purchase_detail_screen.dart';
import 'sale_detail_screen.dart';
import 'live/swipe_live_screen.dart';
import '../services/stream_service.dart';
import '../services/pip_service.dart';
import '../providers/pip_provider.dart';
import '../widgets/network_error_widget.dart';
import '../widgets/stale_data_banner.dart';
import '../core/app_exception.dart';
import '../core/error_mapper.dart';
import '../utils/error_helper.dart';
import '../core/media_constants.dart';
import '../services/auth_service.dart';
import '../services/call_service.dart';
import '../ui_library/components/inputs/teq_text_field.dart';
import '../ui_library/components/overlays/teq_snackbar.dart';
import '../core/upload_state.dart';
import '../ui_library/components/overlays/teq_bottom_sheet.dart';
import '../ui_library/components/overlays/teq_toast.dart';
import '../utils/call_permission_helper.dart';
import 'package:shimmer/shimmer.dart';
import '../utils/snackbar_helper.dart';
import 'my_ratings_screen.dart';
import 'subscription_tools_screen.dart';
import 'viewmodels/messages_view_model.dart';
import 'viewmodels/direct_chat_request_view_model.dart';
import 'viewmodels/message_thread_view_model.dart';
import '../models/direct_message.dart';
import '../ui_library/components/buttons/teq_voice_button.dart';
import '../core/user_tier.dart';

class MessagesScreen extends ConsumerStatefulWidget {
  const MessagesScreen({super.key});

  @override
  ConsumerState<MessagesScreen> createState() => MessagesScreenState();
}

class MessagesScreenState extends ConsumerState<MessagesScreen>
    with SingleTickerProviderStateMixin {
  late TabController _tabController;

  @override
  void initState() {
    super.initState();
    _tabController = TabController(length: 2, vsync: this);
    _tabController.addListener(_onTabChanged);
  }

  @override
  void dispose() {
    _tabController.removeListener(_onTabChanged);
    _tabController.dispose();
    super.dispose();
  }

  void switchToNotificationsTab() {
    if (_tabController.index != 1) {
      _tabController.animateTo(1);
    }
  }

  void refresh({bool bypassCache = false}) {
    PushNotificationService.notificationStream.add({});
  }

  void _onTabChanged() {
    if (!_tabController.indexIsChanging && _tabController.index == 1) {
      ref.read(messagesScreenViewModelProvider.notifier).markAllRead();
    }
  }

  @override
  Widget build(BuildContext context) {
    final loc = ref.watch(localizationProvider);
    final stateAsync = ref.watch(messagesScreenViewModelProvider);
    // .value → AsyncError state'de throw eder; .valueOrNull güvenli.
    final state = stateAsync.valueOrNull ?? const MessagesUiState();

    return Scaffold(
      appBar: AppBar(
        title: Text(loc.t("msgTabMessages")),
        bottom: TabBar(
          controller: _tabController,
          labelColor: kPrimary,
          unselectedLabelColor: const Color(0xFF9CA3AF),
          indicatorColor: kPrimary,
          tabs: [
            Tab(
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text(loc.t("msgTabMessages")),
                  if (state.requestCount > 0) ...[
                    const SizedBox(width: 6),
                    Container(
                      width: 8,
                      height: 8,
                      decoration: const BoxDecoration(
                        color: Colors.red,
                        shape: BoxShape.circle,
                      ),
                    ),
                  ],
                ],
              ),
            ),
            Tab(
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text(loc.t("msgTabNotifications")),
                  if (state.unreadNotifs > 0) ...[
                    const SizedBox(width: 6),
                    Container(
                      width: 8,
                      height: 8,
                      decoration: const BoxDecoration(
                        color: Colors.red,
                        shape: BoxShape.circle,
                      ),
                    ),
                  ],
                ],
              ),
            ),
          ],
        ),
      ),
      body: TabBarView(
        controller: _tabController,
        children: const [_MessagesTab(), _NotificationsTab()],
      ),
    );
  }
}

// ── Mesajlar Tab ──────────────────────────────────────────────────────────────

class _MessagesTab extends ConsumerStatefulWidget {
  const _MessagesTab();

  @override
  ConsumerState<_MessagesTab> createState() => _MessagesTabState();
}

// ─── Top-level helpers (shared by _MessagesTabState + _RequestsListTab) ──────

String _convTimeAgo(String? isoStr, TranslationPack loc) {
  if (isoStr == null) return '';
  try {
    final dt = DateTime.parse(isoStr).toLocal();
    final diff = DateTime.now().difference(dt);
    if (diff.inMinutes < 1) return loc.t("timeNow");
    if (diff.inMinutes < 60) return loc.t("timeMinAgo", {"n": diff.inMinutes.toString()});
    if (diff.inHours < 24) return loc.t("timeHoursAgo", {"n": diff.inHours.toString()});
    return loc.t("timeDaysAgo", {"n": diff.inDays.toString()});
  } catch (_) {
    return '';
  }
}

String _convLastMsg(Map<String, dynamic> data, TranslationPack loc) {
  final ct = data['content_type'] as String? ?? 'text';
  if (ct != 'text') {
    return switch (ct) {
      'image' => loc.t("msgLastPhoto"),
      'video' => loc.t("msgLastVideo"),
      'voice' => loc.t("msgLastVoice"),
      'file'  => loc.t("msgLastFile"),
      _       => loc.t("msgLastFile"),
    };
  }
  return (data['content'] as String?) ?? '';
}

// ─────────────────────────────────────────────────────────────────────────────

class _MessagesTabState extends ConsumerState<_MessagesTab>
    with SingleTickerProviderStateMixin {
  late final TabController _innerTab;

  @override
  void initState() {
    super.initState();
    _innerTab = TabController(length: 2, vsync: this);
  }

  @override
  void dispose() {
    _innerTab.dispose();
    super.dispose();
  }

  /// WS üzerinden gelen mesajı HTTP isteği atmadan anında listeye yansıtır.
  /// Bilinmeyen gönderici (yeni konuşma) varsa API'ya fallback yapar.
  String _lastMsgPreview(Map<String, dynamic> data, TranslationPack loc) {
    final ct = data['content_type'] as String? ?? 'text';
    if (ct != 'text') {
      return switch (ct) {
        'image' => loc.t("msgLastPhoto"),
        'video' => loc.t("msgLastVideo"),
        'voice' => loc.t("msgLastVoice"),
        'file' => loc.t("msgLastFile"),
        _ => loc.t("msgLastFile"),
      };
    }
    return (data['content'] as String?) ?? '';
  }



  Future<void> _deleteConversation(int otherId) async {
    final loc = ref.read(localizationProvider);
    final confirmed = await showModalBottomSheet<bool>(
      context: context,
      builder: (ctx) => SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const SizedBox(height: 8),
            Container(
              width: 36,
              height: 4,
              decoration: BoxDecoration(
                color: Colors.grey.shade300,
                borderRadius: BorderRadius.circular(2),
              ),
            ),
            const SizedBox(height: 16),
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 24),
              child: Text(
                loc.t("msgDeleteConversationConfirm"),
                textAlign: TextAlign.center,
              ),
            ),
            const SizedBox(height: 16),
            ListTile(
              leading: const Icon(Icons.delete_outline, color: Colors.red),
              title: Text(
                loc.t("msgDeleteConversation"),
                style: const TextStyle(color: Colors.red),
              ),
              onTap: () => Navigator.pop(ctx, true),
            ),
            ListTile(
              leading: const Icon(Icons.close),
              title: Text(loc.t("btnCancel")),
              onTap: () => Navigator.pop(ctx, false),
            ),
            const SizedBox(height: 8),
          ],
        ),
      ),
    );
    if (confirmed != true || !mounted) return;
    
    final ok = await ref.read(messagesTabViewModelProvider.notifier).deleteConversation(otherId);
    if (!mounted) return;
    
    if (ok) {
      TeqSnackBar.show(message: loc.t("msgDeleteConversationSuccess"));
    } else {
      TeqSnackBar.show(message: loc.t("msgDeleteConversationFailed"));
    }
  }

  String _timeAgo(String? isoStr) {
    if (isoStr == null) return '';
    try {
      final loc = ref.read(localizationProvider);
      final dt = DateTime.parse(isoStr).toLocal();
      final diff = DateTime.now().difference(dt);
      if (diff.inMinutes < 1) return loc.t("timeNow");
      if (diff.inMinutes < 60) return loc.t("timeMinAgo", {"n": diff.inMinutes.toString()});
      if (diff.inHours < 24) return loc.t("timeHoursAgo", {"n": diff.inHours.toString()});
      return loc.t("timeDaysAgo", {"n": diff.inDays.toString()});
    } catch (_) {
      return '';
    }
  }

  @override
  Widget build(BuildContext context) {
    final loc = ref.watch(localizationProvider);
    final stateAsync = ref.watch(messagesTabViewModelProvider);
    final state = stateAsync.value ?? const ConversationsUiState();
    final requestCount = ref.watch(requestsTabViewModelProvider).value?.conversations.length ?? 0;

    return Column(
      children: [
        TabBar(
          controller: _innerTab,
          labelColor: kPrimary,
          unselectedLabelColor: const Color(0xFF9CA3AF),
          indicatorColor: kPrimary,
          tabs: [
            Tab(text: loc.t('msgTabInbox')),
            Tab(
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text(loc.t('msgTabRequests')),
                  if (requestCount > 0) ...[
                    const SizedBox(width: 6),
                    Container(
                      width: 8,
                      height: 8,
                      decoration: const BoxDecoration(
                        color: Colors.red,
                        shape: BoxShape.circle,
                      ),
                    ),
                  ],
                ],
              ),
            ),
          ],
        ),
        Expanded(
          child: TabBarView(
            controller: _innerTab,
            physics: const NeverScrollableScrollPhysics(),
            children: [
              _buildConversationsContent(loc, state),
              const _RequestsListTab(),
            ],
          ),
        ),
      ],
    );
  }

  Widget _buildConversationsContent(TranslationPack loc, ConversationsUiState state) {
    if (state.loading) {
      return const Center(child: CircularProgressIndicator(color: kPrimary));
    }
    if (state.hasError && state.conversations.isEmpty) {
      return NetworkErrorWidget(scrollable: true, onRetry: () => ref.read(messagesTabViewModelProvider.notifier).load());
    }
    if (state.conversations.isEmpty) {
      return Center(
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            const Icon(
              Icons.chat_bubble_outline,
              size: 64,
              color: Color(0xFFD1D5DB),
            ),
            const SizedBox(height: 16),
            Text(
              loc.t("msgNoMessages"),
              style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w600),
            ),
            const SizedBox(height: 8),
            Text(loc.t("msgNoMessagesDesc"), textAlign: TextAlign.center),
          ],
        ),
      );
    }
    return Column(
      children: [
        if (state.hasError) _buildErrorBanner(),
        Expanded(
          child: RefreshIndicator(
            color: kPrimary,
            onRefresh: () async => ref.read(messagesTabViewModelProvider.notifier).load(silent: true),
            child: ListView.separated(
              itemCount: state.conversations.length,
              separatorBuilder: (_, _) => const Divider(height: 1, indent: 72),
              itemBuilder: (context, i) {
                final conv = state.conversations[i];
                final username = conv['username'] as String? ?? '';
                final fullName = conv['full_name'] as String? ?? username;
                final loc = ref.read(localizationProvider);
                final lastMsg = _lastMsgPreview({
                  'content_type': conv['last_message_type'] ?? 'text',
                  'content': conv['last_message'] ?? '',
                }, loc);
                final lastAt = conv['last_at'] as String?;
                final unread = (conv['unread_count'] as int?) ?? 0;
                final otherId = (conv['user_id'] as int?) ?? 0;
                final initial = (fullName.isNotEmpty ? fullName[0] : '?')
                    .toUpperCase();

                final otherAvatarUrl =
                    conv['profile_image_thumb_url'] as String?;
                final hasArchive = (conv['has_archive'] as bool?) ?? false;
                final convUserType =
                    conv['user_type'] as String? ?? 'standard';
                final convHasStory = (conv['has_story'] as bool?) ?? false;
                final convIsLive = (conv['is_live'] as bool?) ?? false;
                final convStreamId = conv['active_stream_id'] as int?;
                final resolvedAvatarUrl = otherAvatarUrl != null &&
                        otherAvatarUrl.isNotEmpty
                    ? ref.read(apiClientProvider).imgUrl(otherAvatarUrl)
                    : null;

                return ListTile(
                  leading: TeqAvatar(
                    size: 46,
                    imageUrl: resolvedAvatarUrl,
                    username: username,
                    userType: convUserType,
                    hasStory: convHasStory,
                    isLive: convIsLive,
                    activeStreamId: convStreamId,
                    userId: otherId,
                  ),
                  title: Row(
                    children: [
                      Expanded(
                        child: Text(
                          fullName,
                          style: TextStyle(
                            fontWeight: unread > 0
                                ? FontWeight.bold
                                : FontWeight.w500,
                          ),
                        ),
                      ),
                      Text(
                        _timeAgo(lastAt),
                        style: const TextStyle(
                          fontSize: 11,
                          color: Color(0xFF9CA3AF),
                        ),
                      ),
                    ],
                  ),
                  subtitle: Row(
                    children: [
                      Expanded(
                        child: Text(
                          lastMsg,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            color: unread > 0
                                ? const Color(0xFF374151)
                                : const Color(0xFF9CA3AF),
                            fontWeight: unread > 0
                                ? FontWeight.w500
                                : FontWeight.normal,
                          ),
                        ),
                      ),
                      if (unread > 0)
                        Container(
                          margin: const EdgeInsetsDirectional.only(start: 6),
                          padding: const EdgeInsets.symmetric(
                            horizontal: 6,
                            vertical: 2,
                          ),
                          decoration: const BoxDecoration(
                            color: kPrimary,
                            borderRadius: BorderRadius.all(Radius.circular(10)),
                          ),
                          child: Text(
                            '$unread',
                            style: const TextStyle(
                              color: Colors.white,
                              fontSize: 11,
                            ),
                          ),
                        ),
                    ],
                  ),
                  onTap: () {
                    Navigator.push(
                      context,
                      MaterialPageRoute(
                        builder: (_) => DirectChatScreen(
                          otherUserId: otherId,
                          displayName: fullName,
                          otherHandle: username,
                          otherAvatarUrl: otherAvatarUrl,
                          hasArchive: hasArchive,
                        ),
                      ),
                    ).then((_) {
                      ref.read(messagesTabViewModelProvider.notifier).load(silent: true);
                      PushNotificationService.badgeRefreshNeeded.add(null);
                    });
                  },
                  onLongPress: () => _deleteConversation(otherId),
                );
              },
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildErrorBanner() {
    final loc = ref.read(localizationProvider);
    return Material(
      color: Colors.orange.withValues(alpha: 0.12),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 6),
        child: Row(
          children: [
            const Icon(
              Icons.warning_amber_rounded,
              size: 16,
              color: Colors.orange,
            ),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                loc.t("messagesUpdateFailed"),
                style: const TextStyle(fontSize: 12, color: Colors.orange),
              ),
            ),
            TextButton(
              onPressed: () => ref.read(messagesTabViewModelProvider.notifier).load(),
              style: TextButton.styleFrom(
                padding: EdgeInsets.zero,
                minimumSize: const Size(0, 0),
                tapTargetSize: MaterialTapTargetSize.shrinkWrap,
              ),
              child: Text(
                loc.t("btnRefresh"),
                style: const TextStyle(fontSize: 12),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

// ── İstekler Tab ─────────────────────────────────────────────────────────────

class _RequestsListTab extends ConsumerWidget {
  const _RequestsListTab();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final loc = ref.watch(localizationProvider);
    final stateAsync = ref.watch(requestsTabViewModelProvider);
    final state = stateAsync.value ?? const ConversationsUiState();

    if (state.loading) {
      return const Center(child: CircularProgressIndicator(color: kPrimary));
    }
    if (state.hasError && state.conversations.isEmpty) {
      return NetworkErrorWidget(
        scrollable: true,
        onRetry: () => ref.read(requestsTabViewModelProvider.notifier).load(),
      );
    }
    if (state.conversations.isEmpty) {
      return Center(
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            const Icon(
              Icons.mark_email_unread_outlined,
              size: 64,
              color: Color(0xFFD1D5DB),
            ),
            const SizedBox(height: 16),
            Text(
              loc.t("msgNoRequests"),
              style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w600),
            ),
            const SizedBox(height: 8),
            Text(loc.t("msgNoRequestsDesc"), textAlign: TextAlign.center),
          ],
        ),
      );
    }

    Future<void> dismissRequest(int otherId) async {
      final confirmed = await showModalBottomSheet<bool>(
        context: context,
        builder: (ctx) => SafeArea(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const SizedBox(height: 8),
              Container(
                width: 36,
                height: 4,
                decoration: BoxDecoration(
                  color: Colors.grey.shade300,
                  borderRadius: BorderRadius.circular(2),
                ),
              ),
              const SizedBox(height: 16),
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 24),
                child: Text(
                  loc.t("msgDismissRequestConfirm"),
                  textAlign: TextAlign.center,
                ),
              ),
              const SizedBox(height: 16),
              ListTile(
                leading: const Icon(Icons.delete_outline, color: Colors.red),
                title: Text(
                  loc.t("msgDismissRequest"),
                  style: const TextStyle(color: Colors.red),
                ),
                onTap: () => Navigator.pop(ctx, true),
              ),
              ListTile(
                leading: const Icon(Icons.close),
                title: Text(loc.t("btnCancel")),
                onTap: () => Navigator.pop(ctx, false),
              ),
              const SizedBox(height: 8),
            ],
          ),
        ),
      );
      if (confirmed != true) return;
      try {
        await ref.read(notificationServiceProvider).dismissMessageRequest(otherId);
        ref.read(requestsTabViewModelProvider.notifier).load(silent: true);
        TeqSnackBar.show(message: loc.t("msgDismissRequestSuccess"));
      } catch (_) {
        TeqSnackBar.show(message: loc.t("msgDismissRequestFailed"));
      }
    }

    return RefreshIndicator(
      color: kPrimary,
      onRefresh: () async => ref.read(requestsTabViewModelProvider.notifier).load(silent: true),
      child: ListView.separated(
        itemCount: state.conversations.length,
        separatorBuilder: (_, _) => const Divider(height: 1, indent: 72),
        itemBuilder: (context, i) {
          final conv = state.conversations[i];
          final username = conv['username'] as String? ?? '';
          final fullName = conv['full_name'] as String? ?? username;
          final lastMsg = _convLastMsg({
            'content_type': conv['last_message_type'] ?? 'text',
            'content': conv['last_message'] ?? '',
          }, loc);
          final lastAt = conv['last_at'] as String?;
          final unread = (conv['unread_count'] as int?) ?? 0;
          final otherId = (conv['user_id'] as int?) ?? 0;
          final initial = (fullName.isNotEmpty ? fullName[0] : '?').toUpperCase();
          final otherAvatarUrl = conv['profile_image_thumb_url'] as String?;
          final hasArchive = (conv['has_archive'] as bool?) ?? false;
          final reqResolvedUrl = otherAvatarUrl != null &&
                  otherAvatarUrl.isNotEmpty
              ? ref.read(apiClientProvider).imgUrl(otherAvatarUrl)
              : null;

          return ListTile(
            leading: TeqAvatar(
              size: 46,
              imageUrl: reqResolvedUrl,
              username: username,
              userType: conv['user_type'] as String? ?? 'standard',
              hasStory: (conv['has_story'] as bool?) ?? false,
              isLive: (conv['is_live'] as bool?) ?? false,
              activeStreamId: conv['active_stream_id'] as int?,
              userId: otherId,
            ),
            title: Row(
              children: [
                Expanded(
                  child: Text(
                    fullName,
                    style: TextStyle(
                      fontWeight: unread > 0 ? FontWeight.bold : FontWeight.w500,
                    ),
                  ),
                ),
                Text(
                  _convTimeAgo(lastAt, loc),
                  style: const TextStyle(fontSize: 11, color: Color(0xFF9CA3AF)),
                ),
              ],
            ),
            subtitle: Row(
              children: [
                Expanded(
                  child: Text(
                    lastMsg,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      color: unread > 0
                          ? const Color(0xFF374151)
                          : const Color(0xFF9CA3AF),
                      fontWeight: unread > 0 ? FontWeight.w500 : FontWeight.normal,
                    ),
                  ),
                ),
                if (unread > 0)
                  Container(
                    margin: const EdgeInsetsDirectional.only(start: 6),
                    padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                    decoration: const BoxDecoration(
                      color: kPrimary,
                      borderRadius: BorderRadius.all(Radius.circular(10)),
                    ),
                    child: Text(
                      '$unread',
                      style: const TextStyle(color: Colors.white, fontSize: 11),
                    ),
                  ),
              ],
            ),
            onTap: () {
              Navigator.push(
                context,
                MaterialPageRoute(
                  builder: (_) => DirectChatScreen(
                    otherUserId: otherId,
                    displayName: fullName,
                    otherHandle: username,
                    otherAvatarUrl: otherAvatarUrl,
                    isRequest: true,
                    hasArchive: hasArchive,
                  ),
                ),
              ).then((_) {
                ref.read(requestsTabViewModelProvider.notifier).load(silent: true);
                ref.read(messagesTabViewModelProvider.notifier).load(silent: true);
              });
            },
            onLongPress: () => dismissRequest(otherId),
          );
        },
      ),
    );
  }
}

// ── Bildirimler Tab ───────────────────────────────────────────────────────────

class _NotificationsTab extends ConsumerStatefulWidget {
  const _NotificationsTab();

  @override
  ConsumerState<_NotificationsTab> createState() => _NotificationsTabState();
}

class _NotificationsTabState extends ConsumerState<_NotificationsTab> {
  // Helpers for localization
  String _timeAgo(String? isoStr) {
    if (isoStr == null) return '';
    try {
      final loc = ref.read(localizationProvider);
      final dt = DateTime.parse(isoStr).toLocal();
      final diff = DateTime.now().difference(dt);
      if (diff.inMinutes < 1) return loc.t("timeNow");
      if (diff.inMinutes < 60) return loc.t("timeMinAgo", {"n": diff.inMinutes.toString()});
      if (diff.inHours < 24) return loc.t("timeHoursAgo", {"n": diff.inHours.toString()});
      return loc.t("timeDaysAgo", {"n": diff.inDays.toString()});
    } catch (_) {
      return '';
    }
  }

  String _localizeTitle(String? type, String title, TranslationPack loc) {
    final username = RegExp(r'@(\w+)').firstMatch(title)?.group(1) ?? '';
    return switch (type) {
      'message' => username.isNotEmpty ? loc.t("notifMessage", {"username": username}) : title,
      'follow' => username.isNotEmpty ? loc.t("notifFollow", {"username": username}) : title,
      'follow_request' =>
        username.isNotEmpty ? loc.t("notifFollowRequestTitle", {"username": username}) : title,
      'follow_accepted' =>
        username.isNotEmpty ? loc.t("notifFollowAcceptedTitle", {"username": username}) : title,
      'stream_started' =>
        username.isNotEmpty ? loc.t("notifStreamStarted", {"username": username}) : title,
      'new_bid' => username.isNotEmpty ? loc.t("notifNewBid", {"username": username}) : title,
      'new_listing' =>
        username.isNotEmpty ? loc.t("notifNewListing", {"username": username}) : title,
      'outbid' => loc.t("notifOutbid"),
      'smart_auction_alert' => loc.t("notifSmartAuctionAlert"),
      'budget_match' => loc.t("notifBudgetMatch"),
      'auction_won' => loc.t("notifAuctionWon"),
      'buy_it_now' => loc.t("notifBuyItNow"),
      'call_missed' =>
        username.isNotEmpty ? loc.t("notifCallMissed", {"username": username}) : title,
      'listing_deactivated' => loc.t("notifListingDeactivated"),
      'listing_deleted' => loc.t("notifListingDeleted"),
      'listing_removed' => loc.t("notifListingRemoved"),
      'price_drop_alert' => loc.t("notifPriceDrop"),
      'search_alert' => loc.t("notifSearchAlert"),
      'auction_ended' => loc.t("notifAuctionEnded"),
      'auction_cancelled' => loc.t("notifAuctionCancelled"),
      'referral' => loc.t("notifReferralTitle"),
      'churn_airdrop' => loc.t("notifChurnAirdropBuyer"),
      'churn_airdrop_buyer' => loc.t("notifChurnAirdropBuyer"),
      'churn_airdrop_seller' => loc.t("notifChurnAirdropSeller"),
      'rating_updated' => username.isNotEmpty
          ? loc.t("notifRatingUpdatedTitle", {"username": username})
          : title,
      'rating_reply' => username.isNotEmpty
          ? loc.t("notifRatingReplyTitle", {"username": username})
          : title,
      _ => title,
    };
  }

  String? _localizeBody(String? type, String? body, TranslationPack loc) {
    if (body == null || body.isEmpty) return body;
    switch (type) {
      case 'listing_removed':
        return loc.t("notifListingRemovedBody");
      case 'listing_deactivated':
        final qMatch = RegExp(r'"(.+?)"').firstMatch(body);
        if (qMatch != null) {
          return loc.t("notifListingDeactivatedBodySingle", {"title": qMatch.group(1)!});
        }
        final nMatch = RegExp(r'^(\d+)').firstMatch(body);
        if (nMatch != null) {
          return loc.t("notifListingDeactivatedBodyMultiple", {"count": int.parse(nMatch.group(1)!).toString()});
        }
        return body;
      case 'listing_deleted':
        final qMatch = RegExp(r'"(.+?)"').firstMatch(body);
        if (qMatch != null) {
          return loc.t("notifListingDeletedBodySingle", {"title": qMatch.group(1)!});
        }
        final nMatch = RegExp(r'^(\d+)').firstMatch(body);
        if (nMatch != null) {
          return loc.t("notifListingDeletedBodyMultiple", {"count": int.parse(nMatch.group(1)!).toString()});
        }
        return body;
      case 'outbid':
        if (body.contains(' — ')) {
          final dash = body.lastIndexOf(' — ');
          final item = body.substring(0, dash);
          final rest = body.substring(dash + 3);
          final colon = rest.lastIndexOf(': ');
          final price = colon >= 0 ? rest.substring(colon + 2) : rest;
          return loc.t("notifOutbidBody", {"item": item, "price": price});
        } else {
          final colon = body.lastIndexOf(': ');
          if (colon >= 0) {
            return loc.t("notifOutbidBodyNoItem", {"price": body.substring(colon + 2)});
          }
        }
        return body;
      case 'auction_ended':
        if (body.contains(' — ')) {
          final dash = body.lastIndexOf(' — ');
          final item = body.substring(0, dash);
          final rest = body.substring(dash + 3);
          final colon = rest.lastIndexOf(': ');
          final price = colon >= 0 ? rest.substring(colon + 2) : rest;
          return loc.t("notifAuctionEndedBody", {"item": item, "price": price});
        } else {
          final colon = body.lastIndexOf(': ');
          if (colon >= 0) {
            return loc.t("notifAuctionEndedBodyNoItem", {"price": body.substring(colon + 2)});
          }
        }
        return body;
      case 'auction_cancelled':
        if (body.contains(' — ')) {
          final dash = body.lastIndexOf(' — ');
          return loc.t("notifAuctionCancelledBody", {"item": body.substring(0, dash)});
        }
        return loc.t("notifAuctionCancelledBodyNoItem");
      case 'price_drop_alert':
        if (body.contains(' — ')) {
          final dash = body.lastIndexOf(' — ');
          final item = body.substring(0, dash);
          final rest = body.substring(dash + 3);
          // "artık 750 ₺" or "now 750 ₺" — price starts at first digit
          final priceMatch = RegExp(r'(\d[\d.,\s]*[^\s].*)$').firstMatch(rest);
          final price = priceMatch != null ? priceMatch.group(1)!.trim() : rest;
          return loc.t("notifPriceDropBody", {"item": item, "price": price});
        }
        return body;
      case 'call_missed':
        return loc.t("notifCallMissedBody");
      case 'churn_airdrop':
      case 'churn_airdrop_buyer':
        final amountB = int.tryParse(RegExp(r'\d+').firstMatch(body)?.group(0) ?? '');
        return amountB != null ? loc.t("notifChurnBodyBuyer", {"amount": amountB.toString()}) : body;
      case 'churn_airdrop_seller':
        final amountS = int.tryParse(RegExp(r'\d+').firstMatch(body)?.group(0) ?? '');
        return amountS != null ? loc.t("notifChurnBodySeller", {"amount": amountS.toString()}) : body;
      default:
        return body;
    }
  }

  IconData _iconForType(String? type) {
    return switch (type) {
      'follow' => Icons.person_add_rounded,
      'stream_started' => Icons.live_tv_rounded,
      'new_bid' => Icons.gavel_rounded,
      'outbid' => Icons.arrow_circle_up_rounded,
      'auction_won' => Icons.shopping_bag_rounded,
      'message' => Icons.chat_bubble_rounded,
      'smart_auction_alert' => Icons.bolt_rounded,
      'listing_deactivated' => Icons.pause_circle_rounded,
      'listing_deleted' => Icons.delete_outline_rounded,
      'call_missed' => Icons.phone_missed_rounded,
      'churn_airdrop_buyer' => Icons.card_giftcard_rounded,
      'churn_airdrop_seller' => Icons.card_giftcard_rounded,
      _ => Icons.notifications_rounded,
    };
  }

  Color _colorForType(String? type) {
    return switch (type) {
      'follow' => const Color(0xFF6366F1),
      'stream_started' => const Color(0xFFEF4444),
      'new_bid' => const Color(0xFFF97316),
      'outbid' => const Color(0xFFEF4444),
      'auction_won' => const Color(0xFF16A34A),
      'message' => const Color(0xFF0EA5E9),
      'smart_auction_alert' => const Color(0xFF8B5CF6),
      'call_missed' => const Color(0xFFEF4444),
      'churn_airdrop_buyer' => const Color(0xFF16A34A),
      'churn_airdrop_seller' => const Color(0xFF16A34A),
      'rating_updated' => const Color(0xFFF59E0B),
      'rating_reply' => const Color(0xFFF59E0B),
      _ => kPrimary,
    };
  }

  Future<void> _navigateToPurchaseDetail(String type, int id) async {
    final purchases = await ref.read(authServiceProvider).getMyPurchases();
    if (!mounted) return;
    final match = purchases.where((p) => p['id'] == id && p['type'] == type).firstOrNull;
    if (match != null) {
      Navigator.push(
        context,
        MaterialPageRoute(builder: (_) => PurchaseDetailScreen(purchase: match)),
      );
    }
  }

  Future<void> _navigate(Map<String, dynamic> notif) async {
    final type = notif['type'] as String? ?? '';
    final relatedId = notif['related_id'] as int?;
    final body = notif['body'] as String?;
    final title = notif['title'] as String? ?? '';

    String extractHandle(String t) =>
        RegExp(r'@(\w+)').firstMatch(t)?.group(1) ?? '';

    switch (type) {
      case 'follow_request':
        Navigator.push(
          context,
          MaterialPageRoute(builder: (_) => const FollowRequestsScreen()),
        );
        break;
      case 'follow_accepted':
      case 'follow':
      case 'call_missed':
      case 'story_liked':
        final username =
            (body != null && body.isNotEmpty && !body.contains(' '))
            ? body
            : extractHandle(title);
        if (username.isNotEmpty) {
          Navigator.push(
            context,
            MaterialPageRoute(
              builder: (_) => PublicProfileScreen(username: username),
            ),
          );
        }
      case 'stream_started':
      case 'new_bid':
      case 'outbid':
      case 'smart_auction_alert':
        if (relatedId != null && !StreamService.isHosting) {
          final active = await ref.read(streamServiceProvider).isStreamActive(relatedId);
          if (!mounted) return;
          if (!active) {
            final loc = ref.read(localizationProvider);
            TeqToast.info(loc.t("liveEnded"));
            return;
          }
          if (PipService.isVisible) {
            ProviderScope.containerOf(
              context,
              listen: false,
            ).read(pipProvider.notifier).disablePip();
            PipService.hidePip();
          }
          Navigator.push(
            context,
            MaterialPageRoute(
              builder: (_) => SwipeLiveScreen.single(streamId: relatedId),
            ),
          );
        }
      case 'listing_deactivated':
      case 'price_drop_alert':
      case 'churn_airdrop':
      case 'churn_airdrop_buyer':
      case 'churn_airdrop_seller':
        if (relatedId != null) {
          Navigator.push(
            context,
            MaterialPageRoute(
              builder: (_) => ListingDeepLinkLoader(listingId: relatedId),
            ),
          );
        }
      case 'auction_won':
        if (relatedId != null) {
          await _navigateToPurchaseDetail('auction', relatedId);
        }
      case 'direct_sale_purchased':
        if (relatedId != null) {
          await _navigateToPurchaseDetail('direct', relatedId);
        }
      case 'message':
        if (relatedId != null) {
          final username = extractHandle(title);
          final loc = ref.read(localizationProvider);
          Navigator.push(
            context,
            MaterialPageRoute(
              builder: (_) => DirectChatScreen(
                otherUserId: relatedId,
                displayName: username.isNotEmpty ? username : loc.t("msgUserFallback"),
                otherHandle: username,
              ),
            ),
          );
        }
      case 'rating_updated':
      case 'rating_reply':
        Navigator.push(
          context,
          MaterialPageRoute(builder: (_) => const MyRatingsScreen()),
        );
      case 'recording_available':
        final info = await StorageService.getUserInfo();
        if (!mounted) return;
        final userType = info?['user_type'] as String? ?? UserTier.standard;
        Navigator.push(
          context,
          MaterialPageRoute(
            builder: (_) => SubscriptionToolsScreen(userType: userType, scrollToLiveSection: true),
          ),
        );
      case 'recording_upsell':
        Navigator.push(
          context,
          MaterialPageRoute(
            builder: (_) => SubscriptionToolsScreen(scrollToLiveSection: true),
          ),
        );
    }
  }

  @override
  Widget build(BuildContext context) {
    final loc = ref.watch(localizationProvider);
    final stateAsync = ref.watch(notificationsTabViewModelProvider);
    final state = stateAsync.value ?? const NotificationsUiState();

    if (state.loading) {
      return const Center(child: CircularProgressIndicator(color: kPrimary));
    }
    if (state.hasError && state.notifications.isEmpty) {
      return NetworkErrorWidget(scrollable: true, onRetry: () => ref.read(notificationsTabViewModelProvider.notifier).load());
    }
    if (state.notifications.isEmpty) {
      return Center(
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            const Icon(
              Icons.notifications_none_outlined,
              size: 64,
              color: Color(0xFFD1D5DB),
            ),
            const SizedBox(height: 16),
            Text(
              loc.t("notifNone"),
              style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w600),
            ),
            const SizedBox(height: 8),
            Text(loc.t("notifNoneDesc")),
          ],
        ),
      );
    }
    return RefreshIndicator(
      color: kPrimary,
      onRefresh: () async => ref.read(notificationsTabViewModelProvider.notifier).load(silent: true),
      child: Column(
        children: [
          if (state.hasError) StaleDataBanner(onRetry: () => ref.read(notificationsTabViewModelProvider.notifier).load()),
          Expanded(
            child: ListView.separated(
              itemCount: state.notifications.length,
              separatorBuilder: (_, _) => const Divider(height: 1, indent: 60),
              itemBuilder: (context, i) {
                final notif = state.notifications[i];
                final type = notif['type'] as String?;
                final title = notif['title'] as String? ?? '';
                final body = notif['body'] as String?;
                final createdAt = notif['created_at'] as String?;
                final isRead = (notif['is_read'] as bool?) ?? true;

                final typeColor = _colorForType(type);
                // follow: body = username (navigasyon için), görüntüleme için kullanılmaz
                final displayBody = type == 'follow'
                    ? null
                    : _localizeBody(type, body, loc);
                final displayTitle = _localizeTitle(type, title, loc);
                return ListTile(
                  onTap: () {
                    ref.read(notificationsTabViewModelProvider.notifier).markAsRead(i);
                    _navigate(state.notifications[i] as Map<String, dynamic>);
                  },
                  tileColor: isRead ? null : kPrimary.withValues(alpha: 0.06),
                  leading: Container(
                    width: 40,
                    height: 40,
                    decoration: BoxDecoration(
                      color: typeColor.withValues(alpha: isRead ? 0.08 : 0.15),
                      borderRadius: BorderRadius.circular(10),
                    ),
                    child: Icon(
                      _iconForType(type),
                      size: 20,
                      color: typeColor.withValues(alpha: isRead ? 0.55 : 1.0),
                    ),
                  ),
                  title: Text(
                    displayTitle,
                    style: TextStyle(
                      fontWeight: isRead ? FontWeight.normal : FontWeight.w600,
                      fontSize: 14,
                    ),
                  ),
                  subtitle: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      if (displayBody != null && displayBody.isNotEmpty)
                        Text(
                          displayBody,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            fontSize: 12,
                            color: AppColors.textSecondary(context),
                          ),
                        ),
                      Text(
                        _timeAgo(createdAt),
                        style: TextStyle(
                          fontSize: 11,
                          color: AppColors.textTertiary(context),
                        ),
                      ),
                    ],
                  ),
                  isThreeLine: displayBody != null && displayBody.isNotEmpty,
                  trailing: isRead
                      ? null
                      : Container(
                          width: 8,
                          height: 8,
                          decoration: const BoxDecoration(
                            color: kPrimary,
                            shape: BoxShape.circle,
                          ),
                        ),
                );
              },
            ),
          ),
        ],
      ),
    );
  }
}

// ── Chat Screen ───────────────────────────────────────────────────────────────

class DirectChatScreen extends ConsumerStatefulWidget {
  final int otherUserId;
  final String displayName;
  final String otherHandle;
  final String? otherAvatarUrl;
  final int? listingId;
  final Map<String, dynamic>? contextPurchase;
  final Map<String, dynamic>? contextSale;
  // Thread status from caller's perspective — true when opened from requests tab
  final bool isRequest;
  final bool hasArchive;

  const DirectChatScreen({
    super.key,
    required this.otherUserId,
    required this.displayName,
    required this.otherHandle,
    this.otherAvatarUrl,
    this.listingId,
    this.contextPurchase,
    this.contextSale,
    this.isRequest = false,
    this.hasArchive = false,
  });

  @override
  ConsumerState<DirectChatScreen> createState() => _DirectChatScreenState();
}

class _DirectChatScreenState extends ConsumerState<DirectChatScreen>
    with WidgetsBindingObserver {
  final _textCtrl = TextEditingController();
  final _scrollCtrl = ScrollController();
  final Set<int> _freshMsgIds = {};
  final List<Map<String, dynamic>> _optimisticMessages = [];
  List<Map<String, dynamic>> _archiveMessages = [];
  bool _sending = false;
  bool _isOtherTyping = false;
  StreamSubscription<AppEvent>? _wsSub;
  int? _myUserId;
  Timer? _typingDebounce;       // inactivity → typing_stopped
  Timer? _typingThrottle;       // leading-edge throttle: max 1 event / 3s
  Timer? _typingHideTimer;      // fallback hide (receiver side)

  // "X yeni mesaj" badge — kullanıcı geçmişe scroll etmişken mesaj gelince
  int _pendingNewMsgCount = 0;

  // Send / Mic toggle
  bool _hasText = false;

  // Media upload
  MediaUploadState _uploadState = const UploadIdle();

  // Voice recording
  final _recorder = AudioRecorder();
  bool _isRecording = false;
  bool _isSendingVoice = false;
  int _recordSecs = 0;
  Timer? _recordTimer;
  double _swipeDx = 0.0;

  // WsService — initState'de capture edilir, dispose'da ref gerekmez
  late WsService _wsService;

  // Archive
  bool _archiveLoaded = false;
  bool _archiveLoading = false;

  // Audio playback
  final _audioPlayer = AudioPlayer();
  int? _playingMsgId;
  Duration _playPosition = Duration.zero;
  Duration _playDuration = Duration.zero;
  bool _audioPlaying = false;
  StreamSubscription? _audioPositionSub;
  StreamSubscription? _audioDurationSub;
  StreamSubscription? _audioCompleteSub;

  @override
  void initState() {
    super.initState();
    _wsService = ref.read(wsServiceProvider);
    WidgetsBinding.instance.addObserver(this);
    _textCtrl.addListener(() {
      final has = _textCtrl.text.trim().isNotEmpty;
      if (has != _hasText) setState(() => _hasText = has);
    });
    _audioPositionSub = _audioPlayer.onPositionChanged.listen((p) {
      if (mounted) setState(() => _playPosition = p);
    });
    _audioDurationSub = _audioPlayer.onDurationChanged.listen((d) {
      if (mounted) setState(() => _playDuration = d);
    });
    _audioCompleteSub = _audioPlayer.onPlayerComplete.listen((_) {
      if (mounted) {
        setState(() {
          _audioPlaying = false;
          _playingMsgId = null;
          _playPosition = Duration.zero;
        });
      }
    });
    _scrollCtrl.addListener(() {
      if (_scrollCtrl.position.pixels >= _scrollCtrl.position.maxScrollExtent - 150) {
        ref.read(messageThreadProvider(widget.otherUserId).notifier).loadPreviousPage();
      }
      // Kullanıcı en alta scroll ettiğinde badge'i temizle
      if (_scrollCtrl.position.pixels <= 50 && _pendingNewMsgCount > 0) {
        setState(() => _pendingNewMsgCount = 0);
      }
    });
    _initScreen();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      ref.read(messageThreadProvider(widget.otherUserId).notifier).refresh();
    }
  }

  Future<void> _initScreen() async {
    _myUserId = StorageService.currentUserIdSync ?? await StorageService.getCurrentUserId();
    _listenWs();
    // Ekran açıldığında karşı tarafın mesajlarını okundu işaretle (GET'ten ayrıldı — SRE-62)
    ref.read(messageThreadProvider(widget.otherUserId).notifier).markRead();
    // Konuşma listesindeki okunmamış sayacını sıfırla
    ref.read(messagesTabViewModelProvider.notifier).resetConversationUnread(widget.otherUserId);
  }

  Future<void> _loadArchive() async {
    if (_archiveLoaded || _archiveLoading) return;
    setState(() => _archiveLoading = true);
    try {
      final archived = await ref
          .read(notificationServiceProvider)
          .getArchivedMessages(widget.otherUserId);
      if (!mounted) return;
      final archiveMaps = archived
          .map((m) => Map<String, dynamic>.from(m as Map))
          .toList();
      setState(() {
        _archiveMessages = archiveMaps;
        _archiveLoaded = true;
        _archiveLoading = false;
      });
    } catch (e) {
      if (mounted) setState(() => _archiveLoading = false);
    }
  }

  void _listenWs() {
    _wsSub = ref.read(appEventBusProvider).on<DmWsEvent>().listen((event) {
      final data = event.raw;
      final type = event.type;

      if (type == 'connected') {
        ref.read(messageThreadProvider(widget.otherUserId).notifier).refresh();
        return;
      }

      if (type == 'messages_read') {
        final byUserId = data['by_user_id'] as int?;
        if (byUserId == widget.otherUserId) {
          ref.read(messageThreadProvider(widget.otherUserId).notifier).handleWsEvent(data);
        }
        return;
      }

      if (type == 'typing') {
        final senderId = data['sender_id'] as int?;
        if (senderId == widget.otherUserId && mounted) {
          setState(() => _isOtherTyping = true);
          _typingHideTimer?.cancel();
          // Fallback: karşı taraf typing_stopped göndermezse 5s sonra gizle
          _typingHideTimer = Timer(const Duration(seconds: 5), () {
            if (mounted) setState(() => _isOtherTyping = false);
          });
        }
        return;
      }

      if (type == 'typing_stopped') {
        final senderId = data['sender_id'] as int?;
        if (senderId == widget.otherUserId && mounted) {
          _typingHideTimer?.cancel();
          setState(() => _isOtherTyping = false);
        }
        return;
      }

      if (type == 'message_deleted') {
        final id = data['id'];
        if (mounted) setState(() => _optimisticMessages.removeWhere((m) => m['id'] == id));
        ref.read(messageThreadProvider(widget.otherUserId).notifier).handleWsEvent(data);
        return;
      }

      if (type == 'relationship_changed') {
        final peerId = data['peer_id'] as int?;
        if (peerId == widget.otherUserId && mounted) {
          ref.read(directChatRequestProvider(widget.otherUserId).notifier)
              .applyWsUpdate(data);
        }
        return;
      }

      if (type != 'message') return;
      final senderId = data['sender_id'] as int?;
      final receiverId = data['receiver_id'] as int?;
      if ((senderId == _myUserId && receiverId == widget.otherUserId) ||
          (senderId == widget.otherUserId && receiverId == _myUserId)) {
        final msgId = data['id'];
        if (mounted) {
          if (senderId == _myUserId) {
            setState(() => _optimisticMessages.removeWhere(
              (m) => (m['id'] as int) < 0 && m['content'] == data['content'],
            ));
          }
          ref.read(messageThreadProvider(widget.otherUserId).notifier).handleWsEvent(data);
          // Karşı taraftan mesaj gelince ekran açıkken okundu işaretle (SRE-62)
          if (senderId == widget.otherUserId) {
            ref.read(messageThreadProvider(widget.otherUserId).notifier).markRead();
            ref.read(messagesTabViewModelProvider.notifier).resetConversationUnread(widget.otherUserId);
          }
          if (msgId != null && msgId > 0) {
            setState(() => _freshMsgIds.add(msgId as int));
            Future.delayed(const Duration(milliseconds: 600), () {
              if (mounted) setState(() => _freshMsgIds.remove(msgId));
            });
          }
          // Kullanıcı geçmişe scroll etmişse badge göster, aksi hâlde scroll et
          if (_scrollCtrl.hasClients && _scrollCtrl.offset > 200) {
            if (senderId != _myUserId) setState(() => _pendingNewMsgCount++);
          } else {
            _scrollToBottom();
          }
        }
      }
    });
  }

  void _sendTypingStopped() {
    _typingDebounce?.cancel();
    _typingThrottle?.cancel();
    _wsService.sendJson({'type': 'typing_stopped', 'target_user_id': widget.otherUserId});
  }

  void _onTextChanged(String text) {
    if (text.isEmpty) {
      _sendTypingStopped();
      return;
    }

    // Inactivity timer: 3s sessizlik → typing_stopped
    _typingDebounce?.cancel();
    _typingDebounce = Timer(const Duration(seconds: 3), _sendTypingStopped);

    // Leading-edge throttle: throttle aktifse tekrar gönderme
    if (_typingThrottle != null) return;

    // İlk harf veya throttle süresi dolduysa hemen gönder
    _wsService.sendJson({'type': 'typing', 'target_user_id': widget.otherUserId});
    _typingThrottle = Timer(const Duration(seconds: 3), () {
      _typingThrottle = null;
    });
  }

  void _scrollToBottom({bool animate = true}) {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!_scrollCtrl.hasClients) return;
      if (animate) {
        _scrollCtrl.animateTo(
          0,
          duration: const Duration(milliseconds: 300),
          curve: Curves.easeOut,
        );
      } else {
        _scrollCtrl.jumpTo(0);
      }
    });
  }

  // ─── Media upload ────────────────────────────────────────────────────

  Future<void> _uploadMedia({
    required List<int> bytes,
    required String contentType,
    required String fileName,
    required String mimeType,
    int? durationSecs,
    int? tempId,
  }) async {
    final loc = ref.read(localizationProvider);
    final token = await StorageService.getToken();
    if (token == null || !mounted) return;
    setState(() => _uploadState = const UploadSending(0.0));
    try {
      final uri = Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/messages/upload');
      final req = http.MultipartRequest('POST', uri)
        ..headers['Authorization'] = 'Bearer $token'
        ..fields['receiver_id'] = widget.otherUserId.toString()
        ..fields['content_type'] = contentType
        ..files.add(
          http.MultipartFile.fromBytes(
            'file',
            bytes,
            filename: fileName,
            contentType: MediaType.parse(mimeType),
          ),
        );
      if (durationSecs != null) {
        req.fields['duration_secs'] = durationSecs.toString();
      }
      final streamed = await req.send();
      final body = await streamed.stream.bytesToString();
      if (!mounted) return;
      if (streamed.statusCode == 200 || streamed.statusCode == 201) {
        final msg = Map<String, dynamic>.from(jsonDecode(body) as Map);
        final msgId = msg['id'];
        if (tempId != null) setState(() => _optimisticMessages.removeWhere((m) => m['id'] == tempId));
        if (msgId != null) {
          ref.read(messageThreadProvider(widget.otherUserId).notifier)
              .addConfirmedMessage(DirectMessage.fromJson(msg));
        }
        _scrollToBottom();
      } else {
        String errMsg = loc.t("attachSendFailed");
        try {
          final errBody = jsonDecode(body) as Map<String, dynamic>?;
          final err = errBody?['error'] as Map<String, dynamic>?;
          if (err != null) {
            final ex = AppException(
              err['message'] as String? ?? '',
              code: err['code'] as String? ?? 'ERR_UNKNOWN',
              statusCode: streamed.statusCode,
            );
            errMsg = ErrorMapper.map(ex, loc);
          }
        } catch (_) {}
        if (mounted) {
          if (tempId != null) {
            setState(() {
              final idx = _optimisticMessages.indexWhere((m) => m['id'] == tempId);
              if (idx >= 0) {
                _optimisticMessages[idx] = {..._optimisticMessages[idx], '_failed': true, '_error': errMsg};
              }
            });
          } else {
            TeqSnackBar.show(message: errMsg);
          }
        }
      }
    } catch (_) {
      if (mounted) {
        if (tempId != null) {
          setState(() {
            final idx = _optimisticMessages.indexWhere((m) => m['id'] == tempId);
            if (idx >= 0) {
              _optimisticMessages[idx] = {..._optimisticMessages[idx], '_failed': true, '_error': loc.t("attachSendFailed")};
            }
          });
        } else {
          TeqSnackBar.show(message: loc.t("attachSendFailed"));
        }
      }
    } finally {
      if (mounted) setState(() => _uploadState = const UploadIdle());
    }
  }

  Future<void> _showAttachSheet() async {
    final loc = ref.read(localizationProvider);
    await TeqBottomSheet.show(
      context: context,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          ListTile(
            leading: const Icon(Icons.photo_library_outlined),
            title: Text(loc.t("attachPickGallery")),
            subtitle: Text(loc.t("attachLimitImage"), style: const TextStyle(fontSize: 12)),
            onTap: () {
              Navigator.pop(context);
              _pickAndSendImage(source: ImageSource.gallery);
            },
          ),
          ListTile(
            leading: const Icon(Icons.camera_alt_outlined),
            title: Text(loc.t("attachPickCamera")),
            subtitle: Text(loc.t("attachLimitImage"), style: const TextStyle(fontSize: 12)),
            onTap: () {
              Navigator.pop(context);
              _pickAndSendImage(source: ImageSource.camera);
            },
          ),
          ListTile(
            leading: const Icon(Icons.videocam_outlined),
            title: Text(loc.t("attachPickVideo")),
            subtitle: Text(loc.t("attachLimitVideo"), style: const TextStyle(fontSize: 12)),
            onTap: () {
              Navigator.pop(context);
              _pickAndSendVideo(source: ImageSource.gallery);
            },
          ),
          ListTile(
            leading: const Icon(Icons.video_camera_back_outlined),
            title: Text(loc.t("attachRecordVideo")),
            subtitle: Text(loc.t("attachLimitVideo"), style: const TextStyle(fontSize: 12)),
            onTap: () {
              Navigator.pop(context);
              _pickAndSendVideo(source: ImageSource.camera);
            },
          ),
          ListTile(
            leading: const Icon(Icons.attach_file_outlined),
            title: Text(loc.t("attachPickFile")),
            subtitle: Text(loc.t("attachLimitFile"), style: const TextStyle(fontSize: 12)),
            onTap: () {
              Navigator.pop(context);
              _pickAndSendFile();
            },
          ),
        ],
      ),
    );
  }

  Future<void> _pickAndSendImage({required ImageSource source}) async {
    final loc = ref.read(localizationProvider);
    // iOS permission dialog'unu native paket tetikler (stream/LiveKit gibi).
    // Pre-check yapmak dialog'u bloke edebilir — null dönünce status'u kontrol et.
    final picked = await ImagePicker().pickImage(
      source: source,
      imageQuality: 85,
    );
    if (!mounted) return;
    if (picked == null) {
      final perm = source == ImageSource.camera
          ? Permission.camera
          : Permission.photos;
      final status = await perm.status;
      if (!status.isGranted && mounted) {
        showPermissionDeniedDialog(context, title: loc.t('attachCameraPermission'), message: loc.t('permPermanentlyDenied'), openSettingsLabel: loc.t('permOpenSettings'), cancelLabel: loc.t('btnCancel'));
      }
      return;
    }
    if (!mounted) return;
    CompressedMedia compressed;
    try {
      ref.read(compressionProgressProvider.notifier).state = 0.0;
      compressed = await MediaCompressor.compress(
        picked.path,
        MediaCompressType.dmPhoto,
      );
    } on MediaCompressCancelledException {
      ref.read(compressionProgressProvider.notifier).state = null;
      return;
    } catch (e) {
      ref.read(compressionProgressProvider.notifier).state = null;
      if (!mounted) return;
      handleError(e, loc);
      return;
    } finally {
      ref.read(compressionProgressProvider.notifier).state = null;
    }
    if (compressed.compressedBytes > MediaConstants.imageMaxBytes) {
      if (!mounted) return;
      TeqSnackBar.show(message: loc.t("attachFileTooLarge"));
      return;
    }
    if (!mounted) return;
    // Optimistik balon — yükleme sırasında yerel önizleme göster
    final tempId = -DateTime.now().millisecondsSinceEpoch;
    setState(() {
      _optimisticMessages.add({
        'id': tempId,
        'sender_id': _myUserId,
        'receiver_id': widget.otherUserId,
        'content': '',
        'content_type': 'image',
        'is_read': false,
        'created_at': DateTime.now().toUtc().toIso8601String(),
        '_pending': true,
        '_bytes': Uint8List.fromList(compressed.bytes),
      });
    });
    _scrollToBottom();
    await _uploadMedia(
      bytes: Uint8List.fromList(compressed.bytes),
      contentType: 'image',
      fileName: 'photo.jpg',
      mimeType: 'image/jpeg',
      tempId: tempId,
    );
  }

  Future<void> _pickAndSendVideo({
    ImageSource source = ImageSource.gallery,
  }) async {
    final loc = ref.read(localizationProvider);
    final picked = await ImagePicker().pickVideo(
      source: source,
      maxDuration: const Duration(seconds: MediaConstants.videoMaxSecs),
    );
    if (picked == null) {
      if (!mounted) return;
      final perm = source == ImageSource.camera ? Permission.camera : Permission.videos;
      final status = await perm.status;
      if (!mounted) return;
      if (!status.isGranted) {
        showPermissionDeniedDialog(context, title: loc.t('attachCameraPermission'), message: loc.t('permPermanentlyDenied'), openSettingsLabel: loc.t('permOpenSettings'), cancelLabel: loc.t('btnCancel'));
      }
      return;
    }
    if (!mounted) return;
    ref.read(compressionProgressProvider.notifier).state = 0.0;
    CompressedMedia compressed;
    try {
      compressed = await MediaCompressor.compress(
        picked.path,
        MediaCompressType.dmVideo,
        targetDurationMs: MediaConstants.videoMaxSecs * 1000,
        onProgress: (p) {
          ref.read(compressionProgressProvider.notifier).state = p;
        },
      );
    } on MediaCompressCancelledException {
      ref.read(compressionProgressProvider.notifier).state = null;
      return;
    } catch (e) {
      ref.read(compressionProgressProvider.notifier).state = null;
      if (!mounted) return;
      handleError(e, loc);
      return;
    } finally {
      ref.read(compressionProgressProvider.notifier).state = null;
    }
    if (!mounted) return;
    if (compressed.compressedBytes > MediaConstants.videoMaxBytes) {
      TeqSnackBar.show(message: loc.t("attachVideoTooLargeAfterCompress"));
      return;
    }
    await _uploadMedia(
      bytes: compressed.bytes,
      contentType: 'video',
      fileName: 'video.mp4',
      mimeType: 'video/mp4',
      durationSecs: compressed.durationMs != null
          ? (compressed.durationMs! / 1000).round()
          : MediaConstants.videoMaxSecs,
    );
  }

  static final _allowedFileExts = MediaConstants.allowedFileExtensions.toList();
  static const _mimeMap = {
    'pdf': 'application/pdf',
    'doc': 'application/msword',
    'docx':
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'xls': 'application/vnd.ms-excel',
    'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'txt': 'text/plain',
  };

  Future<void> _pickAndSendFile() async {
    final loc = ref.read(localizationProvider);
    final files = await FilePicker.pickFiles(
      type: FileType.custom,
      allowedExtensions: _allowedFileExts,
    );
    if (files.isEmpty || !mounted) return;
    final f = files.first;
    final bytes = await f.readAsBytes();
    if (bytes.isEmpty) return;
    if (bytes.length > MediaConstants.fileMaxBytes) {
      TeqSnackBar.show(message: loc.t("attachFileTooLarge"));
      return;
    }
    final ext = f.extension?.toLowerCase() ?? '';
    final mime = _mimeMap[ext] ?? 'application/octet-stream';
    await _uploadMedia(
      bytes: bytes,
      contentType: 'file',
      fileName: f.name,
      mimeType: mime,
    );
  }

  // ─── Voice recording ─────────────────────────────────────────────────

  Future<void> _startRecording() async {
    final loc = ref.read(localizationProvider);
    // iOS permission dialog'unu record paketi tetikler — pre-check yapmıyoruz.
    try {
      final tmpDir = await getTemporaryDirectory();
      final path =
          '${tmpDir.path}/voice_${DateTime.now().millisecondsSinceEpoch}.m4a';
      await _recorder.start(
        const RecordConfig(
          encoder: AudioEncoder.aacLc,
          bitRate: 64000,
          sampleRate: 44100,
        ),
        path: path,
      );
      setState(() {
        _isRecording = true;
        _recordSecs = 0;
      });
      _recordTimer = Timer.periodic(const Duration(seconds: 1), (t) {
        if (!mounted) {
          t.cancel();
          return;
        }
        setState(() => _recordSecs++);
        if (_recordSecs >= MediaConstants.voiceMaxSecs) {
          t.cancel();
          _stopAndSend();
        }
      });
    } catch (_) {
      if (!mounted) return;
      final micStatus = await Permission.microphone.status;
      if (!mounted) return;
      if (!micStatus.isGranted) {
        showPermissionDeniedDialog(context, title: loc.t('voicePermissionDenied'), message: loc.t('permPermanentlyDenied'), openSettingsLabel: loc.t('permOpenSettings'), cancelLabel: loc.t('btnCancel'));
      } else {
        TeqSnackBar.show(message: loc.t("voiceRecordFailed"));
      }
    }
  }

  Future<void> _stopAndSend() async {
    if (_isSendingVoice || !_isRecording) return;
    _isSendingVoice = true;
    _recordTimer?.cancel();
    final loc = ref.read(localizationProvider);
    String? path;
    try {
      path = await _recorder.stop();
    } catch (e) {
      if (mounted) handleError(e, loc);
      setState(() {
        _isRecording = false;
        _isSendingVoice = false;
      });
      return;
    }
    setState(() => _isRecording = false);
    if (path == null || !mounted) {
      _isSendingVoice = false;
      return;
    }
    final recordedSecs = _recordSecs.clamp(1, MediaConstants.voiceMaxSecs);
    CompressedMedia compressed;
    try {
      compressed = await MediaCompressor.compress(
        path,
        MediaCompressType.voice,
        targetDurationMs: recordedSecs * 1000,
      );
    } on MediaCompressCancelledException {
      _isSendingVoice = false;
      return;
    } catch (e) {
      if (!mounted) return;
      handleError(e, loc);
      _isSendingVoice = false;
      return;
    }
    if (!mounted) return;
    await _uploadMedia(
      bytes: compressed.bytes,
      contentType: 'voice',
      fileName: 'voice.m4a',
      mimeType: 'audio/mp4',
      durationSecs: recordedSecs,
    );
    _isSendingVoice = false;
  }

  Future<void> _cancelRecording() async {
    if (!_isRecording) return;
    _recordTimer?.cancel();
    try {
      await _recorder.stop();
    } catch (_) {}
    setState(() {
      _isRecording = false;
      _isSendingVoice = false;
      _swipeDx = 0.0;
    });
  }

  // ─── Audio playback ──────────────────────────────────────────────────

  Future<void> _toggleVoicePlayback(
    int msgId,
    String url,
    int? durationSecs,
  ) async {
    final loc = ref.read(localizationProvider);
    if (_playingMsgId == msgId && _audioPlaying) {
      await _audioPlayer.pause();
      setState(() => _audioPlaying = false);
      return;
    }
    if (_playingMsgId != msgId) {
      setState(() {
        _playingMsgId = msgId;
        _playPosition = Duration.zero;
        _playDuration = durationSecs != null
            ? Duration(seconds: durationSecs)
            : Duration.zero;
      });
    }
    try {
      await _audioPlayer.play(UrlSource(ref.read(apiClientProvider).imgUrl(url)));
      if (mounted) setState(() => _audioPlaying = true);
    } catch (_) {
      if (mounted) {
        TeqSnackBar.show(message: loc.t("voicePlayFailed"));
      }
    }
  }

  // ─── File download/open ──────────────────────────────────────────────

  Future<void> _downloadAndOpen(String url, String? fileName) async {
    final loc = ref.read(localizationProvider);
    try {
      final response = await http.get(Uri.parse(ref.read(apiClientProvider).imgUrl(url)));
      final dir = await getTemporaryDirectory();
      final name = fileName ?? url.split('/').last;
      final file = File('${dir.path}/$name');
      await file.writeAsBytes(response.bodyBytes);
      await OpenFilex.open(file.path);
    } catch (_) {
      if (mounted) {
        TeqSnackBar.show(message: loc.t("attachOpenFailed"));
      }
    }
  }

  // ─── Format helpers ──────────────────────────────────────────────────

  String _fmtSecs(int totalSecs) {
    final m = totalSecs ~/ 60;
    final s = totalSecs % 60;
    return '$m:${s.toString().padLeft(2, '0')}';
  }

  String _fmtBytes(int bytes) {
    if (bytes >= 1024 * 1024) {
      return '${(bytes / (1024 * 1024)).toStringAsFixed(1)} MB';
    }
    return '${(bytes / 1024).round()} KB';
  }

  IconData _fileIcon(String? name) {
    final ext = (name ?? '').split('.').last.toLowerCase();
    return switch (ext) {
      'pdf' => Icons.picture_as_pdf_outlined,
      'doc' || 'docx' => Icons.description_outlined,
      'xls' || 'xlsx' => Icons.table_chart_outlined,
      'txt' => Icons.text_snippet_outlined,
      _ => Icons.insert_drive_file_outlined,
    };
  }

  // ─── Message content builder ─────────────────────────────────────────

  Widget _buildArchivedMedia(String ct, bool isMe, TranslationPack loc) {
    final icon = switch (ct) {
      'image' => Icons.image_not_supported_outlined,
      'video' => Icons.videocam_off_outlined,
      'voice' => Icons.mic_off_outlined,
      'file'  => Icons.insert_drive_file_outlined,
      _       => Icons.block_outlined,
    };
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(icon, size: 15, color: isMe ? Colors.white38 : Colors.grey.shade400),
        const SizedBox(width: 5),
        Text(
          loc.t('dmMediaExpired'),
          style: TextStyle(
            fontSize: 12,
            fontStyle: FontStyle.italic,
            color: isMe ? Colors.white38 : Colors.grey.shade500,
          ),
        ),
      ],
    );
  }

  Widget _buildMsgContent(Map<String, dynamic> msg, bool isMe) {
    final loc = ref.read(localizationProvider);
    final ct = msg['content_type'] as String? ?? 'text';
    final mediaUrl = msg['media_url'] as String?;
    final thumbUrl = msg['thumbnail_url'] as String?;
    final dur = msg['duration_secs'] as int?;
    final fileName = msg['file_name'] as String?;
    final fileSize = msg['file_size'] as int?;
    final msgId = msg['id'] as int;

    if (ct != 'text' && mediaUrl == null) {
      return _buildArchivedMedia(ct, isMe, loc);
    }

    switch (ct) {
      case 'voice':
        final isThisPlaying = _playingMsgId == msgId && _audioPlaying;
        final totalDur = dur ?? 0;
        return Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            GestureDetector(
              onTap: () {
                if (mediaUrl != null) {
                  _toggleVoicePlayback(msgId, mediaUrl, dur);
                }
              },
              child: Container(
                padding: const EdgeInsets.all(8),
                decoration: BoxDecoration(
                  color: isMe ? Colors.white24 : AppColors.card(context),
                  shape: BoxShape.circle,
                ),
                child: Icon(
                  isThisPlaying ? Icons.pause : Icons.play_arrow,
                  size: 20,
                  color: isMe ? Colors.white : Colors.black87,
                ),
              ),
            ),
            const SizedBox(width: 8),
            Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Expanded(
                  child: LinearProgressIndicator(
                    value:
                        (_playingMsgId == msgId && _playDuration.inSeconds > 0)
                        ? (_playPosition.inMilliseconds /
                                  _playDuration.inMilliseconds)
                              .clamp(0.0, 1.0)
                        : 0.0,
                    backgroundColor: isMe
                        ? Colors.white24
                        : AppColors.border(context),
                    color: isMe ? Colors.white : const Color(0xFF06B6D4),
                  ),
                ),
                const SizedBox(height: 2),
                Text(
                  _fmtSecs(totalDur),
                  style: TextStyle(
                    fontSize: 11,
                    color: isMe ? Colors.white70 : Colors.grey.shade600,
                  ),
                ),
              ],
            ),
          ],
        );

      case 'image':
        final localBytes = msg['_bytes'] as Uint8List?;
        final isFailed = (msg['_failed'] as bool?) ?? false;
        final errorMsg = msg['_error'] as String?;
        if (localBytes != null && !isFailed) {
          // Optimistik balon: yükleme bitmeden yerel bayt önizlemesi
          return ClipRRect(
            borderRadius: BorderRadius.circular(12),
            child: Stack(
              alignment: Alignment.bottomCenter,
              children: [
                Image.memory(localBytes, width: 200, height: 200, fit: BoxFit.cover),
                const LinearProgressIndicator(value: null, minHeight: 3, color: kPrimary),
              ],
            ),
          );
        }
        if (isFailed) {
          return Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Icon(Icons.broken_image_outlined, size: 40, color: Colors.red),
              if (errorMsg != null)
                Text(errorMsg, style: const TextStyle(fontSize: 11, color: Colors.red)),
            ],
          );
        }
        return GestureDetector(
          onTap: () {
            if (mediaUrl != null) {
              Navigator.push(
                context,
                MaterialPageRoute(
                  builder: (_) => _FullScreenImagePage(url: ref.read(apiClientProvider).imgUrl(mediaUrl)),
                ),
              );
            }
          },
          child: ClipRRect(
            borderRadius: BorderRadius.circular(12),
            child: CachedNetworkImage(
              imageUrl: ref.read(apiClientProvider).imgUrl(thumbUrl ?? mediaUrl ?? ''),
              cacheManager: TeqlifCacheManager(),
              cacheKey: 'dm_img_$msgId',
              memCacheWidth: 200,
              memCacheHeight: 200,
              width: 200,
              height: 200,
              fit: BoxFit.cover,
              placeholder: (_, _) => Shimmer.fromColors(
                baseColor: Colors.grey.shade300,
                highlightColor: Colors.grey.shade100,
                child: Container(width: 200, height: 200, color: Colors.white),
              ),
              errorWidget: (_, _, _) => const Icon(Icons.broken_image),
            ),
          ),
        );

      case 'video':
        return GestureDetector(
          onTap: () {
            if (mediaUrl != null) {
              Navigator.push(
                context,
                MaterialPageRoute(
                  builder: (_) => _FullScreenVideoPage(url: ref.read(apiClientProvider).imgUrl(mediaUrl)),
                ),
              );
            }
          },
          child: Stack(
            alignment: Alignment.center,
            children: [
              ClipRRect(
                borderRadius: BorderRadius.circular(12),
                child: thumbUrl != null
                    ? CachedNetworkImage(
                        imageUrl: ref.read(apiClientProvider).imgUrl(thumbUrl),
                        cacheManager: TeqlifCacheManager(),
                        cacheKey: 'dm_thumb_$msgId',
                        memCacheWidth: 200,
                        memCacheHeight: 200,
                        width: 200,
                        height: 200,
                        fit: BoxFit.cover,
                        placeholder: (_, _) => Shimmer.fromColors(
                          baseColor: Colors.grey.shade800,
                          highlightColor: Colors.grey.shade600,
                          child: Container(width: 200, height: 200, color: Colors.grey.shade800),
                        ),
                        errorWidget: (_, _, _) => Container(
                          width: 200, height: 200, color: Colors.black,
                          child: const Icon(Icons.broken_image, color: Colors.white54),
                        ),
                      )
                    : Container(width: 200, height: 200, color: Colors.black),
              ),
              Container(
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: Colors.black54,
                  shape: BoxShape.circle,
                ),
                child: const Icon(
                  Icons.play_arrow,
                  color: Colors.white,
                  size: 32,
                ),
              ),
              if (dur != null)
                Positioned.directional(
                  textDirection: Directionality.of(context),
                  bottom: 6,
                  end: 10,
                  child: Text(
                    _fmtSecs(dur),
                    style: const TextStyle(
                      color: Colors.white,
                      fontSize: 11,
                      shadows: [Shadow(color: Colors.black, blurRadius: 4)],
                    ),
                  ),
                ),
            ],
          ),
        );

      case 'file':
        final sizeStr = fileSize != null ? ' · ${_fmtBytes(fileSize)}' : '';
        return GestureDetector(
          onTap: () => _downloadAndOpen(mediaUrl ?? '', fileName),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(
                _fileIcon(fileName),
                size: 32,
                color: isMe ? Colors.white70 : Colors.grey.shade600,
              ),
              const SizedBox(width: 8),
              Flexible(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      fileName ?? loc.t("attachPickFile"),
                      style: TextStyle(
                        color: isMe ? Colors.white : Colors.black87,
                        fontWeight: FontWeight.w500,
                      ),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                    ),
                    if (sizeStr.isNotEmpty)
                      Text(
                        sizeStr,
                        style: TextStyle(
                          fontSize: 11,
                          color: isMe ? Colors.white60 : Colors.grey,
                        ),
                      ),
                  ],
                ),
              ),
            ],
          ),
        );

      default: // 'text'
        return _MessageText(
          content: msg['content'] as String? ?? '',
          isMe: isMe,
        );
    }
  }

  Future<void> _showMessageActions(int messageId, {required bool isSender, required String? createdAtStr}) async {
    final loc = ref.read(localizationProvider);
    final action = await showModalBottomSheet<String>(
      context: context,
      builder: (ctx) => SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const SizedBox(height: 8),
            Container(
              width: 36,
              height: 4,
              decoration: BoxDecoration(
                color: Colors.grey.shade300,
                borderRadius: BorderRadius.circular(2),
              ),
            ),
            const SizedBox(height: 4),
            ListTile(
              leading: const Icon(Icons.delete_outline),
              title: Text(loc.tOr('msgDelete', 'Sil')),
              onTap: () => Navigator.pop(ctx, 'delete'),
            ),
            if (!isSender)
              ListTile(
                leading: const Icon(Icons.flag_outlined, color: Colors.red),
                title: Text(
                  loc.tOr('msgReport', 'Raporla'),
                  style: const TextStyle(color: Colors.red),
                ),
                onTap: () => Navigator.pop(ctx, 'flag'),
              ),
            ListTile(
              leading: const Icon(Icons.close),
              title: Text(loc.t('btnCancel')),
              onTap: () => Navigator.pop(ctx, null),
            ),
            const SizedBox(height: 8),
          ],
        ),
      ),
    );
    if (action == null || !mounted) return;
    if (action == 'delete') {
      await _deleteMessage(messageId, isSender: isSender, createdAtStr: createdAtStr);
    } else if (action == 'flag') {
      await _flagMessage(messageId);
    }
  }

  Future<void> _flagMessage(int messageId) async {
    final loc = ref.read(localizationProvider);
    final reasons = ['spam', 'harassment', 'inappropriate', 'scam', 'other'];
    final labels = {
      'spam': loc.tOr('flagReasonSpam', 'Spam'),
      'harassment': loc.tOr('flagReasonHarassment', 'Taciz'),
      'inappropriate': loc.tOr('flagReasonInappropriate', 'Uygunsuz içerik'),
      'scam': loc.tOr('flagReasonScam', 'Dolandırıcılık'),
      'other': loc.tOr('flagReasonOther', 'Diğer'),
    };

    final reason = await showModalBottomSheet<String>(
      context: context,
      builder: (ctx) => SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const SizedBox(height: 8),
            Container(
              width: 36,
              height: 4,
              decoration: BoxDecoration(
                color: Colors.grey.shade300,
                borderRadius: BorderRadius.circular(2),
              ),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
              child: Text(
                loc.tOr('flagMessageTitle', 'Mesajı Raporla'),
                style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 16),
              ),
            ),
            for (final r in reasons)
              ListTile(
                leading: const Icon(Icons.flag_outlined),
                title: Text(labels[r]!),
                onTap: () => Navigator.pop(ctx, r),
              ),
            ListTile(
              leading: const Icon(Icons.close),
              title: Text(loc.t('btnCancel')),
              onTap: () => Navigator.pop(ctx, null),
            ),
            const SizedBox(height: 8),
          ],
        ),
      ),
    );
    if (reason == null || !mounted) return;
    final ok = await ref.read(notificationServiceProvider).flagMessage(messageId, reason);
    if (!mounted) return;
    if (ok) {
      TeqSnackBar.show(message: loc.tOr('flagMessageSuccess', 'Mesaj raporlandı'));
    } else {
      TeqSnackBar.show(message: loc.tOr('flagMessageFailed', 'Raporlama başarısız'));
    }
  }

  Future<void> _deleteMessage(int messageId, {required bool isSender, required String? createdAtStr}) async {
    final loc = ref.read(localizationProvider);

    // "Herkes için sil" only for sender within 48 hours
    final canDeleteForEveryone = isSender && () {
      if (createdAtStr == null) return false;
      try {
        final sent = DateTime.parse(createdAtStr).toLocal();
        return DateTime.now().difference(sent).inSeconds < 48 * 3600;
      } catch (_) {
        return false;
      }
    }();

    final scope = await showModalBottomSheet<String>(
      context: context,
      builder: (ctx) => SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const SizedBox(height: 8),
            Container(
              width: 36,
              height: 4,
              decoration: BoxDecoration(
                color: Colors.grey.shade300,
                borderRadius: BorderRadius.circular(2),
              ),
            ),
            const SizedBox(height: 8),
            ListTile(
              leading: const Icon(Icons.person_outline),
              title: Text(loc.t("msgDeleteForMe")),
              onTap: () => Navigator.pop(ctx, 'me'),
            ),
            if (canDeleteForEveryone)
              ListTile(
                leading: const Icon(Icons.delete_outline, color: Colors.red),
                title: Text(
                  loc.t("msgDeleteForEveryone"),
                  style: const TextStyle(color: Colors.red),
                ),
                onTap: () => Navigator.pop(ctx, 'everyone'),
              ),
            ListTile(
              leading: const Icon(Icons.close),
              title: Text(loc.t("btnCancel")),
              onTap: () => Navigator.pop(ctx, null),
            ),
            const SizedBox(height: 8),
          ],
        ),
      ),
    );
    if (scope == null || !mounted) return;
    final ok = await ref.read(messageThreadProvider(widget.otherUserId).notifier)
        .deleteMessage(messageId, scope: scope);
    if (!ok) TeqSnackBar.show(message: loc.t("msgDeleteMessageFailed"));
  }

  Future<void> _send() async {
    final text = _textCtrl.text.trim();
    if (text.isEmpty || _sending) return;
    setState(() => _sending = true);
    _textCtrl.clear();
    _sendTypingStopped();

    // Optimistik ekleme — pending (saat ikonu) gösterir
    final tempId = -DateTime.now().millisecondsSinceEpoch;
    if (_myUserId != null && mounted) {
      setState(
        () => _optimisticMessages.add({
          'id': tempId,
          'sender_id': _myUserId,
          'receiver_id': widget.otherUserId,
          'content': text,
          'is_read': false,
          'created_at': DateTime.now().toUtc().toIso8601String(),
          '_pending': true,
        }),
      );
      _scrollToBottom();
    }

    // Çevrimdışıysa doğrudan kuyruğa yaz
    final isOnline = await ConnectivityService().isConnected;
    if (!isOnline) {
      final localId = await OfflineQueueService.enqueue(
        widget.otherUserId,
        text,
        listingId: widget.listingId,
      );
      if (mounted) {
        setState(() {
          _sending = false;
          final idx = _optimisticMessages.indexWhere((m) => m['id'] == tempId);
          if (idx >= 0) {
            _optimisticMessages[idx] = {..._optimisticMessages[idx], '_local_id': localId};
          }
        });
      }
      return;
    }

    // Çevrimiçi → API'ye gönder
    final ok = await ref.read(notificationServiceProvider).sendMessage(
      widget.otherUserId,
      text,
      listingId: widget.listingId,
    );
    if (mounted) {
      setState(() => _sending = false);
      if (!ok) {
        // API başarısız → kuyruğa ekle, pending göster
        final localId = await OfflineQueueService.enqueue(
          widget.otherUserId,
          text,
          listingId: widget.listingId,
        );
        setState(() {
          final idx = _optimisticMessages.indexWhere((m) => m['id'] == tempId);
          if (idx >= 0) {
            _optimisticMessages[idx] = {..._optimisticMessages[idx], '_local_id': localId};
          }
        });
      } else {
        // Başarı → WS onaylı mesajı ekleyecek; optimistik geçiciyi sil
        setState(() => _optimisticMessages.removeWhere((m) => m['id'] == tempId));
      }
    }
  }

  String _timeLabel(String? isoStr) {
    if (isoStr == null) return '';
    try {
      final dt = DateTime.parse(isoStr).toLocal();
      final h = dt.hour.toString().padLeft(2, '0');
      final m = dt.minute.toString().padLeft(2, '0');
      return '$h:$m';
    } catch (_) {
      return '';
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _wsSub?.cancel();
    _sendTypingStopped();
    _typingThrottle?.cancel();
    _typingHideTimer?.cancel();
    _audioPositionSub?.cancel();
    _audioDurationSub?.cancel();
    _audioCompleteSub?.cancel();
    _recordTimer?.cancel();
    _recorder.dispose();
    _audioPlayer.dispose();
    MediaCompressor.cancel();
    _textCtrl.dispose();
    _scrollCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final loc = ref.watch(localizationProvider);
    final vmAsync = ref.watch(messageThreadProvider(widget.otherUserId));
    final vmState = vmAsync.valueOrNull ?? const MessageThreadState();
    final messages = [
      ..._archiveMessages,
      ...vmState.messages.map((m) => m.toJson()),
      ..._optimisticMessages,
    ];
    final loading = vmState.loading;
    final hasError = vmState.hasError;
    return Scaffold(
      appBar: AppBar(
        title: GestureDetector(
          onTap: () {
            Navigator.push(
              context,
              MaterialPageRoute(
                builder: (_) => PublicProfileScreen(
                  username: widget.otherHandle,
                  userId: widget.otherUserId,
                ),
              ),
            );
          },
          child: Text(widget.displayName),
        ),
        leading: const BackButton(),
        actions: [
          Consumer(
            builder: (context, ref, _) {
              final requestState = ref.watch(directChatRequestProvider(widget.otherUserId));
              final state = requestState.valueOrNull;
              final canCall = state?.canCall ?? false;
              final canCallReason = state?.canCallReason;
              return Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  if (canCall)
                    _GlowCallIcon(
                      icon: Icons.call,
                      tooltip: loc.t("callVoiceCall"),
                      onPressed: () {
                        debugPrint(
                          '[CALL_PROCESS][${DateTime.now().toIso8601String()}][UI] messages_screen CALL BUTTON TAPPED | otherUserId=${widget.otherUserId}',
                        );
                        if (ref.read(callServiceProvider).hasActiveCall) return;
                        ref.read(callServiceProvider).startCall(
                          calleeId: widget.otherUserId,
                          calleeUsername: widget.otherHandle,
                          calleeAvatar: widget.otherAvatarUrl,
                        );
                      },
                    )
                  else
                    IconButton(
                      icon: const Icon(Icons.call_outlined, size: 22),
                      tooltip: loc.t("callVoiceCall"),
                      color: Theme.of(context).disabledColor,
                      onPressed: () => callPermissionToast(canCallReason, loc),
                    ),
                ],
              );
            },
          ),
        ],
      ),
      body: Column(
        children: [
          if (widget.contextPurchase != null || widget.contextSale != null)
            _ContextBanner(
              purchase: widget.contextPurchase,
              sale: widget.contextSale,
            ),
          _RequestBanner(
            otherUserId: widget.otherUserId,
            otherHandle: widget.otherHandle,
            onAccepted: () {
              ref.read(requestsTabViewModelProvider.notifier).load(silent: true);
              ref.read(messagesTabViewModelProvider.notifier).load(silent: true);
            },
            onDeclined: () {
              ref.read(requestsTabViewModelProvider.notifier).load(silent: true);
              Navigator.pop(context);
            },
          ),
          _CallPermissionRow(otherUserId: widget.otherUserId),
          Expanded(
            child: loading
                ? const Center(
                    child: CircularProgressIndicator(color: kPrimary),
                  )
                : Column(
                    children: [
                      if (hasError && messages.isNotEmpty)
                        StaleDataBanner(onRetry: () => ref.read(messageThreadProvider(widget.otherUserId).notifier).refresh()),
                      Expanded(
                        child: hasError && messages.isEmpty
                            ? NetworkErrorWidget(
                                scrollable: true,
                                onRetry: () => ref.read(messageThreadProvider(widget.otherUserId).notifier).refresh(),
                              )
                            : messages.isEmpty
                            ? Center(
                                child: Text(
                                  loc.t("msgNoChat"),
                                  textAlign: TextAlign.center,
                                  style: const TextStyle(
                                    color: Color(0xFF9CA3AF),
                                  ),
                                ),
                              )
                            : ListView.builder(
                                controller: _scrollCtrl,
                                reverse: true,
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 12,
                                  vertical: 12,
                                ),
                                itemCount: messages.length +
                                    (widget.hasArchive && !_archiveLoaded ? 1 : 0),
                                itemBuilder: (context, i) {
                                  // Last item in reverse list = top of chat
                                  // Show "load older" button at the very top
                                  if (widget.hasArchive &&
                                      !_archiveLoaded &&
                                      i == messages.length) {
                                    return Padding(
                                      padding: const EdgeInsets.symmetric(
                                        vertical: 8,
                                      ),
                                      child: Center(
                                        child: _archiveLoading
                                            ? const SizedBox(
                                                width: 20,
                                                height: 20,
                                                child: CircularProgressIndicator(
                                                  strokeWidth: 2,
                                                  color: kPrimary,
                                                ),
                                              )
                                            : TextButton.icon(
                                                onPressed: _loadArchive,
                                                icon: const Icon(
                                                  Icons.history_rounded,
                                                  size: 16,
                                                ),
                                                label: Text(
                                                  loc.t('msgLoadOlderMessages'),
                                                ),
                                                style: TextButton.styleFrom(
                                                  foregroundColor: kPrimary,
                                                  textStyle: const TextStyle(
                                                    fontSize: 13,
                                                    fontWeight: FontWeight.w500,
                                                  ),
                                                ),
                                              ),
                                      ),
                                    );
                                  }
                                  final msg =
                                      messages[messages.length - 1 - i];
                                  final senderId = msg['sender_id'] as int?;
                                  final isMe = senderId == _myUserId;
                                  final time = _timeLabel(
                                    msg['created_at'] as String?,
                                  );
                                  final isRead =
                                      (msg['is_read'] as bool?) ?? false;
                                  final isDelivered =
                                      (msg['is_delivered'] as bool?) ?? false;
                                  final isPending =
                                      (msg['_pending'] as bool?) ?? false;
                                  final ct =
                                      msg['content_type'] as String? ?? 'text';
                                  final isMedia =
                                      ct == 'image' || ct == 'video';

                                  final msgId = msg['id'] as int? ?? -1;
                                  final isFresh = _freshMsgIds.contains(msgId);
                                  final bubble = Align(
                                    alignment: isMe
                                        ? AlignmentDirectional.centerEnd
                                        : AlignmentDirectional.centerStart,
                                    child: GestureDetector(
                                      onLongPress: msgId > 0
                                          ? () => _showMessageActions(
                                                msgId,
                                                isSender: isMe,
                                                createdAtStr: msg['created_at'] as String?,
                                              )
                                          : null,
                                      child: Container(
                                        margin: const EdgeInsets.symmetric(
                                          vertical: 3,
                                        ),
                                        padding: isMedia
                                            ? const EdgeInsets.all(2)
                                            : const EdgeInsets.symmetric(
                                                horizontal: 12,
                                                vertical: 8,
                                              ),
                                        constraints: BoxConstraints(
                                          maxWidth:
                                              MediaQuery.of(
                                                context,
                                              ).size.width *
                                              0.72,
                                        ),
                                        decoration: BoxDecoration(
                                          color: isMe
                                              ? kPrimary
                                              : AppColors.card(context),
                                          borderRadius: BorderRadiusDirectional.only(
                                            topStart: const Radius.circular(16),
                                            topEnd: const Radius.circular(16),
                                            bottomStart: isMe
                                                ? const Radius.circular(16)
                                                : const Radius.circular(4),
                                            bottomEnd: isMe
                                                ? const Radius.circular(4)
                                                : const Radius.circular(16),
                                          ),
                                        ),
                                        child: Column(
                                          crossAxisAlignment:
                                              CrossAxisAlignment.end,
                                          children: [
                                            _buildMsgContent(msg, isMe),
                                            const SizedBox(height: 2),
                                            Row(
                                              mainAxisSize: MainAxisSize.min,
                                              children: [
                                                Text(
                                                  time,
                                                  style: TextStyle(
                                                    fontSize: 10,
                                                    color: isMe
                                                        ? Colors.white
                                                              .withValues(
                                                                alpha: 0.75,
                                                              )
                                                        : const Color(
                                                            0xFF9CA3AF,
                                                          ),
                                                  ),
                                                ),
                                                if (isMe) ...[
                                                  const SizedBox(width: 3),
                                                  AnimatedSwitcher(
                                                    duration: const Duration(milliseconds: 300),
                                                    child: Icon(
                                                      isPending
                                                          ? Icons.access_time_rounded
                                                          : (isRead
                                                              ? Icons.done_all
                                                              : (isDelivered ? Icons.done_all : Icons.done)),
                                                      // key: 0=pending 1=sent 2=delivered 3=read
                                                      key: ValueKey(isPending ? 0 : (isRead ? 3 : (isDelivered ? 2 : 1))),
                                                      size: 12,
                                                      color: isPending
                                                          ? Colors.white.withValues(alpha: 0.45)
                                                          : (isRead
                                                              ? Colors.blue.shade200
                                                              : Colors.white.withValues(alpha: 0.6)),
                                                    ),
                                                  ),
                                                ],
                                              ],
                                            ),
                                          ],
                                        ),
                                      ),
                                    ),
                                  );
                                  return isFresh
                                      ? TweenAnimationBuilder<double>(
                                          key: ValueKey('fresh_$msgId'),
                                          tween: Tween(begin: 0.0, end: 1.0),
                                          duration: const Duration(milliseconds: 280),
                                          curve: Curves.easeOut,
                                          builder: (_, v, child) => Opacity(
                                            opacity: v,
                                            child: Transform.translate(
                                              offset: Offset(0, 8 * (1 - v)),
                                              child: child,
                                            ),
                                          ),
                                          child: bubble,
                                        )
                                      : bubble;
                                },
                              ),
                      ), // inner Expanded
                    ],
                  ), // Column
          ),
          // Yazıyor göstergesi
          if (_isOtherTyping)
            Padding(
              padding: const EdgeInsetsDirectional.fromSTEB(16, 4, 16, 0),
              child: Row(
                children: [
                  const _TypingIndicator(),
                  const SizedBox(width: 8),
                  Text(
                    loc.t("msgTyping"),
                    style: TextStyle(
                      fontSize: 12,
                      color: AppColors.textSecondary(context),
                      fontStyle: FontStyle.italic,
                    ),
                  ),
                ],
              ),
            ),
          if (_pendingNewMsgCount > 0)
            GestureDetector(
              onTap: () {
                setState(() => _pendingNewMsgCount = 0);
                _scrollToBottom();
              },
              child: Container(
                width: double.infinity,
                padding: const EdgeInsets.symmetric(vertical: 6),
                color: kPrimary.withValues(alpha: 0.08),
                child: Row(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    const Icon(Icons.keyboard_arrow_down, size: 16, color: kPrimary),
                    const SizedBox(width: 4),
                    Text(
                      '$_pendingNewMsgCount yeni mesaj',
                      style: const TextStyle(
                        fontSize: 12,
                        color: kPrimary,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          Builder(builder: (context) {
            final reqState = ref.watch(directChatRequestProvider(widget.otherUserId)).valueOrNull;
            final canMessage = reqState?.canMessage ?? true;
            if (!canMessage) {
              final msgReason = reqState?.canMessageReason;
              return Container(
                padding: const EdgeInsetsDirectional.fromSTEB(16, 12, 16, 12),
                decoration: BoxDecoration(
                  color: AppColors.surface(context),
                  border: Border(top: BorderSide(color: AppColors.border(context))),
                ),
                child: SafeArea(
                  top: false,
                  child: Text(
                    msgReason == 'blocked' ? loc.t('msgBlockedHint') : loc.t('msgDeclinedHint'),
                    textAlign: TextAlign.center,
                    style: TextStyle(
                      fontSize: 13,
                      color: AppColors.textSecondary(context),
                    ),
                  ),
                ),
              );
            }
            return Container(
              padding: const EdgeInsetsDirectional.fromSTEB(8, 6, 8, 10),
              decoration: BoxDecoration(
                color: AppColors.surface(context),
                border: Border(top: BorderSide(color: AppColors.border(context))),
              ),
              child: SafeArea(
                top: false,
                child: _isRecording ? _buildRecordingBar(loc) : _buildNormalBar(loc),
              ),
            );
          }),
        ],
      ),
    );
  }

  Widget _buildNormalBar(TranslationPack loc) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.end,
      children: [
        // Ek dosya butonu
        GestureDetector(
          onTap: _uploadState is! UploadIdle ? null : _showAttachSheet,
          child: Padding(
            padding: const EdgeInsetsDirectional.only(bottom: 10, end: 4),
            child: _uploadState is UploadSending
                ? const SizedBox(
                    width: 24,
                    height: 24,
                    child: CircularProgressIndicator(
                      strokeWidth: 2,
                      color: kPrimary,
                    ),
                  )
                : Icon(
                    Icons.attach_file_rounded,
                    color: AppColors.textSecondary(context),
                    size: 24,
                  ),
          ),
        ),
        // Metin alanı
        Expanded(
          child: TeqTextField(
            key: const Key('chat_input_mesaj'),
            controller: _textCtrl,
            textCapitalization: TextCapitalization.sentences,
            keyboardType: TextInputType.multiline,
            textInputAction: TextInputAction.newline,
            maxLines: null,
            minLines: 1,
            onChanged: _onTextChanged,
            hintText: loc.t("msgWriteHint"),
          ),
        ),
        const SizedBox(width: 6),
        // Gönder / Mikrofon butonu
        AnimatedSwitcher(
          duration: const Duration(milliseconds: 200),
          transitionBuilder: (child, anim) =>
              ScaleTransition(scale: anim, child: child),
          child: _hasText || _sending
              ? GestureDetector(
                  key: const ValueKey('send'),
                  onTap: _send,
                  child: Container(
                    width: 42,
                    height: 42,
                    decoration: const BoxDecoration(
                      color: kPrimary,
                      shape: BoxShape.circle,
                    ),
                    child: _sending
                        ? const Padding(
                            padding: EdgeInsets.all(10),
                            child: CircularProgressIndicator(
                              color: Colors.white,
                              strokeWidth: 2,
                            ),
                          )
                        : const Icon(
                            Icons.send_rounded,
                            color: Colors.white,
                            size: 20,
                          ),
                  ),
                )
              : TeqVoiceButton(
                  key: const ValueKey('mic'),
                  isRecording: _isRecording,
                  onRecordStart: _startRecording,
                  onRecordStop: _stopAndSend,
                  onRecordCancel: _cancelRecording,
                ),
        ),
      ],
    );
  }

  Widget _buildRecordingBar(TranslationPack loc) {
    const maxSecs = MediaConstants.voiceMaxSecs;
    final elapsed = _recordSecs;
    final remaining = maxSecs - elapsed;
    final em = elapsed ~/ 60;
    final es = elapsed % 60;
    final rm = remaining ~/ 60;
    final rs = remaining % 60;
    final elapsedStr = '${em.toString().padLeft(2, '0')}:${es.toString().padLeft(2, '0')}';
    final remainStr  = '${rm.toString().padLeft(2, '0')}:${rs.toString().padLeft(2, '0')}';
    final isWarning = remaining <= 30;
    const cancelThreshold = -80.0;
    final isCancelling = _swipeDx < cancelThreshold * 0.6;

    return GestureDetector(
      onHorizontalDragUpdate: (d) {
        if (d.delta.dx >= 0) return;
        final next = (_swipeDx + d.delta.dx).clamp(cancelThreshold, 0.0);
        setState(() => _swipeDx = next);
        if (_swipeDx <= cancelThreshold) {
          HapticFeedback.heavyImpact();
          _cancelRecording();
        }
      },
      onHorizontalDragEnd: (_) {
        if (_isRecording) setState(() => _swipeDx = 0.0);
      },
      child: Row(
        children: [
          // Kırmızı kayıt noktası + geçen / kalan süre
          Container(
            width: 10,
            height: 10,
            margin: const EdgeInsetsDirectional.only(end: 6),
            decoration: BoxDecoration(
              color: isWarning ? Colors.orange : Colors.red,
              shape: BoxShape.circle,
            ),
          ),
          Text(
            '$elapsedStr / $remainStr',
            style: TextStyle(
              fontWeight: FontWeight.w600,
              fontSize: 13,
              color: isWarning ? Colors.orange : null,
            ),
          ),
          const SizedBox(width: 8),
          // Kaydır iptal — parmağı takip eder
          Expanded(
            child: Transform.translate(
              offset: Offset(_swipeDx, 0),
              child: Row(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  Icon(Icons.chevron_left,
                      size: 18,
                      color: isCancelling ? Colors.red : Colors.grey),
                  Text(
                    loc.t("voiceSwipeToCancel"),
                    style: TextStyle(
                      color: isCancelling ? Colors.red : Colors.grey,
                      fontSize: 12,
                      fontWeight: isCancelling
                          ? FontWeight.w600
                          : FontWeight.normal,
                    ),
                  ),
                ],
              ),
            ),
          ),
          // İptal butonu
          GestureDetector(
            onTap: _cancelRecording,
            child: Container(
              width: 42,
              height: 42,
              decoration: BoxDecoration(
                color: Colors.red.shade50,
                shape: BoxShape.circle,
              ),
              child: const Icon(
                Icons.delete_outline,
                color: Colors.red,
                size: 22,
              ),
            ),
          ),
          const SizedBox(width: 6),
          // Gönder
          GestureDetector(
            onTap: _stopAndSend,
            child: Container(
              width: 42,
              height: 42,
              decoration: const BoxDecoration(
                color: kPrimary,
                shape: BoxShape.circle,
              ),
              child: const Icon(
                Icons.send_rounded,
                color: Colors.white,
                size: 20,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

// ── Mesaj isteği banner ───────────────────────────────────────────────────────

class _RequestBanner extends ConsumerWidget {
  final int otherUserId;
  final String otherHandle;
  final VoidCallback onAccepted;
  final VoidCallback onDeclined;

  const _RequestBanner({
    required this.otherUserId,
    required this.otherHandle,
    required this.onAccepted,
    required this.onDeclined,
  });

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final loc = ref.watch(localizationProvider);
    final reqAsync = ref.watch(directChatRequestProvider(otherUserId));
    final req = reqAsync.value;

    if (req == null || req.isLoading || req.status != 'pending') {
      return const SizedBox.shrink();
    }

    if (req.isInitiator) {
      return Container(
        width: double.infinity,
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
        decoration: BoxDecoration(
          color: AppColors.surface(context),
          border: Border(bottom: BorderSide(color: AppColors.border(context))),
        ),
        child: Row(
          children: [
            Icon(Icons.schedule_rounded, size: 16, color: AppColors.iconSecondary(context)),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                loc.t('msgReqBannerInitiator'),
                style: TextStyle(fontSize: 13, color: AppColors.textSecondary(context)),
              ),
            ),
          ],
        ),
      );
    }

    // Alıcı — Kabul Et / Reddet
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
      decoration: BoxDecoration(
        color: kPrimary.withValues(alpha: 0.06),
        border: Border(bottom: BorderSide(color: kPrimary.withValues(alpha: 0.15))),
      ),
      child: Row(
        children: [
          Expanded(
            child: Text(
              loc.t('msgReqBannerReceiver', {'username': '@$otherHandle'}),
              style: const TextStyle(fontSize: 13, color: Color(0xFF374151)),
            ),
          ),
          const SizedBox(width: 8),
          if (req.isActioning)
            const SizedBox(
              width: 20,
              height: 20,
              child: CircularProgressIndicator(strokeWidth: 2, color: kPrimary),
            )
          else ...[
            TextButton(
              onPressed: () async {
                await ref.read(directChatRequestProvider(otherUserId).notifier).decline();
                onDeclined();
              },
              style: TextButton.styleFrom(
                foregroundColor: const Color(0xFF6B7280),
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                minimumSize: Size.zero,
                tapTargetSize: MaterialTapTargetSize.shrinkWrap,
              ),
              child: Text(loc.t('msgReqBannerDecline'), style: const TextStyle(fontSize: 13)),
            ),
            const SizedBox(width: 4),
            ElevatedButton(
              onPressed: () async {
                await ref.read(directChatRequestProvider(otherUserId).notifier).accept();
                onAccepted();
              },
              style: ElevatedButton.styleFrom(
                backgroundColor: kPrimary,
                foregroundColor: Colors.white,
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
                minimumSize: Size.zero,
                tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
              ),
              child: Text(loc.t('msgReqBannerAccept'), style: const TextStyle(fontSize: 13)),
            ),
          ],
        ],
      ),
    );
  }
}

// ── Alışveriş/Satış bağlam bandı ─────────────────────────────────────────────

class _ContextBanner extends ConsumerWidget {
  final Map<String, dynamic>? purchase;
  final Map<String, dynamic>? sale;

  const _ContextBanner({this.purchase, this.sale});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final loc = ref.watch(localizationProvider);
    final item = purchase ?? sale!;
    final isPurchase = purchase != null;
    final itemName = item['item_name'] as String? ?? loc.t("msgItemFallback");
    final price = (item['final_price'] as num?)?.toDouble() ?? 0.0;
    final thumbnailUrl =
        item['thumbnail_url'] as String? ?? item['image_url'] as String?;
    final label = isPurchase ? loc.t("msgContextPurchase") : loc.t("msgContextSale");

    return InkWell(
      onTap: () {
        if (isPurchase) {
          Navigator.push(
            context,
            MaterialPageRoute(
              builder: (_) => PurchaseDetailScreen(purchase: item),
            ),
          );
        } else {
          Navigator.push(
            context,
            MaterialPageRoute(builder: (_) => SaleDetailScreen(sale: item)),
          );
        }
      },
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
        decoration: BoxDecoration(
          color: AppColors.card(context),
          border: Border(bottom: BorderSide(color: AppColors.border(context))),
        ),
        child: Row(
          children: [
            if (thumbnailUrl != null && thumbnailUrl.isNotEmpty)
              ClipRRect(
                borderRadius: BorderRadius.circular(6),
                child: CachedNetworkImage(
                  imageUrl: ref.read(apiClientProvider).imgUrl(thumbnailUrl),
                  cacheManager: TeqlifCacheManager(),
                  memCacheWidth: 88,
                  memCacheHeight: 88,
                  width: 44,
                  height: 44,
                  fit: BoxFit.cover,
                  errorWidget: (_, _, _) => _thumb(context, isPurchase),
                  placeholder: (_, _) => _thumb(context, isPurchase),
                ),
              )
            else
              _thumb(context, isPurchase),
            const SizedBox(width: 10),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    label,
                    style: TextStyle(
                      color: isPurchase ? const Color(0xFF6B21A8) : kPrimary,
                      fontSize: 11,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                  Text(
                    itemName,
                    style: TextStyle(
                      color: AppColors.textPrimary(context),
                      fontSize: 13,
                      fontWeight: FontWeight.w500,
                    ),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                  ),
                ],
              ),
            ),
            Text(
              TeqNumberFormatter.format(price, fieldKey: 'price', unit: '₺'),
              style: const TextStyle(
                color: Color(0xFF4ADE80),
                fontWeight: FontWeight.bold,
                fontSize: 13,
              ),
            ),
            const SizedBox(width: 4),
            Icon(
              Icons.chevron_right,
              size: 18,
              color: AppColors.iconSecondary(context),
            ),
          ],
        ),
      ),
    );
  }

  Widget _thumb(BuildContext context, bool isPurchase) {
    return Container(
      width: 44,
      height: 44,
      decoration: BoxDecoration(
        color: (isPurchase ? const Color(0xFF6B21A8) : kPrimary).withValues(
          alpha: 0.12,
        ),
        borderRadius: BorderRadius.circular(6),
      ),
      child: Icon(
        isPurchase ? Icons.shopping_bag_outlined : Icons.storefront_outlined,
        size: 22,
        color: isPurchase ? const Color(0xFF6B21A8) : kPrimary,
      ),
    );
  }
}

// ── Tıklanabilir URL'li mesaj metni ──────────────────────────────────────────

class _MessageText extends ConsumerWidget {
  final String content;
  final bool isMe;

  const _MessageText({required this.content, required this.isMe});

  // teqlif.com/ilan/{id}, teqlif://auction/{id} veya teqlif://direct-sale/{id} linklerini tespit et
  static final _linkRegex = RegExp(
    r'(https?://[^\s]+/ilan/(\d+)|teqlif://auction/(\d+)|teqlif://direct-sale/(\d+))',
  );

  Future<void> _openListing(BuildContext context, WidgetRef ref, int listingId) async {
    try {
      final resp = await http.get(Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/listings/$listingId'));
      if (resp.statusCode == 200 && context.mounted) {
        final listing = jsonDecode(resp.body) as Map<String, dynamic>;
        Navigator.push(
          context,
          MaterialPageRoute(
            builder: (_) => ListingDetailScreen(listing: listing),
          ),
        );
      }
    } catch (_) {}
  }

  Future<void> _openAuctionDetail(BuildContext context, WidgetRef ref, int auctionId) async {
    try {
      final token = await StorageService.getToken();
      if (token == null) return;
      final resp = await http.get(
        Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/auth/me/auction/$auctionId'),
        headers: {'Authorization': 'Bearer $token'},
      );
      if (resp.statusCode == 200 && context.mounted) {
        final body = jsonDecode(resp.body) as Map<String, dynamic>;
        final role = body['role'] as String?;
        final data = body['data'] as Map<String, dynamic>;
        if (role == 'buyer') {
          Navigator.push(
            context,
            MaterialPageRoute(
              builder: (_) => PurchaseDetailScreen(purchase: data),
            ),
          );
        } else if (role == 'seller') {
          Navigator.push(
            context,
            MaterialPageRoute(builder: (_) => SaleDetailScreen(sale: data)),
          );
        }
      }
    } catch (_) {}
  }

  Future<void> _openDirectSaleDetail(BuildContext context, int saleId) async {
    if (!context.mounted) return;
    Navigator.push(
      context,
      MaterialPageRoute(builder: (_) => DirectSaleDetailScreen(saleId: saleId)),
    );
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final loc = ref.watch(localizationProvider);
    final normalColor = isMe ? Colors.white : AppColors.textPrimary(context);
    const linkColor = Color(0xFF38BDF8);
    const auctionLinkColor = Color(0xFF4ADE80);

    final matches = _linkRegex.allMatches(content).toList();
    if (matches.isEmpty) {
      return Text(
        content,
        style: TextStyle(color: normalColor, fontSize: 14.5),
      );
    }

    final spans = <TextSpan>[];
    int cursor = 0;

    for (final match in matches) {
      if (match.start > cursor) {
        spans.add(
          TextSpan(
            text: content.substring(cursor, match.start),
            style: TextStyle(color: normalColor, fontSize: 14.5),
          ),
        );
      }

      if (match.group(2) != null) {
        // İlan linki
        final listingId = int.parse(match.group(2)!);
        spans.add(
          TextSpan(
            text: loc.t("msgGoToListing"),
            style: const TextStyle(
              color: linkColor,
              fontSize: 14.5,
              fontWeight: FontWeight.w700,
              decoration: TextDecoration.underline,
              decorationColor: linkColor,
            ),
            recognizer: TapGestureRecognizer()
              ..onTap = () => _openListing(context, ref, listingId),
          ),
        );
      } else if (match.group(3) != null) {
        // Açık artırma detay linki
        final auctionId = int.parse(match.group(3)!);
        spans.add(
          TextSpan(
            text: loc.t("msgGoToAuctionDetail"),
            style: const TextStyle(
              color: auctionLinkColor,
              fontSize: 14.5,
              fontWeight: FontWeight.w700,
              decoration: TextDecoration.underline,
              decorationColor: auctionLinkColor,
            ),
            recognizer: TapGestureRecognizer()
              ..onTap = () => _openAuctionDetail(context, ref, auctionId),
          ),
        );
      } else if (match.group(4) != null) {
        // Direkt satış detay linki
        const directSaleLinkColor = Color(0xFF6366F1);
        final saleId = int.parse(match.group(4)!);
        spans.add(
          TextSpan(
            text: loc.t("saleTypeDirect"),
            style: const TextStyle(
              color: directSaleLinkColor,
              fontSize: 14.5,
              fontWeight: FontWeight.w700,
              decoration: TextDecoration.underline,
              decorationColor: directSaleLinkColor,
            ),
            recognizer: TapGestureRecognizer()
              ..onTap = () => _openDirectSaleDetail(context, saleId),
          ),
        );
      }
      cursor = match.end;
    }

    if (cursor < content.length) {
      spans.add(
        TextSpan(
          text: content.substring(cursor),
          style: TextStyle(color: normalColor, fontSize: 14.5),
        ),
      );
    }

    return RichText(text: TextSpan(children: spans));
  }
}

// ── Yazıyor animasyonu ────────────────────────────────────────────────────────

class _TypingIndicator extends ConsumerStatefulWidget {
  const _TypingIndicator();
  @override
  ConsumerState<_TypingIndicator> createState() => _TypingIndicatorState();
}

class _TypingIndicatorState extends ConsumerState<_TypingIndicator>
    with SingleTickerProviderStateMixin {
  late AnimationController _ctrl;

  @override
  void initState() {
    super.initState();
    _ctrl = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 900),
    )..repeat();
  }

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: _ctrl,
      builder: (_, _) {
        return Row(
          mainAxisSize: MainAxisSize.min,
          children: List.generate(3, (i) {
            final phase = (((_ctrl.value * 3) - i) % 3) / 3;
            final opacity = (phase < 0.5 ? phase * 2 : (1 - phase) * 2).clamp(
              0.25,
              1.0,
            );
            return Container(
              margin: const EdgeInsetsDirectional.only(end: 3),
              width: 6,
              height: 6,
              decoration: BoxDecoration(
                color: kPrimary.withValues(alpha: opacity),
                shape: BoxShape.circle,
              ),
            );
          }),
        );
      },
    );
  }
}

// ── Tam ekran resim görüntüleyici ─────────────────────────────────────────────

class _FullScreenImagePage extends ConsumerWidget {
  final String url;
  const _FullScreenImagePage({required this.url});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Scaffold(
      backgroundColor: Colors.black,
      appBar: AppBar(
        backgroundColor: Colors.black,
        foregroundColor: Colors.white,
      ),
      body: Center(
        child: InteractiveViewer(
          child: CachedNetworkImage(
            imageUrl: url,
            cacheManager: TeqlifCacheManager(),
            memCacheWidth: 800,
            fit: BoxFit.contain,
            placeholder: (_, _) =>
                const CircularProgressIndicator(color: Colors.white),
            errorWidget: (_, _, _) =>
                const Icon(Icons.broken_image, color: Colors.white),
          ),
        ),
      ),
    );
  }
}

// ── Tam ekran video oynatıcı ──────────────────────────────────────────────────

class _FullScreenVideoPage extends ConsumerStatefulWidget {
  final String url;
  const _FullScreenVideoPage({required this.url});

  @override
  ConsumerState<_FullScreenVideoPage> createState() => _FullScreenVideoPageState();
}

class _FullScreenVideoPageState extends ConsumerState<_FullScreenVideoPage> {
  late VideoPlayerController _vCtrl;
  bool _initialized = false;
  bool _playing = false;

  @override
  void initState() {
    super.initState();
    _vCtrl = VideoPlayerController.networkUrl(Uri.parse(widget.url))
      ..initialize().then((_) {
        if (!mounted) return;
        _vCtrl.play();
        setState(() {
          _initialized = true;
          _playing = true;
        });
      });
    _vCtrl.addListener(() {
      if (mounted && _vCtrl.value.isPlaying != _playing) {
        setState(() => _playing = _vCtrl.value.isPlaying);
      }
    });
  }

  @override
  void dispose() {
    _vCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: Colors.black,
      appBar: AppBar(
        backgroundColor: Colors.black,
        foregroundColor: Colors.white,
      ),
      body: Center(
        child: _initialized
            ? GestureDetector(
                onTap: () {
                  _vCtrl.value.isPlaying ? _vCtrl.pause() : _vCtrl.play();
                },
                child: Stack(
                  alignment: Alignment.center,
                  children: [
                    AspectRatio(
                      aspectRatio: _vCtrl.value.aspectRatio,
                      child: VideoPlayer(_vCtrl),
                    ),
                    if (!_playing)
                      Container(
                        padding: const EdgeInsets.all(16),
                        decoration: BoxDecoration(
                          color: Colors.black45,
                          shape: BoxShape.circle,
                        ),
                        child: const Icon(
                          Icons.play_arrow,
                          color: Colors.white,
                          size: 48,
                        ),
                      ),
                  ],
                ),
              )
            : const CircularProgressIndicator(color: Colors.white),
      ),
    );
  }
}

class _CallPermissionRow extends ConsumerWidget {
  final int otherUserId;
  const _CallPermissionRow({required this.otherUserId});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(directChatRequestProvider(otherUserId)).valueOrNull;
    if (state == null) return const SizedBox.shrink();
    if (state.isInitiator) return const SizedBox.shrink();
    if (state.status != 'accepted') return const SizedBox.shrink();
    if (!state.callPermissionEditable) return const SizedBox.shrink();

    final loc = ref.read(localizationProvider);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
      decoration: BoxDecoration(
        border: Border(bottom: BorderSide(color: Theme.of(context).dividerColor, width: 0.5)),
      ),
      child: Row(
        children: [
          Expanded(
            child: Text(
              loc.t('callPermissionBarText'),
              style: Theme.of(context).textTheme.bodySmall,
            ),
          ),
          const SizedBox(width: 8),
          Switch.adaptive(
            value: state.callAllowed,
            onChanged: (v) => ref.read(directChatRequestProvider(otherUserId).notifier).setCallAllowed(v),
          ),
        ],
      ),
    );
  }
}

class _GlowCallIcon extends StatefulWidget {
  final IconData icon;
  final VoidCallback onPressed;
  final String? tooltip;

  const _GlowCallIcon({required this.icon, required this.onPressed, this.tooltip});

  @override
  State<_GlowCallIcon> createState() => _GlowCallIconState();
}

class _GlowCallIconState extends State<_GlowCallIcon>
    with SingleTickerProviderStateMixin {
  late AnimationController _ctrl;
  late Animation<double> _anim;

  @override
  void initState() {
    super.initState();
    _ctrl = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 1400),
    )..repeat(reverse: true);
    _anim = CurvedAnimation(parent: _ctrl, curve: Curves.easeInOut);
  }

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: _anim,
      builder: (context, _) {
        return Container(
          width: 40,
          height: 40,
          margin: const EdgeInsets.symmetric(horizontal: 4, vertical: 4),
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            boxShadow: [
              BoxShadow(
                color: kPrimary.withValues(alpha: 0.12 + _anim.value * 0.28),
                blurRadius: 6 + _anim.value * 10,
                spreadRadius: _anim.value * 2,
              ),
            ],
          ),
          child: Material(
            color: Colors.transparent,
            shape: const CircleBorder(),
            clipBehavior: Clip.antiAlias,
            child: InkWell(
              onTap: widget.onPressed,
              child: Tooltip(
                message: widget.tooltip ?? '',
                child: Icon(widget.icon, size: 22, color: kPrimary),
              ),
            ),
          ),
        );
      },
    );
  }
}

