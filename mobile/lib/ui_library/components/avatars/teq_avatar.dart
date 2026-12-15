import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../config/app_colors.dart';
import '../../../config/theme.dart';
import '../../../models/user_status.dart';
import '../../../providers/user_status_provider.dart';
import '../../../services/image_cache_manager.dart';
import '../badges/tier_crown_badge.dart';

/// Teqlif avatar bileşeni — hikaye, canlı yayın ve üyelik rozetini tek widget'ta birleştirir.
///
/// [userId] verildiğinde UserStatusRepository'yi dinler; WS push geldiğinde
/// sayfayı yeniden yüklemeye gerek kalmadan halka durumu güncellenir.
/// Props (isLive, hasStory, activeStreamId) repository dolana kadar seed değeri olarak kullanılır.
///
/// Durum önceliği: live > story > bare (sadece bir halka katmanı).
/// CANLI pill: yalnızca isLive && size >= 48.
/// Tier rozeti: sağ alt köşe; standard tier'da görünmez.
class TeqAvatar extends ConsumerStatefulWidget {
  final double size;
  final String? imageUrl;
  final String username;
  final String userType;
  final bool hasStory;
  final bool isLive;
  final int? activeStreamId;
  final int? userId;
  final VoidCallback? onTap;

  const TeqAvatar({
    super.key,
    required this.size,
    required this.username,
    this.imageUrl,
    this.userType = 'standard',
    this.hasStory = false,
    this.isLive = false,
    this.activeStreamId,
    this.userId,
    this.onTap,
  });

  @override
  ConsumerState<TeqAvatar> createState() => _TeqAvatarState();
}

class _TeqAvatarState extends ConsumerState<TeqAvatar>
    with SingleTickerProviderStateMixin {
  AnimationController? _glowCtrl;
  Animation<double>? _glow;

  // ── Seed verisi endpoint'ten gelir; WS repo dolana kadar kullanılır ──────────

  @override
  void initState() {
    super.initState();
    // Repo'da taze WS verisi varsa ezme — yalnızca ilk mount'ta (repo miss) seed et.
    if (widget.userId == null ||
        ref.read(userStatusRepositoryProvider).get(widget.userId!) == null) {
      _seedRepository();
    }
    final initIsLive = widget.userId != null
        ? ref.read(userStatusProvider(widget.userId!)).valueOrNull?.isLive ?? widget.isLive
        : widget.isLive;
    if (initIsLive) _startGlow();
  }

  @override
  void didUpdateWidget(TeqAvatar old) {
    super.didUpdateWidget(old);
    // Yalnızca prop değiştiğinde seed et — aksi halde scroll/rebuild WS durumunu ezer.
    final propsChanged = old.userId != widget.userId ||
        old.isLive != widget.isLive ||
        old.hasStory != widget.hasStory ||
        old.activeStreamId != widget.activeStreamId;
    if (propsChanged) {
      Future.microtask(_seedRepository); // build döngüsü dışında stream broadcast
    }
    // userId=null: WS yok, prop değişimini doğrudan glow'a yansıt.
    if (widget.userId == null && propsChanged) {
      if (widget.isLive && !old.isLive) _startGlow();
      else if (!widget.isLive && old.isLive) _stopGlow();
    }
  }

  void _seedRepository() {
    // mounted guard: Future.microtask ile çağrıldığında widget dispose edilmiş olabilir.
    if (!mounted || widget.userId == null) return;
    ref.read(userStatusRepositoryProvider).seed(
      widget.userId!,
      isLive: widget.isLive,
      hasStory: widget.hasStory,
      activeStreamId: widget.activeStreamId,
    );
  }

  // ── Halka boyut hesapları ───────────────────────────────────────────────────

  double _ringWidth() => (widget.size * 0.048).clamp(2.0, 3.0);
  double _ringGap() => 2.0;
  double _avatarDiameter(bool isLive, bool hasStory) {
    final hasRing = isLive || hasStory;
    return hasRing ? widget.size - 2 * (_ringWidth() + _ringGap()) : widget.size;
  }

  bool _showLivePill(bool isLive) => isLive && widget.size >= 48;
  double get _badgeIconSize => (widget.size * 0.19).clamp(6.0, 11.0);
  double get _badgePadding => (widget.size * 0.06).clamp(2.0, 4.0);
  double get _badgeBorderWidth => widget.size >= 48 ? 1.5 : 1.0;

  void _startGlow() {
    _glowCtrl ??= AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 2200),
    )..repeat(reverse: true);
    _glow = CurvedAnimation(parent: _glowCtrl!, curve: Curves.easeInOut);
  }

  void _stopGlow() {
    _glowCtrl?.stop();
    _glowCtrl?.dispose();
    _glowCtrl = null;
    _glow = null;
  }

  @override
  void dispose() {
    _glowCtrl?.dispose();
    super.dispose();
  }

  // ── Build ──────────────────────────────────────────────────────────────────

  @override
  Widget build(BuildContext context) {
    final bool isLive;
    final bool hasStory;

    if (widget.userId != null) {
      // Durum değişince glow animasyonunu yönet (build() side-effect yerine)
      ref.listen<AsyncValue<UserStatus>>(
        userStatusProvider(widget.userId!),
        (_, next) {
          final live = next.valueOrNull?.isLive ?? widget.isLive;
          if (live && _glowCtrl == null) _startGlow();
          if (!live && _glowCtrl != null) _stopGlow();
        },
      );
      final status = ref.watch(userStatusProvider(widget.userId!)).valueOrNull;
      isLive = status?.isLive ?? widget.isLive;
      hasStory = status?.hasStory ?? widget.hasStory;
    } else {
      isLive = widget.isLive;
      hasStory = widget.hasStory;
    }

    final avatarCore = _buildAvatarCore(context, isLive, hasStory);
    final ringContent = _wrapWithRing(context, avatarCore, isLive, hasStory);

    Widget result = Stack(
      clipBehavior: Clip.none,
      alignment: Alignment.topCenter,
      children: [
        ringContent,
        if (_showLivePill(isLive))
          Positioned(
            bottom: 0,
            child: _LivePill(avatarSize: widget.size),
          ),
        Positioned(
          // topCenter hizalamada ring y=0'dan başlar; badge ring alt kenarına hizalanır.
          // showLivePill → stack height = size+size*0.26, ring bottom = size → bottom = size*0.26
          // showLivePill=false → stack height = size, ring bottom = size → bottom = 0
          bottom: _showLivePill(isLive) ? widget.size * 0.26 : 0,
          right: 0,
          child: TierCrownBadge(
            userType: widget.userType,
            iconSize: _badgeIconSize,
            padding: _badgePadding,
            borderWidth: _badgeBorderWidth,
          ),
        ),
      ],
    );

    if (widget.onTap != null) {
      result = GestureDetector(onTap: widget.onTap, child: result);
    }

    return SizedBox(
      width: widget.size,
      // 0.26 extra: pill (~size*0.26 yüksek) tam olarak SizedBox içinde kalır,
      // username spacer pill'in dışına başlar → üstbinme yok.
      height: widget.size + (_showLivePill(isLive) ? widget.size * 0.26 : 0),
      child: result,
    );
  }

  Widget _buildAvatarCore(BuildContext context, bool isLive, bool hasStory) {
    final diameter = _avatarDiameter(isLive, hasStory);
    final radius = diameter / 2;
    final url = widget.imageUrl;
    final initial = widget.username.isNotEmpty ? widget.username[0].toUpperCase() : '?';

    return CircleAvatar(
      radius: radius,
      backgroundColor: AppColors.primaryBg(context),
      backgroundImage: url != null && url.isNotEmpty
          ? CachedNetworkImageProvider(
              url,
              cacheKey: TeqlifCacheManager.avatarCacheKey(widget.username, url),
              cacheManager: TeqlifCacheManager(),
            )
          : null,
      child: url == null || url.isEmpty
          ? Text(
              initial,
              style: TextStyle(
                color: kPrimary,
                fontWeight: FontWeight.w700,
                fontSize: diameter * 0.38,
              ),
            )
          : null,
    );
  }

  Widget _wrapWithRing(BuildContext context, Widget child, bool isLive, bool hasStory) {
    if (!isLive && !hasStory) return child;

    final ringW = _ringWidth();
    final ringGap = _ringGap();

    final innerContainer = Container(
      padding: EdgeInsets.all(ringGap),
      decoration: BoxDecoration(
        shape: BoxShape.circle,
        color: AppColors.surface(context),
      ),
      child: child,
    );

    final ringDecoration = BoxDecoration(
      shape: BoxShape.circle,
      gradient: isLive
          ? const LinearGradient(
              colors: [Color(0xFFEF4444), Color(0xFFF97316)],
              begin: Alignment.topLeft,
              end: Alignment.bottomRight,
            )
          : const LinearGradient(
              colors: [kPrimary, kPrimaryLight, Color(0xFF7C3AED)],
              begin: Alignment.topLeft,
              end: Alignment.bottomRight,
            ),
    );

    final ringContainer = Container(
      width: widget.size,
      height: widget.size,
      padding: EdgeInsets.all(ringW),
      decoration: ringDecoration,
      child: innerContainer,
    );

    if (isLive && _glow != null) {
      return AnimatedBuilder(
        animation: _glow!,
        builder: (_, child) => Container(
          width: widget.size,
          height: widget.size,
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            boxShadow: [
              BoxShadow(
                color: const Color(0xFFEF4444)
                    .withValues(alpha: 0.15 + 0.35 * _glow!.value),
                blurRadius: 6 + 12 * _glow!.value,
                spreadRadius: 0 + 2 * _glow!.value,
              ),
            ],
          ),
          child: child,
        ),
        child: ringContainer,
      );
    }

    return ringContainer;
  }
}

// ── CANLI pill ─────────────────────────────────────────────────────────────────

class _LivePill extends StatelessWidget {
  final double avatarSize;
  const _LivePill({required this.avatarSize});

  @override
  Widget build(BuildContext context) {
    final fontSize = (avatarSize * 0.13).clamp(8.0, 11.0);
    final hPad = (avatarSize * 0.1).clamp(5.0, 9.0);
    final vPad = (avatarSize * 0.04).clamp(2.0, 3.5);

    return Container(
      padding: EdgeInsets.symmetric(horizontal: hPad, vertical: vPad),
      decoration: BoxDecoration(
        gradient: const LinearGradient(
          colors: [Color(0xFFEF4444), Color(0xFFDC2626)],
        ),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: Colors.white, width: 1.5),
        boxShadow: [
          BoxShadow(
            color: const Color(0xFFEF4444).withValues(alpha: 0.5),
            blurRadius: 6,
          ),
        ],
      ),
      child: Text(
        'CANLI',
        style: TextStyle(
          color: Colors.white,
          fontSize: fontSize,
          fontWeight: FontWeight.w800,
          letterSpacing: 0.5,
        ),
      ),
    );
  }
}
