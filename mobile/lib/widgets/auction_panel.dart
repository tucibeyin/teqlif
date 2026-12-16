// ignore_for_file: use_build_context_synchronously
import 'dart:async';
import 'dart:convert';
import 'package:cached_network_image/cached_network_image.dart';
import '../services/image_cache_manager.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../services/localization_service.dart';
import 'live/live_press_btn.dart';
import 'package:http/http.dart' as http;
import 'package:teqlif/core/network/api_client.dart';
import '../config/theme.dart';
import '../core/app_exception.dart';
import '../core/error_mapper.dart';
import '../core/logger_service.dart';
import '../models/auction.dart';
import '../providers/auction_provider.dart';
import '../services/auction_service.dart';
import '../services/storage_service.dart';
import '../utils/number_formatter.dart';
import '../ui_library/components/overlays/teq_snackbar.dart';
import 'proof_capture_sheet.dart';
import 'shimmer_loading.dart';
import 'smart_bid_picker.dart';
import 'swipe_to_bid_button.dart';
import '../utils/bid_calculator.dart';
import 'swipe_paginated_list.dart';
import '../screens/account_info_screen.dart';

class AuctionPanel extends ConsumerStatefulWidget {
  final int streamId;
  final bool isHost;
  final void Function(String bidder, double amount, String? itemName)?
  onBidAdded;
  final VoidCallback? onAuctionReset;

  /// false ise viewer teklif butonları devre dışı kalır (mute durumu)
  final bool enabled;

  /// true ise Co-Host modunda çalışır: host kontrol UI'ı gösterilir,
  /// viewer teklif butonları gizlenir. Kamera/mikrofon/yayın bitirme yetkisi yoktur.
  final bool isCoHost;

  /// Moderatör/co-host ilanları bu user'dan yükler (null → kendi ilanları = gerçek host)
  final int? hostUserId;

  /// Mevcut kullanıcının adı — kazanma tespiti için
  final String? myUsername;

  /// İhaleyi kazandığında tetiklenir (konfeti/titreşim için)
  final VoidCallback? onWin;

  /// Kanıt görselini yakalayıp yüklemek için fonksiyon
  final Future<String?> Function()? captureProofImage;

  const AuctionPanel({
    super.key,
    required this.streamId,
    required this.isHost,
    this.onBidAdded,
    this.onAuctionReset,
    this.enabled = true,
    this.isCoHost = false,
    this.hostUserId,
    this.myUsername,
    this.onWin,
    this.captureProofImage,
  });

  @override
  ConsumerState<AuctionPanel> createState() => _AuctionPanelState();
}

class _AuctionPanelState extends ConsumerState<AuctionPanel> {
  // isHost veya isCoHost ise host kontrol UI'ı gösterilir
  bool get _isHostLike => widget.isHost || widget.isCoHost;

  String? _msg;
  bool _msgError = false;
  // BIN onay dialog'unun context'i — host kararına göre otomatik kapatmak için
  BuildContext? _binDialogCtx;
  // Bu viewer BIN talebini başlattıysa true — async username'e gerek kalmaz
  bool _iAmBinBuyer = false;
  // Hızlı açık artırma sayacı — her yayın oturumunda Ürün 1, 2, 3... üretir
  int _quickAuctionCount = 0;
  bool _quickAuctionLoading = false;

  @override
  void dispose() {
    if (_binDialogCtx != null && _binDialogCtx!.mounted) {
      Navigator.of(_binDialogCtx!).pop();
      _binDialogCtx = null;
    }
    super.dispose();
  }

  String _cleanErr(Object e) {
    final s = e.toString();
    if (s.startsWith('Exception: ')) return s.substring('Exception: '.length);
    return s;
  }

  void _setMsg(String msg, {bool error = false}) {
    if (!mounted || !context.mounted) return;
    setState(() {
      _msg = msg;
      _msgError = error;
    });
    Future.delayed(const Duration(seconds: 3), () {
      if (mounted) setState(() => _msg = null);
    });
  }

  Future<void> _startQuickAuction() async {
    if (_quickAuctionLoading) return;
    setState(() => _quickAuctionLoading = true);
    _quickAuctionCount++;
    final loc = ref.watch(localizationProvider);
    try {
      final newState = await ref.read(auctionServiceProvider).startAuction(
        widget.streamId,
        itemName: loc.t("quickAuctionItem", {"count": _quickAuctionCount.toString()}),
        startPrice: 1.0,
      );
      ref.read(auctionProvider(widget.streamId).notifier).applyState(newState);
      _setMsg(loc.t("quickAuctionStarted"));
    } catch (e) {
      _quickAuctionCount--;
      _setMsg(_cleanErr(e), error: true);
    } finally {
      if (mounted) setState(() => _quickAuctionLoading = false);
    }
  }

  Future<void> _showStartDialog() async {
    final result = await showDialog<Map<String, dynamic>>(
      context: context,
      builder: (ctx) => _StartAuctionDialog(hostUserId: widget.hostUserId),
    );

    if (result == null) return;
    try {
      final newState = await ref.read(auctionServiceProvider).startAuction(
        widget.streamId,
        itemName: result['item'] as String?,
        startPrice: (result['price'] as num?)?.toDouble(),
        listingId: result['listing_id'] as int?,
        buyItNowPrice: (result['bin_price'] as num?)?.toDouble(),
      );
      ref.read(auctionProvider(widget.streamId).notifier).applyState(newState);
    } catch (e) {
      _setMsg(_cleanErr(e), error: true);
    }
  }

  Future<void> _pauseAuction() async {
    try {
      final newState = await ref.read(auctionServiceProvider).pauseAuction(widget.streamId);
      ref.read(auctionProvider(widget.streamId).notifier).applyState(newState);
    } catch (e) {
      _setMsg(_cleanErr(e), error: true);
    }
  }

  Future<void> _resumeAuction() async {
    try {
      final newState = await ref.read(auctionServiceProvider).resumeAuction(widget.streamId);
      ref.read(auctionProvider(widget.streamId).notifier).applyState(newState);
    } catch (e) {
      _setMsg(_cleanErr(e), error: true);
    }
  }

  Future<void> _acceptBid() async {
    final loc = ref.watch(localizationProvider);
    final state = ref.read(auctionProvider(widget.streamId));
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: const Color(0xFF1E293B),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
        title: Text(
          '✅ ${loc.t("auctionAcceptBidTitle")}',
          style: const TextStyle(color: Colors.white, fontSize: 16),
        ),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            // Özet kartı
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(14),
              decoration: BoxDecoration(
                color: const Color(0xFF0F172A),
                borderRadius: BorderRadius.circular(12),
              ),
              child: Column(
                children: [
                  _acceptRow(loc.t("auctionItem"), state.itemName ?? '—'),
                  const SizedBox(height: 10),
                  _acceptRow(
                    loc.t("auctionWinnerPrice"),
                    '₺${_fmt(state.currentBid)}',
                    valueColor: const Color(0xFF4ADE80),
                    valueBold: true,
                  ),
                  const SizedBox(height: 10),
                  _acceptRow(loc.t("auctionBidder"), '@${state.currentBidder ?? '—'}'),
                ],
              ),
            ),
            const SizedBox(height: 14),
            Text(
              loc.t("auctionAcceptConfirm"),
              style: const TextStyle(
                color: Color(0xFF94A3B8),
                fontSize: 12,
                height: 1.5,
              ),
              textAlign: TextAlign.center,
            ),
          ],
        ),
        actionsPadding: const EdgeInsetsDirectional.fromSTEB(16, 0, 16, 16),
        actions: [
          Row(
            children: [
              Expanded(
                child: OutlinedButton(
                  onPressed: () => Navigator.pop(ctx, false),
                  style: OutlinedButton.styleFrom(
                    side: const BorderSide(color: Color(0xFF334155)),
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(10),
                    ),
                    padding: const EdgeInsets.symmetric(vertical: 12),
                  ),
                  child: Text(
                    loc.t("auctionCancelBtn"),
                    style: const TextStyle(color: Color(0xFF94A3B8)),
                  ),
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: ElevatedButton(
                  style: ElevatedButton.styleFrom(
                    backgroundColor: const Color(0xFF059669),
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(10),
                    ),
                    padding: const EdgeInsets.symmetric(vertical: 12),
                  ),
                  onPressed: () => Navigator.pop(ctx, true),
                  child: Text(
                    loc.t("auctionContinueBtn"),
                    style: const TextStyle(
                      color: Colors.white,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
              ),
            ],
          ),
        ],
      ),
    );
    if (ok != true) return;

    String? proofUrl;
    if (widget.captureProofImage != null) {
      proofUrl = await showProofCaptureSheet(
        context,
        captureProofImage: widget.captureProofImage!,
        loc: loc,
      );
      if (proofUrl == null) return;
      if (proofUrl.isEmpty) proofUrl = null;
    }

    try {
      final newState = await ref.read(auctionServiceProvider).acceptBid(
        widget.streamId,
        proofImageUrl: proofUrl,
      );
      ref.read(auctionProvider(widget.streamId).notifier).applyState(newState);
      _setMsg(loc.t("auctionAccepted"));
    } catch (e) {
      _setMsg(_cleanErr(e), error: true);
    }
  }

  Future<void> _endAuction() async {
    final loc = ref.watch(localizationProvider);
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: const Color(0xFF1E293B),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
        title: Text(
          loc.t("auctionEndTitle"),
          style: const TextStyle(color: Colors.white),
        ),
        content: Text(
          loc.t("auctionEndDesc"),
          style: const TextStyle(color: Color(0xFF94A3B8)),
        ),
        actionsPadding: const EdgeInsetsDirectional.fromSTEB(16, 0, 16, 16),
        actions: [
          Row(
            children: [
              Expanded(
                child: OutlinedButton(
                  onPressed: () => Navigator.pop(ctx, false),
                  style: OutlinedButton.styleFrom(
                    side: const BorderSide(color: Color(0xFF334155)),
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(10),
                    ),
                    padding: const EdgeInsets.symmetric(vertical: 12),
                  ),
                  child: Text(
                    loc.t("btnCancel"),
                    style: const TextStyle(color: Color(0xFF94A3B8)),
                  ),
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: ElevatedButton(
                  style: ElevatedButton.styleFrom(
                    backgroundColor: const Color(0xFFEF4444),
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(10),
                    ),
                    padding: const EdgeInsets.symmetric(vertical: 12),
                  ),
                  onPressed: () => Navigator.pop(ctx, true),
                  child: Text(
                    loc.t("auctionEndBtn"),
                    style: const TextStyle(
                      color: Colors.white,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
              ),
            ],
          ),
        ],
      ),
    );
    if (ok != true) return;
    try {
      final newState = await ref.read(auctionServiceProvider).endAuction(widget.streamId);
      ref.read(auctionProvider(widget.streamId).notifier).applyState(newState);
    } catch (e) {
      _setMsg(_cleanErr(e), error: true);
    }
  }

  String _fmt(double? v) {
    if (v == null) return '—';
    return TeqNumberFormatter.format(v, fieldKey: 'price');
  }

  // ── Build ──────────────────────────────────────────────────────────────────
  @override
  Widget build(BuildContext context) {
    final loc = ref.watch(localizationProvider);
    final state = ref.watch(auctionProvider(widget.streamId));

    // Callback'leri provider değişimine bağla
    ref.listen<AuctionState>(auctionProvider(widget.streamId), (prev, next) {
      if (prev != null &&
          next.bidCount > prev.bidCount &&
          next.currentBidder != null &&
          next.currentBid != null) {
        widget.onBidAdded?.call(
          next.currentBidder!,
          next.currentBid!,
          next.itemName,
        );
      }
      if (prev != null && next.isIdle && !prev.isIdle) {
        widget.onAuctionReset?.call();
      }
      // Kazanan tespiti: sadece accept_bid ile onaylanan bitişte (winnerAccepted=true)
      if (prev != null &&
          !prev.winnerAccepted &&
          next.winnerAccepted && // end_auction (kesme) ile bitmişse false → konfeti yok
          next.isEnded &&
          !next.isBoughtItNow &&
          next.currentBidder != null &&
          widget.myUsername != null &&
          next.currentBidder == widget.myUsername) {
        widget.onWin?.call();
      }
      // Hemen Al tamamlandığında bildirim göster
      if (prev != null && !prev.isBoughtItNow && next.isBoughtItNow) {
        if (widget.isHost) {
          final buyer = next.buyerUsername ?? next.currentBidder ?? '?';
          final price = _fmt(next.currentBid);
          _setMsg(loc.t("auctionBuyNowCompleted", {"buyer": buyer, "price": price}));
        } else if ((next.buyerUsername != null &&
                next.buyerUsername == widget.myUsername) ||
            _iAmBinBuyer) {
          _setMsg(loc.t("auctionBuyNowCongrats"));
          widget.onWin?.call();
        } else {
          final buyer = next.buyerUsername ?? next.currentBidder ?? '?';
          _setMsg(loc.t("auctionBuyNowSoldOther", {"buyer": buyer}));
        }
        _iAmBinBuyer = false;
      }
      // Host: Hemen Al talebi geldiğinde onay diyaloğu göster
      if (widget.isHost && prev != null && !prev.isPending && next.isPending) {
        _showBuyItNowRequestDialog(next.pendingBuyerUsername ?? '?', next);
      }
      // Viewer: talep reddedildiğinde bilgi mesajı (isPending → active geçişi)
      if (!widget.isHost &&
          prev != null &&
          prev.isPending &&
          !next.isPending &&
          !next.isBoughtItNow) {
        if (_iAmBinBuyer) {
          // BIN talebini başlatan viewer: diyalog kapat + red mesajı
          if (_binDialogCtx != null && _binDialogCtx!.mounted) {
            Navigator.of(_binDialogCtx!).pop();
            _binDialogCtx = null;
          }
          _setMsg(loc.t("auctionBinRejected"), error: true);
        } else {
          _setMsg(loc.t("auctionBinRejectedOther"));
        }
        _iAmBinBuyer = false;
      }
      // Viewer: talep tamamlandığında dialog'u kapat (mesaj yukarıda)
      if (!widget.isHost &&
          prev != null &&
          prev.isPending &&
          next.isBoughtItNow) {
        if (_binDialogCtx != null && _binDialogCtx!.mounted) {
          Navigator.of(_binDialogCtx!).pop();
          _binDialogCtx = null;
        }
      }
    });

    // Pure viewer için artırma yoksa gösterme (co-host paneli her zaman görünür)
    if (!_isHostLike && (state.isIdle || state.isEnded)) {
      return const SizedBox.shrink();
    }

    // Active/paused/pending: geniş kart (12px yan kenar boşluğuyla)
    if (_isHostLike && (state.isActive || state.isPaused || state.isPending)) {
      return Padding(
        padding: const EdgeInsetsDirectional.fromSTEB(12, 0, 12, 8),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            _AuctionHostActiveCard(
              state: state,
              fmt: _fmt,
              onPause: _pauseAuction,
              onResume: _resumeAuction,
              onAcceptBid: _acceptBid,
              onEnd: _endAuction,
              onAcceptBuyItNow: _buyItNowAccept,
              onRejectBuyItNow: _buyItNowReject,
              onShowListing: state.listingId != null
                  ? () => _showListingPopup(context, state.listingId!)
                  : null,
            ),
            if (_msg != null)
              Padding(
                padding: const EdgeInsetsDirectional.only(top: 4, start: 14),
                child: Text(
                  _msg!,
                  style: TextStyle(
                    fontSize: 11,
                    color: _msgError ? const Color(0xFFEF4444) : const Color(0xFF10B981),
                    shadows: const [Shadow(blurRadius: 4, color: Colors.black)],
                  ),
                ),
              ),
          ],
        ),
      );
    }

    // Idle/ended/viewer inline görünüm: DirectSalePanel ile aynı boyutlarda
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Container(
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
          decoration: BoxDecoration(
            color: Colors.black.withValues(alpha: 0.6),
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: Colors.white.withValues(alpha: 0.08)),
          ),
          child: Row(
            children: [
              // Status badge
              _statusBadge(state),
              const SizedBox(width: 8),
              // Ürün + fiyat
              Expanded(
                child: LivePressBtn(
                  onTap: (!_isHostLike && state.listingId != null)
                      ? () => _showListingPopup(context, state.listingId!)
                      : null,
                  child: Row(
                    children: [
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            if (state.itemName != null)
                              Text(
                                state.itemName!,
                                style: const TextStyle(
                                  color: Colors.white,
                                  fontWeight: FontWeight.w700,
                                  fontSize: 12,
                                ),
                                overflow: TextOverflow.ellipsis,
                              ),
                            if (state.currentBid != null ||
                                state.startPrice != null)
                              Text(
                                '₺${_fmt(state.currentBid ?? state.startPrice)}'
                                '${state.currentBidder != null ? ' · @${state.currentBidder}' : ''}',
                                style: const TextStyle(
                                  color: Color(0xFF4ADE80),
                                  fontSize: 11,
                                ),
                              ),
                          ],
                        ),
                      ),
                      // Pure viewer: pinlenmiş ilan varsa ikon göster
                      if (!_isHostLike && state.listingId != null)
                        Padding(
                          padding: const EdgeInsetsDirectional.only(start: 4),
                          child: Container(
                            padding: const EdgeInsets.all(4),
                            decoration: BoxDecoration(
                              color: Colors.amber.withValues(alpha: 0.2),
                              borderRadius: BorderRadius.circular(6),
                              border: Border.all(
                                color: Colors.amber.withValues(alpha: 0.6),
                              ),
                            ),
                            child: const Icon(
                              Icons.open_in_new,
                              color: Colors.amber,
                              size: 12,
                            ),
                          ),
                        ),
                    ],
                  ),
                ),
              ),
              const SizedBox(width: 8),
              // Host / Co-Host inline kontroller
              if (_isHostLike) _hostInlineControls(state),
              // Pure viewer: teklif butonu (co-host teklif vermez, yönetir)
              if (!_isHostLike && state.isActive)
                _viewerBidButton(context, state),
            ],
          ),
        ),
        // Mesaj/hata çıktısı
        if (_msg != null)
          Padding(
            padding: const EdgeInsetsDirectional.only(top: 4, start: 14),
            child: Text(
              _msg!,
              style: TextStyle(
                fontSize: 11,
                color: _msgError ? const Color(0xFFEF4444) : const Color(0xFF10B981),
                shadows: const [Shadow(blurRadius: 4, color: Colors.black)],
              ),
            ),
          ),
      ],
    );
  }

  Future<void> _showListingPopup(BuildContext context, int id) async {
    try {
      final resp = await http.get(Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/listings/$id'));
      if (resp.statusCode != 200 || !mounted) return;
      final listing = jsonDecode(resp.body) as Map<String, dynamic>;
      if (!mounted || !context.mounted) return;
      if (context.mounted) _openListingSheet(context, listing);
    } catch (_) {}
  }

  void _openListingSheet(BuildContext context, Map<String, dynamic> listing) {
    final rawImgs = listing['image_urls'] as List? ?? [];
    final imageUrls = rawImgs
        .map((e) => ref.read(apiClientProvider).imgUrl(e as String))
        .where((u) => u.isNotEmpty)
        .toList();
    if (imageUrls.isEmpty) {
      final single = listing['image_url'] as String?;
      if (single != null) imageUrls.add(ref.read(apiClientProvider).imgUrl(single));
    }

    final price = listing['price'];
    final loc = ref.watch(localizationProvider);
    final priceStr = price != null
        ? '₺ ${TeqNumberFormatter.format(price, fieldKey: 'price')}'
        : loc.t("listingPriceNotSet");
    final seller = (listing['user'] as Map?)?['username'] ?? '';

    showModalBottomSheet(
      context: context,
      backgroundColor: const Color(0xFF1E293B),
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(22)),
      ),
      isScrollControlled: true,
      builder: (ctx) => DraggableScrollableSheet(
        expand: false,
        initialChildSize: 0.55,
        minChildSize: 0.3,
        maxChildSize: 0.85,
        builder: (_, scrollCtrl) {
          final pageCtrl = PageController();
          final pageIdx = [0]; // mutable single-element list
          return StatefulBuilder(
            builder: (_, setSt) {
              return ListView(
                controller: scrollCtrl,
                padding: const EdgeInsetsDirectional.fromSTEB(20, 12, 20, 32),
                children: [
                  // Handle bar
                  Center(
                    child: Container(
                      width: 38,
                      height: 4,
                      decoration: BoxDecoration(
                        color: Colors.white24,
                        borderRadius: BorderRadius.circular(2),
                      ),
                    ),
                  ),
                  const SizedBox(height: 16),
                  // Resim slider
                  if (imageUrls.isNotEmpty)
                    ClipRRect(
                      borderRadius: BorderRadius.circular(12),
                      child: SizedBox(
                        height: 200,
                        child: Stack(
                          children: [
                            PageView.builder(
                              controller: pageCtrl,
                              itemCount: imageUrls.length,
                              onPageChanged: (i) => setSt(() => pageIdx[0] = i),
                              itemBuilder: (_, i) => CachedNetworkImage(
                                cacheKey: 'listing_${listing['id'] as int}_photo_$i',
                                cacheManager: TeqlifCacheManager(),
                                memCacheWidth: 400,
                                memCacheHeight: 400,
                                imageUrl: imageUrls[i],
                                fit: BoxFit.cover,
                                width: double.infinity,
                                placeholder: (_, _) => const ShimmerBox(),
                                errorWidget: (_, _, _) => Container(
                                  color: const Color(0xFF0F172A),
                                  child: const Icon(
                                    Icons.image_outlined,
                                    color: Color(0xFF475569),
                                    size: 48,
                                  ),
                                ),
                              ),
                            ),
                            // Dot indicators
                            if (imageUrls.length > 1)
                              Positioned(
                                bottom: 8,
                                left: 0,
                                right: 0,
                                child: Row(
                                  mainAxisAlignment: MainAxisAlignment.center,
                                  children: List.generate(imageUrls.length, (
                                    i,
                                  ) {
                                    final active = i == pageIdx[0];
                                    return AnimatedContainer(
                                      duration: const Duration(
                                        milliseconds: 200,
                                      ),
                                      margin: const EdgeInsets.symmetric(
                                        horizontal: 3,
                                      ),
                                      width: active ? 16 : 6,
                                      height: 6,
                                      decoration: BoxDecoration(
                                        color: active
                                            ? Colors.white
                                            : Colors.white38,
                                        borderRadius: BorderRadius.circular(3),
                                      ),
                                    );
                                  }),
                                ),
                              ),
                          ],
                        ),
                      ),
                    ),
                  const SizedBox(height: 14),
                  // Başlık
                  Text(
                    listing['title'] ?? '',
                    style: const TextStyle(
                      color: Colors.white,
                      fontWeight: FontWeight.w700,
                      fontSize: 17,
                    ),
                  ),
                  const SizedBox(height: 6),
                  // Fiyat
                  Text(
                    priceStr,
                    style: const TextStyle(
                      color: Color(0xFF4ADE80),
                      fontWeight: FontWeight.w800,
                      fontSize: 20,
                    ),
                  ),
                  if (seller.isNotEmpty) ...[
                    const SizedBox(height: 4),
                    Text(
                      '@$seller',
                      style: const TextStyle(
                        color: Color(0xFF64748B),
                        fontSize: 13,
                      ),
                    ),
                  ],
                  if ((listing['description'] as String?)?.isNotEmpty ==
                      true) ...[
                    const SizedBox(height: 12),
                    const Divider(color: Color(0xFF334155)),
                    const SizedBox(height: 8),
                    Text(
                      listing['description'] as String,
                      style: const TextStyle(
                        color: Color(0xFF94A3B8),
                        fontSize: 13,
                        height: 1.5,
                      ),
                    ),
                  ],
                ],
              );
            },
          );
        },
      ),
    );
  }

  Widget _statusBadge(AuctionState state) {
    final loc = ref.watch(localizationProvider);
    final String label;
    final Color color;
    if (state.status == 'active') {
      label = loc.t("auctionStatusActive");
      color = const Color(0xFF10B981);
    } else if (state.status == 'buy_it_now_pending') {
      label = loc.t("auctionStatusPending");
      color = const Color(0xFFF97316);
    } else if (state.status == 'paused') {
      label = loc.t("auctionStatusPaused");
      color = const Color(0xFFF59E0B);
    } else if (state.status == 'ended' && state.isBoughtItNow) {
      label = loc.t("auctionStatusSold");
      color = const Color(0xFFF97316);
    } else if (state.status == 'ended') {
      label = loc.t("auctionStatusEnded");
      color = const Color(0xFFEF4444);
    } else {
      label = loc.t("auctionStatusIdle");
      color = const Color(0xFF94A3B8);
    }
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.2),
        borderRadius: BorderRadius.circular(6),
      ),
      child: Text(
        label,
        style: TextStyle(
          fontSize: 10,
          fontWeight: FontWeight.w700,
          color: color,
        ),
      ),
    );
  }

  Widget _hostInlineControls(AuctionState state) {
    final loc = ref.watch(localizationProvider);
    if (state.isIdle || state.isEnded) {
      return Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          if ((state.isIdle || state.isEnded) && widget.onAuctionReset != null) ...[
            _pillIconBtn(Icons.close_rounded, null, const Color(0xFFEF4444), widget.onAuctionReset!),
            const SizedBox(width: 6),
          ],
          _pillIconBtn(
            Icons.bolt_rounded,
            loc.t("quickAuctionBtn"),
            _quickAuctionLoading ? const Color(0xFFF59E0B).withValues(alpha: 0.4) : const Color(0xFFF59E0B),
            _quickAuctionLoading ? null : _startQuickAuction,
          ),
          const SizedBox(width: 6),
          _pillBtn(loc.t("auctionStartBtn"), const Color(0xFF10B981), _showStartDialog),
        ],
      );
    }
    if (state.isActive) {
      return Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          _iconBtn(Icons.pause_rounded, const Color(0xFFF59E0B), _pauseAuction),
          if (state.currentBidder != null && state.bidCount > 0) ...[
            const SizedBox(width: 6),
            _acceptBtn(),
          ],
          const SizedBox(width: 6),
          _iconBtn(Icons.stop_rounded, const Color(0xFFEF4444), _endAuction),
        ],
      );
    }
    if (state.isPaused) {
      return Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          _iconBtn(Icons.play_arrow_rounded, const Color(0xFF10B981), _resumeAuction),
          if (state.currentBidder != null && state.bidCount > 0) ...[
            const SizedBox(width: 6),
            _acceptBtn(),
          ],
          const SizedBox(width: 6),
          _iconBtn(Icons.stop_rounded, const Color(0xFFEF4444), _endAuction),
        ],
      );
    }
    if (state.isPending) {
      return Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          _pillBtn(loc.t("auctionBuyNowRejectInline"), const Color(0xFFEF4444), _buyItNowReject),
          const SizedBox(width: 6),
          _pillBtn(loc.t("auctionBuyNowAcceptInline"), const Color(0xFF10B981), _buyItNowAccept),
        ],
      );
    }
    return const SizedBox.shrink();
  }

  Widget _viewerBidButton(BuildContext context, AuctionState state) {
    final loc = ref.watch(localizationProvider);
    final enabled = widget.enabled;
    final bin = state.buyItNowPrice;
    final showBin =
        enabled &&
        bin != null &&
        (state.currentBid == null || state.currentBid! < bin) &&
        !state.isPending;

    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.end,
      children: [
        LivePressBtn(
          key: const Key('auction_btn_teklif_ver'),
          onTap: enabled ? () => _showBidSheet(context, state) : null,
          child: Container(
            padding: const EdgeInsets.symmetric(horizontal: 13, vertical: 7),
            decoration: BoxDecoration(
              color: enabled
                  ? const Color(0xFF10B981)
                  : const Color(0xFF334155),
              borderRadius: BorderRadius.circular(20),
            ),
            child: Text(
              enabled ? loc.t("auctionBidBtn") : loc.t("auctionMutedBtn"),
              style: TextStyle(
                color: enabled ? Colors.white : const Color(0xFF64748B),
                fontSize: 11,
                fontWeight: FontWeight.w700,
              ),
            ),
          ),
        ),
        if (showBin) ...[
          const SizedBox(height: 4),
          LivePressBtn(
            key: const Key('auction_btn_hemen_al'),
            onTap: () => _buyItNow(state),
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 13, vertical: 7),
              decoration: BoxDecoration(
                color: const Color(0xFFF97316),
                borderRadius: BorderRadius.circular(20),
              ),
              child: Text(
                '${loc.t("auctionBuyNowBtn")}₺${_fmt(bin)}',
                style: const TextStyle(
                  color: Colors.white,
                  fontSize: 11,
                  fontWeight: FontWeight.w700,
                ),
              ),
            ),
          ),
        ],
      ],
    );
  }

  Future<void> _buyItNow(AuctionState state) async {
    final loc = ref.watch(localizationProvider);
    var waiting = false;

    await showDialog<void>(
      context: context,
      barrierDismissible: false,
      builder: (dialogCtx) {
        _binDialogCtx = dialogCtx;
        return StatefulBuilder(
          builder: (ctx, setS) {
            _binDialogCtx = ctx;

            if (waiting) {
              return AlertDialog(
                backgroundColor: const Color(0xFF1E293B),
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(16),
                ),
                title: Text(
                  '⚡ ${loc.t("auctionBuyNowTitle")}',
                  style: const TextStyle(color: Colors.white, fontSize: 16),
                ),
                content: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    const SizedBox(height: 8),
                    const Text('⏳', style: TextStyle(fontSize: 36)),
                    const SizedBox(height: 12),
                    Text(
                      loc.t("auctionApprovalWaiting"),
                      style: const TextStyle(
                        color: Colors.orange,
                        fontWeight: FontWeight.w700,
                        fontSize: 15,
                      ),
                      textAlign: TextAlign.center,
                    ),
                    const SizedBox(height: 8),
                    Text(
                      loc.t("auctionApprovalWaitingDesc"),
                      style: const TextStyle(
                        color: Color(0xFF94A3B8),
                        fontSize: 12,
                        height: 1.5,
                      ),
                      textAlign: TextAlign.center,
                    ),
                    const SizedBox(height: 8),
                  ],
                ),
              );
            }

            return AlertDialog(
              backgroundColor: const Color(0xFF1E293B),
              shape: RoundedRectangleBorder(
                borderRadius: BorderRadius.circular(16),
              ),
              title: Text(
                '⚡ ${loc.t("auctionBuyNowTitle")}',
                style: const TextStyle(color: Colors.white, fontSize: 16),
              ),
              content: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Container(
                    width: double.infinity,
                    padding: const EdgeInsets.all(14),
                    decoration: BoxDecoration(
                      color: const Color(0xFF0F172A),
                      borderRadius: BorderRadius.circular(12),
                    ),
                    child: Column(
                      children: [
                        _acceptRow(loc.t("auctionItem"), state.itemName ?? '—'),
                        const SizedBox(height: 10),
                        _acceptRow(
                          loc.t("auctionBuyNowPrice"),
                          '₺${_fmt(state.buyItNowPrice)}',
                          valueColor: Colors.orange,
                          valueBold: true,
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(height: 14),
                  Text(
                    loc.t("auctionBuyNowConfirm"),
                    style: const TextStyle(
                      color: Color(0xFF94A3B8),
                      fontSize: 12,
                      height: 1.5,
                    ),
                    textAlign: TextAlign.center,
                  ),
                ],
              ),
              actionsPadding: const EdgeInsetsDirectional.fromSTEB(16, 0, 16, 16),
              actions: [
                Row(
                  children: [
                    Expanded(
                      child: OutlinedButton(
                        onPressed: () => Navigator.pop(ctx),
                        style: OutlinedButton.styleFrom(
                          side: const BorderSide(color: Color(0xFF334155)),
                          shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(10),
                          ),
                          padding: const EdgeInsets.symmetric(vertical: 12),
                        ),
                        child: Text(
                          loc.t("btnCancel"),
                          style: const TextStyle(color: Color(0xFF94A3B8)),
                        ),
                      ),
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: ElevatedButton(
                        style: ElevatedButton.styleFrom(
                          backgroundColor: Colors.orange.shade700,
                          shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(10),
                          ),
                          padding: const EdgeInsets.symmetric(vertical: 12),
                        ),
                        onPressed: () async {
                          setS(() => waiting = true);
                          try {
                            await ref.read(auctionServiceProvider).buyItNow(widget.streamId);
                            // Başarılı → bu viewer BIN alıcısı olarak işaretlenir
                            _iAmBinBuyer = true;
                            // Dialog ref.listen üzerinden kapanacak (host kararıyla)
                          } on AppException catch (e) {
                            if (ctx.mounted) Navigator.pop(ctx);
                            _setMsg(ErrorMapper.toMessage(e, ref.read(localizationProvider)), error: true);
                          } catch (e, st) {
                            LoggerService.instance.captureException(
                              e,
                              stackTrace: st,
                              tag: '_AuctionPanelState._buyItNow',
                            );
                            if (ctx.mounted) Navigator.pop(ctx);
                            _setMsg(_cleanErr(e), error: true);
                          }
                        },
                        child: Text(
                          loc.t("auctionBuyNowBuyBtn"),
                          style: const TextStyle(
                            color: Colors.white,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                      ),
                    ),
                  ],
                ),
              ],
            );
          },
        );
      },
    );
    _binDialogCtx = null;
  }

  Future<void> _showBuyItNowRequestDialog(
    String buyerUsername,
    AuctionState state,
  ) async {
    if (!mounted || !context.mounted) return;
    final loc = ref.watch(localizationProvider);
    final ok = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (ctx) => AlertDialog(
        backgroundColor: const Color(0xFF1E293B),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
        title: Text(
          '⚡ ${loc.t("auctionBuyNowRequest")}',
          style: const TextStyle(color: Colors.white, fontSize: 16),
        ),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(14),
              decoration: BoxDecoration(
                color: const Color(0xFF0F172A),
                borderRadius: BorderRadius.circular(12),
              ),
              child: Column(
                children: [
                  _acceptRow(loc.t("auctionItem"), state.itemName ?? '—'),
                  const SizedBox(height: 10),
                  _acceptRow(
                    loc.t("auctionBuyNowPrice"),
                    '₺${_fmt(state.buyItNowPrice)}',
                    valueColor: Colors.orange,
                    valueBold: true,
                  ),
                  const SizedBox(height: 10),
                  _acceptRow(loc.t("auctionBuyNowRequester"), '@$buyerUsername'),
                ],
              ),
            ),
            const SizedBox(height: 14),
            Text(
              loc.t("auctionBuyNowRequestConfirm"),
              style: const TextStyle(
                color: Color(0xFF94A3B8),
                fontSize: 12,
                height: 1.5,
              ),
              textAlign: TextAlign.center,
            ),
          ],
        ),
        actionsPadding: const EdgeInsetsDirectional.fromSTEB(16, 0, 16, 16),
        actions: [
          Row(
            children: [
              Expanded(
                child: OutlinedButton(
                  onPressed: () => Navigator.pop(ctx, false),
                  style: OutlinedButton.styleFrom(
                    side: const BorderSide(color: Color(0xFF334155)),
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(10),
                    ),
                    padding: const EdgeInsets.symmetric(vertical: 12),
                  ),
                  child: Text(
                    loc.t("auctionBuyNowReject"),
                    style: const TextStyle(color: Color(0xFFF87171)),
                  ),
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: ElevatedButton(
                  style: ElevatedButton.styleFrom(
                    backgroundColor: Colors.orange.shade700,
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(10),
                    ),
                    padding: const EdgeInsets.symmetric(vertical: 12),
                  ),
                  onPressed: () => Navigator.pop(ctx, true),
                  child: Text(
                    loc.t("auctionBuyNowApprove"),
                    style: const TextStyle(
                      color: Colors.white,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
              ),
            ],
          ),
        ],
      ),
    );
    if (ok == true) {
      // Satış kanıtı popup'ı
      String? proofUrl;
      if (widget.captureProofImage != null) {
        proofUrl = await showProofCaptureSheet(
          context,
          captureProofImage: widget.captureProofImage!,
          loc: loc,
        );
        if (proofUrl == null) return;
        if (proofUrl.isEmpty) proofUrl = null;
      }

      try {
        await ref.read(auctionServiceProvider).acceptBuyItNow(
          widget.streamId,
          proofImageUrl: proofUrl,
        );
      } on AppException catch (e) {
        _setMsg(ErrorMapper.toMessage(e, ref.read(localizationProvider)), error: true);
      } catch (e, st) {
        LoggerService.instance.captureException(
          e,
          stackTrace: st,
          tag: '_AuctionPanelState._showBuyItNowRequestDialog.accept',
        );
        _setMsg(_cleanErr(e), error: true);
      }
    } else if (ok == false) {
      try {
        await ref.read(auctionServiceProvider).rejectBuyItNow(widget.streamId);
      } on AppException catch (e) {
        _setMsg(ErrorMapper.toMessage(e, ref.read(localizationProvider)), error: true);
      } catch (e, st) {
        LoggerService.instance.captureException(
          e,
          stackTrace: st,
          tag: '_AuctionPanelState._showBuyItNowRequestDialog.reject',
        );
        _setMsg(_cleanErr(e), error: true);
      }
    }
  }

  void _showBidSheet(BuildContext outerContext, AuctionState state) {
    showModalBottomSheet(
      context: outerContext,
      backgroundColor: const Color(0xF01E293B),
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      isScrollControlled: true,
      builder: (_) => _BidSheetContent(
        streamId: widget.streamId,
        iAmBinBuyer: _iAmBinBuyer,
      ),
    );
  }

  Widget _pillIconBtn(
    IconData icon,
    String? label,
    Color color,
    VoidCallback? onTap,
  ) {
    final hasLabel = label != null && label.isNotEmpty;
    return LivePressBtn(
      onTap: onTap,
      child: Container(
        padding: hasLabel
            ? const EdgeInsets.symmetric(horizontal: 10, vertical: 7)
            : const EdgeInsets.symmetric(horizontal: 8, vertical: 7),
        decoration: BoxDecoration(
          color: color,
          borderRadius: BorderRadius.circular(20),
        ),
        child: hasLabel
            ? Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(icon, color: Colors.white, size: 12),
                  const SizedBox(width: 4),
                  Text(
                    label,
                    style: const TextStyle(
                      color: Colors.white,
                      fontSize: 11,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ],
              )
            : Icon(icon, color: Colors.white, size: 14),
      ),
    );
  }

  Widget _pillBtn(String label, Color color, VoidCallback onTap) {
    return LivePressBtn(
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 13, vertical: 7),
        decoration: BoxDecoration(
          color: color,
          borderRadius: BorderRadius.circular(20),
        ),
        child: Text(
          label,
          style: const TextStyle(
            color: Colors.white,
            fontSize: 11,
            fontWeight: FontWeight.w700,
          ),
        ),
      ),
    );
  }

  Widget _acceptRow(
    String label,
    String value, {
    Color valueColor = const Color(0xFFE2E8F0),
    bool valueBold = false,
  }) {
    return Row(
      mainAxisAlignment: MainAxisAlignment.spaceBetween,
      children: [
        Text(
          label,
          style: const TextStyle(color: Color(0xFF64748B), fontSize: 12),
        ),
        Flexible(
          child: Text(
            value,
            textAlign: TextAlign.end,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(
              color: valueColor,
              fontSize: 13,
              fontWeight: valueBold ? FontWeight.w800 : FontWeight.w600,
            ),
          ),
        ),
      ],
    );
  }

  Widget _acceptBtn() {
    return Builder(
      builder: (context) {
        final loc = ref.watch(localizationProvider);
        return LivePressBtn(
          onTap: _acceptBid,
          child: Container(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
            decoration: BoxDecoration(
              color: const Color(0xFF10B981),
              borderRadius: BorderRadius.circular(8),
            ),
            child: Text(
              loc.t("auctionAcceptBtn"),
              style: const TextStyle(
                color: Colors.white,
                fontSize: 10,
                fontWeight: FontWeight.w700,
              ),
            ),
          ),
        );
      },
    );
  }

  Widget _iconBtn(IconData icon, Color color, VoidCallback onTap) {
    return LivePressBtn(
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.all(7),
        decoration: BoxDecoration(
          color: color.withValues(alpha: 0.2),
          borderRadius: BorderRadius.circular(8),
          border: Border.all(color: color.withValues(alpha: 0.5)),
        ),
        child: Icon(icon, color: color, size: 16),
      ),
    );
  }

  bool _binLoading = false;

  Future<void> _buyItNowAccept() async {
    if (_binLoading) return;

    final loc = ref.read(localizationProvider);
    String? proofUrl;
    if (widget.captureProofImage != null) {
      proofUrl = await showProofCaptureSheet(
        context,
        captureProofImage: widget.captureProofImage!,
        loc: loc,
      );
      if (proofUrl == null) return;
      if (proofUrl.isEmpty) proofUrl = null;
    }

    setState(() => _binLoading = true);
    try {
      await ref.read(auctionServiceProvider).acceptBuyItNow(
        widget.streamId,
        proofImageUrl: proofUrl,
      );
      if (mounted) {
        final loc = ref.watch(localizationProvider);
        TeqSnackBar.show(
          message: loc.t("buyItNowAccepted"),
          type: TeqSnackBarType.success,
        );
      }
    } on AppException catch (e) {
      if (mounted) {
        TeqSnackBar.show(message: e.message, type: TeqSnackBarType.error);
      }
    } catch (e, st) {
      LoggerService.instance.captureException(
        e,
        stackTrace: st,
        tag: 'AuctionPanel._buyItNowAccept',
      );
    } finally {
      if (mounted) setState(() => _binLoading = false);
    }
  }

  Future<void> _buyItNowReject() async {
    final loc = ref.read(localizationProvider);
    if (_binLoading) return;
    setState(() => _binLoading = true);
    try {
      await ref.read(auctionServiceProvider).rejectBuyItNow(widget.streamId);
      if (mounted) {
        TeqSnackBar.show(
          message: loc.t("auctionBuyNowRejected"),
          type: TeqSnackBarType.info,
        );
      }
    } on AppException catch (e) {
      if (mounted) {
        TeqSnackBar.show(message: e.message, type: TeqSnackBarType.error);
      }
    } catch (e, st) {
      LoggerService.instance.captureException(
        e,
        stackTrace: st,
        tag: 'AuctionPanel._buyItNowReject',
      );
    } finally {
      if (mounted) setState(() => _binLoading = false);
    }
  }
}

// ── Viewer teklif verme sheet içeriği ─────────────────────────────────────────

class _BidSheetContent extends ConsumerStatefulWidget {
  final int streamId;
  final bool iAmBinBuyer;
  const _BidSheetContent({required this.streamId, this.iAmBinBuyer = false});

  @override
  ConsumerState<_BidSheetContent> createState() => _BidSheetContentState();
}

class _BidSheetContentState extends ConsumerState<_BidSheetContent> {
  final _customBidCtrl = TextEditingController();
  String? _msg;
  bool _msgError = false;
  bool _loading = false;
  int _selectedBid = 0;
  // Shill bidding tespit edildiğinde 3s kırmızı buton gösterimi

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || !context.mounted) return;
      final state = ref.read(auctionProvider(widget.streamId));
      final base = (state.currentBid ?? state.startPrice ?? 0).toInt();
      setState(() => _selectedBid = generateNextBids(base, 1).first);
    });
  }

  @override
  void dispose() {
    _customBidCtrl.dispose();
    super.dispose();
  }

  String _fmt(double? v) {
    if (v == null) return '—';
    return TeqNumberFormatter.format(v, fieldKey: 'price');
  }

  void _setMsg(String msg, {bool error = false}) {
    if (!mounted || !context.mounted) return;
    setState(() {
      _msg = msg;
      _msgError = error;
    });
  }

  Future<void> _placeBid(double amount) async {
    if (_loading) return;
    setState(() => _loading = true);
    final loc = ref.read(localizationProvider);
    // context'i async öncesi sakla (use_build_context_synchronously için)
    final messenger = ScaffoldMessenger.of(context);
    try {
      await ref.read(auctionServiceProvider).placeBid(widget.streamId, amount);
      _customBidCtrl.clear();
      _setMsg(loc.t("auctionBidReceived", {"amount": _fmt(amount)}));
    } on AppException catch (e) {
      _handleBidError(e, messenger: messenger);
    } catch (e, st) {
      LoggerService.instance.captureException(
        e,
        stackTrace: st,
        tag: '_BidSheetContent._placeBid',
      );
      final s = e.toString();
      final msg = s.startsWith('Exception: ')
          ? s.substring('Exception: '.length)
          : s;
      _handleBidError(AppException(msg), messenger: messenger);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  void _handleBidError(AppException e, {ScaffoldMessengerState? messenger}) {
    if (!mounted || !context.mounted) return;

    // Semantik kod bazlı yönlendirme — string matching yok
    if (e.code == 'BID_BLOCKED_MUTE' ||
        e.code == 'BID_BLOCKED_SUSPICIOUS' ||
        e.code == 'BID_BLOCKED_VERIFY' ||
        e.code == 'BID_BLOCKED_NO_PHONE' ||
        e.code == 'BID_BLOCKED_PHONE_UNVERIFIED') {
      _showBidBlockedSheet(e.code);
      return;
    }

    // Diğer hatalar → ErrorMapper üzerinden lokalize mesaj
    final loc = ref.read(localizationProvider);
    _setMsg(ErrorMapper.toMessage(e, loc), error: true);
  }

  void _showBidBlockedSheet(String code) {
    if (!mounted || !context.mounted) return;
    final loc = ref.read(localizationProvider);
    final needsVerify = code == 'BID_BLOCKED_VERIFY' ||
        code == 'BID_BLOCKED_SUSPICIOUS' ||
        code == 'BID_BLOCKED_NO_PHONE' ||
        code == 'BID_BLOCKED_PHONE_UNVERIFIED';
    final String body = switch (code) {
      'BID_BLOCKED_NO_PHONE'           => loc.t("bidBlockedNoPhoneBody"),
      'BID_BLOCKED_PHONE_UNVERIFIED'   => loc.t("bidBlockedPhoneUnverifiedBody"),
      'BID_BLOCKED_VERIFY'             => loc.t("bidBlockedVerifyBody"),
      'BID_BLOCKED_SUSPICIOUS'         => loc.t("bidBlockedSuspiciousBody"),
      _                                => loc.t("bidBlockedMuteBody"),
    };

    showModalBottomSheet<void>(
      context: context,
      backgroundColor: Colors.transparent,
      isScrollControlled: true,
      builder: (sheetCtx) => _BidBlockedSheet(
        title: loc.t("bidBlockedTitle"),
        body: body,
        actionLabel: needsVerify ? loc.t("bidBlockedVerifyAction") : loc.t("bidBlockedDismiss"),
        onAction: () {
          Navigator.pop(sheetCtx);
          if (needsVerify) {
            Navigator.of(context).push(
              MaterialPageRoute(builder: (_) => const AccountInfoScreen()),
            );
          }
        },
        showDismiss: needsVerify,
        dismissLabel: loc.t("bidBlockedDismiss"),
      ),
    );
  }

  Future<void> _buyItNow() async {
    if (_loading) return;
    setState(() => _loading = true);
    final loc = ref.read(localizationProvider);
    try {
      await ref.read(auctionServiceProvider).buyItNow(widget.streamId);
      if (mounted) {
        TeqSnackBar.show(
          message: loc.t("auctionBuyNowRequestSent"),
          type: TeqSnackBarType.info,
          duration: const Duration(seconds: 4),
        );
      }
    } on AppException catch (e) {
      if (mounted) {
        TeqSnackBar.show(message: e.message, type: TeqSnackBarType.error);
      }
    } catch (e, st) {
      LoggerService.instance.captureException(
        e,
        stackTrace: st,
        tag: '_BidSheetContent._buyItNow',
      );
      final s = e.toString();
      _setMsg(
        s.startsWith('Exception: ') ? s.substring('Exception: '.length) : s,
        error: true,
      );
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final loc = ref.watch(localizationProvider);
    final liveState = ref.watch(auctionProvider(widget.streamId));
    final base = liveState.currentBid ?? liveState.startPrice ?? 0;

    // Hemen Al talebi onay bekliyor (pending)
    if (liveState.isPending && !liveState.isBoughtItNow) {
      final isBuyer = widget.iAmBinBuyer;
      return Padding(
        padding: EdgeInsetsDirectional.fromSTEB(
          20,
          16,
          20,
          MediaQuery.of(context).viewInsets.bottom + 28,
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Center(
              child: Container(
                width: 38,
                height: 4,
                decoration: BoxDecoration(
                  color: Colors.white24,
                  borderRadius: BorderRadius.circular(2),
                ),
              ),
            ),
            const SizedBox(height: 24),
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(20),
              decoration: BoxDecoration(
                color: Colors.orange.shade900.withValues(alpha: 0.3),
                borderRadius: BorderRadius.circular(16),
                border: Border.all(color: Colors.orange.shade600, width: 1.5),
              ),
              child: isBuyer
                  ? Column(
                      children: [
                        Text(
                          '⚡ ${loc.t("auctionApprovalWaiting")}',
                          style: const TextStyle(
                            color: Colors.orange,
                            fontSize: 18,
                            fontWeight: FontWeight.w800,
                          ),
                        ),
                        const SizedBox(height: 8),
                        Text(
                          loc.t("auctionApprovalWaitingDesc"),
                          textAlign: TextAlign.center,
                          style: const TextStyle(
                            color: Color(0xFF94A3B8),
                            fontSize: 13,
                          ),
                        ),
                      ],
                    )
                  : Column(
                      children: [
                        Text(
                          '⏳ ${loc.t("auctionInProgress")}',
                          style: const TextStyle(
                            color: Colors.orange,
                            fontSize: 18,
                            fontWeight: FontWeight.w800,
                          ),
                        ),
                        const SizedBox(height: 8),
                        Text(
                          loc.t("auctionInProgressDesc", {"username": liveState.pendingBuyerUsername ?? '?'}),
                          textAlign: TextAlign.center,
                          style: const TextStyle(
                            color: Color(0xFF94A3B8),
                            fontSize: 13,
                          ),
                        ),
                        const SizedBox(height: 4),
                        Text(
                          loc.t("auctionInProgressNoBid"),
                          textAlign: TextAlign.center,
                          style: const TextStyle(
                            color: Color(0xFF64748B),
                            fontSize: 12,
                          ),
                        ),
                      ],
                    ),
            ),
            const SizedBox(height: 20),
          ],
        ),
      );
    }

    // Hemen Al ile satın alındıysa özel ekran göster
    if (liveState.isBoughtItNow && liveState.isEnded) {
      return Padding(
        padding: EdgeInsetsDirectional.fromSTEB(
          20,
          16,
          20,
          MediaQuery.of(context).viewInsets.bottom + 28,
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Center(
              child: Container(
                width: 38,
                height: 4,
                decoration: BoxDecoration(
                  color: Colors.white24,
                  borderRadius: BorderRadius.circular(2),
                ),
              ),
            ),
            const SizedBox(height: 24),
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(20),
              decoration: BoxDecoration(
                color: Colors.orange.shade900.withValues(alpha: 0.3),
                borderRadius: BorderRadius.circular(16),
                border: Border.all(color: Colors.orange.shade600, width: 1.5),
              ),
              child: Column(
                children: [
                  Text(
                    '🛒 ${loc.t("auctionSold")}',
                    style: const TextStyle(
                      color: Colors.orange,
                      fontSize: 22,
                      fontWeight: FontWeight.w800,
                    ),
                  ),
                  const SizedBox(height: 8),
                  Text(
                    liveState.itemName ?? '',
                    textAlign: TextAlign.center,
                    style: const TextStyle(
                      color: Colors.white,
                      fontSize: 15,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                  const SizedBox(height: 6),
                  Text(
                    '₺${_fmt(liveState.currentBid)}',
                    style: const TextStyle(
                      color: Color(0xFF4ADE80),
                      fontSize: 20,
                      fontWeight: FontWeight.w800,
                    ),
                  ),
                  const SizedBox(height: 4),
                  Text(
                    loc.t("auctionBoughtBy", {"username": liveState.buyerUsername ?? '?'}),
                    style: const TextStyle(
                      color: Color(0xFF94A3B8),
                      fontSize: 13,
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 20),
          ],
        ),
      );
    }

    return Padding(
      padding: EdgeInsetsDirectional.fromSTEB(
        20,
        16,
        20,
        MediaQuery.of(context).viewInsets.bottom + 28,
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          // Handle bar
          Center(
            child: Container(
              width: 38,
              height: 4,
              decoration: BoxDecoration(
                color: Colors.white24,
                borderRadius: BorderRadius.circular(2),
              ),
            ),
          ),
          const SizedBox(height: 14),
          // Canlı durum rozeti
          _AuctionStatusBadge(state: liveState),
          const SizedBox(height: 14),
          // Başlık + güncel fiyat
          Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      liveState.itemName ?? loc.t("auctionBidBtn"),
                      style: const TextStyle(
                        color: Colors.white,
                        fontWeight: FontWeight.w700,
                        fontSize: 16,
                      ),
                    ),
                    if (liveState.currentBidder != null)
                      Text(
                        loc.t("auctionHighestBidder", {"username": liveState.currentBidder!}),
                        style: const TextStyle(
                          color: Color(0xFF64748B),
                          fontSize: 12,
                        ),
                      )
                    else
                      Text(
                        loc.t("auctionFirstBid"),
                        style: const TextStyle(
                          color: Color(0xFF64748B),
                          fontSize: 12,
                        ),
                      ),
                  ],
                ),
              ),
              Column(
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  Text(
                    '₺${_fmt(liveState.currentBid ?? liveState.startPrice)}',
                    style: const TextStyle(
                      color: Color(0xFF4ADE80),
                      fontWeight: FontWeight.w800,
                      fontSize: 22,
                    ),
                  ),
                  if (liveState.bidCount > 0)
                    Text(
                      loc.t("auctionBidCount", {"count": liveState.bidCount.toString()}),
                      style: const TextStyle(
                        color: Color(0xFF64748B),
                        fontSize: 11,
                      ),
                    ),
                  if (liveState.buyItNowPrice != null)
                    Text(
                      '⚡ ₺${_fmt(liveState.buyItNowPrice)}',
                      style: TextStyle(
                        color: Colors.orange.shade400,
                        fontSize: 11,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                ],
              ),
            ],
          ),
          const SizedBox(height: 14),
          SmartBidPicker(
            currentHighestBid: base.toInt(),
            onBidSelected: (bid) => setState(() => _selectedBid = bid),
          ),
          const SizedBox(height: 14),
          SwipeToBidButton(
            text: _selectedBid > 0
                ? loc.t("auctionSwipeToBid", {"price": '₺${_fmt(_selectedBid.toDouble())}'})
                : loc.t("auctionSwipeToBidNoPrice"),
            isLoading: _loading,
            isInvalid: false,
            itemId: liveState.listingId,
            pricePoint: _selectedBid > 0
                ? _selectedBid.toDouble()
                : (liveState.currentBid ?? liveState.startPrice),
            onSwipeComplete: () {
              if (_selectedBid > 0) _placeBid(_selectedBid.toDouble());
            },
          ),
          // Hemen Al butonu — buyItNowPrice varsa ve currentBid < buyItNowPrice ise göster
          Builder(
            builder: (_) {
              final bin = liveState.buyItNowPrice;
              if (bin == null ||
                  (liveState.currentBid != null &&
                      liveState.currentBid! >= bin)) {
                return const SizedBox.shrink();
              }
              return Padding(
                padding: const EdgeInsets.only(top: 14),
                child: LivePressBtn(
                  key: const Key('auction_sheet_btn_hemen_al'),
                  onTap: _loading ? null : _buyItNow,
                  child: Container(
                    width: double.infinity,
                    padding: const EdgeInsets.symmetric(vertical: 14),
                    decoration: BoxDecoration(
                      color: _loading
                          ? const Color(0xFF1E293B)
                          : const Color(0xFFF97316),
                      borderRadius: BorderRadius.circular(12),
                      border: Border.all(
                        color: _loading
                            ? const Color(0xFF334155)
                            : const Color(0xFFF97316).withValues(alpha: 0.6),
                        width: 1.5,
                      ),
                    ),
                    child: Row(
                      mainAxisAlignment: MainAxisAlignment.center,
                      children: [
                        if (_loading)
                          const SizedBox(
                            width: 16,
                            height: 16,
                            child: CircularProgressIndicator(
                              strokeWidth: 2,
                              color: Colors.white,
                            ),
                          )
                        else ...[
                          Text(
                            loc.t("auctionBuyNowBtn"),
                            style: const TextStyle(
                              color: Colors.white,
                              fontWeight: FontWeight.w700,
                              fontSize: 14,
                            ),
                          ),
                          Text(
                            '₺${_fmt(bin)}',
                            style: const TextStyle(
                              color: Colors.white,
                              fontWeight: FontWeight.w800,
                              fontSize: 16,
                            ),
                          ),
                        ],
                      ],
                    ),
                  ),
                ),
              );
            },
          ),
          const SizedBox(height: 14),
          // Özel tutar
          Row(
            children: [
              Expanded(
                child: TextField(
                  key: const Key('auction_input_ozel_teklif'),
                  controller: _customBidCtrl,
                  keyboardType: TextInputType.number,
                  inputFormatters: [const TeqNumericInputFormatter(fieldKey: 'price')],
                  style: const TextStyle(color: Colors.white, fontSize: 14),
                  decoration: InputDecoration(
                    hintText: loc.t("auctionCustomAmountHint"),
                    hintStyle: const TextStyle(
                      color: Color(0xFF475569),
                      fontSize: 13,
                    ),
                    filled: true,
                    fillColor: const Color(0xFF0F172A),
                    contentPadding: const EdgeInsets.symmetric(
                      horizontal: 14,
                      vertical: 13,
                    ),
                    border: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(10),
                      borderSide: const BorderSide(color: Color(0xFF334155)),
                    ),
                    enabledBorder: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(10),
                      borderSide: const BorderSide(color: Color(0xFF334155)),
                    ),
                    focusedBorder: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(10),
                      borderSide: const BorderSide(color: kPrimary),
                    ),
                  ),
                ),
              ),
              const SizedBox(width: 10),
              SizedBox(
                height: 50,
                child: ElevatedButton(
                  key: const Key('auction_btn_ozel_teklif_gonder'),
                  onPressed: _loading
                      ? null
                      : () {
                          final v = TeqNumberFormatter.parse(_customBidCtrl.text)?.toDouble();
                          if (v == null || v <= 0) {
                            _setMsg(loc.t("auctionValidAmount"), error: true);
                            return;
                          }
                          _placeBid(v);
                        },
                  style: ElevatedButton.styleFrom(
                    backgroundColor: const Color(0xFF10B981),
                    disabledBackgroundColor: const Color(0xFF1E293B),
                    minimumSize: Size.zero,
                    padding: const EdgeInsets.symmetric(horizontal: 20),
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(10),
                    ),
                  ),
                  child: _loading
                      ? const SizedBox(
                          width: 18,
                          height: 18,
                          child: CircularProgressIndicator(
                            strokeWidth: 2,
                            color: Colors.white,
                          ),
                        )
                      : Text(
                          loc.t("auctionBidBtn"),
                          style: const TextStyle(
                            color: Colors.white,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                ),
              ),
            ],
          ),
          // Başarı / hata mesajı — alan her zaman ayrılır, içerik koşullu
          const SizedBox(height: 12),
          AnimatedOpacity(
            opacity: _msg != null ? 1.0 : 0.0,
            duration: const Duration(milliseconds: 200),
            child: Container(
              width: double.infinity,
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
              decoration: BoxDecoration(
                color: _msgError
                    ? const Color(0xFF7F1D1D).withValues(alpha: 0.5)
                    : const Color(0xFF14532D).withValues(alpha: 0.5),
                borderRadius: BorderRadius.circular(10),
                border: Border.all(
                  color: _msgError
                      ? const Color(0xFFEF4444)
                      : const Color(0xFF4ADE80),
                  width: 1,
                ),
              ),
              child: Row(
                children: [
                  Icon(
                    _msgError
                        ? Icons.error_outline_rounded
                        : Icons.check_circle_outline_rounded,
                    color: _msgError
                        ? const Color(0xFFEF4444)
                        : const Color(0xFF4ADE80),
                    size: 16,
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      _msg ?? '',
                      style: TextStyle(
                        color: _msgError
                            ? const Color(0xFFFCA5A5)
                            : const Color(0xFF86EFAC),
                        fontSize: 13,
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}

// ── Açık artırma başlatma dialogu ─────────────────────────────────────────────

class _StartAuctionDialog extends ConsumerStatefulWidget {
  final int? hostUserId;
  const _StartAuctionDialog({this.hostUserId});
  @override
  ConsumerState<_StartAuctionDialog> createState() => _StartAuctionDialogState();
}

class _StartAuctionDialogState extends ConsumerState<_StartAuctionDialog> {
  bool _fromListing = false;
  final _itemCtrl = TextEditingController();
  final _priceCtrl = TextEditingController();
  final _binCtrl = TextEditingController();
  dynamic _selectedListing;

  @override
  void dispose() {
    _itemCtrl.dispose();
    _priceCtrl.dispose();
    _binCtrl.dispose();
    super.dispose();
  }

  Future<List<Map<String, dynamic>>> _fetchPage(int offset) async {
    final token = await StorageService.getToken();
    if (token == null) return [];
    final uri = widget.hostUserId != null
        ? Uri.parse(
            '${ref.read(apiClientProvider).config.baseUrl}/listings?user_id=${widget.hostUserId}&active=true&limit=20&offset=$offset',
          )
        : Uri.parse(
            '${ref.read(apiClientProvider).config.baseUrl}/listings/my?active=true&limit=20&offset=$offset',
          );
    try {
      final resp = await http.get(
        uri,
        headers: {'Authorization': 'Bearer $token'},
      );
      if (resp.statusCode == 200) {
        final list = jsonDecode(resp.body) as List;
        return list.map((e) => Map<String, dynamic>.from(e)).toList();
      }
    } catch (_) {}
    return [];
  }

  String _fmtPrice(dynamic price) {
    if (price == null) return '';
    return '₺ ${TeqNumberFormatter.format(price, fieldKey: 'price')}';
  }

  @override
  Widget build(BuildContext context) {
    final loc = ref.watch(localizationProvider);
    return AlertDialog(
      backgroundColor: const Color(0xFF1E293B),
      scrollable: true,
      title: Text(
        loc.t("auctionStartTitle"),
        style: const TextStyle(color: Colors.white, fontSize: 16),
      ),
      contentPadding: const EdgeInsetsDirectional.fromSTEB(20, 12, 20, 0),
      content: SizedBox(
        width: double.maxFinite,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            // Mod seçici
            Row(
              children: [
                Expanded(
                  child: _modeBtn(
                    loc.t("auctionManualEntry"),
                    !_fromListing,
                    () => setState(() {
                      _fromListing = false;
                      _selectedListing = null;
                    }),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: _modeBtn(
                    loc.t("auctionFromListings"),
                    _fromListing,
                    () => setState(() => _fromListing = true),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 14),
            // İçerik
            if (!_fromListing) ...[
              _inputField(_itemCtrl, loc.t("auctionItemName")),
              const SizedBox(height: 10),
              _inputField(_priceCtrl, loc.t("auctionStartPrice"), isNumber: true),
              const SizedBox(height: 10),
              _inputField(_binCtrl, loc.t("auctionBuyNowPriceHint"), isNumber: true),
            ] else ...[
              SwipePaginatedList<Map<String, dynamic>>(
                fetchPage: _fetchPage,
                itemHeight: 60, // 8 padding + 38 height + 8 padding + 6 margin
                maxVisible: 4,
                emptyWidget: Padding(
                  padding: const EdgeInsets.symmetric(vertical: 20),
                  child: Text(
                    loc.t("auctionNoActiveListings"),
                    textAlign: TextAlign.center,
                    style: const TextStyle(
                      color: Color(0xFF64748B),
                      fontSize: 13,
                    ),
                  ),
                ),
                itemBuilder: (ctx, lItem) {
                  final isSelected =
                      _selectedListing != null &&
                      _selectedListing['id'] == lItem['id'];
                  return LivePressBtn(
                    onTap: () => setState(() => _selectedListing = lItem),
                    child: Container(
                      margin: const EdgeInsets.only(bottom: 6),
                      padding: const EdgeInsets.symmetric(
                        horizontal: 12,
                        vertical: 8,
                      ),
                      decoration: BoxDecoration(
                        color: isSelected
                            ? kPrimary.withValues(alpha: 0.15)
                            : const Color(0xFF0F172A),
                        borderRadius: BorderRadius.circular(10),
                        border: Border.all(
                          color: isSelected
                              ? kPrimary
                              : const Color(0xFF334155),
                          width: isSelected ? 1.5 : 1,
                        ),
                      ),
                      child: Row(
                        children: [
                          // Küçük fotoğraf
                          Builder(
                            builder: (_) {
                              final imgs = lItem['image_urls'] as List? ?? [];
                              final rawImg = imgs.isNotEmpty
                                  ? imgs[0] as String
                                  : (lItem['image_url'] as String?);
                              final url = rawImg != null
                                  ? ref.read(apiClientProvider).imgUrl(rawImg)
                                  : null;
                              return ClipRRect(
                                borderRadius: BorderRadius.circular(6),
                                child: url != null && url.isNotEmpty
                                    ? CachedNetworkImage(
                                        cacheKey: 'listing_${lItem['id'] as int}_photo_0',
                                        cacheManager: TeqlifCacheManager(),
                                        memCacheWidth: 400,
                                        memCacheHeight: 400,
                                        imageUrl: url,
                                        width: 38,
                                        height: 38,
                                        fit: BoxFit.cover,
                                        placeholder: (_, _) => const ShimmerBox(
                                          width: 38,
                                          height: 38,
                                        ),
                                        errorWidget: (_, _, _) =>
                                            _lpPlaceholder(),
                                      )
                                    : _lpPlaceholder(),
                              );
                            },
                          ),
                          const SizedBox(width: 8),
                          Expanded(
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(
                                  lItem['title'] ?? '',
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(
                                    color: Colors.white,
                                    fontWeight: FontWeight.w600,
                                    fontSize: 13,
                                  ),
                                ),
                                if (lItem['price'] != null)
                                  Text(
                                    _fmtPrice(lItem['price']),
                                    style: const TextStyle(
                                      color: Color(0xFF4ADE80),
                                      fontSize: 12,
                                    ),
                                  ),
                              ],
                            ),
                          ),
                          if (isSelected)
                            const Icon(
                              Icons.check_circle,
                              color: kPrimary,
                              size: 18,
                            ),
                        ],
                      ),
                    ),
                  );
                },
              ),
              if (_fromListing) ...[
                const SizedBox(height: 10),
                _inputField(_priceCtrl, loc.t("auctionStartPrice"), isNumber: true),
                const SizedBox(height: 10),
                _inputField(_binCtrl, loc.t("auctionBuyNowPriceHint"), isNumber: true),
              ],
            ],
          ],
        ),
      ),
      actionsPadding: const EdgeInsetsDirectional.fromSTEB(16, 8, 16, 16),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: Text(
            loc.t("btnCancel"),
            style: const TextStyle(color: Color(0xFF64748B)),
          ),
        ),
        ElevatedButton(
          style: ElevatedButton.styleFrom(
            backgroundColor: const Color(0xFF10B981),
            shape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(8),
            ),
          ),
          onPressed: () {
            final binPrice = TeqNumberFormatter.parse(_binCtrl.text)?.toDouble();
            if (_fromListing) {
              if (_selectedListing == null) return;
              final price = TeqNumberFormatter.parse(_priceCtrl.text)?.toDouble();
              if (price == null || price < 0) return;
              Navigator.pop(context, {
                'listing_id': _selectedListing['id'] as int,
                'price': price,
                if (binPrice != null && binPrice > 0) 'bin_price': binPrice,
              });
            } else {
              final item = _itemCtrl.text.trim();
              final price = TeqNumberFormatter.parse(_priceCtrl.text)?.toDouble();
              if (item.length < 2 || price == null || price < 0) return;
              Navigator.pop(context, {
                'item': item,
                'price': price,
                if (binPrice != null && binPrice > 0) 'bin_price': binPrice,
              });
            }
          },
          child: Text(
            loc.t("liveStartBtn"),
            style: const TextStyle(color: Colors.white),
          ),
        ),
      ],
    );
  }

  Widget _modeBtn(String label, bool active, VoidCallback onTap) {
    return LivePressBtn(
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.symmetric(vertical: 8),
        decoration: BoxDecoration(
          color: active
              ? kPrimary.withValues(alpha: 0.2)
              : const Color(0xFF0F172A),
          borderRadius: BorderRadius.circular(8),
          border: Border.all(
            color: active ? kPrimary : const Color(0xFF334155),
            width: active ? 1.5 : 1,
          ),
        ),
        child: Text(
          label,
          textAlign: TextAlign.center,
          style: TextStyle(
            color: active ? kPrimary : const Color(0xFF64748B),
            fontSize: 12,
            fontWeight: FontWeight.w600,
          ),
        ),
      ),
    );
  }

  Widget _lpPlaceholder() => Container(
    width: 38,
    height: 38,
    decoration: BoxDecoration(
      color: const Color(0xFF334155),
      borderRadius: BorderRadius.circular(6),
    ),
    child: const Icon(Icons.image_outlined, color: Color(0xFF475569), size: 18),
  );

  Widget _inputField(
    TextEditingController ctrl,
    String hint, {
    bool isNumber = false,
  }) {
    return TextField(
      controller: ctrl,
      keyboardType: isNumber ? TextInputType.number : TextInputType.text,
      inputFormatters: isNumber ? [const TeqNumericInputFormatter(fieldKey: 'price')] : null,
      style: const TextStyle(color: Colors.white),
      decoration: InputDecoration(
        hintText: hint,
        hintStyle: const TextStyle(color: Color(0xFF475569)),
        filled: true,
        fillColor: const Color(0xFF0F172A),
        contentPadding: const EdgeInsets.symmetric(
          horizontal: 12,
          vertical: 10,
        ),
        border: OutlineInputBorder(
          borderRadius: BorderRadius.circular(8),
          borderSide: const BorderSide(color: Color(0xFF334155)),
        ),
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(8),
          borderSide: const BorderSide(color: Color(0xFF334155)),
        ),
        focusedBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(8),
          borderSide: const BorderSide(color: kPrimary),
        ),
      ),
    );
  }
}

// ── Host Açık Artırma Aktif/Duraklatıldı/Onay Bekliyor Kartı ──────────────

class _AuctionHostActiveCard extends ConsumerWidget {
  final AuctionState state;
  final String Function(double?) fmt;
  final VoidCallback onPause;
  final VoidCallback onResume;
  final VoidCallback onAcceptBid;
  final VoidCallback onEnd;
  final VoidCallback onAcceptBuyItNow;
  final VoidCallback onRejectBuyItNow;
  final VoidCallback? onShowListing;

  const _AuctionHostActiveCard({
    required this.state,
    required this.fmt,
    required this.onPause,
    required this.onResume,
    required this.onAcceptBid,
    required this.onEnd,
    required this.onAcceptBuyItNow,
    required this.onRejectBuyItNow,
    this.onShowListing,
  });

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final loc = ref.watch(localizationProvider);
    final hasBid = state.currentBidder != null && state.bidCount > 0;
    final price = state.currentBid ?? state.startPrice;

    return Container(
      decoration: BoxDecoration(
        color: Colors.black.withValues(alpha: 0.6),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: Colors.white.withValues(alpha: 0.08)),
      ),
      padding: const EdgeInsets.all(10),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          // ── Ürün satırı ───────────────────────────────────────────────────
          LivePressBtn(
            onTap: onShowListing,
            child: Row(
              children: [
                // Çekiç ikonu (ürün görseli yerine placeholder)
                Container(
                  width: 52,
                  height: 52,
                  decoration: BoxDecoration(
                    color: Colors.white.withValues(alpha: 0.07),
                    borderRadius: BorderRadius.circular(8),
                    border: Border.all(color: Colors.white.withValues(alpha: 0.12)),
                  ),
                  child: const Icon(
                    Icons.gavel_rounded,
                    color: Colors.white38,
                    size: 28,
                  ),
                ),
                const SizedBox(width: 10),
                // Sol: ürün adı + fiyat
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      if (state.itemName != null)
                        Text(
                          state.itemName!,
                          style: const TextStyle(
                            color: Colors.white,
                            fontSize: 13,
                            fontWeight: FontWeight.w700,
                          ),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                      const SizedBox(height: 2),
                      if (price != null)
                        Text(
                          '₺ ${fmt(price)}',
                          style: TextStyle(
                            color: hasBid
                                ? const Color(0xFF4ADE80)
                                : Colors.white54,
                            fontSize: 15,
                            fontWeight: FontWeight.w800,
                          ),
                        ),
                      if (hasBid && state.currentBidder != null)
                        Text(
                          '@${state.currentBidder}',
                          style: const TextStyle(
                            color: Colors.white54,
                            fontSize: 11,
                          ),
                        ),
                    ],
                  ),
                ),
                // Sağ: durum rozeti + teklif sayısı
                Column(
                  crossAxisAlignment: CrossAxisAlignment.end,
                  children: [
                    _AuctionStatusBadge(state: state),
                    const SizedBox(height: 4),
                    Text(
                      loc.t('auctionBidCount', {'count': state.bidCount.toString()}),
                      style: const TextStyle(color: Colors.white54, fontSize: 11),
                    ),
                  ],
                ),
                if (onShowListing != null) ...[
                  const SizedBox(width: 4),
                  const Icon(Icons.expand_more, color: Colors.white38, size: 16),
                ],
              ],
            ),
          ),

          // ── Durum banner'ları ─────────────────────────────────────────────
          if (state.isPaused)
            _AuctionBanner(
              text: loc.t('auctionStatusPaused'),
              color: const Color(0xFFF59E0B),
            ),
          if (state.isPending)
            _AuctionBanner(
              text: '⚡ ${loc.t('auctionStatusPending')}',
              color: const Color(0xFFF97316),
            ),

          const SizedBox(height: 8),

          // ── Aksiyon butonları ─────────────────────────────────────────────
          Row(
            children: [
              if (state.isPending) ...[
                _AuctionHostBtn(
                  label: loc.t('auctionBuyNowRejectInline'),
                  color: const Color(0xFFEF4444),
                  onTap: onRejectBuyItNow,
                ),
                const SizedBox(width: 6),
                _AuctionHostBtn(
                  label: loc.t('auctionBuyNowAcceptInline'),
                  color: const Color(0xFF10B981),
                  onTap: onAcceptBuyItNow,
                ),
              ] else ...[
                if (state.isActive)
                  _AuctionHostBtn(
                    label: loc.t('auctionPauseBtn'),
                    color: const Color(0xFFF59E0B),
                    onTap: onPause,
                  ),
                if (state.isPaused)
                  _AuctionHostBtn(
                    label: loc.t('auctionResumeBtn'),
                    color: const Color(0xFF10B981),
                    onTap: onResume,
                  ),
                if (hasBid) ...[
                  const SizedBox(width: 6),
                  _AuctionHostBtn(
                    label: loc.t('auctionAcceptBtn'),
                    color: const Color(0xFF10B981),
                    onTap: onAcceptBid,
                  ),
                ],
                const SizedBox(width: 6),
                _AuctionHostBtn(
                  label: loc.t('auctionEndBtn'),
                  color: const Color(0xFFEF4444),
                  onTap: onEnd,
                ),
              ],
            ],
          ),
        ],
      ),
    );
  }
}

// ── Host Aksiyon Butonu ────────────────────────────────────────────────────

class _AuctionHostBtn extends StatelessWidget {
  final String label;
  final Color color;
  final VoidCallback onTap;

  const _AuctionHostBtn({
    required this.label,
    required this.color,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    return Expanded(
      child: LivePressBtn(
        onTap: onTap,
        child: Container(
          padding: const EdgeInsets.symmetric(vertical: 8),
          decoration: BoxDecoration(
            color: color.withValues(alpha: 0.85),
            borderRadius: BorderRadius.circular(8),
          ),
          child: Text(
            label,
            style: const TextStyle(
              color: Colors.white,
              fontSize: 11,
              fontWeight: FontWeight.w700,
            ),
            textAlign: TextAlign.center,
          ),
        ),
      ),
    );
  }
}

// ── Açık Artırma Banner ────────────────────────────────────────────────────

class _AuctionBanner extends StatelessWidget {
  final String text;
  final Color color;

  const _AuctionBanner({required this.text, required this.color});

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.symmetric(vertical: 6),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.2),
        borderRadius: BorderRadius.circular(8),
      ),
      child: Center(
        child: Text(
          text,
          style: TextStyle(
            color: color,
            fontSize: 13,
            fontWeight: FontWeight.w700,
          ),
        ),
      ),
    );
  }
}

// ── Açık artırma durum rozeti ──────────────────────────────────────────────

class _AuctionStatusBadge extends ConsumerWidget {
  final AuctionState state;
  const _AuctionStatusBadge({required this.state});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final loc = ref.watch(localizationProvider);
    final (label, color, icon) = switch (state.status) {
      'active' => (
        loc.t("auctionStatusActive"),
        const Color(0xFF10B981),
        Icons.circle,
      ),
      'paused' => (
        loc.t("auctionStatusPaused"),
        const Color(0xFFF59E0B),
        Icons.pause_circle,
      ),
      'ended' => (
        loc.t("auctionStatusEnded"),
        const Color(0xFFEF4444),
        Icons.stop_circle_outlined,
      ),
      'buy_it_now_pending' => (
        loc.t("auctionStatusPending"),
        const Color(0xFFF97316),
        Icons.hourglass_top,
      ),
      _ => (
        loc.t("auctionStatusIdle"),
        const Color(0xFF475569),
        Icons.radio_button_unchecked,
      ),
    };

    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(icon, color: color, size: 10),
        const SizedBox(width: 5),
        Text(
          label,
          style: TextStyle(
            color: color,
            fontSize: 11,
            fontWeight: FontWeight.w700,
            letterSpacing: 0.4,
          ),
        ),
      ],
    );
  }
}

// ── Bid Blocked Bottom Sheet ───────────────────────────────────────────────
class _BidBlockedSheet extends ConsumerWidget {
  final String title;
  final String body;
  final String actionLabel;
  final VoidCallback onAction;
  final bool showDismiss;
  final String dismissLabel;

  const _BidBlockedSheet({
    required this.title,
    required this.body,
    required this.actionLabel,
    required this.onAction,
    this.showDismiss = false,
    this.dismissLabel = 'Anladım',
  });

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;

    return Container(
      decoration: BoxDecoration(
        color: isDark ? const Color(0xFF1E293B) : Colors.white,
        borderRadius: const BorderRadius.vertical(top: Radius.circular(24)),
      ),
      padding: EdgeInsetsDirectional.fromSTEB(
        24, 12, 24, MediaQuery.of(context).viewInsets.bottom + 32,
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          // Drag handle
          Container(
            width: 40,
            height: 4,
            decoration: BoxDecoration(
              color: isDark ? Colors.white24 : Colors.black12,
              borderRadius: BorderRadius.circular(2),
            ),
          ),
          const SizedBox(height: 24),
          // İkon
          Container(
            width: 56,
            height: 56,
            decoration: BoxDecoration(
              color: const Color(0xFF1E40AF).withValues(alpha: 0.12),
              shape: BoxShape.circle,
            ),
            child: const Icon(
              Icons.shield_outlined,
              color: Color(0xFF3B82F6),
              size: 28,
            ),
          ),
          const SizedBox(height: 16),
          // Başlık
          Text(
            title,
            style: theme.textTheme.titleMedium?.copyWith(
              fontWeight: FontWeight.w700,
              color: isDark ? Colors.white : const Color(0xFF0F172A),
            ),
            textAlign: TextAlign.center,
          ),
          const SizedBox(height: 10),
          // Açıklama
          Text(
            body,
            style: theme.textTheme.bodyMedium?.copyWith(
              color: isDark ? Colors.white60 : const Color(0xFF64748B),
              height: 1.5,
            ),
            textAlign: TextAlign.center,
          ),
          const SizedBox(height: 28),
          // Ana buton
          SizedBox(
            width: double.infinity,
            child: FilledButton(
              onPressed: onAction,
              style: FilledButton.styleFrom(
                backgroundColor: const Color(0xFF3B82F6),
                padding: const EdgeInsets.symmetric(vertical: 14),
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(12),
                ),
              ),
              child: Text(
                actionLabel,
                style: const TextStyle(
                  fontWeight: FontWeight.w600,
                  fontSize: 15,
                ),
              ),
            ),
          ),
          // İkincil "Anladım" — sadece verify case'de göster
          if (showDismiss) ...[
            const SizedBox(height: 10),
            TextButton(
              onPressed: () => Navigator.pop(context),
              child: Text(
                dismissLabel,
                style: TextStyle(
                  color: isDark ? Colors.white38 : const Color(0xFF94A3B8),
                  fontSize: 14,
                ),
              ),
            ),
          ],
        ],
      ),
    );
  }
}
