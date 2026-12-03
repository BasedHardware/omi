// The free reader's plans sheet keeps the price Upgrade charges, Upgrade and Terms/Privacy on the first
// screen, submits only the offer it showed, and holds the plan while that checkout is pending.
import 'dart:async';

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
import 'package:omi/utils/billing_price.dart';
import 'package:omi/utils/platform/platform_manager.dart';

Map<String, dynamic> _price(String interval, int amount, {String planId = 'unlimited_v2', bool active = false}) => {
      'id': 'price_${planId}_$interval',
      'plan_id': planId,
      'title': 'Unlimited',
      'interval': interval,
      'unit_amount': amount,
      'price_string': 'USD $amount/$interval',
      'currency': 'usd',
      'is_active': active,
    };

class _Usage extends UsageProvider {
  final checkoutPrices = <String>[];
  Completer<void>? checkoutGate;

  @override
  Future<void> loadAvailablePlans() async {}

  @override
  Future<Map<String, dynamic>?> createUserCheckoutSession({
    required String priceId,
    String? promotionCode,
    int? trialDays,
    String? currency,
  }) async {
    checkoutPrices.add(priceId);
    await checkoutGate?.future;
    return null;
  }
}

class _Harness extends StatefulWidget {
  const _Harness();

  @override
  State<_Harness> createState() => _HarnessState();
}

class _HarnessState extends State<_Harness> with TickerProviderStateMixin {
  late final AnimationController _animation = AnimationController(vsync: this);

  @override
  void dispose() {
    _animation.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => PlansSheet(
        waveController: _animation,
        notesController: _animation,
        arrowController: _animation,
        arrowAnimation: _animation,
        analyticsSource: 'usage_page',
        readStorefrontGate: () async => false,
      );
}

Future<_Usage> _pump(WidgetTester tester, {Subscription? subscription, double textScale = 1}) async {
  // iPhone 17 Pro: 402 x 874 points at 3x.
  tester.view.physicalSize = const Size(1206, 2622);
  tester.view.devicePixelRatio = 3;
  addTearDown(tester.view.reset);
  final usage = _Usage();
  addTearDown(usage.dispose);
  usage.debugSetSubscription(UserSubscriptionResponse(
    subscription: subscription ?? Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
    transcriptionSecondsUsed: 0,
    transcriptionSecondsLimit: 0,
    wordsTranscribedUsed: 0,
    wordsTranscribedLimit: 0,
    insightsGainedUsed: 0,
    insightsGainedLimit: 0,
  ));
  usage.debugSetAvailablePlans({
    'plans': <dynamic>[_price('year', 26991), _price('month', 2999)]
  });
  await tester.pumpWidget(MultiProvider(
    providers: [
      ChangeNotifierProvider<UsageProvider>.value(value: usage),
      ChangeNotifierProvider<UserProvider>(create: (_) => UserProvider()),
    ],
    child: MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: const [Locale('en')],
      builder: (context, child) => MediaQuery(
        data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(textScale)),
        child: child!,
      ),
      home: const Scaffold(body: _Harness()),
    ),
  ));
  await tester.pump();
  return usage;
}

final _upgrade = find.byKey(const ValueKey('plans_sheet_upgrade_button'));
final _checkoutPrice = find.byKey(const ValueKey('plans_sheet_checkout_price'));
final _footer = find.byKey(const ValueKey('plans_sheet_checkout_footer'));
final _inList = find.byType(ListView);

bool _onScreen(WidgetTester tester, Finder finder) {
  final rect = tester.getRect(finder);
  return rect.top >= 0 && rect.bottom <= 874;
}

Future<void> _reveal(WidgetTester tester, Finder finder) async {
  await tester.scrollUntilVisible(finder, 100, scrollable: find.byType(Scrollable).first);
  await tester.pump();
}

String _priceText(WidgetTester tester) => tester.widget<Text>(_checkoutPrice).data!;

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });

  testWidgets('free reader: price, Upgrade and Terms/Privacy are on the first screen, outside the scroll',
      (tester) async {
    await _pump(tester);
    final l10n = AppLocalizations.of(tester.element(find.byType(PlansSheet)));

    expect(_footer, findsOneWidget);
    for (final finder in [_checkoutPrice, _upgrade, find.text(l10n.termsOfUse), find.text(l10n.privacyPolicy)]) {
      expect(finder, findsOneWidget);
      expect(find.descendant(of: _inList, matching: finder), findsNothing);
      expect(_onScreen(tester, finder), isTrue);
    }
    expect(_priceText(tester), l10n.billingRecurringPrice(formatBillingPrice(26991, 'usd'), 'year'));
    // The yearly card repeats neither the total nor the desktop line the feature list already gives.
    expect(find.text(l10n.annualBillingSummary(12, formatBillingPrice(26991, 'usd'))), findsNothing);
    expect(find.text('Works on Desktop'), findsNothing);
  });

  testWidgets('the footer price follows the selected card and Upgrade submits that price', (tester) async {
    final usage = await _pump(tester);
    final l10n = AppLocalizations.of(tester.element(find.byType(PlansSheet)));

    await _reveal(tester, find.text('Omi Pro · ${l10n.billingMonthly}'));
    await tester.tap(find.text('Omi Pro · ${l10n.billingMonthly}'));
    await tester.pump();
    expect(_priceText(tester), l10n.billingRecurringPrice(formatBillingPrice(2999, 'usd'), 'month'));

    await tester.tap(_upgrade);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(usage.checkoutPrices, ['price_unlimited_v2_month']);
  });

  testWidgets('while a checkout is pending the plan cannot change and the footer keeps its price', (tester) async {
    final usage = await _pump(tester)
      ..checkoutGate = Completer<void>();
    final l10n = AppLocalizations.of(tester.element(find.byType(PlansSheet)));
    final yearly = l10n.billingRecurringPrice(formatBillingPrice(26991, 'usd'), 'year');

    await tester.tap(_upgrade);
    // The tap on Monthly lands in the same frame as Upgrade's: the lock holds before any repaint.
    await _reveal(tester, find.text('Omi Pro · ${l10n.billingMonthly}'));
    await tester.tap(find.text('Omi Pro · ${l10n.billingMonthly}'), warnIfMissed: false);
    await tester.pump();
    expect(usage.checkoutPrices, ['price_unlimited_v2_year']);
    expect(
        tester
            .widget<PlanOptionCard>(find.widgetWithText(PlanOptionCard, 'Omi Pro · ${l10n.billingYearly}'))
            .isSelected,
        isTrue);
    expect(_priceText(tester), yearly);

    // A catalog refresh during the checkout does not change the footer.
    usage.debugSetAvailablePlans({
      'plans': <dynamic>[_price('year', 30000), _price('month', 3500)]
    });
    await tester.pump();
    expect(_priceText(tester), yearly);

    usage.checkoutGate!.complete();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(_priceText(tester), l10n.billingRecurringPrice(formatBillingPrice(30000, 'usd'), 'year'));
    await _reveal(tester, find.text('Omi Pro · ${l10n.billingMonthly}'));
    await tester.tap(find.text('Omi Pro · ${l10n.billingMonthly}'));
    await tester.pump();
    expect(_priceText(tester), l10n.billingRecurringPrice(formatBillingPrice(3500, 'usd'), 'month'));
  });

  testWidgets('at the largest text size the checkout scrolls with the body instead of covering it', (tester) async {
    await _pump(tester, textScale: 3.1);
    final l10n = AppLocalizations.of(tester.element(find.byType(PlansSheet)));

    expect(_footer, findsNothing);
    await _reveal(tester, _upgrade);
    expect(find.descendant(of: _inList, matching: _upgrade), findsOneWidget);
    expect(find.descendant(of: _inList, matching: _checkoutPrice), findsOneWidget);
    await _reveal(tester, find.text(l10n.privacyPolicy));
    expect(find.descendant(of: _inList, matching: find.text(l10n.termsOfUse)), findsOneWidget);
  });

  testWidgets('a paid owner keeps the sheet as it was: no footer, no added price line or links', (tester) async {
    await _pump(
      tester,
      subscription: Subscription(
        plan: PlanType.unlimitedV2,
        status: SubscriptionStatus.active,
        stripeSubscriptionId: 'sub_1',
        currentPriceId: 'price_unlimited_v2_month',
      ),
    );
    final l10n = AppLocalizations.of(tester.element(find.byType(PlansSheet)));

    expect(_footer, findsNothing);
    expect(_checkoutPrice, findsNothing);
    expect(find.byType(PlanLegalLinks), findsNothing);
    await _reveal(tester, _upgrade);
    expect(find.descendant(of: _inList, matching: find.text(l10n.continueText)), findsOneWidget);
  });
}
