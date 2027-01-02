import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/http/api/payment.dart' show checkoutSessionBody, onboardingPaywallTestsFromResponse;
import 'package:omi/backend/schema/gen/payments_wire.g.dart' as wire;
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/experiments/onboarding_paywall_tests.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

import '../helpers/render_shells.dart';

// Test 1 (`paywall-trial-yearly-only`): the server's arm decides which plans carry the 7-day trial.
// Control is today's page. In `yearly_only`, yearly is unchanged; monthly is sold without free days:
// no trial timeline, the price "charged today", a Subscribe button, no "monthly free" sheet after a
// left yearly checkout. Every reader in the test is an exposure under its arm; outside it, none.
// Run with --dart-define=OMI_RENDER_OUTPUT=<dir> to write the arm screenshots (light, English).

const _offer = PaywallOffer(
  tierId: 'unlimited_v2',
  monthly: PaywallPrice(priceId: 'price_month', interval: 'month', amountMinor: 2999, currency: 'usd'),
  yearly: PaywallPrice(priceId: 'price_year', interval: 'year', amountMinor: 26991, currency: 'usd'),
);

UserSubscriptionResponse _subscription() => UserSubscriptionResponse(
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
    debugSetSubscription(_subscription());
  }

  final sessions = <(String, int?, bool)>[];
  Map<String, Object>? submittedOffer;

  @override
  Future<Map<String, dynamic>?> createUserCheckoutSession({
    required String priceId,
    String? promotionCode,
    int? trialDays,
    String? currency,
    Map<String, Object>? trialOffer,
    bool superwallPaywall = false,
  }) async {
    submittedOffer = trialOffer;
    sessions.add((priceId, trialDays, superwallPaywall));
    return null;
  }

  @override
  Future<void> fetchSubscription({bool fresh = false}) async => debugSetSubscription(_subscription());
}

class _Checkout {
  _Checkout(this.outcomes);
  final List<PaywallCheckoutOutcome> outcomes;
  final opened = <PaywallPrice>[];

  Future<PaywallCheckoutOutcome> call(BuildContext context, PaywallPrice price, String tierId) async {
    opened.add(price);
    return outcomes.removeAt(0);
  }
}

class _Events implements AnalyticsAdapter {
  final events = <(String, Map<String, Object>)>[];

  List<Map<String, Object>> get checkouts => [
        for (final (name, properties) in events)
          if (name == 'Paywall Trial Terms Checkout')
            {
              for (final key in const ['arm', 'interval', 'trial', 'outcome'])
                if (properties.containsKey(key)) key: properties[key]!
            },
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

void main() {
  late _Events analytics;
  late List<String> exposures;
  late List<bool> asked;

  setUpAll(loadFonts);

  setUp(() async {
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    analytics = _Events();
    AnalyticsManager.configure(analytics);
    await AnalyticsManager.init();
    exposures = [];
    asked = [];
    TrialTerms.debugRecordExposure = (key, variant) {
      exposures.add('$key=$variant');
      return true;
    };
  });

  tearDown(() {
    AnalyticsManager.resetForTesting();
    OnboardingPaywallTests.debugRead = null;
    TrialTerms.debugRecordExposure = null;
  });

  void serverSays(String? arm, {Completer<void>? hold}) {
    OnboardingPaywallTests.debugRead = ({required bool assign}) async {
      asked.add(assign);
      await hold?.future;
      return OnboardingPaywallArms.fromWire(wire.GeneratedOnboardingPaywallTestsResponse(trialTerms: arm));
    };
  }

  Future<void> open(WidgetTester tester, _Checkout? checkout, {String source = 'onboarding', _Usage? usage}) async {
    await pumpRenderApp(
      tester,
      TrialPaywallPage(source: source, offer: _offer, now: DateTime(2026, 12, 10), checkout: checkout?.call),
      brightness: Brightness.light,
      providers: [ChangeNotifierProvider<UsageProvider>.value(value: usage ?? _Usage())],
    );
    await settleRenderFrames(tester);
  }

  Future<void> chooseMonthly(WidgetTester tester) async {
    final card = find.byKey(const Key('trial_paywall_monthly'));
    final page = find.byWidgetPredicate((w) => w is Scrollable && w.axisDirection == AxisDirection.down);
    await tester.scrollUntilVisible(card, 200, scrollable: page.first);
    await tester.tap(card);
    await settleRenderFrames(tester);
  }

  Future<void> scrollToTop(WidgetTester tester) async {
    final page = find.byWidgetPredicate((w) => w is Scrollable && w.axisDirection == AxisDirection.down);
    tester.state<ScrollableState>(page.first).position.jumpTo(0);
    await settleRenderFrames(tester);
  }

  String terms(WidgetTester tester) => tester.widget<Text>(find.byKey(const Key('trial_paywall_price_terms'))).data!;

  Future<void> tapCta(WidgetTester tester) async {
    await tester.tap(find.byKey(const Key('trial_paywall_cta')));
    await settleRenderFrames(tester, frames: 12);
  }

  testWidgets('the checkout observation uses the dated text actually rendered at the tap', (tester) async {
    serverSays(TrialTerms.control);
    final usage = _Usage();
    await open(tester, null, usage: usage);
    final price = terms(tester);
    final date = tester.widget<Text>(find.byKey(const Key('trial_paywall_first_charge_date'))).data;
    final before = DateTime.now().toUtc();
    await tapCta(tester);
    final body = checkoutSessionBody(priceId: 'price_year', trialDays: 7, trialOffer: usage.submittedOffer);
    expect(usage.sessions, [('price_year', 7, false)]);
    const build = String.fromEnvironment('OMI_BUILD_NUMBER');
    if (!const bool.fromEnvironment('OMI_TRIAL_OFFER_RECORDS') || build.isEmpty) {
      expect(body.containsKey('trial_offer'), isFalse);
      return;
    }
    final offer = body['trial_offer'] as Map<String, Object>;
    final tapped = DateTime.parse(offer['device_reported_tap_at']! as String);
    expect(tapped.isUtc, isTrue);
    expect(tapped.isBefore(before), isFalse);
    expect(tapped.isAfter(DateTime.now().toUtc()), isFalse);
    expect(offer, containsPair('price_terms', price));
    expect(offer, containsPair('first_charge', date));
    expect(offer, containsPair('renewal_terms', 'Cancel anytime. No fees, no penalties.'));
    expect(offer, containsPair('action', 'Try for US\$0.00'));
    expect(offer, containsPair('variant', 'control'));
    expect(offer, containsPair('build', build));
    expect(offer, containsPair('amount_minor', 26991));
    expect(offer, containsPair('currency', 'usd'));
  });

  testWidgets('control: today\'s page on both plans, exposed as control', (tester) async {
    serverSays(TrialTerms.control);
    final checkout = _Checkout([PaywallCheckoutOutcome.purchased]);
    await open(tester, checkout);
    expect(asked, [true], reason: 'the onboarding paywall may enroll');
    expect(exposures, ['paywall-trial-yearly-only=control']);
    expect(terms(tester), '7 days free, then US\$269.91/year');
    await captureRenderFrame(tester, 'test1-control-yearly');

    await chooseMonthly(tester);
    expect(terms(tester), '7 days free, then US\$29.99/month');
    expect(find.text('Try for US\$0.00'), findsOneWidget);
    expect(find.text('Billed monthly'), findsOneWidget);
    await captureRenderFrame(tester, 'test1-control-monthly-plans');
    await scrollToTop(tester);
    expect(find.byKey(const Key('trial_paywall_timeline')), findsOneWidget);
    expect(find.text("Here's how your free trial works."), findsOneWidget);
    await captureRenderFrame(tester, 'test1-control-monthly');

    await tapCta(tester);
    expect(checkout.opened, [_offer.monthly]);
    await tester.runAsync(() => AnalyticsManager.flushPending(force: true));
    expect(analytics.checkouts, [
      {'arm': 'control', 'interval': 'month', 'trial': true, 'outcome': 'purchased'},
    ]);
  });

  testWidgets('yearly_only: yearly keeps its trial, unchanged', (tester) async {
    serverSays(TrialTerms.yearlyOnly);
    await open(tester, _Checkout([]));
    expect(exposures, ['paywall-trial-yearly-only=yearly_only']);
    expect(terms(tester), '7 days free, then US\$269.91/year');
    expect(find.text('Try for US\$0.00'), findsOneWidget);
    expect(find.byKey(const Key('trial_paywall_timeline')), findsOneWidget);
    expect(find.text("Here's how your free trial works."), findsOneWidget);
    await captureRenderFrame(tester, 'test1-yearly-only-yearly');
    final page = find.byWidgetPredicate((w) => w is Scrollable && w.axisDirection == AxisDirection.down);
    await tester.scrollUntilVisible(find.byKey(const Key('trial_paywall_monthly')), 200, scrollable: page.first);
    expect(find.text('No free trial'), findsOneWidget, reason: 'the monthly card says it has none');
    expect(find.text('Billed monthly'), findsNothing);
    await captureRenderFrame(tester, 'test1-yearly-only-yearly-plans');
  });

  testWidgets('yearly_only: monthly is charged today, with no trial timeline and a Subscribe button', (tester) async {
    serverSays(TrialTerms.yearlyOnly);
    final checkout = _Checkout([PaywallCheckoutOutcome.purchased]);
    await open(tester, checkout);
    await chooseMonthly(tester);
    expect(terms(tester), 'US\$29.99/month, charged today');
    expect(find.text('Subscribe'), findsOneWidget);
    expect(find.text('Try for US\$0.00'), findsNothing);
    await captureRenderFrame(tester, 'test1-yearly-only-monthly-plans');
    await scrollToTop(tester);
    expect(find.byKey(const Key('trial_paywall_timeline')), findsNothing);
    expect(find.text("Here's how your free trial works."), findsNothing, reason: 'no trial on the selected plan');
    expect(find.text("Here's what you get with Omi Pro."), findsOneWidget);
    await captureRenderFrame(tester, 'test1-yearly-only-monthly');

    await tapCta(tester);
    expect(checkout.opened, [_offer.monthly]);
    await tester.runAsync(() => AnalyticsManager.flushPending(force: true));
    expect(analytics.checkouts, [
      {'arm': 'yearly_only', 'interval': 'month', 'trial': false, 'outcome': 'purchased'},
    ]);
  });

  testWidgets('yearly_only: a left yearly checkout is not followed by the "monthly free" sheet', (tester) async {
    serverSays(TrialTerms.yearlyOnly);
    final checkout = _Checkout([PaywallCheckoutOutcome.cancelled]);
    await open(tester, checkout);
    await tapCta(tester);
    expect(checkout.opened, [_offer.yearly]);
    expect(find.text('Not ready for a year?'), findsNothing);
    await tester.runAsync(() => AnalyticsManager.flushPending(force: true));
    expect(analytics.checkouts, [
      {'arm': 'yearly_only', 'interval': 'year', 'trial': true, 'outcome': 'cancelled'},
    ]);
  });

  testWidgets('control: a left yearly checkout still offers monthly free, as today', (tester) async {
    serverSays(TrialTerms.control);
    final checkout = _Checkout([PaywallCheckoutOutcome.cancelled]);
    await open(tester, checkout);
    await tapCta(tester);
    expect(find.text('Not ready for a year?'), findsOneWidget);
  });

  for (final arm in <String?>[null, 'tuesday']) {
    testWidgets('outside the test ($arm): today\'s page, no exposure, no test event', (tester) async {
      serverSays(arm);
      final checkout = _Checkout([PaywallCheckoutOutcome.purchased]);
      await open(tester, checkout);
      await chooseMonthly(tester);
      expect(terms(tester), '7 days free, then US\$29.99/month');
      await tapCta(tester);
      expect(exposures, isEmpty);
      await tester.runAsync(() => AnalyticsManager.flushPending(force: true));
      expect(analytics.checkouts, isEmpty);
    });
  }

  testWidgets('a paywall outside onboarding only reads the stored arm', (tester) async {
    serverSays(TrialTerms.yearlyOnly);
    await open(tester, _Checkout([]), source: 'home_next_launch');
    expect(asked, [false]);
    expect(exposures, ['paywall-trial-yearly-only=yearly_only']);
  });

  test('the legacy missing route and a successful empty response keep the original terms', () {
    expect(onboardingPaywallTestsFromResponse(404, '{"detail":"Not Found"}')?.arms,
        isA<wire.GeneratedOnboardingPaywallTestsResponse>());
    final empty = onboardingPaywallTestsFromResponse(200, '{}')!.arms;
    expect(empty.trialTerms, isNull);
    expect(empty.placement, isNull);
    final assigned = onboardingPaywallTestsFromResponse(200, '{"trial_terms":"yearly_only","placement":"both"}')!.arms;
    expect(assigned.trialTerms, TrialTerms.yearlyOnly);
    expect(assigned.placement, 'both');
    expect(onboardingPaywallTestsFromResponse(404, '{"detail":"missing reader"}'), isNull);
    expect(onboardingPaywallTestsFromResponse(503, '{}'), isNull);
    expect(onboardingPaywallTestsFromResponse(200, '[]'), isNull);
  });

  for (final arm in <String?>[TrialTerms.yearlyOnly, null]) {
    testWidgets('failed monthly read retries, shows the recovered terms ($arm), then submits on a fresh tap',
        (tester) async {
      final retry = Completer<OnboardingPaywallArms?>();
      OnboardingPaywallTests.debugRead = ({required bool assign}) async {
        asked.add(assign);
        return asked.length == 1 ? null : retry.future;
      };
      final usage = _Usage();
      await open(tester, null, usage: usage, source: 'settings');
      await chooseMonthly(tester);
      expect(terms(tester), 'Unable to load plans');
      expect(find.text('Try Again'), findsOneWidget);
      expect(exposures, isEmpty);
      await captureRenderFrame(tester, 'test1-monthly-read-failed');
      await tapCta(tester);
      expect(asked, [false, false]);
      expect(terms(tester), 'US\$29.99/month');
      expect(find.textContaining('days free'), findsNothing);
      await tapCta(tester);
      expect(asked, hasLength(2));
      retry.complete(OnboardingPaywallArms(trialTerms: arm));
      await settleRenderFrames(tester);
      expect(usage.sessions, isEmpty);
      expect(terms(tester), arm == null ? '7 days free, then US\$29.99/month' : 'US\$29.99/month, charged today');
      await tapCta(tester);
      expect(usage.sessions, [('price_month', arm == null ? 7 : null, false)]);
    });
  }

  for (final systemBack in [false, true]) {
    testWidgets('monthly read in flight keeps ${systemBack ? 'system back' : 'close'} usable', (tester) async {
      final hold = Completer<void>();
      serverSays(TrialTerms.yearlyOnly, hold: hold);
      final checkout = _Checkout([]);
      await pumpRenderApp(
          tester,
          Builder(
              builder: (context) => TextButton(
                    onPressed: () => Navigator.of(context).push(MaterialPageRoute<void>(
                        builder: (_) =>
                            TrialPaywallPage(source: 'onboarding', offer: _offer, checkout: checkout.call))),
                    child: const Text('Open'),
                  )),
          providers: [ChangeNotifierProvider<UsageProvider>.value(value: _Usage())]);
      await tester.tap(find.text('Open'));
      await settleRenderFrames(tester);
      await chooseMonthly(tester);
      await tester.tap(find.byKey(const Key('trial_paywall_cta')));
      if (systemBack) {
        await tester.binding.handlePopRoute();
      } else {
        await tester.tap(find.byKey(const Key('trial_paywall_close')));
      }
      await settleRenderFrames(tester);
      expect(find.text('Open'), findsOneWidget);
      hold.complete();
      await settleRenderFrames(tester);
      expect(checkout.opened, isEmpty);
      expect(exposures, isEmpty);
    });
  }

  testWidgets('a timed out read leaves yearly available and suppresses the undisclosed monthly fallback',
      (tester) async {
    final hold = Completer<void>();
    serverSays(TrialTerms.control, hold: hold);
    final checkout = _Checkout([PaywallCheckoutOutcome.cancelled]);
    await open(tester, checkout);
    await chooseMonthly(tester);
    await tester.pump(const Duration(seconds: 5));
    await tester.pump();
    expect(find.text('Try Again'), findsOneWidget);
    await tester.tap(find.byKey(const Key('trial_paywall_yearly')));
    await tester.pump();
    await tapCta(tester);
    expect(checkout.opened, [_offer.yearly]);
    expect(find.text('Not ready for a year?'), findsNothing);
    hold.complete();
    await settleRenderFrames(tester);
    expect(exposures, isEmpty);
  });
}
