import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/pages/on_device/free_cap_sheet.dart';
import 'package:omi/pages/on_device/on_device_components.dart';
import 'package:omi/pages/on_device/on_phone_banner.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/settings/widgets/plans/plan_display_name.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/billing/play_billing.dart';
import 'package:omi/services/experiments/superwall_gate.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/services/capture/phone_transcription_choice.dart';
import 'package:omi/services/capture/stt_mode_resolver.dart';
import 'package:omi/widgets/freemium_switch_dialog.dart';

import '../helpers/real_fonts.dart';
import '../support/fake_play_billing.dart';

const _atCap =
    TranscriptionAllowanceSnapshot(mode: 'on_device', reason: 'plan_allowance_exhausted', remainingSeconds: 0);

UserSubscriptionResponse _subscription(
        {PlanType plan = PlanType.basic,
        TranscriptionAllowanceSnapshot? allowance = _atCap,
        bool trialEligible = false,
        PaymentIssue? paymentIssue}) =>
    UserSubscriptionResponse(
        subscription: Subscription(plan: plan, status: SubscriptionStatus.active),
        transcriptionSecondsUsed: 18000,
        transcriptionSecondsLimit: 18000,
        wordsTranscribedUsed: 0,
        insightsGainedUsed: 0,
        trialEligible: trialEligible,
        transcriptionAllowance: allowance,
        paymentIssue: paymentIssue);

UsageProvider _usage({PlanType plan = PlanType.basic, TranscriptionAllowanceSnapshot? allowance = _atCap}) =>
    UsageProvider()..debugSetSubscription(_subscription(plan: plan, allowance: allowance));

/// A reader whose rail, prices and loading state the test sets, and which counts the fetches the sheet asks for.
class _Usage extends UsageProvider {
  _Usage({
    bool trialEligible = false,
    PlanType plan = PlanType.basic,
    bool cancelAtPeriodEnd = false,
    PaymentIssue? paymentIssue,
    TranscriptionAllowanceSnapshot? allowance = _atCap,
    this.play = false,
    this.buysPlay = false,
    this.stale = false,
    this.offers,
    this.unknown = false,
  }) {
    debugSetSubscription(UserSubscriptionResponse(
      subscription: Subscription(plan: plan, status: SubscriptionStatus.active, cancelAtPeriodEnd: cancelAtPeriodEnd),
      transcriptionSecondsUsed: 18000,
      transcriptionSecondsLimit: 18000,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
      trialEligible: trialEligible,
      transcriptionAllowance: allowance,
      paymentIssue: paymentIssue,
    ));
  }

  final bool play;
  final bool buysPlay;
  final bool stale;
  final bool unknown;
  PlayOffers? offers;
  bool loading = false;
  int catalogLoads = 0;
  int playRetries = 0;

  void finishLoading({Map<String, dynamic>? catalog}) {
    loading = false;
    if (catalog != null) debugSetAvailablePlans(catalog);
    notifyListeners();
  }

  @override
  bool get buysThroughPlay => buysPlay || play;
  @override
  bool get subscriptionStale => stale;
  @override
  bool get playBilledPurchaser => play;
  @override
  bool get billingProviderUnknown => unknown;
  @override
  bool get billingProviderPending => false;
  @override
  PlayOffers? get playOffers => offers;
  @override
  bool get playOffersLoading => play && loading;
  @override
  bool get isLoadingPlans => !play && loading;
  @override
  void retryPlayOffers() => playRetries++;
  @override
  Future<void> loadAvailablePlans() async => catalogLoads++;
}

PlayPlanOffer _playPlan(String interval, {int? trialDays, String? trialFormattedPrice}) => PlayPlanOffer(
      basePlanId: interval == 'year' ? 'yearly' : 'monthly',
      interval: interval,
      formattedPrice: interval == 'year' ? '₹22,500.00' : '₹2,500.00',
      priceMicros: interval == 'year' ? 22500000000 : 2500000000,
      currencyCode: 'INR',
      base: omiProDetails().first,
      trial: trialDays == null ? null : omiProDetails().last,
      trialDays: trialDays,
      trialFormattedPrice: trialDays == null ? null : (trialFormattedPrice ?? 'Free'),
    );

PlayOffers _playOffers({int? yearlyTrial, int? monthlyTrial, String? yearlyTrialText}) => PlayOffers(
      monthly: _playPlan('month', trialDays: monthlyTrial),
      yearly: _playPlan('year', trialDays: yearlyTrial, trialFormattedPrice: yearlyTrialText),
    );

Map<String, dynamic> _catalog({String currency = 'usd', bool yearly = true, String tier = 'unlimited_v2'}) => {
      'plans': [
        {'id': 'price_month', 'plan_id': tier, 'interval': 'month', 'unit_amount': 2999, 'currency': currency},
        if (yearly)
          {'id': 'price_year', 'plan_id': tier, 'interval': 'year', 'unit_amount': 26991, 'currency': currency},
      ],
    };

const _yearly = PaywallPrice(priceId: 'price_year', interval: 'year', amountMinor: 26991, currency: 'usd');
const FreeCapOffer _plain = (price: _yearly, trialDays: null);

/// The label the sheet shows for [usage], through the real sheet.
Future<String?> _line(WidgetTester tester, UsageProvider usage) async {
  await tester.pumpWidget(_app(FreeCapSheet(offer: freeCapUpgradeOffer(usage), onChoice: (_) {})));
  final line = find.byKey(const Key('free_cap_price'));
  return line.evaluate().isEmpty ? null : tester.widget<Text>(line).data;
}

Rect _card(WidgetTester tester) => tester.getRect(find.byKey(const Key('free_cap_pro')));
double _topInset(WidgetTester tester) => tester.getTopLeft(find.text('Omi Pro')).dy - _card(tester).top;
double _bottomInset(WidgetTester tester) =>
    _card(tester).bottom - tester.getBottomLeft(find.byKey(const Key('free_cap_upgrade'))).dy;

Future<void> _open(
  WidgetTester tester,
  UsageProvider usage, {
  Locale locale = const Locale('en'),
  double textScale = 1,
  bool settle = true,
}) async {
  await tester.pumpWidget(_app(
    Builder(
      builder: (context) => TextButton(
        onPressed: () => showFreeCapSheet(context, usage: usage),
        child: const Text('open'),
      ),
    ),
    locale: locale,
    textScale: textScale,
  ));
  await tester.tap(find.text('open'));
  if (settle) {
    await tester.pumpAndSettle();
  } else {
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 350));
  }
}

Widget _app(Widget child, {Locale locale = const Locale('en'), double textScale = 1}) => MaterialApp(
      locale: locale,
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      builder: (context, home) => MediaQuery(
        data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(textScale)),
        child: home!,
      ),
      home: Scaffold(body: child),
    );

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(loadFonts);
  setUp(() async {
    SuperwallGate.resetForTesting();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  group('free cap sheet', () {
    testWidgets('Omi Pro comes first and each choice is returned cleanly once', (tester) async {
      final first = <FreeCapChoice>[];
      await tester.pumpWidget(_app(FreeCapSheet(onChoice: first.add)));
      final upgrade = tester.getTopLeft(find.byKey(const Key('free_cap_upgrade')));
      final phone = tester.getTopLeft(find.byKey(const Key('free_cap_phone')));
      expect(upgrade.dy, lessThan(phone.dy));
      await tester.tap(find.byKey(const Key('free_cap_upgrade')));
      // Double-tap or second choice on the same sheet does not fire twice.
      await tester.tap(find.byKey(const Key('free_cap_upgrade')));
      await tester.tap(find.byKey(const Key('free_cap_phone')));
      expect(first, [FreeCapChoice.upgrade]);

      final second = <FreeCapChoice>[];
      await tester.pumpWidget(_app(FreeCapSheet(key: const Key('sheet_2'), onChoice: second.add)));
      await tester.tap(find.byKey(const Key('free_cap_phone')));
      await tester.tap(find.byKey(const Key('free_cap_phone')));
      expect(second, [FreeCapChoice.transcribeOnPhone]);
    });

    testWidgets('trial CTA formats zero price when trial is active and falls back safely otherwise', (tester) async {
      const trialOffer = (price: _yearly, trialDays: 7);
      await tester.pumpWidget(_app(FreeCapSheet(offer: trialOffer, onChoice: (_) {})));
      expect(find.text('Try for US\$0.00'), findsOneWidget);
      expect(find.text('Upgrade to Omi Pro'), findsNothing);

      const eurPrice = PaywallPrice(priceId: 'price_eur', interval: 'year', amountMinor: 26991, currency: 'eur');
      await tester.pumpWidget(_app(FreeCapSheet(offer: (price: eurPrice, trialDays: 7), onChoice: (_) {})));
      expect(find.text('Try for €0.00'), findsOneWidget);

      const jpyPrice = PaywallPrice(priceId: 'price_jpy', interval: 'year', amountMinor: 40000, currency: 'jpy');
      await tester.pumpWidget(_app(FreeCapSheet(offer: (price: jpyPrice, trialDays: 7), onChoice: (_) {})));
      expect(find.text('Try for ¥0'), findsOneWidget);

      const playPrice = PaywallPrice(
          priceId: 'play_year', interval: 'year', amountMinor: 2250000, currency: 'inr', trialDisplay: 'Free');
      await tester.pumpWidget(_app(FreeCapSheet(offer: (price: playPrice, trialDays: 3), onChoice: (_) {})));
      expect(find.text('Try for Free'), findsOneWidget);

      // Google Play prices with missing/empty trialDisplay never fabricate formatBillingPrice(0, currency).
      const playEmptyTrial = PaywallPrice(
          priceId: 'play_year',
          interval: 'year',
          amountMinor: 2250000,
          currency: 'inr',
          display: '₹22,500.00',
          trialDisplay: '');
      await tester.pumpWidget(_app(FreeCapSheet(offer: (price: playEmptyTrial, trialDays: 3), onChoice: (_) {})));
      expect(find.text('Upgrade to Omi Pro'), findsOneWidget);
      expect(find.textContaining('₹0'), findsNothing);

      await tester.pumpWidget(_app(FreeCapSheet(offer: _plain, onChoice: (_) {})));
      expect(find.text('Upgrade to Omi Pro'), findsOneWidget);

      await tester.pumpWidget(_app(FreeCapSheet(offer: (price: _yearly, trialDays: 0), onChoice: (_) {})));
      expect(find.text('Upgrade to Omi Pro'), findsOneWidget);

      // While loading, CTA renders accent + OmiSpinner, hides offer line even if non-null, and ignores taps.
      var taps = 0;
      await tester.pumpWidget(_app(FreeCapSheet(offer: trialOffer, loading: true, onChoice: (_) => taps++)));
      expect(find.descendant(of: find.byKey(const Key('free_cap_upgrade')), matching: find.byType(OmiSpinner)),
          findsOneWidget);
      final btnWidget = tester.widget<TextButton>(
          find.descendant(of: find.byKey(const Key('free_cap_upgrade')), matching: find.byType(TextButton)));
      expect(btnWidget.style?.backgroundColor?.resolve({}), OmiColors.accent);
      expect(find.textContaining('7 days free'), findsNothing);
      final held = find.ancestor(of: find.byKey(const Key('free_cap_price')), matching: find.byType(ExcludeSemantics));
      expect(tester.widget<ExcludeSemantics>(held.first).excluding, isTrue);
      await tester.tap(find.byKey(const Key('free_cap_upgrade')));
      expect(taps, 0);

      // Once loading completes on the same widget instance, Upgrade is clickable once.
      await tester.pumpWidget(_app(FreeCapSheet(offer: trialOffer, loading: false, onChoice: (_) => taps++)));
      await tester.tap(find.byKey(const Key('free_cap_upgrade')));
      expect(taps, 1);
    });

    test('no price while a sent Omi Pro code has no answer', () {
      final usage = _Usage(trialEligible: true)
        ..debugSetAvailablePlans(_catalog())
        ..addPendingCode('OMI-TEST-CODE');
      expect(freeCapUpgradeOffer(usage), isNull);
      usage.removePendingCode('OMI-TEST-CODE');
      expect(freeCapUpgradeOffer(usage)?.price.priceId, 'price_year');
    });

    test('freeCapUpgradeOffer and loadFreeCapPrices enforce eligibility, Play rail, and declined-trial guards', () {
      // Null / paid / unknown / cancelAtPeriodEnd / buysThroughPlay non-Play -> null offer.
      expect(freeCapUpgradeOffer(UsageProvider()), isNull);
      final paid = _Usage(trialEligible: true, plan: PlanType.unlimited)..debugSetAvailablePlans(_catalog());
      expect(freeCapUpgradeOffer(paid), isNull);
      final unknownPlan = _Usage(trialEligible: true, plan: PlanType.unknown('legacy'))
        ..debugSetAvailablePlans(_catalog());
      expect(freeCapUpgradeOffer(unknownPlan), isNull);
      final canceling = _Usage(trialEligible: true, cancelAtPeriodEnd: true)..debugSetAvailablePlans(_catalog());
      expect(freeCapUpgradeOffer(canceling), isNull);

      final crossRail = _Usage(trialEligible: true, buysPlay: true, play: false)..debugSetAvailablePlans(_catalog());
      expect(freeCapUpgradeOffer(crossRail), isNull);
      loadFreeCapPrices(crossRail);
      expect((crossRail.catalogLoads, crossRail.playRetries), (0, 0));

      // Stale or non-declined paymentIssue stays paid-price eligible without a trial promise.
      final stale = _Usage(trialEligible: true, stale: true)..debugSetAvailablePlans(_catalog());
      expect(freeCapUpgradeOffer(stale)?.price.priceId, 'price_year');
      expect(freeCapUpgradeOffer(stale)?.trialDays, isNull);
      final renewalIssue = _Usage(
        trialEligible: true,
        paymentIssue:
            const PaymentIssue(status: 'past_due', plan: PlanType.unlimited, kind: PaymentIssue.renewalDeclined),
      )..debugSetAvailablePlans(_catalog());
      expect(freeCapUpgradeOffer(renewalIssue)?.price.priceId, 'price_year');
      expect(freeCapUpgradeOffer(renewalIssue)?.trialDays, isNull);

      // Monthly-only Stripe fallback never promises a free trial (matches paywall-trial-yearly-only).
      final monthlyOnly = _Usage(trialEligible: true)..debugSetAvailablePlans(_catalog(yearly: false));
      expect(freeCapUpgradeOffer(monthlyOnly)?.price.interval, 'month');
      expect(freeCapUpgradeOffer(monthlyOnly)?.trialDays, isNull);

      // Play offer with empty trialDisplay drops trialDays.
      final emptyPlayTrial = _Usage(
        trialEligible: true,
        play: true,
        offers: _playOffers(yearlyTrial: 3, yearlyTrialText: ''),
      );
      expect(freeCapUpgradeOffer(emptyPlayTrial)?.trialDays, isNull);

      // First trial charge declined: null offer, never blocks loading, never fetches plans.
      final declined = _Usage(
        trialEligible: true,
        paymentIssue:
            const PaymentIssue(status: 'past_due', plan: PlanType.unlimited, kind: PaymentIssue.trialChargeDeclined),
      )
        ..loading = true
        ..debugSetAvailablePlans(_catalog());
      expect(freeCapUpgradeOffer(declined), isNull);
      expect(freeCapPricesLoading(declined), isFalse);
      loadFreeCapPrices(declined);
      expect((declined.catalogLoads, declined.playRetries), (0, 0));
    });

    testWidgets('Omi Pro uses quiet surface hierarchy, aligns on 16pt grid, and uses one sheet header title',
        (tester) async {
      final usage = _Usage(trialEligible: true)..debugSetAvailablePlans(_catalog());
      addTearDown(usage.dispose);
      await _open(tester, usage);
      expect(find.text('Choose how to keep transcribing'), findsOneWidget);
      expect(find.text('Your free cloud transcription has paused.'), findsOneWidget);
      expect(find.text('Omi is still recording.'), findsNothing);
      final titleRect = tester.getRect(find.text('Choose how to keep transcribing'));
      final closeRect = tester.getRect(find.byType(OmiCloseButton));
      expect(titleRect.top, lessThan(closeRect.bottom), reason: 'title sits in the sheet header next to close X');

      final sheetLeft = tester.getRect(find.byType(OmiSheetScaffold)).left;
      expect(tester.getTopLeft(find.text('Omi Pro')).dx, sheetLeft + 16.0);
      expect(tester.getRect(find.byKey(const Key('free_cap_upgrade'))).left, sheetLeft + 16.0);
      expect(tester.getRect(find.byKey(const Key('free_cap_phone'))).left, sheetLeft);
      expect(tester.getTopLeft(find.byIcon(onDevicePhoneIcon)).dx, lessThan(sheetLeft + 24.0),
          reason: 'phone icon aligns on the 16pt sheet grid instead of double horizontal padding');

      final proWidget = tester.widget(find.byKey(const Key('free_cap_pro')));
      expect(proWidget, isNot(isA<Container>()));
    });

    testWidgets('showFreeCapSheet keeps popped guard across rebuilds and ignores taps when not current route',
        (tester) async {
      final usage = _Usage(trialEligible: true)..debugSetAvailablePlans(_catalog());
      addTearDown(usage.dispose);
      final results = <FreeCapChoice?>[];
      await tester.pumpWidget(_app(Builder(
        builder: (context) => TextButton(
          onPressed: () async => results.add(await showFreeCapSheet(context, usage: usage)),
          child: const Text('open'),
        ),
      )));
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();

      // Trigger ListenableBuilder rebuild (OmiSheetScaffold child Builder must not reset popped guard).
      usage.notifyListeners();
      await tester.pump();
      await tester.tap(find.byKey(const Key('free_cap_upgrade')));
      await tester.pump();
      await tester.tap(find.byKey(const Key('free_cap_phone')), warnIfMissed: false);
      await tester.pumpAndSettle();
      expect(results, [FreeCapChoice.upgrade]);
    });

    for (final locale in const [Locale('en'), Locale('de'), Locale('ja'), Locale('ar')]) {
      testWidgets('showFreeCapSheet at AX5 fits cleanly without overflow in ${locale.languageCode}', (tester) async {
        tester.view.physicalSize = const Size(402, 874);
        tester.view.devicePixelRatio = 1;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);
        final usage = _Usage(trialEligible: true)..debugSetAvailablePlans(_catalog());
        addTearDown(usage.dispose);
        await _open(tester, usage, locale: locale, textScale: 53 / 17);
        final sheetTitle = tester.renderObject<RenderParagraph>(
            find.descendant(of: find.byType(OmiSheetScaffold), matching: find.byType(Text)).first);
        final closeRect = tester.getRect(find.byType(OmiCloseButton));
        final titleRect =
            tester.getRect(find.descendant(of: find.byType(OmiSheetScaffold), matching: find.byType(Text)).first);
        expect(titleRect.top, lessThan(closeRect.bottom));
        expect(sheetTitle.didExceedMaxLines, isFalse, reason: 'sheet title must not truncate at AX5');
        expect(find.byKey(const Key('free_cap_upgrade')), findsOneWidget);
        expect(tester.takeException(), isNull);
      });
    }

    for (final scale in [1.0, 1.6, 53 / 17]) {
      testWidgets('Pro price and action precede benefits only at large text ($scale)', (tester) async {
        tester.view.physicalSize = const Size(402, 874);
        tester.view.devicePixelRatio = 1;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);
        final usage = _Usage(trialEligible: true)..debugSetAvailablePlans(_catalog());
        addTearDown(usage.dispose);
        await _open(tester, usage, textScale: scale);
        final titleRect = tester.getRect(find.text('Choose how to keep transcribing'));
        final proTop = tester.getTopLeft(find.text('Omi Pro')).dy;
        expect(proTop - titleRect.bottom, greaterThanOrEqualTo(OmiSpacing.md),
            reason: 'sheet title and Omi Pro heading stay visibly separated at $scale');
        final upgrade = tester.getRect(find.byKey(const Key('free_cap_upgrade')));
        final price = tester.getRect(find.byKey(const Key('free_cap_price')));
        expect(upgrade.bottom, lessThan(price.top));
        expect(price.bottom, lessThanOrEqualTo(tester.getRect(find.byType(OmiSheetScaffold)).bottom));
        for (final benefit in [
          'Unlimited cloud transcription',
          'Best accuracy',
          'Transcribes your waiting recordings'
        ]) {
          final rect = tester.getRect(find.text(benefit));
          if (scale > 1.6) {
            expect(price.bottom, lessThan(rect.top));
          } else {
            expect(rect.bottom, lessThan(upgrade.top));
          }
        }
        expect(price.bottom, lessThan(tester.getTopLeft(find.byKey(const Key('free_cap_phone'))).dy));
      });
    }

    for (final scale in [1.0, 53 / 17]) {
      testWidgets('declined trial explains the declined charge instead of free-cap pause (Stripe, $scale)',
          (tester) async {
        tester.view.physicalSize = const Size(402, 874);
        tester.view.devicePixelRatio = 1;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);
        final usage = _Usage(
          paymentIssue: const PaymentIssue(
            status: 'past_due',
            plan: PlanType.unlimited,
            kind: PaymentIssue.trialChargeDeclined,
          ),
          allowance: const TranscriptionAllowanceSnapshot(
            mode: 'managed',
            reason: 'support_credit',
            remainingSeconds: 1200,
          ),
        );
        addTearDown(usage.dispose);
        await _open(tester, usage, textScale: scale);
        final l10n = lookupAppLocalizations(const Locale('en'));
        expect(find.text(l10n.trialChargeDeclinedMessage), findsOneWidget);
        expect(find.text(l10n.freeCapBody), findsNothing);
      });

      testWidgets('declined trial uses Play neutral paused copy on Play builds ($scale)', (tester) async {
        tester.view.physicalSize = const Size(402, 874);
        tester.view.devicePixelRatio = 1;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);
        final usage = _Usage(
          buysPlay: true,
          paymentIssue: const PaymentIssue(
            status: 'past_due',
            plan: PlanType.unlimited,
            kind: PaymentIssue.trialChargeDeclined,
          ),
        );
        addTearDown(usage.dispose);
        await _open(tester, usage, textScale: scale);
        final l10n = lookupAppLocalizations(const Locale('en'));
        expect(
          find.text(l10n.playStripePlanPaused(planDisplayName(PlanType.unlimited, const [], l10n))),
          findsOneWidget,
        );
        expect(find.text(l10n.freeCapBody), findsNothing);
      });

      testWidgets('active support credit shows live cloud balance instead of free-cap pause ($scale)', (tester) async {
        tester.view.physicalSize = const Size(402, 874);
        tester.view.devicePixelRatio = 1;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);
        final l10n = lookupAppLocalizations(const Locale('en'));
        final withBalance = _Usage(
          allowance: const TranscriptionAllowanceSnapshot(
            mode: 'managed',
            reason: 'support_credit',
            remainingSeconds: 3600,
          ),
        )..debugSetAvailablePlans(_catalog());
        addTearDown(withBalance.dispose);
        await _open(tester, withBalance, textScale: scale);
        expect(find.text(l10n.cloudMinutesAvailable(60)), findsOneWidget);
        expect(find.text(l10n.freeCapBody), findsNothing);
      });

      testWidgets('managed support credit with zero remaining omits the paused line cleanly ($scale)', (tester) async {
        tester.view.physicalSize = const Size(402, 874);
        tester.view.devicePixelRatio = 1;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);
        final l10n = lookupAppLocalizations(const Locale('en'));
        final noRemaining = _Usage(
          allowance: const TranscriptionAllowanceSnapshot(
            mode: 'managed',
            reason: 'support_credit',
            remainingSeconds: 0,
          ),
        )..debugSetAvailablePlans(_catalog());
        addTearDown(noRemaining.dispose);
        await _open(tester, noRemaining, textScale: scale);
        expect(find.text(l10n.freeCapBody), findsNothing);
        expect(find.byKey(const Key('free_cap_upgrade')), findsOneWidget);
      });
    }

    testWidgets('the offer Upgrade opens sits under it, in full contrast', (tester) async {
      await tester.pumpWidget(_app(FreeCapSheet(offer: _plain, onChoice: (_) {})));
      final price = find.byKey(const Key('free_cap_price'));
      expect(find.text('US\$269.91/year'), findsOneWidget);
      expect(tester.widget<Text>(price).style?.color, OmiColors.textPrimary);
      expect(
          tester.getTopLeft(price).dy, greaterThan(tester.getBottomLeft(find.byKey(const Key('free_cap_upgrade'))).dy));
      expect(tester.getBottomLeft(price).dy, lessThan(tester.getTopLeft(find.byKey(const Key('free_cap_phone'))).dy));
    });

    testWidgets('while prices load one silent line is held, so nothing moves when the price arrives', (tester) async {
      await tester.pumpWidget(_app(FreeCapSheet(loading: true, onChoice: (_) {})));
      expect(find.textContaining(r'$'), findsNothing);
      final held = find.ancestor(of: find.byKey(const Key('free_cap_price')), matching: find.byType(ExcludeSemantics));
      expect(tester.widget<ExcludeSemantics>(held.first).excluding, isTrue);
      final upgrade = tester.getRect(find.byKey(const Key('free_cap_upgrade')));
      final phone = tester.getRect(find.byKey(const Key('free_cap_phone')));
      await tester.pumpWidget(_app(FreeCapSheet(offer: _plain, onChoice: (_) {})));
      expect(tester.getRect(find.byKey(const Key('free_cap_upgrade'))), upgrade);
      expect(tester.getRect(find.byKey(const Key('free_cap_phone'))), phone);
    });

    testWidgets('no price once loading ends: no line and no gap left in the card', (tester) async {
      await tester.pumpWidget(_app(FreeCapSheet(onChoice: (_) {})));
      expect(find.byKey(const Key('free_cap_price')), findsNothing);
      // The card's padding under Upgrade equals its padding above the plan name.
      expect(_bottomInset(tester), _topInset(tester));
    });

    testWidgets('a trial-eligible reader sees the trial the paywall opens on, the rest the plain price',
        (tester) async {
      final trial = _Usage(trialEligible: true)..debugSetAvailablePlans(_catalog());
      expect(await _line(tester, trial), '7 days free, then US\$269.91/year');
      final noTrial = _Usage()..debugSetAvailablePlans(_catalog());
      expect(await _line(tester, noTrial), 'US\$269.91/year');
    });

    testWidgets('Superwall-enrolled or unconfirmed readers keep Upgrade to Omi Pro with no trial promise',
        (tester) async {
      SharedPreferencesUtil().uid = 'uid-ios';
      final identity = ValueNotifier<String?>('uid-ios');
      final usage = _Usage(trialEligible: true)..debugSetAvailablePlans(_catalog());
      addTearDown(usage.dispose);

      // 1. Enrolled in Superwall (live iOS prod path): no "$0.00" CTA and no "days free" footnote.
      expect(await SuperwallGate.refresh('uid-ios', readFresh: (_) async => true, identity: identity), isTrue);
      await tester.pumpWidget(_app(Builder(
        builder: (context) => TextButton(
          onPressed: () => showFreeCapSheet(
            context,
            usage: usage,
            superwallPlatformSupported: true,
            readSuperwallCached: (_) => true,
            settledIdentity: identity,
          ),
          child: const Text('open'),
        ),
      )));
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();
      expect(find.text('Upgrade to Omi Pro'), findsOneWidget);
      expect(find.textContaining('Try for'), findsNothing);
      expect(find.textContaining('days free'), findsNothing);
      expect(find.text('US\$269.91/year'), findsOneWidget);
      await tester.tap(find.byType(OmiCloseButton));
      await tester.pumpAndSettle();

      // 2. Unconfirmed before launch refresh finishes: fails closed to "Upgrade to Omi Pro" too,
      // then updates live to "Try for US$0.00" only after refresh explicitly confirms the rule is off.
      SuperwallGate.resetForTesting();
      await tester.pumpWidget(_app(Builder(
        builder: (context) => TextButton(
          onPressed: () => showFreeCapSheet(
            context,
            usage: usage,
            superwallPlatformSupported: true,
            readSuperwallCached: (_) => false,
            settledIdentity: identity,
          ),
          child: const Text('open-unconfirmed'),
        ),
      )));
      await tester.tap(find.text('open-unconfirmed'));
      await tester.pumpAndSettle();
      expect(find.text('Upgrade to Omi Pro'), findsOneWidget);
      expect(find.textContaining('Try for'), findsNothing);
      expect(find.textContaining('days free'), findsNothing);

      expect(await SuperwallGate.refresh('uid-ios', readFresh: (_) async => false, identity: identity), isFalse);
      await tester.pumpAndSettle();
      expect(find.text('Try for US\$0.00'), findsOneWidget);
      expect(find.text('7 days free, then US\$269.91/year'), findsOneWidget);
    });

    testWidgets('Google Play readers see Play\'s own price and trial, never the Stripe catalog', (tester) async {
      final trial = _Usage(trialEligible: true, play: true, offers: _playOffers(yearlyTrial: 3, monthlyTrial: 3))
        ..debugSetAvailablePlans(_catalog());
      expect(await _line(tester, trial), '3 days free, then ₹22,500.00/year');
      // Play lists no yearly trial for this account: the Play plans start on yearly at the plain price.
      final noYearlyTrial = _Usage(trialEligible: true, play: true, offers: _playOffers(monthlyTrial: 7));
      expect(await _line(tester, noYearlyTrial), '₹22,500.00/year');
      final ineligible = _Usage(play: true, offers: _playOffers(yearlyTrial: 7, monthlyTrial: 7));
      expect(await _line(tester, ineligible), '₹22,500.00/year');
      final notLoaded = _Usage(trialEligible: true, play: true)..debugSetAvailablePlans(_catalog());
      expect(await _line(tester, notLoaded), isNull);
      final unknown = _Usage(trialEligible: true, unknown: true)..debugSetAvailablePlans(_catalog());
      expect(await _line(tester, unknown), isNull);
    });

    test('Upgrade starts on the yearly price, from the loaded catalog only', () {
      final usage = _usage();
      expect(freeCapUpgradeOffer(usage), isNull);
      usage.debugSetAvailablePlans(_catalog());
      expect(freeCapUpgradeOffer(usage)?.price.priceId, 'price_year');
      expect(freeCapUpgradeOffer(usage)?.price.formatted, 'US\$269.91');
      usage.debugSetAvailablePlans(_catalog(yearly: false));
      expect(freeCapUpgradeOffer(usage)?.price.priceId, 'price_month');
      usage.debugSetAvailablePlans(_catalog(currency: 'EUR'));
      expect(freeCapUpgradeOffer(usage)?.price.formatted, '€269.91');
      usage.debugSetAvailablePlans(_catalog(tier: 'unlimited'));
      expect(freeCapUpgradeOffer(usage), isNull);
    });

    test('opening fetches only the missing prices, from the reader\'s own store', () {
      final stripe = _Usage();
      loadFreeCapPrices(stripe);
      expect((stripe.catalogLoads, stripe.playRetries), (1, 0));
      stripe.debugSetAvailablePlans(_catalog());
      loadFreeCapPrices(stripe);
      expect((stripe.catalogLoads, stripe.playRetries), (1, 0));

      final play = _Usage(play: true);
      loadFreeCapPrices(play);
      expect((play.catalogLoads, play.playRetries), (0, 1));
      play.offers = _playOffers(yearlyTrial: 7, monthlyTrial: 7);
      loadFreeCapPrices(play);
      expect((play.catalogLoads, play.playRetries), (0, 1));

      final unknown = _Usage(unknown: true);
      loadFreeCapPrices(unknown);
      expect((unknown.catalogLoads, unknown.playRetries), (0, 0));
    });

    testWidgets('the opened sheet shows the trial offer once the plans arrive', (tester) async {
      final usage = _Usage(trialEligible: true)..loading = true;
      await _open(tester, usage, settle: false);
      expect(find.byKey(const Key('free_cap_upgrade')), findsOneWidget);
      expect(find.descendant(of: find.byKey(const Key('free_cap_upgrade')), matching: find.byType(OmiSpinner)),
          findsOneWidget);
      expect(find.textContaining(r'$'), findsNothing);
      usage.finishLoading(catalog: _catalog());
      await tester.pumpAndSettle();
      expect(find.text('7 days free, then US\$269.91/year'), findsOneWidget);
      expect(find.text('Try for US\$0.00'), findsOneWidget);
    });

    testWidgets('the opened sheet closes the held line when the plans fail to load', (tester) async {
      final usage = _Usage()..loading = true;
      await _open(tester, usage, settle: false);
      expect(find.byKey(const Key('free_cap_price')), findsOneWidget);
      usage.finishLoading();
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('free_cap_price')), findsNothing);
      expect(_bottomInset(tester), _topInset(tester));
    });

    test('only a free plan at the cap is eligible', () {
      expect(FreemiumSwitchHandler.freeCapEligible(_usage()), isTrue);
      expect(FreemiumSwitchHandler.freeCapEligible(_usage(plan: PlanType.unlimited)), isFalse);
      expect(FreemiumSwitchHandler.freeCapEligible(_usage(allowance: null)), isFalse);
      expect(
          FreemiumSwitchHandler.freeCapEligible(_usage(
              allowance: const TranscriptionAllowanceSnapshot(mode: 'managed', reason: 'plan_within_allowance'))),
          isFalse);
      for (final reason in SttModeResolver.transientAllowanceReasons) {
        expect(
            FreemiumSwitchHandler.freeCapEligible(
                _usage(allowance: TranscriptionAllowanceSnapshot(mode: 'on_device', reason: reason))),
            isFalse,
            reason: reason);
      }
    });

    test('a Custom STT the reader set up is not asked again', () async {
      await SharedPreferencesUtil().saveCustomSttConfig(const CustomSttConfig(
          provider: SttProvider.deepgramLive, apiKey: 'k', url: 'wss://api.deepgram.com/v1/listen'));
      expect(FreemiumSwitchHandler.freeCapEligible(_usage()), isFalse);
    });

    test('the phone choice made automatically at the cap still gets the sheet', () async {
      await PhoneTranscriptionChoice.adopt(
          const CustomSttConfig(
              provider: SttProvider.onDeviceWhisper, language: 'en', identity: SttModeResolver.freemiumOnDeviceId),
          SharedPreferencesUtil());
      expect(FreemiumSwitchHandler.freeCapEligible(_usage()), isTrue);
    });
  });

  group('on-phone banner', () {
    test('shows only for a free plan transcribing on the phone', () {
      expect(showOnPhoneBanner(transcribingOnPhone: true, usage: _usage()), isTrue);
      expect(showOnPhoneBanner(transcribingOnPhone: false, usage: _usage()), isFalse);
      expect(showOnPhoneBanner(transcribingOnPhone: true, usage: _usage(plan: PlanType.unlimited)), isFalse);
      expect(showOnPhoneBanner(transcribingOnPhone: true, usage: UsageProvider()), isFalse);
    });

    testWidgets('tapping it opens the plans', (tester) async {
      var opened = 0;
      await tester.pumpWidget(_app(OnPhoneTranscriptionBanner(onUpgrade: () => opened++)));
      expect(find.text('Transcribing on this phone'), findsOneWidget);
      expect(find.text('Get Pro'), findsOneWidget);
      await tester.tap(find.byKey(const Key('on_phone_banner')));
      expect(opened, 1);
    });
  });
}
