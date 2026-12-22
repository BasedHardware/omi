import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/pages/conversations/home/home_locked_row.dart';
import 'package:omi/pages/conversations/home/home_model.dart';
import 'package:omi/pages/held_audio/held_audio_views.dart';
import 'package:omi/pages/home/widgets/plan_choice_row.dart';
import 'package:omi/pages/on_device/free_cap_sheet.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/pages/settings/widgets/plans_sheet.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/widgets/freemium_switch_dialog.dart';

import '../spine/c7_registry_test.dart' show RecordingAdapter;

// Unlock on the Home "recording waiting" row opens what the free-cap sheet's Upgrade opens: the
// router's trial paywall for a reader who can still get a trial, the plans sheet for anyone else.
// Both keep the held_audio source on the paywall events.

Map<String, dynamic> _price(String interval, int amount) => {
      'id': 'price_unlimited_v2_$interval',
      'plan_id': 'unlimited_v2',
      'title': 'Omi Pro',
      'interval': interval,
      'unit_amount': amount,
      'price_string': '\$${amount ~/ 100}/${interval == 'year' ? 'yr' : 'mo'}',
      'is_active': false,
    };

UsageProvider _atCap({required bool trialEligible, TranscriptionAllowanceSnapshot? allowance}) => UsageProvider()
  ..debugSetSubscription(UserSubscriptionResponse(
    trialEligible: trialEligible,
    subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
    transcriptionSecondsUsed: 18000,
    transcriptionSecondsLimit: 18000,
    wordsTranscribedUsed: 0,
    insightsGainedUsed: 0,
    transcriptionAllowance: allowance,
  ))
  ..debugSetAvailablePlans({
    'plans': <dynamic>[_price('month', 2999), _price('year', 26991)]
  });

Future<RecordingAdapter> _tapUnlock(WidgetTester tester, UsageProvider usage, {bool doubleTap = false}) async {
  await tester.binding.setSurfaceSize(const Size(430, 2400));
  addTearDown(() => tester.binding.setSurfaceSize(null));
  addTearDown(usage.dispose);
  final adapter = RecordingAdapter();
  AnalyticsManager.configure(adapter);
  await AnalyticsManager.init();
  final row = HomeLockedRow(
    day: DateTime(2026, 12, 7),
    held: const [HeldAudioRecording(id: 'held-1', startedAt: 1796600000, seconds: 600)],
  );
  await tester.pumpWidget(MultiProvider(
    providers: [
      ChangeNotifierProvider<UsageProvider>.value(value: usage),
      ChangeNotifierProvider<UserProvider>(create: (_) => UserProvider()),
    ],
    child: MaterialApp(
      theme: buildOmiTheme(brightness: Brightness.light),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: const [Locale('en')],
      home: Scaffold(body: HomeLockedRowView(row: row)),
    ),
  ));
  await tester.pump();
  await tester.tap(find.text('Unlock'));
  if (doubleTap) {
    await tester.tap(find.text('Unlock'));
  }
  for (var i = 0; i < 20; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
  return adapter;
}

Future<List<String?>> _sources(RecordingAdapter adapter, String event) async {
  await AnalyticsManager.flushPending(force: true);
  await AnalyticsManager.flushPending(force: true);
  return adapter.events.where((e) => e.$1 == event).map((e) => e.$2['source'] as String?).toList();
}

void main() {
  setUp(() async {
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({'uid': 'fixture-user'});
    PackageInfo.setMockInitialValues(
        appName: 'Omi Test', packageName: 'com.omi.test', version: '1.0.0', buildNumber: '1', buildSignature: '');
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });
  tearDown(AnalyticsManager.resetForTesting);

  testWidgets('a trial-eligible free reader at the cap gets the trial paywall', (tester) async {
    final adapter = await _tapUnlock(tester, _atCap(trialEligible: true));
    expect(find.byType(TrialPaywallPage), findsOneWidget);
    expect(find.byType(PlansSheet), findsNothing);
    expect(await _sources(adapter, 'Paywall Variant Shown'), ['held_audio']);
    expect(await _sources(adapter, 'Paywall Opened'), ['held_audio'], reason: 'counted once, with its entry');
  });

  testWidgets('a reader past their trial gets the plans sheet', (tester) async {
    final adapter = await _tapUnlock(tester, _atCap(trialEligible: false));
    expect(find.byType(TrialPaywallPage), findsNothing);
    expect(find.byType(PlansSheet), findsOneWidget);
    expect(await _sources(adapter, 'Paywall Variant Shown'), ['held_audio']);
    expect(await _sources(adapter, 'Paywall Opened'), ['held_audio'], reason: 'counted once, with its entry');
  });

  testWidgets('when PlanChoice is active, Unlock opens FreeCapSheet first and preserves held_audio on Upgrade',
      (tester) async {
    const capAllowance =
        TranscriptionAllowanceSnapshot(mode: 'on_device', reason: 'plan_allowance_exhausted', remainingSeconds: 0);
    final adapter = await _tapUnlock(tester, _atCap(trialEligible: true, allowance: capAllowance));
    expect(find.byType(FreeCapSheet), findsOneWidget);
    expect(find.byType(TrialPaywallPage), findsNothing);
    expect(find.byType(PlansSheet), findsNothing);
    expect(await _sources(adapter, 'Paywall Opened'), ['held_audio']);

    await tester.tap(find.byKey(const Key('free_cap_upgrade')));
    for (var i = 0; i < 20; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    expect(find.byType(TrialPaywallPage), findsOneWidget);
    expect(await _sources(adapter, 'Paywall Variant Shown'), ['held_audio']);
    expect(await _sources(adapter, 'Paywall Opened'), ['held_audio'], reason: 'sheet handoff counts once');
  });

  testWidgets('when PlanChoice is active via support_credit, Unlock still opens FreeCapSheet', (tester) async {
    const creditAllowance =
        TranscriptionAllowanceSnapshot(mode: 'managed', reason: PlanChoice.creditReason, remainingSeconds: 1800);
    await _tapUnlock(tester, _atCap(trialEligible: true, allowance: creditAllowance));
    expect(find.byType(FreeCapSheet), findsOneWidget);
    expect(find.byType(TrialPaywallPage), findsNothing);
  });

  testWidgets('when PlanChoice was already made, Unlock keeps direct paywall routing', (tester) async {
    await PlanChoice.markMade();
    const capAllowance =
        TranscriptionAllowanceSnapshot(mode: 'on_device', reason: 'plan_allowance_exhausted', remainingSeconds: 0);
    final adapter = await _tapUnlock(tester, _atCap(trialEligible: true, allowance: capAllowance));
    expect(find.byType(FreeCapSheet), findsNothing);
    expect(find.byType(TrialPaywallPage), findsOneWidget);
    expect(await _sources(adapter, 'Paywall Opened'), ['held_audio']);
  });

  testWidgets('double-tapping Unlock opens only one FreeCapSheet', (tester) async {
    const capAllowance =
        TranscriptionAllowanceSnapshot(mode: 'on_device', reason: 'plan_allowance_exhausted', remainingSeconds: 0);
    final adapter = await _tapUnlock(tester, _atCap(trialEligible: true, allowance: capAllowance), doubleTap: true);
    expect(find.byType(FreeCapSheet), findsOneWidget);
    expect(await _sources(adapter, 'Paywall Opened'), ['held_audio']);
  });

  testWidgets('concurrent calls across Unlock, PlanChoiceRow, and openHeldAudioPlansAsync open only one sheet',
      (tester) async {
    await tester.binding.setSurfaceSize(const Size(430, 2400));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    const capAllowance =
        TranscriptionAllowanceSnapshot(mode: 'on_device', reason: 'plan_allowance_exhausted', remainingSeconds: 0);
    final usage = _atCap(trialEligible: true, allowance: capAllowance);
    addTearDown(usage.dispose);
    final adapter = RecordingAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();
    final day1 = HomeLockedRow(
      day: DateTime(2026, 12, 7),
      held: const [HeldAudioRecording(id: 'held-1', startedAt: 1796600000, seconds: 600)],
    );
    late BuildContext homeContext;
    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider<UsageProvider>.value(value: usage),
        ChangeNotifierProvider<UserProvider>(create: (_) => UserProvider()),
      ],
      child: MaterialApp(
        theme: buildOmiTheme(brightness: Brightness.light),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        home: Scaffold(
          body: Builder(
            builder: (context) {
              homeContext = context;
              return Column(
                children: [
                  PlanChoiceRow(choice: PlanChoice.of(usage)!, onAnswered: () {}),
                  HomeLockedRowView(row: day1),
                ],
              );
            },
          ),
        ),
      ),
    ));
    await tester.pump();

    // Fire Unlock, adjacent PlanChoice, and legacy direct paywall in the same turn before awaits resolve.
    unawaited(FreemiumSwitchHandler.openHeldRecordingUpgrade(homeContext, source: 'held_audio'));
    unawaited(PlanChoiceRow.open(homeContext));
    unawaited(openHeldAudioPlansAsync(homeContext));
    for (var i = 0; i < 20; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    expect(find.byType(FreeCapSheet), findsOneWidget);
    expect(find.byType(TrialPaywallPage), findsNothing);
    expect(await _sources(adapter, 'Paywall Opened'), ['held_audio']);
  });
}
