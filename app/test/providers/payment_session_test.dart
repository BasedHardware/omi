// Owns one rule: how a payment ended is told only to the account that started it. Its answer never shows an
// error to, unlocks a pending checkout of, or opens a page for the account signed in after it.

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
// The pinned webview_flutter plugin provides its public testing interface.
// ignore: depend_on_referenced_packages
import 'package:webview_flutter_platform_interface/webview_flutter_platform_interface.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/outline_paywall_page.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/settings/payment_webview_page.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/billing/play_billing.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// Answers a checkout when the test says so.
class _Usage extends UsageProvider {
  final answer = Completer<Map<String, dynamic>?>();
  final purchase = Completer<PlayPurchaseResult>();
  bool play = false;
  int reads = 0;
  void Function()? onRead;
  void Function()? onPlans;
  int plans = 0;

  @override
  Future<void> loadAvailablePlans() async {
    plans++;
    onPlans?.call();
  }

  @override
  Future<void> fetchSubscription({bool fresh = false}) async {
    reads++;
    onRead?.call();
  }

  @override
  Future<Map<String, dynamic>?> createUserCheckoutSession({
    required String priceId,
    String? promotionCode,
    int? trialDays,
    String? currency,
    bool superwallPaywall = false,
  }) =>
      answer.future;

  @override
  bool get playBilledPurchaser => play;
  @override
  PlayBillingConfig? get playBilling => play ? _Config() : null;
  @override
  PlayOffers? get playOffers => PlayOffers(monthly: _Offer());
  @override
  PlayBilling get playBillingService => _Play(purchase.future);
}

class _WebView extends WebViewPlatform {
  @override
  PlatformWebViewController createPlatformWebViewController(PlatformWebViewControllerCreationParams params) =>
      _Controller(params);
  @override
  PlatformNavigationDelegate createPlatformNavigationDelegate(PlatformNavigationDelegateCreationParams params) =>
      _Navigation(params);
  @override
  PlatformWebViewWidget createPlatformWebViewWidget(PlatformWebViewWidgetCreationParams params) => _Page(params);
}

class _Controller extends PlatformWebViewController {
  _Controller(super.params) : super.implementation();
  @override
  Future<void> setJavaScriptMode(JavaScriptMode mode) async {}
  @override
  Future<void> setPlatformNavigationDelegate(PlatformNavigationDelegate handler) async {}
  @override
  Future<void> loadRequest(LoadRequestParams params) async {}
}

class _Navigation extends PlatformNavigationDelegate {
  _Navigation(super.params) : super.implementation();
  @override
  Future<void> setOnPageStarted(PageEventCallback callback) async {}
  @override
  Future<void> setOnPageFinished(PageEventCallback callback) async {}
  @override
  Future<void> setOnProgress(ProgressCallback callback) async {}
  @override
  Future<void> setOnWebResourceError(WebResourceErrorCallback callback) async {}
  @override
  Future<void> setOnHttpError(HttpResponseErrorCallback callback) async {}
  @override
  Future<void> setOnNavigationRequest(NavigationRequestCallback callback) async {}
}

class _Page extends PlatformWebViewWidget {
  _Page(super.params) : super.implementation();
  @override
  Widget build(BuildContext context) => const SizedBox();
}

class _Config extends Fake implements PlayBillingConfig {
  @override
  String get obfuscatedAccountId => 'first';
}

class _Offer extends Fake implements PlayPlanOffer {}

class _Play extends Fake implements PlayBilling {
  _Play(this._result);
  final Future<PlayPurchaseResult> _result;

  @override
  Future<PlayPurchaseResult> purchase({
    required PlayPlanOffer offer,
    required bool withTrial,
    required String obfuscatedAccountId,
    void Function()? onLaunched,
  }) =>
      _result;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });

  group('A payment call that ends after its account left', () {
    late HttpServer server;
    late List<Completer<(int, String)>> answers;

    setUp(() async {
      HttpOverrides.global = null;
      answers = [];
      server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      server.listen((request) async {
        await request.drain<void>();
        final answer = Completer<(int, String)>();
        answers.add(answer);
        final (status, body) = await answer.future;
        request.response.statusCode = status;
        request.response.write(body);
        await request.response.close();
      });
      Env.overrideApiBaseUrl('http://127.0.0.1:${server.port}/');
    });

    tearDown(() async {
      Env.clearApiBaseUrlOverrideForTesting();
      await server.close(force: true);
    });

    Future<void> arrived(int count) async {
      while (answers.length < count) {
        await Future<void>.delayed(const Duration(milliseconds: 5));
      }
    }

    final calls = <String, Future<Object?> Function(UsageProvider)>{
      'checkout': (usage) => usage.createUserCheckoutSession(priceId: 'price'),
      'payment settings': (usage) => usage.openCustomerPortal(),
      'plan change': (usage) => usage.upgradeUserSubscription(priceId: 'price'),
      'cancellation': (usage) => usage.cancelUserSubscription(),
    };

    for (final MapEntry(key: name, value: call) in calls.entries) {
      // `[]` cannot be read as an answer, so the call fails; `{}` with 418 is an ordinary refusal.
      for (final (ending, answer) in [('fails', (200, '[]')), ('is refused', (418, '{}'))]) {
        test('leaves the next checkout pending and shows no error when a $name $ending', () async {
          final usage = UsageProvider();
          addTearDown(usage.dispose);
          final old = call(usage);
          await arrived(1);
          usage.clearUserData();

          final next = usage.createUserCheckoutSession(priceId: 'price');
          await arrived(2);
          answers[0].complete(answer);
          await old;
          expect(usage.isLoading, isTrue, reason: 'the next checkout is still running');
          expect(usage.error, isNull);

          answers[1].complete((200, jsonEncode({'url': 'https://pay.test/next', 'session_id': 'next'})));
          expect((await next)?['session_id'], 'next');
          expect(usage.isLoading, isFalse);
        });
      }
    }

    test('a failed checkout still tells the account that started it', () async {
      final usage = UsageProvider();
      addTearDown(usage.dispose);
      final checkout = usage.openCustomerPortal();
      await arrived(1);
      answers[0].complete((200, '[]'));
      expect(await checkout, isNull);
      expect(usage.error, isNotNull);
      expect(usage.isLoading, isFalse);
    });
  });

  group('The paywall, once the account that tapped it has left,', () {
    late _Usage usage;
    late List<String> shown;
    late List<String> opened;

    Future<Future<PaywallCheckoutOutcome>> tap(WidgetTester tester, {bool play = false}) async {
      usage = _Usage()..play = play;
      addTearDown(usage.dispose);
      shown = [];
      opened = [];
      late BuildContext context;
      await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
        value: usage,
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Scaffold(body: Builder(builder: (c) {
            context = c;
            return const Text('plans');
          })),
        ),
      ));
      return PaywallCheckout.start(
        context,
        priceId: 'price',
        plan: 'unlimited_v2',
        interval: 'month',
        source: 'test',
        surface: shown.add,
        onCheckoutSession: opened.add,
      );
    }

    final answers = <String, void Function()>{
      'a checkout page': () => usage.answer.complete({'url': 'https://pay.test/old', 'session_id': 'old'}),
      'a refusal': () => usage.answer.complete({'error': true, 'status_code': 409, 'detail': 'Already paid'}),
      'a reactivation': () => usage.answer.complete({'status': 'reactivated', 'message': 'ok'}),
      'no answer': () => usage.answer.complete(null),
      'a failure': () => usage.answer.completeError(StateError('failed')),
    };

    for (final MapEntry(key: name, value: answer) in answers.entries) {
      testWidgets('does nothing with $name', (tester) async {
        final checkout = await tap(tester);
        usage.clearUserData();
        answer();
        expect(await checkout, PaywallCheckoutOutcome.accountLeft);
        await tester.pump();
        expect(shown, isEmpty);
        expect(opened, isEmpty);
        expect(usage.reads, 0);
        expect(find.byType(PaymentWebViewPage), findsNothing);
      });
    }

    for (final status in ['reactivated', 'use_google_play']) {
      testWidgets('leaving during the $status plan refresh discards the result', (tester) async {
        final checkout = await tap(tester);
        usage.onRead = usage.clearUserData;
        usage.answer.complete(status == 'reactivated' ? {'status': status} : {'error': true, 'code': status});
        expect(await checkout, PaywallCheckoutOutcome.accountLeft);
        expect(usage.reads, 1);
      });
    }

    for (final stage in ['subscription', 'plans']) {
      testWidgets('leaving during the Stripe $stage refresh discards the purchase', (tester) async {
        final web = WebViewPlatform.instance;
        WebViewPlatform.instance = _WebView();
        Env.overrideApiBaseUrl('http://127.0.0.1:1/');
        addTearDown(() {
          Env.clearApiBaseUrlOverrideForTesting();
          if (web != null) WebViewPlatform.instance = web;
        });
        final checkout = await tap(tester);
        if (stage == 'subscription') {
          usage.onRead = usage.clearUserData;
        } else {
          usage.onPlans = usage.clearUserData;
        }
        usage.answer.complete({'url': 'https://pay.test/old', 'session_id': 'old'});
        await tester.pump();
        await tester.pump(const Duration(seconds: 1));
        Navigator.of(tester.element(find.byType(PaymentWebViewPage))).pop(true);
        expect(await checkout, PaywallCheckoutOutcome.accountLeft);
        expect(usage.plans, stage == 'plans' ? 1 : 0);
        await tester.pump(const Duration(seconds: 1));
      });
    }

    for (final paid in [true, false]) {
      testWidgets('does nothing when the checkout page closes, paid: $paid', (tester) async {
        final web = WebViewPlatform.instance;
        WebViewPlatform.instance = _WebView();
        Env.overrideApiBaseUrl('http://127.0.0.1:1/');
        addTearDown(() {
          Env.clearApiBaseUrlOverrideForTesting();
          if (web != null) WebViewPlatform.instance = web;
        });
        final checkout = await tap(tester);
        usage.answer.complete({'url': 'https://pay.test/old', 'session_id': 'old'});
        await tester.pump();
        await tester.pump(const Duration(seconds: 1));
        final page = tester.element(find.byType(PaymentWebViewPage));
        usage.clearUserData();
        Navigator.of(page).pop(paid);
        expect(await checkout, PaywallCheckoutOutcome.accountLeft);
        await tester.pump(const Duration(seconds: 1));
        expect(shown, isEmpty);
        expect(usage.reads, 0);
      });
    }

    for (final outcome in PlayPurchaseOutcome.values) {
      testWidgets('does nothing with a Google Play purchase that is ${outcome.name}', (tester) async {
        final checkout = await tap(tester, play: true);
        usage.clearUserData();
        usage.purchase.complete(PlayPurchaseResult(outcome));
        expect(await checkout, PaywallCheckoutOutcome.accountLeft);
        await tester.pump();
        expect(shown, isEmpty);
        expect(usage.reads, 0);
      });
    }

    testWidgets('reports no Google Play purchase when it leaves during the plan read after it', (tester) async {
      final checkout = await tap(tester, play: true);
      usage.onRead = usage.clearUserData;
      usage.purchase.complete(const PlayPurchaseResult(PlayPurchaseOutcome.purchased));
      expect(await checkout, PaywallCheckoutOutcome.accountLeft);
      expect(usage.reads, 1);
      expect(shown, isEmpty);
    });

    testWidgets('does not ask the next one to try again', (tester) async {
      usage = _Usage();
      addTearDown(usage.dispose);
      const price = PaywallPrice(priceId: 'price', interval: 'year', amountMinor: 26991, currency: 'usd');
      await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
        value: usage,
        child: const MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: OutlinePaywallPage(
            source: 'test',
            offer: PaywallOffer(tierId: 'unlimited_v2', monthly: null, yearly: price),
          ),
        ),
      ));
      await tester.tap(find.byKey(const Key('outline_paywall_cta')));
      await tester.pump();
      usage.clearUserData();
      usage.answer.complete({'status': 'reactivated'});
      await tester.pump();
      await tester.pump();
      expect(find.byKey(const Key('outline_paywall_cta')), findsOneWidget);
      expect(find.byKey(const Key('outline_paywall_notice')), findsNothing);
    });

    testWidgets('while it stays, a refusal is shown', (tester) async {
      final checkout = await tap(tester);
      usage.answer.complete({'error': true, 'status_code': 409, 'detail': 'Already paid'});
      expect(await checkout, PaywallCheckoutOutcome.failed);
      expect(shown, hasLength(1));
      await tester.pump(const Duration(seconds: 10));
    });
  });
}
