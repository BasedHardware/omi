import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/gen/payments_wire.g.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/trial_upsell_sheet.dart';
import 'package:omi/pages/settings/widgets/cancel_subscription_sheet.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/sfpro_font_fixtures.dart';

// Cancelling, and claiming or declining the 30-day offer, must stay reachable at every text size.
// The app does not clamp the system text scale, so the largest is iOS's largest accessibility size
// (AX5), which draws 17 pt body text at 53 pt.
const _textScales = [1.0, 53 / 17];
const _iphone17Pro = Size(402, 874);
const _iphoneSE = Size(375, 667);
const _iphoneSE1 = Size(320, 568);

const _offer = PaywallOffer(
  tierId: 'unlimited_v2',
  monthly: PaywallPrice(priceId: 'price_fixture_month', interval: 'month', amountMinor: 2999, currency: 'usd'),
  yearly: PaywallPrice(priceId: 'price_fixture_year', interval: 'year', amountMinor: 26991, currency: 'usd'),
);

class _Usage extends UsageProvider {
  _Usage() : super(deviceTimeZone: () async => 'UTC');

  final cancelReasons = <String?>[];

  @override
  Future<void> fetchSubscription({bool fresh = false}) async {}

  @override
  Future<bool> cancelUserSubscription({String? reason, String? reasonDetails}) async {
    cancelReasons.add(reason);
    return true;
  }
}

_Usage _proPayer() => _Usage()
  ..debugSetSubscription(UserSubscriptionResponse(
    subscription: Subscription(
      plan: PlanType.unlimitedV2,
      status: SubscriptionStatus.active,
      stripeSubscriptionId: 'sub_fixture',
      currentPeriodEnd: DateTime.utc(2026, 12, 11).millisecondsSinceEpoch ~/ 1000,
    ),
    transcriptionSecondsUsed: 0,
    transcriptionSecondsLimit: 0,
    wordsTranscribedUsed: 0,
    wordsTranscribedLimit: 0,
    insightsGainedUsed: 0,
    insightsGainedLimit: 0,
  ));

GeneratedRetentionOfferResponse _retentionOffer() => GeneratedRetentionOfferResponse.fromJson(
    {'eligible': true, 'percent_off': 50, 'duration_months': 3, 'discounted_amount': 1500, 'currency': 'usd'});

/// An iPhone 17 Pro sized screen (or [size]) at [textScale]; returns a context to open the flow from.
Future<BuildContext> _pumpHost(WidgetTester tester, double textScale, _Usage usage,
    {Size size = _iphone17Pro, Locale locale = const Locale('en')}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
  tester.view.padding = size.height < 700 ? const FakeViewPadding(top: 20) : const FakeViewPadding(top: 62, bottom: 34);
  tester.platformDispatcher.textScaleFactorTestValue = textScale;
  addTearDown(tester.view.reset);
  addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
  late BuildContext home;
  await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
    value: usage,
    child: MaterialApp(
      locale: locale,
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      theme: buildOmiTheme(brightness: Brightness.light),
      home: Builder(builder: (context) {
        home = context;
        return const Scaffold(body: SizedBox.expand());
      }),
    ),
  ));
  return home;
}

/// On screen and hit by a tap at its centre, without scrolling first.
void _expectReachable(Finder finder) => expect(finder.hitTestable(), findsOneWidget);

Finder _button(String label) => find.widgetWithText(OmiButton, label);

/// SF Pro instead of the square test glyphs, so line breaks match an iPhone. Scripts SF Pro lacks
/// (Arabic) still draw as full-width squares, which only makes their lines longer.
Future<void> _loadSfPro(WidgetTester tester) => tester.runAsync(() async {
      for (final family in ['.SF UI Text', '.SF Pro Text', 'SF Pro Display', 'CupertinoSystemText', 'FlutterTest']) {
        final loader = FontLoader(family);
        for (final weight in ['REGULAR', 'MEDIUM', 'BOLD']) {
          loader.addFont(sfProFont('SFPRODISPLAY$weight.OTF'));
        }
        await loader.load();
      }
    });

/// Every line of [text] is drawn, none cut short, and the whole of it sits inside [viewport].
void _expectFullyShown(WidgetTester tester, Finder text, Rect viewport, String what) {
  expect(text, findsOneWidget, reason: '$what is missing');
  final paragraph = tester.renderObject<RenderParagraph>(text);
  expect(paragraph.didExceedMaxLines, isFalse, reason: '$what is cut off');
  expect(paragraph.size.height, greaterThanOrEqualTo(paragraph.getMaxIntrinsicHeight(paragraph.size.width) - 0.5),
      reason: '$what is squeezed');
  final rect = tester.getRect(text);
  expect(viewport.top <= rect.top && rect.bottom <= viewport.bottom, isTrue,
      reason: '$what is drawn at $rect, outside the visible sheet $viewport');
}

/// The button is tappable and its whole label is drawn: no ellipsis, no clipping by the button or
/// the screen.
void _expectFullLabel(WidgetTester tester, Key key, String label) {
  final button = find.byKey(key);
  _expectReachable(button);
  final text = find.descendant(of: button, matching: find.text(label));
  expect(text, findsOneWidget);
  final paragraph = tester.renderObject<RenderParagraph>(text);
  expect(paragraph.didExceedMaxLines, isFalse, reason: '"$label" is cut off');
  expect(paragraph.size.height, greaterThanOrEqualTo(paragraph.getMaxIntrinsicHeight(paragraph.size.width) - 0.5),
      reason: '"$label" is squeezed');
  final textRect = tester.getRect(text);
  final buttonRect = tester.getRect(button);
  final screen = Offset.zero & tester.view.physicalSize / tester.view.devicePixelRatio;
  expect(buttonRect.top <= textRect.top && textRect.bottom <= buttonRect.bottom, isTrue,
      reason: '"$label" spills out of its button');
  expect(screen.top <= textRect.top && textRect.bottom <= screen.bottom - tester.view.padding.bottom, isTrue,
      reason: '"$label" is off screen');
}

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });

  for (final scale in _textScales) {
    testWidgets('cancel flow keeps Continue, Skip and Cancel Subscription on screen at text scale $scale',
        (tester) async {
      final usage = _proPayer();
      final home = await _pumpHost(tester, scale, usage);
      bool? result;
      Navigator.of(home)
          .push<bool>(
              MaterialPageRoute(builder: (_) => CancelSubscriptionFlow(loadOffer: () async => _retentionOffer())))
          .then((value) => result = value);
      await tester.pumpAndSettle();
      final l10n = AppLocalizations.of(tester.element(find.byType(CancelSubscriptionFlow)));

      // Step 1: the reasons scroll with the title; Continue stays put.
      final reason = find.text(l10n.cancelReasonOther);
      await tester.ensureVisible(reason);
      await tester.pumpAndSettle();
      await tester.tap(reason);
      await tester.pumpAndSettle();
      _expectReachable(_button(l10n.continueButton));
      await tester.tap(_button(l10n.continueButton));
      await tester.pumpAndSettle();

      // Step 2: feedback. An empty field offers only Skip for Now.
      expect(find.text(l10n.tellUsMore), findsOneWidget);
      expect(_button(l10n.continueButton), findsNothing);
      _expectReachable(_button(l10n.skipForNow));
      await tester.tap(_button(l10n.skipForNow));
      await tester.pumpAndSettle();

      // Step 3: the retention offer never pushes Cancel off screen, and its price stays next to its button.
      expect(find.text(l10n.justAMoment), findsOneWidget);
      _expectReachable(_button(l10n.retentionOfferAccept(50)));
      _expectReachable(_button(l10n.cancelSubscription));
      _expectOfferTermsAboveStay(tester, l10n);
      await tester.tap(_button(l10n.cancelSubscription));
      await tester.pump();
      await tester.pump(const Duration(seconds: 5));
      await tester.pumpAndSettle();

      expect(usage.cancelReasons, ['other']);
      expect(result, isTrue);
      expect(tester.takeException(), isNull);
    });

    testWidgets('cancel flow without an offer keeps Keep and Cancel on screen at text scale $scale', (tester) async {
      final home = await _pumpHost(tester, scale, _proPayer());
      bool? result;
      Navigator.of(home)
          .push<bool>(MaterialPageRoute(builder: (_) => CancelSubscriptionFlow(loadOffer: () async => null)))
          .then((value) => result = value);
      await tester.pumpAndSettle();
      final l10n = AppLocalizations.of(tester.element(find.byType(CancelSubscriptionFlow)));

      final reason = find.text(l10n.cancelReasonTooExpensive);
      await tester.ensureVisible(reason);
      await tester.pumpAndSettle();
      await tester.tap(reason);
      await tester.pumpAndSettle();
      await tester.tap(_button(l10n.continueButton));
      await tester.pumpAndSettle();
      await tester.tap(_button(l10n.skipForNow));
      await tester.pumpAndSettle();

      _expectReachable(_button(l10n.keepSubscription));
      _expectReachable(_button(l10n.cancelSubscription));
      await tester.tap(_button(l10n.keepSubscription));
      await tester.pumpAndSettle();
      expect(result, isFalse);
      expect(tester.takeException(), isNull);
    });

    for (final size in [_iphone17Pro, _iphoneSE, _iphoneSE1]) {
      testWidgets(
          'cancel offer terms stay whole above Stay, Cancel stays reachable, '
          '${size.width.toInt()}x${size.height.toInt()} at text scale $scale', (tester) async {
        await _loadSfPro(tester);
        final home = await _pumpHost(tester, scale, _proPayer(), size: size);
        Navigator.of(home).push<bool>(
            MaterialPageRoute(builder: (_) => CancelSubscriptionFlow(loadOffer: () async => _retentionOffer())));
        await tester.pumpAndSettle();
        final l10n = AppLocalizations.of(tester.element(find.byType(CancelSubscriptionFlow)));
        final reason = find.text(l10n.cancelReasonTooExpensive);
        await tester.ensureVisible(reason);
        await tester.pumpAndSettle();
        await tester.tap(reason);
        await tester.pumpAndSettle();
        await tester.tap(_button(l10n.continueButton));
        await tester.pumpAndSettle();
        await tester.tap(_button(l10n.skipForNow));
        await tester.pumpAndSettle();

        expect(tester.takeException(), isNull, reason: 'layout overflow');
        _expectOfferTermsAboveStay(tester, l10n);
        _expectFullLabel(tester, const ValueKey('cancel_stay_offer'), l10n.retentionOfferAccept(50));
        _expectReachable(_button(l10n.cancelSubscription));
        expect(find.text(l10n.retentionOfferBody(r'US$15.00', 3)), findsOneWidget);
        // English fits without shrinking the pinned block, even on the smallest phone.
        final terms = find.descendant(
            of: find.byKey(const ValueKey('cancel_retention_offer_terms')), matching: find.byType(Text));
        expect(tester.getRect(terms).height, closeTo(tester.renderObject<RenderParagraph>(terms).size.height, 0.5),
            reason: 'the English footer was scaled down');
      });
    }

    testWidgets('30-day offer pins the card note, renewal terms, price, Claim and No Thanks at text scale $scale',
        (tester) async {
      final home = await _pumpHost(tester, scale, _Usage());
      PaywallPrice? checkoutPrice;
      bool? result;
      _showOffer(home, (_, price, __) async {
        checkoutPrice = price;
        return PaywallCheckoutOutcome.cancelled;
      }).then((value) => result = value);
      await tester.pumpAndSettle();

      final l10n = AppLocalizations.of(tester.element(find.byType(TrialUpsellContent)));
      _expectOfferOnFirstScreen(tester, l10n);
      _expectHeadingFirstLineShown(tester);
      final title = find.text(l10n.trialUpsellTitle(TrialUpsellSheet.trialDays));
      // The title keeps the reader's full text size; only the pinned offer stops at the cap.
      expect(_drawnScale(tester, title), scale);
      final offerScale = _drawnScale(tester, find.byKey(const Key('trial_upsell_price_terms')));
      expect(_drawnScale(tester, find.byKey(const Key('trial_upsell_renewal_terms'))), offerScale);
      expect(_drawnScale(tester, find.byKey(const Key('trial_upsell_card_note'))), offerScale);
      if (scale == 1.0) {
        // Default text fits as before: drawn at 1x, nothing to scroll.
        expect(offerScale, 1.0);
        expect(tester.widget<Text>(find.byKey(const Key('trial_upsell_title'))).style?.height, isNull);
        final scroll = find.descendant(of: _sheetScroll, matching: find.byType(Scrollable));
        expect(tester.state<ScrollableState>(scroll).position.maxScrollExtent, 0);
      } else {
        // Capped only as far as needed, never below the default size.
        expect(offerScale, inInclusiveRange(1.0, scale));
        expect(offerScale, greaterThan(1.0));
      }

      await tester.tap(find.byKey(const Key('trial_upsell_claim')));
      await tester.pumpAndSettle();
      expect(checkoutPrice, _offer.yearly);

      await tester.tap(find.byKey(const Key('trial_upsell_decline')));
      await tester.pumpAndSettle();
      expect(result, isFalse);
      expect(tester.takeException(), isNull);
    });
  }

  // Nik, 2026-11-30: the price and the buy button stay on the first screen. At the largest text on
  // the smallest phones, in a long, a right-to-left and a CJK locale, the card note, the renewal
  // terms, the whole price line, the whole Claim label and No Thanks all show together before any
  // scroll, under a whole first line of the heading.
  for (final size in const [_iphoneSE, _iphoneSE1]) {
    for (final locale in const [Locale('en'), Locale('de'), Locale('ar'), Locale('ja')]) {
      testWidgets('30-day offer shows card note, terms, price, Claim and No Thanks at AX5 on $size in $locale',
          (tester) async {
        await _loadSfPro(tester);
        final home = await _pumpHost(tester, _textScales.last, _Usage(), size: size, locale: locale);
        var claims = 0;
        _showOffer(home, (_, __, ___) async {
          claims++;
          return PaywallCheckoutOutcome.cancelled;
        });
        await tester.pumpAndSettle();
        final sheet = tester.element(find.byType(TrialUpsellContent));
        final l10n = AppLocalizations.of(sheet);
        expect(Directionality.of(sheet), locale.languageCode == 'ar' ? TextDirection.rtl : TextDirection.ltr);

        _expectOfferOnFirstScreen(tester, l10n);
        final priceLine = _offer.yearly!.trialLabel(sheet, TrialUpsellSheet.trialDays);
        expect(priceLine, contains(_offer.yearly!.formatted));
        expect(tester.widget<Text>(find.byKey(const Key('trial_upsell_price_terms'))).data, priceLine);
        // The title scrolls above the pinned offer, its first line whole and never smaller than the
        // offer, which never draws below iOS's smallest text size (14 pt body).
        final offerScale = _drawnScale(tester, find.byKey(const Key('trial_upsell_price_terms')));
        expect(offerScale, greaterThanOrEqualTo(14 / 17 - 0.001));
        expect(_drawnScale(tester, find.byKey(const Key('trial_upsell_card_note'))), offerScale);
        expect(_drawnScale(tester, find.byKey(const Key('trial_upsell_title'))), greaterThanOrEqualTo(offerScale));
        _expectHeadingFirstLineShown(tester);
        // At accessibility sizes the heading's lines are spaced apart, so a mark above the next line
        // (Arabic tanween on iOS) stays out of the line shown whole above it.
        if (_drawnScale(tester, find.byKey(const Key('trial_upsell_title'))) >= 1.6) {
          expect(tester.widget<Text>(find.byKey(const Key('trial_upsell_title'))).style?.height,
              greaterThanOrEqualTo(1.7));
        }

        await tester.tap(find.byKey(const Key('trial_upsell_claim')));
        await tester.pumpAndSettle();
        expect(claims, 1);
        expect(tester.takeException(), isNull);
      });
    }
  }

  // Long translations on the smallest phone: the pinned offer terms, Stay and Cancel shrink together, so Cancel
  // stays whole on screen and one tap still cancels.
  for (final locale in [const Locale('tl'), const Locale('hu')]) {
    for (final scale in [2.0, 53 / 17]) {
      testWidgets('cancel stays whole and tappable at 320x568 in $locale at text scale $scale', (tester) async {
        await _loadSfPro(tester);
        final usage = _proPayer();
        final home = await _pumpHost(tester, scale, usage, size: _iphoneSE1, locale: locale);
        bool? result;
        Navigator.of(home)
            .push<bool>(
                MaterialPageRoute(builder: (_) => CancelSubscriptionFlow(loadOffer: () async => _retentionOffer())))
            .then((value) => result = value);
        await tester.pumpAndSettle();
        final l10n = AppLocalizations.of(tester.element(find.byType(CancelSubscriptionFlow)));
        final reason = find.text(l10n.cancelReasonTooExpensive);
        await tester.ensureVisible(reason);
        await tester.pumpAndSettle();
        await tester.tap(reason);
        await tester.pumpAndSettle();
        // Steps 1 and 2 may scroll their actions at this size; only the last step is under test.
        for (final label in [l10n.continueButton, l10n.skipForNow]) {
          await tester.ensureVisible(_button(label));
          await tester.pumpAndSettle();
          await tester.tap(_button(label));
          await tester.pumpAndSettle();
        }
        expect(find.text(l10n.justAMoment), findsOneWidget);
        expect(tester.takeException(), isNull, reason: 'layout overflow');

        _expectOfferTermsAboveStay(tester, l10n);
        _expectFullLabel(tester, const ValueKey('cancel_stay_offer'), l10n.retentionOfferAccept(50));
        final cancel = _button(l10n.cancelSubscription);
        final screen = Offset.zero & tester.view.physicalSize / tester.view.devicePixelRatio;
        final rect = tester.getRect(cancel);
        expect(screen.top <= rect.top && rect.bottom <= screen.bottom && 0 <= rect.left && rect.right <= screen.right,
            isTrue,
            reason: 'Cancel is drawn at $rect, outside the screen $screen');
        final label = find.descendant(of: cancel, matching: find.text(l10n.cancelSubscription));
        expect(tester.renderObject<RenderParagraph>(label).didExceedMaxLines, isFalse);
        final labelRect = tester.getRect(label);
        expect(rect.top <= labelRect.top && labelRect.bottom <= rect.bottom, isTrue, reason: 'Cancel label is cut');
        _expectReachable(cancel);

        await tester.tap(cancel);
        await tester.pump();
        await tester.pump(const Duration(seconds: 5));
        await tester.pumpAndSettle();
        expect(usage.cancelReasons, ['too_expensive']);
        expect(result, isTrue);
        expect(tester.takeException(), isNull);
      });
    }
  }

  testWidgets('30-day offer Claim is locked while checkout runs, and a declined charge stays on the sheet',
      (tester) async {
    final home = await _pumpHost(tester, 1.0, _Usage());
    final pending = <Completer<PaywallCheckoutOutcome>>[];
    final prices = <PaywallPrice>[];
    bool? result;
    var closed = false;
    _showOffer(home, (_, price, __) {
      prices.add(price);
      pending.add(Completer<PaywallCheckoutOutcome>());
      return pending.last.future;
    }).then((value) {
      closed = true;
      result = value;
    });
    await tester.pumpAndSettle();
    final l10n = AppLocalizations.of(tester.element(find.byType(TrialUpsellContent)));
    final claim = find.byKey(const Key('trial_upsell_claim'));

    // A double tap starts one checkout, for the offer on screen.
    await tester.tap(claim);
    await tester.tap(claim, warnIfMissed: false);
    await tester.pump();
    expect(prices, [_offer.yearly]);
    expect(find.descendant(of: claim, matching: find.text(l10n.pleaseWait)), findsOneWidget);
    await tester.tap(claim, warnIfMissed: false);
    await tester.pump();
    expect(prices, hasLength(1));

    // The card is declined in checkout: the reader is back on the same offer, free to retry.
    pending.single.complete(PaywallCheckoutOutcome.failed);
    await tester.pumpAndSettle();
    expect(closed, isFalse);
    expect(find.byType(TrialUpsellContent), findsOneWidget);
    _expectOfferOnFirstScreen(tester, l10n);

    // Retry binds to the same shown offer; a purchase closes the sheet as started.
    await tester.tap(claim);
    await tester.pump();
    expect(prices, [_offer.yearly, _offer.yearly]);
    pending.last.complete(PaywallCheckoutOutcome.purchased);
    await tester.pumpAndSettle();
    expect(result, isTrue);
    expect(tester.takeException(), isNull);
  });
}

/// The cancel offer's terms are drawn whole, on screen without scrolling, in primary text on no fill,
/// directly above the Stay button that takes the offer.
void _expectOfferTermsAboveStay(WidgetTester tester, AppLocalizations l10n) {
  final line = find.byKey(const ValueKey('cancel_retention_offer_terms'));
  final text = find.descendant(of: line, matching: find.byType(Text));
  final screen = Offset.zero & tester.view.physicalSize / tester.view.devicePixelRatio;
  final visible = Rect.fromLTRB(screen.left, screen.top, screen.right, screen.bottom - tester.view.padding.bottom);
  _expectFullyShown(tester, text, visible, 'the offer terms');
  expect(tester.widget<Text>(text).style?.color, OmiColors.textPrimary);
  expect(find.ancestor(of: text, matching: find.byType(DecoratedBox)), findsNothing,
      reason: 'the offer sits on a slab');
  final stay = tester.getRect(_button(l10n.retentionOfferAccept(50)));
  final terms = tester.getRect(text);
  expect(terms.bottom, lessThanOrEqualTo(stay.top));
  expect(stay.top - terms.bottom, lessThanOrEqualTo(OmiSpacing.md), reason: 'the offer terms are not next to Stay');
}

final _sheetScroll = find.byKey(const Key('trial_upsell_scroll'));

Future<bool?> _showOffer(
        BuildContext home, Future<PaywallCheckoutOutcome> Function(BuildContext, PaywallPrice, String) checkout) =>
    showOmiSheet<bool>(
      context: home,
      showCloseButton: false,
      builder: (_) => TrialUpsellContent(offer: _offer, price: _offer.yearly!, source: 'test', checkout: checkout),
    );

/// The text scale [text] is drawn at.
double _drawnScale(WidgetTester tester, Finder text) =>
    tester.renderObject<RenderParagraph>(text).textScaler.scale(17) / 17;

/// Without scrolling, the card note, the renewal terms, the whole price line, and the whole Claim and
/// No Thanks labels are drawn inside the sheet, on screen, in that order, and both buttons take a tap.
void _expectOfferOnFirstScreen(WidgetTester tester, AppLocalizations l10n) {
  final screen = Offset.zero & tester.view.physicalSize / tester.view.devicePixelRatio;
  final sheetRect = tester.getRect(find.byType(TrialUpsellContent)).intersect(screen);
  final visible = Rect.fromLTRB(sheetRect.left, sheetRect.top, sheetRect.right,
      math.min(sheetRect.bottom, screen.bottom - tester.view.padding.bottom / tester.view.devicePixelRatio));
  final cardNote = find.byKey(const Key('trial_upsell_card_note'));
  final terms = find.byKey(const Key('trial_upsell_renewal_terms'));
  final price = find.byKey(const Key('trial_upsell_price_terms'));
  final claimLabel = l10n.trialUpsellClaim(TrialUpsellSheet.trialDays);
  final claimText = find.descendant(of: find.byKey(const Key('trial_upsell_claim')), matching: find.text(claimLabel));
  final declineText =
      find.descendant(of: find.byKey(const Key('trial_upsell_decline')), matching: find.text(l10n.noThanks));
  _expectFullyShown(tester, cardNote, visible, 'the card note');
  _expectFullyShown(tester, terms, visible, 'the renewal terms');
  _expectFullyShown(tester, price, visible, 'the price line');
  _expectFullyShown(tester, claimText, visible, 'the Claim label "$claimLabel"');
  _expectFullyShown(tester, declineText, visible, 'No Thanks');
  _expectFullLabel(tester, const Key('trial_upsell_claim'), claimLabel);
  _expectFullLabel(tester, const Key('trial_upsell_decline'), l10n.noThanks);
  expect(tester.getRect(cardNote).bottom, lessThanOrEqualTo(tester.getRect(terms).top));
  expect(tester.getRect(terms).bottom, lessThanOrEqualTo(tester.getRect(price).top));
  expect(
      tester.getRect(price).bottom, lessThanOrEqualTo(tester.getRect(find.byKey(const Key('trial_upsell_claim'))).top));
}

/// Before any scroll, the heading's first line is drawn whole inside the title's scroll viewport, and
/// no line is cut by the viewport's edge.
void _expectHeadingFirstLineShown(WidgetTester tester) {
  final scrollable = find.descendant(of: _sheetScroll, matching: find.byType(Scrollable));
  expect(tester.state<ScrollableState>(scrollable).position.pixels, 0);
  final viewport = tester.getRect(scrollable);
  final title = find.byKey(const Key('trial_upsell_title'));
  final paragraph = tester.renderObject<RenderParagraph>(title);
  const start = TextPosition(offset: 0);
  final lineTop = paragraph.getOffsetForCaret(start, Rect.zero).dy;
  final lineHeight = paragraph.getFullHeightForCaret(start);
  final top = paragraph.localToGlobal(Offset(0, lineTop)).dy;
  final bottom = paragraph.localToGlobal(Offset(0, lineTop + lineHeight)).dy;
  expect(viewport.top <= top && bottom <= viewport.bottom + 0.01, isTrue,
      reason: 'the heading\'s first line spans $top..$bottom, outside its viewport $viewport');
  final text = tester.widget<Text>(title).data!;
  for (final box in paragraph.getBoxesForSelection(TextSelection(baseOffset: 0, extentOffset: text.length))) {
    final lineTop = paragraph.localToGlobal(Offset(0, box.top)).dy;
    final lineBottom = paragraph.localToGlobal(Offset(0, box.bottom)).dy;
    expect(lineBottom <= viewport.bottom + 0.01 || lineTop >= viewport.bottom - 0.01, isTrue,
        reason: 'a heading line ($lineTop..$lineBottom) is cut by the viewport edge at ${viewport.bottom}');
  }
}
