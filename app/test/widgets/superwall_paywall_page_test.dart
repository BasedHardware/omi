import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/pages/paywall/superwall_paywall_page.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/billing/superwall_service.dart';

// The Superwall arm only changes what the reader sees. Every button that moves money opens the
// shipped Stripe checkout with today's catalog price and today's 7-day trial; nothing else can be
// bought from it, and a paywall that cannot load is replaced by today's trial page.

const _offer = PaywallOffer(
  tierId: 'unlimited_v2',
  monthly: PaywallPrice(priceId: 'price_month', interval: 'month', amountMinor: 2999, currency: 'usd'),
  yearly: PaywallPrice(priceId: 'price_year', interval: 'year', amountMinor: 26991, currency: 'usd'),
);

UserSubscriptionResponse _response({bool trialEligible = true}) => UserSubscriptionResponse(
      trialEligible: trialEligible,
      subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 18000,
      wordsTranscribedUsed: 0,
      wordsTranscribedLimit: 0,
      insightsGainedUsed: 0,
      insightsGainedLimit: 0,
      showSubscriptionUi: true,
    );

class _Checkout {
  final calls = <String>[];
  PaywallCheckoutOutcome outcome = PaywallCheckoutOutcome.purchased;

  Future<PaywallCheckoutOutcome> call(BuildContext context, PaywallPrice price, String tierId) async {
    calls.add('$tierId:${price.priceId}:${price.interval}');
    return outcome;
  }
}

class _Harness {
  late SuperwallPaywallCallbacks callbacks;
  Object? popped = 'not popped';
  int abandoned = 0;
  bool declineStaysOpen = false;
}

Future<_Harness> _pump(
  WidgetTester tester,
  _Checkout checkout, {
  bool trialEligible = true,
  Duration loadTimeout = const Duration(seconds: 8),
  bool present = true,
}) async {
  final harness = _Harness();
  final usage = UsageProvider()..debugSetSubscription(_response(trialEligible: trialEligible));
  await tester.pumpWidget(
    ChangeNotifierProvider.value(
      value: usage,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Builder(
          builder: (context) => TextButton(
            onPressed: () async {
              harness.popped = await Navigator.of(context).push<bool>(MaterialPageRoute(
                builder: (_) => SuperwallPaywallPage(
                  source: 'onboarding',
                  offer: _offer,
                  checkout: checkout.call,
                  loadTimeout: loadTimeout,
                  checkoutAbandoned: ({required VoidCallback onClosed}) async {
                    harness.abandoned++;
                    if (!harness.declineStaysOpen) onClosed();
                  },
                  fallback: (_) => const Text('todays trial paywall'),
                  paywall: (callbacks) {
                    harness.callbacks = callbacks;
                    return const Text('superwall paywall');
                  },
                ),
              ));
            },
            child: const Text('open'),
          ),
        ),
      ),
    ),
  );
  await tester.tap(find.text('open'));
  // Not pumpAndSettle: the loading spinner animates, and settling would run past the load timeout.
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 400));
  if (present) {
    harness.callbacks.onPresent(101, 202);
    await tester.pump();
  }
  return harness;
}

Future<void> _action(WidgetTester tester, String name) async {
  SuperwallPaywallActions.dispatch(name);
  await tester.pumpAndSettle();
}

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  testWidgets('the page records itself as the latest paywall, like today\'s trial page', (tester) async {
    expect(PaywallPacing.shownRecently(), isFalse);
    await _pump(tester, _Checkout(), present: false);
    expect(PaywallPacing.shownRecently(), isTrue,
        reason: 'automatic offers must keep the same 72 h distance in both arms');
    expect(PaywallPacing.shownRecently(now: DateTime.now().add(PaywallPacing.window + const Duration(minutes: 1))),
        isFalse);
  });

  testWidgets('buy yearly opens our checkout with the catalog yearly price and closes as bought', (tester) async {
    final checkout = _Checkout();
    final harness = await _pump(tester, checkout);
    await _action(tester, SuperwallPaywallActions.buyYearly);
    expect(checkout.calls, ['unlimited_v2:price_year:year']);
    expect(harness.popped, isTrue);
  });

  testWidgets('buy monthly opens our checkout with the catalog monthly price', (tester) async {
    final checkout = _Checkout();
    final harness = await _pump(tester, checkout);
    await _action(tester, SuperwallPaywallActions.buyMonthly);
    expect(checkout.calls, ['unlimited_v2:price_month:month']);
    expect(harness.popped, isTrue);
  });

  testWidgets('a reader the server will not give a trial never reaches checkout', (tester) async {
    final checkout = _Checkout();
    final harness = await _pump(tester, checkout, trialEligible: false);
    await _action(tester, SuperwallPaywallActions.buyYearly);
    expect(checkout.calls, isEmpty, reason: 'a free-trial button must never charge at once');
    expect(harness.popped, 'not popped');
  });

  testWidgets('backing out of the yearly checkout leaves the paywall open and asks Superwall for its decline paywall',
      (tester) async {
    final checkout = _Checkout()..outcome = PaywallCheckoutOutcome.cancelled;
    final harness = await _pump(tester, checkout);
    await _action(tester, SuperwallPaywallActions.buyYearly);
    expect(harness.popped, 'not popped');
    expect(find.text('superwall paywall'), findsOneWidget);
    expect(harness.abandoned, 1);

    // The monthly button of that decline paywall runs the monthly checkout; it stays open when cancelled.
    await _action(tester, SuperwallPaywallActions.buyMonthly);
    expect(checkout.calls, ['unlimited_v2:price_year:year', 'unlimited_v2:price_month:month']);
    expect(harness.abandoned, 1, reason: 'only the yearly checkout has a decline moment');
    expect(harness.popped, 'not popped');
  });

  testWidgets('closing the decline paywall keeps the onboarding paywall open', (tester) async {
    final checkout = _Checkout()..outcome = PaywallCheckoutOutcome.cancelled;
    final harness = await _pump(tester, checkout);
    harness.declineStaysOpen = true;
    await _action(tester, SuperwallPaywallActions.buyYearly);
    expect(harness.abandoned, 1);

    await _action(tester, SuperwallPaywallActions.close);
    expect(harness.popped, 'not popped');
    expect(find.text('superwall paywall'), findsOneWidget);

    // With the decline paywall gone, close leaves the onboarding paywall.
    await _action(tester, SuperwallPaywallActions.close);
    expect(harness.popped, isFalse);
  });

  testWidgets('a reader who already pays closes the paywall without buying', (tester) async {
    final checkout = _Checkout()..outcome = PaywallCheckoutOutcome.alreadyPaid;
    final harness = await _pump(tester, checkout);
    await _action(tester, SuperwallPaywallActions.buyYearly);
    expect(harness.popped, isFalse);
  });

  testWidgets('an action this build does not know does nothing', (tester) async {
    final checkout = _Checkout();
    final harness = await _pump(tester, checkout);
    await _action(tester, 'omi_buy_lifetime');
    await _action(tester, 'purchase');
    expect(checkout.calls, isEmpty);
    expect(harness.popped, 'not popped');
  });

  testWidgets('the paywall\'s close action closes as not bought', (tester) async {
    final harness = await _pump(tester, _Checkout());
    await _action(tester, SuperwallPaywallActions.close);
    expect(harness.popped, isFalse);
  });

  testWidgets('Superwall\'s own close closes as not bought', (tester) async {
    final harness = await _pump(tester, _Checkout());
    harness.callbacks.onFinished();
    await tester.pumpAndSettle();
    expect(harness.popped, isFalse);
  });

  for (final failure in ['error', 'skip']) {
    testWidgets('a paywall that reports $failure is replaced by today\'s trial page', (tester) async {
      final harness = await _pump(tester, _Checkout(), present: false);
      failure == 'error' ? harness.callbacks.onError() : harness.callbacks.onSkip();
      await tester.pump();
      expect(find.text('todays trial paywall'), findsOneWidget);
      expect(find.text('superwall paywall'), findsNothing);
    });
  }

  testWidgets('a paywall that does not load in time is replaced by today\'s trial page, and its actions stop',
      (tester) async {
    final checkout = _Checkout();
    await _pump(tester, checkout, present: false, loadTimeout: const Duration(seconds: 2));
    await tester.pump(const Duration(seconds: 3));
    await tester.pump();
    expect(find.text('todays trial paywall'), findsOneWidget);
    await _action(tester, SuperwallPaywallActions.buyYearly);
    expect(checkout.calls, isEmpty, reason: 'the fallback page owns the purchase now');
  });

  test('the paywall reads its prices from our catalog, never from the Superwall editor', () {
    final attributes = SuperwallPaywallPage.attributesFor(_offer);
    expect(attributes['omi_trial_days'], 7);
    expect(attributes['omi_currency'], 'usd');
    expect(attributes['omi_yearly_price'], 'US\$269.91');
    expect(attributes['omi_yearly_per_month'], 'US\$22.49');
    expect(attributes['omi_monthly_price'], 'US\$29.99');
    expect(attributes['omi_yearly_saving_percent'], 25);
  });
}
