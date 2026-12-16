import 'dart:ui' as ui;
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../providers/countdown_provider.dart';
import '../../services/localization_service.dart';
import '../../ui_library/foundation/teq_colors.dart';

/// Yayıncı ekranında "İŞLEMLER" panelinin altına eklenen geri sayım butonu.
///
/// [isExpanded] → panel açıkken tam pill görünümü, kapalıyken sadece ikon.
/// [onSendStart] / [onSendCancel] → WS olayını ChatPanel üzerinden tetikler;
/// lokal timer [countdownProvider] tarafından yönetilir.
class CountdownButton extends ConsumerStatefulWidget {
  final int streamId;
  final bool isExpanded;
  final VoidCallback onSendStart;
  final VoidCallback onSendCancel;

  const CountdownButton({
    super.key,
    required this.streamId,
    required this.isExpanded,
    required this.onSendStart,
    required this.onSendCancel,
  });

  @override
  ConsumerState<CountdownButton> createState() => _CountdownButtonState();
}

class _CountdownButtonState extends ConsumerState<CountdownButton>
    with SingleTickerProviderStateMixin {
  late final AnimationController _heartCtrl;
  late final Animation<double> _heartAnim;

  @override
  void initState() {
    super.initState();
    _heartCtrl = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 320),
    );
    _heartAnim = TweenSequence([
      TweenSequenceItem(
        tween: Tween(begin: 1.0, end: 1.22)
            .chain(CurveTween(curve: Curves.easeOut)),
        weight: 50,
      ),
      TweenSequenceItem(
        tween: Tween(begin: 1.22, end: 1.0)
            .chain(CurveTween(curve: Curves.easeIn)),
        weight: 50,
      ),
    ]).animate(_heartCtrl);
  }

  @override
  void dispose() {
    _heartCtrl.dispose();
    super.dispose();
  }

  void _onTap(CountdownState state) {
    if (state.isIdle) {
      ref.read(countdownProvider(widget.streamId).notifier).start();
      widget.onSendStart();
      return;
    }
    _showCancelDialog();
  }

  Future<void> _showCancelDialog() async {
    final loc = ref.read(localizationProvider);
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: const Color(0xFF1E293B),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
        title: Text(
          loc.tOr('countdownCancelTitle', 'Geri Sayımı İptal Et?'),
          style: const TextStyle(color: Colors.white, fontSize: 16),
        ),
        content: Text(
          loc.tOr('countdownCancelBody', 'Geri sayım durdurulacak ve sıfırlanacak.'),
          style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 13),
        ),
        actionsPadding:
            const EdgeInsetsDirectional.fromSTEB(16, 0, 16, 16),
        actions: [
          Row(
            children: [
              Expanded(
                child: TextButton(
                  onPressed: () => Navigator.pop(ctx, false),
                  child: Text(
                    loc.tOr('countdownResume', 'Devam Et'),
                    style: const TextStyle(color: Color(0xFF94A3B8)),
                  ),
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: ElevatedButton(
                  style: ElevatedButton.styleFrom(
                    backgroundColor: TeqColors.error,
                    shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(10)),
                  ),
                  onPressed: () => Navigator.pop(ctx, true),
                  child: Text(
                    loc.tOr('countdownCancelConfirm', 'İptal Et'),
                    style: const TextStyle(color: Colors.white),
                  ),
                ),
              ),
            ],
          ),
        ],
      ),
    );
    // Sayaç dialog açıkken bitmiş olabilir; sadece hâlâ çalışıyorsa iptal et.
    if (confirmed == true &&
        mounted &&
        ref.read(countdownProvider(widget.streamId)).isRunning) {
      ref.read(countdownProvider(widget.streamId).notifier).cancel();
      widget.onSendCancel();
    }
  }

  @override
  Widget build(BuildContext context) {
    // Yan etkileri build() dışında, Riverpod'un öngördüğü şekilde yönet.
    ref.listen<CountdownState>(countdownProvider(widget.streamId), (prev, next) {
      if (next.isRunning && prev?.remaining != next.remaining) {
        _heartCtrl.forward(from: 0);
      }
    });

    final state = ref.watch(countdownProvider(widget.streamId));
    final isRunning = state.isRunning;
    final color = isRunning ? TeqColors.warning : TeqColors.success;

    return GestureDetector(
      onTap: () => _onTap(state),
      child: AnimatedBuilder(
        animation: _heartAnim,
        builder: (_, child) => Transform.scale(
          scale: isRunning ? _heartAnim.value : 1.0,
          child: child,
        ),
        child: widget.isExpanded
            ? _ExpandedBtn(state: state, color: color)
            : _CollapsedBtn(state: state, color: color),
      ),
    );
  }
}

// ── Expanded (panel açık): full pill ─────────────────────────────────────────

class _ExpandedBtn extends StatelessWidget {
  final CountdownState state;
  final Color color;

  const _ExpandedBtn({required this.state, required this.color});

  @override
  Widget build(BuildContext context) {
    return ClipRRect(
      borderRadius: const BorderRadius.only(
        bottomLeft: Radius.circular(12),
        bottomRight: Radius.circular(12),
      ),
      child: BackdropFilter(
        filter: ui.ImageFilter.blur(sigmaX: 12, sigmaY: 12),
        child: AnimatedContainer(
          duration: const Duration(milliseconds: 200),
          padding:
              const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
          decoration: BoxDecoration(
            color: color.withValues(alpha: 0.18),
            borderRadius: const BorderRadius.only(
              bottomLeft: Radius.circular(12),
              bottomRight: Radius.circular(12),
            ),
            border: Border(
              left: BorderSide(color: color.withValues(alpha: 0.35)),
              right: BorderSide(color: color.withValues(alpha: 0.35)),
              bottom: BorderSide(color: color.withValues(alpha: 0.35)),
            ),
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(Icons.timer_rounded, color: color, size: 14),
              const SizedBox(width: 6),
              state.isRunning
                  ? _CountdownNumber(remaining: state.remaining, color: color)
                  : Consumer(
                      builder: (ctx, ref, _) => Text(
                        ref.watch(localizationProvider).tOr('countdownStartBtn', 'Geri Sayım Başlat'),
                        style: TextStyle(
                          color: color,
                          fontSize: 11,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ),
            ],
          ),
        ),
      ),
    );
  }
}

// ── Collapsed (panel kapalı): dar ikon/rakam ──────────────────────────────────

class _CollapsedBtn extends StatelessWidget {
  final CountdownState state;
  final Color color;

  const _CollapsedBtn({required this.state, required this.color});

  @override
  Widget build(BuildContext context) {
    return ClipRRect(
      borderRadius: const BorderRadiusDirectional.horizontal(
        start: Radius.circular(12),
      ),
      child: BackdropFilter(
        filter: ui.ImageFilter.blur(sigmaX: 12, sigmaY: 12),
        child: AnimatedContainer(
          duration: const Duration(milliseconds: 200),
          width: 38,
          padding: const EdgeInsets.symmetric(vertical: 10),
          decoration: BoxDecoration(
            color: color.withValues(alpha: 0.18),
            borderRadius: const BorderRadiusDirectional.horizontal(
              start: Radius.circular(12),
            ),
            // RTL'de "start" sol (LTR) veya sağ (RTL) kenardır.
            border: BorderDirectional(
              start: BorderSide(color: color.withValues(alpha: 0.35)),
              top: BorderSide(color: color.withValues(alpha: 0.35)),
              bottom: BorderSide(color: color.withValues(alpha: 0.35)),
            ),
          ),
          child: Center(
            child: state.isRunning
                ? _CountdownNumber(remaining: state.remaining, color: color, fontSize: 15)
                : Icon(Icons.timer_rounded, color: color, size: 18),
          ),
        ),
      ),
    );
  }
}

// ── Sayı değişimi animasyonu ──────────────────────────────────────────────────

class _CountdownNumber extends StatelessWidget {
  final int remaining;
  final Color color;
  final double fontSize;

  const _CountdownNumber({
    required this.remaining,
    required this.color,
    this.fontSize = 13,
  });

  @override
  Widget build(BuildContext context) {
    return AnimatedSwitcher(
      duration: const Duration(milliseconds: 180),
      transitionBuilder: (child, anim) => FadeTransition(
        opacity: anim,
        child: child,
      ),
      child: Text(
        '$remaining',
        key: ValueKey(remaining),
        style: TextStyle(
          color: color,
          fontSize: fontSize,
          fontWeight: FontWeight.w900,
        ),
      ),
    );
  }
}
