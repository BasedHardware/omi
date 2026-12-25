import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/schema.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/pages/paywall/paywall_router.dart';
import 'package:omi/pages/paywall/superwall_paywall_page.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/pages/paywall/value_moment_paywall.dart';
import 'package:omi/pages/phone_calls/phone_setup_intro_page.dart';
import 'package:omi/pages/phone_calls/phone_setup_number_page.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/phone_call_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/billing/superwall_service.dart';
import 'package:omi/services/experiments/server_experiments.dart';
import 'package:omi/ui/prompts/prompt_queue.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/enums.dart';

import '../support/pro_moment_fixture.dart';
import '../support/recording_analytics.dart';

// A free, trial-eligible account in the test arm of `pro-moments` sees Omi Pro when it reaches for a
// feature, and then its own action goes on. Everyone else's tap does what it did before.

void main() {
  late UsageProvider usage;
  late FakeProMomentCapture capture;
  late FakeProMomentDevice device;
  late RecordingAnalytics analytics;
  late ConversationProvider conversations;
  late ActionItemsProvider tasks;
  late BuildContext screen;
  late Future<Map<String, dynamic>?> Function() plans;

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'reader', 'onboardingCompleted': true});
    await SharedPreferencesUtil.init();
    PaywallPacing.resetSession();
    PaywallRouter.resetProMoments();
    plans = () async => proMomentPrices;
    usage = UsageProvider(availablePlansRequest: () => plans())..debugSetSubscription(proMomentReader());
    capture = FakeProMomentCapture();
    device = FakeProMomentDevice();
    analytics = RecordingAnalytics();
    conversations = ConversationProvider(isSignedIn: () => false);
    tasks = ActionItemsProvider();
  });

  tearDown(() {
    PaywallRouter.superwallForTesting = null;
    PaywallRouter.superwallPageForTesting = null;
    PromptQueue.instance.reset();
  });

  Future<void> host(WidgetTester tester, {Widget? home, String? inArm = 'test', String? payload}) async {
    await tester.runAsync(() => assignProMoments(inArm, payload: payload));
    await tester.pumpWidget(
      MultiProvider(
        providers: [
          ChangeNotifierProvider<UsageProvider>.value(value: usage),
          ChangeNotifierProvider<CaptureProvider>.value(value: capture),
          ChangeNotifierProvider<DeviceProvider>.value(value: device),
          ChangeNotifierProvider<ConversationProvider>.value(value: conversations),
          ChangeNotifierProvider<ActionItemsProvider>.value(value: tasks),
        ],
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: home ??
              Builder(builder: (context) {
                screen = context;
                return const Scaffold(body: Text('feature'));
              }),
        ),
      ),
    );
  }

  /// Runs the moment and reports whether the action went on.
  ({List<bool> went}) tap(ProMoment moment) {
    final went = <bool>[];
    unawaited(ValueMomentPaywall.proMoment(screen, moment).then(went.add));
    return (went: went);
  }

  Future<void> settle(WidgetTester tester) async {
    for (var i = 0; i < 8; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
  }

  Future<void> close(WidgetTester tester) async {
    Navigator.of(tester.element(find.byType(TrialPaywallPage))).pop(false);
    await settle(tester);
  }

  /// The tap's action goes on at once and no paywall opens.
  Future<void> expectUntouched(WidgetTester tester, ProMoment moment, {String? reason}) async {
    final result = tap(moment);
    await tester.pump();
    expect(result.went, [true], reason: reason);
    await settle(tester);
    expect(find.byType(TrialPaywallPage), findsNothing, reason: reason);
    expect(find.byType(SuperwallPaywallPage), findsNothing, reason: reason);
  }

  test('each moment has its own source, and the placement is not the agency\'s', () {
    expect({
      for (final moment in ProMoment.values) moment.source
    }, {
      'speaker_naming',
      'phone_calls',
      'summary_template',
      'regenerate_summary',
      'export',
      'chat_attachment',
      'task_integration',
      'calendar',
      'daily_recap',
      'transcript_tab',
    });
    expect(ServerExperiments.shown, contains(ValueMomentPaywall.enabledFlag));
    expect(SuperwallService.proMomentPlacement, 'omi_pro_moment');
  });

  testWidgets('the action waits for the paywall and goes on after it closes', (tester) async {
    await host(tester);
    final result = tap(ProMoment.export);
    await settle(tester);
    expect(find.byType(TrialPaywallPage), findsOneWidget);
    expect(result.went, isEmpty);
    await close(tester);
    expect(result.went, [true]);
    expect(find.text('feature'), findsOneWidget);
  });

  testWidgets('a second tap while the paywall is on its way does not run the action twice', (tester) async {
    await host(tester);
    final first = tap(ProMoment.export);
    final second = tap(ProMoment.export);
    await settle(tester);
    expect(second.went, [false]);
    await close(tester);
    expect(first.went, [true]);
  });

  for (final other in ['control', null, 'an arm this build does not know']) {
    testWidgets('nothing changes for ${other ?? 'an account with no arm'}', (tester) async {
      await host(tester, inArm: other);
      for (final moment in ProMoment.values) {
        await expectUntouched(tester, moment);
      }
    });
  }

  testWidgets('never for paid, prepaid, trial-used, hidden or unknown subscriptions', (tester) async {
    await host(tester);
    for (final (who, response) in [
      ('paid or trialing', proMomentReader(plan: PlanType.unlimitedV2)),
      ('prepaid', proMomentReader(prepaid: true)),
      ('trial used', proMomentReader(trialEligible: false)),
      ('App Review', proMomentReader(showSubscriptionUi: false)),
    ]) {
      usage.debugSetSubscription(response);
      await expectUntouched(tester, ProMoment.export, reason: who);
      await expectUntouched(tester, ProMoment.phoneCalls, reason: who);
    }
    usage = UsageProvider(availablePlansRequest: () => plans());
    await host(tester);
    await expectUntouched(tester, ProMoment.export, reason: 'plan not read yet');
  });

  testWidgets('never before onboarding is finished', (tester) async {
    SharedPreferencesUtil().onboardingCompleted = false;
    await host(tester);
    await expectUntouched(tester, ProMoment.export);
  });

  const bothPlatforms = '{"allow_background_wear":["ios","android"]}';

  testWidgets('never while something records, and the moment is still there afterwards', (tester) async {
    final calls = PhoneCallProvider.forTesting();
    addTearDown(calls.dispose);
    await host(tester, payload: bothPlatforms);
    for (final (what, start) in <(String, void Function())>[
      ('the phone', () => capture.recordingState = RecordingState.record),
      ('the phone, as the live source', () => capture.worn('phone')),
      ('a recording being started', () => capture.recordingState = RecordingState.initialising),
      ('a paused recording', () => capture.recordingState = RecordingState.pause),
      ('a pendant recording kept on it', () => capture.isPendantBatchRecording = true),
      ('a paused pendant', () => capture.isPaused = true),
      ('a pendant its wearer resumed', () => capture.pendantResumedByHand = true),
      ('a pendant started with a double tap', () => SharedPreferencesUtil().doubleTapPausesMuting = true),
      ('a watch', () => capture.worn('apple_watch')),
      ('an unknown source', () => capture.liveCaptureSource = null),
      ('a call on the phone', () => capture.isCallActive = true),
      for (final state in [PhoneCallState.connecting, PhoneCallState.ringing, PhoneCallState.active])
        ('an Omi call, ${state.name}', () => calls.debugSetCallStateForTesting(state)),
      ('a pendant update', () => device.isFirmwareUpdateInProgress = true),
      ('whatever holds back Home prompts', () => PromptQueue.instance.blocked = () => true),
    ]) {
      capture.worn();
      start();
      await expectUntouched(tester, ProMoment.export, reason: what);
      await expectUntouched(tester, ProMoment.phoneCalls, reason: what);
      SharedPreferencesUtil().doubleTapPausesMuting = false;
      calls.debugSetCallStateForTesting(PhoneCallState.idle);
      device.isFirmwareUpdateInProgress = false;
      PromptQueue.instance.reset();
    }
    capture.idle();
    tap(ProMoment.export);
    await settle(tester);
    expect(find.byType(TrialPaywallPage), findsOneWidget);
    await close(tester);
  });

  for (final source in ['omi', 'friend']) {
    testWidgets('an Omi ($source) worn in the background does not hold it back', (tester) async {
      await host(tester, payload: bothPlatforms);
      capture.worn(source);
      final result = tap(ProMoment.export);
      await settle(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      await close(tester);
      expect(result.went, [true]);
    });
  }

  testWidgets('background wear holds it back on a platform the server does not list', (tester) async {
    final here = defaultTargetPlatform.name.toLowerCase();
    final other = here == 'ios' ? 'android' : 'ios';
    for (final payload in [null, '{}', '{"allow_background_wear":["$other"]}', '{"allow_background_wear":"$here"}']) {
      await host(tester, payload: payload);
      capture.worn();
      await expectUntouched(tester, ProMoment.export, reason: 'payload $payload');
      capture.idle();
      expect(ValueMomentPaywall.mayShowPro(screen, ProMoment.export), isTrue, reason: 'nothing records, $payload');
    }
    await host(tester, payload: '{"allow_background_wear":["$here"]}');
    capture.worn();
    expect(ValueMomentPaywall.mayShowPro(screen, ProMoment.export), isTrue);
  }, variant: const TargetPlatformVariant({TargetPlatform.iOS, TargetPlatform.android}));

  testWidgets('on the live transcript even background wear holds it back', (tester) async {
    await host(tester, payload: bothPlatforms);
    capture.worn();
    expect(ValueMomentPaywall.mayShowPro(screen, ProMoment.speakerNaming), isTrue);
    expect(ValueMomentPaywall.mayShowPro(screen, ProMoment.speakerNaming, liveScreen: true), isFalse);
    capture.idle();
    expect(ValueMomentPaywall.mayShowPro(screen, ProMoment.speakerNaming, liveScreen: true), isTrue);
  });

  for (final (what, paired, recording) in [
    ('no Omi', false, false),
    ('an Omi that is off', true, false),
    ('an Omi that records', true, true),
  ]) {
    testWidgets('analytics say whether the reader has an Omi and whether it recorded: $what', (tester) async {
      AnalyticsManager.resetForTesting();
      addTearDown(AnalyticsManager.resetForTesting);
      AnalyticsManager.configure(analytics.adapter);
      await tester.runAsync(AnalyticsManager.init);
      if (paired) {
        await SharedPreferencesUtil().btDeviceSet(BtDevice(name: 'Omi', id: 'omi-1', type: DeviceType.omi, rssi: -40));
      }
      if (recording) capture.worn();
      await host(tester, payload: bothPlatforms);
      tap(ProMoment.export);
      await settle(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      await tester.runAsync(() => AnalyticsManager.flushPending(force: true));
      analytics.expectSingle('Paywall Opened',
          {'source': 'export', 'current_plan': 'basic', 'has_omi': paired, 'omi_recording': recording});
      await close(tester);
    });
  }

  testWidgets('not when a recording starts while the paywall is on its way', (tester) async {
    final answer = Completer<Map<String, dynamic>?>();
    plans = () => answer.future;
    await host(tester);
    final result = tap(ProMoment.export);
    await tester.pump(const Duration(milliseconds: 200));
    capture.recordingState = RecordingState.record;
    answer.complete(proMomentPrices);
    await settle(tester);
    expect(find.byType(TrialPaywallPage), findsNothing);
    expect(result.went, [true]);
  });

  testWidgets('never while a deleted conversation or task can still be undone', (tester) async {
    await host(tester);
    final conversation = ServerConversation(id: 'c1', createdAt: DateTime.now(), structured: Structured('Call', ''));
    unawaited(conversations.deleteConversationLocally(conversation));
    await expectUntouched(tester, ProMoment.export, reason: 'conversation');
    conversations.undoDeletedConversation(conversation);

    const task = ActionItemWithMetadata(id: 't1', description: 'Call back', completed: false);
    tasks.stageDeleteActionItem(task);
    await expectUntouched(tester, ProMoment.export, reason: 'task');
    await tasks.undoStagedDelete('t1');

    tap(ProMoment.export);
    await settle(tester);
    expect(find.byType(TrialPaywallPage), findsOneWidget);
    await close(tester);
    conversations.dispose();
  });

  testWidgets('once per moment, one a day, and not within a day of any other paywall', (tester) async {
    await host(tester);
    tap(ProMoment.export);
    await settle(tester);
    await close(tester);
    await expectUntouched(tester, ProMoment.calendar, reason: 'same day');

    PaywallPacing.markShown(now: DateTime.now().subtract(const Duration(hours: 25)));
    await expectUntouched(tester, ProMoment.export, reason: 'seen before');
    tap(ProMoment.calendar);
    await settle(tester);
    expect(find.byType(TrialPaywallPage), findsOneWidget);
    await close(tester);
  });

  testWidgets('four in 30 days, then none until the first is older', (tester) async {
    int daysAgo(int days) => DateTime.now().subtract(Duration(days: days)).millisecondsSinceEpoch;
    await SharedPreferencesUtil().saveStringList('proMomentsShown:reader', [
      'export:${daysAgo(29)}',
      'calendar:${daysAgo(20)}',
      'daily_recap:${daysAgo(10)}',
      'transcript_tab:${daysAgo(2)}',
    ]);
    await host(tester);
    await expectUntouched(tester, ProMoment.chatAttachment);
    await SharedPreferencesUtil().saveStringList('proMomentsShown:reader', [
      'export:${daysAgo(31)}',
      'calendar:${daysAgo(20)}',
      'daily_recap:${daysAgo(10)}',
      'transcript_tab:${daysAgo(2)}',
    ]);
    tap(ProMoment.chatAttachment);
    await settle(tester);
    expect(find.byType(TrialPaywallPage), findsOneWidget);
    await close(tester);
  });

  testWidgets('phone calls: every Get Started on a plan without calls, then the setup goes on', (tester) async {
    int daysAgo(int days) => DateTime.now().subtract(Duration(days: days)).millisecondsSinceEpoch;
    await SharedPreferencesUtil()
        .saveStringList('proMomentsShown:reader', [for (var i = 1; i <= 4; i++) 'moment_$i:${daysAgo(i)}']);
    await host(tester, home: const PhoneSetupIntroPage());
    for (var i = 0; i < 2; i++) {
      await tester.tap(find.text('Get Started'));
      await settle(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget, reason: 'tap ${i + 1}');
      await close(tester);
      expect(find.byType(PhoneSetupNumberPage), findsOneWidget);
      Navigator.of(tester.element(find.byType(PhoneSetupNumberPage))).pop();
      await settle(tester);
    }
    usage.debugSetSubscription(proMomentReader(phoneLimit: 5));
    await tester.tap(find.text('Get Started'));
    await settle(tester);
    expect(find.byType(TrialPaywallPage), findsNothing, reason: 'a plan with calls left');
    expect(find.byType(PhoneSetupNumberPage), findsOneWidget);
  });

  testWidgets('a moment after leaving something is dropped when the reader has already moved on', (tester) async {
    await host(tester);
    final result = tap(ProMoment.transcriptTab);
    await tester.pump(const Duration(milliseconds: 100));
    unawaited(Navigator.of(screen).push(MaterialPageRoute<void>(builder: (_) => const Text('elsewhere'))));
    await settle(tester);
    expect(find.byType(TrialPaywallPage), findsNothing);
    expect(result.went, [true]);
  });

  group('slow, failing or absent answers', () {
    testWidgets('prices that take longer than 1.5 s let the action go on, and the moment is not spent', (tester) async {
      plans = () => Completer<Map<String, dynamic>?>().future;
      await host(tester);
      final result = tap(ProMoment.export);
      await tester.pump(const Duration(milliseconds: 1400));
      expect(result.went, isEmpty);
      await tester.pump(const Duration(milliseconds: 200));
      expect(result.went, [true]);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(ValueMomentPaywall.mayShowPro(screen, ProMoment.export), isTrue);
    });

    testWidgets('prices that cannot be read, or a decision that throws, let the action go on', (tester) async {
      final analytics = RecordingAnalytics();
      addTearDown(AnalyticsManager.resetForTesting);
      AnalyticsManager.configure(analytics.adapter);
      await tester.runAsync(AnalyticsManager.init);
      await host(tester);
      plans = () async => throw StateError('offline');
      final offline = tap(ProMoment.export);
      await settle(tester);
      expect(offline.went, [true]);
      plans = () async => proMomentPrices;
      PaywallRouter.superwallForTesting = (context, source) async => throw StateError('broken');
      final broken = tap(ProMoment.export);
      await settle(tester);
      expect(broken.went, [true]);
      expect(find.byType(TrialPaywallPage), findsNothing);
      await tester.runAsync(() => AnalyticsManager.flushPending(force: true));
      analytics.expectSingle('fallback_triggered', const ProMomentFallbackEvent().toFields());
    });

    testWidgets('Superwall has nothing for the placement: the trial paywall opens', (tester) async {
      PaywallRouter.superwallForTesting = (context, source) async => false;
      await host(tester);
      tap(ProMoment.summaryTemplate);
      await settle(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      await close(tester);
    });

    testWidgets('Superwall opens on its own placement; one that does not load becomes the trial paywall',
        (tester) async {
      PaywallRouter.superwallForTesting = (context, source) async => true;
      await host(tester);
      final result = tap(ProMoment.summaryTemplate);
      // The page's first frame is offstage, and with no Superwall in a test it leaves soon after.
      final superwall = find.byType(SuperwallPaywallPage, skipOffstage: false);
      for (var i = 0; i < 6 && superwall.evaluate().isEmpty; i++) {
        await tester.pump();
      }
      final page = tester.widget<SuperwallPaywallPage>(superwall);
      expect(page.placement, 'omi_pro_moment');
      expect(page.source, 'summary_template');
      await settle(tester);
      await settle(tester);
      await settle(tester);
      expect(find.byType(SuperwallPaywallPage), findsNothing);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(result.went, isEmpty);
      await close(tester);
      expect(result.went, [true]);

      // The next one in this session does not make the reader wait for Superwall again.
      PaywallPacing.markShown(now: DateTime.now().subtract(const Duration(hours: 25)));
      tap(ProMoment.calendar);
      for (var i = 0; i < 6; i++) {
        await tester.pump();
        expect(superwall, findsNothing);
      }
      expect(find.byType(TrialPaywallPage, skipOffstage: false), findsOneWidget);
      await settle(tester);
      await close(tester);
    });

    testWidgets('a shown Superwall paywall is the only one', (tester) async {
      PaywallRouter.superwallForTesting = (context, source) async => true;
      PaywallRouter.superwallPageForTesting = ({required source, onPresented, onOfferPresented}) => Builder(
            builder: (context) => TextButton(
              onPressed: () => Navigator.of(context).pop(false),
              child: Text('superwall for $source'),
            ),
          );
      await host(tester);
      final result = tap(ProMoment.regenerateSummary);
      await settle(tester);
      await tester.tap(find.text('superwall for regenerate_summary'));
      await settle(tester);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(result.went, [true]);
    });
  });

  test('regenerating counts from the second time', () {
    expect(ValueMomentPaywall.regeneratedBefore(), isFalse);
    expect(ValueMomentPaywall.regeneratedBefore(), isTrue);
    SharedPreferencesUtil().uid = 'someone-else';
    expect(ValueMomentPaywall.regeneratedBefore(), isFalse);
  });
}
