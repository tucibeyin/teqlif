// ignore_for_file: use_build_context_synchronously
import 'dart:async';
import 'dart:convert';
import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/material.dart';
import 'package:video_player/video_player.dart';
import 'package:chewie/chewie.dart';
import 'package:flutter/services.dart';
import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:http/http.dart' as http;
import 'retargeting_screen.dart';
import '../core/user_tier.dart';
import 'direct_sale_detail_screen.dart';
import 'sale_detail_screen.dart';
import 'package:teqlif/core/network/api_client.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../services/analytics_service.dart';
import '../services/image_cache_manager.dart';
import '../services/share_service.dart';
import '../config/app_colors.dart';
import '../config/theme.dart';
import '../models/listing_offer.dart';
import '../services/wallet_service.dart';
import '../services/category_service.dart';
import '../services/listing_service.dart';
import '../services/storage_service.dart';
import '../widgets/shimmer_loading.dart';
import '../services/auth_service.dart';
import 'profile_screen.dart';
import 'public_profile_screen.dart';
import 'edit_listing_screen.dart';
import 'messages_screen.dart';
import '../services/localization_service.dart';
import '../providers/listing_detail_provider.dart';
import '../models/enums.dart';
import '../models/mass_notif_eligibility.dart';
import 'ad_report_screen.dart';
import '../utils/listing_fields.dart';
import '../utils/number_formatter.dart';

import '../ui_library/components/overlays/teq_snackbar.dart';
import '../ui_library/components/overlays/teq_dialog.dart';
import '../ui_library/components/overlays/credit_gate_sheet.dart';
import '../ui_library/components/inputs/teq_text_field.dart';
import '../ui_library/components/buttons/teq_button.dart';
import '../ui_library/components/buttons/teq_async_button.dart';
import '../ui_library/components/badges/tier_crown_badge.dart';
import '../models/credit_gate_data.dart';
import '../core/event_bus.dart';
import '../services/cache_service.dart';

class ListingDetailScreen extends ConsumerStatefulWidget {
  final Map<String, dynamic> listing;
  const ListingDetailScreen({super.key, required this.listing});

  @override
  ConsumerState<ListingDetailScreen> createState() =>
      _ListingDetailScreenState();
}

class _ListingDetailScreenState extends ConsumerState<ListingDetailScreen>
    with SingleTickerProviderStateMixin {
  int _currentImg = 0;
  late final PageController _pageCtrl;
  List<String> _images = [];
  int? _myUserId;
  bool _isMyIdLoading = true;

  bool get _isActive {
    final id = widget.listing['id'] as int?;
    if (id == null) return true;
    return ref.watch(listingDetailProvider(id)).canReceiveOffers;
  }

  bool get _isPassive {
    final id = widget.listing['id'] as int?;
    if (id == null) return false;
    return ref.watch(listingDetailProvider(id)).isPassive;
  }

  bool get _isSold {
    final id = widget.listing['id'] as int?;
    final fallback = (widget.listing['status'] as String?) == 'sold';
    if (id == null) return fallback;
    final prov = ref.watch(listingDetailProvider(id));
    if (!prov.isInitialized) return fallback;
    return prov.isSold;
  }

  bool get _isListingInitialized {
    final id = widget.listing['id'] as int?;
    if (id == null) return true;
    return ref.watch(listingDetailProvider(id)).isInitialized;
  }

  int? _campaignId;

  // Toplu Kitle Bildirimi — cooldown ve sending state'i ListingDetailNotifier'da yönetilir.

  // Scroll depth tracking
  late final ScrollController _scrollCtrl;
  double _maxScrollDepth = 0.0; // 0.0–1.0

  // Video player
  String? _videoUrl;
  VideoPlayerController? _videoCtrl;
  ChewieController? _chewieCtrl;
  bool _videoInitialized = false;

  // Beğeni ve Favori reaktif state'i — tek kaynak: listingDetailProvider
  bool get _isLiked {
    final id = widget.listing['id'] as int?;
    if (id == null) return widget.listing['is_liked'] as bool? ?? false;
    return ref.watch(listingDetailProvider(id)).isLiked;
  }

  int get _likesCount {
    final id = widget.listing['id'] as int?;
    if (id == null) return widget.listing['likes_count'] as int? ?? 0;
    return ref.watch(listingDetailProvider(id)).likesCount;
  }

  bool get _isFavorited => _isLiked;
  bool _heartVisible = false;
  AnimationController? _heartAnimCtrl;

  // Pasif ilan göz butonu pulse animasyonu
  late AnimationController _eyePulseCtrl;
  late Animation<double> _eyePulseAnim;

  // Teklif state'i
  final _offersNotifier = ValueNotifier<List<ListingOffer>>([]);
  bool _offersLoading = true;
  bool _offerSubmitting = false;
  bool _isLoggedIn = false; // token var mı (form gösterimi için)
  final _offerCtrl = TextEditingController();
  bool _offerFieldTouched = false; // teklif yazılıp submit edilmeden çıkıldı mı
  double? _offerTypedAmount;

  // Dwell süresi ölçümü
  late final DateTime _enteredAt;

  // CACHE-23: WS invalidasyon aboneliği — açıkken anlık re-fetch tetikler.
  StreamSubscription<int>? _invalidationSub;

  // dispose() içinde ref geçersiz olduğundan önceden kaydedilir.
  late AnalyticsService _analyticsService;

  // Galeri + video analytics
  int _maxPhotoReached = 0;

  List<Map<String, dynamic>> _similarListings = [];

  @override
  void initState() {
    super.initState();
    _analyticsService = ref.read(analyticsServiceProvider);
    _enteredAt = DateTime.now();
    _pageCtrl = PageController();
    final imgs = widget.listing['image_urls'] as List? ?? [];
    _images = imgs.cast<String>().map((u) => ref.read(apiClientProvider).imgUrl(u)).toList();
    if (_images.isEmpty && widget.listing['image_url'] != null) {
      _images.add(ref.read(apiClientProvider).imgUrl(widget.listing['image_url'] as String));
    }

    // StateNotifier build döngüsü içinde state değişikliğine izin vermez.
    // isInitialized=false default'u first-frame flash'ı zaten önler; microtask güvenli.
    final listingId = widget.listing['id'] as int?;
    if (listingId != null) {
      Future.microtask(() {
        if (mounted) {
          ref.read(listingDetailProvider(listingId).notifier).initFromData(widget.listing);
        }
      });
    }

    _eyePulseCtrl = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 700),
    );
    _eyePulseAnim = Tween<double>(begin: 0.5, end: 1.0).animate(
      CurvedAnimation(parent: _eyePulseCtrl, curve: Curves.easeInOut),
    );
    // İlk frame'den sonra pasifse animasyonu başlat
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && !_isActive) _eyePulseCtrl.repeat(reverse: true);
    });

    _videoUrl = widget.listing['video_url'] as String?;
    _campaignId = widget.listing['campaign_id'] as int?;
    if (_videoUrl != null) {
      _videoCtrl = VideoPlayerController.networkUrl(
        Uri.parse(ref.read(apiClientProvider).imgUrl(_videoUrl!)),
      );
      _videoCtrl!.initialize().then((_) {
        if (!mounted || !context.mounted) return;
        _chewieCtrl = ChewieController(
          videoPlayerController: _videoCtrl!,
          autoPlay: widget.listing['is_highlight'] == true,
          looping: widget.listing['is_highlight'] == true,
          allowFullScreen: true,
          allowMuting: true,
          showControls: true,
        );
        setState(() => _videoInitialized = true);
      });
    }
    _scrollCtrl = ScrollController()
      ..addListener(() {
        final pos = _scrollCtrl.position;
        if (pos.maxScrollExtent > 0) {
          final depth = (pos.pixels / pos.maxScrollExtent).clamp(0.0, 1.0);
          if (depth > _maxScrollDepth) _maxScrollDepth = depth;
        }
      });
    _loadMyId();
    _refreshListingData();
    // CACHE-23: entity_listing invalidasyon stream — backend push gelince re-fetch.
    final myId = widget.listing['id'] as int?;
    _invalidationSub = CacheService.listingInvalidated.listen((invalidatedId) {
      if (invalidatedId == myId && mounted) _refreshListingData();
    });
    _loadOffers();
    _loadSimilarListings();
  }

  Future<void> _loadMyId() async {
    final info = await StorageService.getUserInfo();
    final token = await StorageService.getToken();
    if (!mounted || !context.mounted) return;

    // Token varlığını hemen form gösterimi için kaydet
    if (token != null && !_isLoggedIn) {
      setState(() => _isLoggedIn = true);
    }

    int? userId = info?['id'] as int?;

    // Fallback: SharedPreferences'ta id yoksa ama token varsa backend'den çek
    if (userId == null && token != null) {
      try {
        final user = await ref.read(authServiceProvider).me();
        await StorageService.saveUserInfo(
          id: user.id,
          email: user.email,
          username: user.username,
          fullName: user.fullName,
          userType: user.userType,
          onboardingCompleted: user.onboardingCompleted,
          isVerified: user.isVerified,
          phoneVerified: user.phoneVerified,
        );
        userId = user.id;
      } catch (_) {}
    }

    if (!mounted || !context.mounted) return;
    setState(() {
      _myUserId = userId;
      _isMyIdLoading = false;
    });
    if (token != null && _myUserId != null) {
      final listingUserId = (widget.listing['user'] as Map?)?['id'];
      if (listingUserId != _myUserId) {
        _recordView(token);
      } else {
        // İlanın sahibiyiz — bildirim cooldown'unu yükle
        final listingId = widget.listing['id'] as int?;
        if (listingId != null) {
          _loadNotificationCooldown(listingId);
        }
      }
    }
  }

  Future<void> _loadNotificationCooldown(int listingId) async {
    final secs = await ref.read(analyticsServiceProvider).getNotificationCooldown(listingId);
    if (!mounted) return;
    ref.read(listingDetailProvider(listingId).notifier).startCooldown(secs);
  }

  String _formatCooldown(int totalSeconds) {
    final loc = ref.read(localizationProvider);
    if (totalSeconds >= 3600) {
      return loc.t("massNotifCooldownHours", {"hours": (totalSeconds ~/ 3600).toString(), "min": ((totalSeconds % 3600) ~/ 60).toString()});
    } else if (totalSeconds >= 60) {
      return loc.t("massNotifCooldownMinutes", {"min": (totalSeconds ~/ 60).toString()});
    } else {
      return loc.t("massNotifCooldownSeconds", {"sec": totalSeconds.toString()});
    }
  }

  Future<void> _recordView(String token) async {
    final id = widget.listing['id'];
    if (id == null) return;
    try {
      await http.post(
        Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/listings/$id/view'),
        headers: {'Authorization': 'Bearer $token'},
      );
    } catch (_) {}
  }

  Future<void> _refreshListingData() async {
    final id = widget.listing['id'] as int?;
    if (id == null) return;
    try {
      final data = await ref.read(listingServiceProvider).getListingById(id);
      if (data != null && mounted) {
        // Entity cache write-back — feed card'ı da güncel kalır.
        ref.read(cacheServiceProvider).saveEntity(
          'listing', id, data,
          ttl: const Duration(hours: 24),
        );

        // Galeri: taze image_urls listesini yeniden kur.
        final imgs = data['image_urls'] as List? ?? [];
        final newImages = imgs
            .cast<String>()
            .map((u) => ref.read(apiClientProvider).imgUrl(u))
            .toList();
        if (newImages.isEmpty) {
          final fallback = data['image_url'] ?? widget.listing['image_url'];
          if (fallback != null) {
            newImages.add(ref.read(apiClientProvider).imgUrl(fallback as String));
          }
        }

        // Video: URL değiştiyse veya ilk kez geldiyse player'ı yeniden başlat.
        final newVideoUrl = data['video_url'] as String?;
        final videoChanged = newVideoUrl != null && newVideoUrl != _videoUrl;

        setState(() {
          widget.listing.addAll(data);
          _campaignId = data['campaign_id'] as int? ?? _campaignId;
          if (newImages.isNotEmpty) {
            _images = newImages;
            // Galeri büyüdüğünde/yenilendiğinde index sınır dışı kalmasın.
            if (_currentImg >= newImages.length) _currentImg = 0;
          }
          if (videoChanged) {
            _videoUrl = newVideoUrl;
            _videoInitialized = false;
          }
        });

        // Video controller async init — setState dışında.
        if (videoChanged && mounted) {
          _videoCtrl?.dispose();
          _chewieCtrl?.dispose();
          _videoCtrl = null;
          _chewieCtrl = null;
          final ctrl = VideoPlayerController.networkUrl(
            Uri.parse(ref.read(apiClientProvider).imgUrl(newVideoUrl!)),
          );
          _videoCtrl = ctrl;
          await ctrl.initialize();
          if (!mounted || !context.mounted) return;
          _chewieCtrl = ChewieController(
            videoPlayerController: ctrl,
            autoPlay: false,
            looping: false,
            allowFullScreen: true,
            allowMuting: true,
            showControls: true,
          );
          setState(() => _videoInitialized = true);
        }

        // ViewModel'e delege et — toggle uçarken like/count ezme guard ViewModel'de.
        ref.read(listingDetailProvider(id).notifier).initFromData(data);
      }
    } catch (_) {}
  }

  Future<void> _toggleLike() async {
    final listingId = widget.listing['id'] as int?;
    if (listingId == null) return;
    // Guard: ViewModel içinde — çift tap ve uçuştaki istek korunur
    if (ref.read(listingDetailProvider(listingId)).likingInProgress) return;
    HapticFeedback.lightImpact();
    final rawPrice = widget.listing['price'];
    final pricePoint = rawPrice != null ? (rawPrice as num).toDouble() : null;
    try {
      await ref.read(listingDetailProvider(listingId).notifier).toggleLike();
      if (!mounted || !context.mounted) return;
      final newState = ref.read(listingDetailProvider(listingId));
      // widget.listing güncel tut (sub-widget uyumu için)
      widget.listing['is_liked'] = newState.isLiked;
      widget.listing['likes_count'] = newState.likesCount;
      ref.read(analyticsServiceProvider).logInteraction(
        itemId: listingId,
        itemType: 'listing',
        interactionType: newState.isLiked ? 'listing_like' : 'listing_unlike',
        pricePoint: pricePoint,
        subcategory: widget.listing['subcategory'] as String? ?? '',
      );
    } catch (_) {
      // ViewModel revert yaptı; widget.listing'i ViewModel'le senkronize et
      if (mounted) {
        final revertedState = ref.read(listingDetailProvider(listingId));
        widget.listing['is_liked'] = revertedState.isLiked;
        widget.listing['likes_count'] = revertedState.likesCount;
      }
    }
  }

  /// Galeriye çift tıklandığında büyüyüp kaybolan kalp animasyonu oynatır.
  /// Henüz beğenilmemişse otomatik olarak beğenir.
  Future<void> _triggerHeartAnimation() async {
    final id = widget.listing['id'] as int?;
    final alreadyLiked = id != null
        ? ref.read(listingDetailProvider(id)).isLiked
        : (widget.listing['is_liked'] as bool? ?? false);
    if (!alreadyLiked) _toggleLike();
    _heartAnimCtrl?.stop();
    _heartAnimCtrl?.dispose();
    _heartAnimCtrl = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 900),
    );
    if (!mounted || !context.mounted) return;
    setState(() => _heartVisible = true);
    try {
      await _heartAnimCtrl!.forward();
    } catch (_) {}
    if (mounted && context.mounted) setState(() => _heartVisible = false);
    _heartAnimCtrl?.dispose();
    _heartAnimCtrl = null;
  }

  Future<void> _toggleFavorite() async {
    return _toggleLike();
  }

  Future<void> _toggleActive() async {
    if (!mounted || !context.mounted) return;
    final loc = ref.read(localizationProvider);
    final id = widget.listing['id'] as int;

    final costData = await ref.read(listingServiceProvider).getReactivationCost(id);
    if (!mounted || !context.mounted) return;

    final isPremium = UserTier.hasSubscription(costData?['user_type'] as String? ?? UserTier.standard);
    final remaining = costData?['free_remaining'] as int? ?? 0;
    final cost = costData?['cost'] as int? ?? 10;
    final balance = costData?['balance'] as int? ?? 0;
    final canAfford = costData?['can_afford'] as bool? ?? false;
    final withinWindow = costData?['within_window'] as bool? ?? false;

    if (_isActive) {
      // Aktif → Pasif
      if (!withinWindow) {
        final hintText = (isPremium && remaining > 0)
            ? loc.t("listingDeactivateFreeCreditHint")
            : loc.t("listingDeactivateCostHint", {"cost": cost.toString()});

        final confirm = await TeqDialog.show<bool>(
          context: context,
          title: loc.t("listingDeactivateTitle"),
          message: '${loc.t("listingDeactivateWarning")}\n\n$hintText',
          primaryButtonText: loc.t("listingDeactivateConfirm"),
          onPrimaryPressed: () => Navigator.pop(context, true),
          secondaryButtonText: loc.t("btnDismiss"),
          onSecondaryPressed: () => Navigator.pop(context, false),
          isDestructive: true,
        );
        if (confirm != true) return;
      }
    } else {
      // Pasif → Aktif
      if (!withinWindow) {
        if (!canAfford) {
          await TeqDialog.show<void>(
            context: context,
            title: loc.t("listingReactivateTitle"),
            message: loc.t("listingReactivateInsufficientBalance"),
            primaryButtonText: loc.t("btnDismiss"),
            onPrimaryPressed: () => Navigator.pop(context),
          );
          return;
        }

        String subtitle;
        if (isPremium && remaining > 0) {
          subtitle = loc.t("listingReactivateFreeCredit", {"remaining": remaining.toString()});
        } else if (isPremium) {
          subtitle = loc.t("listingReactivatePaidPro", {"cost": cost.toString()});
        } else {
          subtitle = loc.t("listingReactivatePaidNormal", {"cost": cost.toString(), "balance": balance.toString()});
        }
        if (!isPremium) subtitle += '\n\n${loc.t("listingReactivateProUpsell")}';

        final confirm = await TeqDialog.show<bool>(
          context: context,
          title: loc.t("listingReactivateTitle"),
          message: subtitle,
          primaryButtonText: loc.t("listingReactivateConfirm"),
          onPrimaryPressed: () => Navigator.pop(context, true),
          secondaryButtonText: loc.t("btnDismiss"),
          onSecondaryPressed: () => Navigator.pop(context, false),
        );
        if (confirm != true) return;
      }
    }

    final token = await StorageService.getToken();
    if (token == null) return;
    try {
      final resp = await ref.read(listingServiceProvider).toggleStatus(id);
      if (resp['statusCode'] == 200 && mounted) {
        final data = resp['body'] as Map<String, dynamic>;
        final newStatus = data['status'] as String? ?? 'active';
        final newActive = newStatus == 'active';
        ref
            .read(listingDetailProvider(id).notifier)
            .setStatus(
              newActive ? ListingStatus.active : ListingStatus.passive,
            );
        TeqSnackBar.show(message: newActive ? loc.t("listingActivated") : loc.t("listingDeactivated"),
          type: TeqSnackBarType.success,
        );
        eventBus.fire(ListingStatusChangedEvent(listingId: id, isActive: newActive));
        if (newActive) eventBus.fire(const CreditsChangedEvent());
      } else if (resp['statusCode'] == 402 && mounted) {
        TeqSnackBar.show(message: loc.t("listingReactivateInsufficientBalance"), type: TeqSnackBarType.error);
      }
    } catch (_) {}
  }

  @override
  void dispose() {
    final durationSec = DateTime.now()
        .difference(_enteredAt)
        .inSeconds
        .toDouble();
    final listingId = widget.listing['id'] as int?;
    final rawPrice = widget.listing['price'];
    final pricePoint = rawPrice != null ? (rawPrice as num).toDouble() : null;
    if (listingId != null && durationSec >= 2) {
      _analyticsService.logInteraction(
        itemId: listingId,
        itemType: 'listing',
        interactionType: 'view',
        durationSeconds: durationSec,
        pricePoint: pricePoint,
        subcategory: widget.listing['subcategory'] as String? ?? '',
      );
    }
    // Detail dwell: kullanıcı 30+ saniye harcadıysa güçlü ilgi sinyali
    if (listingId != null && durationSec >= 30) {
      _analyticsService.logInteraction(
        itemId: listingId,
        itemType: 'listing',
        interactionType: 'detail_dwell',
        durationSeconds: durationSec,
        pricePoint: pricePoint,
        subcategory: widget.listing['subcategory'] as String? ?? '',
      );
    }
    // Photo swipe depth
    if (listingId != null && _maxPhotoReached > 0) {
      _analyticsService.logInteraction(
        itemId: listingId,
        itemType: 'listing',
        interactionType: 'listing_photo_swipe',
        durationSeconds: _maxPhotoReached.toDouble(),
        subcategory: widget.listing['subcategory'] as String? ?? '',
      );
    }
    // Scroll depth
    if (listingId != null && _maxScrollDepth > 0.1) {
      _analyticsService.logInteraction(
        itemId: listingId,
        itemType: 'listing',
        interactionType: 'listing_scroll_depth',
        durationSeconds: _maxScrollDepth,
        subcategory: widget.listing['subcategory'] as String? ?? '',
      );
    }
    _scrollCtrl.dispose();
    // Video completion
    if (listingId != null && _videoCtrl != null && _videoInitialized) {
      final dur = _videoCtrl!.value.duration.inMilliseconds;
      if (dur > 0) {
        final pos = _videoCtrl!.value.position.inMilliseconds;
        final pct = (pos / dur).clamp(0.0, 1.0);
        if (pct > 0.01) {
          _analyticsService.logInteraction(
            itemId: listingId,
            itemType: 'listing',
            interactionType: 'listing_video_watch',
            durationSeconds: pct,
            subcategory: widget.listing['subcategory'] as String? ?? '',
          );
        }
      }
    }
    _eyePulseCtrl.dispose();
    _heartAnimCtrl?.stop();
    _heartAnimCtrl?.dispose();
    _chewieCtrl?.dispose();
    _videoCtrl?.dispose();
    _pageCtrl.dispose();
    if (_offerFieldTouched) {
      final id = widget.listing['id'] as int?;
      if (id != null) {
        _analyticsService.logInteraction(
          itemId: id,
          itemType: 'listing',
          interactionType: 'bid_hesitation',
          pricePoint: _offerTypedAmount,
          subcategory: widget.listing['subcategory'] as String? ?? '',
        );
      }
    }
    _offerCtrl.dispose();
    _offersNotifier.dispose();
    _invalidationSub?.cancel();
    super.dispose();
  }

  String _fmt(dynamic price) {
    if (price == null) return ref.read(localizationProvider).t("listingPriceNotSet");
    return TeqNumberFormatter.format(price, fieldKey: 'price', unit: '₺');
  }

  // Noktalı formatı silerek double parse eder: "1.234" → 1234.0
  double? _parseFormattedPrice(String text) =>
      TeqNumberFormatter.parse(text)?.toDouble();

  Future<void> _loadOffers() async {
    final id = widget.listing['id'] as int;
    try {
      final offers = await ref.read(listingServiceProvider).getOffers(id);
      if (!mounted || !context.mounted) return;
      _offersNotifier.value = offers;
    } finally {
      if (mounted && context.mounted) setState(() => _offersLoading = false);
    }
  }

  Future<void> _loadSimilarListings() async {
    final lid = widget.listing['id'];
    if (lid == null) return;
    try {
      final token = await StorageService.getToken();
      final headers = <String, String>{};
      if (token != null) headers['Authorization'] = 'Bearer $token';
      final resp = await http
          .get(Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/listings/$lid/similar'), headers: headers)
          .timeout(const Duration(seconds: 8));
      if (resp.statusCode == 200 && mounted) {
        final data = jsonDecode(resp.body) as List;
        setState(() => _similarListings = data.cast<Map<String, dynamic>>());
      }
    } catch (_) {}
  }

  Future<void> _placeOffer() async {
    final loc = ref.read(localizationProvider);
    final amount = _parseFormattedPrice(_offerCtrl.text);
    if (amount == null || amount <= 0) {
      TeqSnackBar.show(message: loc.t("offerInvalidAmount"), type: TeqSnackBarType.warning);
      return;
    }
    setState(() => _offerSubmitting = true);
    try {
      final id = widget.listing['id'] as int;
      await ref.read(listingServiceProvider).placeOffer(id, amount);
      if (!mounted || !context.mounted) return;
      _offerCtrl.clear();
      _offerFieldTouched = false;
      _offerTypedAmount = null;
      ref.read(analyticsServiceProvider).logInteraction(
        itemId: id,
        itemType: 'listing',
        interactionType: 'listing_offer_submit',
        pricePoint: amount.toDouble(),
        subcategory: widget.listing['subcategory'] as String? ?? '',
      );
      TeqSnackBar.show(message: loc.t("offerSuccess"), type: TeqSnackBarType.success);
      final offers = await ref.read(listingServiceProvider).getOffers(id);
      if (mounted && context.mounted) _offersNotifier.value = offers;
    } catch (e) {
      if (!mounted || !context.mounted) return;
      final msg = e.toString().replaceFirst('Exception: ', '');
      TeqSnackBar.show(message: msg.isNotEmpty ? msg : loc.t("offerError"), type: TeqSnackBarType.error);
    } finally {
      if (mounted && context.mounted) setState(() => _offerSubmitting = false);
    }
  }

  String _timeAgo(DateTime dt) {
    final diff = DateTime.now().difference(dt);
    final loc = ref.read(localizationProvider);
    if (diff.inSeconds < 60) return loc.t("timeJustNow");
    if (diff.inMinutes < 60) return loc.t("timeMinAgo", {"n": diff.inMinutes.toString()});
    if (diff.inHours < 24) return loc.t("timeHoursAgo", {"n": diff.inHours.toString()});
    return loc.t("timeDaysAgo", {"n": diff.inDays.toString()});
  }

  void _goToProfile() {
    final user = widget.listing['user'] as Map<String, dynamic>?;
    if (user == null) return;
    final sellerId = user['id'] as int?;
    if (sellerId != null && sellerId != _myUserId) {
      ref.read(analyticsServiceProvider).logInteraction(
        itemId: widget.listing['id'] as int? ?? 0,
        itemType: 'listing',
        interactionType: 'listing_profile_tap',
        metadata: {'seller_id': sellerId},
        subcategory: widget.listing['subcategory'] as String? ?? '',
      );
    }
    // Kendi ilanıysa kendi profil ekranına git (loop'u önle)
    if (_myUserId != null && user['id'] == _myUserId) {
      Navigator.push(
        context,
        MaterialPageRoute(builder: (_) => const ProfileScreen()),
      );
      return;
    }
    Navigator.push(
      context,
      MaterialPageRoute(
        builder: (_) => PublicProfileScreen(
          username: user['username'] as String,
          userId: user['id'] as int?,
        ),
      ),
    );
  }

  void _openChat() async {
    final user = widget.listing['user'] as Map<String, dynamic>?;
    if (user == null) return;
    final otherId = user['id'] as int?;
    if (otherId == null) return;
    final loc = ref.read(localizationProvider);

    if (_myUserId == null) {
      TeqSnackBar.show(message: loc.t("listingMsgLoginRequired"), type: TeqSnackBarType.warning);
      return;
    }
    if (_myUserId == otherId) {
      TeqSnackBar.show(message: loc.t("listingMsgOwnListing"), type: TeqSnackBarType.warning);
      return;
    }

    ref.read(analyticsServiceProvider).logInteraction(
      itemId: widget.listing['id'] as int? ?? 0,
      itemType: 'listing',
      interactionType: 'listing_chat_open',
      metadata: {'seller_id': otherId},
      subcategory: widget.listing['subcategory'] as String? ?? '',
    );
    Navigator.push(
      context,
      MaterialPageRoute(
        builder: (_) => DirectChatScreen(
          otherUserId: otherId,
          displayName:
              user['full_name'] as String? ?? user['username'] as String? ?? '',
          otherHandle: user['username'] as String? ?? '',
          listingId: widget.listing['id'] as int?,
        ),
      ),
    );
  }

  Future<void> _openSaleDetail(BuildContext context) async {
    final loc = ref.read(localizationProvider);
    final id = widget.listing['id'] as int?;
    if (id == null) return;
    final token = await StorageService.getToken();
    if (token == null) return;
    try {
      final resp = await http.get(
        Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/listings/$id/sale-reference'),
        headers: {'Authorization': 'Bearer $token'},
      );
      if (!mounted || !context.mounted) return;
      if (resp.statusCode == 200) {
        final data = jsonDecode(resp.body) as Map<String, dynamic>;
        final saleType = data['type'] as String?;
        final saleId = (data['id'] as num?)?.toInt();
        if (saleType == 'direct' && saleId != null) {
          Navigator.push(
            context,
            MaterialPageRoute(builder: (_) => DirectSaleDetailScreen(saleId: saleId)),
          );
        } else if (saleType == 'auction') {
          Navigator.push(
            context,
            MaterialPageRoute(builder: (_) => SaleDetailScreen(sale: data)),
          );
        }
      } else {
        TeqSnackBar.show(message: loc.t('errSomethingWentWrong'), type: TeqSnackBarType.error);
      }
    } catch (_) {
      if (mounted && context.mounted) {
        TeqSnackBar.show(message: loc.t('errorConnection'), type: TeqSnackBarType.error);
      }
    }
  }

  void _confirmDelete(BuildContext context) {
    final loc = ref.read(localizationProvider);
    TeqDialog.show(
      context: context,
      title: loc.t("dialogDeleteListingTitle"),
      message: loc.t("listingDeleteConfirmContent"),
      primaryButtonText: loc.t("listingDeleteConfirmYes"),
      onPrimaryPressed: () async {
        Navigator.pop(context);
        await _deleteListing(context);
      },
      secondaryButtonText: loc.t("btnDismiss"),
      onSecondaryPressed: () => Navigator.pop(context),
      isDestructive: true,
    );
  }

  Future<void> _deleteListing(BuildContext context) async {
    final loc = ref.read(localizationProvider);
    final nav = Navigator.of(context);
    final connErr = loc.t("errorConnection");
    final token = await StorageService.getToken();
    if (token == null) return;
    final id = widget.listing['id'];
    try {
      final resp = await http.delete(
        Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/listings/$id'),
        headers: {'Authorization': 'Bearer $token'},
      );
      if (!mounted || !context.mounted) return;
      if (resp.statusCode == 200) {
        nav.pop(true);
      } else {
        final detail =
            jsonDecode(resp.body)['detail'] ??
            ref.read(localizationProvider).t("errSomethingWentWrong") ??
            'Error';
        TeqSnackBar.show(message: detail, type: TeqSnackBarType.error);
      }
    } catch (_) {
      if (mounted && context.mounted) {
        TeqSnackBar.show(message: connErr, type: TeqSnackBarType.error);
      }
    }
  }

  void _openAdReport(BuildContext context) {
    final loc = ref.read(localizationProvider);
    final campaignId = _campaignId;
    if (campaignId == null) return;
    Navigator.push(
      context,
      MaterialPageRoute(
        builder: (_) => AdReportScreen(
          campaignId: campaignId,
          listingTitle:
              widget.listing['title'] as String? ??
              loc.t("lblListingUpper"),
        ),
      ),
    );
  }

  Future<void> _sendMassNotification(BuildContext context) async {
    final loc = ref.read(localizationProvider);
    final listingId = widget.listing['id'] as int;
    final notifier = ref.read(listingDetailProvider(listingId).notifier);

    final result = await CreditGateSheet.show(
      context: context,
      ref: ref,
      feature: CreditFeature.blast,
      listingId: listingId,
      onGoToWallet: () => Navigator.of(context).push(
          MaterialPageRoute(builder: (_) => const WalletScreen())),
    );

    if (!mounted || !context.mounted) return;

    if (result.payload?['cooldown'] == true) {
      final secs = (result.payload?['seconds_remaining'] as num?)?.toInt() ?? 86400;
      notifier.startCooldown(secs);
      TeqSnackBar.show(message: _formatCooldown(secs), type: TeqSnackBarType.warning);
    } else if (result.success) {
      await WalletService.invalidateBalance();
      notifier.startCooldown(86400);
      TeqSnackBar.show(message: loc.t('audienceMassSendSuccess'), type: TeqSnackBarType.success);
    } else if (result.errorKey != null) {
      TeqSnackBar.show(message: loc.t(result.errorKey!), type: TeqSnackBarType.error);
    }
  }

  Future<void> _openMassNotificationReport(BuildContext ctx) async {
    final info = await StorageService.getUserInfo();
    if (!ctx.mounted) return;
    final userType = info?['user_type'] as String? ?? UserTier.standard;
    final listingId = widget.listing['id'] as int?;
    Navigator.push(
      ctx,
      MaterialPageRoute(
        builder: (_) =>
            RetargetingScreen(initialIndex: 1, userType: userType, listingId: listingId),
      ),
    );
  }

  Future<void> _boostListing(BuildContext ctx) async {
    final loc = ref.read(localizationProvider);
    final result = await CreditGateSheet.show(
      context: context,
      ref: ref,
      feature: CreditFeature.boost,
      listingId: widget.listing['id'] as int,
      onGoToWallet: () => Navigator.of(context).push(
          MaterialPageRoute(builder: (_) => const WalletScreen())),
    );

    if (!mounted || !context.mounted) return;

    if (result.success) {
      final wasFree = result.payload?['is_free'] == true;
      await WalletService.invalidateBalance(fireEvent: !wasFree);
      setState(() {
        _campaignId = result.payload?['id'] as int?;
        widget.listing['campaign_id'] = _campaignId;
        widget.listing['is_sponsored'] = true;
      });
      TeqSnackBar.show(
        message: wasFree ? loc.t('boostSuccessFree') : loc.t('boostSuccessPaid'),
        type: TeqSnackBarType.success,
      );
    } else if (result.errorKey != null) {
      TeqSnackBar.show(message: loc.t(result.errorKey!), type: TeqSnackBarType.error);
    }
  }

  void _openReport(BuildContext context) {
    final loc = ref.read(localizationProvider);
    String? selectedReason;
    final noteCtrl = TextEditingController();
    showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setModalState) => Padding(
          padding: EdgeInsets.only(
            left: 20,
            right: 20,
            top: 20,
            bottom: MediaQuery.of(ctx).viewInsets.bottom + 24,
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                '🚩 ${loc.t("listingReportTitle")}',
                style: const TextStyle(
                  fontSize: 16,
                  fontWeight: FontWeight.w700,
                ),
              ),
              const SizedBox(height: 16),
              DropdownButtonFormField<String>(
                key: const Key('listing_detail_report_select_neden'),
                // ignore: deprecated_member_use
                value: selectedReason,
                hint: Text(loc.t("listingReportSelectHint")),
                decoration: InputDecoration(
                  border: OutlineInputBorder(
                    borderRadius: BorderRadius.circular(8),
                  ),
                  contentPadding: const EdgeInsets.symmetric(
                    horizontal: 12,
                    vertical: 10,
                  ),
                ),
                items: [
                  DropdownMenuItem(
                    value: loc.t("listingReportMisleading"),
                    child: Text(loc.t("listingReportMisleading")),
                  ),
                  DropdownMenuItem(
                    value: loc.t("listingReportIllegal"),
                    child: Text(loc.t("listingReportIllegal")),
                  ),
                  DropdownMenuItem(
                    value: loc.t("listingReportSpam"),
                    child: Text(loc.t("listingReportSpam")),
                  ),
                  DropdownMenuItem(
                    value: loc.t("listingReportInappropriate"),
                    child: Text(loc.t("listingReportInappropriate")),
                  ),
                  DropdownMenuItem(
                    value: loc.t("listingReportFraud"),
                    child: Text(loc.t("listingReportFraud")),
                  ),
                ],
                onChanged: (v) => setModalState(() => selectedReason = v),
              ),
              const SizedBox(height: 12),
              TeqTextField(
                key: const Key('listing_detail_report_input_aciklama'),
                controller: noteCtrl,
                maxLines: 3,
                hintText: loc.t("listingReportNoteHint"),
              ),
              const SizedBox(height: 16),
              SizedBox(
                width: double.infinity,
                child: TeqButton(
                  key: const Key('listing_detail_report_btn_gonder'),
                  onPressed: () async {
                    if (selectedReason == null) {
                      TeqSnackBar.show(message: loc.t("listingReportSelectRequired"), type: TeqSnackBarType.warning);
                      return;
                    }
                    final note = noteCtrl.text.trim();
                    final reason =
                        selectedReason! + (note.isNotEmpty ? ': $note' : '');
                    Navigator.pop(ctx);
                    await _submitReport(reason);
                  },
                  text: loc.t("listingReportSubmitBtn"),
                  type: TeqButtonType.primary,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Future<void> _submitReport(String reason) async {
    final token = await StorageService.getToken();
    if (token == null) return;
    final id = widget.listing['id'];
    try {
      final resp = await http.post(
        Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/reports'),
        headers: {
          'Authorization': 'Bearer $token',
          'Content-Type': 'application/json',
        },
        body: jsonEncode({'listing_id': id, 'reason': reason}),
      );
      if (!mounted || !context.mounted) return;
      final loc = ref.read(localizationProvider);
      if (resp.statusCode == 200) {
        TeqSnackBar.show(message: loc.t("listingReportSuccess"), type: TeqSnackBarType.success);
      } else {
        final detail =
            jsonDecode(resp.body)['detail'] ??
            ref.read(localizationProvider).t("errSomethingWentWrong") ??
            'Error';
        TeqSnackBar.show(message: detail, type: TeqSnackBarType.error);
      }
    } catch (_) {
      if (mounted && context.mounted) {
        final loc = ref.read(localizationProvider);
        TeqSnackBar.show(message: loc.t("errorConnection"), type: TeqSnackBarType.error);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final loc = ref.watch(localizationProvider);
    final listing = widget.listing;
    final user = listing['user'] as Map<String, dynamic>?;
    final isMine = _myUserId != null && user?['id'] == _myUserId;

    // autoDispose provider'ı isMine ve _isLoggedIn durumundan bağımsız canlı tut.
    // _isActive/_isPassive/_isListingInitialized getterları koşullu branch'larda çağrılıyor;
    // hiç izleyici olmazsa provider dispose olup isInitialized sıfırlanır.
    final listingDetailId = widget.listing['id'] as int?;
    if (listingDetailId != null) ref.watch(listingDetailProvider(listingDetailId));

    // Göz butonu pulse: pasifken yanıp söner, aktif olunca durur.
    if (listingDetailId != null) {
      ref.listen(listingDetailProvider(listingDetailId), (_, next) {
        if (next.canReceiveOffers) {
          _eyePulseCtrl.stop();
          _eyePulseCtrl.value = 1.0;
        } else if (next.isPassive && !_eyePulseCtrl.isAnimating) {
          _eyePulseCtrl.repeat(reverse: true);
        }
      });
    }

    return Scaffold(
      backgroundColor: AppColors.bg(context),
      appBar: AppBar(
        backgroundColor: AppColors.surface(context),
        foregroundColor: AppColors.textPrimary(context),
        elevation: 0,
        title: Text(
          listing['title'] ?? '',
          style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w600),
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
        ),
        actions: [
          Builder(
            builder: (btnCtx) => IconButton(
              key: const Key('listing_detail_btn_paylasım'),
              icon: const Icon(Icons.share_outlined),
              tooltip: loc.t("btnShare"),
              onPressed: () {
                final id = listing['id'] as int?;
                final box = btnCtx.findRenderObject() as RenderBox?;
                final origin = box == null
                    ? Rect.zero
                    : box.localToGlobal(Offset.zero) & box.size;
                final imageUrl = (_images.isNotEmpty) ? _images.first : null;
                if (id != null) {
                  ref.read(analyticsServiceProvider).logInteraction(
                    itemId: id,
                    itemType: 'listing',
                    interactionType: 'listing_share',
                    subcategory: widget.listing['subcategory'] as String? ?? '',
                  );
                }
                ShareService.show(
                  btnCtx,
                  url: 'https://www.teqlif.com/ilan/$id',
                  text: loc.t("shareListingText", {"title": listing['title'] ?? ''}),
                  imageUrl: imageUrl,
                  origin: origin,
                );
              },
            ),
          ),
          if (isMine) ...[
            if (!_isSold) ...[
              IconButton(
                key: const Key('listing_detail_btn_edit'),
                icon: const Icon(Icons.edit_outlined),
                tooltip: loc.t("editListingTitle"),
                onPressed: () async {
                  final updated = await Navigator.push(
                    context,
                    MaterialPageRoute(
                      builder: (_) => EditListingScreen(listing: listing),
                    ),
                  );
                  if (updated == true) {
                    if (!context.mounted) return;
                    // Reload by pushing loader
                    Navigator.pushReplacement(
                      context,
                      MaterialPageRoute(
                        builder: (_) =>
                            ListingDeepLinkLoader(listingId: listing['id']),
                      ),
                    );
                  }
                },
              ),
              AnimatedBuilder(
                animation: _eyePulseAnim,
                builder: (_, child) => Opacity(
                  opacity: _eyePulseAnim.value,
                  child: child,
                ),
                child: IconButton(
                  key: const Key('listing_detail_btn_aktif_toggle'),
                  icon: Icon(
                    _isActive
                        ? Icons.visibility_off_outlined
                        : Icons.visibility_outlined,
                    color: _isActive ? const Color(0xFF6B7280) : kPrimary,
                  ),
                  tooltip: _isActive ? loc.t("btnDeactivate") : loc.t("btnActivate"),
                  onPressed: _toggleActive,
                ),
              ),
            ],
            IconButton(
              key: const Key('listing_detail_btn_sil'),
              icon: const Icon(Icons.delete_outline, color: Color(0xFFDC2626)),
              tooltip: loc.t("listingDeleteTooltip"),
              onPressed: () => _confirmDelete(context),
            ),
          ] else if (_myUserId != null) ...[
            IconButton(
              key: const Key('listing_detail_btn_favorile'),
              icon: Icon(
                (_isFavorited || _isLiked)
                    ? Icons.favorite
                    : Icons.favorite_border,
                color: (_isFavorited || _isLiked)
                    ? Colors.red
                    : const Color(0xFF9CA3AF),
              ),
              tooltip: _isFavorited ? loc.t("btnRemoveFavorite") : loc.t("btnAddFavorite"),
              onPressed: _toggleFavorite,
            ),
            IconButton(
              key: const Key('listing_detail_btn_sikayet'),
              icon: const Icon(
                Icons.flag_outlined,
                color: Color(0xFF9CA3AF),
                size: 22,
              ),
              tooltip: loc.t("listingReportTooltip"),
              onPressed: () => _openReport(context),
            ),
          ],
        ],
      ),
      body: SingleChildScrollView(
        controller: _scrollCtrl,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            _buildGallery(),

            // Başlık & Fiyat
            Container(
              color: AppColors.surface(context),
              width: double.infinity,
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    listing['title'] ?? '',
                    style: const TextStyle(
                      fontSize: 18,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  const SizedBox(height: 8),
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          _fmt(listing['price']),
                          style: const TextStyle(
                            fontSize: 24,
                            fontWeight: FontWeight.w800,
                            color: kPrimary,
                          ),
                        ),
                      ),
                      // Fiyat yanı — beğeni sayısı, kişisel beğeni durumu ve (varsa) unique erişim
                      if (_likesCount > 0 ||
                          _isLiked ||
                          listing['impression_count'] != null)
                        Builder(
                          builder: (ctx) {
                            final loc = ref.read(localizationProvider);
                            return Row(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                if (listing['impression_count'] != null) ...[
                                  Icon(
                                    Icons.people_outline,
                                    color: AppColors.textSecondary(context),
                                    size: 16,
                                  ),
                                  const SizedBox(width: 4),
                                  Text(
                                    loc.t("listingReach", {"count": (listing["impression_count"] as int).toString()}),
                                    style: TextStyle(
                                      color: AppColors.textSecondary(context),
                                      fontSize: 13,
                                    ),
                                  ),
                                  if (_likesCount > 0 || _isLiked)
                                    const SizedBox(width: 12),
                                ],
                                if (_likesCount > 0 || _isLiked) ...[
                                  Icon(
                                    _isLiked
                                        ? Icons.favorite
                                        : Icons.favorite_border,
                                    color: _isLiked
                                        ? Colors.red
                                        : Colors.red.withValues(alpha: 0.5),
                                    size: 16,
                                  ),
                                  const SizedBox(width: 4),
                                  Text(
                                    '$_likesCount',
                                    style: TextStyle(
                                      color: _isLiked
                                          ? Colors.red
                                          : AppColors.textSecondary(context),
                                      fontSize: 13,
                                      fontWeight: _isLiked
                                          ? FontWeight.w600
                                          : FontWeight.normal,
                                    ),
                                  ),
                                ],
                              ],
                            );
                          },
                        ),
                    ],
                  ),
                  if (listing['location'] != null) ...[
                    const SizedBox(height: 8),
                    Row(
                      children: [
                        Icon(
                          Icons.location_on_outlined,
                          size: 16,
                          color: AppColors.textSecondary(context),
                        ),
                        const SizedBox(width: 4),
                        Text(
                          listing['location'],
                          style: TextStyle(
                            color: AppColors.textSecondary(context),
                            fontSize: 13,
                          ),
                        ),
                      ],
                    ),
                  ],
                ],
              ),
            ),
            const SizedBox(height: 8),

            // Açıklama
            if (listing['description'] != null &&
                (listing['description'] as String).isNotEmpty)
              Container(
                color: AppColors.surface(context),
                width: double.infinity,
                padding: const EdgeInsets.all(16),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      loc.t("listingDescriptionLabel"),
                      style: TextStyle(
                        fontSize: 14,
                        fontWeight: FontWeight.w700,
                        color: AppColors.textPrimary(context),
                      ),
                    ),
                    const SizedBox(height: 8),
                    Text(
                      listing['description'],
                      style: TextStyle(
                        fontSize: 14,
                        color: AppColors.textSecondary(context),
                        height: 1.5,
                      ),
                    ),
                  ],
                ),
              ),
            const SizedBox(height: 8),

            // İlan Bilgileri — tıklanabilir, top-5 preview + modal
            Material(
              color: AppColors.surface(context),
              child: InkWell(
                onTap: () => _showAllDetailsSheet(context, loc, listing, isMine),
                child: Padding(
                  padding: const EdgeInsets.all(16),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        mainAxisAlignment: MainAxisAlignment.spaceBetween,
                        children: [
                          Text(
                            loc.t("listingInfo"),
                            style: TextStyle(
                              fontSize: 14,
                              fontWeight: FontWeight.w700,
                              color: AppColors.textPrimary(context),
                            ),
                          ),
                          Row(
                            children: [
                              Text(
                                loc.t("seeAll"),
                                style: TextStyle(
                                  fontSize: 12,
                                  color: AppColors.textSecondary(context),
                                ),
                              ),
                              const SizedBox(width: 2),
                              Icon(
                                Icons.chevron_right_rounded,
                                size: 18,
                                color: AppColors.textSecondary(context),
                              ),
                            ],
                          ),
                        ],
                      ),
                      const SizedBox(height: 12),
                      if (isMine && _isListingInitialized)
                        _statusChipRow(loc.t("listingStatusLabel"), _isActive),
                      _infoRow(
                        loc.t("categoryLabel"),
                        CategoryService.localizedLabelFor(loc, listing['category'] as String? ?? ''),
                      ),
                      if (listing['condition'] != null)
                        _infoRow(
                          loc.t("fieldCondition"),
                          _localizeCondition(loc, listing['condition'] as String),
                        ),
                      ..._buildTopExtraFieldRows(loc, listing, maxCount: 3),
                    ],
                  ),
                ),
              ),
            ),
            const SizedBox(height: 8),

            // Satıcı — tıklanabilir
            if (user != null)
              InkWell(
                key: const Key('listing_detail_inkwell_satici'),
                onTap: _goToProfile,
                child: Container(
                  color: AppColors.surface(context),
                  width: double.infinity,
                  padding: const EdgeInsets.all(16),
                  child: Row(
                    children: [
                      Stack(
                        clipBehavior: Clip.none,
                        children: [
                          Builder(builder: (ctx) {
                            final rawImg = user['profile_image_thumb_url'] as String?
                                ?? user['profile_image_url'] as String?;
                            final photoUrl = rawImg != null ? ref.read(apiClientProvider).imgUrl(rawImg) : null;
                            return CircleAvatar(
                              radius: 24,
                              backgroundColor: AppColors.primaryBg(context),
                              backgroundImage: photoUrl != null ? CachedNetworkImageProvider(photoUrl) : null,
                              child: photoUrl == null
                                  ? Text(
                                      ((user['full_name'] as String?) ??
                                              (user['username'] as String?) ??
                                              '?')
                                          .substring(0, 1)
                                          .toUpperCase(),
                                      style: const TextStyle(
                                        color: kPrimary,
                                        fontWeight: FontWeight.w700,
                                        fontSize: 18,
                                      ),
                                    )
                                  : null,
                            );
                          }),
                          Positioned(
                            bottom: 0,
                            right: 0,
                            child: TierCrownBadge(
                              userType: user['user_type'] as String? ?? UserTier.standard,
                              iconSize: 10,
                              borderWidth: 2,
                            ),
                          ),
                        ],
                      ),
                      const SizedBox(width: 12),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              user['full_name'] ?? user['username'] ?? '',
                              style: const TextStyle(
                                fontWeight: FontWeight.w600,
                                fontSize: 14,
                              ),
                            ),
                            Row(
                              children: [
                                Text(
                                  '@${user['username'] ?? ''}',
                                  style: TextStyle(
                                    color: AppColors.textSecondary(context),
                                    fontSize: 12,
                                  ),
                                ),
                                if (user['is_verified'] == true) ...[
                                  const SizedBox(width: 4),
                                  const FaIcon(
                                    FontAwesomeIcons.circleCheck,
                                    size: 11,
                                    color: Color(0xFF2563EB),
                                  ),
                                ],
                              ],
                            ),
                            _SellerTrustRow(user: user),
                          ],
                        ),
                      ),
                      Icon(
                        Icons.chevron_right,
                        color: AppColors.textSecondary(context),
                        size: 20,
                      ),
                    ],
                  ),
                ),
              ),
            const SizedBox(height: 8),

            // Teklif Ver / Teklif Geçmişi
            Container(
              color: AppColors.surface(context),
              width: double.infinity,
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(
                    loc.t("offerHistory"),
                    style: TextStyle(
                      fontSize: 14,
                      fontWeight: FontWeight.w700,
                      color: AppColors.textPrimary(context),
                    ),
                  ),
                  // Form — sadece ilan sahibi değilse + giriş yapılmışsa
                  if (!isMine && _isLoggedIn) ...[
                    const SizedBox(height: 12),
                    Row(
                      children: [
                        Expanded(
                          child: TeqTextField(
                            key: const Key('listing_detail_offer_input'),
                            controller: _offerCtrl,
                            keyboardType: TextInputType.number,
                            inputFormatters: [const TeqNumericInputFormatter(fieldKey: 'price', allowDecimal: true)],
                            readOnly: !_isActive,
                            onChanged: (val) {
                              final parsed = _parseFormattedPrice(val);
                              if (parsed != null && parsed > 0) {
                                _offerFieldTouched = true;
                                _offerTypedAmount = parsed;
                              } else if (val.isEmpty) {
                                _offerFieldTouched = false;
                                _offerTypedAmount = null;
                              }
                            },
                            hintText: loc.t("offerAmountHint"),
                            prefixText: '₺ ',
                          ),
                        ),
                        const SizedBox(width: 8),
                        TeqButton(
                          key: const Key('listing_detail_offer_btn'),
                          onPressed: (_offerSubmitting || !_isActive)
                              ? null
                              : _placeOffer,
                          text: loc.t("offerBtn"),
                          type: TeqButtonType.primary,
                          isExpanded: false,
                          isLoading: _offerSubmitting,
                        ),
                      ],
                    ),
                  ],
                  if (!isMine && !_isLoggedIn) ...[
                    const SizedBox(height: 8),
                    Text(
                      loc.t("offerLoginRequired"),
                      style: TextStyle(
                        fontSize: 13,
                        color: AppColors.textSecondary(context),
                      ),
                    ),
                  ],
                  const SizedBox(height: 12),
                  ValueListenableBuilder<List<ListingOffer>>(
                    valueListenable: _offersNotifier,
                    builder: (context, offers, _) {
                      if (_offersLoading) {
                        return const Center(
                          child: Padding(
                            padding: EdgeInsets.symmetric(vertical: 12),
                            child: CircularProgressIndicator(strokeWidth: 2),
                          ),
                        );
                      }
                      if (offers.isEmpty) {
                        return Padding(
                          padding: const EdgeInsets.symmetric(vertical: 8),
                          child: Text(
                            loc.t("offerEmpty"),
                            style: TextStyle(
                              fontSize: 13,
                              color: AppColors.textSecondary(context),
                            ),
                          ),
                        );
                      }
                      // Bir teklif yaklaşık 50px yer kaplıyor. 5 teklif = ~250px.
                      return ConstrainedBox(
                        constraints: const BoxConstraints(
                          maxHeight: 250, // Max 5 öğe için
                        ),
                        child: SingleChildScrollView(
                          child: Column(
                            children: offers
                                .map((o) => _buildOfferRow(context, o))
                                .toList(),
                          ),
                        ),
                      );
                    },
                  ),
                ],
              ),
            ),
            if (_similarListings.isNotEmpty) ...[
              const SizedBox(height: 8),
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 4, 16, 8),
                child: Text(
                  loc.t("similarListings"),
                  style: const TextStyle(
                    fontSize: 14,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              SizedBox(
                height: 172,
                child: ListView.builder(
                  scrollDirection: Axis.horizontal,
                  padding: const EdgeInsets.symmetric(horizontal: 16),
                  itemCount: _similarListings.length,
                  itemBuilder: (ctx, i) {
                    final item = _similarListings[i];
                    final imgs = item['image_urls'] as List? ?? [];
                    final rawPhoto = imgs.isNotEmpty
                        ? imgs[0] as String
                        : item['image_url'] as String?;
                    final photo = rawPhoto != null ? ref.read(apiClientProvider).imgUrl(rawPhoto) : null;
                    return GestureDetector(
                      onTap: () => Navigator.push(
                        ctx,
                        MaterialPageRoute(
                          builder: (_) => ListingDetailScreen(
                            listing: Map<String, dynamic>.from(item),
                          ),
                        ),
                      ),
                      child: Container(
                        width: 110,
                        margin: const EdgeInsets.only(right: 10),
                        decoration: BoxDecoration(
                          borderRadius: BorderRadius.circular(10),
                          color: AppColors.card(context),
                        ),
                        clipBehavior: Clip.antiAlias,
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Expanded(
                              child: photo != null
                                  ? CachedNetworkImage(
                                      cacheManager: TeqlifCacheManager(),
                                      imageUrl: photo,
                                      fit: BoxFit.cover,
                                      width: double.infinity,
                                    )
                                  : Container(
                                      color: AppColors.surfaceVariant(context),
                                    ),
                            ),
                            Padding(
                              padding: const EdgeInsets.all(6),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text(
                                    item['title'] ?? '',
                                    style: const TextStyle(
                                      fontSize: 11,
                                      fontWeight: FontWeight.w600,
                                    ),
                                    maxLines: 2,
                                    overflow: TextOverflow.ellipsis,
                                  ),
                                  if (item['price'] != null)
                                    Text(
                                      TeqNumberFormatter.format(item['price'], fieldKey: 'price', unit: '₺', forceDecimals: true),
                                      style: const TextStyle(
                                        fontSize: 11,
                                        color: kPrimary,
                                        fontWeight: FontWeight.w700,
                                      ),
                                    ),
                                ],
                              ),
                            ),
                          ],
                        ),
                      ),
                    );
                  },
                ),
              ),
            ],
            const SizedBox(height: 90),
          ],
        ),
      ),
      bottomNavigationBar: _isMyIdLoading
          ? const SizedBox.shrink()
          : isMine
          ? _isSold
                ? SafeArea(
                    child: Padding(
                      padding: const EdgeInsets.fromLTRB(16, 8, 16, 12),
                      child: Builder(builder: (ctx) {
                        final loc = ref.read(localizationProvider);
                        return TeqButton(
                          onPressed: () => _openSaleDetail(ctx),
                          text: '🧾 ${loc.t("listingSoldGoToSaleDetail")}',
                          type: TeqButtonType.primary,
                          size: TeqButtonSize.large,
                          customColor: const Color(0xFF7C3AED),
                        );
                      }),
                    ),
                  )
                : (!_isListingInitialized || (!_isActive && !_isPassive && _campaignId == null))
                ? const SizedBox.shrink()
                : SafeArea(
                    child: Padding(
                      padding: const EdgeInsets.all(12),
                      child: Builder(
                        builder: (ctx) {
                          final loc = ref.read(localizationProvider);
                          return Column(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              // Blast butonu — massNotifEligibility ile type-safe exhaustive switch
                              Builder(builder: (blastCtx) {
                                final blastId = widget.listing['id'] as int? ?? 0;
                                final eligibility = ref.watch(listingDetailProvider(blastId)).massNotifEligibility;
                                final isSending = ref.watch(listingDetailProvider(blastId)).isMassNotifSending;
                                return switch (eligibility) {
                                  MassNotifAvailable() => Column(
                                      mainAxisSize: MainAxisSize.min,
                                      children: [
                                        TeqButton(
                                          onPressed: isSending ? null : () => _sendMassNotification(blastCtx),
                                          text: '📢 ${loc.t("btnSendMassNotification")}',
                                          type: TeqButtonType.primary,
                                          size: TeqButtonSize.large,
                                          customColor: const Color(0xFF14B8A6),
                                          isLoading: isSending,
                                        ),
                                        const SizedBox(height: 8),
                                      ],
                                    ),
                                  MassNotifCooldownActive(:final secondsRemaining) => Column(
                                      mainAxisSize: MainAxisSize.min,
                                      children: [
                                        TeqButton(
                                          onPressed: isSending ? null : () => _openMassNotificationReport(blastCtx),
                                          text: loc.t("btnViewNotificationReport"),
                                          type: TeqButtonType.primary,
                                          size: TeqButtonSize.large,
                                          customColor: const Color(0xFF14B8A6),
                                          isLoading: isSending,
                                        ),
                                        Padding(
                                          padding: const EdgeInsets.only(top: 5),
                                          child: Text(
                                            _formatCooldown(secondsRemaining),
                                            style: const TextStyle(color: Colors.white54, fontSize: 11),
                                            textAlign: TextAlign.center,
                                          ),
                                        ),
                                        const SizedBox(height: 8),
                                      ],
                                    ),
                                  MassNotifUnavailable() => Column(
                                      mainAxisSize: MainAxisSize.min,
                                      children: [
                                        TeqButton(
                                          onPressed: null,
                                          text: '📢 ${loc.t("btnSendMassNotification")}',
                                          type: TeqButtonType.primary,
                                          size: TeqButtonSize.large,
                                          customColor: const Color(0xFF14B8A6),
                                        ),
                                        Padding(
                                          padding: const EdgeInsets.only(top: 5),
                                          child: Text(
                                            loc.t("massNotifUnavailableListingNotActive"),
                                            style: const TextStyle(color: Colors.white54, fontSize: 11),
                                            textAlign: TextAlign.center,
                                          ),
                                        ),
                                        const SizedBox(height: 8),
                                      ],
                                    ),
                                };
                              }),
                              // Reklam butonu: performans raporu her zaman, başlat yalnızca aktif ilan için
                              if (_campaignId != null)
                                TeqButton(
                                  onPressed: () => _openAdReport(context),
                                  text: '📊 ${loc.t("boostBtnReport")}',
                                  type: TeqButtonType.primary,
                                  size: TeqButtonSize.large,
                                  customColor: const Color(0xFF6366F1),
                                )
                              else if (_isActive)
                                TeqAsyncButton(
                                  onPressed: () => _boostListing(context),
                                  text: '🔥 ${loc.t("boostBtnStart")}',
                                  type: TeqButtonType.primary,
                                  size: TeqButtonSize.large,
                                  customColor: const Color(0xFFF97316),
                                ),
                            ],
                          );
                        },
                      ),
                    ),
                  )
          : SafeArea(
              child: Padding(
                padding: const EdgeInsets.all(12),
                child: Row(
                  children: [
                    // Mesaj gönder butonu (expanded — sola yaslanır)
                    Expanded(
                      child: TeqButton(
                        key: const Key('listing_detail_btn_mesaj_gonder'),
                        onPressed: _openChat,
                        icon: Icons.chat_bubble_outline,
                        text: loc.t("listingSendMessage"),
                        type: TeqButtonType.primary,
                        size: TeqButtonSize.large,
                      ),
                    ),
                    const SizedBox(width: 8),
                    // Beğeni butonu (sağda sabit genişlik)
                    OutlinedButton(
                      key: const Key('listing_detail_btn_begeni'),
                      onPressed: _myUserId != null ? _toggleLike : null,
                      style: OutlinedButton.styleFrom(
                        minimumSize: const Size(56, 50),
                        padding: const EdgeInsets.symmetric(horizontal: 12),
                        shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(12),
                        ),
                        side: BorderSide(
                          color: _isLiked
                              ? Colors.red
                              : AppColors.border(context),
                          width: 1.5,
                        ),
                      ),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Icon(
                            _isLiked ? Icons.favorite : Icons.favorite_border,
                            color: _isLiked
                                ? Colors.red
                                : AppColors.textSecondary(context),
                            size: 22,
                          ),
                          if (_likesCount > 0) ...[
                            const SizedBox(width: 4),
                            Text(
                              '$_likesCount',
                              style: TextStyle(
                                color: _isLiked
                                    ? Colors.red
                                    : AppColors.textSecondary(context),
                                fontSize: 13,
                                fontWeight: FontWeight.w600,
                              ),
                            ),
                          ],
                        ],
                      ),
                    ),
                  ],
                ),
              ),
            ),
    );
  }

  Widget _buildVideoPlayer() {
    return GestureDetector(
      onDoubleTap: _triggerHeartAnimation,
      child: Chewie(controller: _chewieCtrl!),
    );
  }

  Widget _buildGallery() {
    final bool hasVideo = _videoUrl != null;
    final int total = _images.length + (hasVideo ? 1 : 0);

    if (total == 0) {
      return Builder(
        builder: (context) => Container(
          height: 260,
          color: AppColors.surfaceVariant(context),
          child: Center(
            child: Icon(
              Icons.image_outlined,
              size: 64,
              color: AppColors.border(context),
            ),
          ),
        ),
      );
    }

    return Stack(
      children: [
        SizedBox(
          height: 280,
          child: PageView.builder(
            controller: _pageCtrl,
            itemCount: total,
            onPageChanged: (i) {
              setState(() => _currentImg = i);
              if (hasVideo && i != 0) _videoCtrl?.pause();
              if (i > _maxPhotoReached) _maxPhotoReached = i;
            },
            itemBuilder: (context, i) {
              if (hasVideo && i == 0) {
                if (_videoInitialized && _videoCtrl != null) {
                  return _buildVideoPlayer();
                }
                return const ShimmerBox();
              }
              final imgIdx = hasVideo ? i - 1 : i;
              return GestureDetector(
                onTap: () => _openFullscreen(imgIdx),
                onDoubleTap: _triggerHeartAnimation,
                child: CachedNetworkImage(
                  imageUrl: _images[imgIdx],
                  cacheManager: TeqlifCacheManager(),
                  fit: BoxFit.cover,
                  width: double.infinity,
                  placeholder: (_, _) => const ShimmerBox(),
                  errorWidget: (ctx, url, err) {
                    debugPrint('IMG HATA [$url]: $err');
                    return Container(
                      color: AppColors.surfaceVariant(ctx),
                      child: Column(
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: [
                          Icon(
                            Icons.broken_image_outlined,
                            size: 48,
                            color: AppColors.border(ctx),
                          ),
                          const SizedBox(height: 8),
                          Padding(
                            padding: const EdgeInsets.symmetric(horizontal: 8),
                            child: Text(
                              _images[imgIdx],
                              style: TextStyle(
                                fontSize: 9,
                                color: AppColors.textTertiary(ctx),
                              ),
                              textAlign: TextAlign.center,
                              maxLines: 3,
                            ),
                          ),
                        ],
                      ),
                    );
                  },
                ),
              );
            },
          ),
        ),
        if (total > 1 && _currentImg > 0)
          Positioned(
            left: 8,
            top: 0,
            bottom: 0,
            child: Center(child: _arrowBtn(Icons.chevron_left, -1)),
          ),
        if (total > 1 && _currentImg < total - 1)
          Positioned(
            right: 8,
            top: 0,
            bottom: 0,
            child: Center(child: _arrowBtn(Icons.chevron_right, 1)),
          ),
        if (total > 1)
          Positioned(
            bottom: 10,
            right: 12,
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
              decoration: BoxDecoration(
                color: Colors.black54,
                borderRadius: BorderRadius.circular(12),
              ),
              child: Text(
                '${_currentImg + 1}/$total',
                style: const TextStyle(color: Colors.white, fontSize: 12),
              ),
            ),
          ),
        // Çift tıklama kalp animasyonu
        if (_heartVisible && _heartAnimCtrl != null)
          Positioned.fill(
            child: IgnorePointer(
              child: Center(
                child: AnimatedBuilder(
                  animation: _heartAnimCtrl!,
                  builder: (_, _) {
                    final t = _heartAnimCtrl!.value;
                    final double scale;
                    if (t < 0.4) {
                      scale = (t / 0.4) * 1.3;
                    } else if (t < 0.6) {
                      scale = 1.3 - ((t - 0.4) / 0.2) * 0.3;
                    } else {
                      scale = 1.0;
                    }
                    final opacity = t < 0.6
                        ? 1.0
                        : 1.0 - ((t - 0.6) / 0.4).clamp(0.0, 1.0);
                    return Opacity(
                      opacity: opacity,
                      child: Transform.scale(
                        scale: scale,
                        child: const Icon(
                          Icons.favorite,
                          color: Colors.white,
                          size: 90,
                          shadows: [
                            Shadow(color: Colors.black38, blurRadius: 24),
                          ],
                        ),
                      ),
                    );
                  },
                ),
              ),
            ),
          ),
      ],
    );
  }

  Widget _arrowBtn(IconData icon, int dir) => GestureDetector(
    onTap: () => _pageCtrl.animateToPage(
      _currentImg + dir,
      duration: const Duration(milliseconds: 250),
      curve: Curves.ease,
    ),
    child: Container(
      width: 36,
      height: 36,
      decoration: const BoxDecoration(
        color: Colors.black45,
        shape: BoxShape.circle,
      ),
      child: Icon(icon, color: Colors.white, size: 22),
    ),
  );

  String _localizeCondition(TranslationPack loc, String condition) {
    switch (condition) {
      case 'new':          return loc.t("conditionNew");
      case 'like_new':     return loc.t("conditionLikeNew");
      case 'used':         return loc.t("conditionUsed");
      case 'damaged':      return loc.t("conditionDamaged");
      case 'refurbished':  return loc.t("conditionRefurbished");
      default:             return condition;
    }
  }

  /// Extra field değerini lokalize eder:
  ///   - List (multiselect) → her değeri opt_{v} ile çevirip virgülle birleştirir
  ///   - String (dropdown/text) → opt_{v} key dener, yoksa olduğu gibi gösterir
  ///   - Sayısal → birim varsa birleştirir
  String _localizeFieldValue(
    TranslationPack loc,
    dynamic value, {
    String? unit,
    String? fieldKey,
    String? subcategory,
  }) {
    if (value == null) return '';
    if (value is List) {
      final raw = value
          .map((v) {
            final key = 'opt_${v.toString()}';
            final t = loc.t(key);
            return t != key ? t : v.toString();
          })
          .join(', ');
      return unit != null && unit.isNotEmpty ? '$raw $unit' : raw;
    }

    final optKey = 'opt_${value.toString()}';
    final t = loc.t(optKey);
    final raw = t != optKey ? t : value.toString();

    String? resolvedUnit = unit;
    if (resolvedUnit == null && subcategory != null && fieldKey != null) {
      final defs = kSubcategoryFields[subcategory];
      if (defs != null) {
        for (final d in defs) {
          if (d.key == fieldKey) {
            resolvedUnit = d.unit;
            break;
          }
        }
      }
    }

    return TeqNumberFormatter.format(raw, fieldKey: fieldKey, unit: resolvedUnit);
  }

  // Kategori başına öncelikli gösterilecek field sırası (top-N için)
  static const _kPriorityKeys = <String, List<String>>{
    'automobile':        ['brand', 'model', 'year', 'fuel_type', 'transmission'],
    'motorcycle':        ['brand', 'model', 'year', 'engine_cc', 'mileage'],
    'electric_vehicle':  ['brand', 'model', 'year', 'range_km', 'color'],
    'mobile_phone':      ['brand', 'model', 'storage', 'ram', 'color'],
    'laptop':            ['brand', 'model', 'processor', 'ram', 'storage'],
    'tablet':            ['brand', 'model', 'storage', 'screen_size', 'color'],
    'apartment':         ['listing_type', 'room_count', 'net_sqm', 'gross_sqm', 'floor', 'heating'],
    'house_villa':       ['listing_type', 'net_sqm', 'gross_sqm', 'room_count', 'building_age', 'heating'],
    'land':              ['listing_type', 'land_sqm', 'title_deed', 'land_use'],
    'office':            ['listing_type', 'gross_sqm', 'net_sqm', 'floor'],
    'field_garden':      ['listing_type', 'sqm', 'title_deed', 'land_use'],
    'building':          ['listing_type', 'floor_count', 'unit_count', 'gross_sqm'],
    'warehouse':         ['listing_type', 'gross_sqm', 'floor'],
  };

  /// Extra fields'ten öncelik sırasına göre en fazla [maxCount] satır döndürür.
  List<Widget> _buildTopExtraFieldRows(
    TranslationPack loc,
    Map<String, dynamic> listing, {
    int maxCount = 3,
  }) {
    final rawEf = listing['extra_fields'];
    if (rawEf == null) return [];
    final ef = rawEf is Map<String, dynamic> ? rawEf : <String, dynamic>{};
    if (ef.isEmpty) return [];

    final subcategory = listing['subcategory'] as String? ?? '';
    final priority = _kPriorityKeys[subcategory] ?? ef.keys.toList();
    final ordered = [
      ...priority.where((k) => ef.containsKey(k)),
      ...ef.keys.where((k) => !priority.contains(k)),
    ];

    final rows = <Widget>[];
    for (final key in ordered) {
      if (rows.length >= maxCount) break;
      final val = ef[key];
      if (val == null || val.toString().isEmpty) continue;
      final labelKey = 'extraField_$key';
      final label = loc.t(labelKey);
      rows.add(_infoRow(
        label != labelKey ? label : key,
        _localizeFieldValue(
          loc,
          val,
          fieldKey: key,
          subcategory: subcategory,
        ),
      ));
    }
    return rows;
  }

  /// Tüm ilan detaylarını gösteren bottom sheet.
  void _showAllDetailsSheet(
    BuildContext context,
    TranslationPack loc,
    Map<String, dynamic> listing,
    bool isMine,
  ) {
    final rawEf = listing['extra_fields'];
    final ef = rawEf is Map<String, dynamic> ? rawEf : <String, dynamic>{};

    showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.transparent,
      builder: (ctx) {
        return DraggableScrollableSheet(
          initialChildSize: 0.6,
          minChildSize: 0.4,
          maxChildSize: 0.92,
          expand: false,
          builder: (_, scrollCtrl) => Container(
            decoration: BoxDecoration(
              color: AppColors.surface(ctx),
              borderRadius: const BorderRadius.vertical(top: Radius.circular(20)),
            ),
            child: Column(
              children: [
                // Handle
                Container(
                  margin: const EdgeInsets.symmetric(vertical: 10),
                  width: 40,
                  height: 4,
                  decoration: BoxDecoration(
                    color: AppColors.textSecondary(ctx).withValues(alpha: 0.3),
                    borderRadius: BorderRadius.circular(2),
                  ),
                ),
                // Başlık
                Padding(
                  padding: const EdgeInsets.fromLTRB(20, 4, 20, 12),
                  child: Row(
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: [
                      Text(
                        loc.t('listingInfo'),
                        style: TextStyle(
                          fontSize: 16,
                          fontWeight: FontWeight.w700,
                          color: AppColors.textPrimary(ctx),
                        ),
                      ),
                      IconButton(
                        onPressed: () => Navigator.pop(ctx),
                        icon: Icon(Icons.close_rounded,
                            color: AppColors.textSecondary(ctx)),
                        visualDensity: VisualDensity.compact,
                      ),
                    ],
                  ),
                ),
                const Divider(height: 1),
                // İçerik
                Expanded(
                  child: ListView(
                    controller: scrollCtrl,
                    padding: const EdgeInsets.fromLTRB(20, 16, 20, 32),
                    children: [
                      if (isMine && _isListingInitialized)
                        _statusChipRow(loc.t('listingStatusLabel'), _isActive),
                      _infoRow(
                        loc.t('categoryLabel'),
                        CategoryService.localizedLabelFor(
                            loc, listing['category'] as String? ?? ''),
                      ),
                      if (listing['subcategory'] != null)
                        _infoRow(
                          loc.t('subcategoryLabel'),
                          loc.t('subcat_${listing['subcategory']}'),
                        ),
                      if (listing['condition'] != null)
                        _infoRow(
                          loc.t('fieldCondition'),
                          _localizeCondition(loc, listing['condition'] as String),
                        ),
                      if (listing['province'] != null || listing['location'] != null)
                        _infoRow(
                          loc.t('listingLocationLabel'),
                          () {
                            final province = (listing['province'] as String?)?.trim() ??
                                (listing['location'] as String?)?.trim() ?? '';
                            final district = (listing['district'] as String?)?.trim() ?? '';
                            return district.isNotEmpty ? '$province, $district' : province;
                          }(),
                        ),
                      // Extra fields — tüm field'lar öncelik sırasına göre
                      if (ef.isNotEmpty) ...() {
                        final subcategory =
                            listing['subcategory'] as String? ?? '';
                        final priority =
                            _kPriorityKeys[subcategory] ?? ef.keys.toList();
                        final ordered = [
                          ...priority.where((k) => ef.containsKey(k)),
                          ...ef.keys.where((k) => !priority.contains(k)),
                        ];
                        return ordered
                            .where((k) {
                              final v = ef[k];
                              return v != null && v.toString().isNotEmpty;
                            })
                            .map((key) {
                              final labelKey = 'extraField_$key';
                              final label = loc.t(labelKey);
                              return _infoRow(
                                label != labelKey ? label : key,
                                _localizeFieldValue(
                                  loc,
                                  ef[key],
                                  fieldKey: key,
                                  subcategory: subcategory,
                                ),
                              );
                            })
                            .toList();
                      }(),
                    ],
                  ),
                ),
              ],
            ),
          ),
        );
      },
    );
  }


  Widget _infoRow(String label, String value) => Builder(
    builder: (context) => Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: Row(
        children: [
          SizedBox(
            width: 90,
            child: Text(
              label,
              style: TextStyle(
                color: AppColors.textSecondary(context),
                fontSize: 13,
              ),
            ),
          ),
          Expanded(
            child: Text(
              value,
              style: TextStyle(
                fontWeight: FontWeight.w500,
                fontSize: 13,
                color: AppColors.textPrimary(context),
              ),
            ),
          ),
        ],
      ),
    ),
  );

  Widget _statusChipRow(String label, bool isActive) => Builder(
    builder: (context) {
      final loc = ref.read(localizationProvider);
      final isSoldStatus = _isSold;
      final chipColor = isSoldStatus
          ? const Color(0xFFDC2626)
          : isActive
              ? const Color(0xFF10B981)
              : const Color(0xFF9CA3AF);
      final chipLabel = isSoldStatus
          ? loc.t("listingStatusSold")
          : isActive
              ? loc.t("listingStatusActive")
              : loc.t("listingStatusPassive");
      return Padding(
        padding: const EdgeInsets.only(bottom: 10),
        child: Row(
          children: [
            SizedBox(
              width: 90,
              child: Text(
                label,
                style: TextStyle(
                  color: AppColors.textSecondary(context),
                  fontSize: 13,
                ),
              ),
            ),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 3),
              decoration: BoxDecoration(
                color: chipColor,
                borderRadius: BorderRadius.circular(20),
              ),
              child: Text(
                chipLabel,
                style: const TextStyle(
                  color: Colors.white,
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ),
          ],
        ),
      );
    },
  );

  Widget _buildOfferRow(BuildContext context, ListingOffer offer) {
    return InkWell(
      onTap: () => Navigator.push(
        context,
        MaterialPageRoute(
          builder: (_) => PublicProfileScreen(
            username: offer.username,
            userId: offer.userId,
          ),
        ),
      ),
      borderRadius: BorderRadius.circular(8),
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 8),
        child: Row(
          children: [
            CircleAvatar(
              radius: 18,
              backgroundColor: AppColors.primaryBg(context),
              backgroundImage: offer.profileImageUrl != null
                  ? CachedNetworkImageProvider(ref.read(apiClientProvider).imgUrl(offer.profileImageUrl!))
                  : null,
              child: offer.profileImageUrl == null
                  ? Text(
                      offer.username.isNotEmpty
                          ? offer.username[0].toUpperCase()
                          : '?',
                      style: const TextStyle(
                        color: kPrimary,
                        fontWeight: FontWeight.w700,
                        fontSize: 14,
                      ),
                    )
                  : null,
            ),
            const SizedBox(width: 10),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    '@${offer.username}',
                    style: const TextStyle(
                      fontWeight: FontWeight.w600,
                      fontSize: 13,
                    ),
                  ),
                  Text(
                    _timeAgo(offer.createdAt),
                    style: TextStyle(
                      fontSize: 11,
                      color: AppColors.textSecondary(context),
                    ),
                  ),
                ],
              ),
            ),
            Text(
              _fmt(offer.amount),
              style: const TextStyle(
                fontWeight: FontWeight.w700,
                fontSize: 15,
                color: kPrimary,
              ),
            ),
          ],
        ),
      ),
    );
  }

  void _openFullscreen(int startIndex) {
    final listingId = widget.listing['id'] as int?;
    if (listingId != null) {
      ref.read(analyticsServiceProvider).logInteraction(
        itemId: listingId,
        itemType: 'listing',
        interactionType: 'listing_photo_fullscreen',
        metadata: {'photo_index': startIndex},
        subcategory: widget.listing['subcategory'] as String? ?? '',
      );
    }
    Navigator.push(
      context,
      MaterialPageRoute(
        builder: (_) =>
            _FullscreenGallery(images: _images, initial: startIndex),
      ),
    );
  }
}

class _FullscreenGallery extends ConsumerStatefulWidget {
  final List<String> images;
  final int initial;
  const _FullscreenGallery({required this.images, required this.initial});

  @override
  ConsumerState<_FullscreenGallery> createState() => _FullscreenGalleryState();
}

class _FullscreenGalleryState extends ConsumerState<_FullscreenGallery> {
  late int _current;
  late final PageController _ctrl;

  @override
  void initState() {
    super.initState();
    _current = widget.initial;
    _ctrl = PageController(initialPage: widget.initial);
  }

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: Colors.black,
      appBar: AppBar(
        backgroundColor: Colors.black,
        foregroundColor: Colors.white,
        title: Text(
          '${_current + 1} / ${widget.images.length}',
          style: const TextStyle(color: Colors.white),
        ),
      ),
      body: PageView.builder(
        controller: _ctrl,
        itemCount: widget.images.length,
        onPageChanged: (i) => setState(() => _current = i),
        itemBuilder: (context, i) => InteractiveViewer(
          child: Center(
            child: CachedNetworkImage(
              imageUrl: widget.images[i],
              cacheManager: TeqlifCacheManager(),
              fit: BoxFit.contain,
              placeholder: (_, _) => const Center(
                child: CircularProgressIndicator(
                  color: Colors.white54,
                  strokeWidth: 2,
                ),
              ),
              errorWidget: (_, _, _) => const Icon(
                Icons.broken_image_outlined,
                color: Colors.white54,
                size: 64,
              ),
            ),
          ),
        ),
      ),
    );
  }
}

// _PriceInputFormatter kaldırıldı (merkezi TeqNumericInputFormatter kullanılıyor).

/// Deep link ile sadece ilan ID'si geldiğinde kullanılır.
/// API'dan veri çekip [ListingDetailScreen]'e yönlendirir.
class _SellerTrustRow extends ConsumerWidget {
  final Map<String, dynamic> user;
  const _SellerTrustRow({required this.user});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final loc = ref.watch(localizationProvider);
    final trust = (user['trust_score'] as num?)?.toInt();
    final rank = (user['influence_rank'] as num?)?.toInt();
    if (trust == null && rank == null) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(top: 4),
      child: Wrap(
        spacing: 6,
        children: [
          if (trust != null)
            _TrustChip(
              icon: FontAwesomeIcons.shieldHalved,
              value: '$trust / 100',
              hint: loc.t("trustScoreHint"),
              title: loc.t("trustScoreLabel"),
              color: trust >= 70
                  ? const Color(0xFF10B981)
                  : trust >= 35
                  ? const Color(0xFF3B82F6)
                  : const Color(0xFF9CA3AF),
            ),
          if (rank != null)
            _TrustChip(
              icon: FontAwesomeIcons.rankingStar,
              value: '$rank',
              hint: loc.t("influenceRankHint"),
              title: loc.t("influenceRankLabel"),
              color: const Color(0xFF8B5CF6),
            ),
        ],
      ),
    );
  }
}

class _TrustChip extends ConsumerWidget {
  final FaIconData icon;
  final String value;
  final String title;
  final String hint;
  final Color color;
  const _TrustChip({
    required this.icon,
    required this.value,
    required this.title,
    required this.hint,
    required this.color,
  });

  void _showInfo(BuildContext context) {
    TeqDialog.show<void>(
      context: context,
      title: title,
      message: hint,
      primaryButtonText: 'Tamam',
      onPrimaryPressed: () => Navigator.pop(context),
    );
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Container(
      padding: const EdgeInsets.fromLTRB(6, 2, 4, 2),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.12),
        borderRadius: BorderRadius.circular(20),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          FaIcon(icon, size: 10, color: color),
          const SizedBox(width: 3),
          Text(
            value,
            style: TextStyle(
              fontSize: 10,
              color: color,
              fontWeight: FontWeight.w600,
            ),
          ),
          const SizedBox(width: 2),
          GestureDetector(
            onTap: () => _showInfo(context),
            child: Icon(
              Icons.help_outline,
              size: 11,
              color: color.withValues(alpha: 0.55),
            ),
          ),
        ],
      ),
    );
  }
}

class ListingDeepLinkLoader extends ConsumerStatefulWidget {
  final int listingId;
  const ListingDeepLinkLoader({super.key, required this.listingId});

  @override
  ConsumerState<ListingDeepLinkLoader> createState() => _ListingDeepLinkLoaderState();
}

class _ListingDeepLinkLoaderState extends ConsumerState<ListingDeepLinkLoader> {
  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final token = await StorageService.getToken();
      final headers = <String, String>{
        'Content-Type': 'application/json',
        if (token != null) 'Authorization': 'Bearer $token',
      };
      final resp = await http.get(
        Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/listings/${widget.listingId}'),
        headers: headers,
      );
      if (!mounted || !context.mounted) return;
      if (resp.statusCode == 200) {
        final listing = jsonDecode(resp.body) as Map<String, dynamic>;
        Navigator.of(context).pushReplacement(
          MaterialPageRoute(
            builder: (_) => ListingDetailScreen(listing: listing),
          ),
        );
      } else {
        Navigator.of(context).pop();
      }
    } catch (_) {
      if (mounted && context.mounted) Navigator.of(context).pop();
    }
  }

  @override
  Widget build(BuildContext context) {
    return const Scaffold(body: Center(child: CircularProgressIndicator()));
  }
}

// ── Yardımcı widget ───────────────────────────────────────────────────────────

class _BoostRow extends ConsumerWidget {
  final IconData icon;
  final String label;
  final String value;
  final Color? valueColor;

  const _BoostRow({
    required this.icon,
    required this.label,
    required this.value,
    this.valueColor,
  });

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 4),
      child: Row(
        children: [
          Icon(icon, size: 16, color: const Color(0xFFF97316)),
          const SizedBox(width: 8),
          Text(label, style: const TextStyle(fontSize: 13)),
          const Spacer(),
          Text(
            value,
            style: TextStyle(
              fontSize: 13,
              fontWeight: FontWeight.w700,
              color: valueColor,
            ),
          ),
        ],
      ),
    );
  }
}
