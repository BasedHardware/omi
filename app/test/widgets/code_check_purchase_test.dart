// A purchase while a sent code has no answer is checked first: the code may be about to bring that same plan. A
// reader who sent none buys exactly as before.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/payment.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/settings/widgets/plans/prepaid_code_sheet.dart';
import 'package:omi/pages/settings/widgets/plans_sheet.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../support/recording_analytics.dart';

const _code = 'OMI-TEST-CODE';
const _lost = ApiFailure<PrepaidCodeRedemption>(ApiProblem(ApiProblemKind.transport));
const _invalid =
    ApiFailure<PrepaidCodeRedemption>(ApiProblem(ApiProblemKind.rejected, statusCode: 400, detail: 'invalid_code'));

UserSubscriptionResponse _plan({bool pro = false}) => UserSubscriptionResponse(
      trialEligible: !pro,
      subscription: Subscription(plan: pro ? PlanType.unlimited : PlanType.basic, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
      showSubscriptionUi: true,
    );

/// Every request a purchase can make, in order. The checkout itself is answered with a refusal, which ends it.
class _Usage extends UsageProvider {
  _Usage(this.requests, this.plan);
  final List<String> requests;

  /// Null: the plan cannot be read.
  final UserSubscriptionResponse? Function() plan;
  bool play = false;

  @override
  bool get playBilledPurchaser => play;

  @override
  Future<void> fetchSubscription({bool fresh = false}) async {
    requests.add('plan');
    final now = plan();
    if (now != null) debugSetSubscription(now);
  }

  @override
  Future<void> loadAvailablePlans() async => requests.add('catalog');

  @override
  Future<Map<String, dynamic>?> createUserCheckoutSession({
    required String priceId,
    String? promotionCode,
    int? trialDays,
    String? currency,
    bool superwallPaywall = false,
  }) async {
    requests.add('checkout $priceId');
    return {'error': true, 'status_code': 503, 'detail': 'closed'};
  }
}

void main() {
  late List<String> requests;
  late RecordingAnalytics analytics;
  late _Usage usage;
  UserSubscriptionResponse? plan;
  ApiResult<PrepaidCodeRedemption> answer = _lost;

  _Usage launch() => _Usage(requests, () => plan)
    ..debugSetSubscription(_plan())
    ..debugSetAvailablePlans(const {
      'plans': [
        {
          'id': 'price_year',
          'plan_id': 'unlimited_v2',
          'title': 'Omi Pro',
          'interval': 'year',
          'unit_amount': 26991,
          'price_string': r'$269.91/yr',
        },
      ]
    });

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    AnalyticsManager.resetForTesting();
    analytics = RecordingAnalytics();
    AnalyticsManager.configure(analytics.adapter);
    await AnalyticsManager.init();
    requests = [];
    plan = _plan();
    answer = _lost;
    prepaidCodeRedeemer = (code) async {
      requests.add('code');
      return answer;
    };
    usage = launch();
  });

  tearDown(() {
    AnalyticsManager.resetForTesting();
    prepaidCodeRedeemer = redeemOrClaimCode;
  });

  final page = find.byKey(const ValueKey('code_check'));
  final retry = find.byKey(const ValueKey('code_check_retry'));
  final leave = find.byKey(const ValueKey('code_check_leave'));

  Future<void> settle(WidgetTester tester) async {
    for (var i = 0; i < 6; i++) {
      await tester.pump(const Duration(milliseconds: 200));
    }
  }

  Future<void> pump(WidgetTester tester, Widget home) => tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
        value: usage,
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: home,
        ),
      ));

  PaywallCheckoutOutcome? outcome;

  /// Taps a Buy button wired to the shared checkout; [requests] then holds what followed the tap.
  Future<void> buy(WidgetTester tester) async {
    outcome = null;
    await pump(
      tester,
      Scaffold(
        body: Builder(
          builder: (context) => TextButton(
            onPressed: () async => outcome = await PaywallCheckout.start(
              context,
              priceId: 'price_year',
              plan: 'unlimited_v2',
              interval: 'year',
              source: 'settings',
            ),
            child: const Text('buy'),
          ),
        ),
      ),
    );
    requests.clear();
    analytics.names.clear();
    await tester.tap(find.text('buy'));
    await tester.pump();
  }

  Future<void> finish(WidgetTester tester) async {
    await settle(tester);
    await tester.pump(const Duration(seconds: 10)); // the message on screen
  }

  /// Taps Buy in the plans sheet.
  Future<void> buyInSheet(WidgetTester tester) async {
    await pump(tester, Scaffold(body: _Sheet()));
    await settle(tester);
    final button = find.byKey(const ValueKey('plans_sheet_upgrade_button'));
    await tester.ensureVisible(button);
    await tester.pump();
    requests.clear();
    analytics.names.clear();
    await tester.tap(button);
    await tester.pump();
  }

  group('without a sent code nothing changes', () {
    testWidgets('the shared checkout: the same single request and event, at once', (tester) async {
      await buy(tester);
      expect(requests, ['checkout price_year']);
      expect(analytics.names, ['Upgrade Plan Selected']);
      expect(page, findsNothing);
      await finish(tester);
      expect(outcome, PaywallCheckoutOutcome.failed);
      expect(requests, ['checkout price_year']);
      expect(analytics.names, ['Upgrade Plan Selected']);
    });

    testWidgets('the plans sheet: the same requests and events, at once', (tester) async {
      await buyInSheet(tester);
      expect(requests, ['checkout price_year', 'catalog']);
      expect(analytics.names, ['Upgrade Plan Selected']);
      expect(page, findsNothing);
      await finish(tester);
      expect(requests, ['checkout price_year', 'catalog']);
      expect(analytics.names, ['Upgrade Plan Selected']);
    });

    testWidgets('nor after a code the server refused', (tester) async {
      answer = _invalid;
      await sendPrepaidCode(usage, _code);
      await buy(tester);
      expect(requests, ['checkout price_year']);
      await finish(tester);
    });

    testWidgets('nor after the app started again', (tester) async {
      await sendPrepaidCode(usage, _code);
      expect(usage.codePending, isTrue);
      usage = launch();
      await buy(tester);
      expect(requests, ['checkout price_year']);
      await finish(tester);
    });
  });

  group('while a sent code has no answer', () {
    setUp(() => sendPrepaidCode(usage, _code));

    testWidgets('offline: "Checking…", then a retry and a way out, and no purchase', (tester) async {
      plan = null;
      await buy(tester);
      await settle(tester);
      expect(page, findsOneWidget);
      expect(retry, findsOneWidget);
      expect(leave, findsOneWidget);
      await tester.tap(retry);
      await settle(tester);
      expect(retry, findsOneWidget);
      await tester.tap(leave);
      await settle(tester);
      expect(outcome, PaywallCheckoutOutcome.cancelled);
      expect(requests, ['plan', 'code', 'plan', 'code']);
      expect(analytics.names, isEmpty);
    });

    for (final sheet in [false, true]) {
      testWidgets('the check has no price and nothing to pay with (${sheet ? 'plans sheet' : 'shared checkout'})',
          (tester) async {
        final held = Completer<ApiResult<PrepaidCodeRedemption>>();
        prepaidCodeRedeemer = (_) => held.future;
        await (sheet ? buyInSheet(tester) : buy(tester));
        await settle(tester);

        /// Everything the reader can see and tap, while it asks and when it has no answer.
        void expectNothingToBuy(List<Key> buttons) {
          expect(page, findsOneWidget);
          for (final text in tester.widgetList<RichText>(find.byType(RichText))) {
            expect(text.text.toPlainText(), isNot(matches(r'[\d$€£¥]')));
          }
          expect(tester.widgetList<OmiButton>(find.byType(OmiButton)).map((button) => button.key), buttons);
          expect(requests, isNot(contains('checkout price_year')));
        }

        expectNothingToBuy(const [ValueKey('code_check_leave')]);
        held.complete(_lost);
        await settle(tester);
        expectNothingToBuy(const [ValueKey('code_check_retry'), ValueKey('code_check_leave')]);
        await tester.tap(leave);
        await finish(tester);
      });
    }

    testWidgets('a plan that turned Pro ends it without a purchase', (tester) async {
      plan = _plan(pro: true);
      await buy(tester);
      await settle(tester);
      expect(outcome, PaywallCheckoutOutcome.alreadyPaid);
      expect(requests, ['plan']);
      expect(analytics.names, isEmpty);
    });

    testWidgets('a refused code lets the purchase go on', (tester) async {
      answer = _invalid;
      await buy(tester);
      await finish(tester);
      expect(page, findsNothing);
      expect(requests, ['plan', 'code', 'checkout price_year']);
      expect(analytics.names, ['Upgrade Plan Selected']);
    });

    testWidgets('Google Play is not opened either', (tester) async {
      usage.play = true;
      await buy(tester);
      await settle(tester);
      expect(page, findsOneWidget);
      await tester.tap(leave);
      await settle(tester);
      expect(outcome, PaywallCheckoutOutcome.cancelled);
      expect(analytics.names, isEmpty);
    });

    testWidgets('the plans sheet waits too, and buys after a refusal', (tester) async {
      await buyInSheet(tester);
      await settle(tester);
      expect(page, findsOneWidget);
      expect(requests, isNot(contains('checkout price_year')));
      answer = _invalid;
      await tester.tap(retry);
      await finish(tester);
      expect(page, findsNothing);
      expect(requests.where((request) => request.startsWith('checkout')), ['checkout price_year']);
    });

    testWidgets('leaving the check in the plans sheet buys nothing', (tester) async {
      await buyInSheet(tester);
      await settle(tester);
      await tester.tap(leave);
      await finish(tester);
      expect(find.byType(PlansSheet), findsOneWidget);
      expect(requests, isNot(contains('checkout price_year')));
    });
  });
}

class _Sheet extends StatefulWidget {
  @override
  State<_Sheet> createState() => _SheetState();
}

class _SheetState extends State<_Sheet> with TickerProviderStateMixin {
  late final AnimationController _animation = AnimationController(vsync: this);

  @override
  void dispose() {
    _animation.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => PlansSheet(
        waveController: _animation,
        notesController: _animation,
        arrowController: _animation,
        arrowAnimation: _animation,
        analyticsSource: 'usage_page',
        readStorefrontGate: () async => false,
      );
}
