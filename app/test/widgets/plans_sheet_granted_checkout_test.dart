import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/settings/widgets/plans/plan_cards.dart';
import 'package:omi/pages/settings/widgets/plans_sheet.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/utils/platform/platform_manager.dart';

Map<String, dynamic> _price(String planId, String title, String interval, int amount, {bool active = false}) => {
      'id': 'price_${planId}_$interval',
      'plan_id': planId,
      'title': title,
      'interval': interval,
      'unit_amount': amount,
      'price_string': '\$${amount ~/ 100}/${interval == 'year' ? 'yr' : 'mo'}',
      'is_active': active,
    };

class _RecordingUsage extends UsageProvider {
  final checkouts = <(String, bool)>[];
  final List<String> upgrades = [];

  @override
  Future<void> loadAvailablePlans() async {}

  @override
  Future<void> fetchSubscription({bool fresh = false}) async {}

  @override
  Future<Map<String, dynamic>?> createUserCheckoutSession({
    required String priceId,
    String? promotionCode,
    int? trialDays,
    String? currency,
    Map<String, Object>? trialOffer,
    bool superwallPaywall = false,
  }) async {
    checkouts.add((priceId, superwallPaywall));
    return null;
  }

  @override
  Future<Map<String, dynamic>?> upgradeUserSubscription({required String priceId, String? promotionCode}) async {
    upgrades.add(priceId);
    return null;
  }
}

class _Harness extends StatefulWidget {
  const _Harness();

  @override
  State<_Harness> createState() => _HarnessState();
}

class _HarnessState extends State<_Harness> with TickerProviderStateMixin {
  late final AnimationController _wave = AnimationController(vsync: this);
  late final AnimationController _notes = AnimationController(vsync: this);
  late final AnimationController _arrow = AnimationController(vsync: this);

  @override
  void dispose() {
    _wave.dispose();
    _notes.dispose();
    _arrow.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return PlansSheet(
      waveController: _wave,
      notesController: _notes,
      arrowController: _arrow,
      arrowAnimation: _arrow,
      readStorefrontGate: () async => false,
    );
  }
}

Future<void> _tapVisible(WidgetTester tester, Finder finder) async {
  await tester.ensureVisible(finder);
  await tester.pump();
  await tester.tap(finder);
  await tester.pump();
}

Future<_RecordingUsage> _pumpSheet(WidgetTester tester, Subscription subscription) async {
  await tester.binding.setSurfaceSize(const Size(430, 2400));
  addTearDown(() => tester.binding.setSurfaceSize(null));

  final usage = _RecordingUsage();
  addTearDown(usage.dispose);
  usage.debugSetSubscription(
    UserSubscriptionResponse(
      subscription: subscription,
      transcriptionSecondsUsed: 92820,
      transcriptionSecondsLimit: 90000,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
    ),
  );
  usage.debugSetAvailablePlans({
    'plans': <dynamic>[
      _price('unlimited_v2', 'Unlimited Monthly', 'month', 2999),
      _price('unlimited_v2', 'Unlimited Annual', 'year', 26991),
    ],
  });

  await tester.pumpWidget(
    MultiProvider(
      providers: [
        ChangeNotifierProvider<UsageProvider>.value(value: usage),
        ChangeNotifierProvider<UserProvider>(create: (_) => UserProvider()),
      ],
      child: const MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: [Locale('en')],
        home: Scaffold(body: _Harness()),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
  return usage;
}

void main() {
  setUpAll(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });

  test('hasRecurringStripeSubscription distinguishes recurring Stripe subs from grants and Play', () {
    expect(
      Subscription(plan: PlanType.plus, status: SubscriptionStatus.active, stripeSubscriptionId: 'sub_123')
          .hasRecurringStripeSubscription,
      isTrue,
    );
    expect(
      Subscription(plan: PlanType.plus, status: SubscriptionStatus.active, stripeSubscriptionId: null)
          .hasRecurringStripeSubscription,
      isFalse,
    );
    expect(
      Subscription(plan: PlanType.plus, status: SubscriptionStatus.active, stripeSubscriptionId: '')
          .hasRecurringStripeSubscription,
      isFalse,
    );
    expect(
      Subscription(plan: PlanType.plus, status: SubscriptionStatus.active, stripeSubscriptionId: 'pi_org_grant')
          .hasRecurringStripeSubscription,
      isFalse,
    );
    expect(
      Subscription(
        plan: PlanType.unlimitedV2,
        status: SubscriptionStatus.active,
        stripeSubscriptionId: 'sub_123',
        provider: 'play',
      ).hasRecurringStripeSubscription,
      isFalse,
    );
  });

  testWidgets('active backer grant Plus routes to checkout-session without immediate-change confirm or Stripe actions',
      (tester) async {
    final usage = await _pumpSheet(
      tester,
      Subscription(
        plan: PlanType.plus,
        status: SubscriptionStatus.active,
        currentPeriodEnd: DateTime.utc(2027, 4, 30, 19, 2, 54).millisecondsSinceEpoch ~/ 1000,
        stripeSubscriptionId: null,
        currentPriceId: null,
      ),
    );

    expect(find.text('Manage Payment Method'), findsNothing);
    expect(find.text('Cancel Subscription'), findsNothing);
    expect(find.textContaining('Renews'), findsNothing);

    await _tapVisible(tester, find.widgetWithText(PlanOptionCard, 'Omi Pro · Monthly'));
    await _tapVisible(tester, find.byKey(const ValueKey('plans_sheet_upgrade_button')));
    await tester.pump(const Duration(milliseconds: 50));

    expect(usage.checkouts, [('price_unlimited_v2_month', false)]);
    expect(usage.upgrades, isEmpty);
  });

  testWidgets('one-time pi_ org grant also routes to checkout-session instead of upgrade-subscription', (tester) async {
    final usage = await _pumpSheet(
      tester,
      Subscription(
        plan: PlanType.plus,
        status: SubscriptionStatus.active,
        currentPeriodEnd: DateTime.utc(2027, 4, 30, 19, 2, 54).millisecondsSinceEpoch ~/ 1000,
        stripeSubscriptionId: 'pi_org_grant_123',
        currentPriceId: null,
      ),
    );

    expect(find.text('Manage Payment Method'), findsNothing);
    expect(find.text('Cancel Subscription'), findsNothing);

    await _tapVisible(tester, find.widgetWithText(PlanOptionCard, 'Omi Pro · Monthly'));
    await _tapVisible(tester, find.byKey(const ValueKey('plans_sheet_upgrade_button')));
    await tester.pump(const Duration(milliseconds: 50));

    expect(usage.checkouts, [('price_unlimited_v2_month', false)]);
    expect(usage.upgrades, isEmpty);
  });

  testWidgets('recurring Stripe Plus subscriber still confirms and calls upgrade-subscription', (tester) async {
    final usage = await _pumpSheet(
      tester,
      Subscription(
        plan: PlanType.plus,
        status: SubscriptionStatus.active,
        currentPeriodEnd: DateTime.utc(2027, 4, 30, 19, 2, 54).millisecondsSinceEpoch ~/ 1000,
        stripeSubscriptionId: 'sub_recurring_123',
        currentPriceId: 'price_plus_month',
      ),
    );

    expect(find.text('Manage Payment Method'), findsOneWidget);
    expect(find.text('Cancel Subscription'), findsOneWidget);

    await _tapVisible(tester, find.widgetWithText(PlanOptionCard, 'Omi Pro · Monthly'));
    await _tapVisible(tester, find.byKey(const ValueKey('plans_sheet_upgrade_button')));
    await tester.pump(const Duration(milliseconds: 50));

    // Recurring Stripe plan change asks confirmation before calling upgrade-subscription.
    expect(find.text('Confirm Plan Change'), findsOneWidget);
    await tester.tap(find.text('Change Plan').last);
    await tester.pump(const Duration(milliseconds: 50));

    expect(usage.upgrades, ['price_unlimited_v2_month']);
    expect(usage.checkouts, isEmpty);
  });
}
