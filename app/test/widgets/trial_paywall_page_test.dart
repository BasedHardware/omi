import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/providers/usage_provider.dart';

// The trial paywall must lay out without overflow on the narrowest phones Omi supports, on every
// carousel slide, with a long yearly price. Fixed pixel widths in the slide art were the regression.

const _offer = PaywallOffer(
  tierId: 'unlimited',
  monthly: PaywallPrice(priceId: 'm', interval: 'month', amountMinor: 2999, currency: 'usd'),
  yearly: PaywallPrice(priceId: 'y', interval: 'year', amountMinor: 26991, currency: 'usd'),
);

Future<void> _pump(WidgetTester tester, Size size, {String source = 'onboarding'}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ChangeNotifierProvider(
      create: (_) => UsageProvider(),
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: TrialPaywallPage(source: source, offer: _offer, now: DateTime(2026, 10, 18)),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

void main() {
  for (final size in const [Size(320, 568), Size(360, 640), Size(430, 932)]) {
    testWidgets('every carousel slide fits at ${size.width.toInt()}pt', (tester) async {
      await _pump(tester, size);
      expect(tester.takeException(), isNull);
      // On the smallest phone the pinned footer leaves room for only the header; scroll to the carousel.
      final vertical = find.byWidgetPredicate((w) => w is Scrollable && w.axisDirection == AxisDirection.down);
      await tester.scrollUntilVisible(find.byType(PageView), 100, scrollable: vertical.first);
      await tester.pumpAndSettle();
      final pageView = find.byType(PageView);
      for (var i = 0; i < 4; i++) {
        await tester.drag(pageView, const Offset(-400, 0));
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull, reason: 'slide ${i + 2} overflowed at ${size.width}');
      }
      expect(find.text('Try for US\$0.00'), findsOneWidget);
    });
  }

  testWidgets(
      'scrolling to the plans shows the monthly price, the yearly charge with its per-month line and the saving',
      (tester) async {
    await _pump(tester, const Size(320, 568));
    final vertical = find.byWidgetPredicate((w) => w is Scrollable && w.axisDirection == AxisDirection.down);
    await tester.scrollUntilVisible(find.text('US\$29.99/mo'), 200, scrollable: vertical.first);
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    expect(find.text('US\$29.99/mo'), findsOneWidget);
    expect(find.text('US\$269.91/year'), findsOneWidget);
    expect(find.textContaining('US\$22.49/mo'), findsWidgets);
    expect(find.textContaining('Billed yearly at'), findsNothing);
    expect(find.textContaining('Save 25%'), findsOneWidget);
  });

  testWidgets('from the phone-call screens the headline is about calls, and never says to keep recording',
      (tester) async {
    await _pump(tester, const Size(393, 852), source: 'phone_calls');
    expect(find.text('Record your phone calls with Omi'), findsOneWidget);
    expect(find.text("Here's how your free trial works."), findsNothing);
  });

  testWidgets('code holders are told where their code goes, beside the trial terms', (tester) async {
    await _pump(tester, const Size(320, 568));
    expect(tester.takeException(), isNull);
    expect(find.text('7 days free, then US\$269.91/year'), findsWidgets);
    expect(find.byKey(const Key('trial_paywall_code_hint')), findsOneWidget);
    expect(find.text('Have an Omi Pro code? Add it on the next screen.'), findsOneWidget);
  });

  testWidgets("Android's navigation bar takes the page's own colour, with dark icons", (tester) async {
    await _pump(tester, const Size(360, 640));
    final page = tester.widget<Scaffold>(find.byType(Scaffold).first);
    expect(SystemChrome.latestStyle?.systemNavigationBarColor, page.backgroundColor);
    expect(SystemChrome.latestStyle?.systemNavigationBarIconBrightness, Brightness.dark);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));
}
