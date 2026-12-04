// Experimental design: the End button's wait (locked at once, spinner after a second, free again
// after a minute) and the live conversation's running clock.

import 'package:fake_async/fake_async.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversations/widgets/live_conversation_end_button.dart';
import 'package:omi/pages/conversations/widgets/live_running_length.dart';

void main() {
  group('EndWait', () {
    test('locks at the tap, shows the spinner only after a second, frees itself after a minute', () {
      fakeAsync((async) {
        var changes = 0;
        var unlocked = 0;
        final wait = EndWait(() => changes++);
        wait.start(onUnlock: () => unlocked++);
        expect((wait.locked, wait.slow), (true, false));
        async.elapse(const Duration(milliseconds: 900));
        expect(wait.slow, isFalse);
        async.elapse(const Duration(milliseconds: 200));
        expect((wait.locked, wait.slow), (true, true));
        async.elapse(const Duration(seconds: 58));
        expect(unlocked, 0);
        async.elapse(const Duration(seconds: 1));
        expect((wait.locked, wait.slow, unlocked), (false, false, 1));
        expect(changes, 3);
      });
    });

    test('a quick answer never shows the spinner, and a closing page keeps its look', () {
      fakeAsync((async) {
        final quick = EndWait(() {})..start();
        async.elapse(const Duration(milliseconds: 400));
        quick.stop();
        async.elapse(const Duration(minutes: 2));
        expect((quick.locked, quick.slow), (false, false));

        var unlocked = 0;
        final closing = EndWait(() {})..start(onUnlock: () => unlocked++);
        async.elapse(const Duration(seconds: 3));
        closing.settle();
        async.elapse(const Duration(minutes: 2));
        expect((closing.locked, closing.slow, unlocked), (true, true, 0));
      });
    });

    testWidgets('the label keeps the pill width under the spinner', (tester) async {
      late StateSetter rebuild;
      final wait = EndWait(() => rebuild(() {}));
      await tester.pumpWidget(MaterialApp(
        home: Center(
          child: StatefulBuilder(builder: (context, setState) {
            rebuild = setState;
            return EndWaitLabel(wait: wait, child: const Text('End'));
          }),
        ),
      ));
      final width = tester.getSize(find.byType(EndWaitLabel)).width;
      expect(find.byKey(const Key('end_wait_spinner')), findsNothing);
      wait.start();
      await tester.pump(const Duration(milliseconds: 500));
      expect(find.byKey(const Key('end_wait_spinner')), findsNothing);
      expect(tester.widget<AnimatedOpacity>(find.byType(AnimatedOpacity)).opacity, 0.55);
      await tester.pump(const Duration(milliseconds: 600));
      expect(find.byKey(const Key('end_wait_spinner')), findsOneWidget);
      expect(tester.widget<AnimatedOpacity>(find.byType(AnimatedOpacity)).opacity, 0);
      expect(tester.getSize(find.byType(EndWaitLabel)).width, width);
      wait.stop();
      await tester.pump();
      expect(find.byKey(const Key('end_wait_spinner')), findsNothing);
    });
  });

  group('LiveRunningLength', () {
    tearDown(() => LiveRunningLength.now = DateTime.now);

    testWidgets('counts from the start to now and moves every second', (tester) async {
      final start = DateTime.utc(2026, 11, 28, 12);
      var now = start.add(const Duration(seconds: 73));
      LiveRunningLength.now = () => now;
      await tester.pumpWidget(MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: LiveRunningLength(startedAt: start, builder: (context, length) => Text('Live $length')),
      ));
      expect(find.text('Live 1m 13s'), findsOneWidget);
      now = now.add(const Duration(seconds: 1));
      await tester.pump(const Duration(seconds: 1));
      expect(find.text('Live 1m 14s'), findsOneWidget);
      // Nothing was stored in between: the label moved all the same.
      now = now.add(const Duration(minutes: 11));
      await tester.pump(const Duration(seconds: 1));
      expect(find.text('Live 12m 14s'), findsOneWidget);
    });

    testWidgets('no start, or a start still ahead: no number', (tester) async {
      final now = DateTime.utc(2026, 11, 28, 12);
      LiveRunningLength.now = () => now;
      for (final start in [null, now.add(const Duration(seconds: 5))]) {
        await tester.pumpWidget(MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: LiveRunningLength(startedAt: start, builder: (context, length) => Text('Live[$length]')),
        ));
        expect(find.text('Live[]'), findsOneWidget);
      }
    });
  });
}
