import 'dart:async';
import 'dart:convert';
import 'dart:ui' show ImageFilter;
import 'package:intl/intl.dart';
import 'package:permission_handler/permission_handler.dart';
import '../../utils/number_formatter.dart';
import 'package:cached_network_image/cached_network_image.dart';
import '../../services/image_cache_manager.dart';
import 'package:http/http.dart' as http;
import 'package:video_player/video_player.dart';
import 'package:confetti/confetti.dart';
import 'package:flutter/material.dart';
import '../../ui_library/components/overlays/teq_toast.dart';
import '../../services/localization_service.dart';
import '../../utils/error_helper.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:livekit_client/livekit_client.dart';
import 'package:wakelock_plus/wakelock_plus.dart';
import 'package:teqlif/core/network/api_client.dart';
import '../../config/theme.dart';
import '../../models/stream.dart';
import '../../services/storage_service.dart';
import '../../services/stream_service.dart';
import '../../services/wallet_service.dart';
import '../../services/call_service.dart';
import '../../widgets/live/gift_hud.dart';
import '../main_screen.dart';
import '../../widgets/live/hype_meter_widget.dart';
import '../../widgets/commerce_panel_wrapper.dart';
import '../../widgets/chat_panel.dart';
import '../../widgets/live/cohost_mod_sheet.dart';
import '../../widgets/live/floating_hearts.dart';
import '../../widgets/live/raid_ended_overlay.dart';
import '../../widgets/live/viewer_top_bar.dart';
import '../../widgets/live/live_press_btn.dart';
import '../../providers/pip_provider.dart';
import '../../services/pip_service.dart';
import '../public_profile_screen.dart';
import '../profile_screen.dart';
import '../listing_detail_screen.dart';
import '../../services/feed_telemetry_service.dart';
import '../../services/analytics_service.dart';

import '../../services/feed_manager.dart';
import '../../services/listing_video_manager.dart';
import '../../services/stream_connection_manager.dart';
import 'viewmodels/swipe_live_view_model.dart';
import '../../services/push_notification_service.dart';
import '../../services/category_service.dart';
import '../../utils/snackbar_helper.dart';
import '../../core/user_tier.dart';
import '../../widgets/tier_badge.dart';
import '../../providers/countdown_provider.dart';
import '../../widgets/live/countdown_overlay.dart';

// ── SwipeLiveScreen ──────────────────────────────────────────────────────────

class SwipeLiveScreen extends ConsumerStatefulWidget {
  final List<StreamOut> streams;
  final int initialIndex;
  final bool isStandalone;

  const SwipeLiveScreen({
    super.key,
    required this.streams,
    required this.initialIndex,
    this.isStandalone = false,
  });

  /// Tek bir yayına doğrudan streamId ile katılmak için kullanılır.
  /// SwipeLiveScreen iç yapısı lazy token çekeceğinden önceden joinStream
  /// çağırmaya gerek yoktur.
  factory SwipeLiveScreen.single({required int streamId}) {
    return SwipeLiveScreen(
      streams: [
        StreamOut(
          id: streamId,
          roomName: '',
          title: '',
          category: '',
          viewerCount: 0,
          host: StreamHost(id: 0, username: ''),
        ),
      ],
      initialIndex: 0,
      isStandalone: true,
    );
  }

  /// Tam veriyle doğrudan yayına katılmak için kullanılır.
  factory SwipeLiveScreen.fromStream(StreamOut stream) {
    return SwipeLiveScreen(
      streams: [stream],
      initialIndex: 0,
    );
  }

  @override
  ConsumerState<SwipeLiveScreen> createState() => _SwipeLiveScreenState();
}

class _SwipeLiveScreenState extends ConsumerState<SwipeLiveScreen> {
  static int activeScreenCount = 0;
  bool _isCoHostLocked = false;

  late final PageController _pageCtrl;
  int _currentPage = 0;

  final SwipeFeedManager _feedManager = SwipeFeedManager();
  final StreamConnectionManager _connectionManager = StreamConnectionManager.instance;

  bool _fetchingListings = false;
  int? _polledEndedStreamId;

  // Davranış takibi: yayın izleme süresine göre ilan sayısı güncellenir
  final List<int> _recentDwells = []; // son 10 yayın dwell süresi (ms)
  int _currentListingsPerGroup = 2;
  int? _dwellStart;        // mevcut yayın sayfasına girildiği an (ms epoch)
  int? _listingPageStart;  // mevcut ilan sayfasına girildiği an (ms epoch)


  int _listingPage = 0;
  bool _hasMoreListings = true;
  
  // Kişiselleştirme — tercih edilen ilan kategorileri (backend'den gelir)
  List<String> _preferredListingCategories = [];
  // Backend'e gönderilmeyi bekleyen event batch
  final List<Map<String, dynamic>> _pendingEvents = [];
  final String _sessionId = DateTime.now().millisecondsSinceEpoch.toString();

  Timer? _streamCheckTimer;
  Timer? _gcTimer;
  StreamSubscription<Map<String, dynamic>>? _notifSub;
  bool _isRefreshingLive = false;
  bool _isCallActive = false;

  VoidCallback? _pipAction;

  // Swipe sırasında erken prefetch için takip edilen hedef sayfa
  int? _swipePrefetchTarget;

  @override
  void initState() {
    super.initState();
    _callService = ref.read(callServiceProvider);
    _streamService = ref.read(streamServiceProvider);
    _callService.preventCallScreenAutoOpen.value = true;
    activeScreenCount++;
    SystemChrome.setEnabledSystemUIMode(SystemUiMode.immersiveSticky);
    WakelockPlus.enable();
    if (PipService.isVisible) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted) return;
        ProviderScope.containerOf(context, listen: false)
            .read(pipProvider.notifier)
            .disablePip(disconnectRoom: false);
        PipService.hidePip();
      });
    }
    
    _feedManager.init(
      initialStreams: widget.streams, 
      initialIndex: widget.initialIndex,
    );
    _currentPage = _feedManager.getPageForLiveIndex(widget.initialIndex);
    _pageCtrl = PageController(initialPage: _currentPage);
    _pageCtrl.addListener(_onPageScroll);
    
    _loadListingFeed();
    _dwellStart = DateTime.now().millisecondsSinceEpoch;
    
    if (widget.streams.length == 1) {
      _expandFromSingleMode(widget.streams[0].id);
    }
    
    // Uygulama ilk açıldığında aktif ve prefetch yayınlarını anında bağla
    _updateViewportConnections();
    
    _fetchPersonalizedConfig();
    // Her 15 saniyede canlı yayın durumunu kontrol et
    _streamCheckTimer = Timer.periodic(const Duration(seconds: 15), (_) {
      if (mounted && !_isRefreshingLive && !_isWatchingLiveStream()) _refreshLiveStreams();
    });
    // Her 60 saniyede Flutter image cache'in LRU baskısını tetikle.
    // Uzun oturumlarda viewport dışı görsel belleğini geri verir.
    _gcTimer = Timer.periodic(const Duration(seconds: 60), (_) {
      if (!mounted) return;
      // 20MB eşiği aşıldığında LRU cache'i temizle.
      // Aktif SwipeLive sayfasının görselleri hemen yeniden yüklenir; kullanıcı fark etmez.
      final cache = PaintingBinding.instance.imageCache;
      if (cache.currentSizeBytes > 20 * 1024 * 1024) {
        cache.clear();
      }
    });

    _notifSub = PushNotificationService.notificationStream.stream.listen((data) {
      // Eğer foreground (boş map) veya stream_started bildirimi gelirse feed'i güncelle
      final type = data['type'] as String?;
      if ((data.isEmpty || type == 'stream_started') && mounted && !_isRefreshingLive && !_isWatchingLiveStream()) {
        _refreshLiveStreams();
      }
    });

    globalIsLiveTabVisible.addListener(_onVisibilityChanged);
    _callService.state.addListener(_onCallStateChanged);
  }

  void _onCallStateChanged() {
    final status = _callService.state.value.status;
    final isCallActive = status != CallStatus.idle &&
                         status != CallStatus.ended;
    
    if (_isCallActive != isCallActive) {
      _isCallActive = isCallActive;
      debugPrint('[LIVE_SCREEN_CALL][${DateTime.now().toIso8601String()}] SwipeLiveScreen call state changed. isCallActive: $_isCallActive');
      _connectionManager.setCallActive(_isCallActive);
    }
  }

  void _onVisibilityChanged() {
    _updateViewportConnections();
  }

  Future<void> _fetchPersonalizedConfig() async {
    final config = await ref.read(swipeLiveViewModelProvider.notifier).getSwipeLiveConfig();
    if (!mounted || config == null) return;
    final isSingle = widget.streams.length == 1 && widget.streams[0].roomName.isEmpty;
    setState(() {
      int lpg = 2;
      if (_recentDwells.isEmpty) {
        lpg = config.listingsPerGroup;
      } else {
        final avgMs = _recentDwells.reduce((a, b) => a + b) / _recentDwells.length;
        if (avgMs > 15000) {
          lpg = 1;
        } else if (avgMs < 3000) {
          lpg = 3;
        } else {
          lpg = 2;
        }
      }
      
      _currentListingsPerGroup = lpg;
      if (!isSingle && config.streams.isNotEmpty) {
        _feedManager.updateConfig(
          streams: config.streams,
          listingsPerGroup: _currentListingsPerGroup,
          preferredCategories: config.preferredListingCategories,
          currentIndex: _currentPage,
        );
      }
      _preferredListingCategories = config.preferredListingCategories;
    });
  }

  // dispose()'da ref geçersiz olduğundan önceden kaydedilir.
  late CallService _callService;
  late StreamService _streamService;

  ProviderContainer? _container;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _container ??= ProviderScope.containerOf(context, listen: false);
  }

  @override
  void dispose() {
    _callService.preventCallScreenAutoOpen.value = false;
    globalIsLiveTabVisible.removeListener(_onVisibilityChanged);
    _callService.state.removeListener(_onCallStateChanged);
    activeScreenCount--;
    _notifSub?.cancel();
    _streamCheckTimer?.cancel();
    _gcTimer?.cancel();
    _pageCtrl.removeListener(_onPageScroll);
    _pageCtrl.dispose();
    WakelockPlus.disable();
    SystemChrome.setEnabledSystemUIMode(SystemUiMode.edgeToEdge);
    _flushPendingEvents(); // oturum kapanırken bekleyen eventleri gönder
    
    // PiP aktifse, ilgili yayını korumak için exclude listesine al
    final pip = _container?.read(pipProvider);
    final pipStreamId = (pip?.isActive ?? false) ? pip?.currentStreamId : null;
    debugPrint('[${DateTime.now().toString()}] [EVENT: PIP_DEBUG] SwipeLiveScreen dispose. pipStreamId to exclude: $pipStreamId');
    
    if (activeScreenCount == 0) {
      _connectionManager.clearViewport(excludeStreamId: pipStreamId);
      // ExoPlayer controller'larını da serbest bırak — dispose() zincirinde
      // beklemeye gerek kalmadan MediaCodec pipeline'larını kapat.
      ListingVideoManager.instance.disposeAll();
    } else {
      debugPrint('[${DateTime.now().toString()}] [EVENT: PIP_DEBUG] SwipeLiveScreen dispose skipped clearViewport because activeScreenCount is $activeScreenCount');
    }
    super.dispose();
  }

  void _flushPendingEvents() {
    if (_pendingEvents.isEmpty) return;
    final toSend = List<Map<String, dynamic>>.from(_pendingEvents);
    _pendingEvents.clear();
    _streamService.sendSwipeLiveEvents(toSend);
  }

  void _trackStreamDwell(int dwellMs) {
    _recentDwells.add(dwellMs);
    if (_recentDwells.length > 10) _recentDwells.removeAt(0);

    // Dinamik listingsPerGroup güncellemesi
    final avgMs = _recentDwells.reduce((a, b) => a + b) / _recentDwells.length;
    int newLpg = 2;
    if (avgMs > 15000) {
      newLpg = 1;
    } else if (avgMs < 3000) {
      newLpg = 3;
    } else {
      newLpg = 2;
    }

    if (_currentListingsPerGroup != newLpg) {
      setState(() {
        _currentListingsPerGroup = newLpg;
        _feedManager.updateConfig(
          streams: _feedManager.activeStreams,
          listingsPerGroup: _currentListingsPerGroup,
          preferredCategories: _preferredListingCategories,
          currentIndex: _currentPage,
        );
      });
      debugPrint('[${DateTime.now().toString()}] [EVENT: CTR_UPDATE] listingsPerGroup updated to $_currentListingsPerGroup based on avg dwell: $avgMs ms');
    }
  }

  /// Swipe animasyonu %35'i geçtiğinde hedef yayın için erken prefetch başlatır.
  /// _onPageChanged'den önce çalışır — WebRTC handshake swipe animasyonuyla paralel ilerler.
  void _onPageScroll() {
    final page = _pageCtrl.page;
    if (page == null) return;

    final lower = page.floor();
    final upper = page.ceil();
    if (lower == upper) {
      _swipePrefetchTarget = null;
      return;
    }

    final fraction = page - lower;
    final target = fraction >= 0.35 ? upper : (fraction <= -0.35 ? lower : null);
    if (target == null || target == _swipePrefetchTarget || target == _currentPage) return;
    _swipePrefetchTarget = target;

    final item = _feedManager.getItemAt(target);
    if (item is LiveFeedItem) {
      _connectionManager.prefetchNow(item.stream.id);
    }
  }

  void _onPageChanged(int page) {
    final direction = page > _currentPage ? 'SWIPE_UP' : 'SWIPE_DOWN';
    debugPrint('[${DateTime.now().toString()}] [EVENT: $direction] from index: $_currentPage to index: $page');
    if (_currentPage == page) return;
    final now = DateTime.now().millisecondsSinceEpoch;
    final prevItem = _feedManager.getItemAt(_currentPage);

    // ── Önceki sayfa yayınsa: dwell ölç ──
    if (_dwellStart != null && prevItem is LiveFeedItem) {
      final dwellMs = now - _dwellStart!;
      _trackStreamDwell(dwellMs);
      _recordStreamEvent(prevItem.stream, dwellMs);
      
      // Kullanıcı biten yayını geçiyorsa, artık o yayını feed'de ilan ile değiştir.
      // Böylece geri döndüğünde kapanmış yayın değil, yerine gelen yeni ilanı görecek.
      if (prevItem.stream.id == _polledEndedStreamId) {
        _feedManager.replaceStreamWithListing(_polledEndedStreamId!);
        _polledEndedStreamId = null;
      }
    }
    
    // ── Önceki sayfa ilansa ──
    if (_listingPageStart != null && prevItem is ListingFeedItem) {
      final dwellMs = now - _listingPageStart!;
      final eventType = dwellMs < 1500 ? 'skip' : (dwellMs <= 4000 ? 'glance' : 'dwell');
      _recordListingEvent(
        prevItem.data['id'],
        eventType,
        dwellMs: dwellMs,
        listingCategory: (prevItem.data['category'] as String?) ?? '',
        listingSubcategory: (prevItem.data['subcategory'] as String?) ?? '',
        slotIndex: _currentPage,
      );
    }

    setState(() {
      _currentPage = page;
    });
    _dwellStart = now;
    _listingPageStart = now;

    // Viewport hesaplama ve ConnectionManager'ı güncelleme
    _updateViewportConnections();

    // İlanlar için pagination
    if (_feedManager.needsMoreListings) {
      _loadListingFeed(loadMore: true);
    }
    
    // Canlı yayınlar için pagination (feed sona yaklaştığında)
    if (_feedManager.needsMoreLiveStreams && !_isRefreshingLive) {
      _refreshLiveStreams();
    }
    
    // Her 20 event'te batch gönder
    if (_pendingEvents.length >= 20) _flushPendingEvents();
  }

  void _updateViewportConnections() {
    if (!widget.isStandalone && !globalIsLiveTabVisible.value) {
      debugPrint('[LIVE_SCREEN_CALL][${DateTime.now().toIso8601String()}] Forcing clearViewport. Tab visible: ${globalIsLiveTabVisible.value}');
      _connectionManager.clearViewport();
      return;
    }

    debugPrint('[${DateTime.now().toString()}] [EVENT: VIEWPORT_UPDATE_CALLED] for _currentPage: $_currentPage');
    
    int activeId = -1;
    final nextIds = <int>{};
    final farIds = <int>{};

    int activeListingId = -1;
    final nextListingIds = <int>{};
    final cacheListingIds = <int>{};
    final listingUrls = <int, String>{};

    for (int i = _currentPage - 5; i <= _currentPage + 5; i++) {
      if (i < 0) continue;
      final item = _feedManager.getItemAt(i);
      if (item is LiveFeedItem) {
        final dist = (i - _currentPage).abs();
        if (dist <= 4) {
          if (dist == 0) {
            activeId = item.stream.id;
          } else if (dist <= 2) {
            nextIds.add(item.stream.id);
          } else {
            farIds.add(item.stream.id);
          }
        }
      } else if (item is ListingFeedItem) {
        final lidStr = item.data['id']?.toString() ?? '0';
        final lid = int.tryParse(lidStr) ?? 0;
        
        String? videoUrl = item.data['video_url'] as String?;
        if (videoUrl == null || videoUrl.isEmpty) {
          if (item.data['media'] != null && item.data['media'] is List) {
            final mediaList = item.data['media'] as List;
            for (final m in mediaList) {
              if (m['media_type'] == 'video') {
                videoUrl = m['media_url'];
                break;
              }
            }
          }
        }
        
        if (lid > 0 && videoUrl != null && videoUrl.isNotEmpty) {
          listingUrls[lid] = videoUrl;
          cacheListingIds.add(lid);
          
          if (i == _currentPage) {
            activeListingId = lid;
          } else if ((i - _currentPage).abs() <= 2) {
            nextListingIds.add(lid);
          }
        }
      }
    }

    // ── Eğer mevcut yayın bittiyse (Raid ekranı gösterilecekse) Raid hedeflerini prefetch et ──
    final isActiveStreamEnded = activeId > 0 && _feedManager.isStreamEnded(activeId);
    if (isActiveStreamEnded) {
      final raidTargets = _feedManager.activeStreams;
      for (int i = 0; i < raidTargets.length && i < 4; i++) {
        if (raidTargets[i].id != activeId) {
          nextIds.add(raidTargets[i].id);
        }
      }
    }

    _connectionManager.updateViewport(
      activeStreamId: activeId,
      nextStreamIds: nextIds,
      farStreamIds: farIds,
    );

    ListingVideoManager.instance.updateViewport(
      activeId: activeListingId,
      nextIds: nextListingIds,
      cacheIds: cacheListingIds,
      urls: listingUrls,
    );
  }

  void _recordStreamEvent(StreamOut stream, int dwellMs) {
    _pendingEvents.add({
      'stream_id': stream.id,
      'listing_id': 0,
      'event_type': dwellMs < 3000 ? 'skip' : (dwellMs <= 10000 ? 'glance' : 'dwell'),
      'dwell_ms': dwellMs,
      'stream_category': stream.category,
      'stream_subcategory': stream.subcategory ?? '',
      'listing_category': '',
      'listing_subcategory': '',
      'listings_seen': 0,
      'slot_index': _currentPage,
      'session_id': _sessionId,
    });
  }

  void _recordEngagementEvent(StreamOut stream, String eventType) {
    _pendingEvents.add({
      'stream_id': stream.id,
      'listing_id': 0,
      'event_type': eventType,
      'dwell_ms': 0,
      'stream_category': stream.category,
      'stream_subcategory': stream.subcategory ?? '',
      'listing_category': '',
      'listing_subcategory': '',
      'listings_seen': 0,
      'slot_index': _currentPage,
      'session_id': _sessionId,
    });
    if (_pendingEvents.length >= 20) _flushPendingEvents();
  }

  void _recordListingEvent(int listingId, String eventType, {int dwellMs = 0, String listingCategory = '', String listingSubcategory = '', int slotIndex = 0}) {
    final stream = _getCurrentStream();
    _pendingEvents.add({
      'stream_id': 0,
      'listing_id': listingId,
      'event_type': eventType,
      'dwell_ms': dwellMs,
      'stream_category': stream?.category ?? '',
      'stream_subcategory': stream?.subcategory ?? '',
      'listing_category': listingCategory,
      'listing_subcategory': listingSubcategory,
      'listings_seen': 0,
      'slot_index': _currentPage,
      'session_id': _sessionId,
    });
  }

  void _onStreamEnded(int streamId) {
    setState(() {
      final session = _connectionManager.getSession(streamId);
      session.streamEnded = true;
      session.update();
      _feedManager.markStreamEnded(streamId);
      _polledEndedStreamId = streamId;
    });
  }

  StreamOut? _getCurrentStream() {
    final item = _feedManager.getItemAt(_currentPage);
    return item is LiveFeedItem ? item.stream : null;
  }

  /// Kullanıcı şu an bir canlı yayın sayfasındaysa true döner.
  /// Feed yenileme bu durumda atlanır — sayfa kayması yaşanmasın.
  bool _isWatchingLiveStream() {
    final item = _feedManager.getItemAt(_currentPage);
    return item is LiveFeedItem;
  }

  Future<void> _refreshLiveStreams() async {
    if (_isRefreshingLive) return;
    try {
      _isRefreshingLive = true;
      final fresh = await ref.read(swipeLiveViewModelProvider.notifier).getActiveStreams();
      if (mounted) {
        setState(() {
          _feedManager.updateConfig(
            streams: fresh,
            listingsPerGroup: _currentListingsPerGroup,
            preferredCategories: _preferredListingCategories,
            currentIndex: _currentPage,
          );
        });
        // Listing sayfasındayken _updateViewportConnections() çağırmıyoruz.
        // Çağrılırsa ListingVideoManager aktif controller'ı dispose eder;
        // kullanıcı ListingDetailScreen'den geri döndüğünde _ctrl null/dispose
        // olur ve 10+ saniyelik ANR'a yol açar. Viewport, kullanıcı sayfa
        // değiştirdiğinde zaten güncelleniyor; buradaki çağrı gereksiz.
        if (_isWatchingLiveStream()) {
          _updateViewportConnections();
        }
      }
    } catch (_) {
    } finally {
      if (mounted) _isRefreshingLive = false;
    }
  }

  Future<void> _expandFromSingleMode(int targetId) async {
    try {
      final fresh = await ref.read(swipeLiveViewModelProvider.notifier).getActiveStreams();
      final target = fresh.firstWhere(
        (s) => s.id == targetId,
        orElse: () => widget.streams[0],
      );
      final others = fresh.where((s) => s.id != targetId).toList();
      final expanded = [target, ...others];
      setState(() {
        _feedManager.updateConfig(
          streams: expanded,
          listingsPerGroup: _currentListingsPerGroup,
          preferredCategories: _preferredListingCategories,
          currentIndex: _currentPage,
        );
      });
      _loadListingFeed();
    } catch (_) {}
  }

  Future<void> _loadListingFeed({bool loadMore = false}) async {
    if (_fetchingListings || !_hasMoreListings) return;
    _fetchingListings = true;
    try {
      if (loadMore) {
        _listingPage++;
      } else {
        _listingPage = 0;
      }
      
      final token = await StorageService.getToken();
      final resp = await http.get(
        Uri.parse('${ref.read(apiClientProvider).config.baseUrl}/listings/swipe-feed?limit=10&page=$_listingPage'),
        headers: {
          'Content-Type': 'application/json',
          if (token != null) 'Authorization': 'Bearer $token',
        },
      ).timeout(const Duration(seconds: 5));
      
      if (resp.statusCode != 200) {
        if (loadMore) _listingPage--;
        return;
      }
      
      final List<dynamic> raw = jsonDecode(resp.body) as List<dynamic>;
      if (raw.isEmpty) {
        _hasMoreListings = false;
        if (!mounted) return;
      }
      
      if (!mounted) return;
      setState(() {
        final newItems = List<Map<String, dynamic>>.from(raw);
        if (_preferredListingCategories.isNotEmpty) {
          newItems.sort((a, b) {
            final catA = a['category']?.toString() ?? '';
            final catB = b['category']?.toString() ?? '';
            final rankA = _preferredListingCategories.indexOf(catA);
            final rankB = _preferredListingCategories.indexOf(catB);
            return (rankA < 0 ? 999 : rankA).compareTo(rankB < 0 ? 999 : rankB);
          });
        }
        _feedManager.addListings(newItems);
      });
      // Feed güncellendiyse (viewport'a ilan girdiyse) videoları pre-initialize et
      _updateViewportConnections();
    } catch (e) {
      debugPrint('[SwipeLive] listing feed hata: $e');
      if (loadMore) _listingPage--;
    } finally {
      _fetchingListings = false;
    }
  }

  @override
  Widget build(BuildContext context) {
    return PopScope(
      canPop: true,
      onPopInvokedWithResult: (didPop, _) {
        if (didPop) _pipAction?.call();
      },
      child: Scaffold(
      backgroundColor: Colors.black,
      resizeToAvoidBottomInset: false,
      body: NotificationListener<ScrollUpdateNotification>(
        onNotification: (info) {
          if (info.metrics.axis == Axis.vertical) {
            final page = _pageCtrl.page;
            if (page != null) {
              final isDragging = (page - page.roundToDouble()).abs() > 0.01;
              final activeItem = _feedManager.getItemAt(_currentPage);
              if (activeItem is ListingFeedItem) {
                final lidStr = activeItem.data['id']?.toString() ?? '0';
                final lid = int.tryParse(lidStr) ?? 0;
                final ctrl = ListingVideoManager.instance.getController(lid);
                if (isDragging) {
                  ctrl?.setVolume(0.0); // Kaydırma anında sesi şak diye kes
                } else {
                  ctrl?.setVolume(1.0); // Bırakırsa geri aç
                }
              }
            }
          }
          return false;
        },
        child: PageView.builder(
          controller: _pageCtrl,
          scrollDirection: Axis.vertical,
          physics: _isCoHostLocked ? const NeverScrollableScrollPhysics() : const PageScrollPhysics(),
          onPageChanged: _onPageChanged,
          itemCount: null,
          itemBuilder: (_, i) {
            final item = _feedManager.getItemAt(i);
          return switch (item) {
            LiveFeedItem(:final stream) => _SwipeLivePage(
                key: ValueKey('live_${stream.id}_$i'),
                stream: stream,
                session: _connectionManager.getSession(stream.id),
                isActive: i == _currentPage,
                isEnded: _feedManager.isStreamEnded(stream.id),
                onStreamEnded: () => _onStreamEnded(stream.id),
                onPipActionChanged: (cb) { _pipAction = cb; },
                onEngagementEvent: (type) => _recordEngagementEvent(stream, type),
                onCoHostStateChanged: (locked) {
                  if (mounted && _isCoHostLocked != locked) {
                    setState(() => _isCoHostLocked = locked);
                  }
                },
                onRaidTargetSelected: (targetId) {
                  final targetPage = _feedManager.getNextPageForStreamId(targetId, _currentPage);
                  if (targetPage != null) {
                    _pageCtrl.jumpToPage(targetPage);
                  }
                },
              ),
            ListingFeedItem(:final data) => _ListingVideoPage(
                key: ValueKey('listing_${data['id']}_$i'),
                listing: data,
                isActive: i == _currentPage,
                slotIndex: i,
                streamCategory: _getCurrentStream()?.category ?? '',
                onSwipeLiveEvent: _recordListingEvent,
              ),
            LoadingFeedItem() => ColoredBox(
                key: ValueKey('loading_$i'),
                color: Colors.black,
              ),
          };
        },
      ),
      ),
      ),
    );
  }
}

// ── Tek yayın sayfası ────────────────────────────────────────────────────────

class _SwipeLivePage extends ConsumerStatefulWidget {
  final StreamOut stream;
  final LiveSession session;
  final bool isActive;
  final VoidCallback? onStreamEnded;
  final void Function(VoidCallback?)? onPipActionChanged;
  final void Function(String eventType)? onEngagementEvent;
  final void Function(int targetStreamId)? onRaidTargetSelected;
  final ValueChanged<bool>? onCoHostStateChanged;
  final bool isEnded;

  const _SwipeLivePage({
    super.key,
    required this.stream,
    required this.session,
    required this.isActive,
    this.isEnded = false,
    this.onStreamEnded,
    this.onPipActionChanged,
    this.onEngagementEvent,
    this.onRaidTargetSelected,
    this.onCoHostStateChanged,
  });

  @override
  ConsumerState<_SwipeLivePage> createState() => _SwipeLivePageState();
}

class _SwipeLivePageState extends ConsumerState<_SwipeLivePage>
    with AutomaticKeepAliveClientMixin, WidgetsBindingObserver {
  
  bool _isCoHost = false;
  bool _isSelfCoHostValue = false;
  bool get _isSelfCoHost => _isSelfCoHostValue;
  set _isSelfCoHost(bool val) {
    if (_isSelfCoHostValue != val) {
      _isSelfCoHostValue = val;
      if (widget.isActive) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) widget.onCoHostStateChanged?.call(val);
        });
      }
    }
  }

  bool _selfMuted = false;
  bool _kicked = false;
  
  double? _pipTop;
  double? _pipLeft;
  final Set<String> _coHostMutedUsers = {};
  final _heartsKey = GlobalKey<FloatingHeartsState>();
  Timer? _likeThrottleTimer;
  bool _likeThrottlePending = false;
  int _pendingOwnLikes = 0;
  
  LocalVideoTrack? _localVideoTrack;
  String? _myUsername;
  // single() modunda token geldikten sonra doldurulur
  String? _resolvedTitle;
  String? _resolvedHostUsername;
  
  int _viewerCount = 0;

  // Kazanan konfetisi
  late ConfettiController _confettiController;
  // Hediye HUD overlay
  OverlayEntry? _giftHudEntry;
  Timer? _giftHudTimer;
  final _hypeScore = ValueNotifier<int>(0);

  @override
  bool get wantKeepAlive => widget.session.isConnected;

  @override
  void initState() {
    super.initState();
    _viewerCount = widget.stream.viewerCount;
    StorageService.getUserInfo().then((info) {
      if (mounted && info != null) {
        setState(() => _myUsername = info['username'] as String?);
      }
    });
    
    // Eğer oturum daha önceden yetkilendirilmişse (örn: PiP'den dönüldüğünde)
    // Co-host state'ini mevcut session'dan geri yükle
    if (widget.session.localVideoTrack != null) {
      _isSelfCoHost = true;
      _localVideoTrack = widget.session.localVideoTrack;
    }
    
    _confettiController = ConfettiController(duration: const Duration(seconds: 3));
    WidgetsBinding.instance.addObserver(this);
    widget.session.addListener(_onSessionUpdated);
    if (widget.isActive) {
      widget.onPipActionChanged?.call(_pipForBackGesture);
    }
  }

  @override
  void didUpdateWidget(_SwipeLivePage old) {
    super.didUpdateWidget(old);
    if (old.session != widget.session) {
      if (!old.session.isDisposed) {
        old.session.removeListener(_onSessionUpdated);
      }
      widget.session.addListener(_onSessionUpdated);
    }
    
    if (widget.isActive && !old.isActive) {
      widget.onPipActionChanged?.call(_pipForBackGesture);
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) widget.onCoHostStateChanged?.call(_isSelfCoHost);
      });
      if (widget.session.isConnected) {
        ref.read(analyticsServiceProvider).logInteraction(
          itemId: widget.stream.id,
          itemType: 'stream',
          interactionType: 'swipe_impression',
        );
      }
    } else if (!widget.isActive && old.isActive) {
      widget.onPipActionChanged?.call(null);
    }
  }

  void _onSessionUpdated() {
    if (!mounted) return;

    if (widget.session.localVideoTrack != null && (_localVideoTrack == null || !_isSelfCoHost)) {
      _isSelfCoHost = true;
      _localVideoTrack = widget.session.localVideoTrack;
    }

    setState(() {});
    updateKeepAlive();
    
    if (_resolvedTitle == null && widget.session.token != null) {
      setState(() {
        _resolvedTitle = widget.session.token?.title;
        _resolvedHostUsername = widget.session.token?.hostUsername;
      });
    }
  }

  @override
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed) return;
    if (!_isSelfCoHost) return;
    _recheckCoHostPermissionsAfterResume();
  }

  Future<void> _recheckCoHostPermissionsAfterResume() async {
    final camStatus = await Permission.camera.status;
    final micStatus = await Permission.microphone.status;
    if (!mounted) return;
    final loc = ref.read(localizationProvider);
    final room = widget.session.room;
    if (!camStatus.isGranted && _localVideoTrack != null) {
      setState(() => _localVideoTrack = null);
      try { await room?.localParticipant?.setCameraEnabled(false); } catch (_) {}
      TeqToast.warning(loc.tOr('permCameraRevoked', 'Kamera izni kaldırıldı'));
    }
    if (!micStatus.isGranted && !_selfMuted) {
      setState(() => _selfMuted = true);
      try { await room?.localParticipant?.setMicrophoneEnabled(false); } catch (_) {}
      TeqToast.warning(loc.tOr('permMicRevoked', 'Mikrofon izni kaldırıldı'));
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    if (!widget.session.isDisposed) {
      widget.session.removeListener(_onSessionUpdated);
    }
    _confettiController.dispose();
    _giftHudTimer?.cancel();
    _giftHudEntry?.remove();
    _hypeScore.dispose();
    _likeThrottleTimer?.cancel();
    super.dispose();
  }

  void _showGiftHud(String sender, String giftName, int cost) {
    if (!mounted || !widget.isActive) return;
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

  Future<void> _showGiftSheet() async {
    final hostUsername = _resolvedHostUsername ?? widget.stream.host.username;
    if (hostUsername.isEmpty) return;
    ref.read(analyticsServiceProvider).logInteraction(
      itemId: widget.stream.id,
      itemType: 'stream',
      interactionType: 'stream_gift_sheet_open',
    );

    final loc = ref.read(localizationProvider);
    // (backendKey, localizedLabel, cost) — backendKey DB'ye yazılır, label UI'da gösterilir
    final gifts = [
      ('clap',          loc.t('giftNameClap'),         1),
      ('tea',           loc.t('giftNameTea'),           5),
      ('fire',          loc.t('giftNameFire'),         10),
      ('diamond',       loc.t('giftNameDiamond'),      50),
      ('crown',         loc.t('giftNameCrown'),       100),
      ('golden_hammer', loc.t('giftNameGoldenHammer'),250),
      ('rocket',        loc.t('giftNameRocket'),      500),
      ('trophy',        loc.t('giftNameTrophy'),     1000),
    ];

    await showModalBottomSheet<void>(
      context: context,
      backgroundColor: Colors.transparent,
      builder: (ctx) => _GiftSheet(
        streamId: widget.stream.id,
        receiverUsername: hostUsername,
        gifts: gifts,
        onLoadBalanceRequired: () {
          Navigator.pop(ctx);
          _handleLoadBalance();
        },
      ),
    );
  }

  void _handleLoadBalance() {
    // 1. Get the root navigator before we are popped by PiP
    final nav = Navigator.of(context, rootNavigator: true);
    // 2. Enter PiP (which also pops the current SwipeLiveScreen)
    _enterPip();
    // 3. Push the Wallet screen on top
    nav.push(MaterialPageRoute(builder: (_) => const WalletScreen()));
  }

  void _onAuctionWon() {
    if (!widget.isActive) return;
    _confettiController.play();
    HapticFeedback.heavyImpact();
    Future.delayed(const Duration(milliseconds: 200), HapticFeedback.vibrate);
  }

  void _handleMuted() {
    if (!mounted) return;
    setState(() => _selfMuted = true);
    if (!widget.isActive) return;
    TeqToast.warning(ref.read(localizationProvider).t('swipeMutedInStream'), duration: const Duration(seconds: 4));
  }

  void _handleUnmuted() {
    if (!mounted) return;
    setState(() => _selfMuted = false);
    if (!widget.isActive) return;
    TeqToast.success(ref.read(localizationProvider).t('modUnmutedMsg'));
  }

  void _handleKicked() {
    if (!mounted || _kicked) return;
    _kicked = true;
    widget.session.room?.disconnect();
    if (!widget.isActive) return;
    TeqToast.error(ref.read(localizationProvider).t('kickedFromStream'), duration: const Duration(seconds: 4));
    Navigator.pushNamedAndRemoveUntil(context, '/home', (route) => false);
  }

  void _handleModPromotedSelf(String promotedBy) {
    if (!mounted || _isCoHost) return;
    setState(() => _isCoHost = true);
    if (!widget.isActive) return;
    TeqToast.success('$promotedBy ${ref.read(localizationProvider).t('swipeMadeModeratorBy')}', duration: const Duration(seconds: 5));
  }

  void _handleModDemotedSelf(String demotedBy) {
    if (!mounted) return;
    setState(() => _isCoHost = false);
    if (!widget.isActive) return;
    TeqToast.info(ref.read(localizationProvider).t('liveModDemotedSelf', {'username': demotedBy}), duration: const Duration(seconds: 4));
  }

  void _showCoHostInviteDialog(String hostUsername) {
    if (!widget.isActive) return;
    showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (ctx) {
        final loc = ref.read(localizationProvider);
        return AlertDialog(
          backgroundColor: const Color(0xFF1E293B),
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
          title: Row(
            children: [
              const Text('🎬', style: TextStyle(fontSize: 22)),
              const SizedBox(width: 8),
              Text(
                loc.t('liveStageInviteTitle'),
                style: const TextStyle(color: Colors.white, fontSize: 16, fontWeight: FontWeight.w700),
              ),
            ],
          ),
          content: Text(
            loc.t('liveStageInviteBody', {'hostUsername': hostUsername}),
            style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 14),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: Text(loc.t('auctionBuyNowReject'), style: const TextStyle(color: Color(0xFF64748B))),
            ),
            ElevatedButton(
              style: ElevatedButton.styleFrom(
                backgroundColor: const Color(0xFF6366F1),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
              ),
              onPressed: () => Navigator.pop(ctx, true),
              child: Text(loc.t('btnAcceptInvite'), style: const TextStyle(color: Colors.white)),
            ),
          ],
        );
      },
    ).then((accepted) {
      if (accepted == true) _acceptCoHostInvite();
    });
  }

  void _handleCoHostRemoved() {
    if (!mounted) return;
    StreamConnectionManager.instance.downgradeFromCoHost(widget.stream.id);
    setState(() {
      _isSelfCoHost = false;
      _localVideoTrack = null;
    });
    TeqToast.info(ref.read(localizationProvider).t('swipeRemovedFromStage'));
  }

  Future<void> _acceptCoHostInvite() async {
    try {
      await ref.read(swipeLivePageViewModelProvider(widget.stream.id).notifier).acceptAndUpgradeCoHost();
      if (mounted) {
        setState(() {
          _isSelfCoHost = true;
          _localVideoTrack = widget.session.localVideoTrack;
        });
      }
    } on CoHostPermissionException catch (_) {
      if (!mounted) return;
      final loc = ref.read(localizationProvider);
      showPermissionDeniedDialog(context, title: loc.t('permCameraRequired'), message: loc.t('permPermanentlyDenied'), openSettingsLabel: loc.t('permOpenSettings'), cancelLabel: loc.t('btnCancel'));
    } catch (e) {
      if (mounted) {
        handleError(e, ref.read(localizationProvider));
      }
    }
  }

  void _showCoHostModSheet(String targetUsername) {
    final isMuted = _coHostMutedUsers.contains(targetUsername);
    showModalBottomSheet(
      context: context,
      backgroundColor: Colors.transparent,
      builder: (ctx) => CoHostModSheet(
        streamId: widget.stream.id,
        username: targetUsername,
        isMuted: isMuted,
        onMuted:   () => setState(() => _coHostMutedUsers.add(targetUsername)),
        onUnmuted: () => setState(() => _coHostMutedUsers.remove(targetUsername)),
      ),
    );
  }



  void _onHeartTap() {
    HapticFeedback.lightImpact();
    _heartsKey.currentState?.addHeart(isLocal: true);
    _pendingOwnLikes++;
    if (_likeThrottleTimer?.isActive ?? false) {
      _likeThrottlePending = true;
    } else {
      _fireLikeRequest();
      _likeThrottleTimer = Timer(const Duration(milliseconds: 1500), () {
        if (_likeThrottlePending) {
          _likeThrottlePending = false;
          _fireLikeRequest();
        }
      });
    }
  }

  void _fireLikeRequest() {
    ref.read(swipeLivePageViewModelProvider(widget.stream.id).notifier).likeStream();
    widget.onEngagementEvent?.call('stream_heart');
  }

  Future<void> _leave({bool fromOverlay = false}) async {
    // onStreamEnded çağrılmaz — izleyici ayrılması yayının bitmesi değildir.
    // Yayın bitti flag'i sadece gerçek stream_ended/roomDeleted event'lerinde set edilmeli.

    // Navigasyondan ÖNCE kaynakları proaktif olarak serbest bırak.
    // dispose() zinciri navigasyon animasyonu bitene kadar (~300ms) çalışmaz;
    // bu sürede WebRTC, kamera ve ExoPlayer aktif kalmaya devam eder.

    // Co-host ise kamera/mikrofonu önce kapat (LED hemen söner)
    if (_isSelfCoHost) {
      try {
        await widget.session.room?.localParticipant?.setCameraEnabled(false);
        await widget.session.room?.localParticipant?.setMicrophoneEnabled(false);
      } catch (_) {}
    }

    if (mounted) {
      Navigator.pushNamedAndRemoveUntil(context, '/home', (route) => false);
    }
  }

  // iOS back gesture veya ← button'dan PiP kurulumu (senkron)
  void _pipForBackGesture() {
    final track = widget.session.hostVideoTrack;
    final room = widget.session.room;
    if (track == null || room == null) return; // Video yok, PiP açılamaz

    debugPrint('[${DateTime.now().toString()}] [EVENT: PIP_DEBUG] _pipForBackGesture called for stream: ${widget.stream.id}');
    ref.read(streamServiceProvider).pipEnter(widget.stream.id);

    ref.read(pipProvider.notifier).enablePip(
      streamId: widget.stream.id,
      roomName: _resolvedTitle ?? widget.stream.title,
      hostUsername: _resolvedHostUsername ?? widget.stream.host.username,
      room: room,
      track: track,
    );

    if (mounted) PipService.showPip(context);
  }

  // ← butonu için: PiP kur + geri git
  Future<void> _enterPip() async {
    final track = widget.session.hostVideoTrack;
    final room = widget.session.room;
    if (track == null || room == null) {
      await _leave();
      return;
    }
    _pipForBackGesture();
    if (mounted) Navigator.pop(context);
  }

  Future<void> _handleRaid(int targetStreamId) async {
    widget.onEngagementEvent?.call('raid_chose');
    
    // SwipeLive'da baskın seçildi — uygulamadan çıkma, biten yayını listeden çıkar
    widget.onStreamEnded?.call();
  }

  @override
  Widget build(BuildContext context) {
    super.build(context); // AutomaticKeepAliveClientMixin için gerekli
    final loc = ref.watch(localizationProvider);
    final topPad = MediaQuery.of(context).padding.top;
    final botPad = MediaQuery.of(context).padding.bottom;
    final hasThumbnail =
        widget.stream.thumbnailUrl != null && widget.stream.thumbnailUrl!.isNotEmpty;

    if (widget.isEnded) {
      debugPrint('[${DateTime.now().toString()}] [EVENT: LIVE_UI_ENDED_OVERLAY] Showing RaidEndedOverlay for stream: ${widget.stream.id}');
      return RaidEndedOverlay(
        streamId: widget.stream.id,
        hostUsername: widget.stream.host.username,
        onClose: () {
          if (Navigator.canPop(context)) Navigator.pop(context);
        },
        onRaid: (targetStreamId) {
          debugPrint('[${DateTime.now().toString()}] [EVENT: LIVE_UI_RAID_JOINED] User clicked Raid Target: $targetStreamId');
          widget.onRaidTargetSelected?.call(targetStreamId);
        },
      );
    }
    
    if (widget.session.error != null) {
      final errStr = widget.session.error.toString().toLowerCase();
      if (errStr.contains('403') || errStr.contains('kısıtlanmıştır') || errStr.contains('forbidden')) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          _handleKicked();
        });
        return const SizedBox(); // Ekranı boş bırak, dialog çıkacak ve kapanacak
      }
    }

    if (widget.session.room == null) {
      // room == null: ya bağlanıyor ya da bağlantı başarısız (retry bekliyor).
      // Her iki durumda da loading göster — siyah ekran yerine thumbnail+spinner.
      debugPrint('[${DateTime.now().toString()}] [EVENT: LIVE_UI_LOADING] Showing FullScreenLoading for stream: ${widget.stream.id}');
      return _buildStreamLoadingScreen(context, hasThumbnail);
    }

    debugPrint('[${DateTime.now().toString()}] [EVENT: LIVE_UI_ACTIVE] Showing LIVE ROOM for stream: ${widget.stream.id}');
    return Stack(
      children: [
        // ── Arka plan: video veya thumbnail (fade geçişli) ───────────────
        Positioned.fill(
          child: AnimatedSwitcher(
            duration: const Duration(milliseconds: 700),
            child: _buildLiveBackground(hasThumbnail),
          ),
        ),

        // ── Yükleniyor ───────────────────────────────────────────────────
        if (widget.session.isConnecting)
          Positioned.fill(
            child: ColoredBox(
              color: hasThumbnail ? Colors.black38 : Colors.black54,
              child: const Center(child: CircularProgressIndicator(color: kPrimary)),
            ),
          ),

        // ── Yayın sona erdi overlay ─────────────────────────────────────────
        if (widget.session.streamEnded || widget.isEnded)
          Positioned.fill(
            child: RaidEndedOverlay(
              streamId: widget.stream.id,
              hostUsername: _resolvedHostUsername ?? widget.stream.host.username,
              hostThumbnailUrl: widget.stream.thumbnailUrl,
              onClose: () => _leave(fromOverlay: true),
              onRaid: _handleRaid,
            ),
          ),

        // ── Üst gradient bar ─────────────────────────────────────────────
        Positioned(
          top: 0,
          left: 0,
          right: 0,
          child: ViewerTopBar(
            topPad: topPad,
            viewerCount: _viewerCount,
            title: _resolvedTitle ?? widget.stream.title,
            hostUsername: _resolvedHostUsername ?? widget.stream.host.username,
            hostUserType: widget.stream.host.userType,
            isCoHost: _isCoHost,
            streamEnded: widget.session.streamEnded || widget.isEnded,
            onLeave: _leave,
            onEnterPip: (widget.session.streamEnded || widget.isEnded) ? null : _enterPip,
            streamId: widget.stream.id,
            thumbnailUrl: widget.stream.thumbnailUrl,
          ),
        ),

        // ── Uçuşan kalpler ───────────────────────────────────────────────
        FloatingHearts(key: _heartsKey),

        // ── Hype Meter — sağ üst köşe, top bar altında ──────────────────
        Positioned(
          top: topPad + 64,
          right: 8,
          child: HypeMeterWidget(hypeScore: _hypeScore),
        ),

        // ── Co-Host PiP kutusu — sağ üst ────────────────────────────────
        // Öncelik: kendin co-host → local kamera. Değilse diğerinin track'i.
        if (_isSelfCoHost && _localVideoTrack != null)
          Positioned(
            top: _pipTop ?? (topPad + 70),
            left: _pipLeft ?? (MediaQuery.of(context).size.width - 110 - 16),
            child: GestureDetector(
              onPanUpdate: (d) {
                final s = MediaQuery.of(context).size;
                setState(() {
                  _pipTop  = ((_pipTop  ?? (topPad + 70)) + d.delta.dy).clamp(0.0, s.height - 160);
                  _pipLeft = ((_pipLeft ?? (s.width - 110 - 16)) + d.delta.dx).clamp(0.0, s.width - 110);
                });
              },
              child: SizedBox(
                width: 110,
                height: 160,
                child: Stack(
                  children: [
                    VideoTrackRenderer(
                      _localVideoTrack!,
                      key: ValueKey(_localVideoTrack.hashCode),
                      fit: VideoViewFit.cover,
                    ),
                    Positioned(
                      bottom: 0,
                      left: 0,
                      right: 0,
                      child: LivePressBtn(
                        onTap: () async {
                          final sid = widget.session.token?.streamId;
                          if (sid != null) {
                            try { await ref.read(streamServiceProvider).leaveCoHost(sid); } catch (_) {}
                          }
                          _handleCoHostRemoved();
                        },
                        child: Container(
                          color: const Color(0xDDEF4444),
                          padding: const EdgeInsets.symmetric(vertical: 5),
                          alignment: Alignment.center,
                          child: Text(
                            ref.read(localizationProvider).t('liveLeaveStageBtn'),
                            style: const TextStyle(
                              color: Colors.white,
                              fontSize: 10,
                              fontWeight: FontWeight.w700,
                            ),
                          ),
                        ),
                      ),
                    ),
                    // Platform view köşelerini gizler
                    Positioned.fill(
                      child: IgnorePointer(
                        child: CustomPaint(
                          painter: _PipCornerMaskPainter(radius: 12),
                        ),
                      ),
                    ),
                    // Beyaz çerçeve
                    Positioned.fill(
                      child: IgnorePointer(
                        child: DecoratedBox(
                          decoration: BoxDecoration(
                            border: Border.all(color: Colors.white, width: 2),
                            borderRadius: BorderRadius.circular(12),
                          ),
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          )
        else if (!_isSelfCoHost && widget.session.coHostVideoTrack != null)
          Positioned(
            top: _pipTop ?? (topPad + 70),
            left: _pipLeft ?? (MediaQuery.of(context).size.width - 110 - 16),
            child: GestureDetector(
              onPanUpdate: (d) {
                final s = MediaQuery.of(context).size;
                setState(() {
                  _pipTop  = ((_pipTop  ?? (topPad + 70)) + d.delta.dy).clamp(0.0, s.height - 160);
                  _pipLeft = ((_pipLeft ?? (s.width - 110 - 16)) + d.delta.dx).clamp(0.0, s.width - 110);
                });
              },
              child: SizedBox(
                width: 110,
                height: 160,
                child: Stack(
                  children: [
                    VideoTrackRenderer(
                      widget.session.coHostVideoTrack!,
                      fit: VideoViewFit.cover,
                      mirrorMode: VideoViewMirrorMode.mirror,
                    ),
                    // Platform view köşelerini gizler
                    Positioned.fill(
                      child: IgnorePointer(
                        child: CustomPaint(
                          painter: _PipCornerMaskPainter(radius: 12),
                        ),
                      ),
                    ),
                    // Beyaz çerçeve
                    Positioned.fill(
                      child: IgnorePointer(
                        child: DecoratedBox(
                          decoration: BoxDecoration(
                            border: Border.all(color: Colors.white, width: 2),
                            borderRadius: BorderRadius.circular(12),
                          ),
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),

        if (!widget.session.streamEnded && !widget.isEnded)
          Positioned(
            bottom: botPad + 104,
            left: 0,
            right: 0,
            child: Center(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  const Icon(Icons.keyboard_arrow_up_rounded,
                      color: Colors.white30, size: 24),
                  Text(loc.t('liveNextStream'),
                      style: const TextStyle(color: Colors.white30, fontSize: 11)),
                ],
              ),
            ),
          ),
        if (widget.isActive && widget.session.token != null && !widget.session.streamEnded && !widget.isEnded)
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
                  ChatPanel(
                    streamId: widget.stream.id,
                    onStreamEnded: () {
                      widget.onStreamEnded?.call();
                      if (widget.isActive) {
                        widget.onEngagementEvent?.call('raid_view');
                      }
                    },
                    onViewerCountChanged: (n) => setState(() => _viewerCount = n),
                    onMuted: _handleMuted,
                    onUnmuted: _handleUnmuted,
                    onKicked: _handleKicked,
                    onModPromotedSelf: _handleModPromotedSelf,
                    onModDemotedSelf: _handleModDemotedSelf,
                    onModRestored: () {
                      if (mounted && !_isCoHost) {
                        setState(() => _isCoHost = true);
                      }
                    },
                    onStreamLike: (_, _) {
                      if (_pendingOwnLikes > 0) {
                        _pendingOwnLikes--;
                        return;
                      }
                      _heartsKey.currentState?.addHeart(isLocal: false);
                    },
                    onCoHostInvite: (hostUsername, targetUsername) {
                      if (!mounted || _isSelfCoHost) return;
                      if (targetUsername == _myUsername) {
                        if (ref.read(callServiceProvider).hasActiveCall) {
                          debugPrint('[LIVE_SCREEN_CALL][${DateTime.now().toIso8601String()}] User invited to co-host but has active call. Auto-rejecting locally.');
                          TeqToast.warning(ref.read(localizationProvider).t('errorCoHostDuringCall', {'hostUsername': hostUsername}), duration: const Duration(seconds: 4));
                        } else {
                          _showCoHostInviteDialog(hostUsername);
                        }
                      }
                    },
                    onCoHostRemoved: (targetUsername) {
                      if (!mounted || !_isSelfCoHost) return;
                      if (targetUsername == _myUsername) {
                        _handleCoHostRemoved();
                      }
                    },
                    onCountdownStart: (endsAtMs) {
                      ref.read(countdownProvider(widget.stream.id).notifier)
                          .startFromEndsAt(endsAtMs);
                    },
                    onCountdownCancel: () {
                      ref.read(countdownProvider(widget.stream.id).notifier).cancel();
                    },
                    onUsernameTap: (username) {
                      if (_isCoHost) {
                        _showCoHostModSheet(username);
                      } else {
                        Navigator.push(
                          context,
                          MaterialPageRoute(
                            builder: (_) =>
                                PublicProfileScreen(username: username),
                          ),
                        );
                      }
                    },
                    pinAtBottom: true,
                    onGift: _showGiftHud,
                    onHypeUpdate: (s) => _hypeScore.value = s,
                    trailingAction: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        LivePressBtn(
                          onTap: _showGiftSheet,
                          child: Container(
                            width: 38,
                            height: 38,
                            decoration: BoxDecoration(
                              color: Colors.black54,
                              shape: BoxShape.circle,
                              border: Border.all(color: Colors.white30, width: 1.5),
                            ),
                            child: const Center(
                              child: Text('🎁', style: TextStyle(fontSize: 18)),
                            ),
                          ),
                        ),
                        const SizedBox(width: 6),
                        LivePressBtn(
                          onTap: _onHeartTap,
                          child: Container(
                            width: 38,
                            height: 38,
                            decoration: BoxDecoration(
                              color: Colors.black54,
                              shape: BoxShape.circle,
                              border: Border.all(color: Colors.white30, width: 1.5),
                            ),
                            child: const Icon(
                              Icons.favorite,
                              color: Color(0xFFFF4081),
                              size: 20,
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                  if ((widget.session.token?.category ?? widget.stream.category) != 'chat')
                    CommercePanelWrapper(
                      streamId: widget.stream.id,
                      isHost: false,
                      isCoHost: _isCoHost,
                      enabled: !_selfMuted,
                      hostUserId: int.tryParse(widget.session.token?.hostLivekitIdentity ?? ''),
                      myUsername: _myUsername,
                      onAuctionWin: _onAuctionWon,
                    ),
                  const SizedBox(height: 4),
                ],
              ),
            ),
          ),
        // ── Geri sayım FOMO overlay ──────────────────────────────────────
        CountdownOverlay(streamId: widget.stream.id),
        // ── Kazanan konfetisi — tüm ekranı kaplar ───────────────────────
        Align(
          alignment: Alignment.topCenter,
          child: ConfettiWidget(
            confettiController: _confettiController,
            blastDirectionality: BlastDirectionality.explosive,
            emissionFrequency: 0.05,
            numberOfParticles: 50,
            gravity: 0.2,
            colors: const [
              Color(0xFFFBBF24), // amber
              Color(0xFF06B6D4), // cyan (tema rengi)
              Color(0xFF22D3EE), // cyan-light
              Color(0xFFF97316), // orange
              Colors.white,
            ],
          ),
        ),
      ],
    );
  }

  // ── Canlı yayın premium bekleme ekranı ───────────────────────────────────────
  Widget _buildStreamLoadingScreen(BuildContext context, bool hasThumbnail) {
    final stream = widget.stream;
    final loc = ref.read(localizationProvider);
    final initial = stream.host.username.isNotEmpty
        ? stream.host.username[0].toUpperCase()
        : '?';
    final categoryLabel = CategoryService.localizedLabelFor(loc, stream.category);

    return Stack(
      fit: StackFit.expand,
      children: [
        // ── Arka plan: bulanık thumbnail veya koyu gradient ─────────────
        if (hasThumbnail)
          Positioned.fill(
            child: Stack(
              fit: StackFit.expand,
              children: [
                CachedNetworkImage(
                  imageUrl: ref.read(apiClientProvider).imgUrl(stream.thumbnailUrl!),
                  cacheKey: 'stream_${stream.id}_thumb',
                  cacheManager: TeqlifCacheManager(),
                  memCacheWidth: 400,
                  fit: BoxFit.cover,
                  placeholder: (_, _) => _darkBg(),
                  errorWidget: (_, _, _) => _darkBg(),
                ),
                Positioned.fill(
                  child: BackdropFilter(
                    filter: ImageFilter.blur(sigmaX: 22, sigmaY: 22),
                    child: const ColoredBox(color: Colors.black38),
                  ),
                ),
              ],
            ),
          )
        else
          Positioned.fill(child: _darkBg()),

        // ── Alt gradient: okunabilirlik katmanı ─────────────────────────
        Positioned.fill(
          child: DecoratedBox(
            decoration: BoxDecoration(
              gradient: LinearGradient(
                begin: Alignment.topCenter,
                end: Alignment.bottomCenter,
                colors: [
                  Colors.transparent,
                  Colors.black.withValues(alpha: 0.45),
                  Colors.black.withValues(alpha: 0.80),
                ],
                stops: const [0.0, 0.4, 1.0],
              ),
            ),
          ),
        ),

        // ── İçerik ──────────────────────────────────────────────────────
        SafeArea(
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 32),
            child: Column(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                // Host avatar
                Container(
                  width: 68,
                  height: 68,
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    color: kPrimary.withValues(alpha: 0.15),
                    border: Border.all(color: kPrimary.withValues(alpha: 0.5), width: 2),
                  ),
                  child: Center(
                    child: Text(
                      initial,
                      style: const TextStyle(
                        color: Colors.white,
                        fontSize: 26,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ),
                ),
                const SizedBox(height: 10),

                // Host kullanıcı adı
                Text(
                  '@${stream.host.username}',
                  style: const TextStyle(
                    color: Colors.white70,
                    fontSize: 14,
                    fontWeight: FontWeight.w500,
                  ),
                ),
                if (UserTier.hasSubscription(stream.host.userType)) ...[
                  const SizedBox(height: 6),
                  TierBadge(userType: stream.host.userType),
                ],
                const SizedBox(height: 14),

                // Yayın başlığı
                Text(
                  stream.title,
                  textAlign: TextAlign.center,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    color: Colors.white,
                    fontSize: 18,
                    fontWeight: FontWeight.w700,
                    height: 1.3,
                  ),
                ),
                const SizedBox(height: 12),

                // Kategori + izleyici sayısı
                Row(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    if (categoryLabel.isNotEmpty) ...[
                      Container(
                        padding: const EdgeInsets.symmetric(
                            horizontal: 10, vertical: 4),
                        decoration: BoxDecoration(
                          color: Colors.white.withValues(alpha: 0.12),
                          borderRadius: BorderRadius.circular(20),
                          border: Border.all(color: Colors.white24),
                        ),
                        child: Text(
                          categoryLabel,
                          style: const TextStyle(
                            color: Colors.white,
                            fontSize: 12,
                            fontWeight: FontWeight.w500,
                          ),
                        ),
                      ),
                      const SizedBox(width: 8),
                    ],
                    if (_viewerCount > 0)
                      Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          const Icon(Icons.remove_red_eye_outlined,
                              color: Colors.white60, size: 14),
                          const SizedBox(width: 4),
                          Text(
                            '$_viewerCount',
                            style: const TextStyle(
                              color: Colors.white60,
                              fontSize: 13,
                              fontWeight: FontWeight.w500,
                            ),
                          ),
                        ],
                      ),
                  ],
                ),
                const SizedBox(height: 20),

                // LIVE rozeti (OTA lokalizasyon)
                Container(
                  padding:
                      const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                  decoration: BoxDecoration(
                    color: const Color(0xFFEF4444),
                    borderRadius: BorderRadius.circular(4),
                  ),
                  child: Text(
                    loc.t('liveBadgeLabel'),
                    style: const TextStyle(
                      color: Colors.white,
                      fontSize: 11,
                      fontWeight: FontWeight.w700,
                      letterSpacing: 1.2,
                    ),
                  ),
                ),
                const SizedBox(height: 28),

                // Bağlantı göstergesi
                const SizedBox(
                  width: 22,
                  height: 22,
                  child: CircularProgressIndicator(
                    color: Colors.white54,
                    strokeWidth: 2,
                  ),
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }

  // ── Canlı yayın arka planı (fade geçişi için ayrı metod) ─────────────────────
  Widget _buildLiveBackground(bool hasThumbnail) {
    if (widget.session.hostVideoTrack != null) {
      return SizedBox.expand(
        key: const ValueKey('live_video'),
        child: VideoTrackRenderer(
          widget.session.hostVideoTrack!,
          fit: VideoViewFit.contain,
          mirrorMode: VideoViewMirrorMode.mirror,
        ),
      );
    }
    if (hasThumbnail) {
      return CachedNetworkImage(
        key: const ValueKey('live_thumb'),
        imageUrl: ref.read(apiClientProvider).imgUrl(widget.stream.thumbnailUrl!),
        cacheKey: 'stream_${widget.stream.id}_thumb',
        cacheManager: TeqlifCacheManager(),
        memCacheWidth: 400,
        fit: BoxFit.cover,
        placeholder: (_, _) => _darkBg(),
        errorWidget: (_, _, _) => _darkBg(),
      );
    }
    return KeyedSubtree(
      key: const ValueKey('live_dark'),
      child: _darkBg(),
    );
  }

  Widget _darkBg() => Container(
        decoration: const BoxDecoration(
          gradient: LinearGradient(
            colors: [Color(0xFF0F172A), Color(0xFF1E293B)],
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
          ),
        ),
        child: const Center(
          child: Icon(Icons.videocam_rounded, color: Colors.white10, size: 56),
        ),
      );
}

// ── Hediye Seçim Paneli ───────────────────────────────────────────────────────

class _GiftSheet extends ConsumerStatefulWidget {
  final int streamId;
  final String receiverUsername;
  final List<(String, String, int)> gifts; // (backendKey, localizedLabel, cost)
  final VoidCallback? onLoadBalanceRequired;

  const _GiftSheet({
    required this.streamId,
    required this.receiverUsername,
    required this.gifts,
    this.onLoadBalanceRequired,
  });

  @override
  ConsumerState<_GiftSheet> createState() => _GiftSheetState();
}

class _GiftSheetState extends ConsumerState<_GiftSheet> {
  bool _sending = false;
  bool _insufficientBalance = false;

  Future<void> _send(String giftName, int cost) async {
    if (_sending) return;
    setState(() => _sending = true);
    final result = await WalletService.sendGift(
      streamId: widget.streamId,
      receiverUsername: widget.receiverUsername,
      giftName: giftName,
      cost: cost,
    );
    if (!mounted) return;
    setState(() => _sending = false);
    if (result['ok'] == true) {
      await WalletService.invalidateBalance();
      ref.read(analyticsServiceProvider).logInteraction(
        itemId: widget.streamId,
        itemType: 'stream',
        interactionType: 'stream_gift_sent',
        pricePoint: cost.toDouble(),
        metadata: {'gift_name': giftName},
      );
      Navigator.pop(context);
      TeqToast.success(ref.read(localizationProvider).t('swipeGiftSent'));
    } else {
      final isInsufficient = result['status_code'] == 402 ||
          (result['error']?.toString().toLowerCase().contains('yetersiz') ?? false);

      if (isInsufficient) {
        setState(() => _insufficientBalance = true);
      } else {
        TeqToast.error(result['error'] as String? ?? ref.read(localizationProvider).t('giftErrorGeneric'));
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final loc = ref.watch(localizationProvider);
    final botPad = MediaQuery.of(context).padding.bottom;
    return Container(
      padding: EdgeInsetsDirectional.fromSTEB(16, 12, 16, botPad + 16),
      decoration: const BoxDecoration(
        color: Color(0xFF1E293B),
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Container(
            width: 36,
            height: 4,
            margin: const EdgeInsets.only(bottom: 16),
            decoration: BoxDecoration(
              color: Colors.white24,
              borderRadius: BorderRadius.circular(2),
            ),
          ),
          Text(
            loc.t('giftSheetTitle'),
            style: const TextStyle(
              color: Colors.white,
              fontWeight: FontWeight.w800,
              fontSize: 16,
            ),
          ),
          const SizedBox(height: 16),
          if (_sending)
            const Padding(
              padding: EdgeInsets.symmetric(vertical: 24),
              child: CircularProgressIndicator(color: Color(0xFF6D28D9)),
            )
          else if (_insufficientBalance)
            Container(
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: Colors.red.withValues(alpha: 0.1),
                border: Border.all(color: Colors.red.withValues(alpha: 0.3)),
                borderRadius: BorderRadius.circular(12),
              ),
              child: Column(
                children: [
                  const Icon(Icons.error_outline, color: Colors.red, size: 32),
                  const SizedBox(height: 8),
                  Text(
                    loc.t('giftInsufficientBalance'),
                    textAlign: TextAlign.center,
                    style: const TextStyle(color: Colors.white, fontSize: 14),
                  ),
                  const SizedBox(height: 16),
                  ElevatedButton(
                    onPressed: widget.onLoadBalanceRequired,
                    style: ElevatedButton.styleFrom(
                      backgroundColor: const Color(0xFF6D28D9),
                      foregroundColor: Colors.white,
                      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
                      minimumSize: const Size(double.infinity, 44),
                    ),
                    child: Text(
                      loc.t('giftLoadBalanceButton'),
                      style: const TextStyle(fontWeight: FontWeight.w700),
                    ),
                  ),
                ],
              ),
            )
          else
            GridView.count(
              crossAxisCount: 4,
              shrinkWrap: true,
              physics: const NeverScrollableScrollPhysics(),
              mainAxisSpacing: 8,
              crossAxisSpacing: 8,
              childAspectRatio: 0.85,
              children: widget.gifts.map((g) {
                const keyEmoji = {
                  'clap': '👏',
                  'tea': '🍵',
                  'fire': '🔥',
                  'diamond': '💎',
                  'crown': '👑',
                  'golden_hammer': '🔨',
                  'rocket': '🚀',
                  'trophy': '🏆',
                };
                final (backendKey, label, cost) = g;
                final emoji = keyEmoji[backendKey] ?? '🎁';
                return LivePressBtn(
                  onTap: () => _send(backendKey, cost),
                  child: Container(
                    padding: const EdgeInsets.symmetric(vertical: 10, horizontal: 4),
                    decoration: BoxDecoration(
                      gradient: const LinearGradient(
                        colors: [Color(0xFF312E81), Color(0xFF1E1B4B)],
                        begin: AlignmentDirectional.topStart,
                        end: AlignmentDirectional.bottomEnd,
                      ),
                      borderRadius: BorderRadius.circular(14),
                      border: Border.all(color: Colors.white12),
                    ),
                    child: Column(
                      mainAxisAlignment: MainAxisAlignment.center,
                      children: [
                        Text(emoji, style: const TextStyle(fontSize: 28)),
                        const SizedBox(height: 4),
                        Text(
                          label,
                          style: const TextStyle(
                            color: Colors.white,
                            fontWeight: FontWeight.w600,
                            fontSize: 11,
                          ),
                          textAlign: TextAlign.center,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                        const SizedBox(height: 2),
                        Text(
                          '${NumberFormat('#,##0', 'tr_TR').format(cost)}',
                          style: const TextStyle(
                            color: Color(0xFFA78BFA),
                            fontSize: 10,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                      ],
                    ),
                  ),
                );
              }).toList(),
            ),
        ],
      ),
    );
  }
}

// ── İlan Video Sayfası ───────────────────────────────────────────────────────

class _ListingVideoPage extends ConsumerStatefulWidget {
  final Map<String, dynamic> listing;
  final bool isActive;
  final int slotIndex;
  final String streamCategory;
  // Parent'tan gelen swipe_live_events yazıcısı — LPG CTR hesabı için
  final void Function(int listingId, String eventType, {int dwellMs, String listingCategory, String listingSubcategory, int slotIndex})? onSwipeLiveEvent;

  const _ListingVideoPage({
    super.key,
    required this.listing,
    required this.isActive,
    this.slotIndex = 0,
    this.streamCategory = '',
    this.onSwipeLiveEvent,
  });

  @override
  ConsumerState<_ListingVideoPage> createState() => _ListingVideoPageState();
}

class _ListingVideoPageState extends ConsumerState<_ListingVideoPage> {
  VideoPlayerController? _ctrl;
  bool _initialized = false;
  bool _shouldBePlaying = false;
  bool _wasBuffering = false;
  VoidCallback? _videoListener;

  final Stopwatch _stopwatch = Stopwatch();
  bool _eventLogged = false;

  void _startWatch() {
    _stopwatch.reset();
    _stopwatch.start();
    _eventLogged = false;
  }

  void _stopAndLog() {
    if (!_stopwatch.isRunning || _eventLogged) return;
    _stopwatch.stop();
    _eventLogged = true;
    final ms = _stopwatch.elapsedMilliseconds;
    final lid = (widget.listing['id'] ?? '').toString();
    final lidInt = int.tryParse(lid) ?? 0;
    final category = (widget.listing['category'] as String?) ?? '';
    final subcategory = (widget.listing['subcategory'] as String?) ?? '';
    final hasVideo = (widget.listing['video_url'] as String?) != null &&
        (widget.listing['video_url'] as String).isNotEmpty;

    // feed_analytics'e yaz (FeedTelemetryService — mevcut)
    FeedTelemetryService.instance.logEvent(
      listingId: lid,
      eventType: ms < 2000 ? 'skip' : 'impression',
      dwellTimeMs: ms,
      contentType: hasVideo ? 'video' : 'photo',
      slotIndex: widget.slotIndex,
      streamCategory: widget.streamCategory,
      listingSubcategory: subcategory,
    );

    // swipe_live_events'e de yaz — LPG CTR hesabının veri kaynağı
    if (lidInt > 0) {
      widget.onSwipeLiveEvent?.call(
        lidInt,
        ms < 2000 ? 'listing_skip' : 'listing_impression',
        dwellMs: ms,
        listingCategory: category,
        listingSubcategory: subcategory,
        slotIndex: widget.slotIndex,
      );
    }
  }

  /// iOS AVPlayer buffer stall recovery: isBuffering false'a dönüp isPlaying hâlâ
  /// false kalırsa (buffer underrun sonrası AVPlayer auto-resume yapmadığında) oynatmayı
  /// yeniden başlatır. Çağrı sıklığı controller değişimlerine bağlıdır (her value
  /// değişiminde tetiklenir) — guard koşulları gereksiz tetiklenmeyi engeller.
  void _onVideoStatusChanged() {
    if (!widget.isActive || !_initialized || !mounted || _ctrl == null) return;
    final v = _ctrl!.value;
    if (!v.isInitialized || v.hasError) return;
    if (_wasBuffering && !v.isBuffering && !v.isPlaying && _shouldBePlaying) {
      _ctrl!.play();
    }
    _wasBuffering = v.isBuffering;
  }

  void _attachVideoListener() {
    if (_videoListener != null) {
      _ctrl?.removeListener(_videoListener!);
    }
    _videoListener = _onVideoStatusChanged;
    _ctrl?.addListener(_videoListener!);
  }

  @override
  void initState() {
    super.initState();
    if (widget.isActive) {
      _startWatch();
      _initVideo(); // Sadece aktifken başlat — erken WebRTC+ExoPlayer çakışmasını önler
    }
    // isActive=false ise didUpdateWidget isActive=true olduğunda başlatır
  }

  Future<void> _initVideo() async {
    debugPrint('[${DateTime.now().toString()}] [EVENT: LISTING_UI_INIT_STARTED] for listing: ${widget.listing['id']}');
    String? videoUrl = widget.listing['video_url'] as String?;
    if (videoUrl == null || videoUrl.isEmpty) {
      if (widget.listing['media'] != null && widget.listing['media'] is List) {
        final mediaList = widget.listing['media'] as List;
        for (final m in mediaList) {
          if (m['media_type'] == 'video') {
            videoUrl = m['media_url'];
            break;
          }
        }
      }
    }

    if (videoUrl == null || videoUrl.isEmpty) {
      debugPrint('[${DateTime.now().toString()}] [EVENT: LISTING_UI_NO_VIDEO_URL] for listing: ${widget.listing['id']}');
      if (mounted) setState(() => _initialized = true);
      return;
    }
    
    final lidStr = widget.listing['id']?.toString() ?? '0';
    final lidInt = int.tryParse(lidStr) ?? 0;
    
    _ctrl = ListingVideoManager.instance.getOrCreateController(lidInt, videoUrl);
    _attachVideoListener();

    if (_ctrl!.value.isInitialized) {
      debugPrint('[${DateTime.now().toString()}] [EVENT: LISTING_UI_INSTANT_PLAY_READY] Video already initialized for: $lidInt');
      setState(() => _initialized = true);
    } else {
      debugPrint('[${DateTime.now().toString()}] [EVENT: LISTING_UI_WAITING_INIT] Waiting for video initialization for: $lidInt');
      void listener() {
        if (_ctrl?.value.isInitialized ?? false) {
          debugPrint('[${DateTime.now().toString()}] [EVENT: LISTING_UI_INIT_CALLBACK] Video initialized for: $lidInt');
          _ctrl?.removeListener(listener);
          if (mounted) {
            setState(() => _initialized = true);
            if (widget.isActive) {
              debugPrint('[${DateTime.now().toString()}] [EVENT: LISTING_UI_AUTO_PLAYING] Autoplaying after init for: $lidInt');
              _ctrl?.setVolume(1.0);
              _shouldBePlaying = true;
              _ctrl?.play();
            }
          }
        }
      }
      _ctrl!.addListener(listener);
    }

    if (widget.isActive && _initialized) {
      debugPrint('[${DateTime.now().toString()}] [EVENT: LISTING_UI_AUTO_PLAYING] Autoplaying instantly for: $lidInt');
      _ctrl!.setVolume(1.0);
      _shouldBePlaying = true;
      _ctrl!.seekTo(Duration.zero);
      _ctrl!.play();
    }
  }

  @override
  void didUpdateWidget(_ListingVideoPage old) {
    super.didUpdateWidget(old);
    if (widget.isActive && !old.isActive) {
      debugPrint('[${DateTime.now().toString()}] [EVENT: LISTING_UI_BECAME_ACTIVE] for listing: ${widget.listing['id']}');
      _startWatch();
      _wasBuffering = false;
      if (_ctrl == null) {
        // initState'te isActive=false idi, şimdi başlat
        _initVideo();
      } else if (_initialized) {
        debugPrint('[${DateTime.now().toString()}] [EVENT: LISTING_UI_PLAY_COMMAND] Playing video for listing: ${widget.listing['id']}');
        _ctrl?.setVolume(1.0);
        _shouldBePlaying = true;
        _ctrl?.seekTo(Duration.zero);
        _ctrl?.play();
      } else {
        debugPrint('[${DateTime.now().toString()}] [EVENT: LISTING_UI_ACTIVE_BUT_NOT_READY] Video NOT INITIALIZED YET for listing: ${widget.listing['id']}');
      }
    } else if (!widget.isActive && old.isActive) {
      debugPrint('[${DateTime.now().toString()}] [EVENT: LISTING_UI_BECAME_INACTIVE] for listing: ${widget.listing['id']}');
      _shouldBePlaying = false;
      _ctrl?.pause();
      _stopAndLog();
    }
  }

  @override
  void dispose() {
    _stopAndLog();
    _shouldBePlaying = false;
    if (_videoListener != null) {
      _ctrl?.removeListener(_videoListener!);
    }
    _ctrl?.pause(); // Oynatma sürüyorsa kapat
    // _ctrl, ListingVideoManager tarafından dispose edilecektir (fallback harici ama şimdilik okey)
    super.dispose();
  }

  void _goToListing() {
    // Detay ekranı açılmadan önce videoyu durdur
    _ctrl?.pause();
    final hasVideo = (widget.listing['video_url'] as String?) != null &&
        (widget.listing['video_url'] as String).isNotEmpty;
    final lid = (widget.listing['id'] ?? '').toString();
    final lidInt = int.tryParse(lid) ?? 0;
    final category = (widget.listing['category'] as String?) ?? '';
    final subcategory = (widget.listing['subcategory'] as String?) ?? '';
    final dwellMs = _stopwatch.elapsedMilliseconds;

    // feed_analytics'e tıklama yaz
    FeedTelemetryService.instance.logEvent(
      listingId: lid,
      eventType: 'click',
      dwellTimeMs: dwellMs,
      contentType: hasVideo ? 'video' : 'photo',
      slotIndex: widget.slotIndex,
      streamCategory: widget.streamCategory,
      listingSubcategory: subcategory,
    );

    // swipe_live_events'e de yaz — LPG CTR için
    if (lidInt > 0) {
      widget.onSwipeLiveEvent?.call(
        lidInt,
        'listing_tap',
        dwellMs: dwellMs,
        listingCategory: category,
        listingSubcategory: subcategory,
        slotIndex: widget.slotIndex,
      );
    }

    Navigator.push(
      context,
      MaterialPageRoute(
        builder: (_) => ListingDetailScreen(listing: widget.listing),
      ),
    ).then((_) {
      if (!mounted || !widget.isActive) return;
      final lidInt = int.tryParse(widget.listing['id']?.toString() ?? '0') ?? 0;
      // ListingDetailScreen'deyken arka planda feed refresh tetiklenip
      // _ctrl'ı dispose etmiş olabilir. ListingVideoManager'dan taze referans al.
      final live = ListingVideoManager.instance.getController(lidInt);
      if (live != null && live.value.isInitialized) {
        _ctrl = live;
        if (!_initialized) setState(() => _initialized = true);
        _ctrl!.setVolume(1.0);
        _ctrl!.play();
      } else {
        // Controller dispose edilmiş veya hazır değil — yeniden başlat.
        // _initVideo() controller'ı yeniden oluşturur; hazırlanınca otomatik oynar.
        _ctrl = null;
        _initialized = false;
        setState(() {});
        _initVideo();
      }
    });
  }

  /// Thumbnail her zaman alt katmanda, video hazır olduğunda üstüne anında biner.
  /// AnimatedSwitcher yok — geçiş değil örtme (TikTok/Reels yöntemi).
  Widget _buildListingBackground(
      Map<String, dynamic> listing, String thumbUrl) {
    return Stack(
      fit: StackFit.expand,
      children: [
        // Thumbnail — her zaman altta; video yoksa tek katman
        if (thumbUrl.isNotEmpty)
          CachedNetworkImage(
            imageUrl: ref.read(apiClientProvider).imgUrl(thumbUrl),
            cacheKey: 'listing_${listing['id'] as int}_photo_0',
            cacheManager: TeqlifCacheManager(),
            memCacheWidth: 400,
            fit: BoxFit.contain,
            placeholder: (_, _) => const ColoredBox(color: Colors.black),
            errorWidget: (_, _, _) => const ColoredBox(color: Colors.black),
          )
        else
          const ColoredBox(color: Colors.black),

        // Video — hazır olduğunda thumbnail'in üstüne anında biner
        if (_initialized && _ctrl != null)
          FittedBox(
            fit: BoxFit.contain,
            clipBehavior: Clip.antiAlias,
            child: SizedBox(
              width: _ctrl!.value.size.width,
              height: _ctrl!.value.size.height,
              child: VideoPlayer(_ctrl!),
            ),
          ),
      ],
    );
  }

  String _formatPrice(dynamic price) {
    if (price == null) return '—';
    final formatted = TeqNumberFormatter.format(price, fieldKey: 'price', forceDecimals: true);
    return formatted.isEmpty ? '—' : formatted;
  }

  @override
  Widget build(BuildContext context) {
    final loc = ref.watch(localizationProvider);
    final listing = widget.listing;
    final title = listing['title']?.toString() ?? '';
    final price = listing['price'];
    final categoryKey = listing['category']?.toString() ?? '';
    final category = CategoryService.localizedLabelFor(loc, categoryKey);
    final location = listing['location']?.toString() ?? '';
    final district = listing['district']?.toString() ?? '';
    final username = (listing['user'] as Map<String, dynamic>?)?['username']?.toString() ?? '';
    // Video'lu ilanlar: video_thumbnail_url (ilk kare) önceliklidir — ilan fotoğrafı değil
    final hasVideo = (listing['video_url'] as String?)?.isNotEmpty == true;
    final thumbUrl = (hasVideo
            ? listing['video_thumbnail_url']?.toString()
            : null) ??
        listing['thumbnail_url']?.toString() ??
        listing['image_url']?.toString() ??
        '';
    final topPad = MediaQuery.of(context).padding.top;
    final botPad = MediaQuery.of(context).padding.bottom;

    return GestureDetector(
      onTap: _goToListing,
      child: Stack(
        fit: StackFit.expand,
        children: [
          // ── Thumbnail (alt) + video (üst, hazır olunca) ─────────────────
          Positioned.fill(child: _buildListingBackground(listing, thumbUrl)),

          // ── Yüklenme göstergesi: sadece thumbnail yokken ─────────────────
          if (!_initialized && thumbUrl.isEmpty)
            const Center(child: CircularProgressIndicator(color: kPrimary)),

          // ── İLAN rozeti (sol üst) ─────────────────────────────────────────
          Positioned(
            top: topPad + 12,
            left: 16,
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
              decoration: BoxDecoration(
                color: const Color(0xFFB8860B),
                borderRadius: BorderRadius.circular(20),
              ),
              child: Text(
                loc.t('lblListingUpper'),
                style: TextStyle(
                  color: Colors.white,
                  fontSize: 11,
                  fontWeight: FontWeight.w800,
                  letterSpacing: .5,
                ),
              ),
            ),
          ),

          // ── Alt bilgi paneli ──────────────────────────────────────────────
          Positioned(
            bottom: 0,
            left: 0,
            right: 0,
            child: Container(
              padding: EdgeInsetsDirectional.fromSTEB(16, 40, 16, botPad + 16),
              decoration: const BoxDecoration(
                gradient: LinearGradient(
                  begin: Alignment.bottomCenter,
                  end: Alignment.topCenter,
                  colors: [Colors.black87, Colors.transparent],
                ),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisSize: MainAxisSize.min,
                children: [
                  // Satıcı + kategori
                  Row(
                    children: [
                      const Icon(Icons.person_outline,
                          color: Colors.white60, size: 14),
                      const SizedBox(width: 4),
                      Text('@$username',
                          style: const TextStyle(
                              color: Colors.white60, fontSize: 12)),
                      const Spacer(),
                      if (category.isNotEmpty)
                        Text(category,
                            style: const TextStyle(
                                color: Colors.white60, fontSize: 11)),
                    ],
                  ),
                  const SizedBox(height: 6),
                  // Başlık
                  Text(
                    title,
                    style: const TextStyle(
                      color: Colors.white,
                      fontSize: 16,
                      fontWeight: FontWeight.w700,
                    ),
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                  ),
                  const SizedBox(height: 4),
                  // Fiyat + konum
                  Row(
                    children: [
                      Text(
                        '${_formatPrice(price)} TL',
                        style: const TextStyle(
                          color: Color(0xFFFFD700),
                          fontSize: 18,
                          fontWeight: FontWeight.w800,
                        ),
                      ),
                      if (location.isNotEmpty) ...[
                        const SizedBox(width: 8),
                        const Icon(Icons.location_on_outlined,
                            color: Colors.white54, size: 13),
                        const SizedBox(width: 2),
                        Flexible(
                          child: Text(
                            location,
                            style: const TextStyle(
                                color: Colors.white54, fontSize: 12),
                            overflow: TextOverflow.ellipsis,
                            maxLines: 1,
                          ),
                        ),
                        if (district.isNotEmpty) ...[
                          const Padding(
                            padding: EdgeInsets.symmetric(horizontal: 3),
                            child: Icon(Icons.chevron_right,
                                color: Colors.white38, size: 13),
                          ),
                          Flexible(
                            child: Text(
                              district,
                              style: const TextStyle(
                                  color: Colors.white54, fontSize: 12),
                              overflow: TextOverflow.ellipsis,
                              maxLines: 1,
                            ),
                          ),
                        ],
                      ],
                    ],
                  ),
                  const SizedBox(height: 12),
                  // İlana Git butonu
                  LivePressBtn(
                    onTap: _goToListing,
                    child: Container(
                      width: double.infinity,
                      padding: const EdgeInsets.symmetric(vertical: 12),
                      decoration: BoxDecoration(
                        gradient: const LinearGradient(
                          colors: [Color(0xFFB8860B), Color(0xFFFFD700)],
                        ),
                        borderRadius: BorderRadius.circular(12),
                      ),
                      child: Row(
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: [
                          Text(
                            loc.t('btnGoToListing'),
                            style: const TextStyle(
                              color: Colors.white,
                              fontWeight: FontWeight.w700,
                              fontSize: 15,
                            ),
                          ),
                          const SizedBox(width: 6),
                          const Icon(Icons.arrow_forward_rounded,
                              color: Colors.white, size: 18),
                        ],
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

// VideoTrackRenderer bir platform view — Flutter'ın ClipRRect'ini yoksayar.
// Bu painter dış köşe üçgenlerini siyahla kapatarak görsel köşe radius sağlar.
class _PipCornerMaskPainter extends CustomPainter {
  final double radius;
  const _PipCornerMaskPainter({required this.radius});

  @override
  void paint(Canvas canvas, Size size) {
    final paint = Paint()..color = Colors.black;
    final outer = Path()..addRect(Rect.fromLTWH(0, 0, size.width, size.height));
    final inner = Path()..addRRect(RRect.fromRectAndRadius(
      Rect.fromLTWH(0, 0, size.width, size.height),
      Radius.circular(radius),
    ));
    canvas.drawPath(Path.combine(PathOperation.difference, outer, inner), paint);
  }

  @override
  bool shouldRepaint(_PipCornerMaskPainter old) => old.radius != radius;
}
