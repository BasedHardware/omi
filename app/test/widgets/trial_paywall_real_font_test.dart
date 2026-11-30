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
import 'guided_voice_render_test.dart' show loadFonts;

// The trial paywall laid out with the real SF Pro metrics an iPhone uses, not the square test glyphs:
// long Restore labels keep their full size at the default text size, the brand is whole and the dates
// read as words at the largest accessibility size, and at accessibility sizes the offer (price line,
// button, legal links) ends the page's scroll at the reader's full text size, with the price line right
// above the button, and checkout starts only with the whole price line on screen.

const _offer = PaywallOffer(
  tierId: 'unlimited',
  monthly: PaywallPrice(priceId: 'm', interval: 'month', amountMinor: 2999, currency: 'usd'),
  yearly: PaywallPrice(priceId: 'y', interval: 'year', amountMinor: 26991, currency: 'usd'),
);

/// iOS's largest accessibility text size (AX5): body text 17pt -> 53pt.
const _largestText = 53 / 17;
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

  // Accessibility sizes: 200% and iOS's largest (AX5), on a 375pt and a 320pt home-button phone.
  for (final (size, homeButton) in const [(Size(375, 667), false), (Size(375, 667), true), (Size(320, 568), true)]) {
    for (final scale in const [2.0, _largestText]) {
      for (final locale in const [Locale('en'), Locale('de'), Locale('ar'), Locale('ja')]) {
        final name = '${locale.languageCode} ${size.width.toInt()}x${size.height.toInt()}'
            '${homeButton ? ' home button' : ''} at ${(scale * 100).round()}%';

        testWidgets('$name: the offer keeps the reader\'s text size', (tester) async {
          await _pump(tester, size: size, locale: locale, textScale: scale, homeButton: homeButton);
          expect(tester.takeException(), isNull);
          for (final key in const [
            'trial_paywall_price_terms',
            'trial_paywall_cta',
            'trial_paywall_terms',
            'trial_paywall_privacy',
          ]) {
            // The offer ends a lazy list: build it on screen first.
            await tester.scrollUntilVisible(find.byKey(Key(key)), 300, scrollable: _list);
            await tester.pumpAndSettle();
            expect(_drawnScale(tester, find.byKey(Key(key))), closeTo(scale, 0.0001), reason: key);
          }
          debugDefaultTargetPlatformOverride = null;
        });

        testWidgets('$name: checkout starts only with the whole price line on screen, right above the button',
            (tester) async {
          final auth = await _pump(tester, size: size, locale: locale, textScale: scale, homeButton: homeButton);
          final viewport = tester.getRect(_list);
          final position = tester.state<ScrollableState>(_list).position;
          // The list is lazy, so its extent is an estimate until the end has been built: settle it first.
          for (var previous = -1.0; previous != position.maxScrollExtent;) {
            previous = position.maxScrollExtent;
            position.jumpTo(previous);
            await tester.pump();
          }
          final end = position.maxScrollExtent;
          Rect price() => tester.getRect(find.byKey(const Key('trial_paywall_price_terms')));
          bool priceShown() => price().top >= viewport.top - 0.5 && price().bottom <= viewport.bottom + 0.5;
          var tappable = 0;
          var cut = 0;
          for (final offset in [for (var o = 0.0; o < end; o += 23) o, end]) {
            position.jumpTo(offset);
            await tester.pump();
            // Not built yet means well below the screen.
            if (find.byKey(const Key('trial_paywall_cta')).evaluate().isEmpty) continue;
            final cta = tester.getRect(find.byKey(const Key('trial_paywall_cta')));
            final shown = cta.intersect(viewport);
            if (shown.isEmpty || shown.height < 1 || !_tapReachesButton(tester, shown.center)) continue;
            tappable++;
            expect(price().bottom, lessThanOrEqualTo(cta.top), reason: 'price ${price()} right above button $cta');
            if (priceShown()) continue;
            // Price line cut off under the header: a tap shows the whole line and starts nothing.
            cut++;
            await tester.tapAt(shown.center);
            await tester.pumpAndSettle();
            expect(auth.checkouts, 0, reason: 'offset $offset: no checkout with the price line cut off');
            expect(priceShown(), isTrue, reason: 'offset $offset: the tap shows the whole price line ${price()}');
            final after = tester.getRect(find.byKey(const Key('trial_paywall_cta'))).intersect(viewport);
            expect(after.height, greaterThan(0), reason: 'the button stays on screen under it');
          }
          expect(tappable, greaterThan(0), reason: 'the button is reachable');
          // At the end of the page a tap with the whole price line on screen starts checkout.
          position.jumpTo(end);
          await tester.pump();
          final cta = tester.getRect(find.byKey(const Key('trial_paywall_cta'))).intersect(viewport);
          await tester.tapAt(cta.center);
          await tester.pumpAndSettle();
          if (!priceShown()) fail('price ${price()} not on screen after a tap');
          if (auth.checkouts == 0) {
            await tester.tapAt(tester.getRect(find.byKey(const Key('trial_paywall_cta'))).intersect(viewport).center);
            await tester.pumpAndSettle();
          }
          expect(auth.checkouts, 1);
          // English and Japanese fit price line and button on one screen everywhere; German and Arabic at the
          // largest size on the small phones need the tap above (the test font draws Arabic as wide squares).
          if (const ['en', 'ja'].contains(locale.languageCode)) expect(cut, 0, reason: 'fits on one screen');
          tester.takeException(); // the failed-checkout snackbar is not under test here
          debugDefaultTargetPlatformOverride = null;
        });

        testWidgets('$name: Terms of Use and Privacy Policy open', (tester) async {
          final auth = await _pump(tester, size: size, locale: locale, textScale: scale, homeButton: homeButton);
          for (final (key, page) in const [('trial_paywall_terms', 'terms'), ('trial_paywall_privacy', 'privacy')]) {
            await tester.scrollUntilVisible(find.byKey(Key(key)), 300, scrollable: _list);
            await tester.pumpAndSettle();
            await tester.tap(find.byKey(Key(key)));
            expect(auth.opened.last, page);
          }
          expect(tester.takeException(), isNull);
          debugDefaultTargetPlatformOverride = null;
        });
      }
    }
  }

  // A checkout that is pending and then fails leaves the button and the page where the reader tapped: the
  // inline button at the largest size on the smallest phone, and the pinned button at the default size.
  for (final (size, scale, homeButton) in const [
    (Size(320, 568), _largestText, true),
    (Size(375, 667), _largestText, false),
    (Size(375, 667), 1.0, false),
  ]) {
    for (final locale in const [Locale('en'), Locale('de'), Locale('ja')]) {
      final name = '${locale.languageCode} ${size.width.toInt()}x${size.height.toInt()} at ${(scale * 100).round()}%';
      testWidgets('$name: a pending then failed checkout keeps the button and the page in place, and retry works',
          (tester) async {
        var pending = Completer<PaywallCheckoutOutcome>();
        final auth = await _pump(tester,
            size: size, locale: locale, textScale: scale, homeButton: homeButton, checkout: () => pending.future);
        final viewport = tester.getRect(_list);
        final position = tester.state<ScrollableState>(_list).position;
        for (var previous = -1.0; previous != position.maxScrollExtent;) {
          previous = position.maxScrollExtent;
          position.jumpTo(previous);
          await tester.pump();
        }
        final cta = find.byKey(const Key('trial_paywall_cta'));
        // Inline at accessibility sizes the button is the part of it inside the list; pinned it is all of it.
        final inline = find.ancestor(of: cta, matching: find.byType(ListView)).evaluate().isNotEmpty;
        Rect shown() => inline ? tester.getRect(cta).intersect(viewport) : tester.getRect(cta);
        // The spinner never settles: pump past any scroll animation instead.
        Future<void> settle() async {
          for (var i = 0; i < 10; i++) {
            await tester.pump(const Duration(milliseconds: 100));
          }
        }

        // A first tap may only reveal a cut price line; tap until one checkout is pending.
        for (var i = 0; i < 2 && auth.checkouts == 0; i++) {
          await tester.tapAt(shown().center);
          await settle();
        }
        expect(auth.checkouts, 1);
        final offset = position.pixels;
        final rect = tester.getRect(cta);
        // Pending: spinner in the button, same size, same place, page not scrolled.
        expect(find.descendant(of: cta, matching: find.byType(OmiSpinner)), findsOneWidget);
        expect(tester.getRect(cta), rect);
        expect(position.pixels, offset);
        // Failed: the label is back, still the same size and place.
        pending.complete(PaywallCheckoutOutcome.failed);
        await settle();
        expect(find.descendant(of: cta, matching: find.byType(OmiSpinner)), findsNothing);
        expect(tester.getRect(cta), rect, reason: 'the button keeps its size and place after a failed checkout');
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
      debugDefaultTargetPlatformOverride = null;
    });
  }
}
