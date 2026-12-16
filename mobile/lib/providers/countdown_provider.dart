import 'dart:async';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Geri sayım toplam süresi (saniye). Overlay ve provider paylaşır.
const int kCountdownTotalSeconds = 10;

/// Geri sayım durumu — immutable value object.
class CountdownState {
  final int remaining; // -1 = idle; 10..0 = sayım devam ediyor

  const CountdownState(this.remaining);
  const CountdownState.idle() : remaining = -1;

  bool get isIdle => remaining < 0;
  bool get isRunning => remaining >= 0;

  /// 1.0 (tam) → 0.0 (bitti). Overlay progress bar için.
  double get progress =>
      isIdle ? 0.0 : remaining / kCountdownTotalSeconds;

  @override
  bool operator ==(Object other) =>
      other is CountdownState && other.remaining == remaining;

  @override
  int get hashCode => remaining.hashCode;
}

/// Bir [streamId] için lokal geri sayım timer'ını yönetir.
///
/// WS gönderimi bu notifier'ın sorumluluğu değildir; UI katmanı
/// [start] / [cancel] çağrılarının yanında WS olayını ChatPanel üzerinden tetikler.
class CountdownNotifier extends StateNotifier<CountdownState> {
  Timer? _timer;

  CountdownNotifier() : super(const CountdownState.idle());

  /// Lokal sayacı sıfırdan başlatır.
  void start() {
    _timer?.cancel();
    state = const CountdownState(kCountdownTotalSeconds);
    _timer = Timer.periodic(const Duration(seconds: 1), (_) => _tick());
  }

  /// Sunucunun verdiği [endsAtMs] (UTC ms) değerinden kalan süreyi hesaplayarak
  /// başlatır. Geç bağlanan veya yeniden bağlanan izleyiciler için kullanılır.
  void startFromEndsAt(int endsAtMs) {
    _timer?.cancel();
    final nowMs = DateTime.now().millisecondsSinceEpoch;
    final remaining = ((endsAtMs - nowMs) / 1000).ceil()
        .clamp(0, kCountdownTotalSeconds);
    if (remaining <= 0) {
      state = const CountdownState.idle(); // Önceden running olsa da sıfırla
      return;
    }
    state = CountdownState(remaining);
    _timer = Timer.periodic(const Duration(seconds: 1), (_) => _tick());
  }

  /// Sayacı iptal eder ve idle'a döndürür.
  void cancel() {
    _timer?.cancel();
    _timer = null;
    state = const CountdownState.idle();
  }

  void _tick() {
    final next = state.remaining - 1;
    if (next < 0) {
      _timer?.cancel();
      _timer = null;
      state = const CountdownState.idle();
      return;
    }
    state = CountdownState(next);
    // "0" kısa süre görünür, ardından periodik timer yerine tek seferlik
    // gecikme ile idle'a geçilir; toplam süre tam 10 saniye olur.
    if (next == 0) {
      _timer?.cancel();
      _timer = Timer(const Duration(milliseconds: 700), () {
        if (mounted) state = const CountdownState.idle();
      });
    }
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }
}

/// [streamId] bazlı, widget ağacından ayrılınca otomatik dispose edilen provider.
final countdownProvider = StateNotifierProvider.family
    .autoDispose<CountdownNotifier, CountdownState, int>(
  (ref, streamId) => CountdownNotifier(),
);
