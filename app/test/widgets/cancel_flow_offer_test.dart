import 'dart:async';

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
import 'package:omi/pages/settings/widgets/paid_cancel_offer.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../spine/c7_registry_test.dart' show RecordingAdapter;
import 'paid_cancel_fixture.dart';

// The cancel-flow test (product/experiments/cancel-flow-offer.md): the server's arm decides the last step. The
// offer arm shows the reason's offer, a yearly price per month with the yearly charge under it; control and
// no arm show today's screen.

class _Usage extends UsageProvider {
  _Usage() : super(deviceTimeZone: () async => 'UTC');

  int cancels = 0;
  Completer<bool>? pendingCancel;
  int refreshes = 0;
  int catalogLoads = 0;

  @override
  Future<void> loadAvailablePlans() async => catalogLoads++;

  @override
  Future<void> fetchSubscription({bool fresh = false}) async => refreshes++;

  @override
  Future<bool> cancelUserSubscription({String? reason, String? reasonDetails}) async {
    cancels++;
    return pendingCancel == null || await pendingCancel!.future;
  }
}

UserSubscriptionResponse _response(Subscription sub) => UserSubscriptionResponse(
      subscription: sub,
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
    );

int _at(Duration fromNow) => DateTime.now().add(fromNow).millisecondsSinceEpoch ~/ 1000;

Subscription _trial() => Subscription(
      plan: PlanType.unlimitedV2,
      status: SubscriptionStatus.active,
      currentPeriodEnd: _at(const Duration(days: 5)),
      trialStart: _at(const Duration(days: -2)),
      trialEnd: _at(const Duration(days: 5)),
      stripeSubscriptionId: 'sub_trial',
    );

Subscription _yearly() => Subscription(
      plan: PlanType.unlimitedV2,
      status: SubscriptionStatus.active,
      currentPeriodEnd: _at(const Duration(days: 60)),
      stripeSubscriptionId: 'sub_yearly',
    );

wire.GeneratedCancelFlowOfferResponse _yearlyOffer(String offer, String group, int chargeDate) =>
    wire.GeneratedCancelFlowOfferResponse(
      experiment: 'cancel-flow-offer',
      arm: 'offer',
      offer: offer,
      group: group,
      firstYearAmount: 19900,
      monthlyEquivalentAmount: 1658,
      renewalAmount: 26991,
      chargeDate: chargeDate,
      currency: 'usd',
    );

final _terms = find.byKey(const ValueKey('cancel_flow_offer_terms'));
final _accept = find.byKey(const ValueKey('cancel_flow_offer_accept'));

Finder _button(String label) => find.widgetWithText(OmiButton, label);

void main() {
  late RecordingAdapter analytics;
  late List<(String, String)> exposures;
  setUp(() async {
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({});
    PackageInfo.setMockInitialValues(
      appName: 'Omi Test',
      packageName: 'com.omi.test',
      version: '1.0.0',
      buildNumber: '1',
      buildSignature: '',
    );
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    analytics = RecordingAdapter();
    AnalyticsManager.configure(analytics);
    await AnalyticsManager.init();
    exposures = [];
    CancelFlowOfferExperiment.debugRecordExposure = (key, variant) {
      exposures.add((key, variant));
      return true;
    };
  });
  tearDown(() {
    CancelFlowOfferExperiment.debugRecordExposure = null;
    AnalyticsManager.resetForTesting();
  });

  Future<List<Map<String, Object>>> events(WidgetTester tester, String name) async {
    await tester.runAsync(() => AnalyticsManager.flushPending(force: true));
    const context = {'app_platform', 'app_version', 'app_build'};
    return [
      for (final e in analytics.events)
        if (e.$1 == name) {...e.$2}..removeWhere((k, _) => context.contains(k)),
    ];
  }

  /// Opens the flow, picks [reasonLabel], skips feedback and lands on the last step with the server's [answer].
  Future<(AppLocalizations, _Usage, Future<bool?>, List<String?>)> toLastStep(
    WidgetTester tester,
    Subscription sub,
    wire.GeneratedCancelFlowOfferResponse? answer, {
    String Function(AppLocalizations l10n)? reasonLabel,
    bool acceptOk = true,
    LoadPaidOffer? loadPaid,
    AcceptPaidOffer? acceptPaid,
    wire.GeneratedRetentionOfferResponse? retention,
    VoidCallback? onReasonStep,
  }) async {
    tester.view.physicalSize = const Size(402, 874);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final usage = _Usage()..debugSetSubscription(_response(sub));
    final asked = <String?>[];
    late BuildContext home;
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
      value: usage,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        theme: buildOmiTheme(brightness: Brightness.light),
        home: Builder(builder: (context) {
          home = context;
          return const Scaffold(body: Text('home'));
        }),
      ),
    ));
    final result = Navigator.of(home).push<bool>(MaterialPageRoute(
      builder: (_) => CancelSubscriptionFlow(
        loadPaidOffer: loadPaid ?? () async => null,
        acceptPaidOffer: acceptPaid ?? (_) async => fail('unexpected claim'),
        loadOffer: () async => retention,
        loadTestOffer: (reason) async {
          asked.add(reason);
          return answer;
        },
        acceptTestOffer: (reason) async {
          asked.add('accept:$reason');
          return acceptOk;
        },
      ),
    ));
    await tester.pumpAndSettle();
    onReasonStep?.call();
    final l10n = AppLocalizations.of(tester.element(find.byType(CancelSubscriptionFlow)));
    await tester.tap(find.text((reasonLabel ?? (l) => l.cancelReasonTooExpensive)(l10n)));
    await tester.pumpAndSettle();
    await tester.tap(_button(l10n.continueButton));
    await tester.pumpAndSettle();
    await tester.tap(_button(l10n.skipForNow));
    await tester.pumpAndSettle();
    expect(find.text(l10n.justAMoment), findsOneWidget);
    return (l10n, usage, result, asked);
  }

  String date(WidgetTester tester, int seconds) => OmiDateFormat.of(tester.element(find.byType(Navigator)))
      .date(DateTime.fromMillisecondsSinceEpoch(seconds * 1000));

  group('paid cancellation', () {
    const claim = ValueKey('cancel_paid_offer_accept');
    const decline = ValueKey('cancel_paid_offer_cancel');

    test('rejects nonzero charges today, invalid terms, currency and stale quotes', () {
      for (final patch in <String, dynamic>{
        'quote_id': '',
        'arm': 'unknown',
        'experiment': 'another-experiment',
        'plan': 'week',
        'amount': 101,
        'regular': 99,
        'today': 1,
        'currency': 'eur',
        'due': 123,
        'renews': 456,
      }.entries) {
        expect(PaidCancelOffer.fromWire(paidQuote(changes: {patch.key: patch.value})), isNull);
      }
      expect(PaidCancelOffer.fromWire(paidQuote(yearly: true, changes: {'amount': 13500})), isNull);
      final annual = paidQuote(yearly: true, changes: {'renews': paidQuote().renews});
      expect(PaidCancelOffer.fromWire(annual), isNull);
      final roundedUp = paidQuote(yearly: true, changes: {'amount': 13496});
      expect(PaidCancelOffer.fromWire(roundedUp)?.price, r'$134.96');
    });

    test('only active, renewing Stripe Pro can request the decision', () {
      expect(PaidCancelOffer.eligible(null), isFalse);
      expect(PaidCancelOffer.eligible(_trial()), isFalse);
      for (final patch in <Map<String, Object?>>[
        {'provider': 'play'},
        {'provider': 'apple'},
        {'prepaid': true},
        {'cancel_at_period_end': true},
        {'stripe_subscription_id': 'pi_grant'},
        {'stripe_subscription_id': null},
        {'plan': 'plus'},
        {'status': 'inactive'},
        {'current_period_end': 123},
      ]) {
        final sub = Subscription.fromJson({...paidSubscription().toJson(), ...patch});
        expect(PaidCancelOffer.eligible(sub), isFalse, reason: patch.toString());
      }
    });

    for (final variant in ['control', 'off', 'malformed', 'stale', 'error']) {
      testWidgets('$variant leaves the current offer and cancellation in place', (tester) async {
        final sub = paidSubscription();
        final (l10n, usage, result, _) =
            await toLastStep(tester, sub, _yearlyOffer('first_year_199', 'paid_yearly', sub.currentPeriodEnd!),
                loadPaid: () async => switch (variant) {
                      'control' => paidControl,
                      'malformed' => paidQuote(changes: {'regular': null}),
                      'stale' => paidQuote(changes: {'due': sub.currentPeriodEnd! - 1}),
                      'error' => throw StateError('offline'),
                      _ => null,
                    });
        expect(_terms, findsOneWidget);
        expect(exposures, [
          if (variant == 'control') ('cancel-paid-renewal', 'control'),
          ('cancel-flow-offer', 'offer'),
        ]);
        await tester.tap(_button(l10n.cancelSubscription));
        await tester.pumpAndSettle();
        expect(await result, isTrue);
        expect(usage.cancels, 1);
      });
    }

    testWidgets('a delayed treatment never flashes or counts the older offers', (tester) async {
      final sub = paidSubscription();
      final gate = Completer<wire.GeneratedPaidRenewalOfferResponse>();
      var calls = 0;
      final (l10n, usage, result, _) = await toLastStep(
          tester, sub, _yearlyOffer('first_year_199', 'paid_yearly', sub.currentPeriodEnd!),
          onReasonStep: () {
            expect(calls, 1);
            expect(exposures, isEmpty);
          },
          retention: const wire.GeneratedRetentionOfferResponse(
              eligible: true, percentOff: 50, durationMonths: 3, discountedAmount: 1499, currency: 'usd'),
          loadPaid: () {
            calls++;
            return gate.future;
          });
      expect(_terms, findsNothing);
      expect(find.byKey(const ValueKey('cancel_stay_offer')), findsNothing);
      expect(exposures, isEmpty);
      gate.complete(paidQuote());
      await tester.pumpAndSettle();
      final pos = tester.getCenter(_button(l10n.cancelSubscription));
      await tester.tapAt(pos);
      await tester.tapAt(pos);
      await tester.pumpAndSettle();
      expect(usage.cancels, 0);
      expect(calls, 1);
      expect(exposures, [('cancel-paid-renewal', 'offer')]);
      expect(await events(tester, 'Retention Offer Shown'), isEmpty);
      await tester.tap(find.byKey(decline));
      await tester.pumpAndSettle();
      expect(await result, isTrue);
      expect(usage.cancels, 1);
    });

    testWidgets('timeout restores the regular offer and ignores a late reply', (tester) async {
      final gate = Completer<wire.GeneratedPaidRenewalOfferResponse>();
      final sub = paidSubscription();
      await toLastStep(tester, sub, _yearlyOffer('first_year_199', 'paid_yearly', sub.currentPeriodEnd!),
          loadPaid: () => gate.future);
      await tester.pump(PaidOfferLookup.timeout);
      await tester.pumpAndSettle();
      expect(_terms, findsOneWidget);
      gate.complete(paidQuote());
      await tester.pump();
      expect(exposures, [('cancel-flow-offer', 'offer')]);
      expect(_terms, findsOneWidget);
    });

    testWidgets('a slow decision cannot delay direct cancellation', (tester) async {
      final gate = Completer<wire.GeneratedPaidRenewalOfferResponse>();
      final (l10n, usage, result, _) = await toLastStep(tester, paidSubscription(), null, loadPaid: () => gate.future);
      await tester.tap(_button(l10n.cancelSubscription));
      await tester.pump();
      expect(usage.cancels, 1);
      await tester.pumpAndSettle();
      expect(await result, isTrue);
      gate.complete(paidQuote());
      await tester.pump();
      expect(usage.cancels, 1);
      expect(exposures, isEmpty);
      expect(find.byKey(claim), findsNothing);
    });

    testWidgets('a fast rejection suppresses only the repeated claim, never direct cancellation', (tester) async {
      var claims = 0;
      final (l10n, usage, result, _) = await toLastStep(tester, paidSubscription(), null,
          loadPaid: () async => paidQuote(),
          acceptPaid: (_) async {
            claims++;
            return false;
          });
      await tester.tap(_button(l10n.cancelSubscription));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(claim));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 90));
      expect(find.byKey(const ValueKey('cancel_paid_offer_error')), findsOneWidget);
      await tester.tap(find.byKey(claim));
      await tester.pump();
      expect(claims, 1);
      await tester.tap(find.byKey(decline));
      await tester.pumpAndSettle();
      expect(await result, isTrue);
      expect(usage.cancels, 1);
    });

    for (final yearly in [false, true]) {
      testWidgets('uses the verified price and both dates, accepts just once (yearly=$yearly)', (tester) async {
        final quote = paidQuote(yearly: yearly);
        final actions = <String>[];
        final gate = Completer<bool>();
        final (l10n, usage, result, asked) = await toLastStep(tester, paidSubscription(), null,
            loadPaid: () async => quote,
            acceptPaid: (id) {
              actions.add(id);
              return gate.future;
            });
        expect(asked, ['too_expensive']);
        expect(exposures, [('cancel-paid-renewal', 'offer')]);
        expect(await events(tester, 'Subscription Cancel Offer Shown'), isEmpty);
        final next = tester.getCenter(_button(l10n.cancelSubscription));
        await tester.tapAt(next);
        await tester.tapAt(next);
        await tester.pumpAndSettle();
        expect(usage.cancels, 0);
        final text = tester.widget<Text>(find.byKey(const ValueKey('cancel_paid_offer_price'))).data!;
        expect(text, contains(yearly ? r'$134.95' : r'$1 on'));
        expect(text, contains(yearly ? r'$269.91/year' : r'$29.99/month'));
        expect(text, contains(date(tester, quote.due!)));
        expect(text, contains(date(tester, quote.renews!)));
        final card = tester.widget<CancelOfferCard>(find.byType(CancelOfferCard));
        expect(card.previous, yearly ? null : r'$29.99');
        expect(card.headline, yearly ? '6 months\nfree' : r'$1');
        expect(card.unit, yearly ? 'on your next year' : 'for a full month of Omi Pro');
        final kind = yearly ? 'paid_year_half' : 'paid_month_1';
        expect((await events(tester, 'Subscription Cancel Offer Shown')).single,
            {'arm': 'offer', 'offer': kind, 'reason': 'too_expensive'});
        await tester.tap(find.byKey(claim));
        await tester.tap(find.byKey(claim));
        await tester.tap(find.byKey(decline));
        await tester.pump();
        expect(actions, ['sandbox_quote']);
        expect(usage.cancels, 0);
        gate.complete(true);
        await tester.pumpAndSettle();
        expect(usage.refreshes, 1);
        expect(
            (await events(tester, 'Subscription Cancel Offer Accepted')).single, {'offer': kind, 'outcome': 'applied'});
        expect(await result, isFalse);
        expect(find.text('home'), findsOneWidget);
      });

      testWidgets('small screen keeps the terms and both actions, including a failed cancellation (yearly=$yearly)',
          (tester) async {
        final (l10n, usage, result, _) =
            await toLastStep(tester, paidSubscription(), null, loadPaid: () async => paidQuote(yearly: yearly));
        await tester.tap(_button(l10n.cancelSubscription));
        await tester.pumpAndSettle();
        tester.view.physicalSize = const Size(320, 568);
        tester.platformDispatcher.textScaleFactorTestValue = 2;
        addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
        await tester.pumpAndSettle();
        expect(find.byKey(const ValueKey('cancel_paid_offer_price')).hitTestable(), findsOneWidget);
        expect(find.byKey(claim).hitTestable(), findsOneWidget);
        usage.pendingCancel = Completer<bool>();
        final position = tester.getCenter(find.byKey(decline));
        await tester.tapAt(position);
        await tester.tapAt(position);
        await tester.tap(find.byKey(claim));
        await tester.pump();
        expect(usage.cancels, 1);
        usage.pendingCancel!.complete(false);
        await tester.pumpAndSettle();
        expect(find.text(l10n.failedToCancelSubscription), findsOneWidget);
        expect(find.byKey(decline).hitTestable(), findsOneWidget);
        await tester.pump(const Duration(milliseconds: 350));
        usage.pendingCancel = null;
        await tester.tap(find.byKey(decline));
        await tester.pumpAndSettle();
        expect(await result, isTrue);
        expect(usage.cancels, 2);
      });

      testWidgets('back is safe and cancellation remains direct after a failed claim (yearly=$yearly)', (tester) async {
        final (l10n, usage, result, _) = await toLastStep(tester, paidSubscription(), null,
            loadPaid: () async => paidQuote(yearly: yearly),
            acceptPaid: (id) async {
              if (yearly) throw StateError('Changed invoice');
              return false;
            });

        await tester.tap(_button(l10n.cancelSubscription));
        await tester.pumpAndSettle();
        await tester.binding.handlePopRoute();
        await tester.pumpAndSettle();
        expect(usage.cancels, 0);
        expect(find.text(l10n.justAMoment), findsOneWidget);
        await tester.tap(_button(l10n.cancelSubscription));
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(claim));
        await tester.pumpAndSettle();
        expect(find.byKey(const ValueKey('cancel_paid_offer_error')), findsOneWidget);
        final cancel = tester.getCenter(find.byKey(decline));
        await tester.tapAt(cancel);
        await tester.tapAt(cancel);
        await tester.pumpAndSettle();
        expect(usage.cancels, 1);
        expect(await result, isTrue);
      });
    }
  });

  testWidgets('trial, too expensive: the yearly plan per month, the yearly charge, date and renewal under it',
      (tester) async {
    final sub = _trial();
    final answer = _yearlyOffer('yearly_first_year_199', 'monthly_trial', sub.trialEnd!);
    final (l10n, usage, result, asked) = await toLastStep(tester, sub, answer);

    expect(asked, ['too_expensive']);
    expect(_terms, findsOneWidget);
    expect(find.text(l10n.cancelOfferPerMonthFirstYear(r'US$16.58')), findsOneWidget);
    expect(find.text(l10n.cancelOfferSwitchToYearly(r'US$199.00', date(tester, sub.trialEnd!), r'US$269.91')),
        findsOneWidget);
    expect(_button(l10n.cancelOfferStayPerMonth(r'US$16.58')), findsOneWidget);
    expect(_button(l10n.keepMyTrial), findsNothing);
    expect(_button(l10n.cancelSubscription), findsOneWidget);
    expect(exposures, [('cancel-flow-offer', 'offer')]);
    expect((await events(tester, 'Subscription Cancel Offer Shown')).single,
        {'arm': 'offer', 'offer': 'yearly_first_year_199', 'reason': 'too_expensive'});

    await tester.tap(_accept);
    await tester.pumpAndSettle();
    // App Review 3.1.2: the confirming screen leads with the amount billed; per month is the secondary line.
    expect(asked, ['too_expensive']);
    expect(find.text(l10n.cancelOfferConfirmTitle(r'US$199.00', date(tester, sub.trialEnd!))), findsOneWidget);
    expect(find.text(l10n.cancelOfferConfirmSwitchBody(r'US$16.58', r'US$269.91')), findsOneWidget);
    await tester.tap(find.text(l10n.yearlySwitchTitle));
    await tester.pumpAndSettle();
    expect(asked.last, 'accept:too_expensive');
    expect(await result, isFalse);
    expect(usage.cancels, 0);
    expect(usage.refreshes, 1);
    expect((await events(tester, 'Subscription Cancel Offer Accepted')).single,
        {'offer': 'yearly_first_year_199', 'outcome': 'applied'});
    expect(usage.catalogLoads, 1);
  });

  testWidgets('paid yearly, too expensive: the next year per month, billed on the renewal date', (tester) async {
    final sub = _yearly();
    final answer = _yearlyOffer('first_year_199', 'paid_yearly', sub.currentPeriodEnd!);
    final (l10n, _, _, _) = await toLastStep(tester, sub, answer);

    expect(find.text(l10n.cancelOfferPerMonthNextYear(r'US$16.58')), findsOneWidget);
    expect(find.text(l10n.cancelOfferBilledYearly(r'US$199.00', date(tester, sub.currentPeriodEnd!), r'US$269.91')),
        findsOneWidget);
    expect(find.textContaining('Nothing is charged today'), findsOneWidget);
    // The billed line is normal readable text, not grey fine print.
    final billed = tester.widget<Text>(
        find.text(l10n.cancelOfferBilledYearly(r'US$199.00', date(tester, sub.currentPeriodEnd!), r'US$269.91')));
    expect(billed.style?.color, OmiColors.textPrimary);
  });

  testWidgets('backing out of the confirm applies nothing and keeps the step', (tester) async {
    final sub = _yearly();
    final answer = _yearlyOffer('first_year_199', 'paid_yearly', sub.currentPeriodEnd!);
    final (l10n, usage, _, asked) = await toLastStep(tester, sub, answer);

    await tester.tap(_accept);
    await tester.pumpAndSettle();
    expect(find.text(l10n.cancelOfferConfirmTitle(r'US$199.00', date(tester, sub.currentPeriodEnd!))), findsOneWidget);
    expect(find.text(l10n.cancelOfferConfirmBody(r'US$16.58', r'US$269.91')), findsOneWidget);
    await tester.tap(find.descendant(of: find.byType(OmiAlertDialog), matching: find.text(l10n.cancel)));
    await tester.pumpAndSettle();
    expect(asked, ['too_expensive']);
    expect(find.text(l10n.justAMoment), findsOneWidget);
    expect(usage.refreshes, 0);
    expect(await events(tester, 'Subscription Cancel Offer Accepted'), isEmpty);
  });

  testWidgets('trial, another reason: 14 more free days', (tester) async {
    final sub = _trial();
    final newEnd = sub.trialEnd! + 14 * 86400;
    final answer = wire.GeneratedCancelFlowOfferResponse(
      experiment: 'cancel-flow-offer',
      arm: 'offer',
      offer: 'trial_extension',
      group: 'monthly_trial',
      extensionDays: 14,
      trialEnd: newEnd,
      currency: 'usd',
    );
    final (l10n, _, result, asked) = await toLastStep(tester, sub, answer, reasonLabel: (l) => l.cancelReasonNotUsing);

    expect(asked, ['not_using_enough']);
    expect(find.text(l10n.cancelOfferMoreDaysBody(14, date(tester, newEnd))), findsOneWidget);
    await tester.tap(_button(l10n.cancelOfferMoreDaysAccept(14)));
    await tester.pumpAndSettle();
    expect(await result, isFalse);
    expect((await events(tester, 'Subscription Cancel Offer Shown')).single,
        {'arm': 'offer', 'offer': 'trial_extension', 'reason': 'not_using_enough'});
  });

  testWidgets('control: today\'s screen, with the exposure', (tester) async {
    const answer = wire.GeneratedCancelFlowOfferResponse(experiment: 'cancel-flow-offer', arm: 'control');
    final (l10n, _, _, _) = await toLastStep(tester, _trial(), answer);

    expect(_terms, findsNothing);
    expect(_button(l10n.keepMyTrial), findsOneWidget);
    expect(exposures, [('cancel-flow-offer', 'control')]);
    expect((await events(tester, 'Subscription Cancel Offer Shown')).single,
        {'arm': 'control', 'offer': 'none', 'reason': 'too_expensive'});
  });

  testWidgets('not in the test, or an offer missing its terms: today\'s screen and nothing recorded', (tester) async {
    for (final answer in [
      null,
      const wire.GeneratedCancelFlowOfferResponse(experiment: 'cancel-flow-offer'),
      const wire.GeneratedCancelFlowOfferResponse(
          experiment: 'cancel-flow-offer', arm: 'offer', offer: 'first_year_199'),
    ]) {
      final (l10n, _, _, _) = await toLastStep(tester, _trial(), answer);
      expect(_terms, findsNothing);
      expect(_button(l10n.keepMyTrial), findsOneWidget);
    }
    expect(exposures, isEmpty);
    expect(await events(tester, 'Subscription Cancel Offer Shown'), isEmpty);
  });

  testWidgets('a failed accept keeps the step open and can still cancel', (tester) async {
    final sub = _yearly();
    final answer = _yearlyOffer('first_year_199', 'paid_yearly', sub.currentPeriodEnd!);
    final (l10n, usage, result, _) = await toLastStep(tester, sub, answer, acceptOk: false);

    await tester.tap(_accept);
    await tester.pumpAndSettle();
    await tester.tap(find.text(l10n.cancelOfferConfirmKeep));
    await tester.pumpAndSettle();
    expect(find.text(l10n.justAMoment), findsOneWidget);
    // The failure is a line above the buttons, so Cancel Subscription is reachable at once.
    expect(find.byKey(const ValueKey('cancel_step_error')), findsOneWidget);
    expect(find.text(l10n.anErrorOccurredTryAgain), findsOneWidget);
    expect(find.byType(SnackBar), findsNothing);
    expect((await events(tester, 'Subscription Cancel Offer Accepted')).single,
        {'offer': 'first_year_199', 'outcome': 'failed'});
    await tester.tap(_button(l10n.cancelSubscription));
    await tester.pumpAndSettle();
    expect(await result, isTrue);
    expect(usage.cancels, 1);
  });

  wire.GeneratedCancelFlowOfferResponse longer(String offer, String group, int amount, int end) =>
      wire.GeneratedCancelFlowOfferResponse(
        experiment: 'cancel-trial-extension',
        arm: 'extend_offer',
        offer: offer,
        group: group,
        trialEnd: end,
        renewalAmount: amount,
        chargeDate: end,
        currency: 'usd',
      );
  final price = find.byKey(const ValueKey('cancel_trial_offer_price'));
  final take = find.byKey(const ValueKey('cancel_trial_offer_accept'));
  final leave = find.byKey(const ValueKey('cancel_trial_offer_cancel'));

  for (final (offer, group, amount) in [
    ('trial_to_30', 'yearly_trial', 26991),
    ('trial_to_45', 'monthly_trial', 2999),
  ]) {
    testWidgets('longer trial, $offer: its own step after Cancel Subscription, with the full price and date',
        (tester) async {
      final sub = _trial();
      final end = sub.trialEnd! + 23 * 86400;
      final (l10n, usage, result, asked) = await toLastStep(tester, sub, longer(offer, group, amount, end));
      // The last step is today's until Cancel Subscription is tapped.
      expect(_terms, findsNothing);
      expect(_button(l10n.keepMyTrial), findsOneWidget);
      expect(exposures, [('cancel-trial-extension', 'offer')]);

      await tester.tap(_button(l10n.cancelSubscription));
      await tester.pumpAndSettle();
      expect(usage.cancels, 0);
      final terms = offer == 'trial_to_30'
          ? l10n.cancelTrialTermsYear(date(tester, end), r'$269.91')
          : l10n.cancelTrialTermsMonth(date(tester, end), r'$29.99');
      expect(find.descendant(of: price, matching: find.text(terms)), findsOneWidget);
      expect(tester.getBottomLeft(price).dy, lessThan(tester.getTopLeft(take).dy));
      expect(leave, findsOneWidget);

      await tester.tap(take);
      await tester.pumpAndSettle();
      expect(asked.last, 'accept:too_expensive');
      expect(await result, isFalse);
      expect((usage.cancels, usage.refreshes), (0, 1));
      expect(find.text(l10n.cancelOfferMoreDaysApplied(date(tester, end))), findsOneWidget);
      expect(
          (await events(tester, 'Subscription Cancel Offer Accepted')).single, {'offer': offer, 'outcome': 'applied'});
    });
  }

  testWidgets('longer trial: back returns to the last step, and cancelling from the offer cancels', (tester) async {
    final sub = _trial();
    final answer = longer('trial_to_30', 'yearly_trial', 26991, sub.trialEnd! + 23 * 86400);
    final (l10n, usage, result, asked) = await toLastStep(tester, sub, answer, acceptOk: false);
    await tester.tap(_button(l10n.cancelSubscription));
    await tester.pumpAndSettle();
    await tester.tap(find.byType(OmiBackButton).last);
    await tester.pumpAndSettle();
    expect(find.text(l10n.justAMoment), findsOneWidget);
    await tester.tap(_button(l10n.cancelSubscription));
    await tester.pumpAndSettle();

    await tester.tap(take);
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('cancel_trial_offer_error')), findsOneWidget);
    await tester.tap(leave);
    await tester.pumpAndSettle();
    expect(await result, isTrue);
    expect((usage.cancels, asked.where((a) => a!.startsWith('accept')).length), (1, 1));
  });

  testWidgets('longer trial: control cancels at once', (tester) async {
    final (l10n, usage, result, _) = await toLastStep(tester, _trial(),
        const wire.GeneratedCancelFlowOfferResponse(experiment: 'cancel-trial-extension', arm: 'extend_control'));
    expect(exposures, [('cancel-trial-extension', 'control')]);
    await tester.tap(_button(l10n.cancelSubscription));
    await tester.pumpAndSettle();
    expect(await result, isTrue);
    expect(usage.cancels, 1);
  });

  testWidgets('longer trial: missing terms record nothing', (tester) async {
    await toLastStep(
        tester,
        _trial(),
        const wire.GeneratedCancelFlowOfferResponse(
            experiment: 'cancel-trial-extension', arm: 'extend_offer', offer: 'trial_to_30', group: 'yearly_trial'));
    expect(exposures, isEmpty);
  });
}
