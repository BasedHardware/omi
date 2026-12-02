// Verifies native Checkout refreshes backend-owned subscription and allowance state.
// Redirect success never grants an entitlement locally; cancellation preserves state.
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
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/settings/payment_webview_page.dart';
import 'package:omi/pages/settings/widgets/plans_sheet.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/transcription_allowance_cache.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

import '../support/recording_analytics.dart';

const _freeAllowance = TranscriptionAllowanceSnapshot(mode: 'on_device', reason: 'free_plan', remainingSeconds: 600);
const _paidAllowance = TranscriptionAllowanceSnapshot(mode: 'managed', reason: 'paid_plan');

UserSubscriptionResponse _subscription(PlanType plan, TranscriptionAllowanceSnapshot allowance) {
  return UserSubscriptionResponse(
    subscription: Subscription(
      plan: plan,
      status: SubscriptionStatus.active,
      stripeSubscriptionId: plan.isPaid ? 'sub_paid' : null,
      currentPriceId: plan.isPaid ? 'price_unlimited_v2_year' : null,
    ),
    transcriptionSecondsUsed: 0,
    transcriptionSecondsLimit: 0,
    wordsTranscribedUsed: 0,
    wordsTranscribedLimit: 0,
    insightsGainedUsed: 0,
    insightsGainedLimit: 0,
    transcriptionAllowance: allowance,
  );
}

class _Usage extends UsageProvider {
  _Usage({required Future<UserSubscriptionResponse?> Function() subscriptionRequest})
      : super(subscriptionRequest: subscriptionRequest);

  Map<String, dynamic>? checkoutAnswer = {'url': 'https://checkout.stripe.com/session'};
  @override
  Future<void> loadAvailablePlans() async {}

  @override
  Future<Map<String, dynamic>?> createUserCheckoutSession({
    required String priceId,
    String? promotionCode,
    int? trialDays,
    String? currency,
  }) async {
    return checkoutAnswer;
  }
}

class _Harness extends StatefulWidget {
  const _Harness();

  @override
  State<_Harness> createState() => _HarnessState();
}

class _HarnessState extends State<_Harness> with TickerProviderStateMixin {
  late final AnimationController _animation = AnimationController(vsync: this);

  @override
  void dispose() {
    _animation.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return PlansSheet(
      waveController: _animation,
      notesController: _animation,
      arrowController: _animation,
      arrowAnimation: _animation,
      readStorefrontGate: () async => false,
    );
  }
}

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

Future<_Usage> _pumpSheet(
  WidgetTester tester, {
  required _WebView webView,
  required UserSubscriptionResponse refreshedSubscription,
  required void Function() onSubscriptionRequest,
}) async {
  WebViewPlatform.instance = webView;

  // The sheet re-reads the plan when it opens; that read still sees the free plan.
  var opened = false;
  final usage = _Usage(
    subscriptionRequest: () async {
      if (!opened) return _subscription(PlanType.basic, _freeAllowance);
      onSubscriptionRequest();
      return refreshedSubscription;
    },
  );
  addTearDown(usage.dispose);
  usage.debugSetSubscription(_subscription(PlanType.basic, _freeAllowance));
  usage.debugSetAvailablePlans({
    'plans': [
      {
        'id': 'price_unlimited_v2_year',
        'plan_id': 'unlimited_v2',
        'title': 'Unlimited Annual',
        'interval': 'year',
        'unit_amount': 26991,
        'price_string': r'$269.91/yr',
        'is_active': false,
      },
      {
        'id': 'price_unlimited_v2_month',
        'plan_id': 'unlimited_v2',
        'title': 'Unlimited Monthly',
        'interval': 'month',
        'unit_amount': 2999,
        'price_string': r'$29.99/mo',
        'is_active': false,
      },
    ],
  });

  await _renderSheet(tester, usage);
  opened = true;
  await tester.ensureVisible(find.byKey(const ValueKey('plans_sheet_upgrade_button')));
  await tester.tap(find.byKey(const ValueKey('plans_sheet_upgrade_button')));
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 400));
  expect(find.byType(PaymentWebViewPage), findsOneWidget);
  return usage;
}

Future<void> _renderSheet(WidgetTester tester, _Usage usage) async {
  tester.view.physicalSize = const Size(430, 2400);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);

  await tester.pumpWidget(
    ChangeNotifierProvider<UsageProvider>.value(
      value: usage,
      child: const MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: [Locale('en')],
        home: Scaffold(body: _Harness()),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
}

_Usage _usageWithPlans(List<Map<String, dynamic>> plans) {
  final subscription = _subscription(PlanType.basic, _freeAllowance);
  final usage = _Usage(subscriptionRequest: () async => subscription)
    ..debugSetSubscription(subscription)
    ..debugSetAvailablePlans({'plans': plans});
  addTearDown(usage.dispose);
  return usage;
}

void main() {
  late RecordingAnalytics analytics;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    TranscriptionAllowanceCache.clear();
    Env.overrideApiBaseUrl('http://127.0.0.1:1/');
    PlatformManager.initializeForLocalHarness();
    AnalyticsManager.resetForTesting();
    analytics = RecordingAnalytics();
    AnalyticsManager.configure(analytics.adapter);
    await AnalyticsManager.init();
  });

  tearDown(() {
    AnalyticsManager.resetForTesting();
    TranscriptionAllowanceCache.clear();
    Env.clearApiBaseUrlOverrideForTesting();
  });

  testWidgets('empty catalog shows the load error with retry and hides Upgrade', (tester) async {
    await _renderSheet(tester, _usageWithPlans([]));

    expect(tester.takeException(), isNull);
    final error = find.byType(OmiErrorState);
    expect(error, findsOneWidget);
    final l10n = AppLocalizations.of(tester.element(error));
    expect(find.descendant(of: error, matching: find.text(l10n.tryAgain)), findsOneWidget);
    expect(find.byKey(const ValueKey('plans_sheet_upgrade_button')), findsNothing);
  });

  testWidgets('monthly-only catalog hides Upgrade until monthly is selected', (tester) async {
    await _renderSheet(
      tester,
      _usageWithPlans([
        {
          'id': 'price_unlimited_v2_month',
          'plan_id': 'unlimited_v2',
          'title': 'Omi Pro',
          'interval': 'month',
          'unit_amount': 2999,
        },
      ]),
    );
    final upgrade = find.byKey(const ValueKey('plans_sheet_upgrade_button'));
    expect(upgrade, findsNothing);

    // The legacy layout has a fallback card in the yearly position.
    final monthlyCard = find.text('Omi Pro · Monthly').last;
    await tester.ensureVisible(monthlyCard);
    await tester.tap(monthlyCard);
    await tester.pump();
    expect(upgrade, findsOneWidget);
  });

  testWidgets('Stripe session without a URL emits no checkout opening', (tester) async {
    final usage = _usageWithPlans([
      {
        'id': 'price_unlimited_v2_year',
        'plan_id': 'unlimited_v2',
        'title': 'Omi Pro',
        'interval': 'year',
        'unit_amount': 26991,
        'price_string': r'$269.91/yr',
      },
    ])
      ..checkoutAnswer = null;
    await _renderSheet(tester, usage);
    final upgrade = find.byKey(const ValueKey('plans_sheet_upgrade_button'));
    await tester.ensureVisible(upgrade);
    await tester.tap(upgrade);
    await tester.pump();
    expect(find.byType(PaymentWebViewPage), findsNothing);
    expect(analytics.propertiesOf('Checkout Opened'), isEmpty);
  });

  testWidgets('successful checkout refreshes the authoritative subscription and allowance cache', (tester) async {
    final webView = _WebView();
    var subscriptionRequests = 0;
    final usage = await _pumpSheet(
      tester,
      webView: webView,
      refreshedSubscription: _subscription(PlanType.unlimitedV2, _paidAllowance),
      onSubscriptionRequest: () => subscriptionRequests++,
    );

    analytics.expectSingle('Checkout Opened', {
      'plan': 'unlimited_v2',
      'billing_interval': 'year',
      'provider': 'stripe',
    });
    usage.notifyListeners();
    await tester.pump();
    expect(analytics.propertiesOf('Checkout Opened'), hasLength(1));

    webView.navigation.navigate(NavigationRequest(url: '${Env.apiBaseUrl}v1/payments/success', isMainFrame: true));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));

    expect(subscriptionRequests, 1);
    expect(usage.subscription?.subscription.plan, PlanType.unlimitedV2);
    expect(TranscriptionAllowanceCache.current?.mode, TranscriptionAllowanceSnapshot.modeManaged);
    expect(find.byType(PlansSheet), findsOneWidget);
  });

  testWidgets('paywall variants emit once when their Stripe route presents', (tester) async {
    final webView = _WebView();
    WebViewPlatform.instance = webView;
    final usage = _usageWithPlans([]);
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
      value: usage,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        home: Builder(
          builder: (context) => Scaffold(
            body: TextButton(
              onPressed: () => PaywallCheckout.start(
                context,
                priceId: 'price_unlimited_v2_month',
                plan: 'unlimited_v2',
                interval: 'month',
                source: 'onboarding',
              ),
              child: const Text('Start checkout'),
            ),
          ),
        ),
      ),
    ));
    await tester.tap(find.text('Start checkout'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.byType(PaymentWebViewPage), findsOneWidget);
    analytics.expectSingle('Checkout Opened', {
      'plan': 'unlimited_v2',
      'billing_interval': 'month',
      'provider': 'stripe',
      'source': 'onboarding',
    });
    webView.navigation.navigate(NavigationRequest(url: '${Env.apiBaseUrl}v1/payments/cancel', isMainFrame: true));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    expect(analytics.propertiesOf('Checkout Opened'), hasLength(1));
  });

  testWidgets('cancelled checkout neither reports success nor refreshes subscription state', (tester) async {
    final webView = _WebView();
    var subscriptionRequests = 0;
    final usage = await _pumpSheet(
      tester,
      webView: webView,
      refreshedSubscription: _subscription(PlanType.unlimitedV2, _paidAllowance),
      onSubscriptionRequest: () => subscriptionRequests++,
    );
    final l10n = AppLocalizations.of(tester.element(find.byType(PaymentWebViewPage)));

    webView.navigation.navigate(NavigationRequest(url: '${Env.apiBaseUrl}v1/payments/cancel', isMainFrame: true));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));

    expect(subscriptionRequests, 0);
    expect(usage.subscription?.subscription.plan, PlanType.basic);
    expect(TranscriptionAllowanceCache.current?.mode, TranscriptionAllowanceSnapshot.modeOnDevice);
    expect(find.text(l10n.subscriptionSuccessfulCharged), findsNothing);
  });
}
