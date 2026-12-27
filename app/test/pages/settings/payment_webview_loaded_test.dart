import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
// The pinned webview_flutter plugin provides its public testing interface.
// ignore: depend_on_referenced_packages
import 'package:webview_flutter_platform_interface/webview_flutter_platform_interface.dart';

import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/user_usage.dart';
import 'package:omi/pages/settings/usage_page.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/payment_webview_page.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/experiments/stripe_plan_portal_gate.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../../helpers/render_shells.dart';

class _WebView extends WebViewPlatform {
  late _Navigation navigation;
  final requests = <Uri>[];

  @override
  PlatformWebViewController createPlatformWebViewController(PlatformWebViewControllerCreationParams params) =>
      _Controller(params, requests);

  @override
  PlatformNavigationDelegate createPlatformNavigationDelegate(PlatformNavigationDelegateCreationParams params) =>
      navigation = _Navigation(params);

  @override
  PlatformWebViewWidget createPlatformWebViewWidget(PlatformWebViewWidgetCreationParams params) => _View(params);
}

class _Controller extends PlatformWebViewController {
  final List<Uri> requests;
  _Controller(super.params, this.requests) : super.implementation();
  @override
  Future<void> setJavaScriptMode(JavaScriptMode mode) async {}
  @override
  Future<void> setPlatformNavigationDelegate(PlatformNavigationDelegate handler) async {}
  @override
  Future<void> loadRequest(LoadRequestParams params) async => requests.add(params.uri);
  @override
  Future<String?> currentUrl() async => 'https://billing.stripe.com/portal';
  @override
  Future<void> reload() async {}
}

class _View extends PlatformWebViewWidget {
  _View(super.params) : super.implementation();
  @override
  Widget build(BuildContext context) => const SizedBox.expand();
}

class _Navigation extends PlatformNavigationDelegate {
  _Navigation(super.params) : super.implementation();
  late PageEventCallback finished;
  late WebResourceErrorCallback failed;
  late HttpResponseErrorCallback httpFailed;
  @override
  Future<void> setOnPageStarted(PageEventCallback callback) async {}
  @override
  Future<void> setOnPageFinished(PageEventCallback callback) async => finished = callback;
  @override
  Future<void> setOnProgress(ProgressCallback callback) async {}
  @override
  Future<void> setOnWebResourceError(WebResourceErrorCallback callback) async => failed = callback;
  @override
  Future<void> setOnHttpError(HttpResponseErrorCallback callback) async => httpFailed = callback;
  @override
  Future<void> setOnNavigationRequest(NavigationRequestCallback callback) async {}
}

void main() {
  late _WebView webView;
  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    Env.overrideApiBaseUrl('http://127.0.0.1:1/');
    PlatformManager.initializeForLocalHarness();
    webView = _WebView();
    WebViewPlatform.instance = webView;
  });
  tearDown(Env.clearApiBaseUrlOverrideForTesting);

  Future<void> pump(WidgetTester tester, VoidCallback onLoaded) async {
    final usage = UsageProvider();
    addTearDown(usage.dispose);
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
      value: usage,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        home: PaymentWebViewPage(checkoutUrl: 'https://billing.stripe.com/portal', onLoaded: onLoaded),
      ),
    ));
  }

  testWidgets('portal load is reported once after a real page finishes, never for about:blank', (tester) async {
    var loaded = 0;
    await pump(tester, () => loaded++);
    expect(loaded, 0);
    webView.navigation.finished('about:blank');
    expect(loaded, 0);
    webView.navigation.finished('https://billing.stripe.com/portal');
    webView.navigation.finished('https://billing.stripe.com/portal/payment-methods');
    expect(loaded, 1);
  });

  testWidgets('failed main-frame loads never report portal opened', (tester) async {
    var loaded = 0;
    await pump(tester, () => loaded++);
    webView.navigation.failed(const WebResourceError(errorCode: -1, description: 'offline', isForMainFrame: true));
    webView.navigation.finished('https://billing.stripe.com/portal');
    expect(loaded, 0);
    await tester.pump();
  });

  testWidgets('HTTP failure pages never report portal opened', (tester) async {
    var loaded = 0;
    await pump(tester, () => loaded++);
    webView.navigation.httpFailed(HttpResponseError(
      request: WebResourceRequest(uri: Uri.parse('https://billing.stripe.com/portal')),
    ));
    webView.navigation.finished('https://billing.stripe.com/portal');
    expect(loaded, 0);
  });

  group('Plan & Usage', () {
    const url = 'https://billing.stripe.com/p/session/test';
    final manage = find.byKey(const Key('manage_subscription'));
    final updateCard = find.byKey(const Key('update_payment_method'));
    UserSubscriptionResponse plan({
      PlanType tier = PlanType.unlimitedV2,
      String? id = 'sub_test',
      bool play = false,
      bool playSetup = false,
      bool prepaid = false,
      bool trial = false,
      bool overdue = false,
      String kind = PaymentIssue.renewalDeclined,
      bool visible = true,
    }) =>
        UserSubscriptionResponse(
          subscription: Subscription(
            plan: tier,
            status: SubscriptionStatus.active,
            stripeSubscriptionId: id,
            trialStart: trial ? 1893456000 : null,
            trialEnd: trial ? 1894060800 : null,
            provider: play ? 'play' : null,
            prepaid: prepaid,
          ),
          paymentIssue: overdue ? PaymentIssue(status: 'past_due', plan: PlanType.unlimitedV2, kind: kind) : null,
          playBilling: playSetup
              ? const PlayBillingConfig(
                  productId: 'omi_pro',
                  basePlans: {'monthly': 'month'},
                  trialOfferId: 'trial',
                  obfuscatedAccountId: 'hash',
                )
              : null,
          showSubscriptionUi: visible,
          transcriptionSecondsUsed: 0,
          transcriptionSecondsLimit: 0,
          wordsTranscribedUsed: 0,
          insightsGainedUsed: 0,
        );

    Future<UsageProvider> show(
      WidgetTester tester,
      UserSubscriptionResponse response, {
      Future<Map<String, String>?> Function()? request,
      bool withUsage = true,
      UserSubscriptionResponse Function()? refresh,
    }) async {
      final provider = UsageProvider(
        portalRequest: request ?? () async => {'url': url},
        subscriptionRequest: () async => refresh?.call() ?? response,
      )..debugSetSubscription(response);
      addTearDown(provider.dispose);
      if (withUsage) {
        provider.debugSetUsage(
            'today',
            UsageStats(
              transcriptionSeconds: 3900,
              speechSeconds: 1200,
              wordsTranscribed: 6910,
              insightsGained: 18,
              memoriesCreated: 12,
            ),
            []);
      }
      await pumpRenderApp(tester, const UsagePage(debugSkipFetch: true),
          includeDefaultProviders: false, providers: [ChangeNotifierProvider<UsageProvider>.value(value: provider)]);
      return provider;
    }

    // Stripe's trialing is stored as the paid plan. A lapsed plan reads as Free with no invoice left to pay.
    for (final state in ['active', 'trialing', 'lapsed', 'past_due']) {
      testWidgets('$state opens Stripe directly and refreshes on return', (tester) async {
        final paid = state == 'active' || state == 'trialing';
        final overdue = state == 'past_due';
        final response = plan(
          tier: paid ? PlanType.unlimitedV2 : PlanType.basic,
          trial: state == 'trialing',
          overdue: overdue,
        );
        var refreshes = 0;
        await show(tester, response, refresh: () {
          refreshes++;
          return response;
        });
        final action = overdue ? updateCard : manage;
        final label = overdue ? 'Update payment method' : 'Manage subscription';
        expect(find.descendant(of: action, matching: find.text(label)), findsOneWidget);
        expect(overdue ? manage : updateCard, findsNothing);
        expect(find.textContaining('Cancel'), findsNothing);
        expect(find.text('Plans'), paid ? findsOneWidget : findsNothing);
        expect(find.text('Upgrade'), state == 'lapsed' ? findsOneWidget : findsNothing);
        expect(find.text('Your card was declined'), overdue ? findsOneWidget : findsNothing);
        expect(find.text('Update it to get Omi Pro back'), overdue ? findsOneWidget : findsNothing);
        if (state == 'lapsed') {
          expect(tester.getTopLeft(manage).dy, greaterThan(tester.getBottomLeft(find.text('Upgrade')).dy));
        }
        await captureRenderFrame(tester, 'plan-$state');
        await tester.tap(action);
        await settleRenderFrames(tester, frames: 12);
        expect(webView.requests, [Uri.parse(url)]);
        expect(find.text(overdue ? 'Manage Payment Method' : 'Manage subscription'), findsOneWidget);
        webView.navigation.finished(url);
        await tester.tap(find.descendant(of: find.byType(PaymentWebViewPage), matching: find.byTooltip('Back')));
        await settleRenderFrames(tester, frames: 12);
        expect(refreshes, 1);
        expect(action, findsOneWidget);
      });
    }

    testWidgets('a declined first charge after a trial says the plan did not start', (tester) async {
      await show(tester, plan(tier: PlanType.basic, overdue: true, kind: PaymentIssue.trialChargeDeclined));
      expect(find.text('Your Omi plan did not start. Update your card to turn it on.'), findsOneWidget);
      expect(updateCard, findsOneWidget);
      expect(find.text('Upgrade'), findsNothing);
    });

    testWidgets('a paid declined invoice restores the plan card', (tester) async {
      final usage = await show(tester, plan(tier: PlanType.basic, overdue: true));
      usage.debugSetSubscription(plan());
      await tester.pump();
      expect(updateCard, findsNothing);
      expect(find.text('Your card was declined'), findsNothing);
      expect(manage, findsOneWidget);
    });

    testWidgets('Stripe on a Play build still opens its own portal', (tester) async {
      final usage = await show(tester, plan(tier: PlanType.basic, overdue: true, playSetup: true));
      expect(usage.buysThroughPlay, isTrue);
      expect(updateCard, findsNothing);
      expect(find.text('Your card was declined'), findsNothing);
      await tester.tap(manage);
      await settleRenderFrames(tester, frames: 12);
      expect(webView.requests, [Uri.parse(url)]);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('rollback restores the prior paid-plan entry point', (tester) async {
      StripePlanPortalGate.readFlag = (key) => key == 'mobile-stripe-plan-portal-off';
      addTearDown(() => StripePlanPortalGate.readFlag = null);
      await show(tester, plan());
      expect(manage, findsNothing);
      expect(find.text('Manage Plan'), findsOneWidget);
    });

    testWidgets('rollback restores the prior card after a declined charge', (tester) async {
      StripePlanPortalGate.readFlag = (key) => key == 'mobile-stripe-plan-portal-off';
      addTearDown(() => StripePlanPortalGate.readFlag = null);
      await show(tester, plan(tier: PlanType.basic, overdue: true));
      expect(updateCard, findsNothing);
      expect(manage, findsNothing);
      expect(find.text('Upgrade'), findsOneWidget);
    });

    testWidgets('Play, prepaid, grants, hidden plans and free accounts do not route to Stripe', (tester) async {
      final usage = await show(tester, plan(play: true));
      expect(find.text('Manage Plan'), findsOneWidget);
      expect(manage, findsNothing);
      for (final other in [
        plan(prepaid: true),
        plan(id: 'pi_grant'),
        plan(id: null),
        plan(visible: false),
        plan(id: null, tier: PlanType.basic)
      ]) {
        usage.debugSetSubscription(other);
        await tester.pump();
        expect(manage, findsNothing);
        expect(updateCard, findsNothing);
      }
      expect(find.text('Upgrade'), findsOneWidget);
    });

    testWidgets('no usage yet, request fails, retry gets a fresh session', (tester) async {
      var attempts = 0;
      await show(tester, plan(tier: PlanType.basic, overdue: true), withUsage: false, request: () async {
        if (++attempts == 1) throw Exception('offline');
        return {'url': url};
      });
      await tester.tap(updateCard);
      await settleRenderFrames(tester, frames: 12);
      expect(updateCard, findsOneWidget);
      expect(find.text('Could not open payment settings. Please try again.'), findsOneWidget);
      await captureRenderFrame(tester, 'plan-retry');
      await tester.tap(find.text('Try Again'));
      await settleRenderFrames(tester, frames: 12);
      expect(attempts, 2);
      expect(webView.requests, [Uri.parse(url)]);
    });

    testWidgets('missing or non-Stripe session never launches, action stays available', (tester) async {
      final answers = <Map<String, String>?>[
        null,
        {'url': ''},
        {'url': 'https://play.google.com/'}
      ];
      await show(tester, plan(), request: () async => answers.removeAt(0));
      for (var i = 0; i < 3; i++) {
        await tester.tap(manage);
        await settleRenderFrames(tester, frames: 12);
        expect(manage, findsOneWidget);
        expect(webView.requests, isEmpty);
      }
      expect(answers, isEmpty);
    });

    testWidgets('a delayed session cannot cross sign-ins', (tester) async {
      final pending = Completer<Map<String, String>?>();
      final usage = await show(tester, plan(), request: () => pending.future);
      await tester.tap(manage);
      await tester.pump();
      usage.clearUserData();
      usage.debugSetSubscription(plan(id: 'sub_other'));
      pending.complete({'url': url});
      await settleRenderFrames(tester, frames: 12);
      expect(webView.requests, isEmpty);
      expect(manage, findsOneWidget);
    });

    testWidgets('failed portal page offers retry and closes on account change', (tester) async {
      final usage = await show(tester, plan());
      await tester.tap(manage);
      await settleRenderFrames(tester, frames: 12);
      webView.navigation.httpFailed(HttpResponseError(request: WebResourceRequest(uri: Uri.parse(url))));
      webView.navigation.finished(url);
      await tester.pump();
      await tester.tap(find.text('Try Again'));
      await tester.pump();
      expect(find.text('Try Again'), findsNothing);
      usage.clearUserData();
      await settleRenderFrames(tester, frames: 12);
      expect(find.byType(PaymentWebViewPage), findsNothing);
    });
  });
}
