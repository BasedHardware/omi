import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/payment.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/pages/settings/widgets/plans/prepaid_code_sheet.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/usage_provider.dart';

// "Have a code?": a prepaid Omi Pro code redeemed with no card. The entry shows only while the server
// switch is on; the sheet has one field and one button, shows the plan and its end date on success,
// and a specific message for each refusal. No price or payment appears anywhere in it.

UserSubscriptionResponse _response({required bool switchOn, PlanType plan = PlanType.basic}) =>
    UserSubscriptionResponse(
      trialEligible: true,
      subscription: Subscription(plan: plan, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 18000,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
      prepaidCodeRedeem: switchOn,
    );

class _Usage extends UsageProvider {
  _Usage(this.response);
  final UserSubscriptionResponse response;
  int fetches = 0;

  /// Setting it signs another account in.
  int get session => accountSessionGeneration;
  set session(int _) => clearUserData();
  @override
  UserSubscriptionResponse get subscription => response;
  @override
  bool get billingProviderUnknown => false;
  @override
  Future<void> fetchSubscription({bool fresh = false}) async => fetches++;
}

/// Runs [onPop] while a page or sheet is closing.
class _OnPop extends NavigatorObserver {
  _OnPop(this.onPop);
  final VoidCallback onPop;
  @override
  void didPop(Route<dynamic> route, Route<dynamic>? previousRoute) => onPop();
}

Widget _app(Widget child) => MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: Scaffold(body: child),
    );

Future<List<String>> _pumpSheet(WidgetTester tester, ApiResult<PrepaidCodeRedemption> Function(String) answer,
    {List<int>? redeemed}) async {
  final codes = <String>[];
  await tester.pumpWidget(_app(PrepaidCodeSheet(
    redeem: (code) async {
      codes.add(code);
      return answer(code);
    },
    onRedeemed: () => redeemed?.add(1),
  )));
  await tester.pump();
  return codes;
}

ApiFailure<PrepaidCodeRedemption> _refused(int status, String? detail) =>
    ApiFailure(ApiProblem(ApiProblemKind.rejected, statusCode: status, detail: detail));

void main() {
  test('the switch, not the plan alone, decides whether the entry is offered', () {
    expect(_Usage(_response(switchOn: false)).canRedeemPrepaidCode, isFalse);
    expect(_Usage(_response(switchOn: true)).canRedeemPrepaidCode, isTrue);
    expect(_Usage(_response(switchOn: true, plan: PlanType.unlimitedV2)).canRedeemPrepaidCode, isFalse);
    final omitted = UserSubscriptionResponse.fromJson({
      'subscription': {'plan': 'basic', 'status': 'active'},
      'transcription_seconds_used': 0,
      'transcription_seconds_limit': 0,
      'words_transcribed_used': 0,
      'words_transcribed_limit': 0,
      'insights_gained_used': 0,
      'insights_gained_limit': 0,
    });
    expect(omitted.prepaidCodeRedeem, isFalse);
  });

  testWidgets('the button stays off until a code is typed', (tester) async {
    final codes = await _pumpSheet(tester, (_) => _refused(400, 'invalid_code'));
    final button = find.byKey(const ValueKey('prepaid_code_redeem'));
    await tester.tap(button);
    await tester.pump();
    expect(codes, isEmpty);
    expect(find.text('Redeem'), findsOneWidget);
    expect(find.textContaining(r'$'), findsNothing);
  });

  testWidgets('success shows the plan and the date it ends, and refreshes the plan once', (tester) async {
    final redeemed = <int>[];
    final codes = await _pumpSheet(
      tester,
      (_) => ApiSuccess(PrepaidCodeRedemption(plan: 'Omi Pro', endsAt: DateTime(2027, 11, 23, 5), months: 12)),
      redeemed: redeemed,
    );
    await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), '  omi-trybe-abcd1234 ');
    await tester.pump();
    await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
    await tester.pumpAndSettle();
    expect(codes, ['omi-trybe-abcd1234']);
    expect(find.byKey(const ValueKey('prepaid_code_success')), findsOneWidget);
    expect(find.text('Code redeemed'), findsOneWidget);
    expect(find.text('Your Omi Pro plan ends Nov 23, 2027.'), findsOneWidget);
    expect(redeemed, [1]);
    expect(find.byKey(const ValueKey('prepaid_code_field')), findsNothing);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  for (final (status, detail, message) in [
    (400, 'invalid_code', "This code isn't valid. Check it and try again."),
    (409, 'code_used', 'This code has already been used.'),
    (400, 'code_expired', 'This code has expired.'),
    (400, 'monthly_only', 'This code is for the monthly Omi Pro plan.'),
    (409, 'has_plan', 'You already have a plan. Your code was not used. Redeem it after your plan ends.'),
    (400, 'not_prepaid', "This code can't be redeemed here. Use it when you choose a plan."),
    (400, 'not_eligible', "This code can't be used on this account."),
    (429, null, 'Too many tries. Try again later.'),
    (503, 'try_again', 'Something went wrong. Please try again.'),
  ]) {
    testWidgets('refusal $status $detail shows its own message and keeps the code', (tester) async {
      await _pumpSheet(tester, (_) => _refused(status, detail));
      await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), 'OMI-1234');
      await tester.pump();
      await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
      await tester.pumpAndSettle();
      expect(find.text(message), findsOneWidget);
      expect(find.byKey(const ValueKey('prepaid_code_success')), findsNothing);
      expect(find.text('OMI-1234'), findsOneWidget);
      // Editing the code clears the message.
      await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), 'OMI-12345');
      await tester.pump();
      expect(find.text(message), findsNothing);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  }

  test('Shopify OMS- codes claim the order grant; every other code is a prepaid code', () async {
    final redeemed = <String>[];
    final claimed = <String>[];
    Future<ApiResult<PrepaidCodeRedemption>> redeem(String code) async {
      redeemed.add(code);
      return _refused(400, 'invalid_code');
    }

    Future<ApiResult<PrepaidCodeRedemption>> claim(String code) async {
      claimed.add(code);
      return _refused(400, 'invalid_token');
    }

    for (final code in ['OMS-AB12-CD34-EF56', '  oms-ab12-cd34-ef56 ']) {
      await redeemOrClaimCode(code, redeem: redeem, claim: claim);
    }
    for (final code in ['OMI-1234', 'omi-trybe-abcd1234', 'MOMS-1234']) {
      await redeemOrClaimCode(code, redeem: redeem, claim: claim);
    }
    expect(claimed, ['OMS-AB12-CD34-EF56', 'oms-ab12-cd34-ef56']);
    expect(redeemed, ['OMI-1234', 'omi-trybe-abcd1234', 'MOMS-1234']);
    expect(prepaidCodeRedeemer, same(redeemOrClaimCode));
  });

  for (final (status, detail, message) in [
    (400, 'invalid_token', "This code isn't valid. Check it and try again."),
    (409, 'already_claimed', 'This code has already been used.'),
    (409, 'grant_revoked', "This code isn't valid. Check it and try again."),
  ]) {
    testWidgets('Shopify claim refusal $detail reuses the prepaid code message', (tester) async {
      await _pumpSheet(tester, (_) => _refused(status, detail));
      await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), 'OMS-AB12-CD34-EF56');
      await tester.pump();
      await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
      await tester.pumpAndSettle();
      expect(find.text(message), findsOneWidget);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  }

  testWidgets('a transport error is a retryable message, not a crash', (tester) async {
    await _pumpSheet(tester, (_) => throw Exception('offline'));
    await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), 'OMI-1234');
    await tester.pump();
    await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
    await tester.pumpAndSettle();
    expect(find.text('Something went wrong. Please try again.'), findsOneWidget);
  });

  testWidgets('the entry opens the sheet', (tester) async {
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>(
      create: (_) => _Usage(_response(switchOn: true)),
      child: _app(const PrepaidCodeEntry()),
    ));
    await tester.tap(find.text('Have a code?'));
    await tester.pumpAndSettle();
    expect(find.text('Redeem a code'), findsOneWidget);
    expect(find.byKey(const ValueKey('prepaid_code_field')), findsOneWidget);
  });

  testWidgets('a yes that comes after an account switch is not shown to the next account', (tester) async {
    final usage = _Usage(_response(switchOn: true));
    final answer = Completer<ApiResult<PrepaidCodeRedemption>>();
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
      value: usage,
      child: _app(Builder(
        builder: (context) => TextButton(
          onPressed: () => showPrepaidCodeSheet(context, redeem: (_) => answer.future),
          child: const Text('open'),
        ),
      )),
    ));
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), 'OMI-BUNDLE-1');
    await tester.pump();
    await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
    await tester.pump();
    usage.session++;
    answer.complete(ApiSuccess(PrepaidCodeRedemption(plan: 'Omi Pro', endsAt: DateTime(2027, 12, 27), months: 12)));
    await tester.pump(const Duration(seconds: 1));
    expect(find.byKey(const ValueKey('prepaid_code_done')), findsNothing);
    expect(usage.codeAccepted, isFalse);
    await tester.pump(const Duration(seconds: 10));
  });

  for (final changed in [false, true]) {
    testWidgets('an accepted code is reported ${changed ? 'to no other account' : 'once, after Done closes the sheet'}',
        (tester) async {
      final usage = _Usage(_response(switchOn: true));
      var reported = 0;
      await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
        value: usage,
        child: _app(Builder(
          builder: (context) => TextButton(
            onPressed: () => showPrepaidCodeSheet(
              context,
              redeem: (_) async =>
                  ApiSuccess(PrepaidCodeRedemption(plan: 'Omi Pro', endsAt: DateTime(2027, 12, 27), months: 12)),
              onRedeemed: () => reported++,
            ),
            child: const Text('open'),
          ),
        )),
      ));
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();
      await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), 'OMI-BUNDLE-1');
      await tester.pump();
      await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
      await tester.pumpAndSettle();
      await tester.pump(const Duration(seconds: 5));
      expect(reported, 0);
      if (changed) usage.session++;
      await tester.tap(find.byKey(const ValueKey('prepaid_code_done')));
      await tester.pumpAndSettle();
      expect(reported, changed ? 0 : 1);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  }

  testWidgets('legacy entry still hands discount codes to its existing checkout field', (tester) async {
    final handedOff = <String>[];
    prepaidCodeRedeemer = (_) async => _refused(400, 'not_prepaid');
    addTearDown(() => prepaidCodeRedeemer = redeemPrepaidCode);
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>(
      create: (_) => _Usage(_response(switchOn: true)),
      child: _app(PrepaidCodeEntry(onDiscountCode: handedOff.add)),
    ));
    expect(find.text('Have a code?'), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('prepaid_code_entry')));
    await tester.pumpAndSettle();
    await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), 'OMI-DISCOUNT-FIXTURE');
    await tester.pump();
    await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
    await tester.pumpAndSettle();
    expect(handedOff, ['OMI-DISCOUNT-FIXTURE']);
    expect(find.byType(PrepaidCodeSheet), findsNothing);
    expect(find.text('Only fully prepaid codes can be redeemed here.'), findsNothing);
  });

  testWidgets('a discount code goes to no other account that signed in while the sheet closed', (tester) async {
    final usage = _Usage(_response(switchOn: true));
    final handedOff = <String>[];
    prepaidCodeRedeemer = (_) async => _refused(400, 'not_prepaid');
    addTearDown(() => prepaidCodeRedeemer = redeemPrepaidCode);
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
      value: usage,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        navigatorObservers: [_OnPop(() => usage.session++)],
        home: Scaffold(body: PrepaidCodeEntry(onDiscountCode: handedOff.add)),
      ),
    ));
    await tester.tap(find.byKey(const ValueKey('prepaid_code_entry')));
    await tester.pumpAndSettle();
    await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), 'OMI-DISCOUNT-FIXTURE');
    await tester.pump();
    await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
    await tester.pumpAndSettle();
    expect(usage.session, 1);
    expect(find.byType(PrepaidCodeSheet), findsNothing);
    expect(handedOff, isEmpty);
  });

  testWidgets('a code accepted after its sheet closed is told to the opener once', (tester) async {
    final usage = _Usage(_response(switchOn: true));
    final answer = Completer<ApiResult<PrepaidCodeRedemption>>();
    prepaidCodeRedeemer = (_) => answer.future;
    addTearDown(() => prepaidCodeRedeemer = redeemPrepaidCode);
    var told = 0;
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
      value: usage,
      child: _app(Builder(
        builder: (context) => TextButton(
          onPressed: () => showPrepaidCodeSheet(context, onRedeemed: () => told++),
          child: const Text('open'),
        ),
      )),
    ));
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), 'OMI-BUNDLE-1');
    await tester.pump();
    await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
    await tester.pump();
    await tester.tapAt(const Offset(400, 10));
    await tester.pump(const Duration(minutes: 1));
    expect(told, 0);
    answer.complete(ApiSuccess(PrepaidCodeRedemption(plan: 'Omi Pro', endsAt: DateTime(2027, 11, 26), months: 12)));
    await tester.pump(const Duration(seconds: 5));
    expect(told, 1);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  for (final changed in [false, true]) {
    testWidgets('a lost answer is ${changed ? 'nothing to the next account' : 'told to the opener'}', (tester) async {
      final usage = _Usage(_response(switchOn: true));
      final answer = Completer<ApiResult<PrepaidCodeRedemption>>();
      bool? unknown;
      prepaidCodeRedeemer = (_) => answer.future;
      addTearDown(() => prepaidCodeRedeemer = redeemPrepaidCode);
      await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
        value: usage,
        child: _app(Builder(
          builder: (context) => TextButton(
            onPressed: () async => unknown = await showPrepaidCodeSheet(context),
            child: const Text('open'),
          ),
        )),
      ));
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();
      await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), 'OMI-BUNDLE-1');
      await tester.pump();
      await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
      await tester.pump();
      expect(unknown, isNull);
      if (changed) usage.session++;
      await tester.tapAt(const Offset(400, 10));
      await tester.pump();
      await tester.pump(const Duration(seconds: 1));
      expect(unknown, !changed);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  }

  group('trial paywall', () {
    const offer = PaywallOffer(
      tierId: 'unlimited',
      monthly: PaywallPrice(priceId: 'm', interval: 'month', amountMinor: 2999, currency: 'usd'),
      yearly: PaywallPrice(priceId: 'y', interval: 'year', amountMinor: 26991, currency: 'usd'),
    );

    Future<void> pumpPaywall(WidgetTester tester, {required bool switchOn, double textScale = 1}) async {
      tester.view.physicalSize = const Size(402, 874) * 3;
      tester.view.devicePixelRatio = 3;
      tester.view.padding = const FakeViewPadding(top: 62 * 3, bottom: 34 * 3);
      addTearDown(tester.view.reset);
      await tester.pumpWidget(MultiProvider(
        providers: [
          ChangeNotifierProvider<UsageProvider>(create: (_) => _Usage(_response(switchOn: switchOn))),
          ChangeNotifierProvider<AuthenticationProvider>(
              create: (_) => AuthenticationProvider(initializeListeners: false)),
        ],
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          builder: (context, child) => MediaQuery(
            data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(textScale)),
            child: child!,
          ),
          home: TrialPaywallPage(
            source: 'onboarding',
            offer: offer,
            now: DateTime(2026, 11, 23),
            checkout: (_, __, ___) async => PaywallCheckoutOutcome.failed,
          ),
        ),
      ));
      await tester.pumpAndSettle();
    }

    testWidgets('switch off: today\'s code hint, no entry', (tester) async {
      await pumpPaywall(tester, switchOn: false);
      expect(find.byKey(const Key('trial_paywall_code_hint')), findsOneWidget);
      expect(find.byKey(const ValueKey('prepaid_code_entry')), findsNothing);
    });

    testWidgets('switch on: the hint becomes "Have a code?" and opens the sheet', (tester) async {
      await pumpPaywall(tester, switchOn: true);
      expect(find.byKey(const Key('trial_paywall_code_hint')), findsNothing);
      await tester.tap(find.byKey(const ValueKey('prepaid_code_entry')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('prepaid_code_field')), findsOneWidget);
    });

    testWidgets('largest text: the entry scrolls with the page and still opens the sheet', (tester) async {
      await pumpPaywall(tester, switchOn: true, textScale: 2);
      final entry = find.byKey(const ValueKey('prepaid_code_entry'));
      await tester.scrollUntilVisible(entry, 200, scrollable: find.byType(Scrollable).first);
      await tester.pumpAndSettle();
      // The test font overflows the existing timeline row at this scale (not this entry); drain it.
      tester.takeException();
      await tester.tap(entry);
      await tester.pumpAndSettle();
      tester.takeException();
      expect(find.byKey(const ValueKey('prepaid_code_field')), findsOneWidget);
    });

    testWidgets('a redeemed code closes the paywall with true, like a restored purchase', (tester) async {
      prepaidCodeRedeemer = (code) async =>
          ApiSuccess(PrepaidCodeRedemption(plan: 'Omi Pro', endsAt: DateTime(2027, 11, 23, 5), months: 12));
      addTearDown(() => prepaidCodeRedeemer = redeemPrepaidCode);
      Object? closed = 'open';
      final usage = _Usage(_response(switchOn: true));
      await tester.pumpWidget(MultiProvider(
        providers: [
          ChangeNotifierProvider<UsageProvider>.value(value: usage),
          ChangeNotifierProvider<AuthenticationProvider>(
              create: (_) => AuthenticationProvider(initializeListeners: false)),
        ],
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Builder(
            builder: (context) => TextButton(
              onPressed: () async {
                closed = await Navigator.of(context).push<Object?>(MaterialPageRoute(
                  builder: (_) => TrialPaywallPage(
                    source: 'onboarding',
                    offer: offer,
                    now: DateTime(2026, 11, 23),
                    checkout: (_, __, ___) async => PaywallCheckoutOutcome.failed,
                  ),
                ));
              },
              child: const Text('open'),
            ),
          ),
        ),
      ));
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();
      final entry = find.byKey(const ValueKey('prepaid_code_entry'));
      await tester.scrollUntilVisible(entry, 200, scrollable: find.byType(Scrollable).first);
      await tester.tap(entry);
      await tester.pumpAndSettle();
      await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), 'OMI-BUNDLE-1');
      await tester.pump();
      await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
      await tester.pumpAndSettle();
      expect(closed, 'open', reason: 'the success sheet stays until Done');
      await tester.tap(find.byKey(const ValueKey('prepaid_code_done')));
      await tester.pumpAndSettle();
      expect(closed, isTrue);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(usage.fetches, greaterThan(0));
      await tester.pump(const Duration(seconds: 5)); // the delayed second refresh
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    final redeemedCode = ApiSuccess(PrepaidCodeRedemption(plan: 'Omi Pro', endsAt: DateTime(2027, 12, 27), months: 12));

    /// Opens the paywall and sends a code whose [answer] the test holds back. Reads what the paywall answered.
    Future<Object? Function()> sendCode(
        WidgetTester tester, _Usage usage, Completer<ApiResult<PrepaidCodeRedemption>> answer) async {
      prepaidCodeRedeemer = (_) => answer.future;
      addTearDown(() => prepaidCodeRedeemer = redeemPrepaidCode);
      Object? closed = 'open';
      await tester.pumpWidget(MultiProvider(
        providers: [
          ChangeNotifierProvider<UsageProvider>.value(value: usage),
          ChangeNotifierProvider<AuthenticationProvider>(
              create: (_) => AuthenticationProvider(initializeListeners: false)),
        ],
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Builder(
            builder: (context) => TextButton(
              onPressed: () async {
                closed = await Navigator.of(context).push<Object?>(MaterialPageRoute(
                  builder: (_) => TrialPaywallPage(
                    source: 'onboarding',
                    offer: offer,
                    now: DateTime(2026, 11, 23),
                    checkout: (_, __, ___) async => PaywallCheckoutOutcome.failed,
                  ),
                ));
              },
              child: const Text('open'),
            ),
          ),
        ),
      ));
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();
      final entry = find.byKey(const ValueKey('prepaid_code_entry'));
      await tester.scrollUntilVisible(entry, 200, scrollable: find.byType(Scrollable).first);
      await tester.tap(entry);
      await tester.pumpAndSettle();
      final field = find.byKey(const ValueKey('prepaid_code_field'));
      await tester.enterText(field, 'OMI-BUNDLE-1');
      await tester.pump();
      await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
      await tester.pump(const Duration(milliseconds: 100));
      return () => closed;
    }

    Future<void> swipeAway(WidgetTester tester) async {
      await tester.tapAt(const Offset(400, 10));
      await tester.pump();
      await tester.pump(const Duration(seconds: 1));
      expect(find.byKey(const ValueKey('prepaid_code_field')), findsNothing);
    }

    for (final wait in const [Duration(seconds: 1), Duration(minutes: 2)]) {
      testWidgets('a code accepted ${wait.inSeconds} s after its sheet was swiped away closes the paywall with true',
          (tester) async {
        final answer = Completer<ApiResult<PrepaidCodeRedemption>>();
        final closed = await sendCode(tester, _Usage(_response(switchOn: true)), answer);
        await swipeAway(tester);
        await tester.pump(wait);
        expect(closed(), 'open');
        answer.complete(redeemedCode);
        for (var i = 0; i < 8; i++) {
          await tester.pump(const Duration(seconds: 1)); // the check closes, then the paywall
        }
        expect(closed(), isTrue);
        expect(find.byType(TrialPaywallPage), findsNothing);
      }, variant: TargetPlatformVariant.only(TargetPlatform.android));
    }

    testWidgets('a late success waits under a page that opened over the paywall', (tester) async {
      final answer = Completer<ApiResult<PrepaidCodeRedemption>>();
      final closed = await sendCode(tester, _Usage(_response(switchOn: true)), answer);
      await swipeAway(tester);
      final navigator = tester.state<NavigatorState>(find.byType(Navigator).first);
      unawaited(navigator.push(MaterialPageRoute<void>(builder: (_) => const Text('incoming call'))));
      await tester.pump(const Duration(seconds: 1));
      answer.complete(redeemedCode);
      await tester.pump(const Duration(seconds: 5));
      expect(find.text('incoming call'), findsOneWidget);
      expect(closed(), 'open');
      navigator.pop();
      await tester.pump();
      await tester.pump(const Duration(seconds: 1));
      await tester.pump(const Duration(seconds: 1));
      expect(closed(), isTrue);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('a success under another page stops waiting once the account changes', (tester) async {
      final usage = _Usage(_response(switchOn: true));
      final answer = Completer<ApiResult<PrepaidCodeRedemption>>();
      final closed = await sendCode(tester, usage, answer);
      await swipeAway(tester);
      final navigator = tester.state<NavigatorState>(find.byType(Navigator).first);
      unawaited(navigator.push(MaterialPageRoute<void>(builder: (_) => const Text('incoming call'))));
      await tester.pump(const Duration(seconds: 1));
      answer.complete(redeemedCode);
      await tester.pump(const Duration(seconds: 5));
      usage.session++;
      await tester.pump(const Duration(seconds: 1));
      expect(closed(), 'open');
      expect(find.text('incoming call'), findsOneWidget);
      // Ends covered: a wait still going would leave its timer behind and fail the test.
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('a success is dropped when the account changed before Done', (tester) async {
      final usage = _Usage(_response(switchOn: true));
      final answer = Completer<ApiResult<PrepaidCodeRedemption>>();
      final closed = await sendCode(tester, usage, answer);
      answer.complete(redeemedCode);
      await tester.pumpAndSettle();
      usage.session++;
      await tester.tap(find.byKey(const ValueKey('prepaid_code_done')));
      await tester.pumpAndSettle();
      await tester.pump(const Duration(seconds: 5));
      expect(closed(), 'open');
      expect(find.byType(TrialPaywallPage), findsOneWidget);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('a refused code keeps the paywall up', (tester) async {
      prepaidCodeRedeemer =
          (code) async => const ApiFailure(ApiProblem(ApiProblemKind.rejected, statusCode: 409, detail: 'code_used'));
      addTearDown(() => prepaidCodeRedeemer = redeemPrepaidCode);
      await pumpPaywall(tester, switchOn: true);
      final entry = find.byKey(const ValueKey('prepaid_code_entry'));
      await tester.scrollUntilVisible(entry, 200, scrollable: find.byType(Scrollable).first);
      await tester.tap(entry);
      await tester.pumpAndSettle();
      await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), 'OMI-USED-1');
      await tester.pump();
      await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
      await tester.pumpAndSettle();
      expect(find.text('This code has already been used.'), findsOneWidget);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('a Stripe paywall still points a discount code to checkout', (tester) async {
      prepaidCodeRedeemer = (code) async => _refused(400, 'not_prepaid');
      addTearDown(() => prepaidCodeRedeemer = redeemPrepaidCode);
      await pumpPaywall(tester, switchOn: true);
      expect(find.text('Have a code?'), findsOneWidget);
      await tester.tap(find.byKey(const ValueKey('prepaid_code_entry')));
      await tester.pumpAndSettle();
      await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), 'SAVE50');
      await tester.pump();
      await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
      await tester.pumpAndSettle();
      expect(find.text("This code can't be redeemed here. Use it when you choose a plan."), findsOneWidget);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  });

  testWidgets('a held trial page takes no code and no Account touch while a checkout runs', (tester) async {
    final checkout = Completer<PaywallCheckoutOutcome>();
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
      value: _Usage(_response(switchOn: true)),
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: TrialPaywallPage(
          source: 'onboarding',
          offer: const PaywallOffer(
            tierId: 'unlimited_v2',
            monthly: PaywallPrice(priceId: 'price_month', interval: 'month', amountMinor: 2999, currency: 'usd'),
            yearly: PaywallPrice(priceId: 'price_year', interval: 'year', amountMinor: 26991, currency: 'usd'),
          ),
          hold: ValueNotifier<bool>(true),
          onSignOut: () async {},
          checkout: (_, __, ___) => checkout.future,
        ),
      ),
    ));
    await tester.pump(const Duration(seconds: 1));
    bool codeBlocked() => tester
        .widgetList<IgnorePointer>(
            find.ancestor(of: find.byType(PrepaidCodeEntry), matching: find.byType(IgnorePointer)))
        .any((widget) => widget.ignoring);
    expect(find.byKey(const Key('held_account')), findsOneWidget);
    expect(codeBlocked(), isFalse);
    await tester.tap(find.byKey(const Key('trial_paywall_cta')));
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.byKey(const Key('held_account')), findsNothing);
    expect(codeBlocked(), isTrue);
    checkout.complete(PaywallCheckoutOutcome.failed);
    await tester.pump(const Duration(seconds: 1));
    expect(find.byKey(const Key('held_account')), findsOneWidget);
    expect(codeBlocked(), isFalse);
    await tester.pump(const Duration(seconds: 10));
  });
}
