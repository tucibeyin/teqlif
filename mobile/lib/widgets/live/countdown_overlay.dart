import 'dart:ui' as ui;
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../providers/countdown_provider.dart';
import '../../ui_library/foundation/teq_colors.dart';

/// İzleyici ekranında geri sayım başladığında ortaya çıkan FOMO overlay.
///
/// Dokunma olaylarını HİÇBİR ZAMAN engellemez (IgnorePointer(ignoring: true)) —
/// izleyici teklif/sohbet işlemlerine geri sayım süresince de devam edebilir.
/// Sayım biterken rakam rengi beyazdan kırmızıya geçer; heyecan etkisi yaratır.
class CountdownOverlay extends ConsumerStatefulWidget {
  final int streamId;

  const CountdownOverlay({super.key, required this.streamId});

  @override
  ConsumerState<CountdownOverlay> createState() => _CountdownOverlayState();
}

class _CountdownOverlayState extends ConsumerState<CountdownOverlay> {
  // Son geçerli remaining değeri; idle'a geçince AnimatedOpacity fade-out
  // animasyonu tamamlanana kadar içerik görünür kalır.
  int _lastRemaining = 0;

  // fade-out (400ms) bitmeden _OverlayContent ağaçtan çıkarılmaz;
  // çıkarılınca TweenAnimationBuilder gibi ticker'lar da durur.
  bool _keepMounted = false;

  @override
  Widget build(BuildContext context) {
    final state = ref.watch(countdownProvider(widget.streamId));

    if (state.isRunning) {
      _lastRemaining = state.remaining;
      _keepMounted = true;
    }

    if (!_keepMounted) return const SizedBox.shrink();

    return AnimatedOpacity(
      duration: const Duration(milliseconds: 400),
      opacity: state.isRunning ? 1.0 : 0.0,
      // Fade-out animasyonu bitince içeriği ağaçtan çıkar → ticker durur.
      onEnd: () {
        if (state.isIdle && mounted) setState(() => _keepMounted = false);
      },
      child: IgnorePointer(
        // Her zaman geçirgen — izleyici dokunmalar hiçbir zaman engellenmez.
        ignoring: true,
        child: _OverlayContent(
          remaining: _lastRemaining,
          progress: state.isRunning
              ? state.progress
              : (_lastRemaining / kCountdownTotalSeconds),
        ),
      ),
    );
  }
}

class _OverlayContent extends StatelessWidget {
  final int remaining;
  final double progress;

  const _OverlayContent({required this.remaining, required this.progress});

  /// Rakama göre renk: 10-8 beyaz, 7-5 sarı, 4-3 turuncu, 2-0 kırmızı
  Color _numberColor(int n) {
    if (n >= 8) return Colors.white;
    if (n >= 5) return const Color(0xFFFBBF24); // amber-300 (TeqColors'ta yok)
    if (n >= 3) return const Color(0xFFF97316); // orange-500 (TeqColors'ta yok)
    return TeqColors.error;                     // kırmızı
  }

  /// Son 2 rakamda hafif titreşim efekti için ek gölge
  List<Shadow> _shadows(int n) {
    final color = _numberColor(n);
    final intensity = n <= 2 ? 0.9 : (n <= 4 ? 0.5 : 0.25);
    return [
      Shadow(
        color: color.withValues(alpha: intensity),
        blurRadius: n <= 2 ? 40 : 20,
      ),
      const Shadow(color: Colors.black, blurRadius: 8),
    ];
  }

  @override
  Widget build(BuildContext context) {
    return Stack(
      fit: StackFit.expand,
      children: [
        // ── Vinyeting: kenarlar koyulaşır, merkez şeffaf ──────────────────────
        ClipRect(
          child: BackdropFilter(
            filter: ui.ImageFilter.blur(sigmaX: 3, sigmaY: 3),
            child: Container(
              decoration: BoxDecoration(
                gradient: RadialGradient(
                  center: Alignment.center,
                  radius: 0.75,
                  colors: [
                    Colors.transparent,
                    Colors.black.withValues(alpha: 0.55),
                  ],
                  stops: const [0.35, 1.0],
                ),
              ),
            ),
          ),
        ),

        // ── Orta rakam ────────────────────────────────────────────────────────
        Center(
          child: AnimatedSwitcher(
            duration: const Duration(milliseconds: 200),
            transitionBuilder: (child, anim) {
              return ScaleTransition(
                scale: Tween<double>(begin: 0.55, end: 1.0).animate(
                  CurvedAnimation(parent: anim, curve: Curves.easeOutBack),
                ),
                child: FadeTransition(opacity: anim, child: child),
              );
            },
            child: Text(
              key: ValueKey(remaining),
              '$remaining',
              textAlign: TextAlign.center,
              style: TextStyle(
                fontSize: 180,
                fontWeight: FontWeight.w900,
                color: _numberColor(remaining),
                height: 1.0,
                shadows: _shadows(remaining),
                letterSpacing: -8,
              ),
            ),
          ),
        ),

        // ── Alt ince çizgi: geri sayım progress bar ───────────────────────────
        Positioned(
          bottom: 0,
          left: 0,
          right: 0,
          child: TweenAnimationBuilder<double>(
            tween: Tween(begin: 1.0, end: progress),
            duration: const Duration(milliseconds: 900),
            curve: Curves.linear,
            builder: (_, v, _) => LinearProgressIndicator(
              value: v,
              minHeight: 3,
              backgroundColor: Colors.white.withValues(alpha: 0.12),
              valueColor: AlwaysStoppedAnimation(_numberColor(remaining)),
            ),
          ),
        ),
      ],
    );
  }
}
