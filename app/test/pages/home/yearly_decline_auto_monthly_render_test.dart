// The `yearly-decline-step-down` test's three app states in the real Home shell (header, device
// pill, prompt slot, Today, Ask Omi bar). With `--dart-define=OMI_RENDER_OUTPUT=<dir>` it writes
// the PR evidence PNGs.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/home/widgets/payment_issue_row.dart';
import 'package:omi/providers/usage_provider.dart';

import '../../helpers/render_shells.dart';

const _offer = MonthlySwitchOffer(
  priceId: 'price_1TuIa81F8wnoWYvw0iX0j5M8',
  amount: 2999,
  currency: 'usd',
  yearlyAmount: 26991,
);

// Noon UTC on Dec 14 and Dec 13, 2026: the same local day wherever the test runs.
const _moveAt = 1797249600;
const _movedAt = 1797163200;

PaymentIssue _trialDecline(PaymentIssueAutoMonthly test) => PaymentIssue(
      status: 'past_due',
      plan: PlanType.unlimitedV2,
      kind: 'trial_charge_declined',
      monthlySwitch: _offer,
      autoMonthly: test,
    );

UserSubscriptionResponse _response({PaymentIssue? issue, MonthlyMove? move}) => UserSubscriptionResponse(
      subscription: Subscription(
        plan: issue == null ? PlanType.unlimitedV2 : PlanType.basic,
        status: SubscriptionStatus.active,
      ),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      wordsTranscribedLimit: 0,
      insightsGainedUsed: 0,
      insightsGainedLimit: 0,
      showSubscriptionUi: true,
      paymentIssue: issue,
      monthlyMove: move,
    );

Future<void> _pumpHome(WidgetTester tester, UserSubscriptionResponse response) async {
  final usage = UsageProvider(subscriptionRequest: () async => response);
  addTearDown(usage.dispose);
  await usage.fetchSubscription();
  await pumpHomeShell(
    tester,
    brightness: Brightness.light,
    providers: [ChangeNotifierProvider<UsageProvider>.value(value: usage)],
  );
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(loadFonts);
  late void Function(String, String) realExposure;
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'render-uid';
    realExposure = paymentIssueRecordExposure;
    paymentIssueRecordExposure = (_, __) {};
  });
  tearDown(() => paymentIssueRecordExposure = realExposure);

  testWidgets('auto_monthly: Home says when the plan moves to monthly and the two ways out', (tester) async {
    await _pumpHome(
      tester,
      _response(
        issue: _trialDecline(const PaymentIssueAutoMonthly(
          arm: 'auto_monthly',
          moveNotBefore: _moveAt,
          monthlyAmount: 2999,
          yearlyAmount: 26991,
          currency: 'usd',
        )),
      ),
    );
    expect(find.textContaining('On or after ${shortLocalDate(_moveAt, 'en')} we will move you'), findsOneWidget);
    await captureRenderFrame(tester, '001-mobile-ios-home-row-notice');
  });

  testWidgets('auto_monthly: a declined first charge after a trial offers Switch to Monthly', (tester) async {
    await _pumpHome(tester, _response(issue: _trialDecline(const PaymentIssueAutoMonthly(arm: 'auto_monthly'))));
    expect(find.text('Update it, or get Omi Pro back for US\$29.99 a month'), findsOneWidget);
    await captureRenderFrame(tester, '002-mobile-ios-home-row-trial-decline-monthly-offer');

    await tester.tap(find.byKey(const ValueKey('payment_issue_row')));
    await settleRenderFrames(tester);
    expect(find.byKey(const ValueKey('payment_issue_monthly')), findsOneWidget);
    await captureRenderFrame(tester, '003-mobile-ios-trial-decline-update-or-monthly');

    await tester.tap(find.byKey(const ValueKey('payment_issue_monthly')));
    await settleRenderFrames(tester);
    expect(find.byKey(const Key('monthly_switch_due_today')), findsOneWidget);
    await captureRenderFrame(tester, '004-mobile-ios-monthly-sheet-trial-decline');
  });

  testWidgets('control: a declined first charge after a trial is today\'s row', (tester) async {
    await _pumpHome(tester, _response(issue: _trialDecline(const PaymentIssueAutoMonthly(arm: 'control'))));
    expect(find.text('Your Omi plan did not start. Update your card to turn it on.'), findsOneWidget);
    await captureRenderFrame(tester, '005-mobile-ios-home-row-control');
  });

  testWidgets('after the automatic move Home confirms it once', (tester) async {
    await _pumpHome(
      tester,
      _response(move: const MonthlyMove(amount: 2999, currency: 'usd', movedAt: _movedAt)),
    );
    expect(find.text('You are now on the monthly plan'), findsOneWidget);
    await captureRenderFrame(tester, '006-mobile-ios-home-row-confirmation');
  });
}
