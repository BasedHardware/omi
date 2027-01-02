import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/gen/payments_wire.g.dart' as wire;
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/settings/widgets/cancel_flow_offer.dart';
import 'package:omi/pages/settings/widgets/cancel_subscription_sheet.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/render_shells.dart';
import '../spine/c7_registry_test.dart' show RecordingAdapter;
import 'paid_cancel_fixture.dart';

// The last cancel step of the cancel-flow test (product/experiments/cancel-flow-offer.md), drawn with the real
// widgets: control, each offer, and the confirm step where the amount billed leads (App Review 3.1.2). Layout is
// checked at every run; `--dart-define=OMI_RENDER_OUTPUT=<dir>` also writes the PNGs.

class _Usage extends UsageProvider {
  _Usage() : super(deviceTimeZone: () async => 'UTC');

  @override
  Future<void> fetchSubscription({bool fresh = false}) async {}
}

UserSubscriptionResponse _response(Subscription sub) => UserSubscriptionResponse(
      subscription: sub,
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
    );

int _s(DateTime at) => at.millisecondsSinceEpoch ~/ 1000;
final _trialEnd = DateTime(2026, 12, 15, 12);
final _renewal = DateTime(2027, 3, 3, 12);

Subscription _trial() => Subscription(
      plan: PlanType.unlimitedV2,
      status: SubscriptionStatus.active,
      currentPeriodEnd: _s(_trialEnd),
      trialStart: _s(_trialEnd.subtract(const Duration(days: 7))),
      trialEnd: _s(_trialEnd),
      stripeSubscriptionId: 'sub_trial',
    );

Subscription _yearly() => Subscription(
      plan: PlanType.unlimitedV2,
      status: SubscriptionStatus.active,
      currentPeriodEnd: _s(_renewal),
      stripeSubscriptionId: 'sub_yearly',
    );

wire.GeneratedCancelFlowOfferResponse _priced(String offer, String group, DateTime charge) =>
    wire.GeneratedCancelFlowOfferResponse(
      experiment: 'cancel-flow-offer',
      arm: 'offer',
      offer: offer,
      group: group,
      firstYearAmount: 19900,
      monthlyEquivalentAmount: 1658,
      renewalAmount: 26991,
      chargeDate: _s(charge),
      currency: 'usd',
    );

void main() {
  setUpAll(loadFonts);
  setUp(() async {
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({});
    PackageInfo.setMockInitialValues(
        appName: 'Omi', packageName: 'com.omi.test', version: '1.0.0', buildNumber: '1', buildSignature: '');
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    AnalyticsManager.configure(RecordingAdapter());
    await AnalyticsManager.init();
    CancelFlowOfferExperiment.debugRecordExposure = (_, __) => true;
  });
  tearDown(() {
    CancelFlowOfferExperiment.debugRecordExposure = null;
    AnalyticsManager.resetForTesting();
  });

  Future<void> lastStep(
    WidgetTester tester,
    Subscription sub,
    wire.GeneratedCancelFlowOfferResponse? answer, {
    Brightness brightness = Brightness.light,
    String Function(AppLocalizations l10n)? reason,
    bool acceptOk = true,
    wire.GeneratedPaidRenewalOfferResponse? paid,
  }) async {
    await pumpRenderApp(
      tester,
      CancelSubscriptionFlow(
        loadOffer: () async => null,
        loadPaidOffer: () async => paid,
        loadTestOffer: (_) async => answer,
        acceptTestOffer: (_) async => acceptOk,
      ),
      brightness: brightness,
      includeDefaultProviders: false,
      providers: [ChangeNotifierProvider<UsageProvider>.value(value: _Usage()..debugSetSubscription(_response(sub)))],
    );
    final l10n = AppLocalizations.of(tester.element(find.byType(CancelSubscriptionFlow)));
    for (final label in [
      (reason ?? (l) => l.cancelReasonTooExpensive)(l10n),
      l10n.continueButton,
      l10n.skipForNow,
    ]) {
      await tester.tap(find.text(label));
      await settleRenderFrames(tester, frames: 10);
    }
    expect(find.text(l10n.justAMoment), findsOneWidget);
  }

  Future<void> confirm(WidgetTester tester) async {
    await tester.tap(find.byKey(const ValueKey('cancel_flow_offer_accept')));
    await settleRenderFrames(tester, frames: 8);
    expect(find.byType(OmiAlertDialog), findsOneWidget);
  }

  for (final brightness in Brightness.values) {
    final tone = brightness.name;

    for (final yearly in [false, true]) {
      final interval = yearly ? 'year' : 'month';
      testWidgets('paid renewal, $interval, $tone', (tester) async {
        await lastStep(tester, paidSubscription(), null, paid: paidQuote(yearly: yearly), brightness: brightness);
        await tester
            .tap(find.text(AppLocalizations.of(tester.element(find.byType(OmiButton).last)).cancelSubscription));
        await settleRenderFrames(tester, frames: 10);
        expect(find.byKey(const ValueKey('cancel_paid_offer_price')), findsOneWidget);
        await captureRenderFrame(tester, 'cancel-paid-$interval-$tone');
      });
    }

    testWidgets('control, $tone', (tester) async {
      await lastStep(tester, _trial(),
          const wire.GeneratedCancelFlowOfferResponse(experiment: 'cancel-flow-offer', arm: 'control'),
          brightness: brightness);
      await captureRenderFrame(tester, 'cancel-flow-control-trial-$tone');
    });

    testWidgets('monthly trial, too expensive, $tone', (tester) async {
      await lastStep(tester, _trial(), _priced('yearly_first_year_199', 'monthly_trial', _trialEnd),
          brightness: brightness);
      await captureRenderFrame(tester, 'cancel-flow-offer-monthly-trial-$tone');
      await confirm(tester);
      await captureRenderFrame(tester, 'cancel-flow-confirm-monthly-trial-$tone');
    });

    testWidgets('paid yearly, too expensive, $tone', (tester) async {
      await lastStep(tester, _yearly(), _priced('first_year_199', 'paid_yearly', _renewal), brightness: brightness);
      await captureRenderFrame(tester, 'cancel-flow-offer-paid-yearly-$tone');
      await confirm(tester);
      await captureRenderFrame(tester, 'cancel-flow-confirm-paid-yearly-$tone');
    });

    final moreDays = wire.GeneratedCancelFlowOfferResponse(
      experiment: 'cancel-flow-offer',
      arm: 'offer',
      offer: 'trial_extension',
      group: 'monthly_trial',
      extensionDays: 14,
      trialEnd: _s(_trialEnd.add(const Duration(days: 14))),
      currency: 'usd',
    );

    testWidgets('trial, another reason, $tone', (tester) async {
      await lastStep(tester, _trial(), moreDays, brightness: brightness, reason: (l) => l.cancelReasonNotUsing);
      await captureRenderFrame(tester, 'cancel-flow-offer-more-days-$tone');
    });

    for (final (offer, group, amount) in [
      ('trial_to_30', 'yearly_trial', 26991),
      ('trial_to_45', 'monthly_trial', 2999),
    ]) {
      testWidgets('longer trial, $offer, $tone', (tester) async {
        final end = _s(_trialEnd.add(const Duration(days: 23)));
        await lastStep(
            tester,
            _trial(),
            wire.GeneratedCancelFlowOfferResponse(
              experiment: 'cancel-trial-extension',
              arm: 'extend_offer',
              offer: offer,
              group: group,
              trialEnd: end,
              renewalAmount: amount,
              chargeDate: end,
              currency: 'usd',
            ),
            brightness: brightness);
        await tester
            .tap(find.text(AppLocalizations.of(tester.element(find.byType(OmiButton).last)).cancelSubscription));
        await settleRenderFrames(tester, frames: 10);
        expect(find.byKey(const ValueKey('cancel_trial_offer_price')), findsOneWidget);
        await captureRenderFrame(tester, 'cancel-$offer-$tone');
      });
    }

    testWidgets('trial, another reason, the accept fails, $tone', (tester) async {
      await lastStep(tester, _trial(), moreDays,
          brightness: brightness, reason: (l) => l.cancelReasonNotUsing, acceptOk: false);
      await tester.tap(find.byKey(const ValueKey('cancel_flow_offer_accept')));
      await settleRenderFrames(tester, frames: 10);
      // The failure is a line above the buttons; nothing floats over Cancel Subscription.
      expect(find.byKey(const ValueKey('cancel_step_error')), findsOneWidget);
      expect(find.byType(SnackBar), findsNothing);
      await captureRenderFrame(tester, 'cancel-flow-offer-failed-$tone');
    });
  }
}
