import 'dart:async';
import 'dart:ui' as ui;
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:livekit_client/livekit_client.dart';
import 'package:permission_handler/permission_handler.dart';
import 'package:wakelock_plus/wakelock_plus.dart';
import '../../config/theme.dart';
import '../../config/app_colors.dart';
import '../../models/stream.dart';
import '../../services/wallet_service.dart';
import '../../services/stream_service.dart';
import 'viewmodels/host_stream_view_model.dart';
import 'seller_report_screen.dart';
import '../../widgets/commerce_panel_wrapper.dart';
import '../../widgets/chat_panel.dart';
import '../../services/moderation_service.dart';
import '../../services/upload_service.dart';
import '../../widgets/live/floating_hearts.dart';
import '../../widgets/live/gift_hud.dart';
import '../../widgets/live/host_top_bar.dart';
import '../../widgets/live/hype_meter_widget.dart';
import '../../widgets/live/live_video_player.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../core/logger_service.dart';
import '../../core/app_exception.dart';
import '../../services/localization_service.dart';
import '../../utils/error_helper.dart';
import '../../ui_library/components/buttons/teq_button.dart';
import '../../ui_library/components/inputs/teq_text_field.dart';
import '../../ui_library/components/overlays/teq_bottom_sheet.dart';
import '../../ui_library/components/overlays/teq_toast.dart';
import '../../ui_library/components/live/commerce_activity_overlay.dart';
import '../../ui_library/components/live/commerce_activity_toggle.dart';
import '../../ui_library/foundation/teq_spacing.dart';
import '../../providers/commerce_activity_provider.dart';
import '../../widgets/live/countdown_button.dart';
import 'package:cached_network_image/cached_network_image.dart';
import '../../core/network/api_client.dart';
import '../../services/image_cache_manager.dart';
import '../public_profile_screen.dart';

final _log = LoggerService.instance;

// ── Host stream sabitleri ──────────────────────────────────────────────────────
const _kThumbnailInitialDelaySeconds =
    5; // yayın başlayınca ilk thumbnail gecikmesi
const _kThumbnailRefreshSeconds = 60; // thumbnail yenileme aralığı

class HostStreamScreen extends ConsumerStatefulWidget {
  final StreamTokenOut streamToken;
  final String title;
  final String hostUsername;

  /// Kullanıcı blast özelliğini onayladı ama henüz gönderilmedi.
  /// LiveKit bağlantısı kurulunca confirmLive'dan sonra blast gönderilir.
  final bool blastApproved;
  final double blastCost;

  /// Kullanıcının seçtiği yayın kalitesi: '540p' | '720p' | '1080p'
  final String quality;

  const HostStreamScreen({
    super.key,
    required this.streamToken,
    required this.title,
    required this.hostUsername,
    this.blastApproved = false,
    this.blastCost = 0,
    this.quality = '720p',
  });

  @override
  ConsumerState<HostStreamScreen> createState() => _HostStreamScreenState();
}

class _HostStreamScreenState extends ConsumerState<HostStreamScreen>
    with WidgetsBindingObserver {
  // Bağlantı state'i HostStreamViewModel'de; burada yalnızca View state'i kalır.

  // Arka plana geçiş yaşandıysa true — resume'da kamera track'ini yenile
  bool _wasBackgrounded = false;

  final _videoKey = GlobalKey();
  Timer? _thumbTimer;
  int _viewerCount = 0;
  bool _activityVisible = true;
  double? _activityPanelTop;
  final ScrollController _activityScrollCtrl = ScrollController();
  final Set<String> _mutedUsers = {};
  double _currentZoom = 1.0;
  static const double _maxZoom = 8.0;
  final Set<String> _modUsers = {};
  String? _coHostUsername;
  double? _pipTop;
  double? _pipLeft;
  int _audienceSize = 0;
  double _audienceCost = 0.0;
  bool _blastSending = false;
  bool _blastDismissed = false;
  bool _viewersShowing = false;
  final _chatKey = GlobalKey<ChatPanelState>();
  final _heartsKey = GlobalKey<FloatingHeartsState>();
  final _hypeScore = ValueNotifier<int>(0);
  late final HostStreamViewModel _vm;

  // Balina Radarı HUD
  OverlayEntry? _whaleHudEntry;
  Timer? _whaleHudTimer;
  OverlayEntry? _giftHudEntry;
  Timer? _giftHudTimer;

  @override
  void initState() {
    super.initState();
    _vm = ref.read(hostStreamViewModelProvider);

    // Navigasyon callback'lerini ViewModel'e bağla
    _vm.onNavigateToReport = (id, title) {
      if (!mounted) return;
      _thumbTimer?.cancel();
      _thumbTimer = null;
      Navigator.pushAndRemoveUntil(
        context,
        MaterialPageRoute(
          builder: (_) => SellerReportScreen(streamId: id, streamTitle: title),
        ),
        (route) => route.isFirst,
      );
    };
    _vm.onNavigateHome = () {
      if (!mounted) return;
      _thumbTimer?.cancel();
      _thumbTimer = null;
      Navigator.pushNamedAndRemoveUntil(context, '/home', (_) => false);
    };

    WidgetsBinding.instance.addObserver(this);
    StreamService.isHosting = true;
    SystemChrome.setEnabledSystemUIMode(SystemUiMode.immersiveSticky);
    SystemChrome.setPreferredOrientations([DeviceOrientation.portraitUp]);
    WakelockPlus.enable();

    _vm.connect(
      widget.streamToken,
      title: widget.title,
      category: widget.streamToken.category,
      loc: ref.read(localizationProvider),
      blastApproved: widget.blastApproved,
      blastCost: widget.blastCost,
      onConnected: () {
        if (!mounted) return;
        _thumbTimer = Timer(
          const Duration(seconds: _kThumbnailInitialDelaySeconds),
          _autoCaptureThumbnail,
        );
      },
    );

    if (widget.streamToken.category != 'chat') {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        ref
            .read(
              commerceActivityProvider(widget.streamToken.streamId).notifier,
            )
            .loadHistory(widget.streamToken.streamId);
      });
    }
    if (!widget.blastApproved) _loadAudienceSize();
  }

  // T-HC-02: Uygulama ön plana döndüğünde izinleri kontrol et.
  // Kullanıcı yayındayken sistem ayarlarından izni kaldırıp geri dönebilir.
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (_vm.room == null || _vm.error != null) return;
    if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.inactive) {
      _wasBackgrounded = true;
      _vm.handleBackground(ref.read(localizationProvider));
      return;
    }
    if (state == AppLifecycleState.resumed) {
      final wasBackgrounded = _wasBackgrounded;
      _wasBackgrounded = false;
      _vm.recheckPermissionsAfterResume(wasBackgrounded, ref.read(localizationProvider));
    }
  }

  void _showGiftHud(String sender, String giftName, int cost) {
    if (!mounted) return;
    _giftHudTimer?.cancel();
    _giftHudEntry?.remove();
    _giftHudEntry = null;
    final overlay = Overlay.of(context);
    _giftHudEntry = OverlayEntry(
      builder: (_) => GiftHud(sender: sender, giftName: giftName, cost: cost),
    );
    overlay.insert(_giftHudEntry!);
    _giftHudTimer = Timer(const Duration(seconds: 4), () {
      _giftHudEntry?.remove();
      _giftHudEntry = null;
    });
  }

  void _showWhaleHud(String username, String tier) {
    if (!mounted) return;
    _whaleHudTimer?.cancel();
    _whaleHudEntry?.remove();
    _whaleHudEntry = null;

    final overlay = Overlay.of(context);
    _whaleHudEntry = OverlayEntry(
      builder: (_) => _WhaleHud(username: username, tier: tier),
    );
    overlay.insert(_whaleHudEntry!);
    _whaleHudTimer = Timer(const Duration(seconds: 4), () {
      _whaleHudEntry?.remove();
      _whaleHudEntry = null;
    });
  }

  Future<void> _loadAudienceSize() async {
    final result = await ref
        .read(hostStreamViewModelProvider)
        .getAudienceSize(widget.title, widget.streamToken.category);
    if (!mounted || result == null) return;
    final size = result['audience_size'] as int? ?? 0;
    final cost = (result['estimated_cost'] as num?)?.toInt() ?? 0;
    if (size > 0) {
      setState(() {
        _audienceSize = size;
        _audienceCost = cost.toDouble();
      });
    }
  }

  Future<void> _sendLeadBlast() async {
    final loc = ref.read(localizationProvider);
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (_) => AlertDialog(
        backgroundColor: const Color(0xFF1E293B),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
        title: Text(
          loc.t('hostNotifDialogTitle'),
          style: const TextStyle(
            color: Colors.white,
            fontWeight: FontWeight.w800,
          ),
        ),
        content: Text(
          _audienceCost == 0
              ? loc.t('blastConfirmBodyFree', {
                  'count': _audienceSize.toString(),
                })
              : loc.t('blastConfirmBodyPaid', {
                  'count': _audienceSize.toString(),
                  'cost': _audienceCost.toInt().toString(),
                }),
          style: const TextStyle(color: Color(0xFF94A3B8), height: 1.5),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: Text(
              loc.t('btnDismiss'),
              style: const TextStyle(color: Color(0xFF64748B)),
            ),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            style: FilledButton.styleFrom(
              backgroundColor: const Color(0xFFEF4444),
            ),
            child: Text(
              loc.t('btnSend'),
              style: const TextStyle(fontWeight: FontWeight.w700),
            ),
          ),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;

    setState(() => _blastSending = true);
    try {
      final result = await ref
          .read(hostStreamViewModelProvider)
          .sendLeadBlast(
            widget.title,
            widget.streamToken.category,
            _audienceCost.toInt(),
          );
      if (!mounted) return;
      if (result != null && result['error'] == null) {
        await WalletService.invalidateBalance();
        final sent = result['sent'] as int? ?? _audienceSize;
        final msg = sent > 0
            ? loc.t('blastSent', {'count': sent.toString()})
            : loc.t('blastStarted');
        TeqToast.success(msg);
        setState(() {
          _audienceSize = 0;
          _audienceCost = 0.0;
        });
      } else {
        final errMsg = result?['error'] as String? ?? loc.t('blastError');
        TeqToast.error(errMsg);
      }
    } finally {
      if (mounted) setState(() => _blastSending = false);
    }
  }

  Future<void> _showAudienceInsights(BuildContext ctx) async {
    final streamId = widget.streamToken.streamId;
    final loc = ref.read(localizationProvider);
    Map<String, dynamic>? data;
    bool loading = true;

    await showModalBottomSheet(
      context: ctx,
      isScrollControlled: true,
      backgroundColor: Colors.transparent,
      builder: (sheetCtx) {
        return StatefulBuilder(
          builder: (innerCtx, setSt) {
            if (loading) {
              () async {
                try {
                  final d = await ref
                      .read(hostStreamViewModelProvider)
                      .fetchAudienceInsights(streamId);
                  setSt(() {
                    data = d;
                    loading = false;
                  });
                } catch (_) {
                  setSt(() => loading = false);
                }
              }();
            }
            return Container(
              decoration: const BoxDecoration(
                color: Color(0xFF1A2332),
                borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
              ),
              padding: const EdgeInsetsDirectional.fromSTEB(20, 20, 20, 32),
              child: loading
                  ? const SizedBox(
                      height: 180,
                      child: Center(
                        child: CircularProgressIndicator(color: Colors.white54),
                      ),
                    )
                  : data == null
                  ? SizedBox(
                      height: 120,
                      child: Center(
                        child: Text(
                          loc.t('hostStreamDataError'),
                          style: const TextStyle(color: Colors.white60),
                        ),
                      ),
                    )
                  : Column(
                      mainAxisSize: MainAxisSize.min,
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Row(
                          children: [
                            const Icon(
                              Icons.people,
                              color: Colors.white,
                              size: 18,
                            ),
                            const SizedBox(width: 8),
                            Text(
                              loc.t('audienceInsightsTitle'),
                              style: const TextStyle(
                                color: Colors.white,
                                fontSize: 16,
                                fontWeight: FontWeight.w700,
                              ),
                            ),
                            const Spacer(),
                            Text(
                              loc.t('audienceInsightsViewers', {
                                'count': (data!['viewer_count'] as int? ?? 0)
                                    .toString(),
                              }),
                              style: const TextStyle(
                                color: Colors.white54,
                                fontSize: 12,
                              ),
                            ),
                          ],
                        ),
                        const SizedBox(height: 16),
                        if (data!['avg_budget'] != null)
                          _InsightTile(
                            icon: '💰',
                            label: loc.t('audienceAvgBudget'),
                            value:
                                '${(data!['avg_budget'] as num).toStringAsFixed(0)} ₺',
                            color: const Color(0xFF10B981),
                          ),
                        const SizedBox(height: 8),
                        ...(data!['segments'] as List? ?? []).map((s) {
                          final seg = s as Map<String, dynamic>;
                          final color = _hexToColor(
                            seg['color'] as String? ?? '#6B7280',
                          );
                          return Padding(
                            padding: const EdgeInsets.only(bottom: 6),
                            child: Row(
                              children: [
                                Container(
                                  width: 10,
                                  height: 10,
                                  decoration: BoxDecoration(
                                    color: color,
                                    shape: BoxShape.circle,
                                  ),
                                ),
                                const SizedBox(width: 8),
                                Text(
                                  loc.tOr(seg['label'] as String? ?? '', seg['label'] as String? ?? ''),
                                  style: const TextStyle(
                                    color: Colors.white70,
                                    fontSize: 13,
                                  ),
                                ),
                                const Spacer(),
                                Text(
                                  '${seg['count']}',
                                  style: const TextStyle(
                                    color: Colors.white,
                                    fontSize: 13,
                                    fontWeight: FontWeight.w700,
                                  ),
                                ),
                              ],
                            ),
                          );
                        }),
                        if ((data!['ready_buyers_count'] as int? ?? 0) > 0) ...[
                          const SizedBox(height: 8),
                          _InsightTile(
                            icon: '🎯',
                            label: loc.t('audienceProViewers'),
                            value: '${data!['ready_buyers_count']}',
                            color: const Color(0xFF3B82F6),
                          ),
                        ],
                      ],
                    ),
            );
          },
        );
      },
    );
  }

  Color _hexToColor(String hex) {
    try {
      return Color(int.parse(hex.replaceFirst('#', '0xFF')));
    } catch (_) {
      return Colors.grey;
    }
  }

  void _showHypeAlert(String message) {
    if (!mounted) return;
    TeqToast.warning('🔥 $message', duration: const Duration(seconds: 5));
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    StreamService.isHosting = false;
    _thumbTimer?.cancel();
    _whaleHudTimer?.cancel();
    _whaleHudEntry?.remove();
    _giftHudTimer?.cancel();
    _giftHudEntry?.remove();
    _hypeScore.dispose();
    _activityScrollCtrl.dispose();
    WakelockPlus.disable();
    SystemChrome.setEnabledSystemUIMode(SystemUiMode.edgeToEdge);
    SystemChrome.setPreferredOrientations(DeviceOrientation.values);
    // Room disconnect ve listener temizliği HostStreamViewModel.dispose()'da yapılır.
    // ChangeNotifierProvider.autoDispose, screen dispose edilince VM'i otomatik dispose eder.
    super.dispose();
  }

  Future<void> _switchCamera() async {
    await _vm.switchCamera();
    if (mounted) setState(() => _currentZoom = 1.0);
  }

  void _onBidAdded(String bidder, double amount, String? itemName) {
    ref
        .read(commerceActivityProvider(widget.streamToken.streamId).notifier)
        .addBidEvent(bidder, amount, itemName);
  }

  void _onPurchaseAdded(String buyer, double price, int qty, String? title) {
    ref
        .read(commerceActivityProvider(widget.streamToken.streamId).notifier)
        .addPurchaseEvent(buyer, price, qty, title);
  }

  void _onAuctionReset() {
    setState(() {});
  }

  Future<void> _showViewers() async {
    if (_viewersShowing) return;
    _viewersShowing = true;
    List<Map<String, dynamic>> viewers = [];
    try {
      viewers = await ref
          .read(hostStreamViewModelProvider)
          .getViewers(widget.streamToken.streamId);
    } catch (e, st) {
      _log.captureException(e, stackTrace: st, tag: 'HostStream.showViewers');
    }
    if (!mounted) {
      _viewersShowing = false;
      return;
    }
    final loc = ref.read(localizationProvider);
    await TeqBottomSheet.show(
      context: context,
      title: loc.t('hostViewersTitle', {'count': viewers.length.toString()}),
      child: _ViewersBottomSheet(
        viewers: viewers,
        noViewersText: loc.t('liveNoViewers'),
        noViewersTip: loc.t('liveNoViewersTip'),
      ),
    );
    _viewersShowing = false;
  }

  // ── Sabitleme girişi ──────────────────────────────────────────────────────

  void _showPinInput() {
    final loc = ref.read(localizationProvider);
    TeqBottomSheet.show<void>(
      context: context,
      isScrollControlled: true,
      title: loc.t('btnPin'),
      child: _PinInputSheet(
        onPin: (content) {
          _chatKey.currentState?.sendHostPin(content);
          Navigator.of(context).pop();
        },
      ),
    );
  }

  Future<void> _inviteCoHost(String username) async {
    try {
      await ref
          .read(hostStreamViewModelProvider)
          .inviteCoHost(widget.streamToken.streamId, username);
      if (mounted) {
        TeqToast.info(ref.read(localizationProvider).t('hostInvitedToStage'));
      }
    } catch (e) {
      if (mounted) {
        handleError(e, ref.read(localizationProvider));
      }
    }
  }

  void _showModSheet(String username) {
    if (username == widget.hostUsername) return;
    showModalBottomSheet(
      context: context,
      backgroundColor: Colors.transparent,
      builder: (_) => _ModerationSheet(
        streamId: widget.streamToken.streamId,
        username: username,
        isMuted: _mutedUsers.contains(username),
        currentCoHostUsername: _coHostUsername,
        onRemoveCoHost: _coHostUsername == username
            ? () async {
                try {
                  await ref
                      .read(hostStreamViewModelProvider)
                      .removeCoHost(widget.streamToken.streamId, username);
                  setState(() => _coHostUsername = null);
                } catch (e, st) {
                  _log.captureException(
                    e,
                    stackTrace: st,
                    tag: 'HostStream.removeCoHost',
                  );
                  if (mounted) handleError(e, ref.read(localizationProvider));
                }
              }
            : null,
        isMod: _modUsers.contains(username),
        onMuted: () => setState(() => _mutedUsers.add(username)),
        onUnmuted: () => setState(() => _mutedUsers.remove(username)),
        onPromoted: () => setState(() => _modUsers.add(username)),
        onDemoted: () => setState(() => _modUsers.remove(username)),
        onInviteCoHost: () => _inviteCoHost(username),
      ),
    );
  }

  Future<void> _endStream() async {
    final loc = ref.read(localizationProvider);
    final confirm = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: const Color(0xFF1E293B),
        title: Text(
          loc.t('liveEndStreamTitle'),
          style: const TextStyle(color: Colors.white, fontSize: 16),
        ),
        content: Text(
          loc.t('liveEndStreamConfirm'),
          style: const TextStyle(color: Color(0xFF94A3B8)),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: Text(
              loc.t('btnCancel'),
              style: const TextStyle(color: Color(0xFF64748B)),
            ),
          ),
          ElevatedButton(
            style: ElevatedButton.styleFrom(
              backgroundColor: Colors.red,
              shape: RoundedRectangleBorder(
                borderRadius: BorderRadius.circular(8),
              ),
            ),
            onPressed: () => Navigator.pop(ctx, true),
            child: Text(
              loc.t('liveEndStreamBtn'),
              style: const TextStyle(color: Colors.white),
            ),
          ),
        ],
      ),
    );
    if (confirm != true) return;
    // ViewModel listener'ı önce dispose eder (disconnect sonrası reconnect döngüsünü
    // engeller), ardından API çağrısı, kamera/mic kapatma, room disconnect ve navigasyon.
    await _vm.closeRoomAndNavigate(widget.streamToken.streamId, widget.title);
  }

  Future<void> _autoCaptureThumbnail() async {
    if (!mounted) return;
    try {
      if (_vm.localVideoTrack == null) return; // try içinde: finally reschedule yapar
      final boundary =
          _videoKey.currentContext?.findRenderObject()
              as RenderRepaintBoundary?;
      if (boundary == null) return;
      final image = await boundary.toImage(pixelRatio: 0.5);
      final byteData = await image.toByteData(format: ui.ImageByteFormat.png);
      if (byteData == null) return;
      await ref
          .read(hostStreamViewModelProvider)
          .uploadThumbnail(
            widget.streamToken.streamId,
            byteData.buffer.asUint8List(),
          );
    } catch (e, st) {
      _log.captureException(
        e,
        stackTrace: st,
        tag: 'HostStream.thumbnail',
        shouldCapture: false,
      );
    } finally {
      // Hata olsa bile her 60 saniyede bir tekrar dene
      if (mounted) {
        _thumbTimer = Timer(
          const Duration(seconds: _kThumbnailRefreshSeconds),
          _autoCaptureThumbnail,
        );
      }
    }
  }

  Future<String?> _captureProofImageHelper() async {
    if (!mounted || _vm.localVideoTrack == null) return null;
    try {
      final boundary =
          _videoKey.currentContext?.findRenderObject()
              as RenderRepaintBoundary?;
      if (boundary == null) return null;
      final image = await boundary.toImage(pixelRatio: 1.0);
      final byteData = await image.toByteData(format: ui.ImageByteFormat.png);
      if (byteData == null) return null;

      final result = await ref.read(uploadServiceProvider).uploadBytes(
        byteData.buffer.asUint8List(),
        'proof.jpg',
      );
      return result.url;
    } catch (e, st) {
      _log.captureException(
        e,
        stackTrace: st,
        tag: 'HostStream.proofCapture',
        shouldCapture: true,
      );
      return null;
    }
  }

  @override
  Widget build(BuildContext context) {
    final vm = ref.watch(hostStreamViewModelProvider);
    final loc = ref.watch(localizationProvider);
    final topPad = MediaQuery.of(context).padding.top;
    final botPad = MediaQuery.of(context).padding.bottom;
    final screenH = MediaQuery.of(context).size.height;
    _activityPanelTop ??= topPad + 66;

    // Auto-scroll to top whenever new activity arrives
    ref.listen(commerceActivityProvider(widget.streamToken.streamId), (_, _) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (_activityScrollCtrl.hasClients) {
          _activityScrollCtrl.jumpTo(0);
        }
      });
    });
    // Oda bağlıysa UI her zaman gösterilir — _connecting flag'ine bağımlı değil
    final live = vm.room != null && vm.error == null;

    return PopScope(
      canPop: false,
      child: Scaffold(
        backgroundColor: Colors.black,
        resizeToAvoidBottomInset: false,
        body: Stack(
          children: [
            // ── Video katmanı (tam ekran) — Transform.scale ile anlık zoom ──
            Positioned.fill(
              child: ClipRect(
                child: Transform.scale(
                  scale: _currentZoom,
                  child: LiveVideoPlayer(
                    track: vm.localVideoTrack,
                    cameraEnabled: vm.cameraEnabled,
                    repaintKey: _videoKey,
                    isFrontCamera: vm.isFrontCamera,
                  ),
                ),
              ),
            ),

            // ── Uçuşan kalpler katmanı ────────────────────────────────────
            FloatingHearts(key: _heartsKey),

            // ── Bağlanıyor — sadece oda henüz bağlı değilken ───────────────
            if (vm.room == null && vm.error == null)
              Positioned.fill(
                child: ColoredBox(
                  color: Colors.black,
                  child: Center(
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        const CircularProgressIndicator(color: kPrimary),
                        const SizedBox(height: 16),
                        Text(
                          ref.read(localizationProvider).t('liveConnecting'),
                          style: const TextStyle(
                            color: Colors.white70,
                            fontSize: 14,
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),

            // ── Hata ────────────────────────────────────────────────────────
            if (vm.error != null)
              Positioned.fill(
                child: ColoredBox(
                  color: Colors.black,
                  child: Center(
                    child: Padding(
                      padding: const EdgeInsets.all(24),
                      child: Column(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          const Icon(
                            Icons.error_outline,
                            color: Colors.red,
                            size: 52,
                          ),
                          const SizedBox(height: 12),
                          Text(
                            vm.error!,
                            style: const TextStyle(
                              color: Colors.white70,
                              fontSize: 14,
                            ),
                            textAlign: TextAlign.center,
                          ),
                          const SizedBox(height: 20),
                          ElevatedButton(
                            onPressed: () async {
                              await openAppSettings();
                            },
                            child: Text(
                              ref
                                  .read(localizationProvider)
                                  .tOr('permOpenSettings', 'Ayarları Aç'),
                            ),
                          ),
                          const SizedBox(height: 8),
                          TextButton(
                            onPressed: () => Navigator.pushNamedAndRemoveUntil(
                              context,
                              '/home',
                              (route) => false,
                            ),
                            child: Text(
                              ref.read(localizationProvider).t('btnGoBack'),
                              style: const TextStyle(color: Colors.white54),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
              ),

            // ── Üst bar: CANLI rozeti + izleyici + başlık + Bitir ──────────
            if (live)
              Positioned(
                top: 0,
                left: 0,
                right: 0,
                child: HostTopBar(
                  topPad: topPad,
                  viewerCount: _viewerCount,
                  title: widget.title,
                  micEnabled: vm.micEnabled,
                  cameraEnabled: vm.cameraEnabled,
                  connectionQuality: vm.connectionQuality,
                  quality: widget.quality,
                  onViewersTap: _showViewers,
                  onToggleMic: () => _vm.toggleMic(ref.read(localizationProvider)),
                  onToggleCamera: () => _vm.toggleCamera(ref.read(localizationProvider)),
                  onSwitchCamera: _switchCamera,
                  onEndStream: _endStream,
                ),
              ),

            // ── Hype Meter — sağ üst köşe, top bar altında ─────────────────
            if (live)
              Positioned(
                top: topPad + 64,
                right: 8,
                child: HypeMeterWidget(hypeScore: _hypeScore),
              ),

            // ── Alt panel: sohbet + açık artırma ───────────────────────────
            if (live)
              Positioned(
                bottom: 0,
                left: 0,
                right: 0,
                child: Container(
                  padding: EdgeInsets.only(bottom: botPad + 8),
                  decoration: const BoxDecoration(
                    gradient: LinearGradient(
                      begin: Alignment.bottomCenter,
                      end: Alignment.topCenter,
                      colors: [Color(0xCC000000), Colors.transparent],
                      stops: [0.0, 1.0],
                    ),
                  ),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      // Sohbet (mesajlar üstte yüzer)
                      ChatPanel(
                        key: _chatKey,
                        streamId: widget.streamToken.streamId,
                        onViewerCountChanged: (n) {
                          setState(() => _viewerCount = n);
                        },
                        onUsernameTap: _showModSheet,
                        // İzleyiciler kalp gönderdiğinde host ekranında uçsun
                        onStreamLike: (_, _) =>
                            _heartsKey.currentState?.addHeart(isLocal: false),
                        onCoHostAccepted: (username) =>
                            setState(() => _coHostUsername = username),
                        onCoHostRemoved: (_) =>
                            setState(() => _coHostUsername = null),
                        onWhaleAlert: _showWhaleHud,
                        onGift: _showGiftHud,
                        onHypeUpdate: (s) => _hypeScore.value = s,
                        onHypeAlert: _showHypeAlert,
                        pinAtBottom: true,
                        pinDismissible: true,
                        onPinChanged: _vm.setPinned,
                      ),
                      // ── Pin butonları ─────────────────────────────────────
                      ValueListenableBuilder<bool>(
                        valueListenable: _vm.hasPinned,
                        builder: (context, hasPinned, _) => Padding(
                          padding: const EdgeInsets.symmetric(
                            horizontal: 12,
                            vertical: 2,
                          ),
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              // Sabitle
                              GestureDetector(
                                onTap: _showPinInput,
                                child: Container(
                                  padding: const EdgeInsets.symmetric(
                                    horizontal: 10,
                                    vertical: 5,
                                  ),
                                  decoration: BoxDecoration(
                                    color: const Color(0x88000000),
                                    borderRadius: BorderRadius.circular(16),
                                    border: Border.all(
                                      color: Colors.amber.withValues(alpha: 0.5),
                                    ),
                                  ),
                                  child: Row(
                                    mainAxisSize: MainAxisSize.min,
                                    children: [
                                      const Icon(
                                        Icons.push_pin_rounded,
                                        size: 13,
                                        color: Colors.amber,
                                      ),
                                      const SizedBox(width: 4),
                                      Text(
                                        ref
                                            .read(localizationProvider)
                                            .t('btnPin'),
                                        style: const TextStyle(
                                          color: Colors.white70,
                                          fontSize: 11,
                                          fontWeight: FontWeight.w500,
                                        ),
                                      ),
                                    ],
                                  ),
                                ),
                              ),
                              const SizedBox(width: 6),
                              // Sabiti Kaldır — yalnızca aktif pin varken etkin görünür
                              GestureDetector(
                                onTap: hasPinned
                                    ? () => _chatKey.currentState?.sendHostPin('')
                                    : null,
                                child: Container(
                                  padding: const EdgeInsets.symmetric(
                                    horizontal: 8,
                                    vertical: 5,
                                  ),
                                  decoration: BoxDecoration(
                                    color: hasPinned
                                        ? const Color(0x88000000)
                                        : const Color(0x33000000),
                                    borderRadius: BorderRadius.circular(16),
                                    border: Border.all(
                                      color: hasPinned
                                          ? Colors.white54
                                          : Colors.white24,
                                    ),
                                  ),
                                  child: Text(
                                    loc.t('btnRemovePin'),
                                    style: TextStyle(
                                      color: hasPinned
                                          ? Colors.white70
                                          : Colors.white30,
                                      fontSize: 10,
                                      fontWeight: FontWeight.w500,
                                    ),
                                  ),
                                ),
                              ),
                            ],
                          ),
                        ),
                      ),
                      // ── Lead blast butonu ──────────────────────────────────
                      if (_audienceSize > 0 && !_blastDismissed)
                        Padding(
                          padding: const EdgeInsetsDirectional.fromSTEB(
                            12,
                            4,
                            12,
                            4,
                          ),
                          child: Stack(
                            clipBehavior: Clip.none,
                            children: [
                              GestureDetector(
                                onTap: _blastSending ? null : _sendLeadBlast,
                                child: Container(
                                  padding: const EdgeInsets.symmetric(
                                    horizontal: 14,
                                    vertical: 10,
                                  ),
                                  decoration: BoxDecoration(
                                    gradient: _blastSending
                                        ? null
                                        : const LinearGradient(
                                            colors: [
                                              Color(0xFFDC2626),
                                              Color(0xFFEF4444),
                                            ],
                                          ),
                                    color: _blastSending
                                        ? const Color(0x661E293B)
                                        : null,
                                    borderRadius: BorderRadius.circular(14),
                                    boxShadow: _blastSending
                                        ? null
                                        : [
                                            BoxShadow(
                                              color: const Color(
                                                0xFFEF4444,
                                              ).withValues(alpha: 0.4),
                                              blurRadius: 12,
                                              offset: const Offset(0, 4),
                                            ),
                                          ],
                                  ),
                                  child: Row(
                                    mainAxisSize: MainAxisSize.min,
                                    children: _blastSending
                                        ? [
                                            const SizedBox(
                                              width: 14,
                                              height: 14,
                                              child: CircularProgressIndicator(
                                                strokeWidth: 2,
                                                color: Colors.white54,
                                              ),
                                            ),
                                            const SizedBox(width: 8),
                                            Text(
                                              loc.t('blastSending'),
                                              style: const TextStyle(
                                                color: Colors.white54,
                                                fontSize: 12,
                                                fontWeight: FontWeight.w600,
                                              ),
                                            ),
                                          ]
                                        : [
                                            const Text(
                                              '🎯',
                                              style: TextStyle(fontSize: 14),
                                            ),
                                            const SizedBox(width: 6),
                                            Text(
                                              _audienceCost == 0
                                                  ? loc.t('blastBtnFree', {
                                                      'count': _audienceSize
                                                          .toString(),
                                                    })
                                                  : loc.t('blastBtnPaid', {
                                                      'count': _audienceSize
                                                          .toString(),
                                                      'cost': _audienceCost
                                                          .toInt()
                                                          .toString(),
                                                    }),
                                              style: const TextStyle(
                                                color: Colors.white,
                                                fontSize: 12,
                                                fontWeight: FontWeight.w800,
                                              ),
                                            ),
                                          ],
                                  ),
                                ),
                              ),
                              // ── Kapat X ─────────────────────────────────
                              Positioned(
                                top: -6,
                                right: -6,
                                child: GestureDetector(
                                  onTap: () =>
                                      setState(() => _blastDismissed = true),
                                  behavior: HitTestBehavior.opaque,
                                  child: Container(
                                    width: 20,
                                    height: 20,
                                    decoration: const BoxDecoration(
                                      color: Color(0xFF1E293B),
                                      shape: BoxShape.circle,
                                    ),
                                    child: const Icon(
                                      Icons.close_rounded,
                                      color: Colors.white70,
                                      size: 12,
                                    ),
                                  ),
                                ),
                              ),
                            ],
                          ),
                        ),
                      // ── Audience Insights butonu ───────────────────────
                      Padding(
                        padding: const EdgeInsetsDirectional.fromSTEB(
                          12,
                          0,
                          12,
                          4,
                        ),
                        child: GestureDetector(
                          onTap: () => _showAudienceInsights(context),
                          child: Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 12,
                              vertical: 8,
                            ),
                            decoration: BoxDecoration(
                              color: Colors.white.withValues(alpha: 0.12),
                              borderRadius: BorderRadius.circular(10),
                              border: Border.all(
                                color: Colors.white.withValues(alpha: 0.2),
                              ),
                            ),
                            child: Row(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                const Icon(
                                  Icons.people_outline,
                                  color: Colors.white,
                                  size: 15,
                                ),
                                const SizedBox(width: 6),
                                Text(
                                  ref
                                      .read(localizationProvider)
                                      .t('audienceInsightsTitle'),
                                  style: const TextStyle(
                                    color: Colors.white,
                                    fontSize: 11,
                                    fontWeight: FontWeight.w600,
                                  ),
                                ),
                                const Spacer(),
                                const Icon(
                                  Icons.chevron_right,
                                  color: Colors.white54,
                                  size: 15,
                                ),
                              ],
                            ),
                          ),
                        ),
                      ),
                      // Commerce şeridi (açık artırma / direkt satış) — Canlı Sohbet kategorisinde gizle
                      if (widget.streamToken.category != 'chat')
                        CommercePanelWrapper(
                          streamId: widget.streamToken.streamId,
                          isHost: true,
                          onBidAdded: _onBidAdded,
                          onAuctionReset: _onAuctionReset,
                          onPurchaseAdded: _onPurchaseAdded,
                          captureProofImage: _captureProofImageHelper,
                        ),
                      const SizedBox(height: 4),
                    ],
                  ),
                ),
              ),

            // ── Co-Host PiP kutusu — sürüklenebilir ─────────────────────────
            if (live && vm.coHostTrack != null)
              Positioned(
                top: _pipTop ?? (topPad + 70),
                left:
                    _pipLeft ?? (MediaQuery.of(context).size.width - 110 - 16),
                child: GestureDetector(
                  onPanUpdate: (d) {
                    final s = MediaQuery.of(context).size;
                    setState(() {
                      _pipTop = ((_pipTop ?? (topPad + 70)) + d.delta.dy).clamp(
                        0.0,
                        s.height - 160,
                      );
                      _pipLeft =
                          ((_pipLeft ?? (s.width - 110 - 16)) + d.delta.dx)
                              .clamp(0.0, s.width - 110);
                    });
                  },
                  child: ClipRRect(
                    borderRadius: BorderRadius.circular(12),
                    child: Container(
                      width: 110,
                      height: 160,
                      decoration: BoxDecoration(
                        border: Border.all(color: Colors.white, width: 2),
                        borderRadius: BorderRadius.circular(12),
                      ),
                      child: Stack(
                        children: [
                          VideoTrackRenderer(
                            vm.coHostTrack!,
                            fit: VideoViewFit.contain,
                          ),
                          Positioned(
                            bottom: 0,
                            left: 0,
                            right: 0,
                            child: GestureDetector(
                              onTap: () async {
                                final target = _coHostUsername;
                                if (target == null) return;
                                try {
                                  await ref.read(streamServiceProvider).removeCoHost(
                                    widget.streamToken.streamId,
                                    target,
                                  );
                                  setState(() => _coHostUsername = null);
                                } catch (e, st) {
                                  _log.captureException(
                                    e,
                                    stackTrace: st,
                                    tag: 'HostStream.removeCoHost.topBar',
                                  );
                                  if (mounted) handleError(e, ref.read(localizationProvider));
                                }
                              },
                              child: Container(
                                color: const Color(0xDDEF4444),
                                padding: const EdgeInsets.symmetric(
                                  vertical: 5,
                                ),
                                alignment: Alignment.center,
                                child: Text(
                                  loc.t('hostRemoveFromStageBtn'),
                                  style: const TextStyle(
                                    color: Colors.white,
                                    fontSize: 10,
                                    fontWeight: FontWeight.w700,
                                  ),
                                ),
                              ),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
              ),

            // ── Aktivite Paneli (Teklif + DS) + Geri Sayım Butonu ────────────
            // live=false iken Builder ağaca girmez → ref.watch(commerceActivityProvider)
            // kaydı olmaz → loadHistory bitişinden gelen erken rebuild engellenir.
            if (live && widget.streamToken.category != 'chat')
              Builder(
                builder: (context) {
                  final activityGroups = ref.watch(
                    commerceActivityProvider(widget.streamToken.streamId),
                  );
                  final totalEvents = activityGroups.fold<int>(
                    0,
                    (s, g) => s + g.events.length,
                  );
                  return Positioned(
                    top: _activityPanelTop!,
                    right: 0,
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      crossAxisAlignment: CrossAxisAlignment.end,
                      children: [
                        // Aktivite paneli — yalnızca event varsa göster
                        if (totalEvents > 0)
                          Row(
                            mainAxisSize: MainAxisSize.min,
                            crossAxisAlignment: CrossAxisAlignment.center,
                            children: [
                              GestureDetector(
                                behavior: HitTestBehavior.opaque,
                                onPanUpdate: (d) {
                                  setState(() {
                                    _activityPanelTop =
                                        (_activityPanelTop! + d.delta.dy).clamp(
                                          topPad + 50.0,
                                          screenH - botPad - 260.0,
                                        );
                                  });
                                },
                                child: CommerceActivityToggle(
                                  isOpen: _activityVisible,
                                  count: totalEvents,
                                  onToggle: () => setState(
                                    () => _activityVisible = !_activityVisible,
                                  ),
                                ),
                              ),
                              AnimatedOpacity(
                                duration: const Duration(milliseconds: 200),
                                opacity: _activityVisible ? 1.0 : 0.0,
                                child: SizedBox(
                                  width: _activityVisible ? 148 : 0,
                                  height: kCommerceActivityH,
                                  child: CommerceActivityOverlay(
                                    groups: activityGroups,
                                    scrollController: _activityScrollCtrl,
                                    onUsernameTap: _showModSheet,
                                  ),
                                ),
                              ),
                            ],
                          ),
                        // Geri sayım butonu — her zaman görünür (event bağımsız).
                        // Expanded modda panel içeriğiyle (148px) aynı genişlikte.
                        // Toggle gibi sürüklenebilir; _activityPanelTop günceller.
                        GestureDetector(
                          behavior: HitTestBehavior.opaque,
                          onPanUpdate: (d) {
                            setState(() {
                              _activityPanelTop =
                                  (_activityPanelTop! + d.delta.dy).clamp(
                                    topPad + 50.0,
                                    screenH - botPad - 260.0,
                                  );
                            });
                          },
                          child: SizedBox(
                            width: totalEvents > 0 && _activityVisible ? 148 : null,
                            child: CountdownButton(
                              streamId: widget.streamToken.streamId,
                              isExpanded: totalEvents > 0 && _activityVisible,
                              onSendStart: () =>
                                  _chatKey.currentState?.sendCountdownStart(),
                              onSendCancel: () =>
                                  _chatKey.currentState?.sendCountdownCancel(),
                            ),
                          ),
                        ),
                      ],
                    ),
                  );
                },
              ),

            // ── Pinch-to-zoom overlay — Listener kullanır, gesture arena'ya
            //    katılmaz; tek parmak tıklamalar alt widget'lara geçer. ────────
            Positioned.fill(
              child: _PinchZoomListener(
                getCurrentZoom: () => _currentZoom,
                maxZoom: _maxZoom,
                onZoomChanged: (z) => setState(() => _currentZoom = z),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

// ── İzleyiciler BottomSheet ────────────────────────────────────────────────

class _ViewersBottomSheet extends ConsumerWidget {
  final List<Map<String, dynamic>> viewers;
  final String noViewersText;
  final String noViewersTip;

  const _ViewersBottomSheet({
    required this.viewers,
    required this.noViewersText,
    required this.noViewersTip,
  });

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final textPrimary = AppColors.textPrimary(context);
    final textSecondary = AppColors.textSecondary(context);
    final mutedBg = AppColors.border(context);
    final loc = ref.read(localizationProvider);

    return Padding(
      padding: const EdgeInsetsDirectional.fromSTEB(0, 0, 0, 24),
      child: viewers.isEmpty
          ? Padding(
              padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 24),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(Icons.visibility_off_outlined,
                      size: 48, color: textSecondary),
                  const SizedBox(height: 12),
                  Text(
                    noViewersText,
                    style: TextStyle(
                      color: textPrimary,
                      fontWeight: FontWeight.w600,
                      fontSize: 15,
                    ),
                  ),
                  const SizedBox(height: 6),
                  Text(
                    noViewersTip,
                    style: TextStyle(color: textSecondary, fontSize: 13),
                    textAlign: TextAlign.center,
                  ),
                ],
              ),
            )
          : ConstrainedBox(
              constraints: const BoxConstraints(maxHeight: 320),
              child: ListView.separated(
                shrinkWrap: true,
                padding: const EdgeInsets.symmetric(horizontal: 16),
                itemCount: viewers.length,
                separatorBuilder: (ctx, idx) =>
                    Divider(height: 1, color: AppColors.divider(context)),
                itemBuilder: (_, i) {
                  final viewer = viewers[i];
                  final uname = viewer['username'] as String? ?? '';
                  final fullName = viewer['full_name'] as String?;
                  final thumbUrl =
                      viewer['profile_image_thumb_url'] as String?;
                  final userId = viewer['user_id'] as int?;
                  final isMuted = viewer['is_muted'] as bool? ?? false;
                  return InkWell(
                    onTap: userId != null
                        ? () {
                            final nav = Navigator.of(context);
                            nav.pop();
                            nav.push(MaterialPageRoute(
                              builder: (_) => PublicProfileScreen(
                                  username: uname, userId: userId),
                            ));
                          }
                        : null,
                    child: Padding(
                      padding: const EdgeInsets.symmetric(vertical: 10),
                      child: Row(
                        children: [
                          _LiveViewerAvatar(username: uname, thumbUrl: thumbUrl),
                          const SizedBox(width: 12),
                          Expanded(
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(
                                  '@$uname',
                                  style: TextStyle(
                                    color: textPrimary,
                                    fontSize: 14,
                                    fontWeight: FontWeight.w600,
                                  ),
                                ),
                                if (fullName != null && fullName.isNotEmpty)
                                  Text(
                                    fullName,
                                    style: TextStyle(
                                      color: textSecondary,
                                      fontSize: 12,
                                    ),
                                  ),
                              ],
                            ),
                          ),
                          if (isMuted)
                            Container(
                              padding: const EdgeInsets.symmetric(
                                  horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: mutedBg,
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: Text(
                                loc.t('streamViewerMuted'),
                                style: TextStyle(
                                  color: textSecondary,
                                  fontSize: 11,
                                  fontWeight: FontWeight.w500,
                                ),
                              ),
                            ),
                        ],
                      ),
                    ),
                  );
                },
              ),
            ),
    );
  }
}

class _LiveViewerAvatar extends ConsumerWidget {
  final String username;
  final String? thumbUrl;

  const _LiveViewerAvatar({required this.username, this.thumbUrl});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final resolved =
        thumbUrl != null ? ref.read(apiClientProvider).imgUrl(thumbUrl!) : null;
    final initial = username.isNotEmpty ? username[0].toUpperCase() : '?';
    final avatarBg = AppColors.isDark(context)
        ? const Color(0xFF262626)
        : kPrimaryLight.withValues(alpha: 0.18);
    return CircleAvatar(
      radius: 22,
      backgroundColor: avatarBg,
      child: resolved != null
          ? ClipOval(
              child: CachedNetworkImage(
                imageUrl: resolved,
                width: 44,
                height: 44,
                fit: BoxFit.cover,
                cacheManager: TeqlifCacheManager(),
                cacheKey: TeqlifCacheManager.avatarCacheKey(username, resolved),
                errorWidget: (ctx, url, err) => Text(initial,
                    style: TextStyle(
                        color: kPrimary,
                        fontSize: 16,
                        fontWeight: FontWeight.w700)),
              ),
            )
          : Text(initial,
              style: TextStyle(
                  color: kPrimary, fontSize: 16, fontWeight: FontWeight.w700)),
    );
  }
}

// ── Pinch-to-zoom overlay ─────────────────────────────────────────────────
//
// GestureDetector yerine Listener kullanılır; bu sayede ScaleGestureRecognizer
// gesture arena'ya girmez ve tek parmak tıklamalar alt widget'lara geçer.
// İki parmak algılandığında parmaklar arası mesafe değişimi ile zoom hesaplanır.
class _PinchZoomListener extends ConsumerStatefulWidget {
  final double Function() getCurrentZoom;
  final double maxZoom;
  final void Function(double zoom) onZoomChanged;

  const _PinchZoomListener({
    required this.getCurrentZoom,
    required this.maxZoom,
    required this.onZoomChanged,
  });

  @override
  ConsumerState<_PinchZoomListener> createState() => _PinchZoomListenerState();
}

class _PinchZoomListenerState extends ConsumerState<_PinchZoomListener> {
  final Map<int, Offset> _pointers = {};
  // _startDistance, onDown'da DEĞİL ilk onMove'da set edilir.
  // Böylece parmakların "oturma" hareketi zoom'u etkilemez.
  double _startDistance = 0;
  double _startZoom = 1.0;
  bool _gestureActive = false; // iki parmak var mı?

  double _dist(Offset a, Offset b) => (a - b).distance;

  void _onDown(PointerDownEvent e) {
    _pointers[e.pointer] = e.position;
    if (_pointers.length == 2) {
      // Başlangıç zoom'unu kaydet; mesafeyi ilk harekette alacağız.
      _startZoom = widget.getCurrentZoom();
      _startDistance = 0; // lazy — ilk onMove'da set edilecek
      _gestureActive = true;
    } else if (_pointers.length > 2) {
      // Üçüncü parmak gelirse gesture'ı sıfırla (karışıklık önlenir).
      _gestureActive = false;
      _startDistance = 0;
    }
  }

  void _onMove(PointerMoveEvent e) {
    _pointers[e.pointer] = e.position;
    if (!_gestureActive || _pointers.length != 2) return;

    final pts = _pointers.values.toList();
    final dist = _dist(pts[0], pts[1]);

    if (_startDistance == 0) {
      // İlk onMove: parmaklar oturdu, referans mesafeyi buradan al.
      _startDistance = dist;
      return;
    }

    final scale = dist / _startDistance;
    final zoom = (_startZoom * scale).clamp(1.0, widget.maxZoom);
    widget.onZoomChanged(zoom);
  }

  void _onUp(PointerUpEvent e) {
    _pointers.remove(e.pointer);
    _gestureActive = false;
    _startDistance = 0;
  }

  void _onCancel(PointerCancelEvent e) {
    _pointers.remove(e.pointer);
    _gestureActive = false;
    _startDistance = 0;
  }

  @override
  Widget build(BuildContext context) {
    return Listener(
      behavior: HitTestBehavior.translucent,
      onPointerDown: _onDown,
      onPointerMove: _onMove,
      onPointerUp: _onUp,
      onPointerCancel: _onCancel,
    );
  }
}

// ── Yardımcı widget'lar ─────────────────────────────────────────────────────
// CommerceActivityOverlay + CommerceActivityToggle:
//   ui_library/components/live/commerce_activity_overlay.dart
//   ui_library/components/live/commerce_activity_toggle.dart

// ── Moderasyon BottomSheet ──────────────────────────────────────────────────

class _ModerationSheet extends ConsumerStatefulWidget {
  final int streamId;
  final String username;
  final bool isMuted;
  final bool isMod;
  final VoidCallback onMuted;
  final VoidCallback onUnmuted;
  final VoidCallback onPromoted;
  final VoidCallback onDemoted;
  final VoidCallback? onInviteCoHost;
  final VoidCallback? onRemoveCoHost;

  /// Şu an sahnede olan kullanıcının adı (null = kimse yok)
  final String? currentCoHostUsername;

  const _ModerationSheet({
    required this.streamId,
    required this.username,
    required this.isMuted,
    required this.isMod,
    required this.onMuted,
    required this.onUnmuted,
    required this.onPromoted,
    required this.onDemoted,
    this.onInviteCoHost,
    this.onRemoveCoHost,
    this.currentCoHostUsername,
  });

  @override
  ConsumerState<_ModerationSheet> createState() => _ModerationSheetState();
}

class _ModerationSheetState extends ConsumerState<_ModerationSheet> {
  bool _loading = false;
  String? _msg;
  bool _isError = false;
  late bool _isMuted;

  @override
  void initState() {
    super.initState();
    _isMuted = widget.isMuted;
  }

  Future<void> _act(
    Future<void> Function() fn, {
    required String successMsg,
    VoidCallback? onSuccess,
  }) async {
    setState(() {
      _loading = true;
      _msg = null;
    });
    try {
      await fn();
      onSuccess?.call();
      if (mounted) {
        setState(() {
          _loading = false;
          _msg = successMsg;
          _isError = false;
        });
      }
      await Future.delayed(const Duration(milliseconds: 900));
      if (mounted) Navigator.pop(context);
    } catch (e) {
      final msg = e is AppException ? e.message : 'İşlem gerçekleştirilemedi.';
      if (mounted) {
        setState(() {
          _loading = false;
          _msg = msg;
          _isError = true;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return Container(
      decoration: const BoxDecoration(
        color: Color(0xFF1E293B),
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      padding: const EdgeInsetsDirectional.fromSTEB(20, 12, 20, 32),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          // Handle
          Center(
            child: Container(
              width: 36,
              height: 4,
              decoration: BoxDecoration(
                color: Colors.white24,
                borderRadius: BorderRadius.circular(2),
              ),
            ),
          ),
          const SizedBox(height: 16),
          // Başlık
          Row(
            children: [
              Text(
                ref.read(localizationProvider).t('hostModeration'),
                style: TextStyle(
                  color: Colors.white,
                  fontSize: 15,
                  fontWeight: FontWeight.w700,
                ),
              ),
              const Spacer(),
              Text(
                '@${widget.username}',
                style: const TextStyle(
                  color: Color(0xFF06B6D4),
                  fontSize: 13,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ],
          ),
          const SizedBox(height: 16),
          const Divider(color: Colors.white12, height: 1),
          const SizedBox(height: 14),

          // Sustur / Susturmayı Kaldır
          if (!_isMuted)
            _ModBtn(
              icon: '🔇',
              label: ref.read(localizationProvider).t('hostMute'),
              color: const Color(0xFFD97706),
              loading: _loading,
              onTap: () => _act(
                () => ref.read(moderationServiceProvider).mute(widget.streamId, widget.username),
                successMsg: ref.read(localizationProvider).t(
                  'hostMuteSuccess',
                  {'username': widget.username},
                ),
                onSuccess: () {
                  widget.onMuted();
                  setState(() => _isMuted = true);
                },
              ),
            )
          else
            _ModBtn(
              icon: '🔊',
              label: ref.read(localizationProvider).t('hostUnmute'),
              color: const Color(0xFF16A34A),
              loading: _loading,
              onTap: () => _act(
                () =>
                    ref.read(moderationServiceProvider).unmute(widget.streamId, widget.username),
                successMsg: ref
                    .read(localizationProvider)
                    .t('hostUnmuteSuccess'),
                onSuccess: () {
                  widget.onUnmuted();
                  setState(() => _isMuted = false);
                },
              ),
            ),
          const SizedBox(height: 10),

          // Moderatör Yap / Moderatörlüğü Kaldır — XOR gösterim
          if (!widget.isMod)
            _ModBtn(
              icon: '⭐',
              label: ref.read(localizationProvider).t('hostMakeModerator'),
              color: const Color(0xFFF59E0B),
              loading: _loading,
              onTap: () => _act(
                () => ref.read(moderationServiceProvider).promoteUser(
                  widget.streamId,
                  widget.username,
                ),
                successMsg: ref.read(localizationProvider).t(
                  'hostPromoteSuccess',
                  {'username': widget.username},
                ),
                onSuccess: () {
                  widget.onPromoted();
                  ScaffoldMessenger.of(context).showSnackBar(
                    SnackBar(
                      content: Text(
                        ref
                            .read(localizationProvider)
                            .t('hostMadeModeratorMsg'),
                      ),
                      backgroundColor: const Color(0xFF16A34A),
                      behavior: SnackBarBehavior.floating,
                      duration: const Duration(seconds: 3),
                    ),
                  );
                },
              ),
            )
          else
            _ModBtn(
              icon: '✖',
              label: ref.read(localizationProvider).t('hostRemoveModerator'),
              color: const Color(0xFF475569),
              loading: _loading,
              onTap: () => _act(
                () => ref.read(moderationServiceProvider).demoteUser(
                  widget.streamId,
                  widget.username,
                ),
                successMsg: ref.read(localizationProvider).t(
                  'hostDemoteSuccess',
                  {'username': widget.username},
                ),
                onSuccess: () {
                  widget.onDemoted();
                  ScaffoldMessenger.of(context).showSnackBar(
                    SnackBar(
                      content: Text(
                        ref.read(localizationProvider).t('hostModRemoved', {
                          'username': widget.username,
                        }),
                      ),
                      backgroundColor: const Color(0xFF475569),
                      behavior: SnackBarBehavior.floating,
                      duration: const Duration(seconds: 3),
                    ),
                  );
                },
              ),
            ),
          const SizedBox(height: 10),

          // Sahneye Davet Et / Sahneden Al
          if (widget.currentCoHostUsername == null &&
              widget.onInviteCoHost != null) ...[
            _ModBtn(
              icon: '🎬',
              label: ref.read(localizationProvider).t('hostInviteToStage'),
              color: const Color(0xFF6366F1),
              loading: _loading,
              onTap: () {
                Navigator.pop(context);
                widget.onInviteCoHost!();
              },
            ),
            const SizedBox(height: 10),
          ] else if (widget.currentCoHostUsername == widget.username &&
              widget.onRemoveCoHost != null) ...[
            _ModBtn(
              icon: '📵',
              label: ref.read(localizationProvider).t('hostRemoveFromStage'),
              color: const Color(0xFFEF4444),
              loading: _loading,
              onTap: () {
                Navigator.pop(context);
                widget.onRemoveCoHost!();
              },
            ),
            const SizedBox(height: 10),
          ],

          // Yayından At
          _ModBtn(
            icon: '🚫',
            label: ref.read(localizationProvider).t('hostKickFromStream'),
            color: const Color(0xFFEF4444),
            loading: _loading,
            onTap: () => _act(
              () => ref.read(moderationServiceProvider).kick(widget.streamId, widget.username),
              successMsg: ref.read(localizationProvider).t('hostKickSuccess', {
                'username': widget.username,
              }),
            ),
          ),
          const SizedBox(height: 10),

          // İptal
          SizedBox(
            width: double.infinity,
            child: TextButton(
              onPressed: _loading ? null : () => Navigator.pop(context),
              style: TextButton.styleFrom(
                padding: const EdgeInsets.symmetric(vertical: 12),
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(10),
                  side: const BorderSide(color: Colors.white12),
                ),
              ),
              child: Text(
                ref.read(localizationProvider).t('btnCancel'),
                style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 14),
              ),
            ),
          ),

          // Mesaj
          if (_msg != null)
            Padding(
              padding: const EdgeInsets.only(top: 10),
              child: Center(
                child: Text(
                  _msg!,
                  style: TextStyle(
                    color: _isError
                        ? const Color(0xFFF87171)
                        : const Color(0xFF4ADE80),
                    fontSize: 13,
                  ),
                ),
              ),
            ),
        ],
      ),
    );
  }
}

class _ModBtn extends ConsumerWidget {
  final String icon;
  final String label;
  final Color color;
  final bool loading;
  final VoidCallback onTap;

  const _ModBtn({
    required this.icon,
    required this.label,
    required this.color,
    required this.loading,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return SizedBox(
      width: double.infinity,
      child: ElevatedButton(
        onPressed: loading ? null : onTap,
        style: ElevatedButton.styleFrom(
          backgroundColor: color,
          disabledBackgroundColor: color.withValues(alpha: 0.4),
          padding: const EdgeInsets.symmetric(vertical: 13),
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(10),
          ),
          elevation: 0,
        ),
        child: Text(
          '$icon  $label',
          style: const TextStyle(
            color: Colors.white,
            fontSize: 14,
            fontWeight: FontWeight.w600,
          ),
        ),
      ),
    );
  }
}

// ── Pin giriş sheet'i — kendi state'inde ctrl tutar, parent rebuild'dan etkilenmez ──
class _PinInputSheet extends ConsumerStatefulWidget {
  final void Function(String content) onPin;

  const _PinInputSheet({required this.onPin});

  @override
  ConsumerState<_PinInputSheet> createState() => _PinInputSheetState();
}

class _PinInputSheetState extends ConsumerState<_PinInputSheet> {
  final _ctrl = TextEditingController();

  bool get _canSubmit => _ctrl.text.trim().isNotEmpty;

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final loc = ref.watch(localizationProvider);
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        TeqTextField(
          controller: _ctrl,
          hintText: loc.t('hostShowToAllViewersHint'),
          maxLines: 3,
          minLines: 2,
          maxLength: 120,
          textCapitalization: TextCapitalization.sentences,
          onChanged: (_) => setState(() {}),
        ),
        const SizedBox(height: TeqSpacing.m),
        Row(
          children: [
            Expanded(
              child: TeqButton.outline(
                text: loc.t('btnCancel'),
                onPressed: () => Navigator.of(context).pop(),
              ),
            ),
            const SizedBox(width: TeqSpacing.xs),
            Expanded(
              child: TeqButton(
                text: loc.t('btnPin'),
                icon: Icons.push_pin_rounded,
                isDisabled: !_canSubmit,
                onPressed: _canSubmit
                    ? () => widget.onPin(_ctrl.text.trim())
                    : null,
              ),
            ),
          ],
        ),
      ],
    );
  }
}

// ── Balina Radarı HUD ─────────────────────────────────────────────────────────
class _WhaleHud extends ConsumerStatefulWidget {
  final String username;
  final String tier;

  const _WhaleHud({required this.username, required this.tier});

  @override
  ConsumerState<_WhaleHud> createState() => _WhaleHudState();
}

class _WhaleHudState extends ConsumerState<_WhaleHud>
    with SingleTickerProviderStateMixin {
  late AnimationController _ctrl;
  late Animation<double> _opacity;
  late Animation<Offset> _slide;

  @override
  void initState() {
    super.initState();
    _ctrl = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 400),
    );
    _opacity = CurvedAnimation(parent: _ctrl, curve: Curves.easeOut);
    _slide = Tween<Offset>(
      begin: const Offset(0, -0.3),
      end: Offset.zero,
    ).animate(CurvedAnimation(parent: _ctrl, curve: Curves.easeOut));

    _ctrl.forward();

    // 3.3s sonra fade-out başlat
    Future.delayed(const Duration(milliseconds: 3300), () {
      if (mounted) _ctrl.reverse();
    });
  }

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Positioned(
      top: MediaQuery.of(context).padding.top + 12,
      left: 16,
      right: 16,
      child: SlideTransition(
        position: _slide,
        child: FadeTransition(
          opacity: _opacity,
          child: Material(
            color: Colors.transparent,
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
              decoration: BoxDecoration(
                gradient: const LinearGradient(
                  colors: [
                    Color(0xFFB8860B),
                    Color(0xFFFFD700),
                    Color(0xFFB8860B),
                  ],
                  begin: AlignmentDirectional.centerStart,
                  end: AlignmentDirectional.centerEnd,
                ),
                borderRadius: BorderRadius.circular(14),
                boxShadow: [
                  BoxShadow(
                    color: const Color(0xFFFFD700).withValues(alpha: 0.5),
                    blurRadius: 16,
                    spreadRadius: 2,
                  ),
                ],
              ),
              child: Row(
                children: [
                  const Text('🐳', style: TextStyle(fontSize: 28)),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Text(
                          ref.read(localizationProvider).t('whaleInRoom', {
                            'tier': widget.tier,
                          }),
                          style: const TextStyle(
                            color: Color(0xFF3B2A00),
                            fontSize: 11,
                            fontWeight: FontWeight.w600,
                            letterSpacing: 0.5,
                          ),
                        ),
                        const SizedBox(height: 2),
                        Text(
                          '@${widget.username}',
                          style: const TextStyle(
                            color: Color(0xFF1A1200),
                            fontSize: 15,
                            fontWeight: FontWeight.w800,
                          ),
                        ),
                        const SizedBox(height: 2),
                        Text(
                          ref
                              .read(localizationProvider)
                              .t('whaleShowBestItems'),
                          style: const TextStyle(
                            color: Color(0xFF3B2A00),
                            fontSize: 11,
                          ),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _InsightTile extends StatelessWidget {
  final String icon;
  final String label;
  final String value;
  final Color color;
  const _InsightTile({
    required this.icon,
    required this.label,
    required this.value,
    required this.color,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.12),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: color.withValues(alpha: 0.3)),
      ),
      child: Row(
        children: [
          Text(icon, style: const TextStyle(fontSize: 18)),
          const SizedBox(width: 10),
          Text(
            label,
            style: const TextStyle(color: Colors.white70, fontSize: 13),
          ),
          const Spacer(),
          Text(
            value,
            style: TextStyle(
              color: color,
              fontSize: 15,
              fontWeight: FontWeight.w700,
            ),
          ),
        ],
      ),
    );
  }
}
