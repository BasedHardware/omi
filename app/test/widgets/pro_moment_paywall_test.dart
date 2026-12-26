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
import 'package:omi/models/new_owner_offer.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/home/widgets/free_minutes_row.dart';
import 'package:omi/pages/home/widgets/new_owner_offer_row.dart';
import 'package:omi/pages/paywall/new_owner_offer_sheet.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/pages/paywall/paywall_router.dart';
import 'package:omi/pages/paywall/superwall_paywall_page.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/pages/paywall/value_moment_paywall.dart';
import 'package:omi/pages/phone_calls/phone_calls_feature.dart';
import 'package:omi/pages/phone_calls/phone_setup_intro_page.dart';
import 'package:omi/pages/phone_calls/phone_setup_number_page.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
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
  late FakeProMomentConnection connection;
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
    connection = FakeProMomentConnection();
    analytics = RecordingAnalytics();
    conversations = ConversationProvider(isSignedIn: () => false);
    tasks = ActionItemsProvider();
  });

  tearDown(() {
    ValueMomentPaywall.phoneCallsVisible = PhoneCallsFeature.visible;
    PaywallRouter.superwallForTesting = null;
    PaywallRouter.superwallPageForTesting = null;
    PaywallRouter.proMomentPageForTesting = null;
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
          ChangeNotifierProvider<ConnectivityProvider>.value(value: connection),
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
        if (other == 'control' && moment.beat > Duration.zero) {
          // Counted once the screen has settled, like the test arm; nothing waits for these.
          final result = tap(moment);
          await settle(tester);
          expect(result.went, [true], reason: moment.source);
          expect(find.byType(TrialPaywallPage), findsNothing, reason: moment.source);
        } else {
          await expectUntouched(tester, moment, reason: moment.source);
        }
      }
    });
  }

  testWidgets('never for paid, prepaid, trial-used, hidden or unknown subscriptions', (tester) async {
    ValueMomentPaywall.phoneCallsVisible = true;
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
    ValueMomentPaywall.phoneCallsVisible = true;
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
      expect(ValueMomentPaywall.mayReachPro(screen, ProMoment.export), isTrue, reason: 'nothing records, $payload');
    }
    await host(tester, payload: '{"allow_background_wear":["$here"]}');
    capture.worn();
    expect(ValueMomentPaywall.mayReachPro(screen, ProMoment.export), isTrue);
  }, variant: const TargetPlatformVariant({TargetPlatform.iOS, TargetPlatform.android}));

  testWidgets('on the live transcript even background wear holds it back', (tester) async {
    await host(tester, payload: bothPlatforms);
    capture.worn();
    expect(ValueMomentPaywall.mayReachPro(screen, ProMoment.speakerNaming), isTrue);
    expect(ValueMomentPaywall.mayReachPro(screen, ProMoment.speakerNaming, liveScreen: true), isFalse);
    capture.idle();
    expect(ValueMomentPaywall.mayReachPro(screen, ProMoment.speakerNaming, liveScreen: true), isTrue);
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

  testWidgets('phone calls: no offer while the feature is hidden, whatever route still reaches it', (tester) async {
    await host(tester, home: const PhoneSetupIntroPage());
    await tester.tap(find.text('Get Started'));
    await settle(tester);
    expect(find.byType(TrialPaywallPage), findsNothing);
    expect(find.byType(PhoneSetupNumberPage), findsOneWidget);
    expect(SharedPreferencesUtil().getStringList('proMomentsShown:reader'), isEmpty);
  });

  testWidgets('phone calls, once visible, follow the same limits as every other moment', (tester) async {
    ValueMomentPaywall.phoneCallsVisible = true;
    await host(tester, home: const PhoneSetupIntroPage());
    Future<void> getStarted({required bool offered, required String reason}) async {
      await tester.tap(find.text('Get Started'));
      await settle(tester);
      expect(find.byType(TrialPaywallPage), offered ? findsOneWidget : findsNothing, reason: reason);
      if (offered) await close(tester);
      expect(find.byType(PhoneSetupNumberPage), findsOneWidget, reason: reason);
      Navigator.of(tester.element(find.byType(PhoneSetupNumberPage))).pop();
      await settle(tester);
    }

    usage.debugSetSubscription(proMomentReader(phoneLimit: 5));
    await getStarted(offered: false, reason: 'a plan with calls left');
    usage.debugSetSubscription(proMomentReader());
    PaywallPacing.markShown(now: DateTime.now().subtract(const Duration(hours: 1)));
    await getStarted(offered: false, reason: 'another paywall today');
    PaywallPacing.markShown(now: DateTime.now().subtract(const Duration(hours: 25)));
    int daysAgo(int days) => DateTime.now().subtract(Duration(days: days)).millisecondsSinceEpoch;
    await SharedPreferencesUtil()
        .saveStringList('proMomentsShown:reader', [for (var i = 2; i <= 5; i++) 'moment_$i:${daysAgo(i)}']);
    await getStarted(offered: false, reason: 'four in 30 days');
    await SharedPreferencesUtil().saveStringList('proMomentsShown:reader', const []);
    await getStarted(offered: true, reason: 'the first tap');
    PaywallPacing.markShown(now: DateTime.now().subtract(const Duration(hours: 25)));
    await getStarted(offered: false, reason: 'seen before');
  });

  testWidgets('offline no moment is offered or spent', (tester) async {
    ValueMomentPaywall.phoneCallsVisible = true;
    await host(tester);
    connection.isConnected = false;
    for (final moment in ProMoment.values) {
      await expectUntouched(tester, moment, reason: moment.source);
    }
    connection.isConnected = true;
    for (final moment in ProMoment.values) {
      expect(ValueMomentPaywall.mayReachPro(screen, moment), isTrue, reason: moment.source);
    }
  });

  testWidgets('a closed paywall ends it for the session, and for the day after a restart', (tester) async {
    await host(tester);
    tap(ProMoment.export);
    await settle(tester);
    await close(tester);
    for (final moment in ProMoment.values) {
      await expectUntouched(tester, moment, reason: '${moment.source}, same session');
    }

    // A restart: nothing in memory is left, only what the phone stored.
    await tester.pumpWidget(const SizedBox());
    SharedPreferences.resetStatic();
    await tester.runAsync(SharedPreferencesUtil.init);
    PaywallPacing.resetSession();
    PaywallRouter.resetProMoments();
    usage = UsageProvider(availablePlansRequest: () => plans())..debugSetSubscription(proMomentReader());
    capture = FakeProMomentCapture();
    device = FakeProMomentDevice();
    await host(tester);
    for (final moment in ProMoment.values) {
      await expectUntouched(tester, moment, reason: '${moment.source}, after a restart');
    }
  });

  group('an offer put away on Home or on its sheet ends it for the session', () {
    final offer = NewOwnerOffer(
      state: NewOwnerOfferState.open,
      expiresAt: DateTime.now().add(const Duration(hours: 20)),
      regularAmountMinor: 26991,
      offerAmountMinor: 19900,
      currency: 'usd',
      promotionCode: 'new_owner_offer',
      priceId: 'price_year',
    );
    final month = DateTime.now().toUtc().add(const Duration(days: 9));

    Future<void> expectHeldBack(WidgetTester tester, Widget row, Future<void> Function() putAway) async {
      for (final arm in const ['test', 'control']) {
        PaywallPacing.resetSession();
        await tester.pumpWidget(const SizedBox());
        await host(tester, inArm: arm, home: Builder(builder: (context) {
          screen = context;
          return Scaffold(body: ListView(children: [row]));
        }));
        await settle(tester);
        expect(ValueMomentPaywall.mayReachPro(screen, ProMoment.export), isTrue,
            reason: 'seeing it holds nothing back');
        await putAway();
        await settle(tester);
        for (final moment in ProMoment.values) {
          await expectUntouched(tester, moment, reason: '${moment.source}, $arm');
          expect(ValueMomentPaywall.mayReachPro(screen, moment), isFalse, reason: '${moment.source}, $arm');
        }
        // A later session, and another account on this phone, start afresh.
        await tester.runAsync(() => SharedPreferencesUtil().saveString('uid', 'someone-else'));
        expect(PaywallPacing.offerDeclined, isFalse);
        await tester.runAsync(() => SharedPreferencesUtil().saveString('uid', 'reader'));
        PaywallPacing.resetSession();
        expect(ValueMomentPaywall.mayReachPro(screen, ProMoment.export), isTrue);
      }
    }

    testWidgets('the free-minutes row', (tester) async {
      await expectHeldBack(
        tester,
        FreeMinutesRow(
          warning:
              FreeMinutesWarning(usedMinutes: 160, limitMinutes: 300, threshold: 50, resetsAt: month, expiresAt: month),
          onAnswered: () {},
        ),
        () => tester.drag(find.byType(FreeMinutesRow), const Offset(-600, 0)),
      );
    });

    testWidgets('the new-owner row', (tester) async {
      await expectHeldBack(
        tester,
        NewOwnerOfferRow(reminder: NewOwnerReminder.lastDay, offer: offer, freeMinutes: 300, onAnswered: () {}),
        () => tester.drag(find.byType(NewOwnerOfferRow), const Offset(-600, 0)),
      );
    });

    for (final (what, answer, outcome) in [
      ('"No thanks"', 'new_owner_offer_decline', null),
      ('a checkout that was left', 'new_owner_offer_accept', PaywallCheckoutOutcome.cancelled),
    ]) {
      testWidgets('the new-owner sheet: $what', (tester) async {
        await expectHeldBack(tester, const Text('feature'), () async {
          unawaited(NewOwnerCloseOffer.present(screen, offer, source: 'test', checkout: (_, __) async => outcome!));
          await settle(tester);
          await tester.tap(find.byKey(Key(answer)));
        });
      });
    }

    testWidgets('a bought first year is not a declined one', (tester) async {
      await host(tester);
      final bought = NewOwnerCloseOffer.present(screen, offer,
          source: 'test', checkout: (_, __) async => PaywallCheckoutOutcome.purchased);
      await settle(tester);
      await tester.tap(find.byKey(const Key('new_owner_offer_accept')));
      await settle(tester);
      expect(await bought, isTrue);
      expect(PaywallPacing.offerDeclined, isFalse);
    });
  });

  group('the count of accounts that reached a moment', () {
    Future<List<Map<String, Object>>> counted(WidgetTester tester) async {
      await tester.runAsync(() => AnalyticsManager.flushPending(force: true));
      return analytics.propertiesOf(r'$experiment_exposure').toList();
    }

    setUp(() {
      AnalyticsManager.resetForTesting();
      AnalyticsManager.configure(analytics.adapter);
      addTearDown(AnalyticsManager.resetForTesting);
    });

    for (final arm in ['control', 'test']) {
      testWidgets('$arm: once per moment, with the moment and the arm', (tester) async {
        await tester.runAsync(AnalyticsManager.init);
        await host(tester, inArm: arm);
        for (var i = 0; i < 2; i++) {
          final result = tap(ProMoment.export);
          await settle(tester);
          expect(find.byType(TrialPaywallPage), arm == 'test' && i == 0 ? findsOneWidget : findsNothing);
          if (find.byType(TrialPaywallPage).evaluate().isNotEmpty) await close(tester);
          expect(result.went, [true]);
        }
        // Another day, another moment.
        PaywallPacing.markShown(now: DateTime.now().subtract(const Duration(hours: 25)));
        tap(ProMoment.transcriptTab);
        await settle(tester);
        if (arm == 'test') await close(tester);
        expect(await counted(tester), [
          for (final source in ['export', 'transcript_tab'])
            allOf(
              containsPair(r'$feature_flag', 'pro-moments'),
              containsPair(r'$feature_flag_response', arm),
              containsPair('source', source),
              containsPair('has_omi', false),
              containsPair('omi_recording', false),
            ),
        ]);
      });

      testWidgets('$arm: an Omi worn in the background counts where the payload allows it', (tester) async {
        await tester.runAsync(AnalyticsManager.init);
        await SharedPreferencesUtil().btDeviceSet(BtDevice(name: 'Omi', id: 'omi-1', type: DeviceType.omi, rssi: -40));
        capture.worn();
        await host(tester, inArm: arm);
        await expectUntouched(tester, ProMoment.export);
        expect(await counted(tester), isEmpty);
        await host(tester, inArm: arm, payload: bothPlatforms);
        tap(ProMoment.export);
        await settle(tester);
        if (arm == 'test') await close(tester);
        expect(await counted(tester), [allOf(containsPair('has_omi', true), containsPair('omi_recording', true))]);
      });
    }

    testWidgets('not where no offer is allowed', (tester) async {
      await tester.runAsync(AnalyticsManager.init);
      for (final arm in ['control', 'test', null, 'an arm this build does not know']) {
        await host(tester, inArm: arm);
        connection.isConnected = false;
        await expectUntouched(tester, ProMoment.export, reason: 'offline');
        connection.isConnected = true;
        capture.recordingState = RecordingState.record;
        await expectUntouched(tester, ProMoment.export, reason: 'recording');
        capture.idle();
        usage.debugSetSubscription(proMomentReader(plan: PlanType.unlimitedV2));
        await expectUntouched(tester, ProMoment.export, reason: 'paid');
        usage.debugSetSubscription(proMomentReader());
        await expectUntouched(tester, ProMoment.phoneCalls, reason: 'phone calls hidden');
        if (arm != 'control' && arm != 'test') await expectUntouched(tester, ProMoment.export, reason: 'no arm');
      }
      expect(await counted(tester), isEmpty);
    });

    testWidgets('also when the paywall then does not open', (tester) async {
      await tester.runAsync(AnalyticsManager.init);
      plans = () async => throw StateError('no prices');
      await host(tester);
      await expectUntouched(tester, ProMoment.export);
      expect(await counted(tester), hasLength(1));
    });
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
      expect(ValueMomentPaywall.mayReachPro(screen, ProMoment.export), isTrue);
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

    for (final (what, start) in <(String, void Function())>[
      ('a recording', () => capture.recordingState = RecordingState.record),
      ('a call', () => capture.isCallActive = true),
      ('a pendant update', () => device.isFirmwareUpdateInProgress = true),
    ]) {
      testWidgets('$what that starts while Superwall loads: no trial paywall either', (tester) async {
        PaywallRouter.superwallForTesting = (context, source) async => true;
        PaywallRouter.superwallPageForTesting = ({required source, onPresented, onOfferPresented}) => Builder(
              builder: (context) => TextButton(
                onPressed: () => Navigator.of(context).pop(SuperwallPaywallPage.notShown),
                child: const Text('loading'),
              ),
            );
        await host(tester);
        final result = tap(ProMoment.export);
        await settle(tester);
        start();
        await tester.tap(find.text('loading'));
        await settle(tester);
        expect(find.byType(TrialPaywallPage), findsNothing);
        expect(result.went, [true]);
        expect(SharedPreferencesUtil().getStringList('proMomentsShown:reader'), isEmpty, reason: 'not used up');
      });
    }

    /// The real Superwall page around a fake SDK: [ready] ends its preparation, the returned getter
    /// gives what the embedded paywall reports to.
    SuperwallPaywallCallbacks? Function() fakeSuperwall(Future<bool> ready) {
      SuperwallPaywallCallbacks? sdk;
      PaywallRouter.superwallForTesting = (context, source) async => true;
      PaywallRouter.proMomentPageForTesting = (page) => SuperwallPaywallPage(
            source: page.source,
            placement: page.placement,
            loadTimeout: page.loadTimeout,
            onPresented: page.onPresented,
            mayPresent: page.mayPresent,
            prepare: (_) => ready,
            paywall: (callbacks) {
              sdk = callbacks;
              return const Text('superwall paywall');
            },
          );
      return () => sdk;
    }

    testWidgets('Superwall\'s paywall opens when nothing starts while it loads', (tester) async {
      final sdk = fakeSuperwall(Future.value(true));
      await host(tester);
      final result = tap(ProMoment.export);
      await settle(tester);
      sdk()!.onPresent(1, 2);
      await settle(tester);
      expect(find.text('superwall paywall'), findsOneWidget);
      expect(SharedPreferencesUtil().getStringList('proMomentsShown:reader'), hasLength(1));
      expect(result.went, isEmpty);
      sdk()!.onFinished(SuperwallPaywallFinish.declined);
      await settle(tester);
      expect(result.went, [true]);
    });

    for (final (what, start) in <(String, void Function())>[
      ('a recording', () => capture.recordingState = RecordingState.record),
      ('a call', () => capture.isCallActive = true),
      ('a pendant update', () => device.isFirmwareUpdateInProgress = true),
    ]) {
      for (final built in [false, true]) {
        testWidgets(
            '$what that starts ${built ? 'after' : 'before'} Superwall\'s paywall is built: it does not appear, nor another',
            (tester) async {
          final ready = Completer<bool>();
          if (built) ready.complete(true);
          final sdk = fakeSuperwall(ready.future);
          await host(tester);
          final result = tap(ProMoment.export);
          await settle(tester);
          expect(find.byType(SuperwallPaywallPage), findsOneWidget);
          expect(sdk() != null, built);
          start();
          built ? sdk()!.onPresent(1, 2) : ready.complete(true);
          await settle(tester);
          expect(sdk() != null, built, reason: 'not even built');
          expect(find.byType(SuperwallPaywallPage), findsNothing);
          expect(find.byType(TrialPaywallPage), findsNothing);
          expect(result.went, [true]);
          expect(SharedPreferencesUtil().getStringList('proMomentsShown:reader'), isEmpty, reason: 'not used up');
        });
      }
    }

    testWidgets('a screen opened over the loading paywall stays when the paywall leaves', (tester) async {
      final sdk = fakeSuperwall(Future.value(true));
      await host(tester);
      final result = tap(ProMoment.export);
      await settle(tester);
      unawaited(Navigator.of(screen).push(MaterialPageRoute<void>(builder: (_) => const Text('call screen'))));
      capture.isCallActive = true;
      await settle(tester);
      sdk()!.onPresent(1, 2);
      await settle(tester);
      expect(find.text('call screen'), findsOneWidget);
      expect(find.byType(SuperwallPaywallPage, skipOffstage: false), findsNothing);
      expect(result.went, [true]);
    });

    testWidgets('the paywall of any other placement opens during a recording as before', (tester) async {
      SuperwallPaywallCallbacks? sdk;
      capture.recordingState = RecordingState.record;
      await host(tester);
      unawaited(Navigator.of(screen).push(MaterialPageRoute<Object?>(
        builder: (_) => SuperwallPaywallPage(
          source: 'settings',
          offer: PaywallOffer.fromCatalog(proMomentPrices),
          prepare: (_) async => true,
          paywall: (callbacks) {
            sdk = callbacks;
            return const Text('superwall paywall');
          },
        ),
      )));
      await settle(tester);
      sdk!.onPresent(1, 2);
      await settle(tester);
      expect(find.text('superwall paywall'), findsOneWidget);
      sdk!.onFinished(SuperwallPaywallFinish.declined);
      await settle(tester);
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
