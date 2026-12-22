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

class _Usage extends UsageProvider {
  int portalCalls = 0;

  @override
  Future<Map<String, String>?> openCustomerPortal() async {
    portalCalls++;
    return null;
  }
}

_Usage _atCap({required bool trialEligible, TranscriptionAllowanceSnapshot? allowance, PaymentIssue? paymentIssue}) =>
    _Usage()
      ..debugSetSubscription(UserSubscriptionResponse(
        trialEligible: trialEligible,
        paymentIssue: paymentIssue,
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
  final unlock = tester.getCenter(find.text('Unlock'));
  await tester.tapAt(unlock);
  if (doubleTap) await tester.tapAt(unlock);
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

  const cap =
      TranscriptionAllowanceSnapshot(mode: 'on_device', reason: 'plan_allowance_exhausted', remainingSeconds: 0);
  const credit =
      TranscriptionAllowanceSnapshot(mode: 'managed', reason: PlanChoice.creditReason, remainingSeconds: 1800);

  for (final allowance in [cap, credit]) {
    testWidgets('Android Unlock opens the trial directly with an active ${allowance.reason} choice', (tester) async {
      final usage = _atCap(trialEligible: true, allowance: allowance);
      final adapter = await _tapUnlock(tester, usage);
      expect(PlanChoice.of(usage), isNotNull, reason: 'the phone choice stays available on Home');
      expect(find.byType(FreeCapSheet), findsNothing);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(await _sources(adapter, 'Paywall Variant Shown'), ['held_audio']);
      expect(await _sources(adapter, 'Paywall Opened'), ['held_audio']);
    });
  }

  testWidgets('Android Unlock after a trial goes directly to plans even with an active choice', (tester) async {
    final adapter = await _tapUnlock(tester, _atCap(trialEligible: false, allowance: cap));
    expect(find.byType(FreeCapSheet), findsNothing);
    expect(find.byType(PlansSheet), findsOneWidget);
    expect(await _sources(adapter, 'Paywall Opened'), ['held_audio']);
  });

  testWidgets('Android Unlock keeps card recovery for a declined first charge', (tester) async {
    const issue = PaymentIssue(status: 'past_due', plan: PlanType.unlimited, kind: PaymentIssue.trialChargeDeclined);
    final usage = _atCap(trialEligible: false, allowance: cap, paymentIssue: issue);
    final adapter = await _tapUnlock(tester, usage);
    expect(find.byType(FreeCapSheet), findsOneWidget);
    await tester.tap(find.byKey(const Key('free_cap_upgrade')));
    await tester.pumpAndSettle();
    expect(usage.portalCalls, 1);
    expect(find.byType(TrialPaywallPage), findsNothing);
    expect(find.byType(PlansSheet), findsNothing);
    expect(await _sources(adapter, 'Paywall Variant Shown'), isEmpty);
  });

  testWidgets('iOS Unlock keeps FreeCapSheet first and preserves held_audio on Upgrade', (tester) async {
    final adapter = await _tapUnlock(tester, _atCap(trialEligible: true, allowance: cap));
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
  }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

  testWidgets('iOS Unlock with support credit still opens FreeCapSheet', (tester) async {
    await _tapUnlock(tester, _atCap(trialEligible: true, allowance: credit));
    expect(find.byType(FreeCapSheet), findsOneWidget);
    expect(find.byType(TrialPaywallPage), findsNothing);
  }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

  testWidgets('when PlanChoice was already made, Unlock keeps direct paywall routing', (tester) async {
    await PlanChoice.markMade();
    final adapter = await _tapUnlock(tester, _atCap(trialEligible: true, allowance: cap));
    expect(find.byType(FreeCapSheet), findsNothing);
    expect(find.byType(TrialPaywallPage), findsOneWidget);
    expect(await _sources(adapter, 'Paywall Opened'), ['held_audio']);
  });

  testWidgets('double-tapping Android Unlock opens only one paywall', (tester) async {
    final adapter = await _tapUnlock(tester, _atCap(trialEligible: true, allowance: cap), doubleTap: true);
    expect(find.byType(TrialPaywallPage), findsOneWidget);
    expect(await _sources(adapter, 'Paywall Variant Shown'), ['held_audio']);
    expect(await _sources(adapter, 'Paywall Opened'), ['held_audio']);
  });

  testWidgets('Android Unlock blocks simultaneous held upgrade and plan choice prompts', (tester) async {
    await tester.binding.setSurfaceSize(const Size(430, 2400));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    final usage = _atCap(trialEligible: true, allowance: cap);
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

    // Neither adjacent entry can stack another screen while Unlock is opening.
    await tester.tap(find.text('Unlock'));
    unawaited(FreemiumSwitchHandler.openHeldRecordingUpgrade(homeContext, source: 'held_audio'));
    unawaited(PlanChoiceRow.open(homeContext));
    unawaited(openHeldAudioPlansAsync(homeContext));
    for (var i = 0; i < 20; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    expect(find.byType(FreeCapSheet), findsNothing);
    expect(find.byType(TrialPaywallPage), findsOneWidget);
    expect(await _sources(adapter, 'Paywall Opened'), ['held_audio']);
  });
}
