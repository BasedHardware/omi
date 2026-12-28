// After a code was sent and no answer came, nothing is offered until the plan is Pro, the server refuses the code or
// the app starts again: a purchase could land on top of the plan the code is about to bring.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/payment.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/new_owner_offer.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/code_check_page.dart';
import 'package:omi/pages/paywall/new_owner_offer_sheet.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/paywall_router.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/pages/paywall/trial_upsell_sheet.dart';
import 'package:omi/pages/paywall/value_moment_paywall.dart';
import 'package:omi/pages/settings/settings_destinations.dart';
import 'package:omi/pages/settings/settings_search_index.dart';
import 'package:omi/pages/settings/widgets/plans/prepaid_code_sheet.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/experiments/paywall_experiment.dart';

typedef _Answer = ApiResult<PrepaidCodeRedemption>;

const _code = 'OMI-TEST-CODE';
const _lost = ApiFailure<PrepaidCodeRedemption>(ApiProblem(ApiProblemKind.transport));
const _invalid =
    ApiFailure<PrepaidCodeRedemption>(ApiProblem(ApiProblemKind.rejected, statusCode: 400, detail: 'invalid_code'));
final _accepted = ApiSuccess(PrepaidCodeRedemption(plan: 'Omi Pro', endsAt: DateTime(2027, 12, 27), months: 12));

UserSubscriptionResponse _plan({bool pro = false, bool ended = false}) => UserSubscriptionResponse(
      trialEligible: !pro,
      subscription: Subscription(
        plan: pro ? PlanType.unlimited : PlanType.basic,
        status: ended ? SubscriptionStatus.inactive : SubscriptionStatus.active,
      ),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 18000,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
      showSubscriptionUi: true,
      prepaidCodeRedeem: true,
    );

const _catalog = {
  'plans': [
    {'id': 'price_year', 'plan_id': 'unlimited_v2', 'interval': 'year', 'unit_amount': 26991, 'currency': 'usd'},
    {'id': 'price_month', 'plan_id': 'unlimited_v2', 'interval': 'month', 'unit_amount': 2999, 'currency': 'usd'},
  ]
};

/// The server as the phone sees it.
class _Server {
  /// Null: the plan cannot be read.
  bool? pro = false;
  int planReads = 0;
  Completer<void>? planHeld;

  /// Codes received, and the answers to them; the last one repeats.
  final codes = <String>[];
  List<FutureOr<_Answer>> answers = [_lost];

  Future<UserSubscriptionResponse?> plan() async {
    planReads++;
    await planHeld?.future;
    final now = pro;
    return now == null ? null : _plan(pro: now);
  }

  Future<_Answer> redeem(String code) async {
    codes.add(code);
    return answers.length > 1 ? answers.removeAt(0) : answers.single;
  }
}

void main() {
  late _Server server;
  late UsageProvider usage;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    server = _Server();
    usage = UsageProvider(subscriptionRequest: server.plan)
      ..debugSetSubscription(_plan())
      ..debugSetAvailablePlans(_catalog);
    prepaidCodeRedeemer = server.redeem;
  });

  tearDown(() {
    prepaidCodeRedeemer = redeemOrClaimCode;
    PaywallRouter.superwallForTesting = null;
    PaywallRouter.superwallPageForTesting = null;
  });

  group('a code is pending', () {
    test('from the moment it is sent until the server refuses it', () async {
      final answer = Completer<_Answer>();
      server.answers = [answer.future];
      final sent = sendPrepaidCode(usage, _code);
      expect(usage.codePending, isTrue);
      answer.complete(_invalid);
      await sent;
      expect(usage.codePending, isFalse);
    });

    for (final kind in [ApiProblemKind.transport, ApiProblemKind.server, ApiProblemKind.decode]) {
      test('after an answer that says nothing (${kind.name}), until the plan is Pro', () async {
        server.answers = [ApiFailure(ApiProblem(kind))];
        await sendPrepaidCode(usage, _code);
        expect(usage.codePending, isTrue);
        await usage.fetchSubscription(fresh: true);
        expect(usage.codePending, isTrue, reason: 'read as free: the server may still be applying the code');
        server.pro = true;
        await usage.fetchSubscription(fresh: true);
        expect(usage.codePending, isFalse);
        usage.debugSetSubscription(_plan());
        expect(usage.codePending, isFalse, reason: 'that code is answered for good');
      });
    }

    test('after a success, until the plan shows it', () async {
      server.answers = [_accepted];
      await sendPrepaidCode(usage, _code);
      expect(usage.codePending, isTrue);
      usage.debugSetSubscription(_plan(pro: true));
      expect(usage.codePending, isFalse);
    });

    test('while the plan it reads is a paid one that has ended', () async {
      await sendPrepaidCode(usage, _code);
      usage.debugSetSubscription(_plan(pro: true, ended: true));
      expect(usage.codePending, isTrue);
    });

    test('and its acceptance is for its own account only', () async {
      server.answers = [_accepted];
      await sendPrepaidCode(usage, _code);
      expect(usage.codeAccepted, isTrue);
      usage.clearUserData();
      expect(usage.codeAccepted, isFalse);
    });

    test('when the request fails with an exception', () async {
      prepaidCodeRedeemer = (_) => throw Exception('offline');
      expect(await sendPrepaidCode(usage, _code), isA<ApiFailure<PrepaidCodeRedemption>>());
      expect(usage.codePending, isTrue);
    });

    for (final kind in [ApiProblemKind.rateLimited, ApiProblemKind.authTransient, ApiProblemKind.authTerminal]) {
      test('${kind.name} is an answer to a first try, and none to an earlier lost one', () async {
        server.answers = [ApiFailure(ApiProblem(kind))];
        await sendPrepaidCode(usage, _code);
        expect(usage.codePending, isFalse);
        server.answers = [_lost, ApiFailure(ApiProblem(kind))];
        await sendPrepaidCode(usage, _code);
        await sendPrepaidCode(usage, _code);
        expect(usage.codePending, isTrue);
      });
    }

    test('the refusal of another code does not answer the lost one', () async {
      server.answers = [_lost, _invalid];
      await sendPrepaidCode(usage, _code);
      await sendPrepaidCode(usage, 'OMI-OTHER');
      expect(usage.pendingCodes, [_code]);
    });

    test('and is sent once however often it is asked about meanwhile', () async {
      final answer = Completer<_Answer>();
      server.answers = [answer.future];
      final both = Future.wait([sendPrepaidCode(usage, _code), sendPrepaidCode(usage, _code)]);
      answer.complete(_lost);
      await both;
      expect(server.codes, [_code]);
      await sendPrepaidCode(usage, _code);
      expect(server.codes, [_code, _code]);
    });

    test('for its own account only', () async {
      final late = Completer<_Answer>();
      server.answers = [late.future, _lost];
      final first = sendPrepaidCode(usage, _code);
      usage.clearUserData();
      expect(usage.codePending, isFalse);
      usage.debugSetSubscription(_plan());
      await sendPrepaidCode(usage, _code);
      expect(usage.codePending, isTrue);
      late.complete(_invalid);
      await first;
      expect(usage.codePending, isTrue,
          reason: 'the first account\'s refusal says nothing about the second one\'s try');
    });

    test('until the app starts again', () async {
      await sendPrepaidCode(usage, _code);
      expect(usage.codePending, isTrue);
      expect(UsageProvider(subscriptionRequest: server.plan).codePending, isFalse);
      final prefs = await SharedPreferences.getInstance();
      expect(prefs.getKeys().where((key) => '${prefs.get(key)}'.contains(_code)), isEmpty);
    });
  });

  Future<BuildContext> pump(WidgetTester tester, {Widget? home}) async {
    late BuildContext captured;
    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider<UsageProvider>.value(value: usage),
        ChangeNotifierProvider<AuthenticationProvider>(
            create: (_) => AuthenticationProvider(initializeListeners: false)),
      ],
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: home ??
            Builder(builder: (context) {
              captured = context;
              return const Scaffold(body: Text('home'));
            }),
      ),
    ));
    return home == null ? captured : tester.element(find.byWidget(home));
  }

  Future<void> settle(WidgetTester tester) async {
    for (var i = 0; i < 6; i++) {
      await tester.pump(const Duration(milliseconds: 200));
    }
  }

  final page = find.byKey(const ValueKey('code_check'));
  final retry = find.byKey(const ValueKey('code_check_retry'));
  final leave = find.byKey(const ValueKey('code_check_leave'));

  group('the check', () {
    CodeCheckResult? result;

    Future<void> open(WidgetTester tester) async {
      result = null;
      await sendPrepaidCode(usage, _code);
      final context = await pump(tester);
      unawaited(CodeCheckPage.open(context, usage).then((value) => result = value));
      await tester.pump();
    }

    testWidgets('offline: says so, asks again on a tap and closes once the plan is Pro', (tester) async {
      server.pro = null;
      await open(tester);
      await settle(tester);
      expect(page, findsOneWidget);
      expect(retry, findsOneWidget);
      expect(result, isNull);
      server.pro = true;
      await tester.tap(retry);
      await settle(tester);
      expect(result, CodeCheckResult.pro);
      expect(page, findsNothing);
    });

    testWidgets('asks the server about the code again and closes on its yes', (tester) async {
      server.answers = [_lost, _accepted];
      await open(tester);
      await settle(tester);
      expect(server.codes, [_code, _code]);
      expect(result, CodeCheckResult.pro);
    });

    testWidgets('a refusal closes it with the reason and lifts the ban at once', (tester) async {
      server.answers = [_lost, _invalid];
      await open(tester);
      await settle(tester);
      expect(result, CodeCheckResult.refused);
      expect(usage.codePending, isFalse);
      expect(find.text('This code isn\'t valid. Check it and try again.'), findsOneWidget);
      await tester.pumpAndSettle(const Duration(seconds: 5));
    });

    testWidgets('a code for the monthly plan is refused with that reason', (tester) async {
      server.answers = [
        _lost,
        const ApiFailure(ApiProblem(ApiProblemKind.rejected, statusCode: 400, detail: 'monthly_only')),
      ];
      await open(tester);
      await settle(tester);
      expect(result, CodeCheckResult.refused);
      expect(usage.codePending, isFalse);
      expect(find.text('This code is for the monthly Omi Pro plan.'), findsOneWidget);
      await tester.pumpAndSettle(const Duration(seconds: 5));
    });

    testWidgets('is never stuck: it can be left at once, and a server that hangs brings the retry back',
        (tester) async {
      server.planHeld = Completer();
      server.answers = [_lost, Completer<_Answer>().future];
      await open(tester);
      await tester.pump(const Duration(milliseconds: 500));
      expect(retry, findsNothing);
      expect(leave, findsOneWidget);
      await tester.pump(const Duration(seconds: 15));
      await tester.pump(const Duration(seconds: 15));
      await tester.pump();
      expect(retry, findsOneWidget);
      await tester.tap(leave);
      await settle(tester);
      expect(result, CodeCheckResult.left);
      expect(usage.codePending, isTrue);
      server.planHeld!.complete();
      await tester.pump();
    });

    testWidgets('closes when the plan turns Pro by itself', (tester) async {
      await open(tester);
      await settle(tester);
      expect(retry, findsOneWidget);
      usage.debugSetSubscription(_plan(pro: true));
      await settle(tester);
      expect(result, CodeCheckResult.pro);
    });

    testWidgets('another account signing in closes it, with nothing kept for that account', (tester) async {
      final late = Completer<_Answer>();
      server.answers = [_lost, late.future];
      await open(tester);
      await settle(tester);
      usage.clearUserData();
      await settle(tester);
      expect(result, CodeCheckResult.left);
      expect(page, findsNothing);
      usage.debugSetSubscription(_plan());
      late.complete(_accepted);
      await settle(tester);
      expect(usage.codePending, isFalse);
    });

    testWidgets('closes under a call without closing the call', (tester) async {
      await open(tester);
      await settle(tester);
      unawaited(tester
          .state<NavigatorState>(find.byType(Navigator).first)
          .push(MaterialPageRoute<void>(builder: (_) => const Text('incoming call'))));
      await settle(tester);
      usage.debugSetSubscription(_plan(pro: true));
      await settle(tester);
      expect(result, CodeCheckResult.pro);
      expect(find.text('incoming call'), findsOneWidget);
    });
  });

  group('while a code is pending', () {
    testWidgets('setup shows no offer, counts none and uses none up', (tester) async {
      await sendPrepaidCode(usage, _code);
      final context = await pump(tester);
      var asked = 0;
      final shown = await PaywallRouter.openVariant(
        context,
        source: 'onboarding',
        config: PaywallExperimentConfig.trial,
        record: (_, __) {
          asked++;
          return true;
        },
        firstPresentation: () async {
          asked++;
          return true;
        },
      );
      await settle(tester);
      expect(shown, isFalse);
      expect(asked, 0);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(page, findsNothing);
    });

    testWidgets('a reader who asks for a plan gets the check, and the plan after a refusal', (tester) async {
      server.answers = [_lost, _lost, _invalid];
      await sendPrepaidCode(usage, _code);
      final context = await pump(tester);
      final exposed = <String>[];
      final shown = PaywallRouter.openVariant(context, source: 'usage_page', config: PaywallExperimentConfig.trial,
          record: (key, variant) {
        exposed.add(variant);
        return true;
      });
      await settle(tester);
      expect(page, findsOneWidget);
      expect(exposed, isEmpty);
      await tester.tap(retry);
      await settle(tester);
      expect(page, findsNothing);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(exposed, ['trial']);
      Navigator.of(tester.element(find.byType(TrialPaywallPage))).pop(true);
      await settle(tester);
      expect(await shown, isTrue);
      await tester.pump(const Duration(seconds: 10));
    });

    testWidgets('leaving the check opens no plans either', (tester) async {
      await sendPrepaidCode(usage, _code);
      final context = await pump(tester);
      final shown = PaywallRouter.openVariant(context,
          source: 'usage_page', config: PaywallExperimentConfig.trial, record: (_, __) => fail('counted'));
      await settle(tester);
      await tester.tap(leave);
      await settle(tester);
      expect(await shown, isTrue, reason: 'the opener shows its own plans on false');
      expect(find.byType(TrialPaywallPage), findsNothing);
    });

    testWidgets('neither the new-owner price nor the 30-day trial follows, and neither is started', (tester) async {
      await sendPrepaidCode(usage, _code);
      final context = await pump(tester);
      const offer = NewOwnerOffer(
        state: NewOwnerOfferState.available,
        regularAmountMinor: 26991,
        offerAmountMinor: 19900,
        currency: 'usd',
        promotionCode: 'new_owner_offer',
        priceId: 'price_year',
      );
      expect(usage.mayOfferNewOwnerPrice, isFalse);
      expect(
          await NewOwnerCloseOffer.showAfterClose(context,
              source: 'settings', offer: offer, start: () async => fail('the one-time window was opened')),
          isNull);
      expect(
          // ignore: use_build_context_synchronously
          await TrialUpsellSheet.show(context,
              source: 'onboarding', firstPresentation: () async => fail('the one presentation was used up')),
          isNull);
      expect(ValueMomentPaywall.eligible(usage, PaywallMoment.freeCap), isFalse);
      usage.removePendingCode(_code);
      expect(ValueMomentPaywall.eligible(usage, PaywallMoment.freeCap), isTrue);
      await settle(tester);
    });
  });

  group('the trial paywall', () {
    Object? closed;
    final field = find.byKey(const ValueKey('prepaid_code_field'));

    Future<void> send(WidgetTester tester, {bool swipe = true}) async {
      closed = 'open';
      final context = await pump(tester);
      unawaited(Navigator.of(context)
          .push<Object?>(MaterialPageRoute(
            builder: (_) => TrialPaywallPage(
              source: 'settings',
              now: DateTime(2026, 12, 27),
              checkout: (_, __, ___) async => PaywallCheckoutOutcome.failed,
            ),
          ))
          .then((value) => closed = value));
      await tester.pumpAndSettle();
      final entry = find.byKey(const ValueKey('prepaid_code_entry'));
      await tester.scrollUntilVisible(entry, 200, scrollable: find.byType(Scrollable).first);
      await tester.tap(entry);
      await tester.pumpAndSettle();
      await tester.enterText(field, _code);
      await tester.pump();
      await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
      await tester.pump(const Duration(milliseconds: 100));
      await tester.tapAt(const Offset(400, 10));
      await settle(tester);
    }

    testWidgets('a code left without an answer is checked at once; leaving that leaves the offer too', (tester) async {
      await send(tester);
      expect(page, findsOneWidget);
      expect(closed, 'open');
      await tester.tap(leave);
      await settle(tester);
      expect(page, findsNothing);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(closed, isNot(isTrue));
    });

    testWidgets('a sheet closed before the answer: the check waits for that answer and sends nothing twice',
        (tester) async {
      final late = Completer<_Answer>();
      server.answers = [late.future];
      await send(tester);
      expect(page, findsOneWidget);
      expect(server.codes, [_code]);
      late.complete(_accepted);
      await settle(tester);
      await settle(tester);
      expect(server.codes, [_code]);
      expect(closed, isTrue);
      await tester.pump(const Duration(seconds: 5));
    });

    testWidgets('a refused code brings the offer back', (tester) async {
      server.answers = [_lost, _invalid];
      await send(tester);
      await settle(tester);
      expect(page, findsNothing);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(closed, 'open');
      await tester.pump(const Duration(seconds: 10));
    });
  });

  testWidgets('Settings\' Superwall offer is not asked for while a code is pending', (tester) async {
    PaywallRouter.superwallForTesting = (_, __) async => fail('asked');
    PaywallRouter.superwallPageForTesting =
        ({required source, onPresented, onOfferPresented}) => const Text('superwall');
    await sendPrepaidCode(usage, _code);
    final context = await pump(tester);
    final done = openSettingsDestination(context, SettingsDestination.upgrade);
    await settle(tester);
    await tester.tap(leave);
    await settle(tester);
    await done;
    expect(find.byType(TrialPaywallPage), findsNothing);
    expect(find.text('home'), findsOneWidget);
  });
}
