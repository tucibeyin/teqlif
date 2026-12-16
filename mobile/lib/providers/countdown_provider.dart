import 'dart:async';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Geri sayım durumu — immutable value object.
class CountdownState {
  final int remaining; // -1 = idle; 10..0 = sayım devam ediyor

  const CountdownState(this.remaining);
  const CountdownState.idle() : remaining = -1;

  bool get isIdle => remaining < 0;
  bool get isRunning => remaining >= 0;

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
  static const int _totalSeconds = 10;

  Timer? _timer;

  CountdownNotifier() : super(const CountdownState.idle());

  /// Lokal sayacı sıfırdan başlatır.
  void start() {
    _timer?.cancel();
    state = const CountdownState(_totalSeconds);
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
