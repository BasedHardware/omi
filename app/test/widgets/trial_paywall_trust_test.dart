import 'dart:async';

import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/usage_provider.dart';

// The trial paywall's trust pass: Terms and Privacy at the button, one dated charge row, a header
// where Restore never runs into the brand, and a price line, button and legal line that stay on
// screen at a large text size. The button still opens the same checkout with the same plan.

const _offer = PaywallOffer(
  tierId: 'unlimited',
  monthly: PaywallPrice(priceId: 'm', interval: 'month', amountMinor: 2999, currency: 'usd'),
  yearly: PaywallPrice(priceId: 'y', interval: 'year', amountMinor: 26991, currency: 'usd'),
);

/// iPhone 17 Pro in points, with its safe areas.
const _phone = Size(402, 874);
// The test font draws every glyph as a full square, about twice as wide as SF Pro, so 2x here lays
// out like the largest accessibility size does on a phone. The simulator shots check the real 3.12x.
const _largeText = 2.0;

class _Usage extends UsageProvider {
  _Usage({this.eligible = true});

  bool eligible;

  /// The server's answer changes while the page is open (e.g. after the yearly-cancel refresh).
  void loseTrial() {
    eligible = false;
    notifyListeners();
  }

  @override
  UserSubscriptionResponse get subscription => UserSubscriptionResponse(
        trialEligible: eligible,
        subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
        transcriptionSecondsUsed: 0,
        transcriptionSecondsLimit: 18000,
        wordsTranscribedUsed: 0,
        insightsGainedUsed: 0,
        showSubscriptionUi: true,
      );
}

class _Auth extends AuthenticationProvider {
  _Auth() : super(initializeListeners: false);

  final opened = <String>[];

  @override
  void openTermsOfService() => opened.add('terms');

  @override
  void openPrivacyPolicy() => opened.add('privacy');
}

typedef _Call = ({String priceId, String interval, int amountMinor, String tierId});

Future<(_Auth, List<_Call>)> _pump(WidgetTester tester,
    {double textScale = 1, Future<PaywallCheckoutOutcome> Function()? checkout, _Usage? usage, Clock? clock}) async {
  tester.view.physicalSize = _phone * 3;
  tester.view.devicePixelRatio = 3;
  tester.view.padding = const FakeViewPadding(top: 62 * 3, bottom: 34 * 3);
  addTearDown(tester.view.reset);
  final auth = _Auth();
  final calls = <_Call>[];
  await tester.pumpWidget(
    MultiProvider(
      providers: [
        ChangeNotifierProvider<UsageProvider>(create: (_) => usage ?? _Usage()),
        ChangeNotifierProvider<AuthenticationProvider>.value(value: auth),
      ],
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        builder: (context, child) => MediaQuery(
          data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(textScale)),
          child: child!,
        ),
        home: TrialPaywallPage(
          source: 'onboarding',
          offer: _offer,
          now: clock == null ? DateTime(2026, 11, 22) : null,
          clock: clock,
          checkout: (_, price, tierId) async {
            calls.add(
                (priceId: price.priceId, interval: price.interval, amountMinor: price.amountMinor, tierId: tierId));
            if (checkout != null) return checkout();
            return PaywallCheckoutOutcome.failed;
          },
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
  return (auth, calls);
}

/// Fully inside the visible screen, not under the status bar or the home indicator.
void _expectOnScreen(WidgetTester tester, Finder finder, String what) {
  expect(finder, findsOneWidget, reason: what);
  final rect = tester.getRect(finder);
  expect(rect.top, greaterThanOrEqualTo(0), reason: '$what top');
  expect(rect.bottom, lessThanOrEqualTo(_phone.height - 34), reason: '$what bottom');
}

void main() {
  testWidgets('Terms of Use and Privacy Policy sit at the bottom, under the code hint, and open their pages',
      (tester) async {
    final (auth, _) = await _pump(tester);
    expect(tester.takeException(), isNull);
    final terms = find.byKey(const Key('trial_paywall_terms'));
    final privacy = find.byKey(const Key('trial_paywall_privacy'));
    expect(find.text('Terms of Use'), findsOneWidget);
    expect(find.text('Privacy Policy'), findsOneWidget);
    final hint = tester.getRect(find.byKey(const Key('trial_paywall_code_hint')));
    for (final link in [terms, privacy]) {
      final rect = tester.getRect(link);
      expect(rect.top, greaterThanOrEqualTo(hint.bottom), reason: 'legal line is last, under the code hint');
      expect(rect.height, greaterThanOrEqualTo(44), reason: '44pt target');
      expect(rect.width, greaterThanOrEqualTo(44), reason: '44pt target');
    }
    await tester.tap(terms);
    await tester.tap(privacy);
    expect(auth.opened, ['terms', 'privacy']);
  });

  testWidgets('the timeline carries one dated charge row', (tester) async {
    await _pump(tester);
    // The timeline sits under the carousel, below the fold with the test font.
    await tester.ensureVisible(find.byKey(const Key('trial_paywall_timeline'), skipOffstage: false));
    await tester.pumpAndSettle();
    expect(find.text('Nov 22, 2026'), findsOneWidget);
    expect(find.text('Nov 29, 2026'), findsOneWidget, reason: 'only the charge row carries the trial end date');
    expect(find.text('Today'), findsOneWidget);
    expect(find.text('In 7 days'), findsOneWidget);
  });

  testWidgets('the carousel says its first title once', (tester) async {
    await _pump(tester);
    final carousel = find.byType(PageView);
    expect(
        find.descendant(of: carousel, matching: find.text('Unlimited summaries, always open on Pro')), findsOneWidget);
  });

  test('every language ties the summaries line to Pro', () {
    for (final locale in AppLocalizations.supportedLocales) {
      expect(lookupAppLocalizations(locale).paywallTrialSlideSummariesTitle, contains('Pro'), reason: '$locale');
    }
  });

  test('every language names the 1,000 questions a month instead of promising unlimited ones', () {
    for (final locale in AppLocalizations.supportedLocales) {
      final l10n = lookupAppLocalizations(locale);
      for (final line in [l10n.paywallTrialSlideAskTitle, l10n.paywallTrialFeatureAsk]) {
        expect(line.replaceAll(RegExp(r'[\s\u00A0\u202F.,]'), ''), contains('1000'), reason: '$locale: $line');
      }
    }
  });

  testWidgets('at the default text size the header stays 44pt tall', (tester) async {
    await _pump(tester);
    expect(tester.getRect(find.byKey(const Key('trial_paywall_restore'))).height, 44);
    expect(tester.getRect(find.byKey(const Key('trial_paywall_close'))).height, 44);
    expect(tester.getRect(find.text('Omi Pro').first).center.dx, _phone.width / 2);
  });

  testWidgets('at a large text size Restore never overlaps the brand or Close', (tester) async {
    await _pump(tester, textScale: _largeText);
    expect(tester.takeException(), isNull);
    final restore = tester.getRect(find.byKey(const Key('trial_paywall_restore')));
    final brand = tester.getRect(find.text('Omi Pro').first);
    final close = tester.getRect(find.byKey(const Key('trial_paywall_close')));
    expect(restore.right, lessThanOrEqualTo(brand.left), reason: 'Restore $restore vs brand $brand');
    expect(brand.right, lessThanOrEqualTo(close.left), reason: 'brand $brand vs Close $close');
  });

  testWidgets('at a large text size the price, button and legal line show without scrolling', (tester) async {
    await _pump(tester, textScale: _largeText);
    expect(tester.takeException(), isNull);
    _expectOnScreen(tester, find.byKey(const Key('trial_paywall_price_terms')), 'price line');
    _expectOnScreen(tester, find.byKey(const Key('trial_paywall_cta')), 'button');
    _expectOnScreen(tester, find.byKey(const Key('trial_paywall_terms')), 'Terms of Use');
    _expectOnScreen(tester, find.byKey(const Key('trial_paywall_privacy')), 'Privacy Policy');
    final priceTop = tester.getRect(find.byKey(const Key('trial_paywall_price_terms'))).top;
    expect(priceTop, greaterThan(_phone.height * 0.3), reason: 'the pinned footer leaves the page room');
  });

  testWidgets('at the default text size the footer keeps main\'s order: button, cancel note, code hint',
      (tester) async {
    await _pump(tester);
    final cta = tester.getRect(find.byKey(const Key('trial_paywall_cta')));
    final note = tester.getRect(find.text('Cancel anytime. No fees, no penalties.'));
    final hint = tester.getRect(find.byKey(const Key('trial_paywall_code_hint')));
    final legal = tester.getRect(find.byKey(const Key('trial_paywall_privacy')));
    expect(note.top, greaterThanOrEqualTo(cta.bottom));
    expect(hint.top, greaterThanOrEqualTo(note.bottom));
    expect(legal.top, greaterThanOrEqualTo(hint.bottom));
    expect(legal.bottom, lessThanOrEqualTo(_phone.height - 34));
    final noteStyle = tester.widget<Text>(find.text('Cancel anytime. No fees, no penalties.')).style!;
    expect(noteStyle.color, const Color(0xFF2E9E4F), reason: 'unchanged from main: green');
    expect(noteStyle.fontWeight, FontWeight.w600);
  });

  testWidgets('the legal links ignore taps while a checkout is pending', (tester) async {
    final pending = Completer<PaywallCheckoutOutcome>();
    final (auth, calls) = await _pump(tester, checkout: () => pending.future);
    await tester.tap(find.byKey(const Key('trial_paywall_cta')));
    await tester.pump();
    expect(calls, hasLength(1));
    await tester.tap(find.byKey(const Key('trial_paywall_terms')), warnIfMissed: false);
    await tester.tap(find.byKey(const Key('trial_paywall_privacy')), warnIfMissed: false);
    expect(auth.opened, isEmpty);
    pending.complete(PaywallCheckoutOutcome.failed);
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('trial_paywall_terms')));
    expect(auth.opened, ['terms']);
  });

  testWidgets('at accessibility text sizes the cancel note and code hint scroll with the page', (tester) async {
    await _pump(tester, textScale: _largeText);
    final list = find.byType(ListView);
    await tester.scrollUntilVisible(find.byKey(const Key('trial_paywall_code_hint')), 200,
        scrollable: find.descendant(of: list, matching: find.byType(Scrollable)).first);
    await tester.pumpAndSettle();
    // The timeline's date chip (unchanged here) overflows in the wide test font once scrolled into view.
    tester.takeException();
    expect(find.descendant(of: list, matching: find.byKey(const Key('trial_paywall_code_hint'))), findsOneWidget);
    expect(find.descendant(of: list, matching: find.text('Cancel anytime. No fees, no penalties.')), findsOneWidget);
  });

  testWidgets('the button still opens the yearly trial checkout for the same plan', (tester) async {
    final (_, calls) = await _pump(tester);
    await tester.tap(find.byKey(const Key('trial_paywall_cta')));
    await tester.pump();
    expect(calls, [(priceId: 'y', interval: 'year', amountMinor: 26991, tierId: 'unlimited')]);
    expect(find.text('Try for US\$0.00'), findsOneWidget);
    expect(find.text('7 days free, then US\$269.91/year'), findsWidgets);
  });

  // App Review 3.1.2: the amount billed is the most prominent price. The per-month equivalent is the
  // smaller line, on the Yearly card and under the price line above the button.
  double fontSize(WidgetTester tester, Finder text) {
    final widget = tester.widget<Text>(text);
    return (widget.style ?? (widget.textSpan! as TextSpan).children!.first.style!).fontSize!;
  }

  Future<void> showCard(WidgetTester tester, Finder card) async {
    await tester.scrollUntilVisible(card, 200,
        scrollable: find.descendant(of: find.byType(ListView), matching: find.byType(Scrollable)).first);
    await tester.pumpAndSettle();
  }

  testWidgets('Yearly leads with the billed amount; the per-month equivalent is the smaller line', (tester) async {
    await _pump(tester);
    final yearly = find.byKey(const Key('trial_paywall_yearly'));
    await showCard(tester, yearly);
    final billed = find.descendant(of: yearly, matching: find.text('US\$269.91/year'));
    final perMonth = find.descendant(of: yearly, matching: find.textContaining('US\$22.49/mo'));
    expect(billed, findsOneWidget);
    expect(perMonth, findsOneWidget);
    expect(fontSize(tester, billed), greaterThan(fontSize(tester, perMonth)));
    expect(tester.getRect(billed).top, lessThan(tester.getRect(perMonth).top), reason: 'billed amount first');
    expect(find.descendant(of: yearly, matching: find.text('US\$29.99/mo')), findsNothing, reason: 'no struck price');

    final terms = find.byKey(const Key('trial_paywall_price_terms'));
    final termsPerMonth = find.byKey(const Key('trial_paywall_price_per_month'));
    expect(tester.widget<Text>(terms).data, '7 days free, then US\$269.91/year');
    expect(tester.widget<Text>(termsPerMonth).data, 'US\$22.49/mo');
    expect(fontSize(tester, terms), greaterThan(fontSize(tester, termsPerMonth)));
    expect(tester.getRect(terms).bottom, lessThanOrEqualTo(tester.getRect(termsPerMonth).top));
    expect(
        tester.getRect(termsPerMonth).bottom, lessThan(tester.getRect(find.byKey(const Key('trial_paywall_cta'))).top));
    expect(find.textContaining('billed yearly at'), findsNothing);
    // The timeline's charge row sits under the footer at this size: the date stays beside the button too.
    expect(tester.widget<Text>(find.byKey(const Key('trial_paywall_first_charge_date'))).data,
        'If you start today, first charge around Nov 29, 2026');
    // 4.5:1 on the paper background: the secondary grey, never the tertiary one.
    expect(tester.widget<Text>(termsPerMonth).style!.color, const Color(0xFF6E6E73));
    final cardLine = (tester.widget<Text>(perMonth).textSpan! as TextSpan).children!.first.style!.color;
    expect(cardLine, const Color(0xFF6E6E73));
  });

  testWidgets('Monthly is unchanged: its card and price line show the monthly charge only', (tester) async {
    await _pump(tester);
    final monthly = find.byKey(const Key('trial_paywall_monthly'));
    await showCard(tester, monthly);
    await tester.tap(monthly);
    await tester.pumpAndSettle();
    expect(find.descendant(of: monthly, matching: find.text('US\$29.99/mo')), findsOneWidget);
    expect(find.descendant(of: monthly, matching: find.text('Billed monthly')), findsOneWidget);
    expect(tester.widget<Text>(find.byKey(const Key('trial_paywall_price_terms'))).data,
        '7 days free, then US\$29.99/month');
    expect(find.byKey(const Key('trial_paywall_price_per_month')), findsNothing);

    await tester.tap(find.byKey(const Key('trial_paywall_yearly')));
    await tester.pumpAndSettle();
    expect(tester.widget<Text>(find.byKey(const Key('trial_paywall_price_terms'))).data,
        '7 days free, then US\$269.91/year');
    expect(find.byKey(const Key('trial_paywall_price_per_month')), findsOneWidget);
  });

  testWidgets(
      'at accessibility text sizes the price line keeps the billed amount and leaves the per-month line to '
      'the Yearly card', (tester) async {
    await _pump(tester, textScale: _largeText);
    tester.takeException();
    expect(tester.widget<Text>(find.byKey(const Key('trial_paywall_price_terms'))).data,
        '7 days free, then US\$269.91/year');
    expect(find.byKey(const Key('trial_paywall_price_per_month')), findsNothing);
    _expectOnScreen(tester, find.byKey(const Key('trial_paywall_price_terms')), 'price line');
    // The dated timeline scrolls away at this size: the first charge's date stays beside the button.
    final date = find.byKey(const Key('trial_paywall_first_charge_date'));
    expect(tester.widget<Text>(date).data, 'If you start today, first charge around Nov 29, 2026');
    _expectOnScreen(tester, date, 'first charge date');
    expect(
        tester.getRect(date).bottom, lessThanOrEqualTo(tester.getRect(find.byKey(const Key('trial_paywall_cta'))).top));
    _expectOnScreen(tester, find.byKey(const Key('trial_paywall_cta')), 'button');
  });

  testWidgets('the first charge date leaves the button when the reader can no longer start the trial', (tester) async {
    final usage = _Usage();
    await _pump(tester, textScale: _largeText, usage: usage);
    tester.takeException();
    final date = find.byKey(const Key('trial_paywall_first_charge_date'));
    expect(date, findsOneWidget);
    usage.loseTrial();
    await tester.pumpAndSettle();
    tester.takeException();
    expect(date, findsNothing, reason: 'no trial to date once eligibility is gone');
    expect(find.byKey(const Key('trial_paywall_price_terms')), findsOneWidget);
  });

  testWidgets('a reader without a trial never sees the first charge date', (tester) async {
    await _pump(tester, textScale: _largeText, usage: _Usage(eligible: false));
    tester.takeException();
    expect(find.byKey(const Key('trial_paywall_first_charge_date')), findsNothing);
  });

  testWidgets('the estimated first charge date moves on when the local day changes on an open page', (tester) async {
    var time = DateTime(2026, 11, 22, 23, 59, 30);
    await _pump(tester, textScale: _largeText, clock: Clock(() => time));
    tester.takeException();
    final date = find.byKey(const Key('trial_paywall_first_charge_date'));
    expect(tester.widget<Text>(date).data, 'If you start today, first charge around Nov 29, 2026');
    time = DateTime(2026, 11, 23, 0, 0, 5);
    await tester.pump(const Duration(seconds: 36));
    tester.takeException();
    expect(tester.widget<Text>(date).data, 'If you start today, first charge around Nov 30, 2026');
  });
}
