import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/material.dart';

import '../../../config/app_colors.dart';
import '../../../config/theme.dart';
import '../../../services/image_cache_manager.dart';
import '../badges/tier_crown_badge.dart';

/// Teqlif avatar bileşeni — hikaye, canlı yayın ve üyelik rozetini tek widget'ta birleştirir.
///
/// [size] — toplam dış boyut (halka + avatar birlikte).
/// [imageUrl] — çözümlenmiş URL; çağıran `apiClient.imgUrl()` ile çözer.
/// [username] — cache key + baş harf fallback için.
/// [userType] — üyelik rozeti için ([TierCrownBadge]).
/// [hasStory] — hikaye gradient halkası gösterir.
/// [isLive] — kırmızı animasyonlu halka + CANLI pill gösterir (hikayeyi ezer).
/// [activeStreamId] — tap ile yayına yönlendirme için (opsiyonel).
/// [onTap] — tüm durumlar için ortak tap handler.
///
/// Durum önceliği: live > story > bare (sadece bir halka katmanı).
/// CANLI pill: yalnızca isLive && size >= 48.
/// Tier rozeti: sağ alt köşede, standard tier'da görünmez.
class TeqAvatar extends StatefulWidget {
  final double size;
  final String? imageUrl;
  final String username;
  final String userType;
  final bool hasStory;
  final bool isLive;
  final int? activeStreamId;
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
    this.onTap,
  });

  // ── Hesaplanan boyutlar ──────────────────────────────────────────────────────

  double get _ringWidth => (size * 0.048).clamp(2.0, 3.0);
  double get _ringGap => 2.0;
  double get _avatarDiameter {
    final hasRing = isLive || hasStory;
    return hasRing ? size - 2 * (_ringWidth + _ringGap) : size;
  }

  bool get _showLivePill => isLive && size >= 48;

  double get _badgeIconSize => (size * 0.21).clamp(7.0, 13.0);
  double get _badgePadding => (size * 0.07).clamp(2.5, 5.0);
  double get _badgeBorderWidth => size >= 48 ? 2.0 : 1.5;

  @override
  State<TeqAvatar> createState() => _TeqAvatarState();
}

class _TeqAvatarState extends State<TeqAvatar>
    with SingleTickerProviderStateMixin {
  AnimationController? _glowCtrl;
  Animation<double>? _glow;

  @override
  void initState() {
    super.initState();
    if (widget.isLive) _startGlow();
  }

  @override
  void didUpdateWidget(TeqAvatar old) {
    super.didUpdateWidget(old);
    if (widget.isLive && !old.isLive) {
      _startGlow();
    } else if (!widget.isLive && old.isLive) {
      _stopGlow();
    }
  }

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
    final avatarCore = _buildAvatarCore(context);
    final ringContent = _wrapWithRing(context, avatarCore);
    final badgeIconSize = widget._badgeIconSize;
    final badgePadding = widget._badgePadding;
    final badgeBorderWidth = widget._badgeBorderWidth;

    Widget result = Stack(
      clipBehavior: Clip.none,
      alignment: Alignment.center,
      children: [
        // Halka + avatar
        ringContent,

        // CANLI pill — alt orta, halkayı %40 oranında geçer
        if (widget._showLivePill)
          Positioned(
            bottom: -(widget.size * 0.14),
            child: _LivePill(avatarSize: widget.size),
          ),

        // Tier rozeti — sağ alt köşe
        Positioned(
          bottom: 0,
          right: 0,
          child: TierCrownBadge(
            userType: widget.userType,
            iconSize: badgeIconSize,
            padding: badgePadding,
            borderWidth: badgeBorderWidth,
          ),
        ),
      ],
    );

    if (widget.onTap != null) {
      result = GestureDetector(onTap: widget.onTap, child: result);
    }

    return SizedBox(
      width: widget.size,
      height: widget.size + (widget._showLivePill ? widget.size * 0.14 : 0),
      child: result,
    );
  }

  // ── Avatar çekirdeği (fotoğraf veya baş harf) ───────────────────────────────

  Widget _buildAvatarCore(BuildContext context) {
    final diameter = widget._avatarDiameter;
    final radius = diameter / 2;
    final url = widget.imageUrl;
    final initial = widget.username.isNotEmpty
        ? widget.username[0].toUpperCase()
        : '?';

    return CircleAvatar(
      radius: radius,
      backgroundColor: AppColors.primaryBg(context),
      backgroundImage: url != null && url.isNotEmpty
          ? CachedNetworkImageProvider(
              url,
              cacheKey: TeqlifCacheManager.avatarCacheKey(
                  widget.username, url),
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

  // ── Halka sarmalayıcı ───────────────────────────────────────────────────────

  Widget _wrapWithRing(BuildContext context, Widget child) {
    if (!widget.isLive && !widget.hasStory) return child;

    final ringW = widget._ringWidth;
    final ringGap = widget._ringGap;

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
      gradient: widget.isLive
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

    // Canlı yayın için animasyonlu glow efekti
    if (widget.isLive && _glow != null) {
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
