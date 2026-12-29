import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/gen/payments_wire.g.dart' as wire;
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/settings/widgets/cancel_flow_offer.dart';
import 'package:omi/pages/settings/widgets/cancel_subscription_sheet.dart';
import 'package:omi/pages/settings/widgets/paid_cancel_offer.dart';
import 'package:omi/pages/settings/widgets/superwall_cancel_page.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../spine/c7_registry_test.dart' show RecordingAdapter;
import 'paid_cancel_fixture.dart';

// The cancel flow drawn by Superwall. Superwall only draws: the offer's terms come from our endpoints as text,
// and take-the-offer, keep and cancel run the same calls and events as the app's own flow. Whenever Superwall
// shows nothing the reader gets the app's own flow, so cancelling is always reachable.

class _Usage extends UsageProvider {
  _Usage() : super(deviceTimeZone: () async => 'UTC');

  final cancels = <(String?, String?)>[];
  bool cancelOk = true;
  int refreshes = 0;
  int catalogLoads = 0;

  @override
  Future<void> loadAvailablePlans() async => catalogLoads++;

  @override
  Future<void> fetchSubscription({bool fresh = false}) async => refreshes++;

  @override
  Future<bool> cancelUserSubscription({String? reason, String? reasonDetails}) async {
    cancels.add((reason, reasonDetails));
    return cancelOk;
  }
}

UserSubscriptionResponse _response(Subscription sub) => UserSubscriptionResponse(
      subscription: sub,
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
    );

int _at(Duration fromNow) => DateTime.now().add(fromNow).millisecondsSinceEpoch ~/ 1000;

Subscription _trial() => Subscription(
      plan: PlanType.unlimitedV2,
      status: SubscriptionStatus.active,
      currentPeriodEnd: _at(const Duration(days: 5)),
      trialStart: _at(const Duration(days: -2)),
      trialEnd: _at(const Duration(days: 5)),
      stripeSubscriptionId: 'sub_trial',
    );

Subscription _paid() => Subscription(
      plan: PlanType.unlimitedV2,
      status: SubscriptionStatus.active,
      currentPeriodEnd: _at(const Duration(days: 20)),
      stripeSubscriptionId: 'sub_paid',
    );

const _control = wire.GeneratedCancelFlowOfferResponse(experiment: 'cancel-flow-offer', arm: 'control');

wire.GeneratedCancelFlowOfferResponse _yearlyOffer(int chargeDate) => wire.GeneratedCancelFlowOfferResponse(
      experiment: 'cancel-flow-offer',
      arm: 'offer',
      offer: 'yearly_first_year_199',
      group: 'monthly_trial',
      firstYearAmount: 19900,
      monthlyEquivalentAmount: 1658,
      renewalAmount: 26991,
      chargeDate: chargeDate,
      currency: 'usd',
    );

const _halfOff = wire.GeneratedRetentionOfferResponse(
  eligible: true,
  percentOff: 50,
  durationMonths: 3,
  discountedAmount: 1499,
  currency: 'usd',
);

class _Harness {
  late SuperwallCancelCallbacks callbacks;
  late _Usage usage;
  Object? result = 'open';
  final asked = <String>[];
  wire.GeneratedRetentionOfferResponse? live;
  wire.GeneratedCancelFlowOfferResponse? test = _control;
  bool acceptOk = true;
}

void main() {
  late RecordingAdapter analytics;
  late List<(String, String)> exposures;

  setUp(() async {
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({});
    PackageInfo.setMockInitialValues(
        appName: 'Omi Test', packageName: 'com.omi.test', version: '1.0.0', buildNumber: '1', buildSignature: '');
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    analytics = RecordingAdapter();
    AnalyticsManager.configure(analytics);
    await AnalyticsManager.init();
    exposures = [];
    CancelFlowOfferExperiment.debugRecordExposure = (key, variant) {
      exposures.add((key, variant));
      return true;
    };
  });
  tearDown(() {
    SuperwallCancelPage.showsForTesting = null;
    SuperwallCancelPage.pageForTesting = null;
    CancelFlowOfferExperiment.debugRecordExposure = null;
    AnalyticsManager.resetForTesting();
  });

  Future<List<Map<String, Object>>> events(WidgetTester tester, String name) async {
    await tester.runAsync(() => AnalyticsManager.flushPending(force: true));
    const context = {'app_platform', 'app_version', 'app_build'};
    return [
      for (final e in analytics.events)
        if (e.$1 == name) {...e.$2}..removeWhere((k, _) => context.contains(k)),
    ];
  }

  /// Opens the cancel flow the way Manage Plan does. [shows] is whether Superwall has a screen for the reader.
  Future<_Harness> open(
    WidgetTester tester,
    Subscription sub, {
    bool shows = true,
    LoadPaidOffer? loadPaid,
    AcceptPaidOffer? acceptPaid,
    bool present = true,
    Duration loadTimeout = const Duration(seconds: 5),
  }) async {
    tester.view.physicalSize = const Size(402, 874);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final harness = _Harness()..usage = (_Usage()..debugSetSubscription(_response(sub)));
    SuperwallCancelPage.showsForTesting = (_) async => shows;
    SuperwallCancelPage.pageForTesting = () => SuperwallCancelPage(
          loadPaidOffer: loadPaid ?? () async => null,
          acceptPaidOffer: acceptPaid ?? (_) async => fail('unexpected claim'),
          loadTimeout: loadTimeout,
          loadOffer: () async => harness.live,
          loadTestOffer: (reason) async {
            harness.asked.add('offer:$reason');
            return harness.test;
          },
          acceptOffer: () async {
            harness.asked.add('accept');
            return harness.acceptOk;
          },
          acceptTestOffer: (reason) async {
            harness.asked.add('accept:$reason');
            return harness.acceptOk;
          },
          devicePage: () => const Scaffold(body: Text('device settings')),
          paywall: (callbacks) {
            harness.callbacks = callbacks;
            return const Text('superwall cancel screen');
          },
        );
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
      value: harness.usage,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        theme: buildOmiTheme(brightness: Brightness.light),
        home: Builder(
          builder: (context) => Scaffold(
            body: TextButton(
              onPressed: () async => harness.result = await CancelSubscriptionFlow.show(context),
              child: const Text('open'),
            ),
          ),
        ),
      ),
    ));
    await tester.tap(find.text('open'));
    // Not pumpAndSettle: the loading spinner animates, and settling would run past the load timeout.
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    if (shows && present) {
      harness.callbacks.onPresent();
      await tester.pump();
    }
    return harness;
  }

  /// What the screen gets back for a callback it asked for.
  Future<Map<String, Object>?> ask(WidgetTester tester, _Harness harness, String name,
      [Map<String, Object>? variables]) async {
    Map<String, Object>? answer;
    var done = false;
    harness.callbacks.onCallback(name, variables).then((value) {
      answer = value;
      done = true;
    });
    for (var i = 0; i < 20 && !done; i++) {
      await tester.pump(const Duration(milliseconds: 50));
    }
    expect(done, isTrue, reason: '$name was never answered');
    return answer;
  }

  String date(WidgetTester tester, int seconds) => OmiDateFormat.of(tester.element(find.byType(Navigator)))
      .date(DateTime.fromMillisecondsSinceEpoch(seconds * 1000));

  final nativeFlow = find.byType(CancelSubscriptionFlow);
  final superwallScreen = find.text('superwall cancel screen');

  testWidgets('a reader Superwall has no screen for gets the app\'s own cancel flow', (tester) async {
    await open(tester, _paid(), shows: false);
    await tester.pumpAndSettle();
    expect(nativeFlow, findsOneWidget);
    expect(superwallScreen, findsNothing);
    expect(await events(tester, 'Superwall Paywall Fallback'), isEmpty);
  });

  testWidgets('the Superwall screen replaces the app\'s flow and starts the flow once it is on screen', (tester) async {
    final harness = await open(tester, _paid(), present: false);
    expect(superwallScreen, findsOneWidget);
    expect(nativeFlow, findsNothing);
    expect(await events(tester, 'Subscription Cancel Flow Started'), isEmpty);

    harness.callbacks.onPresent();
    harness.callbacks.onPresent();
    await tester.pump();
    expect(await events(tester, 'Subscription Cancel Flow Started'), hasLength(1));
  });

  for (final (label, fail, reason) in <(String, void Function(_Harness), String)>[
    ('skips the placement', (h) => h.callbacks.onSkip(), 'skipped'),
    ('fails to load', (h) => h.callbacks.onError(), 'error'),
  ]) {
    testWidgets('when Superwall $label, the app\'s own flow opens so cancelling stays reachable', (tester) async {
      final harness = await open(tester, _paid(), present: false);
      fail(harness);
      await tester.pumpAndSettle();
      expect(nativeFlow, findsOneWidget);
      expect(superwallScreen, findsNothing);
      expect((await events(tester, 'Superwall Paywall Fallback')).single, {'reason': reason});
      expect(await events(tester, 'Subscription Cancel Flow Started'), hasLength(1), reason: 'the native flow');
    });
  }

  testWidgets('a screen that never loads gives way to the app\'s own flow', (tester) async {
    await open(tester, _paid(), present: false, loadTimeout: const Duration(seconds: 2));
    await tester.pump(const Duration(seconds: 2));
    await tester.pumpAndSettle();
    expect(nativeFlow, findsOneWidget);
    expect((await events(tester, 'Superwall Paywall Fallback')).single, {'reason': 'timeout'});
  });

  testWidgets('a shown screen is never replaced by a late skip, error or timeout', (tester) async {
    final harness = await open(tester, _paid(), loadTimeout: const Duration(seconds: 2));
    harness.callbacks.onSkip();
    harness.callbacks.onError();
    await tester.pump(const Duration(seconds: 3));
    expect(superwallScreen, findsOneWidget);
    expect(nativeFlow, findsNothing);
    expect(await events(tester, 'Superwall Paywall Fallback'), isEmpty);
  });

  testWidgets('leaving with the screen\'s back button records the abandon and opens nothing else', (tester) async {
    final harness = await open(tester, _paid());
    expect(await ask(tester, harness, SuperwallCancelPage.reasonCallback, {'reason': 'battery_drain'}), isEmpty);
    harness.callbacks.onClosed();
    await tester.pumpAndSettle();
    expect(harness.result, isFalse);
    expect(nativeFlow, findsNothing);
    expect((await events(tester, 'Subscription Cancel Reason Selected')).single, {'reason': 'battery_drain'});
    expect((await events(tester, 'Subscription Cancel Abandoned')).single, {'step': 1, 'reason': 'battery_drain'});
    expect(harness.usage.cancels, isEmpty);
  });

  testWidgets('a reason the app does not know and a callback it does not know are refused', (tester) async {
    final harness = await open(tester, _paid());
    expect(await ask(tester, harness, SuperwallCancelPage.reasonCallback, {'reason': 'free_forever'}), isNull);
    expect(await ask(tester, harness, 'omi_cancel_set_price', {'amount': 1}), isNull);
    expect(await ask(tester, harness, SuperwallCancelPage.confirmCallback), isNull, reason: 'no reason picked');
    expect(await events(tester, 'Subscription Cancel Reason Selected'), isEmpty);
    expect(harness.usage.cancels, isEmpty);
    expect(superwallScreen, findsOneWidget);
  });

  testWidgets('Check My Omi opens device settings and records the tap', (tester) async {
    final harness = await open(tester, _paid());
    await ask(tester, harness, SuperwallCancelPage.reasonCallback, {'reason': 'audio_quality'});
    expect(await ask(tester, harness, SuperwallCancelPage.checkDeviceCallback), isEmpty);
    await tester.pumpAndSettle();
    expect(find.text('device settings'), findsOneWidget);
    expect((await events(tester, 'Subscription Cancel Help Tapped')).single, {'reason': 'audio_quality'});
  });

  testWidgets('iOS keeps the cancel screen on stage under device settings, so its step and reason survive',
      (tester) async {
    final harness = await open(tester, _paid());
    final screen = tester.element(superwallScreen);
    await ask(tester, harness, SuperwallCancelPage.reasonCallback, {'reason': 'audio_quality'});
    await ask(tester, harness, SuperwallCancelPage.checkDeviceCallback);
    await tester.pumpAndSettle();
    final settings = find.text('device settings');
    expect(settings, findsOneWidget);
    // Flutter detaches a platform view on an offstage route. Superwall then loads the screen again.
    expect(superwallScreen, findsOneWidget);
    expect(superwallScreen.hitTestable(), findsNothing);

    Navigator.of(tester.element(settings)).pop();
    await tester.pumpAndSettle();
    expect(tester.element(superwallScreen), same(screen));
  }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

  testWidgets('control: the screen is told there is no offer, and the exposure is recorded', (tester) async {
    final harness = await open(tester, _trial());
    expect(await ask(tester, harness, SuperwallCancelPage.offerCallback, {'reason': 'other'}), {'offer': 'none'});
    expect(harness.asked, ['offer:other']);
    expect(exposures, [('cancel-flow-offer', 'control')]);
    expect((await events(tester, 'Subscription Cancel Offer Shown')).single,
        {'arm': 'control', 'offer': 'none', 'reason': 'other'});
    expect(await ask(tester, harness, SuperwallCancelPage.acceptCallback), isNull, reason: 'nothing to take');
    expect(harness.asked, ['offer:other']);
  });

  for (final accept in [false, true]) {
    testWidgets('paid step owns the only offer, ignores duplicate callbacks (accept=$accept)', (tester) async {
      var claims = 0;
      final harness = await open(tester, paidSubscription(),
          loadPaid: () async => paidQuote(yearly: true),
          acceptPaid: (id) async {
            expect(id, 'sandbox_quote');
            claims++;
            return true;
          })
        ..live = _halfOff;
      expect(await ask(tester, harness, SuperwallCancelPage.offerCallback, {'reason': 'other'}), {'offer': 'none'});
      final answer = harness.callbacks.onCallback(SuperwallCancelPage.confirmCallback, {'reason': 'other'});
      expect(await harness.callbacks.onCallback(SuperwallCancelPage.confirmCallback, {'reason': 'other'}), isNull);
      await tester.pumpAndSettle();
      expect(harness.asked, ['offer:other']);
      expect(exposures, [('cancel-paid-renewal', 'offer')]);
      expect((await events(tester, 'Subscription Cancel Offer Shown')).single,
          {'arm': 'offer', 'offer': 'paid_year_half', 'reason': 'other'});
      expect(harness.usage.cancels, isEmpty);
      await tester.tap(find.byKey(ValueKey(accept ? 'cancel_paid_offer_accept' : 'cancel_paid_offer_cancel')));
      await tester.pumpAndSettle();
      expect(await answer, isEmpty);
      expect(harness.result, !accept);
      expect(claims, accept ? 1 : 0);
      expect(harness.usage.refreshes, accept ? 1 : 0);
      expect(harness.usage.cancels.length, accept ? 0 : 1);
    });
  }

  testWidgets('control preserves the live stay offer and direct cancellation', (tester) async {
    final harness = await open(tester, paidSubscription(), loadPaid: () async => paidControl)
      ..live = _halfOff;
    final answer = await ask(tester, harness, SuperwallCancelPage.offerCallback, {'reason': 'other'});
    expect(answer?['offer'], 'retention');
    expect(exposures, [('cancel-paid-renewal', 'control'), ('cancel-flow-offer', 'control')]);
    await ask(tester, harness, SuperwallCancelPage.confirmCallback);
    await tester.pumpAndSettle();
    expect(harness.result, isTrue);
    expect(harness.usage.cancels, [('other', null)]);
  });

  testWidgets('confirm never waits for a late paid quote and blocks duplicate callbacks', (tester) async {
    final gate = Completer<wire.GeneratedPaidRenewalOfferResponse>();
    final harness = await open(tester, paidSubscription(), loadPaid: () => gate.future)
      ..live = _halfOff;
    final lookup = harness.callbacks.onCallback(SuperwallCancelPage.offerCallback, {'reason': 'other'});
    final confirm = harness.callbacks.onCallback(SuperwallCancelPage.confirmCallback, {'details': '  my reason  '});
    expect(await harness.callbacks.onCallback(SuperwallCancelPage.confirmCallback, null), isNull);
    await tester.pump();
    expect(harness.usage.cancels, [('other', 'my reason')]);
    gate.complete(paidQuote());
    await tester.pumpAndSettle();
    expect(await lookup, {'offer': 'none'});
    expect(exposures, isEmpty);
    expect(await confirm, isEmpty);
    expect(harness.usage.cancels, [('other', 'my reason')]);
  });

  testWidgets('leaving before the offer callback does not count the prefetched quote', (tester) async {
    var reads = 0;
    final harness = await open(tester, paidSubscription(), loadPaid: () async {
      reads++;
      return paidQuote();
    });
    harness.callbacks.onClosed();
    await tester.pumpAndSettle();
    expect(reads, 1);
    expect(exposures, isEmpty);
    expect(await events(tester, 'Subscription Cancel Offer Shown'), isEmpty);
  });

  testWidgets('older decisions cannot take over a newer step or report an exposure', (tester) async {
    final first = Completer<wire.GeneratedPaidRenewalOfferResponse>();
    var reads = 0;
    final harness = await open(tester, paidSubscription(), loadPaid: () {
      reads++;
      return first.future;
    })
      ..test = null;
    expect(reads, 1);
    final old = harness.callbacks.onCallback(SuperwallCancelPage.offerCallback, {'reason': 'other'});
    final current = harness.callbacks.onCallback(SuperwallCancelPage.offerCallback, {'reason': 'battery_drain'});
    first.complete(paidControl);
    await tester.pump();
    expect(reads, 1);
    expect(await current, {'offer': 'none'});
    expect(await old, {'offer': 'none'});
    expect(exposures, [('cancel-paid-renewal', 'control')]);
    await ask(tester, harness, SuperwallCancelPage.confirmCallback);
    await tester.pumpAndSettle();
    expect(harness.usage.cancels, [('battery_drain', null)]);
  });

  group('longer trial', () {
    final end = _at(const Duration(days: 28));
    final longer = wire.GeneratedCancelFlowOfferResponse(
      experiment: 'cancel-trial-extension',
      arm: 'extend_offer',
      offer: 'trial_to_30',
      group: 'yearly_trial',
      trialEnd: end,
      renewalAmount: 26991,
      chargeDate: end,
      currency: 'usd',
    );
    final step = find.byType(CancelTrialOfferStep);

    Future<(_Harness, Future<Map<String, Object>?>)> openStep(WidgetTester tester) async {
      final harness = await open(tester, _trial())
        ..test = longer;
      expect(await ask(tester, harness, SuperwallCancelPage.offerCallback, {'reason': 'other'}), {'offer': 'none'});
      expect(exposures, [('cancel-trial-extension', 'offer')]);
      final answer = harness.callbacks.onCallback(SuperwallCancelPage.confirmCallback, {'reason': 'other'});
      await tester.pumpAndSettle();
      expect(step, findsOneWidget);
      expect(find.textContaining(r'$269.91'), findsOneWidget);
      expect(harness.usage.cancels, isEmpty);
      return (harness, answer);
    }

    testWidgets('Cancel Subscription opens it, and taking it closes the whole flow', (tester) async {
      final (harness, answer) = await openStep(tester);
      harness.acceptOk = false;
      await tester.tap(find.byKey(const ValueKey('cancel_trial_offer_accept')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('cancel_trial_offer_error')), findsOneWidget);
      harness.acceptOk = true;
      await tester.tap(find.byKey(const ValueKey('cancel_trial_offer_accept')));
      await tester.pumpAndSettle();
      expect(await answer, isEmpty);
      expect(harness.asked, ['offer:other', 'accept:other', 'accept:other']);
      expect(harness.result, isFalse);
      expect(harness.usage.cancels, isEmpty);
      expect(superwallScreen, findsNothing);
      expect(step, findsNothing);
    });

    testWidgets('cancelling from it cancels and closes the whole flow', (tester) async {
      final (harness, answer) = await openStep(tester);
      await tester.tap(find.byKey(const ValueKey('cancel_trial_offer_cancel')));
      await tester.pumpAndSettle();
      expect(await answer, isEmpty);
      expect(harness.usage.cancels, [('other', null)]);
      expect(harness.result, isTrue);
      expect(superwallScreen, findsNothing);
    });

    testWidgets('back returns to the Superwall screen with nothing changed', (tester) async {
      final (harness, answer) = await openStep(tester);
      Navigator.of(tester.element(step)).pop();
      await tester.pumpAndSettle();
      expect(await answer, {'dismissed': true});
      expect(superwallScreen, findsOneWidget);
      expect(harness.result, 'open');
      expect(harness.usage.cancels, isEmpty);
    });

    testWidgets('control cancels at once', (tester) async {
      final harness = await open(tester, _trial())
        ..test =
            const wire.GeneratedCancelFlowOfferResponse(experiment: 'cancel-trial-extension', arm: 'extend_control');
      await ask(tester, harness, SuperwallCancelPage.offerCallback, {'reason': 'other'});
      expect(exposures, [('cancel-trial-extension', 'control')]);
      expect(await ask(tester, harness, SuperwallCancelPage.confirmCallback, {'reason': 'other'}), isEmpty);
      expect(harness.usage.cancels, [('other', null)]);
      expect(step, findsNothing);
    });
  });

  testWidgets('no answer from the server shows no offer and records nothing', (tester) async {
    final harness = await open(tester, _trial())
      ..test = null;
    expect(await ask(tester, harness, SuperwallCancelPage.offerCallback, {'reason': 'other'}), {'offer': 'none'});
    expect(exposures, isEmpty);
    expect(await events(tester, 'Subscription Cancel Offer Shown'), isEmpty);
  });

  testWidgets('yearly offer: the screen gets the server\'s terms as text; taking it asks first, then applies it',
      (tester) async {
    final sub = _trial();
    final harness = await open(tester, sub)
      ..test = _yearlyOffer(sub.trialEnd!);
    final l10n = AppLocalizations.of(tester.element(superwallScreen));

    expect(await ask(tester, harness, SuperwallCancelPage.offerCallback, {'reason': 'too_expensive'}), {
      'offer': 'yearly_first_year_199',
      'group': 'monthly_trial',
      'price_per_month': r'US$16.58',
      'amount': r'US$199.00',
      'renewal': r'US$269.91',
      'charge_date': date(tester, sub.trialEnd!),
    });
    expect(exposures, [('cancel-flow-offer', 'offer')]);
    expect((await events(tester, 'Subscription Cancel Offer Shown')).single,
        {'arm': 'offer', 'offer': 'yearly_first_year_199', 'reason': 'too_expensive'});

    // App Review 3.1.2: the app's own question leads with the amount billed. Saying no changes nothing.
    var answer = harness.callbacks.onCallback(SuperwallCancelPage.acceptCallback, null);
    await tester.pumpAndSettle();
    expect(find.text(l10n.cancelOfferConfirmTitle(r'US$199.00', date(tester, sub.trialEnd!))), findsOneWidget);
    await tester.tap(find.text(l10n.cancel));
    await tester.pumpAndSettle();
    expect(await answer, {'dismissed': true});
    expect(harness.asked, ['offer:too_expensive']);
    expect(superwallScreen, findsOneWidget);

    answer = harness.callbacks.onCallback(SuperwallCancelPage.acceptCallback, null);
    await tester.pumpAndSettle();
    await tester.tap(find.text(l10n.yearlySwitchTitle).last);
    await tester.pumpAndSettle();
    expect(await answer, isEmpty);
    expect(harness.asked, ['offer:too_expensive', 'accept:too_expensive']);
    expect(harness.usage.refreshes, 1);
    expect(harness.result, isFalse, reason: 'the subscription stays');
    expect(harness.usage.cancels, isEmpty);
    expect((await events(tester, 'Subscription Cancel Offer Accepted')).single,
        {'offer': 'yearly_first_year_199', 'outcome': 'applied'});
    expect(await events(tester, 'Subscription Cancel Abandoned'), isEmpty);
    expect(harness.usage.catalogLoads, 1);
  });

  testWidgets('an offer the server fails to apply leaves the screen open and says failed', (tester) async {
    final sub = _trial();
    final harness = await open(tester, sub)
      ..test = wire.GeneratedCancelFlowOfferResponse(
        experiment: 'cancel-flow-offer',
        arm: 'offer',
        offer: 'trial_extension',
        group: 'monthly_trial',
        extensionDays: 14,
        trialEnd: sub.trialEnd! + 14 * 86400,
      )
      ..acceptOk = false;
    expect(await ask(tester, harness, SuperwallCancelPage.offerCallback, {'reason': 'not_using_enough'}), {
      'offer': 'trial_extension',
      'group': 'monthly_trial',
      'days': 14,
      'trial_end_date': date(tester, sub.trialEnd! + 14 * 86400),
    });
    expect(await ask(tester, harness, SuperwallCancelPage.acceptCallback), isNull);
    expect(harness.asked, ['offer:not_using_enough', 'accept:not_using_enough']);
    expect(superwallScreen, findsOneWidget);
    expect(harness.result, 'open');
    expect((await events(tester, 'Subscription Cancel Offer Accepted')).single,
        {'offer': 'trial_extension', 'outcome': 'failed'});
  });

  testWidgets('paid monthly: the live 50% offer wins, with its price from the server', (tester) async {
    final harness = await open(tester, _paid())
      ..live = _halfOff;
    expect(await ask(tester, harness, SuperwallCancelPage.offerCallback, {'reason': 'too_expensive'}),
        {'offer': 'retention', 'price_per_month': r'US$14.99', 'months': 3, 'percent_off': 50});
    expect((await events(tester, 'Retention Offer Shown')).single, {'reason': 'too_expensive', 'percent_off': 50});

    expect(await ask(tester, harness, SuperwallCancelPage.acceptCallback), isEmpty);
    expect(harness.asked, ['offer:too_expensive', 'accept']);
    expect(harness.result, isFalse);
    expect((await events(tester, 'Retention Offer Accepted')).single, {'reason': 'too_expensive', 'percent_off': 50});
  });

  testWidgets('Keep closes the flow with the subscription untouched', (tester) async {
    final harness = await open(tester, _trial());
    await ask(tester, harness, SuperwallCancelPage.reasonCallback, {'reason': 'other'});
    expect(await ask(tester, harness, SuperwallCancelPage.keepCallback), isEmpty);
    await tester.pumpAndSettle();
    expect(harness.result, isFalse);
    expect(harness.usage.cancels, isEmpty);
    expect((await events(tester, 'Subscription Cancel Kept Plan')).single,
        {'step': 3, 'reason': 'other', 'trial_notice': 1});
  });

  testWidgets('Cancel sends the reason and the note to our server and closes as cancelled', (tester) async {
    final harness = await open(tester, _paid());
    await ask(tester, harness, SuperwallCancelPage.reasonCallback, {'reason': 'missing_features'});
    expect(
      await ask(tester, harness, SuperwallCancelPage.confirmCallback,
          {'reason': 'missing_features', 'details': '  no Android widget  '}),
      isEmpty,
    );
    await tester.pumpAndSettle();
    expect(harness.usage.cancels, [('missing_features', 'no Android widget')]);
    expect(harness.result, isTrue);
    expect((await events(tester, 'Subscription Cancel Confirmed')).single,
        {'reason': 'missing_features', 'has_details': true});
    expect(await events(tester, 'Subscription Cancel Abandoned'), isEmpty);
  });

  testWidgets('a cancel our server refuses keeps the screen open so the reader can try again', (tester) async {
    final harness = await open(tester, _paid());
    harness.usage.cancelOk = false;
    expect(await ask(tester, harness, SuperwallCancelPage.confirmCallback, {'reason': 'other'}), isNull);
    expect(superwallScreen, findsOneWidget);
    expect(harness.result, 'open');

    harness.usage.cancelOk = true;
    expect(await ask(tester, harness, SuperwallCancelPage.confirmCallback, {'reason': 'other'}), isEmpty);
    await tester.pumpAndSettle();
    expect(harness.usage.cancels, [('other', null), ('other', null)]);
    expect(harness.result, isTrue);
  });
}
