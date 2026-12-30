// `superwall_paywall` on POST /v1/payments/checkout-session: true only for a checkout a Superwall
// paywall started (its purchase controller on iOS, its custom buy actions on Android), false from
// every other opener. The Checkout session that purchase opened goes with its transaction id.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:superwallkit_flutter/superwallkit_flutter.dart' as sw;
// The pinned webview_flutter plugin provides its public testing interface.
// ignore: depend_on_referenced_packages
import 'package:webview_flutter_platform_interface/webview_flutter_platform_interface.dart';

import 'package:omi/backend/http/api/payment.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/superwall_paywall_page.dart';
import 'package:omi/pages/settings/payment_webview_page.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/billing/superwall_service.dart';
import 'package:omi/utils/platform/platform_manager.dart';

const _offer = PaywallOffer(
  tierId: 'unlimited_v2',
  monthly: PaywallPrice(priceId: 'price_month', interval: 'month', amountMinor: 2999, currency: 'usd'),
  yearly: PaywallPrice(priceId: 'price_year', interval: 'year', amountMinor: 26991, currency: 'usd'),
);

/// Records what each checkout request said and answers with a Stripe Checkout session.
class _Usage extends UsageProvider {
  final markers = <bool>[];
  final quotes = <(String, String?, int?, String?)>[];
  bool catalogLoads = true;

  @override
  Future<void> fetchSubscription({bool fresh = false}) async {}

  @override
  Future<void> loadAvailablePlans() => catalogLoads ? Future.value() : Completer<void>().future;

  @override
  Future<Map<String, dynamic>?> createUserCheckoutSession({
    required String priceId,
    String? promotionCode,
    int? trialDays,
    String? currency,
    bool superwallPaywall = false,
  }) async {
    markers.add(superwallPaywall);
    quotes.add((priceId, currency, trialDays, promotionCode));
    return {'url': 'https://checkout.stripe.com/c/pay/cs_test_1', 'session_id': 'cs_test_1'};
  }
}

_Usage _usage() => _Usage()
  ..debugSetSubscription(
    UserSubscriptionResponse(
      trialEligible: true,
      subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 18000,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
      showSubscriptionUi: true,
    ),
  );

class _WebView extends WebViewPlatform {
  late _Navigation navigation;

  @override
  PlatformWebViewController createPlatformWebViewController(PlatformWebViewControllerCreationParams params) =>
      _Controller(params);

  @override
  PlatformNavigationDelegate createPlatformNavigationDelegate(PlatformNavigationDelegateCreationParams params) =>
      navigation = _Navigation(params);

  @override
  PlatformWebViewWidget createPlatformWebViewWidget(PlatformWebViewWidgetCreationParams params) => _View(params);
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

class _View extends PlatformWebViewWidget {
  _View(super.params) : super.implementation();

  @override
  Widget build(BuildContext context) => const SizedBox.expand();
}

class _Navigation extends PlatformNavigationDelegate {
  _Navigation(super.params) : super.implementation();

  late NavigationRequestCallback navigate;

  @override
  Future<void> setOnPageStarted(PageEventCallback callback) async {}

  @override
  Future<void> setOnPageFinished(PageEventCallback callback) async {}

  @override
  Future<void> setOnProgress(ProgressCallback callback) async {}

  @override
  Future<void> setOnWebResourceError(WebResourceErrorCallback callback) async {}

  @override
  Future<void> setOnHttpError(void Function(HttpResponseError error) callback) async {}

  @override
  Future<void> setOnNavigationRequest(NavigationRequestCallback callback) async => navigate = callback;
}

Future<void> _settle(WidgetTester tester) async {
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 400));
}

/// The Superwall page as the router builds it, with the shipped checkout behind it.
const _custom = 'custom_test_id';
const _entry = {
  'placement': 'omi_onboarding_paywall',
  'paywall': 'offer-screen',
  'experiment': 101,
  'variant': 202,
  'price_id': 'price_year',
  'interval': 'year',
  'currency': 'usd',
  'amount_minor': 26991,
  'trial_days': 3,
};

Future<void> _pumpSuperwallPage(
  WidgetTester tester,
  _Usage usage, {
  Future<Object?> Function(String?)? read,
  List<String>? products,
}) async {
  late SuperwallPaywallCallbacks callbacks;
  await tester.pumpWidget(
    ChangeNotifierProvider<UsageProvider>.value(
      value: usage,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: SuperwallPaywallPage(
          source: 'onboarding',
          offer: _offer,
          readProducts: read,
          prepare: (_) async => true,
          paywall: (given) {
            callbacks = given;
            return const Text('superwall paywall');
          },
        ),
      ),
    ),
  );
  await _settle(tester);
  if (products != null && Theme.of(tester.element(find.text('superwall paywall'))).platform == TargetPlatform.iOS) {
    expect(callbacks.params['omi_custom_product_id'], _custom);
    expect(callbacks.params['omi_custom_trial_days'], 3);
    expect(callbacks.params['omi_custom_interval'], 'year');
  }
  callbacks.onPresent(101, 202, paywall: 'offer-screen', products: products);
  await tester.pump();
}

void main() {
  const uuid = 'F0B37B0B-D322-4E1B-A586-31B820EFB144';
  late _WebView webView;
  late List<(String, String?)> reported;
  late Future<void> Function(String, {String? sessionId}) shipped;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    Env.overrideApiBaseUrl('http://127.0.0.1:1/');
    PlatformManager.initializeForLocalHarness();
    WebViewPlatform.instance = webView = _WebView();
    reported = [];
    shipped = SuperwallPurchases.report;
    SuperwallPurchases.report = (id, {sessionId}) async => reported.add((id, sessionId));
  });

  tearDown(() {
    SuperwallPurchases.completed(null);
    SuperwallPurchases.report = shipped;
    Env.clearApiBaseUrlOverrideForTesting();
  });

  Future<void> finishCheckout(WidgetTester tester, String outcome) async {
    webView.navigation.navigate(NavigationRequest(url: '${Env.apiBaseUrl}v1/payments/$outcome', isMainFrame: true));
    await _settle(tester);
  }

  group('remote iOS custom-store products', () {
    Object payload(Map entry) => {
          'ios_custom_products': {_custom: entry}
        };

    testWidgets('a new id uses the approved trial and catalog price in the real checkout path', (tester) async {
      final usage = _usage();
      await _pumpSuperwallPage(tester, usage, products: [_custom], read: (_) async => payload(_entry));
      final purchase = SuperwallPurchases.purchase(_custom);
      await _settle(tester);
      expect(usage.quotes, [('price_year', 'usd', 3, null)]);
      expect(usage.markers, [true]);
      expect(find.byType(PaymentWebViewPage), findsOneWidget);
      await finishCheckout(tester, 'success');
      expect(await purchase, isA<sw.PurchaseResultPurchased>());
      SuperwallPurchases.completed(uuid);
      await tester.pump();
      expect(reported, [(uuid, 'cs_test_1')]);
      await tester.pump(const Duration(seconds: 9));
      await tester.pumpAndSettle();
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

    testWidgets('missing or mismatched terms cannot fall back to an ordinary plan', (tester) async {
      final usage = _usage();
      Object? answer = payload(_entry);
      await _pumpSuperwallPage(tester, usage,
          products: [_custom, SuperwallPurchases.yearlyProduct], read: (_) async => answer);
      answer = null;
      expect(await SuperwallPurchases.purchase(_custom), isA<sw.PurchaseResultFailed>());
      for (final change in {
        'paywall': 'other',
        'placement': 'omi_paywall',
        'experiment': 1,
        'variant': 0,
        'price_id': 'other',
        'amount_minor': 1,
        'currency': 'eur',
        'interval': 'month',
        'trial_days': 0,
      }.entries) {
        answer = payload({..._entry, change.key: change.value});
        expect(await SuperwallPurchases.purchase(_custom), isA<sw.PurchaseResultFailed>(), reason: change.key);
      }
      answer = payload(_entry);
      expect(await SuperwallPurchases.purchase(SuperwallPurchases.yearlyProduct), isA<sw.PurchaseResultFailed>());
      expect(usage.quotes, isEmpty);
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

    testWidgets('Android refuses even a configured id', (tester) async {
      final usage = _usage();
      await _pumpSuperwallPage(tester, usage, products: [_custom], read: (_) async => payload(_entry));
      expect(await SuperwallPurchases.purchase(_custom), isA<sw.PurchaseResultFailed>());
      expect(usage.quotes, isEmpty);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('a changed or invalid trial never opens checkout', (tester) async {
      final usage = _usage();
      Object? answer = payload(_entry);
      await _pumpSuperwallPage(tester, usage, products: [_custom], read: (_) async => answer);
      for (final changed in [7, 31, '3']) {
        answer = payload({..._entry, 'trial_days': changed});
        expect(await SuperwallPurchases.purchase(_custom), isA<sw.PurchaseResultFailed>());
      }
      expect(usage.quotes, isEmpty);
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

    testWidgets('a second tap or a change of account while loading never starts checkout', (tester) async {
      final usage = _usage();
      final pending = Completer<Object?>();
      var initial = true;
      await _pumpSuperwallPage(tester, usage,
          products: [_custom], read: (_) async => initial ? payload(_entry) : pending.future);
      initial = false;
      final purchase = SuperwallPurchases.purchase(_custom);
      expect(await SuperwallPurchases.purchase(_custom), isA<sw.PurchaseResultFailed>());
      usage.clearUserData();
      pending.complete(payload(_entry));
      expect(await purchase, isA<sw.PurchaseResultFailed>());
      expect(usage.quotes, isEmpty);
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));
  });

  testWidgets('the purchase controller starts a checkout marked true and reports its session with the transaction', (
    tester,
  ) async {
    final usage = _usage();
    await _pumpSuperwallPage(tester, usage);
    final purchase = SuperwallPurchases.purchase(SuperwallPurchases.yearlyProduct);
    await _settle(tester);
    expect(find.byType(PaymentWebViewPage), findsOneWidget);
    expect(usage.markers, [true]);

    await finishCheckout(tester, 'success');
    expect(await purchase, isA<sw.PurchaseResultPurchased>());
    SuperwallPurchases.completed(uuid);
    await tester.pump();
    expect(reported, [(uuid, 'cs_test_1')]);
    await tester.pump(const Duration(seconds: 9));
    await tester.pumpAndSettle();
  });

  testWidgets('a Superwall checkout the reader leaves is still marked true and keeps no session', (tester) async {
    final usage = _usage();
    await _pumpSuperwallPage(tester, usage);
    final purchase = SuperwallPurchases.purchase(SuperwallPurchases.monthlyProduct);
    await _settle(tester);
    expect(usage.markers, [true]);
    await finishCheckout(tester, 'cancel');
    expect(await purchase, isA<sw.PurchaseResultCancelled>());
    SuperwallPurchases.completed(uuid);
    await tester.pump();
    expect(reported, [(uuid, null)]);
  });

  testWidgets(
    'iOS keeps the embedded Superwall view onstage while checkout covers it, including on retry',
    (tester) async {
      final usage = _usage();
      await _pumpSuperwallPage(tester, usage);
      final paywall = find.text('superwall paywall');

      for (var attempt = 0; attempt < 2; attempt++) {
        final purchase = SuperwallPurchases.purchase(SuperwallPurchases.monthlyProduct);
        await _settle(tester);
        await tester.pump(const Duration(milliseconds: 600));
        await tester.pump();
        final checkout = find.byType(PaymentWebViewPage);
        final route = ModalRoute.of(tester.element(checkout))!;
        expect(route.animation!.isCompleted, isTrue);
        expect(route.opaque, isFalse);
        // Flutter detaches a platform view on an offstage route. Superwall then loads a new paywall.
        expect(paywall, findsOneWidget);
        expect(paywall.hitTestable(), findsNothing);
        await tester.binding.handlePopRoute();
        await tester.pumpAndSettle();
        expect(await purchase, isA<sw.PurchaseResultCancelled>());
        expect(paywall, findsOneWidget);
      }
      expect(usage.markers, [true, true]);
    },
    variant: TargetPlatformVariant.only(TargetPlatform.iOS),
  );

  testWidgets(
    'iOS keeps the first paywall onstage under the decline paywall the reader closes',
    (tester) async {
      final placements = <String>[];
      SuperwallService.wouldPresentForTesting = (placement) {
        placements.add(placement);
        return true;
      };
      addTearDown(() => SuperwallService.wouldPresentForTesting = null);
      // The decline page stays on its spinner: its own Superwall view is native.
      final usage = _usage()..catalogLoads = false;
      await _pumpSuperwallPage(tester, usage);
      final paywall = find.text('superwall paywall');
      final first = tester.element(paywall);
      final purchase = SuperwallPurchases.purchase(SuperwallPurchases.yearlyProduct);
      await _settle(tester);
      await finishCheckout(tester, 'cancel');
      expect(await purchase, isA<sw.PurchaseResultCancelled>());
      await tester.pump(const Duration(milliseconds: 600));
      await tester.pump();
      expect(placements, [SuperwallService.checkoutAbandonedPlacement]);
      final pages = find.byType(SuperwallPaywallPage);
      // Offstage would drop the first page from this finder, and Superwall would load it again.
      expect(pages, findsNWidgets(2));
      expect(ModalRoute.of(tester.element(pages.last))!.opaque, isFalse);
      expect(paywall.hitTestable(), findsNothing);

      Navigator.of(tester.element(pages.last)).pop(false);
      await tester.pump();
      await tester.pump(const Duration(seconds: 9));
      expect(tester.element(paywall), same(first));
    },
    variant: TargetPlatformVariant.only(TargetPlatform.iOS),
  );

  testWidgets('an Android custom buy action starts a checkout marked true', (tester) async {
    final usage = _usage();
    await _pumpSuperwallPage(tester, usage);
    SuperwallPaywallActions.dispatch(SuperwallPaywallActions.buyMonthly, platformUsesActions: true);
    await _settle(tester);
    expect(find.byType(PaymentWebViewPage), findsOneWidget);
    expect(usage.markers, [true]);
    await finishCheckout(tester, 'cancel');
  });

  testWidgets('a checkout no Superwall paywall started is marked false', (tester) async {
    final usage = _usage();
    await tester.pumpWidget(
      ChangeNotifierProvider<UsageProvider>.value(
        value: usage,
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Builder(
            builder: (context) => Scaffold(
              body: TextButton(
                onPressed: () => PaywallCheckout.start(
                  context,
                  priceId: 'price_year',
                  plan: 'unlimited_v2',
                  interval: 'year',
                  source: 'usage_page',
                ),
                child: const Text('Start checkout'),
              ),
            ),
          ),
        ),
      ),
    );
    await tester.tap(find.text('Start checkout'));
    await _settle(tester);
    expect(find.byType(PaymentWebViewPage), findsOneWidget);
    expect(usage.markers, [false]);
    await finishCheckout(tester, 'cancel');
  });

  test('the checkout request always says whether a Superwall paywall started it', () {
    expect(checkoutSessionBody(priceId: 'price_year'), {'price_id': 'price_year', 'superwall_paywall': false});
    expect(checkoutSessionBody(priceId: 'price_year', trialDays: 7, currency: 'USD', superwallPaywall: true), {
      'price_id': 'price_year',
      'trial_days': 7,
      'currency': 'usd',
      'superwall_paywall': true,
    });
  });

  test('the transaction report carries the session only when there is one', () {
    expect(superwallTransactionBody(uuid), {'custom_transaction_id': uuid});
    expect(superwallTransactionBody(uuid, sessionId: ''), {'custom_transaction_id': uuid});
    expect(superwallTransactionBody(uuid, sessionId: 'cs_test_1'), {
      'custom_transaction_id': uuid,
      'session_id': 'cs_test_1',
    });
  });
}
