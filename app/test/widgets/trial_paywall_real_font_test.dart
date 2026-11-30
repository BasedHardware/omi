import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/providers/usage_provider.dart';

import '../helpers/sfpro_font_fixtures.dart';
import 'guided_voice_render_test.dart' show loadFonts;

// The trial paywall laid out with the real SF Pro metrics an iPhone uses, not the square test glyphs:
// long Restore labels keep their full size at the default text size, a small phone at the first
// accessibility size still shows the price line and the button, and at the largest accessibility size
// the brand is whole, the dates read as words, the price line sits right above the button and the
// footer leaves the page most of the screen.

const _offer = PaywallOffer(
  tierId: 'unlimited',
  monthly: PaywallPrice(priceId: 'm', interval: 'month', amountMinor: 2999, currency: 'usd'),
  yearly: PaywallPrice(priceId: 'y', interval: 'year', amountMinor: 26991, currency: 'usd'),
);

/// iOS's largest accessibility text size (AX5): body text 17pt -> 53pt.
const _largestText = 53 / 17;
const _phones = [Size(402, 874), Size(375, 667)];

Future<void> _pump(WidgetTester tester, {required Size size, Locale? locale, double textScale = 1}) async {
  debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
  tester.view.physicalSize = size * 3;
  tester.view.devicePixelRatio = 3;
  tester.view.padding = const FakeViewPadding(top: 47 * 3, bottom: 34 * 3);
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ChangeNotifierProvider<UsageProvider>(
      create: (_) => UsageProvider(),
      child: MaterialApp(
        locale: locale,
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        builder: (context, child) =>
            MediaQuery(data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(textScale)), child: child!),
        home: TrialPaywallPage(source: 'onboarding', offer: _offer, now: DateTime(2026, 11, 22)),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

/// How much the Restore label is scaled down by its slot: 1.0 means its full size.
double _restoreScale(WidgetTester tester, String label) {
  final text = find.descendant(of: find.byKey(const Key('trial_paywall_restore')), matching: find.text(label));
  final natural = tester.renderObject<RenderBox>(text).size.width;
  return tester.getRect(text).width / natural;
}

void main() {
  setUpAll(() async {
    await loadFonts();
    for (final family in ['CupertinoSystemText', 'CupertinoSystemDisplay']) {
      final loader = FontLoader(family);
      for (final weight in ['REGULAR', 'MEDIUM', 'BOLD']) {
        loader.addFont(sfProFont('SFPRODISPLAY$weight.OTF'));
      }
      await loader.load();
    }
  });

  for (final (locale, label) in const [(Locale('de'), 'Wiederherstellen'), (Locale('ru'), 'Восстановить')]) {
    testWidgets('${locale.languageCode} Restore keeps its full size at 375pt and the default text size',
        (tester) async {
      await _pump(tester, size: const Size(375, 667), locale: locale);
      expect(tester.takeException(), isNull);
      expect(_restoreScale(tester, label), closeTo(1, 0.001));
      final restore = tester.getRect(find.byKey(const Key('trial_paywall_restore')));
      final brand = tester.getRect(find.byKey(const Key('trial_paywall_brand')));
      expect(restore.right, lessThanOrEqualTo(brand.left), reason: 'Restore $restore vs brand $brand');
      debugDefaultTargetPlatformOverride = null;
    });
  }

  testWidgets('320x568 at 1.6x lays out without overflow, price line and button on screen', (tester) async {
    await _pump(tester, size: const Size(320, 568), textScale: 1.6);
    expect(tester.takeException(), isNull);
    for (final key in const ['trial_paywall_price_terms', 'trial_paywall_cta']) {
      final rect = tester.getRect(find.byKey(Key(key)));
      expect(rect.top, greaterThanOrEqualTo(0), reason: key);
      expect(rect.bottom, lessThanOrEqualTo(568 - 34), reason: key);
    }
    debugDefaultTargetPlatformOverride = null;
  });

  for (final size in _phones) {
    final name = '${size.width.toInt()}x${size.height.toInt()}';

    testWidgets('$name at the largest text size: footer under 40% of the screen, button and legal line on screen',
        (tester) async {
      await _pump(tester, size: size, textScale: _largestText);
      expect(tester.takeException(), isNull);
      final footer = tester.getRect(find.byKey(const Key('trial_paywall_footer')));
      expect(footer.height, lessThanOrEqualTo(size.height * 0.4 + 0.5), reason: 'footer $footer');
      for (final key in const ['trial_paywall_cta', 'trial_paywall_terms', 'trial_paywall_privacy']) {
        final rect = tester.getRect(find.byKey(Key(key)));
        expect(rect.top, greaterThanOrEqualTo(footer.top), reason: key);
        expect(rect.bottom, lessThanOrEqualTo(size.height - 34), reason: key);
      }
      // The whole price line is on screen right above the button, without scrolling.
      final price = tester.getRect(find.byKey(const Key('trial_paywall_price_terms')));
      final cta = tester.getRect(find.byKey(const Key('trial_paywall_cta')));
      expect(price.top, greaterThanOrEqualTo(footer.top), reason: 'price $price');
      expect(price.bottom, lessThanOrEqualTo(cta.top), reason: 'price $price above button $cta');
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('$name at the largest text size the brand is whole and the dates read as words', (tester) async {
      await _pump(tester, size: size, textScale: _largestText);
      final brand = tester.renderObject<RenderParagraph>(
          find.descendant(of: find.byKey(const Key('trial_paywall_brand')), matching: find.byType(RichText)));
      expect(brand.didExceedMaxLines, isFalse, reason: 'brand is not ellipsized');
      final restore = tester.getRect(find.byKey(const Key('trial_paywall_restore')));
      final brandRect = tester.getRect(find.byKey(const Key('trial_paywall_brand')));
      final close = tester.getRect(find.byKey(const Key('trial_paywall_close')));
      expect(restore.right, lessThanOrEqualTo(brandRect.left));
      expect(brandRect.right, lessThanOrEqualTo(close.left));
      final list = find.descendant(of: find.byType(ListView), matching: find.byType(Scrollable)).first;
      for (final (title, date) in const [('Today', 'Nov 22, 2026'), ('In 7 days', 'Nov 29, 2026')]) {
        await tester.scrollUntilVisible(find.text(date), 120, scrollable: list);
        await tester.pumpAndSettle();
        final dateRect = tester.getRect(find.text(date));
        final titleRect = tester.getRect(find.text(title));
        expect(dateRect.top, greaterThanOrEqualTo(titleRect.bottom), reason: '$date sits under $title');
        expect(dateRect.width, greaterThan(dateRect.height), reason: '$date is not a column of letters: $dateRect');
        expect(titleRect.width, greaterThan(titleRect.height), reason: '$title is not a column of letters: $titleRect');
      }
      expect(tester.takeException(), isNull);
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('$name at the default text size keeps main\'s layout: date beside the title, footer not scrolling',
        (tester) async {
      await _pump(tester, size: size);
      expect(tester.takeException(), isNull);
      expect(
          find.ancestor(of: find.byKey(const Key('trial_paywall_cta')), matching: find.byType(SingleChildScrollView)),
          findsNothing);
      final list = find.descendant(of: find.byType(ListView), matching: find.byType(Scrollable)).first;
      await tester.scrollUntilVisible(find.text('Nov 22, 2026'), 120, scrollable: list);
      await tester.pumpAndSettle();
      final today = tester.getRect(find.text('Today'));
      final date = tester.getRect(find.text('Nov 22, 2026'));
      expect(date.left, greaterThan(today.right), reason: 'date chip beside the title');
      expect(date.top, lessThan(today.bottom), reason: 'same line as the title');
      debugDefaultTargetPlatformOverride = null;
    });
  }
}
