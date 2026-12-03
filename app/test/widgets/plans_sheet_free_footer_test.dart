// The free reader's plans sheet keeps the price Upgrade charges, Upgrade and Terms/Privacy on the first
// screen, submits only the offer it showed, and holds the plan while that checkout is pending.
import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/payment.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/settings/widgets/plans/plan_cards.dart';
import 'package:omi/pages/settings/widgets/plans/prepaid_code_sheet.dart';
import 'package:omi/pages/settings/widgets/plans_sheet.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/billing_price.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/real_fonts.dart';
import '../helpers/sfpro_font_fixtures.dart';

Map<String, dynamic> _price(
  String interval,
  int amount, {
  String planId = 'unlimited_v2',
  bool active = false,
  String currency = 'usd',
}) =>
    {
      'id': 'price_${planId}_$interval',
      'plan_id': planId,
      'title': 'Unlimited',
      'interval': interval,
      'unit_amount': amount,
      'price_string': '$currency $amount/$interval',
      'currency': currency,
      'is_active': active,
    };

final _usdPlans = <dynamic>[_price('year', 26991), _price('month', 2999)];

class _Checkout {
  const _Checkout(this.priceId, this.promotionCode, this.currency);
  final String priceId;
  final String? promotionCode;
  final String? currency;
}

class _Usage extends UsageProvider {
  final checkouts = <_Checkout>[];
  List<String> get checkoutPrices => checkouts.map((c) => c.priceId).toList();
  Completer<void>? checkoutGate;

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
  }) async {
    checkouts.add(_Checkout(priceId, promotionCode, currency));
    await checkoutGate?.future;
    return null;
  }
}

class _Harness extends StatefulWidget {
  const _Harness({required this.inSheet});
  final bool inSheet;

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

  Widget _sheet() => PlansSheet(
        waveController: _animation,
        notesController: _animation,
        arrowController: _animation,
        arrowAnimation: _animation,
        analyticsSource: 'usage_page',
        readStorefrontGate: () async => false,
      );

  @override
  Widget build(BuildContext context) {
    if (!widget.inSheet) return _sheet();
    // The usage page's host: showOmiSheet with no padding, which pads for the keyboard.
    return Center(
      child: TextButton(
        key: const ValueKey('open_plans'),
        onPressed: () => showOmiSheet(
          context: context,
          title: 'Plans & Billing',
          padding: EdgeInsets.zero,
          builder: (_) => _sheet(),
        ),
        child: const Text('open'),
      ),
    );
  }
}

Future<_Usage> _pump(
  WidgetTester tester, {
  Subscription? subscription,
  double textScale = 1,
  List<dynamic>? plans,
  Size size = const Size(402, 874),
  Locale locale = const Locale('en'),
  bool prepaidCodes = false,
  bool inSheet = false,
}) async {
  tester.view.physicalSize = size * 3;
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
    prepaidCodeRedeem: prepaidCodes,
  ));
  usage.debugSetAvailablePlans({'plans': plans ?? _usdPlans});
  await tester.pumpWidget(MultiProvider(
    providers: [
      ChangeNotifierProvider<UsageProvider>.value(value: usage),
      ChangeNotifierProvider<UserProvider>(create: (_) => UserProvider()),
    ],
    child: MaterialApp(
      locale: locale,
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      builder: (context, child) => MediaQuery(
        data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(textScale)),
        child: child!,
      ),
      home: Scaffold(body: _Harness(inSheet: inSheet)),
    ),
  ));
  await tester.pump();
  if (inSheet) {
    await tester.tap(find.byKey(const ValueKey('open_plans')));
    await tester.pumpAndSettle();
  }
  return usage;
}

final _upgrade = find.byKey(const ValueKey('plans_sheet_upgrade_button'));
final _checkoutPrice = find.byKey(const ValueKey('plans_sheet_checkout_price'));
final _regularNote = find.byKey(const ValueKey('plans_sheet_regular_price_note'));
final _footer = find.byKey(const ValueKey('plans_sheet_checkout_footer'));
final _promoField = find.byKey(const ValueKey('plans_sheet_promo_code'));
final _prepaidEntry = find.byKey(const ValueKey('prepaid_code_entry'));
final _inList = find.byType(ListView);

AppLocalizations _l10n(WidgetTester tester) => AppLocalizations.of(tester.element(find.byType(PlansSheet)));

bool _onScreen(WidgetTester tester, Finder finder, {double height = 874}) {
  final rect = tester.getRect(finder);
  return rect.top >= 0 && rect.bottom <= height;
}

Future<void> _reveal(WidgetTester tester, Finder finder) async {
  await tester.scrollUntilVisible(finder, 100, scrollable: find.byType(Scrollable).first);
  await tester.pump();
}

String _priceText(WidgetTester tester) => tester.widget<Text>(_checkoutPrice).data!;

String _footerPrice(AppLocalizations l10n, int amount, String interval, {String currency = 'usd'}) =>
    'Omi Pro · ${l10n.billingRecurringPrice(formatBillingPrice(amount, currency), interval)}';

bool _selected(WidgetTester tester, String title) =>
    tester.widget<PlanOptionCard>(find.widgetWithText(PlanOptionCard, title)).isSelected;

bool _upgradeEnabled(WidgetTester tester) => tester.widget<OmiButton>(_upgrade).onPressed != null;

Future<void> _openPromo(WidgetTester tester) async {
  await tester.tap(find.text(_l10n(tester).promoCode));
  await tester.pump();
}

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });

  testWidgets('free reader: plan, price, Upgrade and Terms/Privacy are on the first screen, outside the scroll',
      (tester) async {
    await _pump(tester);
    final l10n = _l10n(tester);

    expect(_footer, findsOneWidget);
    for (final finder in [_checkoutPrice, _upgrade, find.text(l10n.termsOfService), find.text(l10n.privacyPolicy)]) {
      expect(finder, findsOneWidget);
      expect(find.descendant(of: _inList, matching: finder), findsNothing);
      expect(_onScreen(tester, finder), isTrue);
    }
    expect(_priceText(tester), _footerPrice(l10n, 26991, 'year'));
    expect(_regularNote, findsNothing);
    // The yearly card repeats neither the total nor the desktop line the feature list already gives.
    expect(find.text(l10n.annualBillingSummary(12, formatBillingPrice(26991, 'usd'))), findsNothing);
    expect(find.text(l10n.worksOnDesktop), findsNothing);
  });

  testWidgets('the footer price follows the selected card and Upgrade submits that price', (tester) async {
    final usage = await _pump(tester);
    final l10n = _l10n(tester);

    await _reveal(tester, find.text('Omi Pro · ${l10n.billingMonthly}'));
    await tester.tap(find.text('Omi Pro · ${l10n.billingMonthly}'));
    await tester.pump();
    expect(_priceText(tester), _footerPrice(l10n, 2999, 'month'));

    await tester.tap(_upgrade);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(usage.checkoutPrices, ['price_unlimited_v2_month']);
  });

  testWidgets('with a code entered the price says it is the regular rate; checkout gets the same price and code',
      (tester) async {
    final usage = await _pump(tester);
    final l10n = _l10n(tester);

    await _openPromo(tester);
    await tester.enterText(_promoField, 'SAVE20');
    await tester.pump();
    expect(_regularNote, findsOneWidget);
    expect(tester.widget<Text>(_regularNote).data, l10n.planRegularPriceWithCode);
    expect(_priceText(tester), _footerPrice(l10n, 26991, 'year'));
    expect(_onScreen(tester, _upgrade), isTrue);

    await tester.tap(_upgrade);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(usage.checkouts.single.priceId, 'price_unlimited_v2_year');
    expect(usage.checkouts.single.promotionCode, 'SAVE20');
    expect(usage.checkouts.single.currency, 'usd');

    await tester.enterText(_promoField, '');
    await tester.pump();
    expect(_regularNote, findsNothing);

    // A pasted or autofilled code sets the text without onChanged: the note follows it too.
    tester.widget<TextField>(_promoField).controller!.text = 'PASTED';
    await tester.pump();
    expect(_regularNote, findsOneWidget);
  });

  testWidgets('local currency: the footer shows the catalog amount and checkout sends that price and currency',
      (tester) async {
    final usage =
        await _pump(tester, plans: [_price('year', 43000, currency: 'jpy'), _price('month', 4750, currency: 'jpy')]);
    final l10n = _l10n(tester);

    expect(_priceText(tester), _footerPrice(l10n, 43000, 'year', currency: 'jpy'));
    await _openPromo(tester);
    await tester.enterText(_promoField, 'SAVE20');
    await tester.pump();
    usage.checkoutGate = Completer<void>();
    await tester.tap(_upgrade);
    // Same-frame second tap while the first request is pending: one request.
    await tester.tap(_upgrade, warnIfMissed: false);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    usage.checkoutGate!.complete();
    await tester.pump(const Duration(milliseconds: 100));
    expect(usage.checkouts, hasLength(1));
    expect(usage.checkouts.single.priceId, 'price_unlimited_v2_year');
    expect(usage.checkouts.single.currency, 'jpy');
    expect(usage.checkouts.single.promotionCode, 'SAVE20');
  });

  testWidgets('while a checkout is pending the plan cannot change and the footer keeps its price', (tester) async {
    final usage = await _pump(tester)
      ..checkoutGate = Completer<void>();
    final l10n = _l10n(tester);
    final yearly = _footerPrice(l10n, 26991, 'year');

    await tester.tap(_upgrade);
    // The tap on Monthly lands in the same frame as Upgrade's: the lock holds before any repaint.
    await _reveal(tester, find.text('Omi Pro · ${l10n.billingMonthly}'));
    await tester.tap(find.text('Omi Pro · ${l10n.billingMonthly}'), warnIfMissed: false);
    await tester.pump();
    expect(usage.checkoutPrices, ['price_unlimited_v2_year']);
    expect(_selected(tester, 'Omi Pro · ${l10n.billingYearly}'), isTrue);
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
    expect(_priceText(tester), _footerPrice(l10n, 30000, 'year'));
    await _reveal(tester, find.text('Omi Pro · ${l10n.billingMonthly}'));
    await tester.tap(find.text('Omi Pro · ${l10n.billingMonthly}'));
    await tester.pump();
    expect(_priceText(tester), _footerPrice(l10n, 3500, 'month'));
  });

  testWidgets('a pending checkout locks the code: "Have a code?" does not open and the promo field is disabled',
      (tester) async {
    final usage = await _pump(tester, prepaidCodes: true)
      ..checkoutGate = Completer<void>();

    expect(_prepaidEntry, findsOneWidget);
    await tester.tap(_upgrade);
    // Same frame as Upgrade: the entry reads the lock at tap time.
    await tester.tap(_prepaidEntry, warnIfMissed: false);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 500));
    expect(find.byType(PrepaidCodeSheet), findsNothing);
    expect(usage.checkoutPrices, ['price_unlimited_v2_year']);

    usage.checkoutGate!.complete();
    await tester.pumpAndSettle();
    await tester.tap(_prepaidEntry);
    await tester.pumpAndSettle();
    expect(find.byType(PrepaidCodeSheet), findsOneWidget, reason: 'the entry opens again once the checkout ended');
  });

  testWidgets('a pending checkout disables the promo field', (tester) async {
    final usage = await _pump(tester)
      ..checkoutGate = Completer<void>();
    await _openPromo(tester);
    await tester.enterText(_promoField, 'SAVE20');
    await tester.tap(_upgrade);
    await tester.pump();
    expect(tester.widget<TextField>(_promoField).enabled, isFalse);
    usage.checkoutGate!.complete();
    await tester.pumpAndSettle();
    expect(tester.widget<TextField>(_promoField).enabled, isTrue);
    expect(tester.widget<TextField>(_promoField).controller!.text, 'SAVE20');
  });

  testWidgets('a prepaid code in flight holds Upgrade, also after its sheet was dismissed', (tester) async {
    final redeem = Completer<ApiResult<PrepaidCodeRedemption>>();
    prepaidCodeRedeemer = (_) => redeem.future;
    addTearDown(() => prepaidCodeRedeemer = redeemPrepaidCode);
    final usage = await _pump(tester, prepaidCodes: true);

    await tester.tap(_prepaidEntry);
    await tester.pumpAndSettle();
    await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), 'OMI-PREPAID');
    await tester.pump();
    await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
    await tester.pump();
    // Dismiss the code sheet before the server answers.
    Navigator.of(tester.element(find.byType(PrepaidCodeSheet))).pop();
    await tester.pumpAndSettle();
    expect(find.byType(PrepaidCodeSheet), findsNothing);

    expect(_upgradeEnabled(tester), isFalse);
    await tester.tap(_upgrade, warnIfMissed: false);
    await tester.pump(const Duration(milliseconds: 100));
    expect(usage.checkouts, isEmpty);

    redeem.complete(const ApiFailure(ApiProblem(ApiProblemKind.rejected, statusCode: 400, detail: 'invalid_code')));
    await tester.pumpAndSettle();
    expect(_upgradeEnabled(tester), isTrue);
    await tester.tap(_upgrade);
    await tester.pump(const Duration(milliseconds: 100));
    expect(usage.checkoutPrices, ['price_unlimited_v2_year']);
  });

  testWidgets('two prepaid codes in flight across a dismiss and reopen: code entry and Upgrade wait for both',
      (tester) async {
    final first = Completer<ApiResult<PrepaidCodeRedemption>>();
    prepaidCodeRedeemer = (_) => first.future;
    addTearDown(() => prepaidCodeRedeemer = redeemPrepaidCode);
    final usage = await _pump(tester, prepaidCodes: true, inSheet: true);

    // Code A, then dismiss its sheet and the plans sheet before the server answers.
    await tester.tap(_prepaidEntry);
    await tester.pumpAndSettle();
    await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), 'OMI-A');
    await tester.pump();
    await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
    await tester.pump();
    Navigator.of(tester.element(find.byType(PrepaidCodeSheet))).pop();
    await tester.pumpAndSettle();
    Navigator.of(tester.element(find.byType(PlansSheet))).pop();
    await tester.pumpAndSettle();
    expect(find.byType(PlansSheet), findsNothing);

    // Reopened: the lock lives outside the sheet.
    await tester.tap(find.byKey(const ValueKey('open_plans')));
    await tester.pumpAndSettle();
    expect(_upgradeEnabled(tester), isFalse);
    await tester.tap(_prepaidEntry, warnIfMissed: false);
    await tester.pumpAndSettle();
    expect(find.byType(PrepaidCodeSheet), findsNothing, reason: 'no second code while one is in flight');
    await tester.tap(_upgrade, warnIfMissed: false);
    await tester.pump(const Duration(milliseconds: 100));
    expect(usage.checkouts, isEmpty);

    // Code B from another surface (the trial paywall shares the lock). A fails while B is still pending.
    final second = Completer<ApiResult<PrepaidCodeRedemption>>();
    final b = usage.trackPrepaidRedemption(() => second.future);
    first.complete(const ApiFailure(ApiProblem(ApiProblemKind.rejected, statusCode: 400, detail: 'invalid_code')));
    await tester.pumpAndSettle();
    expect(usage.prepaidRedemptionInFlight, isTrue);
    expect(_upgradeEnabled(tester), isFalse);
    await tester.tap(_upgrade, warnIfMissed: false);
    await tester.pump(const Duration(milliseconds: 100));
    expect(usage.checkouts, isEmpty, reason: 'A settling does not release B');

    second.complete(const ApiFailure(ApiProblem(ApiProblemKind.rejected, statusCode: 400, detail: 'invalid_code')));
    await b;
    await tester.pumpAndSettle();
    expect(usage.prepaidRedemptionInFlight, isFalse);
    expect(_upgradeEnabled(tester), isTrue);
    await tester.tap(_upgrade);
    await tester.pump(const Duration(milliseconds: 100));
    expect(usage.checkoutPrices, ['price_unlimited_v2_year']);
  });

  testWidgets('a refresh down to one tier moves the selection to it and keeps the period', (tester) async {
    final usage = await _pump(tester, plans: [
      _price('year', 26991),
      _price('month', 2999),
      _price('year', 9999, planId: 'plus'),
      _price('month', 999, planId: 'plus'),
    ]);
    final l10n = _l10n(tester);
    tester.widget<PlanBillingPeriodToggle>(find.byType(PlanBillingPeriodToggle)).onChanged(false);
    await tester.pump();
    await _reveal(tester, find.text('Plus'));
    await tester.tap(find.text('Plus'));
    await tester.pump();
    expect(_priceText(tester), 'Plus · ${l10n.billingRecurringPrice(formatBillingPrice(999, 'usd'), 'month')}');

    usage.debugSetAvailablePlans({'plans': _usdPlans});
    await tester.pump();
    expect(_selected(tester, 'Omi Pro · ${l10n.billingMonthly}'), isTrue);
    expect(_priceText(tester), _footerPrice(l10n, 2999, 'month'));
    expect(_upgradeEnabled(tester), isTrue);
    await tester.tap(_upgrade);
    await tester.pump(const Duration(milliseconds: 100));
    expect(usage.checkoutPrices, ['price_unlimited_v2_month']);
  });

  testWidgets('a refresh that removes the selected tier selects another before cards and footer render',
      (tester) async {
    final usage = await _pump(tester, plans: [
      _price('year', 26991),
      _price('month', 2999),
      _price('year', 9999, planId: 'plus'),
      _price('month', 999, planId: 'plus'),
      _price('year', 49999, planId: 'operator'),
      _price('month', 4999, planId: 'operator'),
    ]);
    final l10n = _l10n(tester);
    expect(_priceText(tester), _footerPrice(l10n, 26991, 'year'));

    usage.debugSetAvailablePlans({
      'plans': <dynamic>[
        _price('year', 9999, planId: 'plus'),
        _price('month', 999, planId: 'plus'),
        _price('year', 49999, planId: 'operator'),
        _price('month', 4999, planId: 'operator'),
      ]
    });
    await tester.pump();
    final cards = tester.widgetList<PlanOptionCard>(find.byType(PlanOptionCard)).toList();
    expect(cards.where((c) => c.isSelected), hasLength(1));
    final selected = cards.firstWhere((c) => c.isSelected);
    expect(selected.title, 'Plus');
    expect(_priceText(tester), 'Plus · ${l10n.billingRecurringPrice(formatBillingPrice(9999, 'usd'), 'year')}');
    expect(_upgrade, findsOneWidget);
    await tester.tap(_upgrade);
    await tester.pump(const Duration(milliseconds: 100));
    expect(usage.checkoutPrices, ['price_plus_year']);
  });

  testWidgets('an Upgrade tap that lands before the refreshed catalog repaints is refused, not redirected',
      (tester) async {
    final usage = await _pump(tester);
    usage.debugSetAvailablePlans({
      'plans': <dynamic>[_price('year', 30000), _price('month', 3500)]
    });
    // No pump: the footer still shows US$269.91 when the tap lands.
    await tester.tap(_upgrade);
    await tester.pump(const Duration(milliseconds: 100));
    expect(usage.checkouts, isEmpty);
    expect(_priceText(tester), _footerPrice(_l10n(tester), 30000, 'year'));
  });

  testWidgets('an empty catalog shows Try Again and no Upgrade; a retry with prices brings the footer back',
      (tester) async {
    final usage = await _pump(tester, plans: const []);
    final l10n = _l10n(tester);
    expect(tester.takeException(), isNull);
    expect(find.text(l10n.unableToLoadPlans), findsOneWidget);
    expect(find.text(l10n.tryAgain), findsOneWidget);
    expect(_upgrade, findsNothing);
    expect(_checkoutPrice, findsNothing);

    usage.debugSetAvailablePlans({'plans': _usdPlans});
    await tester.pump();
    expect(_priceText(tester), _footerPrice(l10n, 26991, 'year'));
  });

  testWidgets('a catalog with only a monthly price shows and sells that price', (tester) async {
    final usage = await _pump(tester, plans: [_price('month', 2999)]);
    final l10n = _l10n(tester);
    expect(find.byType(PlanOptionCard), findsOneWidget);
    expect(_selected(tester, 'Omi Pro · ${l10n.billingMonthly}'), isTrue);
    expect(_priceText(tester), _footerPrice(l10n, 2999, 'month'));
    await tester.tap(_upgrade);
    await tester.pump(const Duration(milliseconds: 100));
    expect(usage.checkoutPrices, ['price_unlimited_v2_month']);
  });

  testWidgets('small phone, large text, keyboard up: the promo field stays usable and keeps focus and code',
      (tester) async {
    await _pump(tester, size: const Size(320, 568), textScale: 1.45, inSheet: true);
    expect(_footer, findsOneWidget);
    await _openPromo(tester);
    await tester.tap(_promoField);
    tester.view.viewInsets = const FakeViewPadding(bottom: 310 * 3);
    await tester.pumpAndSettle();
    await tester.enterText(_promoField, 'SAVE20');
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    final field = tester.getRect(_promoField);
    expect(field.top, greaterThanOrEqualTo(0));
    expect(field.bottom, lessThanOrEqualTo(568 - 310));
    final editable = find.descendant(of: _promoField, matching: find.byType(EditableText));
    expect(tester.widget<EditableText>(editable).focusNode.hasFocus, isTrue);
    expect(tester.widget<TextField>(_promoField).controller!.text, 'SAVE20');

    // An error under the field (a refused code) scrolls too.
    tester.view.viewInsets = FakeViewPadding.zero;
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    expect(tester.widget<TextField>(_promoField).controller!.text, 'SAVE20');
    expect(_regularNote, findsOneWidget);
  });

  for (final locale in const [Locale('de'), Locale('ja'), Locale('ar')]) {
    testWidgets('${locale.languageCode} at 375 points and 1.25x text: cards and footer lay out without overflow',
        (tester) async {
      await _pump(tester, size: const Size(375, 667), textScale: 1.25, locale: locale, prepaidCodes: true);
      expect(tester.takeException(), isNull);
      expect(_footer, findsOneWidget);
      await _reveal(tester, find.byType(PlanOptionCard).last);
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets('at the largest text size the checkout scrolls with the body instead of covering it', (tester) async {
    await _pump(tester, textScale: 3.1);
    final l10n = _l10n(tester);

    expect(_footer, findsNothing);
    await _reveal(tester, _upgrade);
    expect(find.descendant(of: _inList, matching: _upgrade), findsOneWidget);
    expect(find.descendant(of: _inList, matching: _checkoutPrice), findsOneWidget);
    await _reveal(tester, find.text(l10n.privacyPolicy));
    expect(find.descendant(of: _inList, matching: find.text(l10n.termsOfService)), findsOneWidget);
  });

  testWidgets('a paid owner keeps the sheet as it was: annual total, desktop lines, no footer or links',
      (tester) async {
    await _pump(
      tester,
      subscription: Subscription(
        plan: PlanType.unlimitedV2,
        status: SubscriptionStatus.active,
        stripeSubscriptionId: 'sub_1',
        currentPriceId: 'price_unlimited_v2_month',
      ),
      plans: [_price('year', 26991), _price('month', 2999, active: true)],
    );
    final l10n = _l10n(tester);

    expect(_footer, findsNothing);
    expect(_checkoutPrice, findsNothing);
    expect(find.byType(PlanLegalLinks), findsNothing);
    await _reveal(tester, find.text('Omi Pro · ${l10n.billingMonthly}'));
    expect(find.text(l10n.annualBillingSummary(12, formatBillingPrice(26991, 'usd'))), findsOneWidget);
    expect(find.text(l10n.worksOnDesktop), findsNWidgets(2));
    await _reveal(tester, _upgrade);
    expect(find.descendant(of: _inList, matching: find.text(l10n.continueText)), findsOneWidget);
  });

  // Last in the file: the phone's fonts stay loaded for the rest of the run.
  group('real fonts', () {
    setUpAll(() async {
      await loadFonts();
      // iOS's default text families, as the trial paywall's real-font test loads them.
      for (final family in ['CupertinoSystemText', 'CupertinoSystemDisplay']) {
        final loader = FontLoader(family);
        for (final weight in ['REGULAR', 'MEDIUM', 'BOLD']) {
          loader.addFont(sfProFont('SFPRODISPLAY$weight.OTF'));
        }
        await loader.load();
      }
    });

    testWidgets('a paid owner in German at 375 points and 1.25x text keeps the annual price beside its title',
        (tester) async {
      debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
      await _pump(
        tester,
        size: const Size(375, 667),
        textScale: 1.25,
        locale: const Locale('de'),
        subscription: Subscription(
          plan: PlanType.unlimitedV2,
          status: SubscriptionStatus.active,
          stripeSubscriptionId: 'sub_1',
          currentPriceId: 'price_unlimited_v2_month',
        ),
        plans: [_price('year', 26991), _price('month', 2999, active: true)],
      );
      final l10n = _l10n(tester);
      expect(tester.takeException(), isNull);
      final title = find.text('Omi Pro · ${l10n.billingYearly}');
      final price = find.text(l10n.billingRecurringPrice(formatBillingPrice(26991, 'usd'), 'year'));
      await _reveal(tester, title);
      final card = tester.widget<PlanOptionCard>(find.ancestor(of: title, matching: find.byType(PlanOptionCard)));
      expect(card.wrapPrice, isFalse);
      expect(find.ancestor(of: price, matching: find.byType(Wrap)), findsNothing);
      expect(tester.getTopLeft(price).dy, tester.getTopLeft(title).dy, reason: 'same line as on main');
      expect(tester.getTopLeft(price).dx, greaterThan(tester.getTopRight(title).dx));
      debugDefaultTargetPlatformOverride = null;
    });
  });
}
