// Home's locked row for a reader who already pays: the same confirmation as Activity, or that the
// month's limit is used up. Everyone else keeps the plans. Frames: --dart-define=OMI_RENDER_OUTPUT=<dir>.
import 'dart:async';

import 'package:flutter/cupertino.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/conversations/home/home_locked_row.dart';
import 'package:omi/pages/settings/widgets/plans_sheet.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/render_shells.dart';

class _Usage extends UsageProvider {
  _Usage({super.processBacklogRequest, UserSubscriptionResponse? next}) : super(subscriptionRequest: () async => next);

  @override
  Future<void> loadAvailablePlans() async {}
}

UserSubscriptionResponse _subscription(
  String state, {
  PlanType plan = PlanType.plus,
  bool budgetExhausted = false,
  double? remainingUnits = 40,
  double percent = 5,
  bool sellsPlans = true,
  int count = 2,
  double hours = 0.25,
}) {
  final now = DateTime.now();
  final started = DateTime(now.year, now.month, now.day, 0, 5).millisecondsSinceEpoch ~/ 1000;
  return UserSubscriptionResponse(
    subscription: Subscription(plan: plan, status: SubscriptionStatus.active),
    showSubscriptionUi: sellsPlans,
    transcriptionSecondsUsed: 0,
    transcriptionSecondsLimit: 3600,
    wordsTranscribedUsed: 0,
    insightsGainedUsed: 0,
    heldAudio: HeldAudioSummary(state: 'paused', seconds: 900, resetAt: 0, retainLive: false, count: 2, recordings: [
      HeldAudioRecording(id: 'held-1', startedAt: started, seconds: 600),
      HeldAudioRecording(id: 'held-2', startedAt: started + 700, seconds: 300),
    ]),
    processingBacklog: ProcessingBacklog(
      state: state,
      budgetExhausted: budgetExhausted,
      heldAudioCount: count,
      heldAudioSeconds: 900,
      estimatedHours: hours,
      estimatedPercent: percent,
      remainingUnits: remainingUnits,
    ),
  );
}

final _row = find.byType(HomeLockedRowView);
final _dialog = find.byWidgetPredicate((w) => w is AlertDialog || w is CupertinoAlertDialog);
Finder _button(String label) => find.descendant(
    of: _dialog,
    matching: find.ancestor(of: find.text(label), matching: find.byWidgetPredicate((w) => w is CupertinoDialogAction)));

Future<void> _pump(
  WidgetTester tester,
  UsageProvider usage, {
  Brightness brightness = Brightness.light,
  double textScale = 1,
}) async {
  tester.platformDispatcher.textScaleFactorTestValue = textScale;
  addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
  addTearDown(usage.dispose);
  await pumpHomeShell(tester, brightness: brightness, viewport: const Size(320, 568), providers: [
    ChangeNotifierProvider<UsageProvider>.value(value: usage),
  ]);
}

Future<void> _tap(WidgetTester tester, Finder finder) async {
  await tester.ensureVisible(finder);
  await settleRenderFrames(tester);
  await tester.tap(finder);
  await settleRenderFrames(tester, frames: 10);
}

/// The account clears and the page goes: no refresh timer outlives the test.
Future<void> _close(WidgetTester tester, UsageProvider usage) async {
  usage.clearUserData();
  await tester.pumpWidget(const SizedBox());
  await tester.pump(const Duration(seconds: 5));
}

void main() {
  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'fixture-user'});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });

  for (final sellsPlans in [true, false]) {
    testWidgets('a paying reader confirms processing from Home (sellsPlans=$sellsPlans)', (tester) async {
      final answer = Completer<ProcessingBacklog?>();
      var requests = 0;
      final usage = _Usage(processBacklogRequest: ({required idempotencyKey}) {
        requests++;
        return answer.future;
      })
        ..debugSetSubscription(_subscription('waiting_choice', sellsPlans: sellsPlans));
      await _pump(tester, usage);
      expect(find.descendant(of: _row, matching: find.text('Tap to process')), findsOneWidget);
      expect(find.text('Unlock'), findsNothing);

      await _tap(tester, _row);
      expect(find.text('Process 2 recordings?'), findsOneWidget);
      expect(find.text("About 15 minutes, 5% of this month's time."), findsOneWidget);
      expect(find.byType(PlansSheet), findsNothing);
      await _tap(tester, _button('Not now'));
      expect(requests, 0, reason: 'nothing starts without the confirmation');

      await _tap(tester, _row);
      await _tap(tester, _button('Process'));
      expect(requests, 1);
      await _tap(tester, _row);
      expect(_dialog, findsNothing, reason: 'a running request cannot be confirmed twice');
      answer.complete(const ProcessingBacklog(state: 'processing'));
      await settleRenderFrames(tester);
      expect(_row, findsNothing, reason: 'recordings being processed are not locked');
      expect(find.text('Processing your waiting recordings…'), findsOneWidget);
      await _close(tester, usage);
    });
  }

  for (final (count, hours, percent, title, message) in [
    (1, 0.01, 0.0, 'Process 1 recording?', 'Less than a minute'),
    (1, 1 / 60, 1.0, 'Process 1 recording?', "About 1 minute, 1% of this month's time."),
    (2, 0.999, 5.0, 'Process 2 recordings?', "About 1 hour, 5% of this month's time."),
    (2, 1.46, 0.0, 'Process 2 recordings?', 'About 1.5 hours'),
    (3, 2.04, 12.0, 'Process 3 recordings?', "About 2 hours, 12% of this month's time."),
  ]) {
    testWidgets('$hours hours read as "$message"', (tester) async {
      final usage = _Usage()
        ..debugSetSubscription(_subscription('waiting_choice', count: count, hours: hours, percent: percent));
      await _pump(tester, usage);
      await _tap(tester, _row);
      expect(find.descendant(of: _dialog, matching: find.text(title)), findsOneWidget);
      expect(find.descendant(of: _dialog, matching: find.text(message)), findsOneWidget);
      await _tap(tester, _button('Not now'));
      await _close(tester, usage);
    });
  }

  for (final (name, subscription) in [
    ('the server says so', _subscription('capped', budgetExhausted: true, remainingUnits: 0)),
    ('nothing is left to spend', _subscription('waiting_choice', remainingUnits: 0)),
  ]) {
    testWidgets('a paying reader is told the limit is used up when $name', (tester) async {
      var requests = 0;
      final usage = _Usage(processBacklogRequest: ({required idempotencyKey}) async {
        requests++;
        return null;
      })
        ..debugSetSubscription(subscription);
      await _pump(tester, usage);
      expect(find.descendant(of: _row, matching: find.text('Monthly limit reached')), findsOneWidget);
      await _tap(tester, _row);
      expect(find.descendant(of: _dialog, matching: find.text('Monthly limit reached')), findsOneWidget);
      expect(_button('See plans'), findsOneWidget);
      await _tap(tester, _button('Not now'));
      expect(find.byType(PlansSheet), findsNothing);
      expect(requests, 0);
      await _close(tester, usage);
    });
  }

  testWidgets('a limit reached since the last read is said, not a failure', (tester) async {
    final capped = _subscription('capped', budgetExhausted: true, remainingUnits: 0);
    final usage = _Usage(
      next: capped,
      processBacklogRequest: ({required idempotencyKey}) async => capped.processingBacklog,
    )..debugSetSubscription(_subscription('waiting_choice'));
    await _pump(tester, usage);
    await _tap(tester, _row);
    await _tap(tester, _button('Process'));
    expect(find.descendant(of: _dialog, matching: find.text('Monthly limit reached')), findsOneWidget);
    expect(find.text('Something went wrong'), findsNothing);
    await _tap(tester, _button('Not now'));
    await _close(tester, usage);
  });

  testWidgets('a paying reader at the limit sees no plans in a build that sells none', (tester) async {
    final usage = _Usage()..debugSetSubscription(_subscription('capped', budgetExhausted: true, sellsPlans: false));
    await _pump(tester, usage);
    await _tap(tester, _row);
    expect(_dialog, findsOneWidget);
    expect(find.text('See plans'), findsNothing);
    await _tap(tester, _button('OK'));
    await _close(tester, usage);
  });

  for (final (name, subscription) in [
    ('a free reader', _subscription('capped', plan: PlanType.basic, budgetExhausted: true)),
    ('a paying reader held for another reason', _subscription('capped')),
  ]) {
    testWidgets('$name keeps Unlock and the plans', (tester) async {
      final usage = _Usage()..debugSetSubscription(subscription);
      await _pump(tester, usage);
      expect(find.descendant(of: _row, matching: find.text('Kept safe · unlock to read')), findsOneWidget);
      await _tap(tester, find.text('Unlock'));
      expect(_dialog, findsNothing);
      expect(find.byType(PlansSheet), findsOneWidget);
      globalNavigatorKey.currentState!.popUntil((route) => route.isFirst);
      await _close(tester, usage);
    });
  }

  // Every case as Home shows it on a small phone; written only when OMI_RENDER_OUTPUT is set.
  for (final (look, brightness, scale) in [
    ('light', Brightness.light, 1.0),
    ('dark', Brightness.dark, 1.0),
    ('large_text', Brightness.light, 2.0),
  ]) {
    for (final (name, subscription) in [
      ('can_process', _subscription('waiting_choice')),
      ('limit_used_up', _subscription('capped', budgetExhausted: true, remainingUnits: 0)),
      ('free_account', _subscription('capped', plan: PlanType.basic, budgetExhausted: true)),
      ('already_processing', _subscription('processing')),
    ]) {
      testWidgets('$name renders on a small phone in $look', (tester) async {
        final usage = _Usage()..debugSetSubscription(subscription);
        await _pump(tester, usage, brightness: brightness, textScale: scale);
        if (scale > 1 && _row.evaluate().isNotEmpty) {
          // Large text puts the row under the Ask bar until the list is scrolled.
          await tester.drag(find.byType(Scrollable).last, const Offset(0, -240));
          await settleRenderFrames(tester);
        }
        await captureRenderFrame(tester, '${name}_${look}_home', pixelRatio: 2);
        if (_row.evaluate().isNotEmpty) {
          await _tap(tester, name == 'free_account' ? find.text('Unlock') : _row);
          await captureRenderFrame(tester, '${name}_${look}_tapped', pixelRatio: 2);
          globalNavigatorKey.currentState!.popUntil((route) => route.isFirst);
        }
        await _close(tester, usage);
      });
    }
  }
}
