import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';

import '../helpers/sfpro_font_fixtures.dart';
import '../helpers/real_fonts.dart';

// The trial paywall laid out with the real SF Pro metrics an iPhone uses, not the square test glyphs:
// long Restore labels keep their full size at the default text size, the brand is whole and the dates
// read as words at the largest accessibility size, the plan cards never break a word or a price, and at
// every text size the whole price line and the button are pinned on the first screen together.

const _offer = PaywallOffer(
  tierId: 'unlimited',
  monthly: PaywallPrice(priceId: 'm', interval: 'month', amountMinor: 2999, currency: 'usd'),
  yearly: PaywallPrice(priceId: 'y', interval: 'year', amountMinor: 26991, currency: 'usd'),
);

/// iOS's largest accessibility text size (AX5): body text 17pt -> 53pt.
const _largestText = 53 / 17;

/// The pinned footer's text stops growing here at accessibility sizes (trial_paywall_page.dart).
const _footerMaxScale = 1.7;
const _phones = [Size(402, 874), Size(375, 667)];

/// A trial-eligible free reader, so a tap on the button reaches checkout.
class _Usage extends UsageProvider {
  @override
  UserSubscriptionResponse get subscription => UserSubscriptionResponse(
        trialEligible: true,
        subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
        transcriptionSecondsUsed: 0,
        transcriptionSecondsLimit: 18000,
        wordsTranscribedUsed: 0,
        wordsTranscribedLimit: 0,
        insightsGainedUsed: 0,
        insightsGainedLimit: 0,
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

  /// Checkouts the button started.
  int checkouts = 0;
}

/// Safe areas: a Face ID phone, or a home-button phone (status bar only) at 320 and 375 wide.
FakeViewPadding _insets(Size size, {bool homeButton = false}) =>
    homeButton ? const FakeViewPadding(top: 20 * 3) : const FakeViewPadding(top: 47 * 3, bottom: 34 * 3);

Future<_Auth> _pump(WidgetTester tester,
    {required Size size,
    Locale? locale,
    double textScale = 1,
    bool homeButton = false,
    Future<PaywallCheckoutOutcome> Function()? checkout}) async {
  debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
  tester.view.physicalSize = size * 3;
  tester.view.devicePixelRatio = 3;
  tester.view.padding = _insets(size, homeButton: homeButton);
  addTearDown(tester.view.reset);
  final auth = _Auth();
  await tester.pumpWidget(
    MultiProvider(
      providers: [
        ChangeNotifierProvider<UsageProvider>(create: (_) => _Usage()),
        ChangeNotifierProvider<AuthenticationProvider>.value(value: auth),
      ],
      child: MaterialApp(
        locale: locale,
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        builder: (context, child) =>
            MediaQuery(data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(textScale)), child: child!),
        home: TrialPaywallPage(
          source: 'onboarding',
          offer: _offer,
          now: DateTime(2026, 11, 22),
          checkout: (_, __, ___) async {
            auth.checkouts++;
            if (checkout != null) return checkout();
            return PaywallCheckoutOutcome.failed;
          },
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
  return auth;
}

Finder get _list => find.descendant(of: find.byType(ListView), matching: find.byType(Scrollable)).first;

/// The scale each text is drawn at, after every MediaQuery and widget between it and the app.
double _drawnScale(WidgetTester tester, Finder text) => tester
    .renderObject<RenderParagraph>(find.descendant(of: text, matching: find.byType(RichText)).first)
    .textScaler
    .scale(1);

/// The rect of [finder], which must exist.
Rect _rect(WidgetTester tester, String key) => tester.getRect(find.byKey(Key(key)));

/// A Latin or Arabic word, or a price. Arabic vowel marks (\p{Mn}, Script=Inherited) belong to their word.
final _word = RegExp(r'[\p{Script=Latin}\p{Script=Arabic}\p{Mn}\p{N}$.,]+', unicode: true);
final _arabic = RegExp(r'\p{Script=Arabic}', unicode: true);

/// How much the footer's safety fit scales [key] down: 1.0 means not at all.
double _fitScale(WidgetTester tester, String key) {
  final box = tester.renderObject<RenderBox>(find.byKey(Key(key)));
  return tester.getRect(find.byKey(Key(key))).width / box.size.width;
}

/// Whether a tap at [point] reaches the button.
bool _tapReachesButton(WidgetTester tester, Offset point) {
  final button = tester.renderObject(find.byKey(const Key('trial_paywall_cta')));
  final result = HitTestResult();
  tester.binding.hitTestInView(result, point, tester.view.viewId);
  return result.path.any((entry) => identical(entry.target, button));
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

  // Accessibility sizes: 200% and iOS's largest (AX5), on 402pt and 375pt Face ID phones and 375pt and
  // 320pt home-button phones. The first frame, no scrolling.
  for (final (size, homeButton) in const [
    (Size(402, 874), false),
    (Size(375, 667), false),
    (Size(375, 667), true),
    (Size(320, 568), true),
  ]) {
    for (final scale in const [2.0, _largestText]) {
      for (final locale in const [Locale('en'), Locale('de'), Locale('ar'), Locale('ja')]) {
        final name = '${locale.languageCode} ${size.width.toInt()}x${size.height.toInt()}'
            '${homeButton ? ' home button' : ''} at ${(scale * 100).round()}%';

        testWidgets('$name: the whole price line and the button are on the first screen and checkout starts',
            (tester) async {
          final auth = await _pump(tester, size: size, locale: locale, textScale: scale, homeButton: homeButton);
          expect(tester.takeException(), isNull, reason: 'no overflow');
          final list = tester.getRect(_list);
          final price = _rect(tester, 'trial_paywall_price_terms');
          final cta = _rect(tester, 'trial_paywall_cta');
          final footer = _rect(tester, 'trial_paywall_footer');
          // Pinned under the page: whole, on screen, the price line right above the button.
          expect(price.top, greaterThanOrEqualTo(list.bottom), reason: 'price $price below the page $list');
          expect(price.bottom, lessThanOrEqualTo(cta.top), reason: 'price $price above button $cta');
          expect(cta.bottom, lessThanOrEqualTo(size.height), reason: 'button $cta on screen');
          final priceText = tester.renderObject<RenderParagraph>(
              find.descendant(of: find.byKey(const Key('trial_paywall_price_terms')), matching: find.byType(RichText)));
          expect(priceText.size.height * _fitScale(tester, 'trial_paywall_price_terms'), closeTo(price.height, 0.5),
              reason: 'the price line is not clipped');
          expect(priceText.didExceedMaxLines, isFalse);
          // The page above keeps room to read.
          expect(footer.height, lessThanOrEqualTo(size.height * 0.5 + 0.5), reason: 'footer $footer');
          // Only the footer's text stops growing, at the cap. A long price line (main's per-month yearly terms
          // in German or Arabic on small phones) may take the footer's safety shrink: Nik's option A keeps the
          // price and the button on the first screen even a little under the reader's size, never under the
          // default size. The page above keeps the reader's size.
          for (final key in const ['trial_paywall_price_terms', 'trial_paywall_cta']) {
            expect(_drawnScale(tester, find.byKey(Key(key))), closeTo(scale.clamp(1, _footerMaxScale), 0.0001),
                reason: key);
            expect(_drawnScale(tester, find.byKey(Key(key))) * _fitScale(tester, key), greaterThanOrEqualTo(1),
                reason: '$key is never drawn under the default text size');
          }
          final headline = find.descendant(of: _list, matching: find.byType(RichText)).first;
          expect(tester.renderObject<RenderParagraph>(headline).textScaler.scale(1), closeTo(scale, 0.0001));
          // A tap on the first frame starts checkout.
          expect(_tapReachesButton(tester, cta.center), isTrue);
          await tester.tapAt(cta.center);
          await tester.pumpAndSettle();
          expect(auth.checkouts, 1);
          tester.takeException(); // the failed-checkout snackbar is not under test here
          debugDefaultTargetPlatformOverride = null;
        });

        testWidgets('$name: Terms of Use and Privacy Policy open from the footer', (tester) async {
          final auth = await _pump(tester, size: size, locale: locale, textScale: scale, homeButton: homeButton);
          final cta = _rect(tester, 'trial_paywall_cta');
          for (final (key, page) in const [('trial_paywall_terms', 'terms'), ('trial_paywall_privacy', 'privacy')]) {
            // They may scroll inside the footer, under the button; the button never moves.
            await tester.ensureVisible(find.byKey(Key(key)));
            await tester.pumpAndSettle();
            expect(_rect(tester, key).top, greaterThanOrEqualTo(cta.bottom));
            await tester.tap(find.byKey(Key(key)));
            expect(auth.opened.last, page);
            expect(_rect(tester, 'trial_paywall_cta'), cta);
          }
          expect(tester.takeException(), isNull);
          debugDefaultTargetPlatformOverride = null;
        });

        testWidgets('$name: plan cards break no word or price', (tester) async {
          await _pump(tester, size: size, locale: locale, textScale: scale, homeButton: homeButton);
          for (final key in const ['trial_paywall_monthly', 'trial_paywall_yearly']) {
            await tester.scrollUntilVisible(find.byKey(Key(key)), 200, scrollable: _list);
            await tester.pumpAndSettle();
            final card = _rect(tester, key);
            for (final paragraph in tester.renderObjectList<RenderParagraph>(
                find.descendant(of: find.byKey(Key(key)), matching: find.byType(RichText)))) {
              final text = paragraph.text.toPlainText();
              // Each Latin or Arabic word and each price sits on one line (Japanese may break between kana).
              for (final match in _word.allMatches(text)) {
                final range = TextSelection(baseOffset: match.start, extentOffset: match.end);
                final boxes = paragraph.getBoxesForSelection(range);
                final tops = {for (final box in boxes) box.top.round()};
                // The test font draws Arabic letters as 1em squares, about twice SF Arabic's width: a word
                // wider than the whole line in squares only, it is not a layout fact.
                final squares = _arabic.hasMatch(match.group(0)!) &&
                    (match.end - match.start) * paragraph.textScaler.scale(12) > paragraph.size.width;
                if (squares) continue;
                expect(tops.length, 1, reason: '"${match.group(0)}" in "$text" breaks across lines');
              }
              final drawn = MatrixUtils.transformRect(paragraph.getTransformTo(null), Offset.zero & paragraph.size);
              expect(drawn.left, greaterThanOrEqualTo(card.left - 0.5), reason: '$text inside the card');
              expect(drawn.right, lessThanOrEqualTo(card.right + 0.5), reason: '$text inside the card');
            }
          }
          expect(tester.takeException(), isNull);
          debugDefaultTargetPlatformOverride = null;
        });
      }
    }
  }

  // A checkout that is pending and then fails leaves the pinned button the same size, in the same place,
  // at the largest size on the smallest phones and at the default size.
  for (final (size, scale, homeButton) in const [
    (Size(320, 568), _largestText, true),
    (Size(375, 667), _largestText, false),
    (Size(375, 667), _largestText, true),
    (Size(375, 667), 1.0, false),
  ]) {
    for (final locale in const [Locale('en'), Locale('de'), Locale('ja')]) {
      final name = '${locale.languageCode} ${size.width.toInt()}x${size.height.toInt()} at ${(scale * 100).round()}%';
      testWidgets('$name: a pending then failed checkout keeps the button and the page in place, and retry works',
          (tester) async {
        var pending = Completer<PaywallCheckoutOutcome>();
        final auth = await _pump(tester,
            size: size, locale: locale, textScale: scale, homeButton: homeButton, checkout: () => pending.future);
        final position = tester.state<ScrollableState>(_list).position;
        final cta = find.byKey(const Key('trial_paywall_cta'));
        expect(find.ancestor(of: cta, matching: find.byType(ListView)), findsNothing, reason: 'pinned');
        Rect shown() => tester.getRect(cta);
        // The spinner never settles: pump past any scroll animation instead.
        Future<void> settle() async {
          for (var i = 0; i < 10; i++) {
            await tester.pump(const Duration(milliseconds: 100));
          }
        }

        final offset = position.pixels;
        final rect = tester.getRect(cta);
        final price = _rect(tester, 'trial_paywall_price_terms');
        await tester.tapAt(shown().center);
        await settle();
        expect(auth.checkouts, 1);
        // A second tap while pending starts nothing.
        await tester.tapAt(shown().center);
        await settle();
        expect(auth.checkouts, 1);
        // Pending: spinner in the button, same size, same place, page not scrolled.
        expect(find.descendant(of: cta, matching: find.byType(OmiSpinner)), findsOneWidget);
        expect(tester.getRect(cta), rect);
        expect(position.pixels, offset);
        // Failed: the label is back, still the same size and place.
        pending.complete(PaywallCheckoutOutcome.failed);
        await settle();
        expect(find.descendant(of: cta, matching: find.byType(OmiSpinner)), findsNothing);
        expect(tester.getRect(cta), rect, reason: 'the button keeps its size and place after a failed checkout');
        expect(_rect(tester, 'trial_paywall_price_terms'), price, reason: 'the price line stays whole above it');
        expect(position.pixels, offset, reason: 'the page does not move');
        // Retry: one more tap on the same spot starts a second checkout.
        pending = Completer<PaywallCheckoutOutcome>();
        await tester.tapAt(shown().center);
        await settle();
        expect(auth.checkouts, 2);
        expect(tester.getRect(cta), rect);
        expect(position.pixels, offset);
        pending.complete(PaywallCheckoutOutcome.failed);
        await tester.pumpAndSettle();
        expect(position.pixels, offset);
        tester.takeException(); // the failed-checkout snackbar is not under test here
        debugDefaultTargetPlatformOverride = null;
      });
    }
  }

  // The footer's legal links scroll on their own, so they must not claim the route's primary scroll
  // controller: Tab onto the pinned header, then Page Down scrolls the page body.
  testWidgets('375x667 home button at the largest text size: Page Down from the header scrolls the page',
      (tester) async {
    await _pump(tester, size: const Size(375, 667), textScale: _largestText, homeButton: true);
    final body = tester.state<ScrollableState>(_list).position;
    expect(body.pixels, 0);
    await tester.sendKeyEvent(LogicalKeyboardKey.tab);
    await tester.pump();
    await tester.sendKeyEvent(LogicalKeyboardKey.pageDown);
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    expect(body.pixels, greaterThan(0), reason: 'the page body scrolled');
    debugDefaultTargetPlatformOverride = null;
  });

  for (final size in _phones) {
    final name = '${size.width.toInt()}x${size.height.toInt()}';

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
      for (final (title, date) in const [('Today', 'Nov 22, 2026'), ('In 7 days', 'Nov 29, 2026')]) {
        await tester.scrollUntilVisible(find.text(date), 120, scrollable: _list);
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

    testWidgets('$name at the default text size keeps main\'s layout: date beside the title, offer pinned',
        (tester) async {
      await _pump(tester, size: size);
      expect(tester.takeException(), isNull);
      expect(
          find.ancestor(of: find.byKey(const Key('trial_paywall_cta')), matching: find.byType(ListView)), findsNothing);
      await tester.scrollUntilVisible(find.text('Nov 22, 2026'), 120, scrollable: _list);
      await tester.pumpAndSettle();
      final today = tester.getRect(find.text('Today'));
      final date = tester.getRect(find.text('Nov 22, 2026'));
      expect(date.left, greaterThan(today.right), reason: 'date chip beside the title');
      expect(date.top, lessThan(today.bottom), reason: 'same line as the title');
      // Main's widgets: the brand ellipsizes rather than scales, the footer text is not clamped, the plan
      // cards sit side by side and the cancel note is pinned under the button.
      expect(find.ancestor(of: find.byKey(const Key('trial_paywall_brand')), matching: find.byType(FittedBox)),
          findsNothing);
      expect(_drawnScale(tester, find.byKey(const Key('trial_paywall_price_terms'))), 1);
      expect(find.descendant(of: find.byKey(const Key('trial_paywall_footer')), matching: find.byType(Scrollable)),
          findsNothing);
      await tester.scrollUntilVisible(find.byKey(const Key('trial_paywall_yearly')), 120, scrollable: _list);
      await tester.pumpAndSettle();
      final monthly = _rect(tester, 'trial_paywall_monthly');
      final yearly = _rect(tester, 'trial_paywall_yearly');
      expect(monthly.top, yearly.top, reason: 'side by side');
      expect(monthly.right, lessThan(yearly.left));
      for (final key in const ['trial_paywall_monthly', 'trial_paywall_yearly']) {
        // Only the price may scale, so "US\$269.91/year" stays on one line in a half card.
        final fitted = find.descendant(of: find.byKey(Key(key)), matching: find.byType(FittedBox));
        expect(fitted, findsOneWidget);
        expect(find.descendant(of: fitted, matching: find.textContaining(r'US$')), findsOneWidget);
      }
      final billed =
          find.descendant(of: find.byKey(const Key('trial_paywall_yearly')), matching: find.text(r'US$269.91/year'));
      final laidOut =
          tester.renderObject<RenderParagraph>(find.descendant(of: billed, matching: find.byType(RichText)));
      expect(tester.getRect(billed).width / laidOut.size.width, greaterThan(0.75),
          reason: 'the billed amount stays far above the 12 pt per-month line (0.79 on a 375 pt phone)');
      final hint = _rect(tester, 'trial_paywall_code_hint');
      expect(hint.top, greaterThan(_rect(tester, 'trial_paywall_cta').bottom), reason: 'notes pinned under the button');
      debugDefaultTargetPlatformOverride = null;
    });
  }
}
