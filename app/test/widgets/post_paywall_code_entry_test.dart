import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/payment.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/models/new_owner_offer.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/new_owner_offer_sheet.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/trial_upsell_sheet.dart';
import 'package:omi/pages/settings/widgets/plans/prepaid_code_sheet.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/render_shells.dart';

/// SCA-9589: a Pro code from an Omi order can be entered from the offer sheet that follows a closed
/// onboarding paywall (the 30-day downsell, or the new-owner price in its slot). The Superwall paywall
/// has no code field, so this is where its readers find one. A redeemed code closes the sheet the way
/// a purchase does. With `--dart-define=OMI_RENDER_OUTPUT=<dir>` it writes the PR evidence PNGs.

const _offer = PaywallOffer(
  tierId: 'unlimited_v2',
  monthly: PaywallPrice(priceId: 'price_month', interval: 'month', amountMinor: 2999, currency: 'usd'),
  yearly: PaywallPrice(priceId: 'price_year', interval: 'year', amountMinor: 26991, currency: 'usd'),
);

final _newOwner = NewOwnerOffer(
  state: NewOwnerOfferState.open,
  expiresAt: DateTime(2026, 12, 24, 10),
  regularAmountMinor: 26991,
  offerAmountMinor: 19900,
  currency: 'usd',
  promotionCode: 'new_owner_offer',
  priceId: 'price_year',
);

const _entry = ValueKey('prepaid_code_entry');

class _Usage extends UsageProvider {
  _Usage({required this.redeem});
  final bool redeem;
  @override
  UserSubscriptionResponse get subscription => UserSubscriptionResponse(
        trialEligible: true,
        subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
        transcriptionSecondsUsed: 0,
        transcriptionSecondsLimit: 18000,
        wordsTranscribedUsed: 0,
        insightsGainedUsed: 0,
        showSubscriptionUi: true,
        prepaidCodeRedeem: redeem,
      );
  @override
  bool get billingProviderUnknown => false;
  @override
  Future<void> fetchSubscription({bool fresh = false}) async {}
}

void main() {
  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'render-uid'});
    PackageInfo.setMockInitialValues(
      appName: 'Omi Test',
      packageName: 'com.omi.test',
      version: '1.0.0',
      buildNumber: '1',
      buildSignature: '',
    );
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });

  /// The sheet over the onboarding screen it rises on once the paywall has closed.
  Future<void> pumpOffer(
    WidgetTester tester,
    Future<Object?> Function(BuildContext context) open, {
    required bool redeem,
    List<Object?>? results,
    Brightness brightness = Brightness.dark,
  }) {
    final usage = _Usage(redeem: redeem);
    addTearDown(usage.dispose);
    return pumpSheetOnShell(
      tester,
      (context) async {
        final result = await open(context);
        results?.add(result);
      },
      background: const OnboardingStepShell(child: SizedBox.expand()),
      brightness: brightness,
      providers: [ChangeNotifierProvider<UsageProvider>.value(value: usage)],
    );
  }

  Future<bool?> trialUpsell(BuildContext context, {bool downsell = true}) => showOmiSheet<bool>(
        context: context,
        showCloseButton: false,
        builder: (_) => TrialUpsellContent(
          offer: _offer,
          price: _offer.yearly!,
          source: 'onboarding',
          downsell: downsell,
          checkout: (_, __, ___) async => PaywallCheckoutOutcome.cancelled,
        ),
      );

  final checkouts = <NewOwnerOffer>[];
  Future<bool> newOwner(BuildContext context) =>
      NewOwnerCloseOffer.present(context, _newOwner, source: 'onboarding', checkout: (_, offer) async {
        checkouts.add(offer);
        return PaywallCheckoutOutcome.cancelled;
      });

  /// The entry sits on the drag-handle row, right of the handle and above the title, and the sheet
  /// lays out exactly as it does without it (No thanks in the same place).
  Future<void> expectInCorner(
    WidgetTester tester,
    Future<Object?> Function(BuildContext context) open,
    Key title,
    Key decline, {
    double textScale = 1,
  }) async {
    tester.platformDispatcher.textScaleFactorTestValue = textScale;
    addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
    await pumpOffer(tester, open, redeem: false);
    final without = tester.getRect(find.byKey(decline));
    await tester.pumpWidget(const SizedBox());
    await pumpOffer(tester, open, redeem: true);
    expect(find.byKey(_entry), findsOneWidget);
    expect(tester.getRect(find.byKey(decline)), without);
    final entry = tester.getRect(find.byKey(_entry));
    final sheet = tester.getRect(find.byType(BottomSheet));
    expect(entry.height, greaterThanOrEqualTo(44));
    expect(entry.top, greaterThanOrEqualTo(sheet.top));
    expect(entry.bottom, lessThanOrEqualTo(tester.getRect(find.byKey(title)).top));
    expect(entry.left, greaterThan(sheet.center.dx + 18));
    expect(entry.right, lessThanOrEqualTo(sheet.right - OmiSpacing.md));
  }

  Future<void> redeemCode(WidgetTester tester) async {
    prepaidCodeRedeemer =
        (code) async => ApiSuccess(PrepaidCodeRedemption(plan: 'Omi Pro', endsAt: DateTime(2027, 1, 17, 5), months: 1));
    addTearDown(() => prepaidCodeRedeemer = redeemOrClaimCode);
    await tester.ensureVisible(find.byKey(_entry));
    await tester.tap(find.byKey(_entry));
    await settleRenderFrames(tester, frames: 10);
    await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), 'OMS-ABCD-EFGH-JKLM');
    await tester.pump();
    await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
    await settleRenderFrames(tester, frames: 10);
    await tester.tap(find.byKey(const ValueKey('prepaid_code_done')));
    await settleRenderFrames(tester, frames: 10);
    await tester.pump(const Duration(seconds: 5)); // the code sheet's delayed second plan read
  }

  group('30-day trial downsell', () {
    testWidgets('code entry in the top corner when a code can be redeemed, taking no room', (tester) async {
      await expectInCorner(tester, trialUpsell, const Key('trial_upsell_title'), const Key('trial_upsell_decline'));
      expect(find.text('Have a code?'), findsOneWidget);
    });

    testWidgets('code entry stays in its corner at the largest text size', (tester) async {
      await expectInCorner(tester, trialUpsell, const Key('trial_upsell_title'), const Key('trial_upsell_decline'),
          textScale: 3);
    });

    testWidgets('no code entry when a code cannot be redeemed', (tester) async {
      await pumpOffer(tester, trialUpsell, redeem: false);
      expect(find.byKey(const Key('trial_upsell_decline')), findsOneWidget);
      expect(find.byKey(_entry), findsNothing);
    });

    testWidgets('no code entry on a decline-moment arm: its paywall page has its own', (tester) async {
      await pumpOffer(tester, (context) => trialUpsell(context, downsell: false), redeem: true);
      expect(find.byKey(const Key('trial_upsell_decline')), findsOneWidget);
      expect(find.byKey(_entry), findsNothing);
    });

    testWidgets('a redeemed code closes the sheet with true, like a started trial', (tester) async {
      final results = <Object?>[];
      await pumpOffer(tester, trialUpsell, redeem: true, results: results);
      await redeemCode(tester);
      expect(find.byType(TrialUpsellContent), findsNothing);
      expect(results, [true]);
    });
  });

  group('new-owner close offer', () {
    setUp(checkouts.clear);

    testWidgets('code entry in the top corner when a code can be redeemed, taking no room', (tester) async {
      await expectInCorner(tester, newOwner, const Key('new_owner_offer_title'), const Key('new_owner_offer_decline'));
    });

    testWidgets('code entry stays in its corner at the largest text size', (tester) async {
      await expectInCorner(tester, newOwner, const Key('new_owner_offer_title'), const Key('new_owner_offer_decline'),
          textScale: 3);
    });

    testWidgets('no code entry when a code cannot be redeemed', (tester) async {
      await pumpOffer(tester, newOwner, redeem: false);
      expect(find.byKey(const Key('new_owner_offer_decline')), findsOneWidget);
      expect(find.byKey(_entry), findsNothing);
    });

    testWidgets('no code entry on the sheet without a redeem callback (decline-moment arm)', (tester) async {
      await pumpOffer(
        tester,
        (context) => showOmiSheet<bool>(context: context, builder: (_) => NewOwnerOfferSheet(offer: _newOwner)),
        redeem: true,
      );
      expect(find.byKey(const Key('new_owner_offer_decline')), findsOneWidget);
      expect(find.byKey(_entry), findsNothing);
    });

    testWidgets('a redeemed code closes the sheet as bought, with no checkout', (tester) async {
      final results = <Object?>[];
      await pumpOffer(tester, newOwner, redeem: true, results: results);
      await redeemCode(tester);
      expect(find.byType(NewOwnerOfferSheet), findsNothing);
      expect(results, [true]);
      expect(checkouts, isEmpty);
    });
  });

  for (final brightness in [Brightness.dark, Brightness.light]) {
    final theme = brightness.name;
    final light = brightness == Brightness.light ? 1 : 0;
    testWidgets('trial downsell with the code entry ($theme)', (tester) async {
      await pumpOffer(tester, trialUpsell, redeem: true, brightness: brightness);
      expect(find.byKey(_entry), findsOneWidget);
      await captureRenderFrame(tester, '${(7 + light).toString().padLeft(3, '0')}-mobile-ios-trial-upsell-code-$theme');
    });
    testWidgets('new-owner offer with the code entry ($theme)', (tester) async {
      await pumpOffer(tester, newOwner, redeem: true, brightness: brightness);
      expect(find.byKey(_entry), findsOneWidget);
      await captureRenderFrame(
          tester, '${(9 + light).toString().padLeft(3, '0')}-mobile-ios-new-owner-offer-code-$theme');
    });
  }
}
