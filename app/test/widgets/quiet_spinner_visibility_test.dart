import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/pages/conversations/widgets/quiet_status_marks.dart';

void main() {
  testWidgets('each visible interval gets a full spin window, even after expiry', (tester) async {
    Future<void> show(bool enabled) => tester.pumpWidget(
          MaterialApp(home: TickerMode(enabled: enabled, child: const QuietSpinner())),
        );
    await show(false);
    final state = tester.state(find.byType(QuietSpinner));
    await tester.pump(kQuietSpinnerTimeout * 2);
    expect(debugQuietSpinnerClockSpinners, 0);
    for (final expire in [false, true]) {
      await show(true);
      expect(tester.state(find.byType(QuietSpinner)), same(state));
      await tester.pump(kQuietSpinnerTimeout - kQuietSpinnerFrame);
      expect(debugQuietSpinnerClockSpinners, 1);
      if (expire) {
        await tester.pump(kQuietSpinnerFrame);
        expect(debugQuietSpinnerClockSpinners, 0);
      }
      await show(false);
      await tester.pump(kQuietSpinnerTimeout);
      expect(debugQuietSpinnerClockSpinners, 0);
    }
    await show(true);
    expect(debugQuietSpinnerClockSpinners, 1);
    await tester.pumpWidget(const SizedBox.shrink());
    expect(debugQuietSpinnerClockSpinners, 0);
  });

  testWidgets('foregrounding a hidden tab does not consume its window', (tester) async {
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    await tester.pumpWidget(const TickerMode(enabled: false, child: QuietSpinner()));
    await tester.pump(kQuietSpinnerTimeout);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await tester.pump(kQuietSpinnerTimeout);
    expect(debugQuietSpinnerClockSpinners, 0);
    await tester.pumpWidget(const TickerMode(enabled: true, child: QuietSpinner()));
    expect(debugQuietSpinnerClockSpinners, 1);
    await tester.pumpWidget(const SizedBox.shrink());
  });
}
