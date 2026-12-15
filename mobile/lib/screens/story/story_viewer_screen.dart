import 'dart:async';
import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/material.dart';
import '../../services/image_cache_manager.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:sentry_flutter/sentry_flutter.dart';
import 'package:video_player/video_player.dart';

import 'package:teqlif/core/network/api_client.dart';
import '../../config/app_colors.dart';
import '../../core/app_event_bus.dart';
import '../../core/app_exception.dart';
import '../../ui_library/components/overlays/teq_toast.dart';
import '../../config/theme.dart';
import '../../services/localization_service.dart';
import '../../models/story.dart';
import '../../providers/story_provider.dart';

import 'viewmodels/story_viewer_view_model.dart';
import '../../models/stream.dart';

import '../../services/stream_service.dart';
import '../../services/stream_connection_manager.dart';
import '../live/swipe_live_screen.dart';
import '../public_profile_screen.dart';

/// Tam ekran Instagram/Snapchat tarzı Hybrid Story izleyicisi.
///
/// Dış navigasyon (kullanıcılar arası): [PageView] ile sağa/sola swipe.
/// İç navigasyon (aynı kullanıcının öğeleri): ekrana dokunma.
///   - Sol %30 → önceki öğe
///   - Sağ %70 → sonraki öğe
///
/// Öğe tipleri:
///   'video'         → VideoPlayer ile tam ekran (BoxFit.cover) otomatik oynatma.
///   'live_redirect' → Nabız atan avatar + "Yayına Katıl" butonu.
///
/// Bellek yönetimi:
///   Her [_GroupPage] kendi kaynaklarını yönetir.
///   Öğe değiştiğinde [_releaseAll] eski VideoPlayerController'ı ve
///   AnimationController'ları dispose eder — aynı anda tek bir aktif
///   kaynak seti mevcuttur. PageView'ın kapattığı sayfalar Flutter
///   tarafından dispose edildiğinde [_GroupPageState.dispose] her şeyi temizler.
class StoryViewerScreen extends ConsumerStatefulWidget {
  final List<UserStoryGroup> groups;
  final int initialIndex;

  const StoryViewerScreen({
    super.key,
    required this.groups,
    required this.initialIndex,
  });

  @override
  ConsumerState<StoryViewerScreen> createState() => _StoryViewerScreenState();
}

class _StoryViewerScreenState extends ConsumerState<StoryViewerScreen> {
  late final PageController _pageController;
  // Double-pop koruması: video bitti + kullanıcı aynı anda swipe-down yapınca
  // iki bağımsız yoldan Navigator.pop() çağrılabilir — bu flag bunu önler.
  bool _closed = false;

  @override
  void initState() {
    super.initState();
    _pageController = PageController(initialPage: widget.initialIndex);
  }

  @override
  void dispose() {
    _pageController.dispose();
    super.dispose();
  }

  void _safeClose() {
    if (_closed || !mounted) return;
    _closed = true;
    Navigator.of(context).pop();
  }

  void _goToGroup(int index) {
    if (!mounted || _closed) return;
    if (index < 0 || index >= widget.groups.length) {
      _safeClose();
      return;
    }
    _pageController.animateToPage(
      index,
      duration: const Duration(milliseconds: 250),
      curve: Curves.easeInOut,
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: Colors.black,
      body: PageView.builder(
        controller: _pageController,
        physics: const ClampingScrollPhysics(),
        itemCount: widget.groups.length,
        itemBuilder: (ctx, i) => _GroupPage(
          // ValueKey: farklı kullanıcıya ait sayfaların karışmaması için
          key: ValueKey(widget.groups[i].user.id),
          group: widget.groups[i],
          onNextGroup: () => _goToGroup(i + 1),
          onPrevGroup: () => _goToGroup(i - 1),
          onClose: _safeClose,
        ),
      ),
    );
  }
}

// ── Tek kullanıcının hikaye sayfası ─────────────────────────────────────────

class _GroupPage extends ConsumerStatefulWidget {
  final UserStoryGroup group;
  final VoidCallback onNextGroup;
  final VoidCallback onPrevGroup;
  final VoidCallback onClose;

  const _GroupPage({
    super.key,
    required this.group,
    required this.onNextGroup,
    required this.onPrevGroup,
    required this.onClose,
  });

  @override
  ConsumerState<_GroupPage> createState() => _GroupPageState();
}

class _GroupPageState extends ConsumerState<_GroupPage> with TickerProviderStateMixin {
  int _itemIndex = 0;

  // ── Video kaynakları ──────────────────────────────────────────────────────
  VideoPlayerController? _videoCtrl;
  VideoPlayerController? _nextVideoCtrl; // Sliding-window ön yükleme
  bool _videoLoading = true;
  bool _advancePending = false;

  // ── Live redirect kaynakları ──────────────────────────────────────────────
  AnimationController? _pulseAnim;    // avatar nabız animasyonu
  AnimationController? _liveTimerAnim; // 5 saniyelik otomatik geçiş
  bool _joiningLive = false;

  // ── Dikey etkileşimli kaydırma ────────────────────────────────────────────
  double _verticalDragOffset = 0.0;
  AnimationController? _dragResetAnim;

  void _springBackToZero() {
    if (_verticalDragOffset == 0.0) return;
    _dragResetAnim?.stop();
    _dragResetAnim?.dispose();
    final startOffset = _verticalDragOffset;
    _dragResetAnim = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 350),
    );
    final anim = CurvedAnimation(parent: _dragResetAnim!, curve: Curves.elasticOut);
    anim.addListener(() {
      if (mounted) setState(() => _verticalDragOffset = startOffset * (1.0 - anim.value));
    });
    _dragResetAnim!.addStatusListener((status) {
      if (status == AnimationStatus.completed) {
        if (mounted) setState(() => _verticalDragOffset = 0.0);
        _dragResetAnim?.dispose();
        _dragResetAnim = null;
      }
    });
    _dragResetAnim!.forward();
  }

  // ── Beğeni state'i ────────────────────────────────────────────────────────
  int _currentLikesCount = 0;
  bool _currentIsLiked = false;
  int _currentViewsCount = 0;
  bool _heartVisible = false;
  AnimationController? _heartAnimCtrl;
  // Başarılı toggle'ların lokal override haritası: stale item.isLiked'ın önüne geçer.
  final Map<int, (bool isLiked, int likesCount)> _likeOverrides = {};
  StreamSubscription<StoryLikeUpdatedEvent>? _likeEventSub;

  // ── Çift tıklama position takibi ─────────────────────────────────────────
  Offset? _lastTapPosition;

  StoryItem get _currentItem => widget.group.items[_itemIndex];

  /// Mevcut kullanıcı bu grubun sahibi mi? (Kim Gördü? görünürlüğü için)
  bool get _isMine {
    final state = ref.watch(storyViewerViewModelProvider).valueOrNull;
    return state?.currentUserId != null && state?.currentUserId == widget.group.user.id;
  }

  @override
  void initState() {
    super.initState();
    _likeEventSub = ref.read(appEventBusProvider).on<StoryLikeUpdatedEvent>().listen((event) {
      _likeOverrides[event.storyId] = (event.isLiked, event.likesCount);
      if (mounted && event.storyId == _currentItem.id) {
        setState(() {
          _currentIsLiked = event.isLiked;
          _currentLikesCount = event.likesCount;
        });
      }
    });
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _loadItem(0);
    });
  }


  @override
  void dispose() {
    _likeEventSub?.cancel();
    _releaseAll();
    super.dispose();
  }

  // ── Kaynak yönetimi ───────────────────────────────────────────────────────

  /// Tüm aktif kaynakları (video + animasyon) serbest bırakır.
  /// Her öğe değişiminde ve dispose'da çağrılır.
  void _releaseAll() {
    _heartAnimCtrl?.stop();
    _heartAnimCtrl?.dispose();
    _heartAnimCtrl = null;
    _releaseVideo();
    _releaseLiveAnims();
    _dragResetAnim?.dispose();
    _dragResetAnim = null;
  }

  void _releaseVideo() {
    _videoCtrl?.removeListener(_videoListener);
    _videoCtrl?.dispose();
    _videoCtrl = null;
    // Ön yüklenmiş controller da serbest bırakılır
    _nextVideoCtrl?.dispose();
    _nextVideoCtrl = null;
  }

  void _releaseLiveAnims() {
    _pulseAnim?.dispose();
    _pulseAnim = null;
    _liveTimerAnim?.removeStatusListener(_onLiveTimerDone);
    _liveTimerAnim?.dispose();
    _liveTimerAnim = null;
  }

  // ── Öğe yükleme koordinatörü ──────────────────────────────────────────────

  Future<void> _loadItem(int index) async {
    if (!mounted) return;
    _advancePending = false;

    final item = widget.group.items[index];

    // Animasyonları ve mevcut video listener'ını serbest bırak;
    // _nextVideoCtrl'ü KORUYARAK sadece aktif video'yu sıfırla.
    _videoCtrl?.removeListener(_videoListener);
    _videoCtrl?.dispose();
    _videoCtrl = null;
    _releaseLiveAnims();
    _heartAnimCtrl?.stop();
    _heartAnimCtrl?.dispose();
    _heartAnimCtrl = null;

    setState(() {
      _itemIndex = index;
      _videoLoading = true;
      _joiningLive = false;
      _heartVisible = false;
      final likeOverride = _likeOverrides[item.id];
      _currentLikesCount = likeOverride?.$2 ?? item.likesCount;
      _currentIsLiked = likeOverride?.$1 ?? item.isLiked;
      _currentViewsCount = item.viewsCount;
    });
    if (item.isVideo) {
      await _loadVideo(item);
    } else if (item.isImage) {
      // Sırada video gelmeyecek; ön yüklenmiş controller'ı temizle
      _nextVideoCtrl?.dispose();
      _nextVideoCtrl = null;
      _startImageCard();
    } else {
      _nextVideoCtrl?.dispose();
      _nextVideoCtrl = null;
      _startLiveCard();
    }

    // Sıradaki öğeyi arka planda hazırla (microtask: UI frame'ini bloke etmez)
    Future.microtask(() => _preloadNextItem(index + 1));
  }

  // ── Sliding-window ön yükleme ─────────────────────────────────────────────

  /// Sıradaki video öğesini sessizce initialize eder; play() çağırmaz.
  /// RAM'i korumak için yalnızca TEK bir ön yüklenmiş controller tutulur:
  /// yeni bir öğeye geçildiğinde eski _nextVideoCtrl dispose edilir.
  Future<void> _preloadNextItem(int nextIndex) async {
    if (!mounted) return;
    if (nextIndex < 0 || nextIndex >= widget.group.items.length) return;

    final nextItem = widget.group.items[nextIndex];
    if (!nextItem.isVideo) return; // Fotoğraf/canlı için preload gerekmez

    final nextUrl = nextItem.videoUrl != null ? ref.read(apiClientProvider).imgUrl(nextItem.videoUrl!) : '';
    if (nextUrl.isEmpty) return;

    // Zaten bu URL için hazırlanmış bir controller varsa tekrar oluşturma
    if (_nextVideoCtrl != null) {
      final existingUrl = _nextVideoCtrl!.dataSource;
      if (existingUrl == nextUrl) return; // Aynı video — zaten hazır
      // Farklı video — eskiyi temizle
      _nextVideoCtrl!.dispose();
      _nextVideoCtrl = null;
    }

    if (!mounted) return;
    final ctrl = VideoPlayerController.networkUrl(Uri.parse(nextUrl));
    try {
      await ctrl.initialize();
    } catch (_) {
      // Ön yükleme sessizce başarısız olabilir; asıl yükleme _loadVideo'da tekrar dener
      await ctrl.dispose();
      return;
    }

    if (!mounted) {
      await ctrl.dispose();
      return;
    }

    // Geçiş sırasında _loadItem çalışmış ve başka bir index yüklenmişse
    // ön yüklenen bu controller artık geçersizdir
    if (_itemIndex + 1 != nextIndex) {
      await ctrl.dispose();
      return;
    }

    _nextVideoCtrl = ctrl;
  }

  // ── Video yükle ve oynat ──────────────────────────────────────────────────

  Future<void> _loadVideo(StoryItem item) async {
    final url = item.videoUrl != null ? ref.read(apiClientProvider).imgUrl(item.videoUrl!) : '';
    if (url.isEmpty) {
      _advanceItem();
      return;
    }

    VideoPlayerController ctrl;

    // Ön yüklenmiş controller URL'si eşleşiyor mu?
    if (_nextVideoCtrl != null &&
        _nextVideoCtrl!.value.isInitialized &&
        _nextVideoCtrl!.dataSource == url) {
      // Hazır controller'ı doğrudan kullan — sıfır gecikme
      ctrl = _nextVideoCtrl!;
      _nextVideoCtrl = null;
    } else {
      // Ön yükleme yok ya da URL farklı; eski controller'ı temizle ve sıfırdan yükle
      _nextVideoCtrl?.dispose();
      _nextVideoCtrl = null;
      ctrl = VideoPlayerController.networkUrl(Uri.parse(url));
      try {
        await ctrl.initialize();
      } catch (e, st) {
        await Sentry.captureException(e, stackTrace: st);
        await ctrl.dispose();
        if (mounted) _advanceItem();
        return;
      }
    }

    if (!mounted) {
      await ctrl.dispose();
      return;
    }

    ctrl.addListener(_videoListener);
    await ctrl.play();

    setState(() {
      _videoCtrl = ctrl;
      _videoLoading = false;
    });

    // Görüntüleme kaydı — backend kendi görüntülemesini ve tekrarları yoksayar
    ref.read(storyViewerViewModelProvider.notifier).recordView(item.id);
  }

  /// Video sonuna yaklaştığında otomatik geçişi tetikler.
  /// Listener içinden setState çağırmamak için [Future.microtask] kullanılır.
  void _videoListener() {
    if (!mounted || _videoCtrl == null || _advancePending) return;
    final val = _videoCtrl!.value;
    if (val.isInitialized &&
        !val.isBuffering &&
        val.position >= val.duration - const Duration(milliseconds: 300)) {
      _advancePending = true;
      _videoCtrl!.removeListener(_videoListener);
      Future.microtask(_advanceItem);
    }
  }

  // ── Canlı yayın kartı ─────────────────────────────────────────────────────

  /// İki AnimationController başlatır:
  ///   [_pulseAnim]    — avatarı nefes aldırır (800ms, looping)
  ///   [_liveTimerAnim] — 5 saniye sonra sıradaki öğeye geçer
  /// Fotoğraf hikayesi: 5 saniye göster, sonra geç.
  void _startImageCard() {
    final item = _currentItem;
    _pulseAnim = null;
    _liveTimerAnim = AnimationController(
      vsync: this,
      duration: const Duration(seconds: 5),
    );
    _liveTimerAnim!.addStatusListener(_onLiveTimerDone);
    _liveTimerAnim!.forward();
    setState(() => _videoLoading = false);
    ref.read(storyViewerViewModelProvider.notifier).recordView(item.id);
  }

  void _startLiveCard() {
    _pulseAnim = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 800),
    )..repeat(reverse: true);

    _liveTimerAnim = AnimationController(
      vsync: this,
      duration: const Duration(seconds: 5),
    );
    _liveTimerAnim!.addStatusListener(_onLiveTimerDone);
    _liveTimerAnim!.forward();

    setState(() => _videoLoading = false);
  }

  void _onLiveTimerDone(AnimationStatus status) {
    if (status == AnimationStatus.completed && !_advancePending) {
      _advancePending = true;
      Future.microtask(_advanceItem);
    }
  }

  // ── Navigasyon ────────────────────────────────────────────────────────────

  void _advanceItem() {
    if (!mounted) return;
    if (_itemIndex < widget.group.items.length - 1) {
      _loadItem(_itemIndex + 1);
    } else {
      widget.onNextGroup();
    }
  }

  void _retreatItem() {
    if (!mounted) return;
    if (_itemIndex > 0) {
      _loadItem(_itemIndex - 1);
    } else {
      widget.onPrevGroup();
    }
  }

  // ── Beğeni ───────────────────────────────────────────────────────────────

  Future<void> _toggleStoryLike() async {
    // Optimistic UI
    HapticFeedback.lightImpact();
    final prevLiked = _currentIsLiked;
    final prevCount = _currentLikesCount;
    setState(() {
      _currentIsLiked = !_currentIsLiked;
      _currentLikesCount += _currentIsLiked ? 1 : -1;
    });
    try {
      final result = await ref.read(storyViewerViewModelProvider.notifier).toggleLike(_currentItem.id);
      if (mounted) {
        setState(() {
          _currentLikesCount = result['likes_count'] as int? ?? _currentLikesCount;
          _currentIsLiked = result['is_liked'] as bool? ?? _currentIsLiked;
        });
      }
    } catch (_) {
      if (mounted) setState(() { _currentIsLiked = prevLiked; _currentLikesCount = prevCount; });
    }
  }

  /// Çift tıklamada büyüyüp kaybolan kalp animasyonu oynatır.
  /// Henüz beğenilmemişse otomatik beğenir. Hikaye sahibi kendi hikayesini beğenemez.
  Future<void> _triggerHeartAnimation() async {
    if (_isMine) return;
    if (!_currentIsLiked) _toggleStoryLike();
    _heartAnimCtrl?.stop();
    _heartAnimCtrl?.dispose();
    _heartAnimCtrl = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 900),
    );
    if (!mounted) return;
    setState(() => _heartVisible = true);
    try {
      await _heartAnimCtrl!.forward();
    } catch (_) {}
    if (mounted) setState(() => _heartVisible = false);
    _heartAnimCtrl?.dispose();
    _heartAnimCtrl = null;
  }

  // ── Duraklatma / Sürdürme ─────────────────────────────────────────────────

  void _pauseStory() {
    _videoCtrl?.pause();
    _liveTimerAnim?.stop();
  }

  void _resumeStory() {
    if (!mounted) return;
    _videoCtrl?.play();
    _liveTimerAnim?.forward();
  }

  // ── Kim Gördü? ────────────────────────────────────────────────────────────

  Future<void> _showViewersSheet() async {
    final item = _currentItem;
    _pauseStory();

    await showModalBottomSheet<void>(
      context: context,
      backgroundColor: Colors.transparent,
      isScrollControlled: true,
      builder: (_) => _ViewersSheet(storyId: item.id),
    );

    _resumeStory();
  }

  // ── Kim Beğendi? ─────────────────────────────────────────────────────────

  Future<void> _showLikersSheet() async {
    final item = _currentItem;
    _pauseStory();

    await showModalBottomSheet<void>(
      context: context,
      backgroundColor: Colors.transparent,
      isScrollControlled: true,
      builder: (_) => _LikersSheet(storyId: item.id),
    );

    _resumeStory();
  }

  // ── Hikaye Sil ────────────────────────────────────────────────────────────

  Future<void> _confirmDeleteStory() async {
    final loc = ref.watch(localizationProvider);
    _pauseStory();
    await Future.delayed(const Duration(milliseconds: 300));

    if (!mounted) return;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(loc.t('storyDelete')),
        content: Text(loc.t('storyDeleteConfirm')),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(false),
            child: Text(loc.t('btnCancel')),
          ),
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(true),
            style: TextButton.styleFrom(foregroundColor: Colors.red),
            child: Text(loc.t('btnDelete')),
          ),
        ],
      ),
    );
    if (!mounted) return;
    if (confirmed != true) {
      _resumeStory();
      return;
    }
    try {
      await ref.read(storyViewerViewModelProvider.notifier).deleteStory(_currentItem.id);
      if (!mounted) return;
      // Provider'ı geçersiz kıl → tray arka planda güncellenir
      ProviderScope.containerOf(context).invalidate(myStoriesProvider);
      // Sıradaki hikayeye geç; kalmadıysa viewer'ı kapat
      if (_itemIndex < widget.group.items.length - 1) {
        _loadItem(_itemIndex + 1);
      } else {
        widget.onClose();
      }
    } catch (e, st) {
      // Story zaten silinmişse (expired veya önceden silindi) başarı say
      if (e is AppException && (e.code == 'NOT_FOUND' || e.statusCode == 404)) {
        if (!mounted) return;
        ProviderScope.containerOf(context).invalidate(myStoriesProvider);
        if (_itemIndex < widget.group.items.length - 1) {
          _loadItem(_itemIndex + 1);
        } else {
          widget.onClose();
        }
        return;
      }
      await Sentry.captureException(e, stackTrace: st);
      if (mounted) {
        TeqToast.error(loc.t('storyDeleteFailed'));
        _resumeStory();
      }
    }
  }

  /// "Yayına Katıl" akışı: aktif yayın listesini çekip SwipeLiveScreen'e geçer.
  /// Hedef yayın listede varsa swipe yapılabilir; yoksa (gizli/bitmiş) single moda düşer.
  Future<void> _joinLive() async {
    final streamId = _currentItem.streamId;
    if (streamId == null || !mounted) return;
    setState(() => _joiningLive = true);

    List<StreamOut> streams;
    try {
      streams = await ref.read(streamServiceProvider).getActiveStreams();
    } catch (_) {
      streams = [];
    }

    if (!mounted) return;

    final idx = streams.indexWhere((s) => s.id == streamId);
    
    // Erken bağlantı başlat
    StreamConnectionManager.instance.prefetchForImmediateJoin(streamId);
    
    await Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => idx != -1
            ? SwipeLiveScreen(streams: streams, initialIndex: idx)
            : SwipeLiveScreen.single(streamId: streamId),
      ),
    );
    if (mounted) setState(() => _joiningLive = false);
  }

  // ── Build ─────────────────────────────────────────────────────────────────

  @override
  Widget build(BuildContext context) {
    final isLive  = _currentItem.isLiveRedirect;
    final isImage = _currentItem.isImage;
    return GestureDetector(
      // ── Etkileşimli dikey kaydırma ──────────────────────────────────────
      onVerticalDragStart: (_) {
        // Aktif spring-back varsa iptal et; kullanıcı yeniden sürüklüyor
        _dragResetAnim?.stop();
        _dragResetAnim?.dispose();
        _dragResetAnim = null;
      },
      onVerticalDragUpdate: (details) {
        setState(() => _verticalDragOffset += details.delta.dy);
      },
      // PageView yatay gesture'ı kapınca onEnd değil onCancel gelir —
      // bu durumda offset'i spring-back ile sıfırla, yoksa ekran takılır.
      onVerticalDragCancel: _springBackToZero,
      onVerticalDragEnd: (details) {
        if (_verticalDragOffset > 150) {
          widget.onClose();
        } else if (_verticalDragOffset < -150) {
          _goToProfile(context);
        } else {
          _springBackToZero();
        }
      },
      child: Transform.translate(
        offset: Offset(0, _verticalDragOffset),
        child: Transform.scale(
          scale: 1.0 - (_verticalDragOffset.abs() / 1000).clamp(0.0, 0.15),
          child: Stack(
            fit: StackFit.expand,
            children: [
              if (isLive)
                _buildLiveRedirectCard(context)
              else if (isImage)
                _buildImageArea()
              else
                _buildVideoArea(),
              // Tap nav yalnızca video/fotoğraf öğelerinde
              if (!isLive) _buildTapNav(),
              _buildProgressBars(context),
              _buildUserOverlay(context),
              // Beğeni butonu — yalnızca video/fotoğraf öğelerinde, sağ alt
              if (!isLive) _buildLikeButton(context),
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
                                shadows: [Shadow(color: Colors.black38, blurRadius: 24)],
                              ),
                            ),
                          );
                        },
                      ),
                    ),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }

  // ── Video alanı ───────────────────────────────────────────────────────────

  Widget _buildVideoArea() {
    final ctrl = _videoCtrl;
    if (ctrl == null || !ctrl.value.isInitialized || _videoLoading) {
      return const ColoredBox(
        color: Colors.black,
        child: Center(
          child: CircularProgressIndicator(
            color: Colors.white54,
            strokeWidth: 2,
          ),
        ),
      );
    }
    return ColoredBox(
      color: Colors.black,
      child: SizedBox.expand(
        child: FittedBox(
          fit: BoxFit.contain,
          child: SizedBox(
            width: ctrl.value.size.width,
            height: ctrl.value.size.height,
            child: VideoPlayer(ctrl),
          ),
        ),
      ),
    );
  }

  // ── Fotoğraf alanı ───────────────────────────────────────────────────────

  Widget _buildImageArea() {
    final item = _currentItem;
    // Fotoğraf hikayelerde görsel video_url'e kaydedilir (thumbnail_url null olur)
    final rawUrl = item.thumbnailUrl ?? item.videoUrl;
    if (_videoLoading || rawUrl == null) {
      return const ColoredBox(
        color: Colors.black,
        child: Center(
          child: CircularProgressIndicator(color: Colors.white54, strokeWidth: 2),
        ),
      );
    }
    final url = ref.read(apiClientProvider).imgUrl(rawUrl);
    return ColoredBox(
      color: Colors.black,
      child: Center(
        child: CachedNetworkImage(
          imageUrl: url,
          cacheManager: TeqlifCacheManager(),
          memCacheWidth: 800,
          fit: BoxFit.contain,
          placeholder: (_, _) => const CircularProgressIndicator(
            color: Colors.white54,
            strokeWidth: 2,
          ),
          errorWidget: (_, _, _) => const Icon(
            Icons.broken_image_outlined,
            color: Colors.white38,
            size: 64,
          ),
        ),
      ),
    );
  }

  // ── Canlı yayın yönlendirme kartı ────────────────────────────────────────

  Widget _buildLiveRedirectCard(BuildContext context) {
    final loc = ref.watch(localizationProvider);
    final user = widget.group.user;
    final avatarUrl = user.profileImageThumbUrl ?? user.profileImageUrl;
    final resolved = avatarUrl != null ? ref.read(apiClientProvider).imgUrl(avatarUrl) : null;

    return ColoredBox(
      color: Colors.black,
      child: Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            // Nabız atan büyük avatar
            if (_pulseAnim != null)
              AnimatedBuilder(
                animation: _pulseAnim!,
                builder: (_, child) => Transform.scale(
                  scale: 1.0 + (_pulseAnim!.value * 0.08),
                  child: child,
                ),
                child: Container(
                  width: 110,
                  height: 110,
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    gradient: const LinearGradient(
                      colors: [Color(0xFFFF4136), Color(0xFFFF851B)],
                      begin: AlignmentDirectional.topStart,
                      end: AlignmentDirectional.bottomEnd,
                    ),
                    boxShadow: [
                      BoxShadow(
                        color: const Color(0xFFFF4136).withValues(alpha: 0.5),
                        blurRadius: 20,
                        spreadRadius: 4,
                      ),
                    ],
                  ),
                  padding: const EdgeInsets.all(3),
                  child: ClipOval(
                    child: resolved != null
                        ? CachedNetworkImage(
                            imageUrl: resolved,
                            cacheKey: TeqlifCacheManager.avatarCacheKey(user.username, resolved),
                            cacheManager: TeqlifCacheManager(),
                            memCacheWidth: 400,
                            fit: BoxFit.cover,
                            alignment: Alignment.center,
                            errorWidget: (_, _, _) =>
                                _InitialsBubble(username: user.username),
                          )
                        : _InitialsBubble(username: user.username),
                  ),
                ),
              ),
            const SizedBox(height: 20),
            // "Şu an Canlı Yayında!"
            Text(
              loc.t('storyLiveNow'),
              style: const TextStyle(
                color: Colors.white,
                fontSize: 20,
                fontWeight: FontWeight.w700,
                shadows: [Shadow(color: Colors.black54, blurRadius: 8)],
              ),
            ),
            const SizedBox(height: 6),
            Text(
              user.username,
              style: const TextStyle(
                color: Colors.white70,
                fontSize: 14,
                fontWeight: FontWeight.w500,
              ),
            ),
            const SizedBox(height: 32),
            // Yayına Katıl butonu
            ElevatedButton(
              onPressed: _joiningLive ? null : _joinLive,
              style: ElevatedButton.styleFrom(
                backgroundColor: const Color(0xFFFF4136),
                foregroundColor: Colors.white,
                padding: const EdgeInsets.symmetric(
                  horizontal: 36,
                  vertical: 14,
                ),
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(30),
                ),
                elevation: 6,
              ),
              child: _joiningLive
                  ? const SizedBox(
                      width: 20,
                      height: 20,
                      child: CircularProgressIndicator(
                        color: Colors.white,
                        strokeWidth: 2,
                      ),
                    )
                  : Text(
                      loc.t('storyJoinLive'),
                      style: const TextStyle(
                        fontSize: 16,
                        fontWeight: FontWeight.w700,
                        letterSpacing: 0.3,
                      ),
                    ),
            ),
          ],
        ),
      ),
    );
  }

  // ── Tap + Swipe navigasyon ────────────────────────────────────────────────

  Widget _buildTapNav() {
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTapDown: (details) => _lastTapPosition = details.localPosition,
      onTap: () {
        final pos = _lastTapPosition;
        if (pos == null) return;
        final width = MediaQuery.of(context).size.width;
        if (pos.dx < width * 0.3) {
          _retreatItem();
        } else {
          _advanceItem();
        }
      },
      onDoubleTap: _triggerHeartAnimation,
      onLongPressStart: (_) => _pauseStory(),
      onLongPressEnd: (_) => _resumeStory(),
      onLongPressCancel: () => _resumeStory(),
      child: const SizedBox.expand(),
    );
  }

  // ── Profil navigasyonu ────────────────────────────────────────────────────

  void _goToProfile(BuildContext context) {
    final user = widget.group.user;
    _pauseStory();
    if (_isMine) {
      Navigator.of(context).pop();
      return;
    }
    Navigator.of(context)
        .push(MaterialPageRoute(
          builder: (_) => PublicProfileScreen(
            username: user.username,
            userId: user.id,
          ),
        ))
        .then((_) => _resumeStory());
  }

  // ── Üst progress barlar ───────────────────────────────────────────────────

  Widget _buildProgressBars(BuildContext context) {
    final total = widget.group.items.length;
    final topPad = MediaQuery.of(context).padding.top + 10;
    return Positioned(
      top: topPad,
      left: 10,
      right: 10,
      child: Row(
        children: List.generate(total, (i) {
          final barState = i < _itemIndex
              ? _BarState.full
              : i > _itemIndex
                  ? _BarState.empty
                  : _BarState.active;
          final isActive = barState == _BarState.active;
          return Expanded(
            child: Padding(
              padding: EdgeInsetsDirectional.only(end: i < total - 1 ? 3.0 : 0),
              child: _StoryProgressBar(
                state: barState,
                // Video öğesi aktifse controller, canlı ise timer animasyonu ver
                videoController: isActive && _currentItem.isVideo
                    ? _videoCtrl
                    : null,
                liveAnim: isActive && (_currentItem.isLiveRedirect || _currentItem.isImage)
                    ? _liveTimerAnim
                    : null,
              ),
            ),
          );
        }),
      ),
    );
  }

  // ── "Kim Gördü?" altta ortalanmış buton ──────────────────────────────────

  // ── Beğeni butonu — sağ alt ──────────────────────────────────────────────

  Widget _buildLikeButton(BuildContext context) {
    final bottomPad = MediaQuery.of(context).padding.bottom + 24;
    return Positioned(
      bottom: bottomPad,
      right: 16,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          if (_isMine) ...[
            // Hikaye sahibi: beğeni sayısını göster, 0 ise hiç gösterme
            if (_currentLikesCount > 0) ...[
              GestureDetector(
                onTap: _showLikersSheet,
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    const Icon(
                      Icons.favorite,
                      color: Colors.red,
                      size: 28,
                      shadows: [Shadow(color: Colors.black54, blurRadius: 8)],
                    ),
                    const SizedBox(height: 3),
                    Text(
                      '$_currentLikesCount',
                      style: const TextStyle(
                        color: Colors.white,
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                        shadows: [Shadow(color: Colors.black54, blurRadius: 6)],
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 10),
            ],
            // Kim Gördü? butonu
            GestureDetector(
              onTap: _showViewersSheet,
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  const Icon(
                    Icons.remove_red_eye_outlined,
                    color: Colors.white,
                    size: 24,
                    shadows: [Shadow(color: Colors.black54, blurRadius: 8)],
                  ),
                  const SizedBox(height: 3),
                  Text(
                    '$_currentViewsCount',
                    style: const TextStyle(
                      color: Colors.white,
                      fontSize: 12,
                      fontWeight: FontWeight.w600,
                      shadows: [Shadow(color: Colors.black54, blurRadius: 6)],
                    ),
                  ),
                ],
              ),
            ),
          ] else ...[
            // Diğer kullanıcılar: etkileşimli beğeni butonu
            GestureDetector(
              onTap: _toggleStoryLike,
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(
                    _currentIsLiked ? Icons.favorite : Icons.favorite_border,
                    color: _currentIsLiked ? Colors.red : Colors.white,
                    size: 28,
                    shadows: const [Shadow(color: Colors.black54, blurRadius: 8)],
                  ),
                  if (_currentLikesCount > 0) ...[
                    const SizedBox(height: 3),
                    Text(
                      '$_currentLikesCount',
                      style: const TextStyle(
                        color: Colors.white,
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                        shadows: [Shadow(color: Colors.black54, blurRadius: 6)],
                      ),
                    ),
                  ],
                ],
              ),
            ),
          ],
        ],
      ),
    );
  }

  // ── Kullanıcı overlay (avatar + ad + kapat) ───────────────────────────────

  Widget _buildUserOverlay(BuildContext context) {
    final user = widget.group.user;
    final avatarUrl = user.profileImageThumbUrl ?? user.profileImageUrl;
    final resolved = avatarUrl != null ? ref.read(apiClientProvider).imgUrl(avatarUrl) : null;
    final topPad = MediaQuery.of(context).padding.top + 28;

    return Positioned(
      top: topPad,
      left: 12,
      right: 12,
      child: Row(
        children: [
          // Avatar
          Container(
            width: 36,
            height: 36,
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              border: Border.all(color: Colors.white, width: 1.5),
            ),
            child: ClipOval(
              child: resolved != null
                  ? CachedNetworkImage(
                      imageUrl: resolved,
                      cacheKey: TeqlifCacheManager.avatarCacheKey(user.username, resolved),
                      cacheManager: TeqlifCacheManager(),
                      memCacheWidth: 400,
                      fit: BoxFit.cover,
                      alignment: Alignment.center,
                      errorWidget: (_, _, _) =>
                          _InitialsBubble(username: user.username),
                    )
                  : _InitialsBubble(username: user.username),
            ),
          ),
          const SizedBox(width: 9),
          // Kullanıcı adı
          Expanded(
            child: Text(
              user.username,
              style: const TextStyle(
                color: Colors.white,
                fontSize: 13.5,
                fontWeight: FontWeight.w600,
                shadows: [Shadow(color: Colors.black54, blurRadius: 6)],
              ),
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
            ),
          ),
          // Kendi hikayesiyse: üç nokta menü
          if (_isMine) ...[
            PopupMenuButton<String>(
              icon: const Icon(
                Icons.more_vert,
                color: Colors.white,
                size: 24,
                shadows: [Shadow(color: Colors.black54, blurRadius: 6)],
              ),
              color: AppColors.surface(context),
              onSelected: (val) {
                if (val == 'delete') _confirmDeleteStory();
              },
              itemBuilder: (_) => [
                PopupMenuItem(
                  value: 'delete',
                  child: Row(
                    children: [
                      const Icon(Icons.delete_outline, color: Colors.red, size: 18),
                      const SizedBox(width: 8),
                      Text(
                        ref.read(localizationProvider).t('storyDelete'),
                        style: const TextStyle(color: Colors.red),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ],
          // Kapat
          GestureDetector(
            onTap: widget.onClose,
            child: const Padding(
              padding: EdgeInsets.all(6),
              child: Icon(
                Icons.close,
                color: Colors.white,
                size: 24,
                shadows: [Shadow(color: Colors.black54, blurRadius: 6)],
              ),
            ),
          ),
        ],
      ),
    );
  }
}

// ── Progress bar ─────────────────────────────────────────────────────────────

enum _BarState { full, empty, active }

/// Video öğelerinde [ValueListenableBuilder] ile video konumunu,
/// live_redirect öğelerinde [AnimatedBuilder] ile 5s timer'ı takip eder.
/// Yalnızca kendi alt ağacını rebuild ederek gereksiz yeniden çizimi önler.
class _StoryProgressBar extends ConsumerWidget {
  final _BarState state;
  final VideoPlayerController? videoController;
  final AnimationController? liveAnim;

  const _StoryProgressBar({
    required this.state,
    this.videoController,
    this.liveAnim,
  });

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    if (state == _BarState.full) return _bar(1.0);
    if (state == _BarState.empty) return _bar(0.0);

    // Aktif — video
    if (videoController != null) {
      return ValueListenableBuilder<VideoPlayerValue>(
        valueListenable: videoController!,
        builder: (_, val, _) {
          final dur = val.duration.inMilliseconds;
          final pos = val.position.inMilliseconds;
          return _bar(dur > 0 ? (pos / dur).clamp(0.0, 1.0) : 0.0);
        },
      );
    }

    // Aktif — live redirect (5 saniyelik timer)
    if (liveAnim != null) {
      return AnimatedBuilder(
        animation: liveAnim!,
        builder: (_, _) => _bar(liveAnim!.value),
      );
    }

    return _bar(0.0);
  }

  Widget _bar(double value) => LinearProgressIndicator(
        value: value,
        backgroundColor: Colors.white30,
        valueColor: const AlwaysStoppedAnimation(Colors.white),
        minHeight: 2.5,
        borderRadius: BorderRadius.circular(2),
      );
}

// ── Kim Gördü? bottom sheet ───────────────────────────────────────────────────

class _ViewersSheet extends ConsumerStatefulWidget {
  final int storyId;
  const _ViewersSheet({required this.storyId});

  @override
  ConsumerState<_ViewersSheet> createState() => _ViewersSheetState();
}

class _ViewersSheetState extends ConsumerState<_ViewersSheet> {
  @override
  Widget build(BuildContext context) {
    final loc = ref.watch(localizationProvider);
    final bottomPad = MediaQuery.of(context).padding.bottom;
    final asyncState = ref.watch(storyViewersViewModelProvider(widget.storyId));
    final viewers = asyncState.valueOrNull ?? [];
    final isLoading = asyncState.isLoading;
    final errorMsg = asyncState.hasError ? loc.t('storyViewersLoadFailed') : null;

    return Container(
      decoration: BoxDecoration(
        color: AppColors.surface(context),
        borderRadius: const BorderRadius.vertical(top: Radius.circular(20)),
      ),
      constraints: BoxConstraints(
        maxHeight: MediaQuery.of(context).size.height * 0.6,
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          // Tutma çubuğu
          const SizedBox(height: 12),
          Container(
            width: 40,
            height: 4,
            decoration: BoxDecoration(
              color: AppColors.border(context),
              borderRadius: BorderRadius.circular(2),
            ),
          ),
          const SizedBox(height: 14),
          // Başlık
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 20),
            child: Row(
              children: [
                Icon(Icons.remove_red_eye_outlined,
                    size: 18, color: AppColors.textSecondary(context)),
                const SizedBox(width: 8),
                Text(
                  loc.t('storyWhoViewed'),
                  style: TextStyle(
                    fontSize: 15,
                    fontWeight: FontWeight.w700,
                    color: AppColors.textPrimary(context),
                  ),
                ),
                if (viewers.isNotEmpty) ...[
                  const SizedBox(width: 6),
                  Text(
                    '(${viewers.length})',
                    style: TextStyle(
                      fontSize: 13,
                      color: AppColors.textSecondary(context),
                    ),
                  ),
                ],
              ],
            ),
          ),
          const SizedBox(height: 10),
          Divider(height: 1, color: AppColors.divider(context)),
          // İçerik
          if (isLoading)
            Padding(
              padding: const EdgeInsets.all(40),
              child: CircularProgressIndicator(color: kPrimary),
            )
          else if (errorMsg != null)
            Padding(
              padding: const EdgeInsets.all(32),
              child: Text(
                errorMsg,
                textAlign: TextAlign.center,
                style: TextStyle(color: AppColors.textSecondary(context)),
              ),
            )
          else if (viewers.isEmpty)
            Padding(
              padding: const EdgeInsets.all(32),
              child: Text(
                loc.t('storyNoViewersYet'),
                textAlign: TextAlign.center,
                style: TextStyle(color: AppColors.textSecondary(context)),
              ),
            )
          else
            Flexible(
              child: ListView.builder(
                shrinkWrap: true,
                padding: EdgeInsets.only(bottom: bottomPad + 8),
                itemCount: viewers.length,
                itemBuilder: (_, i) {
                  final v = viewers[i];
                  final timeAgo = _formatTime(context, v.viewedAt);
                  return ListTile(
                    onTap: () {
                      final nav = Navigator.of(context);
                      nav.pop();
                      nav.push(MaterialPageRoute(
                        builder: (_) => PublicProfileScreen(
                          username: v.username,
                          userId: v.userId,
                        ),
                      ));
                    },
                    leading: _SheetAvatar(
                      username: v.username,
                      thumbUrl: v.profileImageThumbUrl,
                    ),
                    title: Text(
                      v.username,
                      style: TextStyle(
                        fontWeight: FontWeight.w600,
                        color: AppColors.textPrimary(context),
                        fontSize: 14,
                      ),
                    ),
                    subtitle: Text(
                      v.fullName,
                      style: TextStyle(
                        color: AppColors.textSecondary(context),
                        fontSize: 12,
                      ),
                    ),
                    trailing: Text(
                      timeAgo,
                      style: TextStyle(
                        color: AppColors.textSecondary(context),
                        fontSize: 11,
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

  String _formatTime(BuildContext context, DateTime dt) {
    final diff = DateTime.now().difference(dt.toLocal());
    final loc = ref.read(localizationProvider);
    if (diff.inMinutes < 1) return loc.t('timeJustNow');
    if (diff.inHours < 1) return loc.tOr('timeAgoMinutes', '${diff.inMinutes}d önce').replaceAll('{count}', '${diff.inMinutes}');
    if (diff.inDays < 1) return loc.tOr('timeAgoHours', '${diff.inHours}s önce').replaceAll('{count}', '${diff.inHours}');
    return loc.tOr('timeAgoDays', '${diff.inDays}g önce').replaceAll('{count}', '${diff.inDays}');
  }
}

// ── Kim Beğendi? bottom sheet ─────────────────────────────────────────────────

class _LikersSheet extends ConsumerStatefulWidget {
  final int storyId;
  const _LikersSheet({required this.storyId});

  @override
  ConsumerState<_LikersSheet> createState() => _LikersSheetState();
}

class _LikersSheetState extends ConsumerState<_LikersSheet> {
  @override
  Widget build(BuildContext context) {
    final loc = ref.watch(localizationProvider);
    final bottomPad = MediaQuery.of(context).padding.bottom;
    final asyncState = ref.watch(storyLikersViewModelProvider(widget.storyId));
    final likers = asyncState.valueOrNull ?? [];
    final isLoading = asyncState.isLoading;
    final errorMsg = asyncState.hasError ? loc.t('storyLikersLoadFailed') : null;

    return Container(
      decoration: BoxDecoration(
        color: AppColors.surface(context),
        borderRadius: const BorderRadius.vertical(top: Radius.circular(20)),
      ),
      constraints: BoxConstraints(
        maxHeight: MediaQuery.of(context).size.height * 0.6,
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          const SizedBox(height: 12),
          Container(
            width: 40,
            height: 4,
            decoration: BoxDecoration(
              color: AppColors.border(context),
              borderRadius: BorderRadius.circular(2),
            ),
          ),
          const SizedBox(height: 14),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 20),
            child: Row(
              children: [
                Icon(Icons.favorite, size: 18, color: Colors.red),
                const SizedBox(width: 8),
                Text(
                  loc.t('storyWhoLiked'),
                  style: TextStyle(
                    fontSize: 15,
                    fontWeight: FontWeight.w700,
                    color: AppColors.textPrimary(context),
                  ),
                ),
                if (likers.isNotEmpty) ...[
                  const SizedBox(width: 6),
                  Text(
                    '(${likers.length})',
                    style: TextStyle(
                      fontSize: 13,
                      color: AppColors.textSecondary(context),
                    ),
                  ),
                ],
              ],
            ),
          ),
          const SizedBox(height: 10),
          Divider(height: 1, color: AppColors.divider(context)),
          if (isLoading)
            Padding(
              padding: const EdgeInsets.all(40),
              child: CircularProgressIndicator(color: kPrimary),
            )
          else if (errorMsg != null)
            Padding(
              padding: const EdgeInsets.all(32),
              child: Text(
                errorMsg,
                textAlign: TextAlign.center,
                style: TextStyle(color: AppColors.textSecondary(context)),
              ),
            )
          else if (likers.isEmpty)
            Padding(
              padding: const EdgeInsets.all(32),
              child: Text(
                loc.t('storyNoLikersYet'),
                textAlign: TextAlign.center,
                style: TextStyle(color: AppColors.textSecondary(context)),
              ),
            )
          else
            Flexible(
              child: ListView.builder(
                shrinkWrap: true,
                padding: EdgeInsets.only(bottom: bottomPad + 8),
                itemCount: likers.length,
                itemBuilder: (_, i) {
                  final l = likers[i];
                  final timeAgo = _formatLikeTime(context, l.likedAt);
                  return ListTile(
                    onTap: () {
                      final nav = Navigator.of(context);
                      nav.pop();
                      nav.push(MaterialPageRoute(
                        builder: (_) => PublicProfileScreen(
                          username: l.username,
                          userId: l.userId,
                        ),
                      ));
                    },
                    leading: _SheetAvatar(
                      username: l.username,
                      thumbUrl: l.profileImageThumbUrl,
                    ),
                    title: Text(
                      l.username,
                      style: TextStyle(
                        fontWeight: FontWeight.w600,
                        color: AppColors.textPrimary(context),
                        fontSize: 14,
                      ),
                    ),
                    subtitle: Text(
                      l.fullName,
                      style: TextStyle(
                        color: AppColors.textSecondary(context),
                        fontSize: 12,
                      ),
                    ),
                    trailing: Text(
                      timeAgo,
                      style: TextStyle(
                        color: AppColors.textSecondary(context),
                        fontSize: 11,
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

  String _formatLikeTime(BuildContext context, DateTime dt) {
    final diff = DateTime.now().difference(dt.toLocal());
    final loc = ref.read(localizationProvider);
    if (diff.inMinutes < 1) return loc.t('timeJustNow');
    if (diff.inHours < 1) return loc.tOr('timeAgoMinutes', '${diff.inMinutes}d önce').replaceAll('{count}', '${diff.inMinutes}');
    if (diff.inDays < 1) return loc.tOr('timeAgoHours', '${diff.inHours}s önce').replaceAll('{count}', '${diff.inHours}');
    return loc.tOr('timeAgoDays', '${diff.inDays}g önce').replaceAll('{count}', '${diff.inDays}');
  }
}

// ── Sheet satırlarında avatar ─────────────────────────────────────────────────

class _SheetAvatar extends ConsumerWidget {
  final String username;
  final String? thumbUrl;

  const _SheetAvatar({required this.username, this.thumbUrl});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final resolved = thumbUrl != null
        ? ref.read(apiClientProvider).imgUrl(thumbUrl!)
        : null;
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
                cacheKey: TeqlifCacheManager.avatarCacheKey(username, resolved),
                cacheManager: TeqlifCacheManager(),
                width: 44,
                height: 44,
                fit: BoxFit.cover,
                errorWidget: (_, _, _) => Text(
                  initial,
                  style: TextStyle(
                    color: kPrimary,
                    fontWeight: FontWeight.w700,
                    fontSize: 15,
                  ),
                ),
              ),
            )
          : Text(
              initial,
              style: TextStyle(
                color: kPrimary,
                fontWeight: FontWeight.w700,
                fontSize: 15,
              ),
            ),
    );
  }
}

// ── Profil fotoğrafı yoksa baş harf ─────────────────────────────────────────

class _InitialsBubble extends ConsumerWidget {
  final String username;

  const _InitialsBubble({required this.username});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return ColoredBox(
      color: kPrimaryDark,
      child: Center(
        child: Text(
          username.isNotEmpty ? username[0].toUpperCase() : '?',
          style: const TextStyle(
            color: Colors.white,
            fontWeight: FontWeight.w700,
            fontSize: 14,
          ),
        ),
      ),
    );
  }
}
