// Verifies native Checkout refreshes backend-owned subscription and allowance state.
// Redirect success never grants an entitlement locally; cancellation preserves state.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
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
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/pages/paywall/trial_upsell_sheet.dart';
import 'package:omi/pages/settings/payment_webview_page.dart';
import 'package:omi/pages/settings/widgets/plans_sheet.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/transcription_allowance_cache.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

import '../support/recording_analytics.dart';

const _freeAllowance = TranscriptionAllowanceSnapshot(mode: 'on_device', reason: 'free_plan', remainingSeconds: 600);
const _paidAllowance = TranscriptionAllowanceSnapshot(mode: 'managed', reason: 'paid_plan');

UserSubscriptionResponse _subscription(PlanType plan, TranscriptionAllowanceSnapshot allowance, {PaymentIssue? issue}) {
  return UserSubscriptionResponse(
    paymentIssue: issue,
    subscription: Subscription(
      plan: plan,
      status: SubscriptionStatus.active,
      stripeSubscriptionId: plan.isPaid ? 'sub_paid' : null,
      currentPriceId: plan.isPaid ? 'price_unlimited_v2_year' : null,
    ),
    transcriptionSecondsUsed: 0,
    transcriptionSecondsLimit: 0,
    wordsTranscribedUsed: 0,
    insightsGainedUsed: 0,
    transcriptionAllowance: allowance,
  );
}

class _Usage extends UsageProvider {
  _Usage({required Future<UserSubscriptionResponse?> Function() subscriptionRequest})
      : super(subscriptionRequest: subscriptionRequest);

  @override
  Future<void> loadAvailablePlans() async {}

  @override
  Future<Map<String, dynamic>?> createUserCheckoutSession({
    required String priceId,
    String? promotionCode,
    int? trialDays,
    String? currency,
    bool superwallPaywall = false,
  }) async {
    checkoutRequests++;
    await checkoutGate?.future;
    return checkoutAnswer;
  }

  Map<String, dynamic>? checkoutAnswer = {'url': 'https://checkout.stripe.com/session'};
  int checkoutRequests = 0;
  int portalRequests = 0;

  @override
  Future<Map<String, String>?> openCustomerPortal() async {
    portalRequests++;
    return {'url': 'https://billing.stripe.com/test'};
  }

  /// Holds the checkout request open until the test completes it.
  Completer<void>? checkoutGate;
}

class _Harness extends StatefulWidget {
  const _Harness({this.source = 'usage_page'});

  final String source;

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
      analyticsSource: widget.source,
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
  String? openedFrom,
  Map<String, dynamic>? checkoutAnswer,
  Completer<void>? checkoutGate,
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

  if (checkoutAnswer != null) usage.checkoutAnswer = checkoutAnswer;
  usage.checkoutGate = checkoutGate;
  await _renderSheet(tester, usage, openedFrom: openedFrom);

  opened = true;
  await tester.ensureVisible(find.byKey(const ValueKey('plans_sheet_upgrade_button')));
  await tester.tap(find.byKey(const ValueKey('plans_sheet_upgrade_button')));
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 400));
  if (checkoutAnswer == null) {
    expect(find.byType(PaymentWebViewPage), findsOneWidget);
  }
  return usage;
}

Future<void> _renderSheet(
  WidgetTester tester,
  _Usage usage, {
  String? openedFrom,
  AuthenticationProvider? auth,
}) async {
  tester.view.physicalSize = const Size(430, 2400);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);

  await tester.pumpWidget(
    MultiProvider(
      providers: [
        ChangeNotifierProvider<UsageProvider>.value(value: usage),
        if (auth != null) ChangeNotifierProvider<AuthenticationProvider>.value(value: auth),
      ],
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        // A surface outside Settings opens the sheet over its own page ([openedFrom] is its source).
        home: openedFrom == null
            ? const Scaffold(body: _Harness())
            : Scaffold(
                body: Builder(
                  builder: (context) => TextButton(
                    onPressed: () => Navigator.of(context).push(
                      MaterialPageRoute<void>(builder: (_) => Scaffold(body: _Harness(source: openedFrom))),
                    ),
                    child: const Text('home'),
                  ),
                ),
              ),
      ),
    ),
  );
  if (openedFrom != null) {
    await tester.tap(find.text('home'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
  }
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
    expect(find.byKey(const ValueKey('plans_sheet_terms')), findsNothing);
    expect(find.byKey(const ValueKey('plans_sheet_privacy')), findsNothing);
  });

  testWidgets('free purchase links launch the existing legal URLs without starting checkout', (tester) async {
    final auth = AuthenticationProvider(initializeListeners: false);
    addTearDown(auth.dispose);
    final usage = _usageWithPlans([
      {
        'id': 'price_unlimited_v2_year',
        'plan_id': 'unlimited_v2',
        'title': 'Omi Pro',
        'interval': 'year',
        'unit_amount': 26991,
      },
    ]);
    const launcher = MethodChannel('plugins.flutter.io/url_launcher');
    final messenger = tester.binding.defaultBinaryMessenger;
    final launches = <MethodCall>[];
    messenger.setMockMethodCallHandler(launcher, (call) async {
      launches.add(call);
      return true;
    });
    addTearDown(() => messenger.setMockMethodCallHandler(launcher, null));

    await _renderSheet(tester, usage, auth: auth);
    final l10n = AppLocalizations.of(tester.element(find.byType(PlansSheet)));
    final links = [
      ('plans_sheet_terms', l10n.termsOfUse, 'https://www.omi.me/pages/terms-of-service'),
      ('plans_sheet_privacy', l10n.privacyPolicy, 'https://www.omi.me/pages/privacy'),
    ];
    for (final (key, label, url) in [...links, links.first]) {
      final link = find.byKey(ValueKey(key));
      expect(find.descendant(of: link, matching: find.text(label)), findsOneWidget);
      await tester.ensureVisible(link);
      await tester.tap(link);
      await tester.pump();
      expect(launches.last.method, 'launch');
      expect(launches.last.arguments['url'], url);
      expect(launches.last.arguments['useSafariVC'], isTrue);
    }
    expect(launches, hasLength(3));
    expect(usage.checkoutRequests, 0);
    expect(analytics.propertiesOf('Checkout Opened'), isEmpty);
    expect(find.byType(PaymentWebViewPage), findsNothing);
    expect(find.byType(PlansSheet), findsOneWidget);
    expect(usage.subscription?.subscription.plan, PlanType.basic);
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
    expect(find.byKey(const ValueKey('plans_sheet_terms')), findsNothing);
    expect(find.byKey(const ValueKey('plans_sheet_privacy')), findsNothing);
  });

  testWidgets('known declined charge opens only the portal and refreshes the plan after returning', (tester) async {
    WebViewPlatform.instance = _WebView();
    var response = _subscription(PlanType.basic, _freeAllowance,
        issue:
            const PaymentIssue(status: 'past_due', plan: PlanType.unlimitedV2, kind: PaymentIssue.trialChargeDeclined));
    final usage = _Usage(subscriptionRequest: () async => response)..debugSetSubscription(response);
    addTearDown(usage.dispose);
    await _renderSheet(tester, usage, openedFrom: 'held_audio');
    expect(find.byKey(const ValueKey('plans_sheet_upgrade_button')), findsNothing);
    expect(find.text('Your Omi plan did not start. Update your card to turn it on.'), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('payment_issue_row')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    expect(usage.portalRequests, 1);
    expect(tester.widget<PaymentWebViewPage>(find.byType(PaymentWebViewPage)).checkoutUrl,
        'https://billing.stripe.com/test');
    response = _subscription(PlanType.unlimitedV2, _paidAllowance);
    await tester.tap(find.byType(OmiBackButton));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    expect(usage.subscription?.subscription.plan, PlanType.unlimitedV2);
    expect(find.byKey(const ValueKey('payment_issue_row')), findsNothing);
    expect(usage.checkoutRequests, 0);
    expect(analytics.propertiesOf('Checkout Opened'), isEmpty);
    expect(analytics.propertiesOf('Upgrade Succeeded'), isEmpty);
  });

  for (final (status, state) in [
    for (final status in [400, 409])
      for (final state in ['paid', 'unpaid', 'basic']) (status, state)
  ]) {
    testWidgets('plans recheck a $status and follow the confirmed $state state', (tester) async {
      var reads = 0;
      final usage = await _pumpSheet(
        tester,
        webView: _WebView(),
        refreshedSubscription: state == 'paid'
            ? _subscription(PlanType.unlimitedV2, _paidAllowance)
            : _subscription(PlanType.basic, _freeAllowance,
                issue: state == 'unpaid' ? const PaymentIssue(status: 'unpaid', plan: PlanType.unlimitedV2) : null),
        onSubscriptionRequest: () => reads++,
        openedFrom: 'usage_page',
        checkoutAnswer: {'error': true, 'status_code': status, 'detail': 'Try again'},
      );
      await tester.pump(const Duration(milliseconds: 400));
      expect(reads, 1);
      expect(usage.checkoutRequests, 1);
      expect(usage.portalRequests, 0);
      expect(find.byType(PlansSheet), state == 'paid' ? findsNothing : findsOneWidget);
      expect(find.byKey(const ValueKey('payment_issue_row')), state == 'unpaid' ? findsOneWidget : findsNothing);
      expect(
          find.byKey(const ValueKey('plans_sheet_upgrade_button')), state == 'basic' ? findsOneWidget : findsNothing);
      expect(analytics.propertiesOf('Upgrade Succeeded'), isEmpty);
    });
  }

  for (final (days, answer) in <(int, Map<String, dynamic>)>[
    for (final days in [7, 30])
      for (final answer in [
        {'error': true, 'status_code': 400, 'code': 'trial_unavailable'},
        {'error': true, 'status_code': 409, 'detail': 'You already have a subscription.'},
      ])
        (days, answer)
  ]) {
    testWidgets('$days-day trial ${answer['status_code']} closes the offer if the server now confirms Pro',
        (tester) async {
      var reads = 0;
      final usage = _Usage(subscriptionRequest: () async {
        reads++;
        return _subscription(PlanType.unlimitedV2, _paidAllowance);
      })
        ..debugSetSubscription(_subscription(PlanType.basic, _freeAllowance).withTrialEligible(true))
        ..checkoutAnswer = answer;
      addTearDown(usage.dispose);
      const offer = PaywallOffer(
        tierId: 'unlimited_v2',
        yearly: PaywallPrice(priceId: 'y', interval: 'year', amountMinor: 26991, currency: 'usd'),
        monthly: PaywallPrice(priceId: 'm', interval: 'month', amountMinor: 2999, currency: 'usd'),
      );
      bool? purchased;
      await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
        value: usage,
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: const [Locale('en')],
          home: Builder(
              builder: (context) => TextButton(
                    onPressed: () async {
                      purchased = await Navigator.of(context).push<bool>(MaterialPageRoute(
                        builder: (_) => days == 7
                            ? TrialPaywallPage(source: 'onboarding', offer: offer, now: DateTime(2026, 12, 23))
                            : Scaffold(
                                body: TrialUpsellContent(offer: offer, price: offer.yearly!, source: 'onboarding')),
                      ));
                    },
                    child: const Text('Open trial'),
                  )),
        ),
      ));
      await tester.tap(find.text('Open trial'));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(Key(days == 7 ? 'trial_paywall_cta' : 'trial_upsell_claim')));
      await tester.pumpAndSettle();
      expect(usage.checkoutRequests, 1);
      expect(reads, 1);
      expect(usage.subscription?.subscription.plan.isPaid, isTrue);
      expect(purchased, isFalse, reason: 'access was already active');
      expect(find.text('Open trial'), findsOneWidget);
      expect(find.byType(PaymentWebViewPage), findsNothing);
      expect(analytics.propertiesOf('Checkout Opened'), isEmpty);
      expect(analytics.propertiesOf('Upgrade Succeeded'), isEmpty);
    });
  }

  testWidgets('a coded Google Play 409 shows the server message and is never a plan recheck', (tester) async {
    const playMessage = 'Subscribe through Google Play in the latest version of Omi.';
    final messages = <String>[];
    var reads = 0;
    final usage = _Usage(subscriptionRequest: () async {
      reads++;
      expect(messages, [playMessage], reason: 'the reader is told before the plan is read again');
      return _subscription(PlanType.unlimitedV2, _paidAllowance);
    })
      ..debugSetSubscription(_subscription(PlanType.basic, _freeAllowance).withTrialEligible(true))
      ..checkoutAnswer = {'error': true, 'status_code': 409, 'code': 'use_google_play', 'detail': playMessage};
    addTearDown(usage.dispose);
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
      value: usage,
      child: const MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        home: Scaffold(body: Text('offer')),
      ),
    ));
    final outcome = await PaywallCheckout.start(
      tester.element(find.text('offer')),
      priceId: 'y',
      plan: 'unlimited_v2',
      interval: 'year',
      source: 'onboarding',
      trialDays: 7,
      surface: messages.add,
    );
    expect(outcome, PaywallCheckoutOutcome.failed);
    expect(messages, [playMessage]);
    expect(reads, 1);
  });

  for (final reason in ['Basic', 'failed read', 'timeout', 'account changed']) {
    testWidgets('trial refusal never grants access on $reason', (tester) async {
      final read = Completer<UserSubscriptionResponse?>();
      final basic = _subscription(PlanType.basic, _freeAllowance);
      final pro = _subscription(PlanType.unlimitedV2, _paidAllowance);
      var reads = 0;
      final usage = _Usage(subscriptionRequest: () {
        reads++;
        return read.future;
      })
        ..debugSetSubscription(basic.withTrialEligible(true))
        ..checkoutAnswer = {'error': true, 'status_code': 400, 'detail': 'Trial unavailable'};
      addTearDown(usage.dispose);
      await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
        value: usage,
        child: const MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          home: Scaffold(body: Text('offer')),
        ),
      ));
      final messages = <String>[];
      final result = PaywallCheckout.start(
        tester.element(find.text('offer')),
        priceId: 'y',
        plan: 'unlimited_v2',
        interval: 'year',
        trialDays: 7,
        source: 'onboarding',
        surface: messages.add,
      );
      await tester.pump();
      expect(reads, 1);
      if (reason == 'account changed') usage.clearUserData();
      if (reason != 'Basic') usage.debugSetSubscription(pro);
      if (reason == 'timeout') await tester.pump(const Duration(seconds: 5));
      read.complete(reason == 'Basic' ? basic : null);
      await tester.pump();
      expect(await result,
          reason == 'account changed' ? PaywallCheckoutOutcome.accountLeft : PaywallCheckoutOutcome.failed);
      expect(usage.checkoutRequests, 1);
      expect(messages, reason == 'account changed' ? isEmpty : ['Trial unavailable']);
      expect(analytics.propertiesOf('Upgrade Succeeded'), isEmpty);
    });
  }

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
    expect(find.byType(PlansSheet), findsOneWidget, reason: 'Settings keeps its plans open');
  });

  // Home's free-minutes row makes one offer: leaving its checkout, or a checkout that cannot start,
  // goes back to Home instead of leaving the plans open to ask again.
  testWidgets('opened from the free-minutes row: the checkout stays open for a card fix, leaving it returns to Home',
      (tester) async {
    final webView = _WebView();
    var subscriptionRequests = 0;
    final usage = await _pumpSheet(
      tester,
      webView: webView,
      refreshedSubscription: _subscription(PlanType.unlimitedV2, _paidAllowance),
      onSubscriptionRequest: () => subscriptionRequests++,
      openedFrom: 'free_minutes_warning',
    );

    analytics.expectSingle('Checkout Opened', {
      'source': 'free_minutes_warning',
      'plan': 'unlimited_v2',
      'billing_interval': 'year',
      'provider': 'stripe',
    });

    // A declined card is answered inside Stripe's page: nothing navigates, the checkout stays.
    await tester.pump(const Duration(seconds: 5));
    expect(find.byType(PaymentWebViewPage), findsOneWidget);

    webView.navigation.navigate(NavigationRequest(url: '${Env.apiBaseUrl}v1/payments/cancel', isMainFrame: true));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    await tester.pump(const Duration(milliseconds: 400));

    expect(find.byType(PaymentWebViewPage), findsNothing);
    expect(find.byType(PlansSheet), findsNothing);
    expect(find.text('home'), findsOneWidget);
    expect(analytics.propertiesOf('Checkout Opened'), hasLength(1));
    expect(subscriptionRequests, 0);
    expect(usage.subscription?.subscription.plan, PlanType.basic);
  });

  testWidgets('opened from the free-minutes row: a checkout that cannot start says why and returns to Home',
      (tester) async {
    await _pumpSheet(
      tester,
      webView: _WebView(),
      refreshedSubscription: _subscription(PlanType.basic, _freeAllowance),
      onSubscriptionRequest: () {},
      openedFrom: 'free_minutes_warning',
      checkoutAnswer: {'error': true, 'status_code': 402, 'detail': 'Your card was declined.'},
    );
    await tester.pump(const Duration(milliseconds: 400));

    expect(find.byType(PaymentWebViewPage), findsNothing);
    expect(find.byType(PlansSheet), findsNothing);
    expect(find.text('home'), findsOneWidget);
    expect(find.text('Your card was declined.'), findsOneWidget, reason: 'the reason is still said');
    expect(analytics.propertiesOf('Checkout Opened'), isEmpty);
  });

  // The answer can come late. It closes the plans it belongs to and nothing else.
  testWidgets('opened from the free-minutes row: a late failure closes the plans, not the page opened over them',
      (tester) async {
    final gate = Completer<void>();
    await _pumpSheet(
      tester,
      webView: _WebView(),
      refreshedSubscription: _subscription(PlanType.basic, _freeAllowance),
      onSubscriptionRequest: () {},
      openedFrom: 'free_minutes_warning',
      checkoutAnswer: {'error': true, 'status_code': 402, 'detail': 'Your card was declined.'},
      checkoutGate: gate,
    );
    expect(find.byType(PlansSheet), findsOneWidget, reason: 'the checkout is still starting');

    // The reader opens the code entry while the checkout request is out.
    final navigator = Navigator.of(tester.element(find.byType(PlansSheet)));
    unawaited(navigator.push(MaterialPageRoute<void>(builder: (_) => const Scaffold(body: Text('code entry')))));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text('code entry'), findsOneWidget);

    gate.complete();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text('code entry'), findsOneWidget, reason: 'the page on top is not the one that failed');
    expect(find.byType(PlansSheet, skipOffstage: false), findsNothing, reason: 'no paid button left under it');

    navigator.pop();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text('home'), findsOneWidget);
    expect(find.byType(PlansSheet), findsNothing);
  });

  testWidgets('opened from the free-minutes row: a late failure after the plans were closed closes nothing more',
      (tester) async {
    final gate = Completer<void>();
    await _pumpSheet(
      tester,
      webView: _WebView(),
      refreshedSubscription: _subscription(PlanType.basic, _freeAllowance),
      onSubscriptionRequest: () {},
      openedFrom: 'free_minutes_warning',
      checkoutAnswer: {'error': true, 'status_code': 402, 'detail': 'Your card was declined.'},
      checkoutGate: gate,
    );
    final navigator = Navigator.of(tester.element(find.byType(PlansSheet)));
    navigator.pop();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text('home'), findsOneWidget);
    // Another page is opened from Home before the answer arrives.
    unawaited(navigator.push(MaterialPageRoute<void>(builder: (_) => const Scaffold(body: Text('elsewhere')))));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));

    gate.complete();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text('elsewhere'), findsOneWidget, reason: 'the late answer pops nothing');
    expect(tester.takeException(), isNull);
  });

  testWidgets('opened from Settings: a checkout that cannot start keeps the plans open', (tester) async {
    await _pumpSheet(
      tester,
      webView: _WebView(),
      refreshedSubscription: _subscription(PlanType.basic, _freeAllowance),
      onSubscriptionRequest: () {},
      openedFrom: 'usage_page',
      checkoutAnswer: {'error': true, 'status_code': 402, 'detail': 'Your card was declined.'},
    );
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.byType(PlansSheet), findsOneWidget);
  });
}
