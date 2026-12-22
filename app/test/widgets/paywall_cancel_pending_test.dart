import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';

class _Usage extends UsageProvider {
  final List<String> sessions = [];
  Map<String, dynamic>? sessionResult;
  Object? sessionError;

  @override
  Future<void> loadAvailablePlans() async {}

  @override
  Future<void> fetchSubscription({bool fresh = false}) async {}

  @override
  Future<Map<String, dynamic>?> createUserCheckoutSession(
      {required String priceId,
      String? promotionCode,
      int? trialDays,
      String? currency,
      bool superwallPaywall = false}) async {
    sessions.add(priceId);
    if (sessionError != null) throw sessionError!;
    return sessionResult;
  }
}

_Usage _plusPending() {
  final usage = _Usage();
  usage.debugSetSubscription(
    UserSubscriptionResponse(
      subscription: Subscription(
        plan: PlanType.plus,
        status: SubscriptionStatus.active,
        stripeSubscriptionId: 'sub_1',
        currentPriceId: 'price_plus_m',
        currentPeriodEnd: DateTime.utc(2026, 11, 3).millisecondsSinceEpoch ~/ 1000,
        cancelAtPeriodEnd: true,
      ),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
    ),
  );
  usage.debugSetAvailablePlans({
    'plans': <dynamic>[
      {'id': 'price_plus_m', 'plan_id': 'plus', 'interval': 'month', 'unit_amount': 1999, 'currency': 'usd'},
      {'id': 'price_u_m', 'plan_id': 'unlimited_v2', 'interval': 'month', 'unit_amount': 2999, 'currency': 'usd'},
      {'id': 'price_u_y', 'plan_id': 'unlimited_v2', 'interval': 'year', 'unit_amount': 26991, 'currency': 'usd'},
    ],
  });
  return usage;
}

void main() {
  setUp(PlatformManager.initializeForLocalHarness);

  testWidgets('checkout reports the blocked line, the renew confirmation, and a thrown error inline', (tester) async {
    final usage = _plusPending();
    addTearDown(usage.dispose);
    final messages = <String>[];
    late BuildContext pageContext;
    await tester.pumpWidget(
      ChangeNotifierProvider<UsageProvider>.value(
        value: usage,
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: const [Locale('en')],
          home: Scaffold(
            body: Builder(
              builder: (context) {
                pageContext = context;
                return const SizedBox.shrink();
              },
            ),
          ),
        ),
      ),
    );
    final l10n = AppLocalizations.of(pageContext);

    final blocked = await PaywallCheckout.start(
      pageContext,
      priceId: 'price_u_m',
      plan: 'unlimited_v2',
      interval: 'month',
      source: 'trial_paywall',
      surface: messages.add,
    );
    expect(blocked, PaywallCheckoutOutcome.failed);
    expect(messages, [l10n.resubscribeFirstToChangePlans]);
    expect(usage.sessions, isEmpty);

    final periodEnd = DateTime.utc(2026, 11, 3).millisecondsSinceEpoch ~/ 1000;
    usage.sessionResult = {
      'status': 'reactivated',
      'next_billing_date': periodEnd,
    };
    messages.clear();
    final renewed = await PaywallCheckout.start(
      pageContext,
      priceId: 'price_plus_m',
      plan: 'plus',
      interval: 'month',
      source: 'trial_paywall',
      surface: messages.add,
    );
    expect(renewed, PaywallCheckoutOutcome.purchased);
    final date = OmiDateFormat.of(pageContext).date(DateTime.fromMillisecondsSinceEpoch(periodEnd * 1000));
    expect(messages.single, l10n.yourPlanWillRenewOn('Plus', date));

    usage.sessionError = Exception('stripe down');
    messages.clear();
    final failed = await PaywallCheckout.start(
      pageContext,
      priceId: 'price_plus_m',
      plan: 'plus',
      interval: 'month',
      source: 'trial_paywall',
      surface: messages.add,
    );
    expect(failed, PaywallCheckoutOutcome.failed);
    expect(messages, [l10n.anErrorOccurredTryAgain]);
  });

  for (final locale in const [Locale('en'), Locale('de'), Locale('ar')]) {
    testWidgets('a checkout 409 is localized in ${locale.languageCode}, never resubscribe', (tester) async {
      const existing =
          'You already have a subscription. Manage your existing subscription instead of starting a new checkout.';
      final usage = _Usage()..sessionResult = {'error': true, 'status_code': 409, 'detail': existing};
      addTearDown(usage.dispose);
      final messages = <String>[];
      late BuildContext pageContext;
      await tester.pumpWidget(
        ChangeNotifierProvider<UsageProvider>.value(
          value: usage,
          child: MaterialApp(
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            locale: locale,
            supportedLocales: AppLocalizations.supportedLocales,
            home: Scaffold(body: Builder(builder: (context) {
              pageContext = context;
              return const SizedBox.shrink();
            })),
          ),
        ),
      );
      final l10n = AppLocalizations.of(pageContext);

      final outcome = await PaywallCheckout.start(
        pageContext,
        priceId: 'price_plus_m',
        plan: 'plus',
        interval: 'month',
        source: 'trial_paywall',
        surface: messages.add,
      );

      expect(outcome, PaywallCheckoutOutcome.failed);
      expect(messages, [l10n.checkoutExistingSubscription]);
      expect(messages, isNot(contains(existing)), reason: 'never surface raw server English for this typed conflict');
      expect(messages, isNot(contains(l10n.resubscribeFirstToChangePlans)));
    });
  }
}
