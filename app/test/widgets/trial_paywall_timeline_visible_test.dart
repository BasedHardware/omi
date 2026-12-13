import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:intl/intl.dart';
import 'package:provider/provider.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/pages/settings/widgets/plans/play_plans_content.dart';
import 'package:omi/pages/settings/widgets/plans/prepaid_code_sheet.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/usage_provider.dart';

import '../helpers/real_fonts.dart';

// The trial timeline's "In 7 days" row says when the first charge happens, and at the default text size it
// sits under the pinned footer on the iPhone 17 Pro and below the fold on the iPhone SE. The footer states the
// same first charge date beside the button, whole on the first screen, at the default text size too.

const _offer = PaywallOffer(
  tierId: 'unlimited',
  monthly: PaywallPrice(priceId: 'm', interval: 'month', amountMinor: 2999, currency: 'usd'),
  yearly: PaywallPrice(priceId: 'y', interval: 'year', amountMinor: 26991, currency: 'usd'),
);

/// Google Play's own strings and a 3-day Play trial: the footer must follow Play's length, not 7 days.
const _playOffer = PaywallOffer(
  tierId: 'unlimited',
  monthly: PaywallPrice(
      priceId: 'monthly',
      interval: 'month',
      amountMinor: 2999,
      currency: 'usd',
      display: 'US\$29.99',
      trialDisplay: 'Free',
      trialDays: 3),
  yearly: PaywallPrice(
      priceId: 'yearly',
      interval: 'year',
      amountMinor: 26991,
      currency: 'usd',
      display: 'US\$269.91',
      trialDisplay: 'Free',
      trialDays: 3),
);

class _Usage extends UsageProvider {
  _Usage({this.play = false});

  final bool play;

  @override
  UserSubscriptionResponse get subscription => UserSubscriptionResponse(
        trialEligible: true,
        subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
        transcriptionSecondsUsed: 0,
        transcriptionSecondsLimit: 18000,
        wordsTranscribedUsed: 0,
        insightsGainedUsed: 0,
        showSubscriptionUi: true,
      );

  @override
  bool get billingProviderUnknown => false;

  @override
  bool get playBilledPurchaser => play;

  @override
  bool get canRedeemPrepaidCode => play;
}

class _Auth extends AuthenticationProvider {
  _Auth() : super(initializeListeners: false);
}

final _today = DateTime(2026, 12, 13);

Future<void> _pump(
  WidgetTester tester, {
  required TargetPlatform platform,
  required Size size,
  required EdgeInsets padding,
  required Locale locale,
  bool play = false,
}) async {
  debugDefaultTargetPlatformOverride = platform;
  addTearDown(() => debugDefaultTargetPlatformOverride = null);
  tester.view.physicalSize = size * 3;
  tester.view.devicePixelRatio = 3;
  tester.view.padding = FakeViewPadding(top: padding.top * 3, bottom: padding.bottom * 3);
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    MultiProvider(
      providers: [
        ChangeNotifierProvider<UsageProvider>(create: (_) => _Usage(play: play)),
        ChangeNotifierProvider<AuthenticationProvider>(create: (_) => _Auth()),
      ],
      child: MaterialApp(
        locale: locale,
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: TrialPaywallPage(
          source: 'onboarding',
          offer: play ? _playOffer : _offer,
          now: _today,
          checkout: (_, __, ___) async => PaywallCheckoutOutcome.failed,
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

/// The footer's first charge sentence names the timeline's own charge date, and it sits whole on the first
/// screen between the price line and the button, with the button whole above the bottom inset.
void _expectFirstChargeInFooter(WidgetTester tester,
    {required Locale locale, required int trialDays, required Size size, required EdgeInsets padding}) {
  expect(tester.takeException(), isNull);
  final date = DateFormat.yMMMd(locale.toString()).format(_today.add(Duration(days: trialDays)));
  final timeline = find.byKey(const Key('trial_paywall_timeline'), skipOffstage: false);
  expect(find.descendant(of: timeline, matching: find.text(date, skipOffstage: false), skipOffstage: false),
      findsOneWidget,
      reason: 'the timeline charge row carries $date');

  final footer = find.byKey(const Key('trial_paywall_footer'));
  final line = find.descendant(of: footer, matching: find.byKey(const Key('trial_paywall_first_charge_date')));
  expect(line, findsOneWidget, reason: 'the first charge date is beside the button at the default text size');
  expect(tester.widget<Text>(line).data, lookupAppLocalizations(locale).paywallTrialFirstChargeOn(date));

  final page = tester.getRect(find.byType(ListView));
  final footerRect = tester.getRect(footer);
  final lineRect = tester.getRect(line);
  final price = tester.getRect(find.byKey(const Key('trial_paywall_price_terms')));
  final cta = tester.getRect(find.byKey(const Key('trial_paywall_cta')));
  expect(page.bottom, lessThanOrEqualTo(footerRect.top), reason: 'the footer does not cover the page');
  expect(lineRect.top, greaterThanOrEqualTo(price.bottom), reason: 'under the price line');
  expect(lineRect.bottom, lessThanOrEqualTo(cta.top), reason: 'above the button');
  expect(lineRect.top, greaterThanOrEqualTo(footerRect.top));
  expect(cta.bottom, lessThanOrEqualTo(size.height - padding.bottom), reason: 'the button stays whole on screen');
}

void main() {
  setUpAll(loadFonts);

  for (final (name, size, padding) in const [
    ('iPhone 17 Pro', Size(402, 874), EdgeInsets.only(top: 62, bottom: 34)),
    ('iPhone SE', Size(375, 667), EdgeInsets.only(top: 20)),
  ]) {
    for (final locale in const [Locale('en'), Locale('de'), Locale('ja'), Locale('ar')]) {
      testWidgets('${locale.languageCode} $name: the footer states the first charge date at the default text size',
          (tester) async {
        await _pump(tester, platform: TargetPlatform.iOS, size: size, padding: padding, locale: locale);
        _expectFirstChargeInFooter(tester, locale: locale, trialDays: 7, size: size, padding: padding);
        debugDefaultTargetPlatformOverride = null;
      });
    }
  }

  testWidgets(
      'en Android 360x640, Google Play: the footer states the Play trial first charge date over the Play '
      'disclosure and the code entry', (tester) async {
    const size = Size(360, 640);
    const padding = EdgeInsets.only(top: 24, bottom: 48);
    await _pump(tester,
        platform: TargetPlatform.android, size: size, padding: padding, locale: const Locale('en'), play: true);
    final footer = find.byKey(const Key('trial_paywall_footer'));
    expect(find.descendant(of: footer, matching: find.byType(PlayBillingDisclosure)), findsOneWidget);
    expect(find.descendant(of: footer, matching: find.byType(PrepaidCodeEntry)), findsOneWidget);
    _expectFirstChargeInFooter(tester, locale: const Locale('en'), trialDays: 3, size: size, padding: padding);
    expect(tester.widget<Text>(find.byKey(const Key('trial_paywall_first_charge_date'))).data,
        'If you start today, first charge around Dec 16, 2026');
    debugDefaultTargetPlatformOverride = null;
  });
}
