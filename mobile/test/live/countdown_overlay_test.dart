import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:teqlif/providers/countdown_provider.dart';
import 'package:teqlif/widgets/live/countdown_overlay.dart';

Widget _wrap(Widget child) => ProviderScope(
      child: MaterialApp(home: Scaffold(body: child)),
    );

/// CountdownOverlay içindeki IgnorePointer widget'larını bulur.
Finder _overlayIgnorePointer() => find.descendant(
      of: find.byType(CountdownOverlay),
      matching: find.byType(IgnorePointer),
    );

void main() {
  group('CountdownOverlay', () {
    testWidgets('idle iken CountdownOverlay altında IgnorePointer yok', (tester) async {
      await tester.pumpWidget(_wrap(const CountdownOverlay(streamId: 42)));
      await tester.pump();
      expect(_overlayIgnorePointer(), findsNothing);
    });

    testWidgets('çalışırken CountdownOverlay altındaki IgnorePointer ignoring=true', (tester) async {
      await tester.pumpWidget(
        ProviderScope(
          child: MaterialApp(
            home: Scaffold(
              body: Consumer(builder: (ctx, ref, _) {
                return Column(children: [
                  ElevatedButton(
                    onPressed: () =>
                        ref.read(countdownProvider(42).notifier).start(),
                    child: const Text('start'),
                  ),
                  const Expanded(child: CountdownOverlay(streamId: 42)),
                ]);
              }),
            ),
          ),
        ),
      );

      await tester.tap(find.text('start'));
      await tester.pump();

      final ip = tester.firstWidget<IgnorePointer>(_overlayIgnorePointer());
      expect(ip.ignoring, isTrue,
          reason: 'Overlay dokunmaları HİÇBİR ZAMAN engellememelidir');
    });

    testWidgets('cancel() sonrası AnimatedOpacity opacity=0', (tester) async {
      await tester.pumpWidget(
        ProviderScope(
          child: MaterialApp(
            home: Scaffold(
              body: Consumer(builder: (ctx, ref, _) {
                return Column(children: [
                  ElevatedButton(
                    onPressed: () =>
                        ref.read(countdownProvider(42).notifier).start(),
                    child: const Text('start'),
                  ),
                  ElevatedButton(
                    onPressed: () =>
                        ref.read(countdownProvider(42).notifier).cancel(),
                    child: const Text('cancel'),
                  ),
                  const Expanded(child: CountdownOverlay(streamId: 42)),
                ]);
              }),
            ),
          ),
        ),
      );

      await tester.tap(find.text('start'));
      await tester.pump();
      await tester.tap(find.text('cancel'));
      await tester.pump();

      final ao = tester.firstWidget<AnimatedOpacity>(
        find.descendant(
          of: find.byType(CountdownOverlay),
          matching: find.byType(AnimatedOpacity),
        ),
      );
      expect(ao.opacity, 0.0);
    });
  });
}
