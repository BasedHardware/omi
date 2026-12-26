import 'dart:async';

import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/models/new_owner_offer.dart';
import 'package:omi/models/paywall_decline_offer.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/new_owner_offer_sheet.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/pages/paywall/trial_upsell_sheet.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/experiments/paywall_decline_experiment.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

import '../helpers/render_shells.dart';

// A free reader who backs out of the yearly checkout gets the arm the server assigned: the shipped
// monthly sheet (control), the yearly plan with 30 days free, or the first year at the new-owner price.
// No arm, a failed read or an answer this build cannot show is the shipped sheet with no exposure.
// Run with --dart-define=OMI_RENDER_OUTPUT=<dir> to write the arm screenshots.

const _offer = PaywallOffer(
  tierId: 'unlimited_v2',
  monthly: PaywallPrice(priceId: 'price_month', interval: 'month', amountMinor: 2999, currency: 'usd'),
  yearly: PaywallPrice(priceId: 'price_year', interval: 'year', amountMinor: 26991, currency: 'usd'),
);

final _now = DateTime(2026, 12, 9, 10);

NewOwnerOffer _window(NewOwnerOfferState state, {DateTime? expiresAt}) => NewOwnerOffer(
      state: state,
      expiresAt: expiresAt ?? DateTime(2026, 12, 16, 10),
      regularAmountMinor: 26991,
      offerAmountMinor: 19900,
      currency: 'usd',
      promotionCode: 'new_owner_offer',
      priceId: 'price_year',
    );

const _control = PaywallDeclineOffer(arm: PaywallDeclineArm.control);
const _longTrial = PaywallDeclineOffer(arm: PaywallDeclineArm.longTrial, trialDays: 30);
final _firstYear =
    PaywallDeclineOffer(arm: PaywallDeclineArm.firstYear, newOwnerOffer: _window(NewOwnerOfferState.available));

UserSubscriptionResponse _free() => UserSubscriptionResponse(
      trialEligible: true,
      subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 18000,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
      showSubscriptionUi: true,
    );

class _Usage extends UsageProvider {
  _Usage() {
    debugSetSubscription(_free());
  }

  @override
  Future<void> fetchSubscription({bool fresh = false}) async => debugSetSubscription(_free());
}

class _Auth extends AuthenticationProvider {
  _Auth() : super(initializeListeners: false);
}

class _Events implements AnalyticsAdapter {
  final events = <(String, Map<String, Object>)>[];

  List<String> named(String prefix) => [
        for (final (name, _) in events)
          if (name.startsWith(prefix)) name
      ];

  @override
  bool get isInitialized => true;
  @override
  Future<void> init() async {}
  @override
  void identify({required String userId, Map<String, Object>? userProperties}) {}
  @override
  void alias({required String newUserId}) {}
  @override
  void track({required String eventName, Map<String, Object>? properties}) =>
      events.add((eventName, properties ?? const {}));
  @override
  void setInteractionContext({String? screenName, required String target}) {}
  @override
  void registerSuperProperties(Map<String, Object> properties) {}
  @override
  void enable() {}
  @override
  void disable() {}
  @override
  void reset() {}
}

class _Run {
  Object? closed = 'still open';
  int asked = 0;
  int confirmed = 0;
  final yearlyCheckouts = <PaywallPrice>[];
  final newOwnerCheckouts = <NewOwnerOffer>[];
}

/// Opens the trial page; its yearly checkout comes back cancelled, then [after] for any later checkout.
Future<_Run> _open(
  WidgetTester tester, {
  PaywallDeclineOffer? answer,
  Future<PaywallDeclineOffer?>? pendingAnswer,
  Future<NewOwnerOffer?> Function()? confirmShown,
  PaywallDeclineOffer? recoveredAnswer,
  Clock? offerClock,
  PaywallCheckoutOutcome after = PaywallCheckoutOutcome.purchased,
  Brightness brightness = Brightness.light,
}) async {
  final run = _Run();
  final outcomes = [PaywallCheckoutOutcome.cancelled];
  await pumpRenderApp(
    tester,
    Builder(
      builder: (context) => Scaffold(
        body: Center(
          child: TextButton(
            onPressed: () async {
              run.closed = await Navigator.of(context).push(
                MaterialPageRoute<bool>(
                  builder: (_) => TrialPaywallPage(
                    source: 'settings',
                    offer: _offer,
                    now: _now,
                    clock: offerClock ?? Clock.fixed(_now),
                    declineOffer: () async {
                      if (++run.asked > 1) return recoveredAnswer;
                      if (pendingAnswer != null) return pendingAnswer;
                      return answer;
                    },
                    confirmDeclineOfferShown: () async {
                      run.confirmed++;
                      if (confirmShown != null) return confirmShown();
                      return _window(NewOwnerOfferState.open);
                    },
                    checkout: (context, price, tierId) async {
                      run.yearlyCheckouts.add(price);
                      return outcomes.isEmpty ? after : outcomes.removeAt(0);
                    },
                    newOwnerCheckout: (context, offer) async {
                      run.newOwnerCheckouts.add(offer);
                      return after;
                    },
                  ),
                ),
              );
            },
            child: const Text('open'),
          ),
        ),
      ),
    ),
    brightness: brightness,
    includeDefaultProviders: false,
    providers: [
      ChangeNotifierProvider<UsageProvider>.value(value: _Usage()),
      ChangeNotifierProvider<AuthenticationProvider>.value(value: _Auth()),
    ],
  );
  await tester.tap(find.text('open'));
  await tester.pumpAndSettle();
  await tester.tap(find.byKey(const Key('trial_paywall_cta')));
  if (pendingAnswer != null) {
    await tester.pump();
  } else if (confirmShown != null) {
    await settleRenderFrames(tester);
  } else {
    await tester.pumpAndSettle();
  }
  return run;
}

void main() {
  late _Events analytics;
  late List<String> exposed;
  late ValueNotifier<String?> identity;
  const uid = 'decline-reader';

  setUpAll(loadFonts);

  setUp(() async {
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({'uid': uid});
    await SharedPreferencesUtil.init();
    analytics = _Events();
    AnalyticsManager.configure(analytics);
    await AnalyticsManager.init();
    exposed = [];
    identity = ValueNotifier(uid);
    PaywallDeclineExperiment.debugIdentity = identity;
    PaywallDeclineExperiment.debugRecordExposure = (key, variant) {
      expect(key, 'paywall-decline-offer');
      exposed.add(variant);
      return true;
    };
  });

  tearDown(() {
    PaywallDeclineExperiment.resetForTesting();
    identity.dispose();
    AnalyticsManager.resetForTesting();
  });

  Future<List<String>> exposures(WidgetTester tester) async => exposed;

  Future<List<String>> declineEvents(WidgetTester tester) async {
    await tester.runAsync(() => AnalyticsManager.flushPending(force: true));
    return analytics.named('Paywall Decline Offer');
  }

  testWidgets('control: the shipped monthly sheet, with its exposure', (tester) async {
    final run = await _open(tester, answer: _control);
    expect(run.asked, 1);
    expect(find.byKey(const Key('trial_paywall_monthly_offer_accept')), findsOneWidget);
    await captureRenderFrame(tester, 'paywall-decline-a-control');

    await tester.tap(find.byKey(const Key('trial_paywall_monthly_offer_decline')));
    await tester.pumpAndSettle();
    expect(await exposures(tester), ['control']);
    expect(await declineEvents(tester), ['Paywall Decline Offer Shown', 'Paywall Decline Offer Dismissed']);
    expect(analytics.named('Paywall Monthly Fallback'),
        ['Paywall Monthly Fallback Shown', 'Paywall Monthly Fallback Dismissed']);
    expect(PaywallDeclineExperiment.takeArmOfferShown(), isFalse, reason: 'control keeps the downsell after it');
  });

  testWidgets('not in the test: the shipped monthly sheet and no exposure', (tester) async {
    await _open(tester, answer: const PaywallDeclineOffer());
    expect(find.byKey(const Key('trial_paywall_monthly_offer_accept')), findsOneWidget);
    expect(await exposures(tester), isEmpty);
    expect(await declineEvents(tester), isEmpty);
  });

  testWidgets('a failed read is the shipped monthly sheet and no exposure', (tester) async {
    await _open(tester, answer: null);
    expect(find.byKey(const Key('trial_paywall_monthly_offer_accept')), findsOneWidget);
    expect(await exposures(tester), isEmpty);
  });

  testWidgets('a timed-out assignment falls back and a late first-year answer confirms nothing', (tester) async {
    final assignment = Completer<PaywallDeclineOffer?>();
    final run = await _open(tester, pendingAnswer: assignment.future);
    expect(run.asked, 1);
    expect(find.byType(NewOwnerOfferSheet), findsNothing);
    expect(run.confirmed, 0);
    await tester.pump(const Duration(seconds: 3));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('trial_paywall_monthly_offer_accept')), findsOneWidget);

    assignment.complete(_firstYear);
    await tester.pumpAndSettle();
    expect(find.byType(NewOwnerOfferSheet), findsNothing);
    expect(run.confirmed, 0);
    expect(exposed, isEmpty);
  });

  testWidgets('an exposure waits for the signed-in reader to settle', (tester) async {
    identity.value = null;
    await _open(tester, answer: _control);
    expect(find.byKey(const Key('trial_paywall_monthly_offer_accept')), findsOneWidget);
    expect(exposed, isEmpty);

    identity.value = uid;
    expect(exposed, ['control']);
    PaywallDeclineExperiment.recordExposure(uid, PaywallDeclineArm.control);
    expect(exposed, ['control']);
  });

  test('opting out drops an exposure that was waiting for identity', () async {
    identity.value = null;
    PaywallDeclineExperiment.recordExposure(uid, PaywallDeclineArm.control);
    await AnalyticsManager().optOutTracking();
    AnalyticsManager().optInTracking();
    identity.value = uid;
    expect(exposed, isEmpty);
  });

  test('an exposure can be retried if analytics declined it', () {
    var attempts = 0;
    PaywallDeclineExperiment.debugRecordExposure = (key, variant) => ++attempts > 1;
    for (var i = 0; i < 3; i++) {
      PaywallDeclineExperiment.recordExposure(uid, PaywallDeclineArm.control);
    }
    expect(attempts, 2);
  });

  testWidgets('long trial: the yearly plan with 30 days free, bought through the yearly checkout', (tester) async {
    final run = await _open(tester, answer: _longTrial);
    expect(find.byType(TrialUpsellContent), findsOneWidget);
    expect(find.byKey(const Key('trial_paywall_monthly_offer_accept')), findsNothing, reason: 'replaces monthly');
    await captureRenderFrame(tester, 'paywall-decline-b-long-trial');

    await tester.tap(find.byKey(const Key('trial_upsell_claim')));
    await tester.pumpAndSettle();
    expect(run.yearlyCheckouts, [_offer.yearly, _offer.yearly]);
    expect(run.closed, isTrue, reason: 'a purchase closes the paywall');
    expect(await exposures(tester), ['long_trial']);
    expect(await declineEvents(tester), ['Paywall Decline Offer Shown', 'Paywall Decline Offer Accepted']);
    expect(analytics.named('Trial Upsell'), isEmpty, reason: 'the downsell events stay the downsell\'s');
    expect(analytics.named('Paywall Monthly Fallback'), isEmpty);
  });

  testWidgets('long trial: a checkout whose account left is not counted', (tester) async {
    final run = await _open(tester, answer: _longTrial, after: PaywallCheckoutOutcome.accountLeft);
    await tester.tap(find.byKey(const Key('trial_upsell_claim')));
    await tester.pumpAndSettle();
    // The sheet stays; closing it hands the page the checkout's outcome.
    await tester.tap(find.byKey(const Key('trial_upsell_decline')));
    await tester.pumpAndSettle();
    expect(run.closed, 'still open');
    expect(await declineEvents(tester), ['Paywall Decline Offer Shown']);
  });

  testWidgets('long trial declined: the onboarding downsell does not follow it', (tester) async {
    await _open(tester, answer: _longTrial);
    await tester.tap(find.byKey(const Key('trial_upsell_decline')));
    await tester.pumpAndSettle();
    expect(await declineEvents(tester), ['Paywall Decline Offer Shown', 'Paywall Decline Offer Dismissed']);
    expect(PaywallDeclineExperiment.takeArmOfferShown(), isTrue);
    expect(PaywallDeclineExperiment.takeArmOfferShown(), isFalse, reason: 'consumed once');
  });

  testWidgets('first year: the new-owner sheet and its own checkout', (tester) async {
    final run = await _open(
      tester,
      answer: _firstYear,
      confirmShown: () async {
        expect(find.byType(NewOwnerOfferSheet), findsOneWidget);
        return _window(NewOwnerOfferState.open);
      },
    );
    expect(run.confirmed, 1);
    expect(find.byType(NewOwnerOfferSheet), findsOneWidget);
    expect(find.byKey(const Key('new_owner_offer_price')), findsOneWidget);
    await captureRenderFrame(tester, 'paywall-decline-c-first-year-199');

    await tester.tap(find.byKey(const Key('new_owner_offer_accept')));
    await tester.pumpAndSettle();
    expect(run.newOwnerCheckouts.single.promotionCode, 'new_owner_offer');
    expect(run.yearlyCheckouts, [_offer.yearly], reason: 'only the first yearly checkout');
    expect(run.closed, isTrue);
    expect(await exposures(tester), ['first_year_199']);
    expect(await declineEvents(tester), ['Paywall Decline Offer Shown', 'Paywall Decline Offer Accepted']);
  });

  testWidgets('first-year Claim waits for confirmation and a thrown confirmation falls back', (tester) async {
    final confirmation = Completer<NewOwnerOffer?>();
    final run = await _open(tester, answer: _firstYear, confirmShown: () => confirmation.future);
    final claim = find.byKey(const Key('new_owner_offer_accept'));
    expect(tester.widget<OmiButton>(claim).onPressed, isNull);
    expect(tester.widget<OmiButton>(claim).isLoading, isTrue);
    expect(find.descendant(of: claim, matching: find.byType(OmiSpinner)), findsOneWidget);
    await captureRenderFrame(tester, 'paywall-decline-confirmation-pending');
    await tester.tap(claim);
    expect(run.newOwnerCheckouts, isEmpty);

    confirmation.completeError(StateError('confirmation failed'));
    await tester.pumpAndSettle();
    expect(run.asked, 2);
    expect(run.confirmed, 1);
    expect(find.byType(NewOwnerOfferSheet), findsNothing);
    expect(await declineEvents(tester), ['Paywall Decline Offer Shown', 'Paywall Decline Offer Dismissed']);
    await captureRenderFrame(tester, 'paywall-decline-confirmation-monthly-fallback');

    await tester.tap(find.byKey(const Key('trial_paywall_monthly_offer_accept')));
    await tester.pumpAndSettle();
    expect(run.yearlyCheckouts, [_offer.yearly, _offer.monthly]);
    expect(run.newOwnerCheckouts, isEmpty);
    expect(run.closed, isTrue);
  });

  testWidgets('a timed-out confirmation recovers a first-year window already opened by the server', (tester) async {
    final confirmation = Completer<NewOwnerOffer?>();
    final openOffer = _window(NewOwnerOfferState.open);
    final run = await _open(
      tester,
      answer: _firstYear,
      confirmShown: () => confirmation.future,
      recoveredAnswer: PaywallDeclineOffer(arm: PaywallDeclineArm.firstYear, newOwnerOffer: openOffer),
    );
    final claim = find.byKey(const Key('new_owner_offer_accept'));
    expect(tester.widget<OmiButton>(claim).onPressed, isNull);

    await tester.pump(const Duration(seconds: 4));
    await tester.pumpAndSettle();
    expect(run.asked, 2);
    expect(run.confirmed, 1);
    expect(tester.widget<OmiButton>(claim).onPressed, isNotNull);
    expect(tester.widget<OmiButton>(claim).isLoading, isFalse);

    await tester.tap(claim);
    await tester.pumpAndSettle();
    expect(run.newOwnerCheckouts, [openOffer]);
    expect(run.closed, isTrue);
    confirmation.complete(openOffer);
    await tester.pumpAndSettle();
    expect(run.newOwnerCheckouts, hasLength(1));
  });

  testWidgets('declining the first-year preview prevents recovery or a replacement sheet', (tester) async {
    final confirmation = Completer<NewOwnerOffer?>();
    final run = await _open(tester, answer: _firstYear, confirmShown: () => confirmation.future);
    await tester.tap(find.byKey(const Key('new_owner_offer_decline')));
    await tester.pumpAndSettle();

    confirmation.complete(null);
    await tester.pumpAndSettle();
    expect(run.asked, 1);
    expect(run.newOwnerCheckouts, isEmpty);
    expect(find.byType(NewOwnerOfferSheet), findsNothing);
    expect(find.byKey(const Key('trial_paywall_monthly_offer_accept')), findsNothing);
  });

  testWidgets('an open first-year window falls back to monthly when it expires on screen', (tester) async {
    final start = tester.binding.clock.now();
    final offerClock = Clock(() => _now.add(tester.binding.clock.now().difference(start)));
    final offer = _window(NewOwnerOfferState.open, expiresAt: _now.add(const Duration(seconds: 5)));
    final run = await _open(
      tester,
      answer: PaywallDeclineOffer(arm: PaywallDeclineArm.firstYear, newOwnerOffer: offer),
      offerClock: offerClock,
    );
    final claim = find.byKey(const Key('new_owner_offer_accept'));
    expect(tester.widget<OmiButton>(claim).onPressed, isNotNull);
    expect(tester.widget<OmiButton>(claim).isLoading, isFalse);

    await tester.pump(offer.expiresAt!.difference(offerClock.now()));
    await tester.pumpAndSettle();
    expect(find.byType(NewOwnerOfferSheet), findsNothing);
    expect(find.byKey(const Key('trial_paywall_monthly_offer_accept')), findsOneWidget);
    expect(run.confirmed, 0);
    expect(run.asked, 1);
    expect(run.newOwnerCheckouts, isEmpty);
  });

  testWidgets('first year after the window closed: still exposed, the shipped monthly sheet', (tester) async {
    await _open(
      tester,
      answer: PaywallDeclineOffer(arm: PaywallDeclineArm.firstYear, newOwnerOffer: _window(NewOwnerOfferState.expired)),
    );
    expect(find.byKey(const Key('trial_paywall_monthly_offer_accept')), findsOneWidget);
    expect(await exposures(tester), ['first_year_199']);
    expect(await declineEvents(tester), isEmpty);
  });

  testWidgets('an arm this build cannot show is the shipped sheet with no exposure', (tester) async {
    await _open(tester, answer: const PaywallDeclineOffer(arm: PaywallDeclineArm.longTrial, trialDays: 14));
    expect(find.byKey(const Key('trial_paywall_monthly_offer_accept')), findsOneWidget);
    expect(await exposures(tester), isEmpty);
  });

  test('the server answer parses, and anything unknown is not in the test', () {
    final parsed = PaywallDeclineOffer.fromJson(const {
      'experiment': 'paywall-decline-offer',
      'arm': 'first_year_199',
      'new_owner_offer': {
        'state': 'open',
        'expires_at': 1765879200,
        'regular_amount': 26991,
        'offer_amount': 19900,
        'currency': 'usd',
        'promotion_code': 'new_owner_offer',
        'price_id': 'price_year',
      },
    });
    expect(parsed.arm, PaywallDeclineArm.firstYear);
    expect(parsed.newOwnerOffer?.state, NewOwnerOfferState.open);
    expect(PaywallDeclineOffer.fromJson(const {'arm': 'long_trial', 'trial_days': 30}).trialDays, 30);
    expect(PaywallDeclineOffer.fromJson(const {'arm': 'half_price'}).arm, isNull);
    expect(PaywallDeclineOffer.fromJson(const {'experiment': 'paywall-decline-offer'}).arm, isNull);
  });

  test('the onboarding downsell sheet keeps its 30 days', () {
    expect(TrialUpsellSheet.trialDays, 30);
  });
}
