import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/pages/conversations/widgets/quiet_status_marks.dart';

void main() {
  testWidgets('spinner attaches only while visible and keeps spinning across long intervals', (tester) async {
    Future<void> show(bool enabled) => tester.pumpWidget(
          MaterialApp(home: TickerMode(enabled: enabled, child: const QuietSpinner())),
        );
    await show(false);
    final state = tester.state(find.byType(QuietSpinner));
    await tester.pump(const Duration(seconds: 60));
    expect(debugQuietSpinnerClockSpinners, 0);

    for (var i = 0; i < 2; i++) {
      await show(true);
      expect(tester.state(find.byType(QuietSpinner)), same(state));
      await tester.pump(const Duration(seconds: 60));
      expect(debugQuietSpinnerClockSpinners, 1);
      await show(false);
      await tester.pump(const Duration(seconds: 60));
      expect(debugQuietSpinnerClockSpinners, 0);
    }

    await show(true);
    expect(debugQuietSpinnerClockSpinners, 1);
    await tester.pumpWidget(const SizedBox.shrink());
    expect(debugQuietSpinnerClockSpinners, 0);
  });

  testWidgets('foregrounding a hidden tab keeps the spinner clock stopped until shown', (tester) async {
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    await tester.pumpWidget(const TickerMode(enabled: false, child: QuietSpinner()));
    await tester.pump(const Duration(seconds: 60));
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await tester.pump(const Duration(seconds: 60));
    expect(debugQuietSpinnerClockSpinners, 0);
    await tester.pumpWidget(const TickerMode(enabled: true, child: QuietSpinner()));
    expect(debugQuietSpinnerClockSpinners, 1);
    await tester.pumpWidget(const SizedBox.shrink());
    expect(debugQuietSpinnerClockSpinners, 0);
  });
}
