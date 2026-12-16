import 'package:flutter_test/flutter_test.dart';
import 'package:teqlif/providers/countdown_provider.dart';

void main() {
  group('CountdownState', () {
    test('idle constructor isIdle=true, isRunning=false', () {
      const s = CountdownState.idle();
      expect(s.isIdle, isTrue);
      expect(s.isRunning, isFalse);
    });

    test('running constructor isRunning=true', () {
      const s = CountdownState(5);
      expect(s.isRunning, isTrue);
      expect(s.isIdle, isFalse);
    });

    test('progress: idle → 0.0', () {
      expect(const CountdownState.idle().progress, 0.0);
    });

    test('progress: tam doluluk (10) → 1.0', () {
      expect(CountdownState(kCountdownTotalSeconds).progress, 1.0);
    });

    test('progress: yarı yol (5) → 0.5', () {
      expect(const CountdownState(5).progress, 0.5);
    });

    test('equality ve hashCode', () {
      expect(const CountdownState(3), equals(const CountdownState(3)));
      expect(const CountdownState(3).hashCode, equals(const CountdownState(3).hashCode));
      expect(const CountdownState(3), isNot(equals(const CountdownState(2))));
    });
  });

  group('CountdownNotifier', () {
    test('başlangıçta idle', () {
      final n = CountdownNotifier();
      expect(n.state.isIdle, isTrue);
      n.dispose();
    });

    test('start() kCountdownTotalSeconds ile başlar', () {
      final n = CountdownNotifier();
      n.start();
      expect(n.state.remaining, kCountdownTotalSeconds);
      expect(n.state.isRunning, isTrue);
      n.dispose();
    });

    test('start() tekrar çağrıldığında sıfırlar', () {
      final n = CountdownNotifier();
      n.start();
      n.dispose(); // timer'ı durdur
      // Yeni notifier — start() iki kez
      final n2 = CountdownNotifier();
      n2.start();
      n2.start(); // sıfırlama
      expect(n2.state.remaining, kCountdownTotalSeconds);
      n2.dispose();
    });

    test('cancel() idle\'a döner', () {
      final n = CountdownNotifier();
      n.start();
      n.cancel();
      expect(n.state.isIdle, isTrue);
      n.dispose();
    });

    test('cancel() idle\'dayken güvenli', () {
      final n = CountdownNotifier();
      n.cancel();
      n.cancel();
      expect(n.state.isIdle, isTrue);
      n.dispose();
    });

    test('startFromEndsAt geçmiş endsAt için başlamaz', () {
      final n = CountdownNotifier();
      final past = DateTime.now().millisecondsSinceEpoch - 5000;
      n.startFromEndsAt(past);
      expect(n.state.isIdle, isTrue);
      n.dispose();
    });

    test('startFromEndsAt geleceği doğru remaining hesaplar', () {
      final n = CountdownNotifier();
      final future = DateTime.now().millisecondsSinceEpoch + 5500; // ~5.5s
      n.startFromEndsAt(future);
      // ceil(5.5) = 6, ama milisaniye hassasiyeti için 5-6 arası kabul edilebilir
      expect(n.state.remaining, inInclusiveRange(5, 6));
      n.dispose();
    });

    test('startFromEndsAt kCountdownTotalSeconds\'ı aşmaz', () {
      final n = CountdownNotifier();
      final farFuture = DateTime.now().millisecondsSinceEpoch + 100000;
      n.startFromEndsAt(farFuture);
      expect(n.state.remaining, kCountdownTotalSeconds);
      n.dispose();
    });
  });
}
