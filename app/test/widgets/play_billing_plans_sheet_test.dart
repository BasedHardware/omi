// Google Play Billing on the plans sheet: Play prices, Play purchase flow, no Stripe webview,
// Play subscription center for Play subscribers, and iOS left exactly on today's Stripe sheet.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:in_app_purchase_android/in_app_purchase_android.dart';
import 'package:in_app_purchase_platform_interface/in_app_purchase_platform_interface.dart';
import 'package:provider/provider.dart';
import 'package:webview_flutter/webview_flutter.dart' show NavigationDecision;
// The pinned webview_flutter plugin provides its public testing interface.
// ignore: depend_on_referenced_packages
import 'package:webview_flutter_platform_interface/webview_flutter_platform_interface.dart' as w;
import 'package:omi/pages/paywall/trial_upsell_sheet.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/play_billing_api.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/billing/play_restore_flow.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/user_usage.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/pages/settings/payment_webview_page.dart';
import 'package:omi/pages/settings/widgets/plans/plan_cards.dart';
import 'package:omi/pages/settings/widgets/plans/play_plans_content.dart';
import 'package:omi/pages/settings/widgets/plans_sheet.dart';
import 'package:omi/pages/settings/widgets/yearly_switch.dart';
import 'package:omi/pages/settings/widgets/plans/prepaid_code_sheet.dart';
import 'package:omi/backend/http/api/payment.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/billing/play_billing.dart';
import 'package:omi/services/capture/transcription_allowance_cache.dart';
import 'package:omi/pages/paywall/outline_paywall_page.dart';
import 'package:omi/pages/paywall/paywall_router.dart';
import 'package:omi/pages/paywall/web_paywall_page.dart';
import 'package:omi/services/experiments/paywall_experiment.dart';
import 'package:omi/services/experiments/onboarding_paywall_tests.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

import '../helpers/render_shells.dart';
import '../support/recording_analytics.dart';
import '../support/fake_play_billing.dart';
import '../support/surface_render.dart';

UserSubscriptionResponse _response({
  PlanType plan = PlanType.basic,
  String? provider,
  String? stripeId,
  bool trialEligible = true,
  bool cancelAtPeriodEnd = false,
  PlayBillingConfig? play = playConfig,
  bool prepaidCodeRedeem = false,
  bool prepaid = false,
  String? priceId,
  PaymentIssue? paymentIssue,
}) =>
    UserSubscriptionResponse(
      subscription: Subscription(
        plan: plan,
        status: SubscriptionStatus.active,
        provider: provider,
        stripeSubscriptionId: stripeId,
        currentPriceId: priceId,
        cancelAtPeriodEnd: cancelAtPeriodEnd,
        currentPeriodEnd: plan.isPaid ? 1893456000 : null,
        prepaid: prepaid,
      ),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
      trialEligible: trialEligible,
      playBilling: play,
      prepaidCodeRedeem: prepaidCodeRedeem,
      paymentIssue: paymentIssue,
    );

class _Usage extends UsageProvider {
  _Usage({required super.subscriptionRequest, required super.playBilling, super.usageRequest, super.deviceTimeZone});

  int checkoutSessions = 0;

  /// Runs while the Checkout request is in flight (e.g. a refresh that brings Play setup).
  Future<void> Function()? whileCheckoutInFlight;
  Map<String, dynamic>? checkoutAnswer = {'url': 'https://checkout.stripe.com/session'};

  /// Holds the catalog read open until completed (the hosted paywall awaits it).
  Completer<void>? catalogReady;

  @override
  Future<void> loadAvailablePlans() async => await catalogReady?.future;

  @override
  Future<Map<String, dynamic>?> createUserCheckoutSession({
    required String priceId,
    String? promotionCode,
    int? trialDays,
    String? currency,
    Map<String, Object>? trialOffer,
    bool superwallPaywall = false,
  }) async {
    checkoutSessions++;
    await whileCheckoutInFlight?.call();
    return checkoutAnswer;
  }
}

class _Harness extends StatefulWidget {
  const _Harness({this.source});

  /// The surface the plans were opened from; Settings' own when not given.
  final String? source;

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
  Widget build(BuildContext context) => PlansSheet(
        waveController: _animation,
        notesController: _animation,
        arrowController: _animation,
        arrowAnimation: _animation,
        readStorefrontGate: () async => false,
        analyticsSource: widget.source ?? 'usage_page',
      );
}

class _StorefrontHarness extends StatefulWidget {
  @override
  State<_StorefrontHarness> createState() => _StorefrontHarnessState();
}

class _StorefrontHarnessState extends State<_StorefrontHarness> with TickerProviderStateMixin {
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
        readStorefrontGate: () async => true,
      );
}

Widget _openHosted() => Builder(
      builder: (context) => TextButton(
        onPressed: () => Navigator.of(context).push(MaterialPageRoute(
            builder: (_) => WebPaywallPage(source: 'test', url: Uri.parse('https://example.invalid/p')))),
        child: const Text('open'),
      ),
    );

/// A webview platform that records page loads and keeps the navigation callback the page registered.
class _FakeWeb extends w.WebViewPlatform {
  final loaded = <Uri>[];
  late _FakeNavigation navigation;

  @override
  w.PlatformWebViewController createPlatformWebViewController(w.PlatformWebViewControllerCreationParams params) =>
      _FakeWebController(params, loaded);

  @override
  w.PlatformNavigationDelegate createPlatformNavigationDelegate(w.PlatformNavigationDelegateCreationParams params) =>
      navigation = _FakeNavigation(params);

  @override
  w.PlatformWebViewWidget createPlatformWebViewWidget(w.PlatformWebViewWidgetCreationParams params) =>
      _FakeWebView(params);
}

class _FakeWebController extends w.PlatformWebViewController {
  _FakeWebController(super.params, this.loaded) : super.implementation();
  final List<Uri> loaded;
  @override
  Future<void> setJavaScriptMode(w.JavaScriptMode mode) async {}
  @override
  Future<void> setBackgroundColor(Color color) async {}
  @override
  Future<void> addJavaScriptChannel(w.JavaScriptChannelParams params) async {}
  @override
  Future<void> setPlatformNavigationDelegate(w.PlatformNavigationDelegate handler) async {}
  @override
  Future<void> loadRequest(w.LoadRequestParams params) async => loaded.add(params.uri);
}

class _FakeNavigation extends w.PlatformNavigationDelegate {
  _FakeNavigation(super.params) : super.implementation();
  late w.NavigationRequestCallback request;
  @override
  Future<void> setOnNavigationRequest(w.NavigationRequestCallback callback) async => request = callback;
  @override
  Future<void> setOnWebResourceError(w.WebResourceErrorCallback callback) async {}
  @override
  Future<void> setOnHttpError(w.HttpResponseErrorCallback callback) async {}
}

class _FakeWebView extends w.PlatformWebViewWidget {
  _FakeWebView(super.params) : super.implementation();
  @override
  Widget build(BuildContext context) => const SizedBox();
}

class _PopCounter extends NavigatorObserver {
  _PopCounter(this.onPop);
  final void Function(Route<dynamic> route) onPop;

  @override
  void didPop(Route<dynamic> route, Route<dynamic>? previousRoute) => onPop(route);
}

class _World {
  _World(this.responses, {FakePlayPlatform? platform}) : platform = platform ?? FakePlayPlatform();

  final List<UserSubscriptionResponse?> responses;
  final FakePlayPlatform platform;
  final server = FakePlayServer();
  late final billing = PlayBilling(platform: () => platform, verify: server.call, store: MemoryTokenStore());
  late final usage = _Usage(
    subscriptionRequest: () async => responses.length > 1 ? responses.removeAt(0) : responses.first,
    playBilling: billing,
  );
}

Future<_World> _pump(
  WidgetTester tester,
  List<UserSubscriptionResponse?> responses, {
  Widget? child,
  bool fetchFirst = true,
  double textScale = 1,
  FakePlayPlatform? platform,
  bool stripeCatalog = true,
  Brightness? brightness,
}) async {
  tester.view.physicalSize = const Size(430, 2400);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  final world = _World(responses, platform: platform);
  addTearDown(world.billing.dispose);
  addTearDown(world.usage.dispose);
  world.usage.debugSetAvailablePlans({
    if (stripeCatalog)
      'plans': [
        {
          'id': 'price_year',
          'plan_id': 'unlimited_v2',
          'title': 'Unlimited Annual',
          'interval': 'year',
          'unit_amount': 26991,
          'currency': 'usd',
          'price_string': r'$269.91/yr',
          'is_active': false,
        },
      ],
  });
  if (fetchFirst) await world.usage.fetchSubscription();
  if (brightness != null) {
    await pumpSheetOnShell(tester, (context) {
      showModalBottomSheet<void>(
        context: context,
        backgroundColor: Colors.transparent,
        isScrollControlled: true,
        builder: (_) => child!,
      );
    },
        brightness: brightness,
        platform: TargetPlatform.android,
        viewport: const Size(390, 844),
        providers: [ChangeNotifierProvider<UsageProvider>.value(value: world.usage)]);
    await tester.pumpAndSettle();
    return world;
  }
  await tester.pumpWidget(
    ChangeNotifierProvider<UsageProvider>.value(
      value: world.usage,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        builder: (context, app) => MediaQuery(
          data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(textScale)),
          child: app!,
        ),
        home: Scaffold(body: child ?? const _Harness()),
      ),
    ),
  );
  await tester.pumpAndSettle();
  return world;
}

void main() {
  late RecordingAnalytics analytics;
  setUpAll(loadSurfaceRenderFonts);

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
    Env.clearApiBaseUrlOverrideForTesting();
  });

  testWidgets('Android Play-billed reader sees Play prices and buys through Play, never the Stripe webview',
      (tester) async {
    // Reads: before the sheet, the sheet's opening read, then after the purchase.
    final world =
        await _pump(tester, [_response(), _response(), _response(plan: PlanType.unlimitedV2, provider: 'play')]);
    expect(world.usage.playBilledPurchaser, isTrue);
    expect(find.byType(PlayPlansContent), findsOneWidget);
    expect(find.textContaining('₹22,500.00'), findsWidgets);
    expect(find.textContaining('₹2,500.00'), findsWidgets);
    expect(find.textContaining('US\$'), findsNothing);
    expect(find.textContaining('7 days free'), findsOneWidget);
    // No Stripe-only offers: no code field, no yearly switch.
    expect(find.byType(TextField), findsNothing);

    world.platform.onLaunch = [playPurchase(PurchaseStatus.purchased)];
    await tester.tap(find.byKey(const Key('play_subscribe')));
    await tester.pumpAndSettle();

    expect(world.platform.launched.single.offerToken, 'token-yearly-trial');
    expect(world.platform.launched.single.applicationUserName, 'acct-hash');
    expect(world.server.received, ['omi_pro:purchase-token']);
    if (const bool.fromEnvironment('OMI_TRIAL_OFFER_RECORDS') &&
        const String.fromEnvironment('OMI_BUILD_NUMBER') != '') {
      final offer = world.server.offers.single!;
      expect(offer['price_terms'], '7 days free, then ₹22,500.00/year');
      expect(offer['currency'], 'inr');
      expect(offer['variant'], 'play_plans');
      expect(offer['renewal_terms'], contains('Google Play'));
    } else {
      expect(world.server.offers.single, isNull);
    }
    expect(world.usage.checkoutSessions, 0);
    expect(find.byType(PaymentWebViewPage), findsNothing);
    expect(world.usage.subscription!.subscription.billedByPlay, isTrue);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('monthly selection buys the monthly base plan', (tester) async {
    final world = await _pump(tester, [_response(trialEligible: false)]);
    expect(find.textContaining('days free'), findsNothing);
    await tester.tap(find.byKey(const Key('play_plan_monthly')));
    await tester.pumpAndSettle();
    world.platform.onLaunch = [playPurchase(PurchaseStatus.canceled)];
    await tester.tap(find.byKey(const Key('play_subscribe')));
    await tester.pumpAndSettle();
    expect(world.platform.launched.single.offerToken, 'token-monthly');
    analytics.expectSingle('Checkout Opened', {
      'plan': 'unlimited_v2',
      'billing_interval': 'month',
      'provider': 'play',
    });
    expect(world.server.received, isEmpty);
    expect(find.byType(PaymentWebViewPage), findsNothing);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  // Home's free-minutes row is not shown on a build that sells through Google Play, but the phone can
  // still hold a Stripe answer when its Upgrade is tapped. The plans' own read then says Google Play.
  for (final from in ['free_minutes_warning', 'usage_page']) {
    testWidgets('plans opened from $from on a Stripe answer; the read behind them says Google Play', (tester) async {
      final world = await _pump(
        tester,
        [_response(play: null), _response()],
        child: Builder(
          builder: (context) => TextButton(
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute<void>(builder: (_) => Scaffold(body: _Harness(source: from))),
            ),
            child: const Text('home'),
          ),
        ),
      );
      expect(world.usage.buysThroughPlay, isFalse, reason: 'the answer on hand at the tap is Stripe\'s');
      await tester.tap(find.text('home'));
      await tester.pumpAndSettle();

      expect(world.usage.buysThroughPlay, isTrue);
      expect(world.platform.launched, isEmpty);
      expect(analytics.propertiesOf('Checkout Opened'), isEmpty);
      if (from == 'free_minutes_warning') {
        expect(find.byType(PlansSheet), findsNothing, reason: 'Play\'s Subscribe is never offered from the row');
        expect(find.byKey(const Key('play_subscribe')), findsNothing);
        expect(find.text('home'), findsOneWidget);
      } else {
        expect(find.byType(PlayPlansContent), findsOneWidget, reason: 'Settings shows Play\'s plans, as before');
      }
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  }

  testWidgets('refused Play launch emits no checkout opening', (tester) async {
    final world = await _pump(tester, [_response()]);
    world.platform.launchResult = false;
    await tester.tap(find.byKey(const Key('play_subscribe')));
    await tester.pumpAndSettle();

    expect(world.platform.launched, hasLength(1));
    expect(analytics.propertiesOf('Checkout Opened'), isEmpty);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('pending Play payment says so and grants nothing yet', (tester) async {
    final world = await _pump(tester, [_response()]);
    world.server.answer = (_, __) => const PlayVerifyResult('pending');
    world.platform.onLaunch = [playPurchase(PurchaseStatus.pending)];
    await tester.tap(find.byKey(const Key('play_subscribe')));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('play_purchase_pending')), findsOneWidget);
    final button = tester.widget<OmiButton>(find.byKey(const Key('play_subscribe')));
    expect(button.onPressed, isNull, reason: 'no second purchase while the first is pending');
    expect(world.server.received, ['omi_pro:purchase-token'],
        reason: 'the server learns the uid before Google clears it');
    expect(world.usage.subscription!.subscription.plan, PlanType.basic);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('Restore sends the owned Play purchase to the server', (tester) async {
    final world =
        await _pump(tester, [_response(), _response(), _response(plan: PlanType.unlimitedV2, provider: 'play')]);
    world.platform.owned = [playPurchase(PurchaseStatus.restored, token: 'owned')];
    await tester.tap(find.byKey(const Key('play_restore')));
    await tester.pumpAndSettle();
    expect(world.server.received, ['omi_pro:owned']);
    expect(find.byKey(const Key('play_manage_subscription')), findsOneWidget);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('Play trial copy follows Play: no trial offer for this Google account, no trial promised',
      (tester) async {
    final world = _World([_response()]);
    addTearDown(world.usage.dispose);
    world.platform.details
      ..clear()
      ..addAll(omiProDetails(withTrial: false));
    await world.usage.fetchSubscription();
    await tester.pump();
    expect(world.usage.subscription!.trialEligible, isFalse);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('Play subscriber manages the subscription in Google Play', (tester) async {
    final opened = <Uri>[];
    await _pump(
      tester,
      [_response(plan: PlanType.unlimitedV2, provider: 'play')],
      child: PlayPlansContent(
          analyticsSource: 'test',
          openUrl: (uri) async {
            opened.add(uri);
            return true;
          }),
    );
    expect(find.text('Billed by Google Play'), findsOneWidget);
    await tester.tap(find.byKey(const Key('play_manage_subscription')));
    await tester.pump();
    expect(opened.single.host, 'play.google.com');
    expect(opened.single.queryParameters['sku'], 'omi_pro');
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('a Stripe subscriber on Android keeps the Stripe plans sheet', (tester) async {
    final world = await _pump(tester, [_response(plan: PlanType.unlimitedV2, stripeId: 'sub_1')]);
    expect(world.usage.playBilledPurchaser, isFalse);
    expect(find.byType(PlayPlansContent), findsNothing);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  group('a Stripe subscriber on a build that sells through Google Play', () {
    const note = 'Billed through omi.me. Cancel here anytime.';
    const endingNote = 'Billed through omi.me.';

    void expectNoStripePurchase(WidgetTester tester) {
      expect(find.byType(PlayPlansContent), findsNothing);
      expect(find.byKey(const ValueKey('plans_sheet_upgrade_button')), findsNothing);
      expect(find.byType(PlanBillingPeriodToggle), findsNothing);
      expect(find.byType(YearlySwitchPlansRow), findsNothing);
      expect(find.byType(TextField), findsNothing);
      expect(find.byKey(const ValueKey('prepaid_code_entry')), findsNothing);
      expect(find.text('Manage Payment Method'), findsNothing);
      expect(find.textContaining('http'), findsNothing);
    }

    for (final scale in [1.0, 3.2]) {
      testWidgets('sees the plan, its renewal date and Cancel, nothing that charges (text x$scale)', (tester) async {
        final world = await _pump(
            tester, [_response(plan: PlanType.unlimitedV2, stripeId: 'sub_1', prepaidCodeRedeem: true)],
            textScale: scale);
        expect(tester.takeException(), isNull);
        expect(world.usage.buysThroughPlay, isTrue);
        expect(world.usage.playBilledPurchaser, isFalse);
        expect(find.byKey(const ValueKey('plans_sheet_stripe_on_play')), findsOneWidget);
        expect(find.text('Omi Pro'), findsOneWidget);
        expect(find.textContaining('Your plan renews on'), findsOneWidget);
        expect(find.text(note), findsOneWidget);
        expect(find.byKey(const ValueKey('plans_sheet_cancel_button')), findsOneWidget);
        expect(find.byKey(const ValueKey('plans_sheet_resubscribe_button')), findsNothing);
        final cancel = tester.widget<Text>(
            find.descendant(of: find.byKey(const ValueKey('plans_sheet_cancel_button')), matching: find.byType(Text)));
        expect(cancel.data, 'Cancel Subscription');
        // The test font is far wider than real fonts; the largest size is checked on the render.
        if (scale == 1) {
          expect(tester.renderObject<RenderParagraph>(find.text('Cancel Subscription')).didExceedMaxLines, isFalse);
        }
        expectNoStripePurchase(tester);
        await writeSurfaceRender(tester, 'plans-sheet-stripe-on-play-${scale == 1 ? 'default' : 'xxxl'}');
      }, variant: TargetPlatformVariant.only(TargetPlatform.android));
    }

    testWidgets('a cancel-pending plan offers Resubscribe at the same price and never opens Checkout', (tester) async {
      final world = await _pump(tester,
          [_response(plan: PlanType.unlimitedV2, stripeId: 'sub_1', cancelAtPeriodEnd: true, priceId: 'price_year')]);
      expect(find.textContaining('plan ends'), findsOneWidget);
      // Next to Resubscribe, "Cancel here" would not read right.
      expect(find.text(endingNote), findsOneWidget);
      expect(find.text(note), findsNothing);
      expect(find.byKey(const ValueKey('plans_sheet_cancel_button')), findsNothing);
      expectNoStripePurchase(tester);
      await writeSurfaceRender(tester, 'plans-sheet-stripe-on-play-cancel-pending');

      await tester.tap(find.byKey(const ValueKey('plans_sheet_resubscribe_button')));
      await tester.pumpAndSettle();
      expect(world.usage.checkoutSessions, 1);
      expect(find.byType(PaymentWebViewPage), findsNothing);
      expect(find.text('Could not process subscription. Please try again.'), findsWidgets);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('Resubscribe that reactivates in place confirms the renewal', (tester) async {
      final world = await _pump(tester,
          [_response(plan: PlanType.unlimitedV2, stripeId: 'sub_1', cancelAtPeriodEnd: true, priceId: 'price_year')]);
      world.usage.checkoutAnswer = {'status': 'reactivated', 'message': 'ok', 'next_billing_date': 1893456000};
      await tester.tap(find.byKey(const ValueKey('plans_sheet_resubscribe_button')));
      await tester.pumpAndSettle();
      expect(find.byType(PaymentWebViewPage), findsNothing);
      expect(find.textContaining('will renew on'), findsWidgets);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('iOS keeps the full Stripe sheet for the same reader', (tester) async {
      final world = await _pump(tester, [_response(plan: PlanType.unlimitedV2, stripeId: 'sub_1')]);
      expect(world.usage.buysThroughPlay, isFalse);
      expect(find.byKey(const ValueKey('plans_sheet_stripe_on_play')), findsNothing);
      expect(find.text(note), findsNothing);
      expect(find.text('Manage Payment Method'), findsOneWidget);
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

    testWidgets('Android without Play setup keeps the full Stripe sheet', (tester) async {
      final world = await _pump(tester, [_response(plan: PlanType.unlimitedV2, stripeId: 'sub_1', play: null)]);
      expect(world.usage.buysThroughPlay, isFalse);
      expect(find.byKey(const ValueKey('plans_sheet_stripe_on_play')), findsNothing);
      expect(find.text('Manage Payment Method'), findsOneWidget);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('a Free reader on the Play build still gets Play prices', (tester) async {
      final world = await _pump(tester, [_response()]);
      expect(world.usage.buysThroughPlay, isTrue);
      expect(find.byType(PlayPlansContent), findsOneWidget);
      expect(find.byKey(const ValueKey('plans_sheet_stripe_on_play')), findsNothing);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  });

  group('failed refresh keeps the Play gate', () {
    testWidgets('success, failed refresh, recovery: never a Stripe purchase action, Cancel stays', (tester) async {
      final paid = _response(plan: PlanType.unlimitedV2, stripeId: 'sub_1');
      final world = await _pump(tester, <UserSubscriptionResponse?>[paid]);
      void expectSafe() {
        expect(world.usage.buysThroughPlay, isTrue);
        expect(find.byKey(const ValueKey('plans_sheet_stripe_on_play')), findsOneWidget);
        expect(find.byKey(const ValueKey('plans_sheet_cancel_button')), findsOneWidget);
        expect(find.byKey(const ValueKey('plans_sheet_upgrade_button')), findsNothing);
        expect(find.byType(TextField), findsNothing);
        expect(find.text('Manage Payment Method'), findsNothing);
        expect(find.byType(YearlySwitchPlansRow), findsNothing);
      }

      expectSafe();
      world.responses[0] = null; // The refresh fails.
      await world.usage.fetchSubscription(fresh: true);
      await tester.pumpAndSettle();
      expect(world.usage.billingProviderFailed, isFalse);
      expectSafe();
      world.responses[0] = paid; // And recovers.
      await world.usage.fetchSubscription(fresh: true);
      await tester.pumpAndSettle();
      expectSafe();
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('a failed first read is not a Play client and the plans sheet shows Retry, no prices', (tester) async {
      final world = await _pump(tester, <UserSubscriptionResponse?>[null]);
      expect(world.usage.buysThroughPlay, isFalse);
      expect(world.usage.billingProviderFailed, isTrue);
      expect(find.byKey(const ValueKey('plans_sheet_upgrade_button')), findsNothing);
      expect(find.textContaining('US\$'), findsNothing);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  });

  group('paywall checkout on a build that sells through Google Play', () {
    Future<PaywallCheckoutOutcome?> buy(WidgetTester tester, _World world, {String priceId = 'price_year'}) async {
      PaywallCheckoutOutcome? outcome;
      await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
        value: world.usage,
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: const [Locale('en')],
          home: Scaffold(
            body: Builder(
              builder: (context) => TextButton(
                onPressed: () async => outcome = await PaywallCheckout.start(context,
                    priceId: priceId, plan: 'unlimited_v2', interval: 'year', source: 'test'),
                child: const Text('Buy'),
              ),
            ),
          ),
        ),
      ));
      await tester.tap(find.text('Buy'));
      await tester.pumpAndSettle();
      return outcome;
    }

    testWidgets('an open Outline paywall starts no Stripe Checkout once the reader is paid on Stripe with Play',
        (tester) async {
      Object? closed = 'open';
      final world = await _pump(
        tester,
        <UserSubscriptionResponse?>[_response(play: null)],
        child: Builder(
          builder: (context) => TextButton(
            onPressed: () async => closed = await Navigator.of(context).push<Object?>(MaterialPageRoute(
              builder: (_) => const OutlinePaywallPage(
                source: 'test',
                offer: PaywallOffer(
                  tierId: 'unlimited_v2',
                  monthly: null,
                  yearly: PaywallPrice(priceId: 'price_year', interval: 'year', amountMinor: 26991, currency: 'usd'),
                ),
              ),
            )),
            child: const Text('open'),
          ),
        ),
      );
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();
      expect(find.byType(OutlinePaywallPage), findsOneWidget);
      // While the paywall is open, the reader turns out to pay on Stripe and the server sends Play setup.
      world.responses[0] = _response(plan: PlanType.unlimitedV2, stripeId: 'sub_1');
      await world.usage.fetchSubscription(fresh: true);
      await tester.pumpAndSettle();
      // The page closes as soon as that is known: no Stripe price or CTA stays on screen, nothing is bought.
      expect(find.byKey(const Key('outline_paywall_cta')), findsNothing);
      expect(find.textContaining('269.91'), findsNothing);
      expect(world.usage.checkoutSessions, 0);
      expect(find.byType(PaymentWebViewPage), findsNothing);
      expect(find.byType(OutlinePaywallPage), findsNothing);
      expect(closed, isFalse);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    // Round 2: an already-open native paywall (catalog offer, no fixed offer) closes on the refresh.
    for (final name in ['outline', 'trial', 'upsell']) {
      testWidgets('an open $name paywall closes with no Stripe price or CTA once paid on Stripe with Play',
          (tester) async {
        Object? closed = 'open';
        final world = await _pump(
          tester,
          <UserSubscriptionResponse?>[_response(play: null)],
          child: Builder(
            builder: (context) => TextButton(
              onPressed: () async {
                final offer = PaywallOffer.forUsage(context.read<UsageProvider>())!;
                closed = await Navigator.of(context).push<Object?>(MaterialPageRoute(
                  builder: (_) => switch (name) {
                    'outline' => const OutlinePaywallPage(source: 'test'),
                    'trial' => TrialPaywallPage(source: 'test', now: DateTime(2026, 11, 24)),
                    _ => Scaffold(body: TrialUpsellContent(offer: offer, price: offer.yearly!, source: 'test')),
                  },
                ));
              },
              child: const Text('open'),
            ),
          ),
        );
        await tester.tap(find.text('open'));
        await tester.pumpAndSettle();
        expect(find.textContaining('269.91'), findsWidgets); // the Stripe catalog price while Free, no Play
        world.responses[0] = _response(plan: PlanType.unlimitedV2, stripeId: 'sub_1');
        await world.usage.fetchSubscription(fresh: true);
        await tester.pumpAndSettle();
        expect(find.textContaining('269.91'), findsNothing);
        expect(find.byKey(const Key('outline_paywall_cta')), findsNothing);
        expect(find.byKey(const Key('trial_paywall_cta')), findsNothing);
        expect(find.byType(TrialUpsellContent), findsNothing);
        expect(find.byType(CircularProgressIndicator), findsNothing); // no endless skeleton
        expect(world.usage.checkoutSessions, 0);
        expect(closed, isFalse);
      }, variant: TargetPlatformVariant.only(TargetPlatform.android));
    }

    testWidgets('a cancel-pending Stripe reader on a Play build keeps the same-price Resubscribe paywall',
        (tester) async {
      final world = await _pump(tester,
          [_response(plan: PlanType.unlimitedV2, stripeId: 'sub_1', cancelAtPeriodEnd: true, priceId: 'price_year')]);
      expect(world.usage.buysThroughPlay, isTrue);
      expect(world.usage.paywallClosedForPlay, isFalse);
      // A prepaid plan never gets a resubscribe paywall.
      final prepaid = await _pump(tester, [
        _response(
            plan: PlanType.unlimitedV2,
            stripeId: 'sub_p',
            cancelAtPeriodEnd: true,
            priceId: 'price_year',
            prepaid: true)
      ]);
      expect(prepaid.usage.paywallClosedForPlay, isTrue);
      await _pump(tester,
          [_response(plan: PlanType.unlimitedV2, stripeId: 'sub_1', cancelAtPeriodEnd: true, priceId: 'price_year')],
          child: const OutlinePaywallPage(source: 'test'));
      expect(find.byType(OutlinePaywallPage), findsOneWidget);
      expect(find.byKey(const Key('outline_paywall_cta')), findsOneWidget);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('a paid Stripe reader with Play gets alreadyPaid and no Checkout request', (tester) async {
      final world = _World(<UserSubscriptionResponse?>[_response(plan: PlanType.unlimitedV2, stripeId: 'sub_1')]);
      addTearDown(world.billing.dispose);
      addTearDown(world.usage.dispose);
      await world.usage.fetchSubscription();
      expect(await buy(tester, world), PaywallCheckoutOutcome.alreadyPaid);
      expect(world.usage.checkoutSessions, 0);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('a Checkout URL that answers after Play setup arrived is dropped, never opened', (tester) async {
      final world = _World(<UserSubscriptionResponse?>[_response(play: null)]);
      addTearDown(world.billing.dispose);
      addTearDown(world.usage.dispose);
      world.usage.debugSetAvailablePlans({'plans': []});
      await world.usage.fetchSubscription();
      world.usage.whileCheckoutInFlight = () async {
        world.responses[0] = _response(plan: PlanType.unlimitedV2, stripeId: 'sub_1');
        await world.usage.fetchSubscription(fresh: true);
      };
      expect(await buy(tester, world), PaywallCheckoutOutcome.alreadyPaid);
      expect(world.usage.checkoutSessions, 1);
      expect(find.byType(PaymentWebViewPage), findsNothing);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('a cancel-pending reader may reactivate the same price: reactivated is accepted, a URL is not',
        (tester) async {
      final world = _World(<UserSubscriptionResponse?>[
        _response(plan: PlanType.unlimitedV2, stripeId: 'sub_1', cancelAtPeriodEnd: true, priceId: 'price_year')
      ]);
      addTearDown(world.billing.dispose);
      addTearDown(world.usage.dispose);
      await world.usage.fetchSubscription();
      // Another price is refused before any request (the existing "Resubscribe first" rule).
      expect(await buy(tester, world, priceId: 'price_month'), PaywallCheckoutOutcome.failed);
      expect(world.usage.checkoutSessions, 0);
      // The same price answered with a Checkout URL: dropped.
      expect(await buy(tester, world), PaywallCheckoutOutcome.alreadyPaid);
      expect(world.usage.checkoutSessions, 1);
      expect(find.byType(PaymentWebViewPage), findsNothing);
      // The same price reactivated in place: accepted.
      world.usage.checkoutAnswer = {'status': 'reactivated', 'message': 'ok', 'next_billing_date': 1893456000};
      expect(await buy(tester, world), PaywallCheckoutOutcome.purchased);
      expect(find.byType(PaymentWebViewPage), findsNothing);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('the hosted paywall closes once Play is known and never builds its web page', (tester) async {
      Object? closed = 'open';
      final world = await _pump(
        tester,
        <UserSubscriptionResponse?>[_response(plan: PlanType.unlimitedV2, stripeId: 'sub_1')],
        child: Builder(
          builder: (context) => TextButton(
            onPressed: () async => closed = await Navigator.of(context).push<Object?>(MaterialPageRoute(
                builder: (_) => WebPaywallPage(source: 'test', url: Uri.parse('https://example.invalid/paywall')))),
            child: const Text('open'),
          ),
        ),
      );
      expect(world.usage.buysThroughPlay, isTrue);
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.byType(WebPaywallPage), findsNothing);
      expect(closed, isFalse);
      expect(world.usage.checkoutSessions, 0);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('hosted paywall: Play setup arriving during the catalog wait loads no page', (tester) async {
      final web = _FakeWeb();
      w.WebViewPlatform.instance = web;
      final world = await _pump(tester, [_response(play: null)], child: _openHosted());
      world.usage.debugSetAvailablePlans(null);
      final gate = Completer<void>();
      world.usage.catalogReady = gate;
      await tester.tap(find.text('open'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 30));
      expect(web.loaded, isEmpty);
      world.responses[0] = _response(plan: PlanType.unlimitedV2, stripeId: 'sub_1');
      await world.usage.fetchSubscription(fresh: true);
      gate.complete();
      await tester.pumpAndSettle();
      expect(find.byType(WebPaywallPage), findsNothing);
      expect(web.loaded, isEmpty);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('hosted paywall: a navigation callback after the page closed navigates nowhere', (tester) async {
      final web = _FakeWeb();
      w.WebViewPlatform.instance = web;
      await _pump(tester, [_response(play: null)], child: _openHosted());
      await tester.tap(find.text('open'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      expect(web.loaded.length, 1);
      expect(find.byType(WebPaywallPage), findsOneWidget);
      expect(find.byKey(const Key('trial_paywall_proof')), findsNothing,
          reason: 'the hosted page has no in-app quotes');
      const next = w.NavigationRequest(url: 'https://example.invalid/next', isMainFrame: true);
      // While open and not on Play, the page may navigate.
      expect(await web.navigation.request(next), w.NavigationDecision.navigate);
      // Closed by the reader (Android back), still no Play: a URL the Play rule would allow is refused.
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      expect(find.byType(WebPaywallPage), findsNothing);
      expect(await web.navigation.request(next), w.NavigationDecision.prevent);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    test('the hosted paywall loads no page at all once this client sells through Google Play', () {
      expect(WebPaywallPage.navigationDecision('https://checkout.stripe.com/c/pay', buysThroughPlay: true),
          NavigationDecision.prevent);
      expect(WebPaywallPage.navigationDecision('https://checkout.stripe.com/c/pay', buysThroughPlay: false),
          NavigationDecision.navigate);
      expect(
          WebPaywallPage.navigationDecision('http://example.com', buysThroughPlay: false), NavigationDecision.prevent);
    });
  });

  // The backend's refusals (#26232): a top-level sentence and code.
  const refusals = [
    (
      'use_google_play',
      409,
      '{"detail": "Subscribe with Google Play in the app.", "code": "use_google_play"}',
      'Subscribe with Google Play in the app.',
    ),
    (
      'play_subscription_on_hold',
      400,
      '{"detail": "You have a Google Play subscription on hold. Fix the payment in Google Play.", '
          '"code": "play_subscription_on_hold"}',
      'You have a Google Play subscription on hold. Fix the payment in Google Play.',
    ),
    (
      'play_check_unavailable',
      400,
      '{"detail": "We could not check your Google Play subscription. Try again in a minute.", '
          '"code": "play_check_unavailable"}',
      'We could not check your Google Play subscription. Try again in a minute.',
    ),
  ];

  for (final (code, status, body, message) in refusals) {
    testWidgets('plans sheet: a $code refusal shows the server sentence, never JSON or "already subscribed"',
        (tester) async {
      final world = await _pump(tester, [_response(play: null)]);
      world.usage.checkoutAnswer = paymentErrorFromBody(status, body);
      world.responses[0] = _response(); // What the server answers once it sells this client through Play.
      await tester.tap(find.byKey(const ValueKey('plans_sheet_upgrade_button')));
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.text(message), findsWidgets);
      expect(find.textContaining('already have a subscription'), findsNothing);
      expect(find.textContaining('{'), findsNothing);
      expect(find.byType(PaymentWebViewPage), findsNothing);
      // Only use_google_play re-reads the plan, and the sheet then shows Play prices.
      final movedToPlay = code == 'use_google_play';
      expect(world.usage.buysThroughPlay, movedToPlay);
      expect(find.byType(PlayPlansContent), movedToPlay ? findsOneWidget : findsNothing);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('paywall checkout: a $code refusal reports the server sentence', (tester) async {
      final surfaced = <String>[];
      PaywallCheckoutOutcome? outcome;
      final world = await _pump(
        tester,
        [_response(play: null)],
        child: Builder(
          builder: (context) => TextButton(
            onPressed: () async => outcome = await PaywallCheckout.start(context,
                priceId: 'price_year', plan: 'unlimited_v2', interval: 'year', source: 'test', surface: surfaced.add),
            child: const Text('Buy'),
          ),
        ),
      );
      world.usage.checkoutAnswer = paymentErrorFromBody(status, body);
      world.responses[0] = _response();
      await tester.tap(find.text('Buy'));
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(outcome, PaywallCheckoutOutcome.failed);
      expect(surfaced, [message]);
      expect(find.byType(PaymentWebViewPage), findsNothing);
      expect(world.usage.buysThroughPlay, code == 'use_google_play');
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  }

  for (final surface in ['plans sheet', 'paywall checkout']) {
    testWidgets('$surface: a 409 with no code keeps "You already have a subscription"', (tester) async {
      final surfaced = <String>[];
      final world = await _pump(
        tester,
        [_response(play: null)],
        child: surface == 'plans sheet'
            ? null
            : Builder(
                builder: (context) => TextButton(
                  onPressed: () => PaywallCheckout.start(context,
                      priceId: 'price_year',
                      plan: 'unlimited_v2',
                      interval: 'year',
                      source: 'test',
                      surface: surfaced.add),
                  child: const Text('Buy'),
                ),
              ),
      );
      world.usage.checkoutAnswer = paymentErrorFromBody(409, '{"detail": "Already subscribed"}');
      await tester
          .tap(surface == 'plans sheet' ? find.byKey(const ValueKey('plans_sheet_upgrade_button')) : find.text('Buy'));
      await tester.pumpAndSettle();
      expect(find.textContaining('You already have a subscription'), findsWidgets);
      expect(world.usage.buysThroughPlay, isFalse);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  }

  testWidgets('iOS ignores the Play block entirely and keeps Stripe pricing', (tester) async {
    final world = await _pump(tester, [_response()]);
    expect(world.usage.playBilling, isNull);
    expect(world.usage.playBilledPurchaser, isFalse);
    expect(world.platform.launched, isEmpty);
    expect(find.byType(PlayPlansContent), findsNothing);
    final offer = PaywallOffer.forUsage(world.usage)!;
    expect(offer.yearly!.priceId, 'price_year');
    expect(offer.yearly!.formatted, 'US\$269.91');
  }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

  for (final platform in [TargetPlatform.iOS, TargetPlatform.android]) {
    testWidgets('trial paywall for a Stripe-billed ${platform.name} reader keeps the 7-day timeline', (tester) async {
      await _pump(tester, [_response(play: null)],
          child: TrialPaywallPage(source: 'test', now: DateTime(2026, 11, 22)));
      expect(find.byKey(const Key('trial_paywall_timeline')), findsOneWidget);
      expect(find.text('In 7 days'), findsOneWidget);
      expect(find.byKey(const Key('trial_paywall_timeline_pending')), findsNothing);
    }, variant: TargetPlatformVariant.only(platform));
  }

  testWidgets('a stored Stripe yearly-only arm buys the monthly trial displayed by Play', (tester) async {
    OnboardingPaywallTests.debugRead =
        ({required assign}) async => const OnboardingPaywallArms(trialTerms: TrialTerms.yearlyOnly);
    addTearDown(() => OnboardingPaywallTests.debugRead = null);
    final exposures = <String>[];
    TrialTerms.debugRecordExposure = (key, variant) {
      exposures.add(variant);
      return true;
    };
    addTearDown(() => TrialTerms.debugRecordExposure = null);
    final world = await _pump(tester, [_response()],
        platform: FakePlayPlatform(details: omiProDetails(trialPeriod: 'P3D')),
        child: TrialPaywallPage(source: 'test', now: DateTime(2026, 11, 22)));
    await tester.tap(find.byKey(const Key('trial_paywall_monthly')));
    await tester.pumpAndSettle();
    expect(find.text('3 days free, then ₹2,500.00/month'), findsWidgets);
    world.platform.onLaunch = [playPurchase(PurchaseStatus.canceled)];
    await tester.tap(find.byKey(const Key('trial_paywall_cta')));
    await tester.pumpAndSettle();
    expect(world.platform.launched.single.offerToken, 'token-monthly-trial');
    expect(world.usage.checkoutSessions, 0);
    expect(exposures, isEmpty);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('trial paywall shows Play prices, hides the Stripe code hint, and buys the Play trial offer',
      (tester) async {
    final world = await _pump(
      tester,
      [_response(), _response(plan: PlanType.unlimitedV2, provider: 'play')],
      child: TrialPaywallPage(source: 'test', now: DateTime(2026, 11, 22)),
    );
    expect(find.textContaining('₹22,500.00'), findsWidgets);
    expect(find.textContaining('US\$'), findsNothing);
    expect(find.byKey(const Key('trial_paywall_code_hint')), findsNothing);
    world.platform.onLaunch = [playPurchase(PurchaseStatus.purchased)];
    await tester.tap(find.byKey(const Key('trial_paywall_cta')));
    await tester.pumpAndSettle();
    expect(world.platform.launched.single.offerToken, 'token-yearly-trial');
    expect(world.usage.checkoutSessions, 0);
    expect(find.byType(PaymentWebViewPage), findsNothing);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  // What the sign-up placement stores for a closed paywall follows the provider that sells on this
  // build: a page that showed Play's prices was offered, whatever the Stripe catalog did.
  testWidgets('trial paywall reports its offer when Play priced it and the Stripe catalog did not load',
      (tester) async {
    var offered = 0;
    final world = await _pump(
      tester,
      [_response()],
      stripeCatalog: false,
      child: TrialPaywallPage(source: 'onboarding', now: DateTime(2026, 11, 22), onOfferPresented: () => offered++),
    );
    expect(world.usage.availablePlans, isEmpty);
    expect(find.textContaining('₹22,500.00'), findsWidgets);
    expect(find.byKey(const Key('trial_paywall_cta')), findsOneWidget);
    expect(offered, 1);
    // Redraws do not report it again.
    world.usage.debugSetAvailablePlans({});
    await tester.pumpAndSettle();
    expect(offered, 1);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  for (final (name, platform) in [
    ('unavailable', FakePlayPlatform(available: false)),
    ('still loading', FakePlayPlatform(hang: true)),
  ]) {
    testWidgets('trial paywall reports no offer when Play is $name, even with the Stripe catalog loaded',
        (tester) async {
      var offered = 0;
      final world = _World([_response()], platform: platform);
      addTearDown(world.billing.dispose);
      addTearDown(world.usage.dispose);
      world.usage.debugSetAvailablePlans({
        'plans': [
          {'id': 'price_year', 'plan_id': 'unlimited_v2', 'interval': 'year', 'unit_amount': 26991, 'currency': 'usd'},
        ],
      });
      await world.usage.fetchSubscription();
      await tester.pumpWidget(
        ChangeNotifierProvider<UsageProvider>.value(
          value: world.usage,
          child: MaterialApp(
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: const [Locale('en')],
            home:
                TrialPaywallPage(source: 'onboarding', now: DateTime(2026, 11, 22), onOfferPresented: () => offered++),
          ),
        ),
      );
      for (var i = 0; i < 10; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }
      expect(world.usage.playBilledPurchaser, isTrue);
      expect(world.usage.availablePlans, isNotEmpty);
      // No price from either provider is on the page: nothing the reader could have bought.
      expect(find.textContaining('269.91'), findsNothing);
      expect(find.textContaining('₹'), findsNothing);
      expect(offered, 0);
      // Past Play's own wait for an answer: still nothing to buy, still not reported.
      await tester.pump(const Duration(seconds: 11));
      await tester.pump();
      expect(find.textContaining('₹'), findsNothing);
      expect(offered, 0);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  }

  testWidgets('trial paywall reports its Stripe offer once on a Stripe-billed build', (tester) async {
    var offered = 0;
    await _pump(tester, [_response(play: null)],
        child: TrialPaywallPage(source: 'onboarding', now: DateTime(2026, 11, 22), onOfferPresented: () => offered++));
    expect(find.byKey(const Key('trial_paywall_cta')), findsOneWidget);
    expect(offered, 1);
  }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

  testWidgets('trial paywall: Play disclosure, Play price strings, no computed was or saving', (tester) async {
    await _pump(tester, [_response()], child: TrialPaywallPage(source: 'test', now: DateTime(2026, 11, 22)));
    expect(find.byKey(const Key('play_renewal_terms')), findsOneWidget);
    expect(find.text('Billed by Google Play'), findsOneWidget);
    expect(find.text('Cancel anytime. No fees, no penalties.'), findsNothing);
    final yearly = find.byKey(const Key('trial_paywall_yearly'));
    expect(find.descendant(of: yearly, matching: find.text('₹22,500.00')), findsOneWidget);
    expect(find.descendant(of: find.byKey(const Key('trial_paywall_monthly')), matching: find.text('₹2,500.00')),
        findsOneWidget);
    expect(find.textContaining('Save '), findsNothing);
    expect(find.textContaining('₹30,000'), findsNothing); // 12 x monthly, app-computed
    expect(find.text('Try for Free'), findsOneWidget); // Play's own trial-phase string
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  for (final page in ['outline', 'trial']) {
    testWidgets('$page paywall: Play offers unavailable shows the plans-sheet Retry, which recovers', (tester) async {
      final world = _World([_response()], platform: FakePlayPlatform(available: false));
      addTearDown(world.usage.dispose);
      await world.usage.fetchSubscription();
      await tester.pump();
      tester.view.physicalSize = const Size(430, 2400);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
        value: world.usage,
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: const [Locale('en')],
          home: page == 'outline'
              ? const OutlinePaywallPage(source: 'test')
              : TrialPaywallPage(source: 'test', now: DateTime(2026, 11, 22)),
        ),
      ));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('play_plans_error')), findsOneWidget);
      expect(find.textContaining('US\$'), findsNothing);
      // No trial length, date or timeline in the error state.
      expect(find.byKey(const Key('trial_paywall_timeline')), findsNothing);
      expect(find.text('In 7 days'), findsNothing);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  }

  for (final page in ['outline', 'trial']) {
    testWidgets('$page paywall: a failed subscription read stays failed after a usage read clears the shared error',
        (tester) async {
      var calls = 0;
      final world = _World([_response()]);
      final usage = _Usage(
        subscriptionRequest: () async => ++calls == 1 ? null : _response(),
        playBilling: world.billing,
        usageRequest: ({required period, required timeZone}) async => UserUsageResponse(history: []),
        deviceTimeZone: () async => 'UTC',
      );
      addTearDown(usage.dispose);
      await usage.fetchSubscription();
      await usage.fetchUsageStats(period: 'monthly');
      expect(usage.error, isNull); // the usage read cleared the shared error...
      expect(usage.billingProviderFailed, isTrue); // ...but the subscription read is still known to have failed
      expect(usage.billingProviderPending, isFalse);
      tester.view.physicalSize = const Size(430, 2400);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
        value: usage,
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: const [Locale('en')],
          home: page == 'outline'
              ? const OutlinePaywallPage(source: 'test')
              : TrialPaywallPage(source: 'test', now: DateTime(2026, 11, 22)),
        ),
      ));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('play_plans_error')), findsOneWidget);
      expect(find.byKey(const Key('trial_paywall_timeline_pending')), findsNothing);
      // A successful subscription read clears it.
      await usage.fetchSubscription();
      expect(calls, 2);
      expect(usage.billingProviderFailed, isFalse);
      expect(usage.billingProviderUnknown, isFalse);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  }

  testWidgets('plans sheet: a failed subscription read keeps Retry after a usage read clears the shared error',
      (tester) async {
    final world = _World([_response()]);
    final usage = _Usage(
      subscriptionRequest: () async => null,
      playBilling: world.billing,
      usageRequest: ({required period, required timeZone}) async => UserUsageResponse(history: []),
      deviceTimeZone: () async => 'UTC',
    );
    addTearDown(usage.dispose);
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
      value: usage,
      child: const MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: [Locale('en')],
        home: Scaffold(body: PlayPlansLoading()),
      ),
    ));
    await tester.pumpAndSettle();
    expect(find.byType(OmiErrorState), findsOneWidget);
    // A usage read while the sheet is open clears the shared error; the failed plan read still shows Retry.
    await usage.fetchUsageStats(period: 'monthly');
    await tester.pumpAndSettle();
    expect(usage.error, isNull);
    expect(usage.billingProviderFailed, isTrue);
    expect(find.byType(OmiErrorState), findsOneWidget);
    expect(find.byType(PlanOptionShimmer), findsNothing);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('outline paywall: a failed subscription read shows Retry instead of a skeleton forever', (tester) async {
    var calls = 0;
    final world = _World([_response()]);
    final usage = _Usage(
      subscriptionRequest: () async => ++calls == 1 ? null : _response(),
      playBilling: world.billing,
    );
    addTearDown(usage.dispose);
    await usage.fetchSubscription();
    expect(usage.billingProviderFailed, isTrue);
    tester.view.physicalSize = const Size(430, 2400);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
      value: usage,
      child: const MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: [Locale('en')],
        home: OutlinePaywallPage(source: 'test'),
      ),
    ));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('play_plans_error')), findsOneWidget);
    await tester.tap(find.descendant(of: find.byKey(const Key('play_plans_error')), matching: find.byType(OmiButton)));
    await tester.pumpAndSettle();
    expect(calls, 2);
    expect(find.byKey(const Key('play_plans_error')), findsNothing);
    expect(find.textContaining('₹22,500.00'), findsWidgets);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('trial paywall: no trial length while the billing provider is unknown or its read failed',
      (tester) async {
    var calls = 0;
    final gate = Completer<UserSubscriptionResponse?>();
    final world = _World([_response()]);
    final usage = _Usage(
      subscriptionRequest: () => ++calls == 1 ? gate.future : Future.value(_response(play: null)),
      playBilling: world.billing,
    );
    addTearDown(usage.dispose);
    tester.view.physicalSize = const Size(430, 2400);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    unawaited(usage.fetchSubscription());
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
      value: usage,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        home: TrialPaywallPage(source: 'test', now: DateTime(2026, 11, 22)),
      ),
    ));
    await tester.pump();
    // Read in flight: the reader may turn out to be Play-billed, so no constant trial promise yet.
    expect(usage.billingProviderPending, isTrue);
    expect(find.byKey(const Key('trial_paywall_timeline_pending')), findsOneWidget);
    expect(find.byKey(const Key('trial_paywall_timeline')), findsNothing);
    expect(find.text('In 7 days'), findsNothing);
    // The read fails: Retry, still no trial length or date.
    gate.complete(null);
    await tester.pumpAndSettle();
    expect(usage.billingProviderFailed, isTrue);
    expect(find.byKey(const Key('play_plans_error')), findsOneWidget);
    expect(find.byKey(const Key('trial_paywall_timeline')), findsNothing);
    expect(find.byKey(const Key('trial_paywall_timeline_pending')), findsNothing);
    expect(find.text('In 7 days'), findsNothing);
    // Retry lands on a Stripe-billed reader: the 7-day timeline is back.
    await tester.tap(find.descendant(of: find.byKey(const Key('play_plans_error')), matching: find.byType(OmiButton)));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('trial_paywall_timeline')), findsOneWidget);
    expect(find.text('In 7 days'), findsOneWidget);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('before the billing provider is known, Android shows loading and never a price', (tester) async {
    final gate = Completer<UserSubscriptionResponse?>();
    final world = _World([_response()]);
    final usage = _Usage(subscriptionRequest: () => gate.future, playBilling: world.billing);
    addTearDown(usage.dispose);
    usage.debugSetAvailablePlans({
      'plans': [
        {'id': 'price_year', 'plan_id': 'unlimited_v2', 'interval': 'year', 'unit_amount': 26991, 'currency': 'usd'},
      ],
    });
    tester.view.physicalSize = const Size(430, 2400);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
      value: usage,
      child: const MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: [Locale('en')],
        home: Scaffold(body: _Harness()),
      ),
    ));
    await tester.pump();
    expect(find.byKey(const Key('plans_provider_loading')), findsOneWidget);
    expect(find.textContaining('US\$'), findsNothing);
    expect(PaywallOffer.forUsage(usage), isNull);
    gate.complete(_response());
    await tester.pumpAndSettle();
    expect(find.byType(PlayPlansContent), findsOneWidget);
    expect(find.textContaining('US\$'), findsNothing);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('Play purchase screens show auto-renewal, cancel-in-Play, Terms and Privacy', (tester) async {
    final opened = <Uri>[];
    await _pump(tester, [_response()],
        child: PlayPlansContent(
            analyticsSource: 'test',
            openUrl: (uri) async {
              opened.add(uri);
              return true;
            }));
    expect(
        find.text('Renews automatically at the price shown until you cancel. Manage or cancel anytime in Google Play.'),
        findsOneWidget);
    await tester.tap(find.byKey(const Key('play_terms')));
    await tester.tap(find.byKey(const Key('play_privacy')));
    expect(opened.map((u) => u.path), ['/pages/terms-of-service', '/pages/privacy']);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('outline paywall shows the Play disclosure to a Play-billed reader', (tester) async {
    await _pump(tester, [_response()], child: const OutlinePaywallPage(source: 'test'));
    expect(find.byKey(const Key('play_renewal_terms')), findsOneWidget);
    expect(find.byKey(const Key('play_terms')), findsOneWidget);
    expect(find.textContaining('US\$'), findsNothing);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('the hosted web paywall is never chosen for a Play-billed reader', (tester) async {
    final world = await _pump(tester, [_response()], child: const SizedBox());
    final context = tester.element(find.byType(SizedBox).first);
    unawaited(PaywallRouter.openVariant(
      context,
      source: 'usage_page',
      config: PaywallExperimentConfig(variant: PaywallVariant.web, webUrl: Uri.parse('https://example.com/p')),
      record: (_, __) => true,
    ));
    await tester.pumpAndSettle();
    expect(find.byType(WebPaywallPage), findsNothing);
    expect(find.byType(OutlinePaywallPage), findsOneWidget);
    expect(find.byKey(const Key('trial_paywall_proof')), findsNothing);
    expect(world.usage.playBilledPurchaser, isTrue);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('trial paywall with no Play trial offer sells the base plan without trial wording', (tester) async {
    final world = _World([_response()]);
    world.platform.details
      ..clear()
      ..addAll(omiProDetails(withTrial: false));
    addTearDown(world.usage.dispose);
    await world.usage.fetchSubscription();
    await tester.pump();
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
      value: world.usage,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        home: TrialPaywallPage(source: 'test', now: DateTime(2026, 11, 22)),
      ),
    ));
    await tester.pumpAndSettle();
    expect(find.byType(PlayPlansContent), findsOneWidget);
    expect(find.byKey(const Key('trial_paywall_proof')), findsNothing, reason: 'no trial page content, no quotes');
    expect(find.textContaining('free'), findsNothing);
    expect(find.textContaining('₹22,500.00'), findsWidgets);
    world.platform.onLaunch = [playPurchase(PurchaseStatus.purchased)];
    await tester.tap(find.byKey(const Key('play_subscribe')));
    await tester.pumpAndSettle();
    expect(world.platform.launched.single.offerToken, 'token-yearly');
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  Future<_World> pumpTrialPage(WidgetTester tester, List<GooglePlayProductDetails> details) async {
    tester.view.physicalSize = const Size(430, 2400);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final world = _World([_response()]);
    world.platform.details
      ..clear()
      ..addAll(details);
    addTearDown(world.usage.dispose);
    await world.usage.fetchSubscription();
    await tester.pump();
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
      value: world.usage,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        home: TrialPaywallPage(source: 'test', now: DateTime(2026, 11, 22)),
      ),
    ));
    await tester.pumpAndSettle();
    return world;
  }

  testWidgets('trial paywall uses Play\'s own trial length (3 days), never the 7-day constant', (tester) async {
    final world = await pumpTrialPage(tester, omiProDetails(trialPeriod: 'P3D'));
    expect(find.text('In 3 days'), findsOneWidget);
    expect(find.text('Nov 25, 2026'), findsOneWidget); // the day the charge starts
    expect(find.textContaining('7 days'), findsNothing);
    expect(find.text('3 days free, then ₹22,500.00/year'), findsWidgets);
    world.platform.onLaunch = [playPurchase(PurchaseStatus.purchased)];
    await tester.tap(find.byKey(const Key('trial_paywall_cta')));
    await tester.pumpAndSettle();
    expect(world.platform.launched.single.offerToken, 'token-yearly-trial');
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('a plan with no Play free-trial phase gets the plain plans: price, Subscribe, disclosure, no trial',
      (tester) async {
    final world = await pumpTrialPage(tester, omiProDetails(yearlyTrial: false));
    expect(find.byType(PlayPlansContent), findsOneWidget);
    expect(find.byKey(const Key('trial_paywall_cta')), findsNothing);
    expect(find.text('In 7 days'), findsNothing);
    expect(find.byKey(const Key('play_renewal_terms')), findsOneWidget);
    // Yearly is selected and has no trial phase: no trial line, a plain Subscribe of the base plan.
    expect(find.textContaining('days free'), findsNothing);
    world.platform.onLaunch = [playPurchase(PurchaseStatus.purchased)];
    await tester.tap(find.byKey(const Key('play_subscribe')));
    await tester.pumpAndSettle();
    expect(world.platform.launched.single.offerToken, 'token-yearly');
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('a Play client that never answers ends in Retry, not a skeleton forever', (tester) async {
    tester.view.physicalSize = const Size(430, 2400);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final world = _World([_response()], platform: FakePlayPlatform(hang: true));
    addTearDown(world.usage.dispose);
    await world.usage.fetchSubscription();
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
      value: world.usage,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        home: TrialPaywallPage(source: 'test', now: DateTime(2026, 11, 22)),
      ),
    ));
    await tester.pump();
    expect(find.byKey(const Key('play_plans_error')), findsNothing);
    // While Play's offers load: a skeleton, never the constant trial length or its date.
    expect(find.byKey(const Key('trial_paywall_timeline_pending')), findsOneWidget);
    expect(find.byKey(const Key('trial_paywall_timeline')), findsNothing);
    expect(find.text('In 7 days'), findsNothing);
    await tester.pump(playQueryTimeout + const Duration(seconds: 1));
    await tester.pump();
    expect(world.usage.playOffersLoading, isFalse);
    expect(find.byKey(const Key('play_plans_error')), findsOneWidget);
    expect(find.byKey(const Key('trial_paywall_timeline_pending')), findsNothing);
    expect(find.byKey(const Key('trial_paywall_timeline')), findsNothing);
    expect(find.text('In 7 days'), findsNothing);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  test('duplicate sign-in callbacks preserve recovery and count each event once', () {
    final events = <PlayRestoreEvent>[];
    final flow = PlayRestoreFlow(record: (event) async => events.add(event));
    flow.accountChanged(true);
    flow.restored();
    expect(events, isEmpty);
    flow.beginSwitch();
    flow.accountChanged(false);
    flow.accountChanged(true);
    flow.accountChanged(true);
    flow.restored();
    flow.restored();
    expect(events, [PlayRestoreEvent.signInCompleted, PlayRestoreEvent.restoreSucceeded]);
  });

  test('signing out after sign-in ends recovery until a new switch', () {
    final events = <PlayRestoreEvent>[];
    final flow = PlayRestoreFlow(record: (event) async => events.add(event));
    flow.beginSwitch();
    flow.accountChanged(true);
    flow.accountChanged(false);
    flow.accountChanged(true);
    flow.restored();
    expect(events, [PlayRestoreEvent.signInCompleted]);
    flow.beginSwitch();
    flow.accountChanged(true);
    flow.restored();
    expect(events,
        [PlayRestoreEvent.signInCompleted, PlayRestoreEvent.signInCompleted, PlayRestoreEvent.restoreSucceeded]);
  });

  for (final brightness in Brightness.values) {
    testWidgets('verified Play restore and retry states in ${brightness.name}', (tester) async {
      final world = await _pump(tester, [_response()],
          brightness: brightness,
          child: PlayPlansContent(analyticsSource: 'usage_page', hintEnabled: () async => true));
      world.server.answer =
          (_, __) => const PlayVerifyResult('error', code: 'purchase_owned_elsewhere', entitledElsewhere: true);
      world.platform.owned = [playPurchase(PurchaseStatus.restored, token: 'theirs')];
      final restore = find.byKey(const Key('play_restore'));
      final subscribe = find.byKey(const Key('play_subscribe'));
      final seePlans = find.byKey(const Key('play_restore_see_plans'));
      await tester.ensureVisible(restore);
      await tester.tap(restore);
      await tester.pumpAndSettle();
      // The restore result owns the sheet: no Subscribe beside Switch Account.
      expect(find.text('We found your Omi Pro'), findsOneWidget);
      expect(find.text('Switch Account'), findsOneWidget);
      expect(find.text('Contact Support'), findsOneWidget);
      expect(subscribe, findsNothing);
      expect(restore, findsNothing);
      expect(tester.getTopLeft(find.text('Switch Account')).dy, lessThan(tester.getTopLeft(seePlans).dy));
      await captureRenderFrame(tester, 'other-${brightness.name}');
      // See plans is the deliberate way to buy; Restore there brings the result back.
      await tester.tap(seePlans);
      await tester.pumpAndSettle();
      expect(find.text('Switch Account'), findsNothing);
      expect(subscribe, findsOneWidget);
      expect(restore, findsOneWidget);
      await captureRenderFrame(tester, 'plans-${brightness.name}');
      world.server.answer = (_, __) => const PlayVerifyResult('error', code: 'purchase_owned_elsewhere');
      await tester.ensureVisible(restore);
      await tester.tap(restore);
      await tester.pumpAndSettle();
      expect(find.text('Switch Account'), findsNothing);
      expect(find.text('Restore didn’t finish'), findsOneWidget);
      expect(find.text('Try Again'), findsOneWidget);
      expect(find.text('Contact Support'), findsOneWidget);
      expect(subscribe, findsNothing);
      await captureRenderFrame(tester, 'unavailable-${brightness.name}');
      // A retry that fails again stays on the result instead of dropping back to the plans.
      await tester.tap(find.text('Try Again'));
      await tester.pumpAndSettle();
      expect(find.text('Try Again'), findsOneWidget);
      expect(subscribe, findsNothing);
      world.responses[0] = _response(plan: PlanType.unlimitedV2, provider: 'play');
      world.server.answer = (_, __) => const PlayVerifyResult('active');
      await tester.tap(find.text('Try Again'));
      await tester.pumpAndSettle();
      expect(find.text('Try Again'), findsNothing);
      expect(find.byKey(const Key('play_manage_subscription')), findsOneWidget);
      await captureRenderFrame(tester, 'paid-${brightness.name}');
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  }

  testWidgets('Play restore clears a verified notice on account change', (tester) async {
    final world = await _pump(tester, [_response()],
        child: PlayPlansContent(analyticsSource: 'usage_page', hintEnabled: () async => true));
    world.server.answer =
        (_, __) => const PlayVerifyResult('error', code: 'purchase_owned_elsewhere', entitledElsewhere: true);
    world.platform.owned = [playPurchase(PurchaseStatus.restored, token: 'theirs')];
    await tester.tap(find.byKey(const Key('play_restore')));
    await tester.pumpAndSettle();
    expect(find.text('Switch Account'), findsOneWidget);
    world.usage.debugSetSubscription(_response(
        play: const PlayBillingConfig(
            productId: 'omi_pro',
            basePlans: {'monthly': 'month', 'yearly': 'year'},
            trialOfferId: 'trial-7d',
            obfuscatedAccountId: 'other-hash')));
    await tester.pumpAndSettle();
    expect(find.text('Switch Account'), findsNothing);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('Restore says when the purchase belongs to another Omi account', (tester) async {
    final world = await _pump(tester, [_response()]);
    world.server.answer = (_, __) => const PlayVerifyResult('error', code: 'purchase_owned_elsewhere');
    world.platform.owned = [playPurchase(PurchaseStatus.restored, token: 'theirs')];
    await tester.tap(find.byKey(const Key('play_restore')));
    await tester.pumpAndSettle();
    expect(find.text('This Google Play purchase belongs to another Omi account.'), findsOneWidget);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('a Play subscriber on iOS sees Managed in Google Play, not Stripe', (tester) async {
    final world = await _pump(tester, [_response(plan: PlanType.unlimitedV2, provider: 'play', play: null)]);
    expect(world.usage.playBilling, isNull);
    expect(find.byKey(const Key('play_manage_subscription')), findsOneWidget);
    expect(find.text('Billed by Google Play'), findsOneWidget);
    expect(world.usage.checkoutSessions, 0);
  }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

  test('server refusal codes map to plain messages', () async {
    final l10n = await AppLocalizations.delegate.load(const Locale('en'));
    expect(playRefusalMessage(l10n, 'purchase_owned_elsewhere'), contains('another Omi account'));
    expect(playRefusalMessage(l10n, null), contains("couldn't confirm"));
    expect(const PlayVerifyResult('active').retryable, isFalse);
  });

  // ---- prepaid code entry (switch on) -----------------------------------------------------------------

  // ---- "Have a code?" on a Google Play build (the server offers it to every Play build) ---------------

  for (final scale in [1.0, 3.2]) {
    testWidgets('Play build, free reader: "Redeem a prepaid code" sits under Subscribe and Restore (text x$scale)',
        (tester) async {
      final world = await _pump(tester, [_response(prepaidCodeRedeem: true)], textScale: scale);
      expect(tester.takeException(), isNull);
      expect(world.usage.playBilledPurchaser, isTrue);
      expect(world.usage.canRedeemPrepaidCode, isTrue);
      expect(find.byType(PlayPlansContent), findsOneWidget);
      final entry = find.byKey(const ValueKey('prepaid_code_entry'));
      await tester.scrollUntilVisible(entry, 200, scrollable: find.byType(Scrollable).first);
      expect(entry, findsOneWidget);
      expect(find.text('Redeem a prepaid code'), findsOneWidget);
      // Same component and text style as the Stripe sheet's entry.
      final style = tester.widget<Text>(find.text('Redeem a prepaid code')).style!;
      expect(style.fontSize, OmiType.subhead.fontSize);
      expect(style.color, OmiColors.textSecondary);
      final below = tester.getTopLeft(entry).dy;
      expect(below, greaterThan(tester.getBottomLeft(find.byKey(const Key('play_subscribe'))).dy));
      expect(below, greaterThan(tester.getBottomLeft(find.byKey(const Key('play_restore'))).dy));
      // Nothing else: no promo field, link, price or mention of buying elsewhere.
      expect(find.byType(TextField), findsNothing);
      expect(find.textContaining('omi.me'), findsNothing);
      await writeSurfaceRender(tester, 'play-plans-sheet-code-entry-${scale == 1 ? 'default' : 'xxxl'}');
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('Play build, free reader: the trial paywall shows the code entry (text x$scale)', (tester) async {
      await _pump(tester, [_response(prepaidCodeRedeem: true)],
          child: TrialPaywallPage(source: 'test', now: DateTime(2026, 11, 23)), textScale: scale);
      // The test font overflows the paywall's existing timeline row at the largest scale (not this entry,
      // and the same on main); drain it, as prepaid_code_sheet_test does.
      if (scale > 1) tester.takeException();
      expect(tester.takeException(), isNull);
      final entry = find.byKey(const ValueKey('prepaid_code_entry'));
      await tester.scrollUntilVisible(entry, 200, scrollable: find.byType(Scrollable).first);
      await tester.pumpAndSettle();
      if (scale > 1) tester.takeException();
      expect(entry, findsOneWidget);
      expect(find.byKey(const Key('trial_paywall_code_hint')), findsNothing); // the Stripe checkout hint stays off
      await writeSurfaceRender(tester, 'trial-paywall-play-code-entry-${scale == 1 ? 'default' : 'xxxl'}');
      await tester.tap(entry);
      await tester.pumpAndSettle();
      if (scale > 1) tester.takeException();
      expect(find.byKey(const ValueKey('prepaid_code_field')), findsOneWidget);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('Play build: a Play or Stripe subscriber never sees the code entry (text x$scale)', (tester) async {
      for (final paid in [
        _response(plan: PlanType.unlimitedV2, provider: 'play', prepaidCodeRedeem: true),
        _response(plan: PlanType.unlimitedV2, stripeId: 'sub_1', prepaidCodeRedeem: true),
      ]) {
        final world = await _pump(tester, [paid], textScale: scale);
        expect(world.usage.canRedeemPrepaidCode, isFalse);
        expect(find.byKey(const ValueKey('prepaid_code_entry')), findsNothing);
        await _pump(tester, [paid],
            child: TrialPaywallPage(source: 'test', now: DateTime(2026, 11, 23)), textScale: scale);
        if (scale > 1) tester.takeException(); // the paywall's existing timeline overflow, as above
        expect(find.byKey(const ValueKey('prepaid_code_entry')), findsNothing);
      }
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  }

  testWidgets('Play build: a paid plan whose status is not active still sees no code entry', (tester) async {
    final world = await _pump(tester, [
      UserSubscriptionResponse(
        subscription: Subscription(
            plan: PlanType.unlimitedV2, status: SubscriptionStatus.inactive, provider: 'play', currentPeriodEnd: 1),
        transcriptionSecondsUsed: 0,
        transcriptionSecondsLimit: 0,
        wordsTranscribedUsed: 0,
        insightsGainedUsed: 0,
        playBilling: playConfig,
        prepaidCodeRedeem: true,
      )
    ]);
    expect(world.usage.canRedeemPrepaidCode, isFalse);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('Play build: the server not offering it shows no entry anywhere', (tester) async {
    final world = await _pump(tester, [_response()]);
    expect(world.usage.canRedeemPrepaidCode, isFalse);
    expect(find.byKey(const ValueKey('prepaid_code_entry')), findsNothing);
    await _pump(tester, [_response()], child: TrialPaywallPage(source: 'test', now: DateTime(2026, 11, 23)));
    expect(find.byKey(const ValueKey('prepaid_code_entry')), findsNothing);
    expect(find.byKey(const Key('trial_paywall_code_hint')), findsNothing);
    await _pump(tester, [_response()], child: const OutlinePaywallPage(source: 'test'));
    expect(find.byKey(const ValueKey('prepaid_code_entry')), findsNothing);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('Play build: a redeemed code shows the plan end date and no Play purchase, then Play again at term end',
      (tester) async {
    final prepaidPlan = _response(
        plan: PlanType.unlimitedV2,
        stripeId: 'sub_prepaid',
        cancelAtPeriodEnd: true,
        prepaid: true,
        prepaidCodeRedeem: true);
    final world = await _pump(tester, [_response(prepaidCodeRedeem: true)]);
    prepaidCodeRedeemer = (code) async {
      // The server now holds the prepaid plan.
      world.responses
        ..clear()
        ..add(prepaidPlan);
      return ApiSuccess(PrepaidCodeRedemption(plan: 'Omi Pro', endsAt: DateTime(2027, 11, 23), months: 12));
    };
    addTearDown(() => prepaidCodeRedeemer = redeemPrepaidCode);
    final entry = find.byKey(const ValueKey('prepaid_code_entry'));
    await tester.scrollUntilVisible(entry, 200, scrollable: find.byType(Scrollable).first);
    await tester.tap(entry);
    await tester.pumpAndSettle();
    await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), 'OMI-TRYBE-ABCD1234');
    await tester.pump();
    await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
    await tester.pumpAndSettle();
    final success = find.byKey(const ValueKey('prepaid_code_success'));
    expect(success, findsOneWidget);
    expect(find.descendant(of: success, matching: find.textContaining('Your Omi Pro plan ends')), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('prepaid_code_done')));
    await tester.pump(const Duration(seconds: 5)); // the second read after the webhook
    await tester.pumpAndSettle();
    expect(world.usage.canRedeemPrepaidCode, isFalse);
    expect(find.byKey(const ValueKey('plans_sheet_prepaid_ends')), findsOneWidget);
    expect(find.textContaining('Your Omi Pro plan ends'), findsOneWidget);
    expect(find.byType(PlayPlansContent), findsNothing);
    expect(find.byKey(const Key('play_subscribe')), findsNothing);
    expect(find.byKey(const ValueKey('prepaid_code_entry')), findsNothing);
    expect(find.byKey(const ValueKey('plans_sheet_upgrade_button')), findsNothing);

    // The term ended: the plan is Free again and the Play plans come back.
    world.responses
      ..clear()
      ..add(_response(prepaidCodeRedeem: true));
    await world.usage.fetchSubscription(fresh: true);
    await tester.pumpAndSettle();
    expect(find.byType(PlayPlansContent), findsOneWidget);
    expect(find.byKey(const Key('play_subscribe')), findsOneWidget);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  // ---- redeeming from the trial paywall: the success sheet stays, then the paywall closes as redeemed ----

  Future<(_World, List<Object?>)> openTrialAndRedeem(WidgetTester tester) async {
    final results = <Object?>[];
    final prepaidPlan = _response(
        plan: PlanType.unlimitedV2,
        stripeId: 'sub_prepaid',
        cancelAtPeriodEnd: true,
        prepaid: true,
        prepaidCodeRedeem: true);
    final world = await _pump(
      tester,
      [_response(prepaidCodeRedeem: true)],
      child: Builder(
        builder: (context) => TextButton(
          onPressed: () async => results.add(await Navigator.of(context).push<Object?>(
              MaterialPageRoute(builder: (_) => TrialPaywallPage(source: 'test', now: DateTime(2026, 11, 24))))),
          child: const Text('open'),
        ),
      ),
    );
    prepaidCodeRedeemer = (code) async {
      world.responses
        ..clear()
        ..add(prepaidPlan);
      return ApiSuccess(PrepaidCodeRedemption(plan: 'Omi Pro', endsAt: DateTime(2027, 11, 24), months: 12));
    };
    addTearDown(() => prepaidCodeRedeemer = redeemPrepaidCode);
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();
    final entry = find.byKey(const ValueKey('prepaid_code_entry'));
    await tester.scrollUntilVisible(entry, 200, scrollable: find.byType(Scrollable).first);
    await tester.tap(entry);
    await tester.pumpAndSettle();
    await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), 'OMI-TRYBE-ABCD1234');
    await tester.pump();
    await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
    await tester.pumpAndSettle();
    await tester.pump(const Duration(seconds: 5)); // both subscription reads after the redemption
    await tester.pumpAndSettle();
    expect(world.usage.paywallClosedForPlay, isTrue);
    // The success sheet stays on top of the paywall until the reader is done with it.
    expect(find.byKey(const ValueKey('prepaid_code_success')), findsOneWidget);
    expect(find.textContaining('Your Omi Pro plan ends'), findsWidgets);
    expect(find.byType(TrialPaywallPage), findsOneWidget);
    expect(results, isEmpty);
    return (world, results);
  }

  testWidgets('trial paywall: redeem, the success sheet stays, Done closes the paywall as redeemed', (tester) async {
    final (_, results) = await openTrialAndRedeem(tester);
    await tester.tap(find.byKey(const ValueKey('prepaid_code_done')));
    await tester.pumpAndSettle();
    expect(find.byType(TrialPaywallPage), findsNothing);
    expect(results, [true]);
    expect(find.text('open'), findsOneWidget); // the app is usable again
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('trial paywall: redeem, Android back closes the sheet and then the paywall as redeemed', (tester) async {
    final (_, results) = await openTrialAndRedeem(tester);
    await tester.binding.handlePopRoute();
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('prepaid_code_success')), findsNothing);
    expect(find.byType(TrialPaywallPage), findsNothing);
    expect(results, [true]);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  // Outline and the trial downsell have no code entry; their auto-close must still never pop a route above them.
  for (final name in ['outline', 'trial', 'upsell']) {
    testWidgets('$name paywall: paid outside Play while covered closes once, after the cover is gone', (tester) async {
      final results = <Object?>[];
      var paywallPops = 0;
      final observer = _PopCounter((route) {
        if (route.settings.name == 'paywall') paywallPops++;
      });
      final world = _World([_response(play: null)]);
      addTearDown(world.billing.dispose);
      addTearDown(world.usage.dispose);
      world.usage.debugSetAvailablePlans({
        'plans': [
          {
            'id': 'price_year',
            'plan_id': 'unlimited_v2',
            'title': 'Unlimited Annual',
            'interval': 'year',
            'unit_amount': 26991,
            'currency': 'usd',
            'price_string': r'$269.91/yr',
            'is_active': false,
          },
        ],
      });
      await world.usage.fetchSubscription();
      late BuildContext opener;
      await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
        value: world.usage,
        child: MaterialApp(
          navigatorObservers: [observer],
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: const [Locale('en')],
          home: Scaffold(body: Builder(builder: (context) {
            opener = context;
            return const Text('home');
          })),
        ),
      ));
      final offer = PaywallOffer.forUsage(world.usage)!;
      unawaited(Navigator.of(opener)
          .push<Object?>(MaterialPageRoute(
            settings: const RouteSettings(name: 'paywall'),
            builder: (_) => switch (name) {
              'outline' => const OutlinePaywallPage(source: 'test'),
              'trial' => TrialPaywallPage(source: 'test', now: DateTime(2026, 11, 24)),
              _ => Scaffold(body: TrialUpsellContent(offer: offer, price: offer.yearly!, source: 'test')),
            },
          ))
          .then(results.add));
      await tester.pumpAndSettle();
      // Something sits on top of the paywall when the reader turns out to pay outside Play.
      unawaited(Navigator.of(opener)
          .push(MaterialPageRoute(builder: (_) => const Scaffold(body: Text('cover'))))
          .then((_) {}));
      await tester.pumpAndSettle();
      world.responses[0] = _response(plan: PlanType.unlimitedV2, stripeId: 'sub_1');
      await world.usage.fetchSubscription(fresh: true);
      await tester.pumpAndSettle();
      expect(find.text('cover'), findsOneWidget); // never popped by the paywall underneath
      expect(paywallPops, 0);
      await tester.binding.handlePopRoute(); // the reader leaves the cover
      await tester.pumpAndSettle();
      expect(find.text('home'), findsOneWidget);
      expect(paywallPops, 1);
      expect(results, [false]);
      await world.usage.fetchSubscription(fresh: true);
      await tester.pumpAndSettle();
      expect(paywallPops, 1); // exactly once
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  }

  // ---- code entry eligibility: a recoverable payer or a failed latest read sees no entry ---------------

  for (final surface in ['plans', 'trial']) {
    Widget? child() => surface == 'plans' ? null : TrialPaywallPage(source: 'test', now: DateTime(2026, 11, 24));

    testWidgets('$surface: a past-due Stripe agreement (Free with a payment issue) sees no code entry', (tester) async {
      final world = await _pump(
          tester,
          [
            _response(
                stripeId: 'sub_past_due',
                prepaidCodeRedeem: true,
                paymentIssue: const PaymentIssue(status: 'past_due', plan: PlanType.unlimitedV2))
          ],
          child: child());
      expect(world.usage.canRedeemPrepaidCode, isFalse);
      expect(find.byKey(const ValueKey('prepaid_code_entry')), findsNothing);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('$surface: a failed latest read hides the code entry and keeps the Play restrictions', (tester) async {
      final world = await _pump(tester, [_response(prepaidCodeRedeem: true)], child: child());
      expect(world.usage.canRedeemPrepaidCode, isTrue);
      world.responses[0] = null; // the next read fails
      await world.usage.fetchSubscription(fresh: true);
      await tester.pumpAndSettle();
      expect(world.usage.canRedeemPrepaidCode, isFalse);
      expect(find.byKey(const ValueKey('prepaid_code_entry')), findsNothing);
      expect(world.usage.buysThroughPlay, isTrue); // cached Play setup still governs purchases
      expect(find.byType(PaymentWebViewPage), findsNothing);
      // A good read brings it back for a truly Free reader.
      world.responses
        ..clear()
        ..add(_response(prepaidCodeRedeem: true));
      await world.usage.fetchSubscription(fresh: true);
      await tester.pumpAndSettle();
      expect(world.usage.canRedeemPrepaidCode, isTrue);
      expect(find.byKey(const ValueKey('prepaid_code_entry')), findsOneWidget);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  }

  testWidgets('Play build: a prepaid plan never gets the Stripe storefront', (tester) async {
    final world = _World(
        [_response(plan: PlanType.unlimitedV2, stripeId: 'sub_prepaid', cancelAtPeriodEnd: true, prepaid: true)]);
    addTearDown(world.billing.dispose);
    addTearDown(world.usage.dispose);
    await world.usage.fetchSubscription();
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
      value: world.usage,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        home: Scaffold(body: _StorefrontHarness()),
      ),
    ));
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('plans_sheet_prepaid_ends')), findsOneWidget);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  for (final refusal in [
    ('has_plan', 'You already have a plan. Your code was not used. Redeem it after your plan ends.'),
    ('code_used', 'This code has already been used.'),
    ('try_again', 'Something went wrong. Please try again.'),
  ]) {
    testWidgets('Play build: a refused code reads "${refusal.$2}"', (tester) async {
      await _pump(tester, [_response(prepaidCodeRedeem: true)]);
      prepaidCodeRedeemer = (code) async => ApiFailure(
          ApiProblem(ApiProblemKind.rejected, statusCode: refusal.$1 == 'try_again' ? 503 : 409, detail: refusal.$1));
      addTearDown(() => prepaidCodeRedeemer = redeemPrepaidCode);
      final entry = find.byKey(const ValueKey('prepaid_code_entry'));
      await tester.scrollUntilVisible(entry, 200, scrollable: find.byType(Scrollable).first);
      await tester.tap(entry);
      await tester.pumpAndSettle();
      await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), 'OMI-1');
      await tester.pump();
      await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
      await tester.pumpAndSettle();
      expect(find.text(refusal.$2), findsOneWidget);
      expect(find.byKey(const ValueKey('prepaid_code_success')), findsNothing);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  }

  // Google Play cannot apply a discount code: the refusal says so before Subscribe charges the full price.
  for (final (name, child, buy) in [
    ('plans', null, const Key('play_subscribe')),
    ('trial paywall', TrialPaywallPage(source: 'test', now: DateTime(2026, 11, 23)), const Key('trial_paywall_cta')),
  ]) {
    testWidgets('Play build, $name: a discount code is refused plainly, never saved for the purchase', (tester) async {
      final world = await _pump(tester, [_response(prepaidCodeRedeem: true)], child: child);
      world.platform.launchResult = false; // the Play sheet itself is not part of this
      prepaidCodeRedeemer =
          (code) async => const ApiFailure(ApiProblem(ApiProblemKind.rejected, statusCode: 400, detail: 'not_prepaid'));
      addTearDown(() => prepaidCodeRedeemer = redeemPrepaidCode);
      final entry = find.byKey(const ValueKey('prepaid_code_entry'));
      await tester.scrollUntilVisible(entry, 200, scrollable: find.byType(Scrollable).first);
      await tester.tap(entry);
      await tester.pumpAndSettle();
      await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), 'SAVE50');
      await tester.pump();
      await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
      await tester.pumpAndSettle();
      expect(find.text('Only fully prepaid codes can be redeemed here.'), findsOneWidget);
      expect(find.textContaining('Use it when you choose a plan'), findsNothing);

      Navigator.of(tester.element(find.byKey(const ValueKey('prepaid_code_field')))).pop();
      await tester.pumpAndSettle();
      expect(find.textContaining('₹22,500.00'), findsWidgets);
      await tester.tap(find.byKey(buy));
      await tester.pumpAndSettle();
      expect(world.platform.launched, hasLength(1));
      expect(world.usage.checkoutSessions, 0);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  }

  testWidgets('off a Play build nothing changes: the Stripe sheet keeps its own entry', (tester) async {
    final world = await _pump(tester, [_response(play: null, prepaidCodeRedeem: true)]);
    expect(find.byType(PlayPlansContent), findsNothing);
    expect(world.usage.canRedeemPrepaidCode, isTrue);
    expect(find.byKey(const ValueKey('prepaid_code_entry')), findsOneWidget);
    // Server not offering it off Play: no entry.
    final off = await _pump(tester, [_response(play: null)]);
    expect(off.usage.canRedeemPrepaidCode, isFalse);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('switch on: Android before the billing provider is known shows no code entry', (tester) async {
    final usage = UsageProvider();
    addTearDown(usage.dispose);
    expect(usage.billingProviderUnknown, isTrue);
    expect(usage.canRedeemPrepaidCode, isFalse);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('switch on, Stripe reader on Android: one code row, and a discount code moves to the promo field',
      (tester) async {
    final world = await _pump(tester, [_response(play: null, prepaidCodeRedeem: true)]);
    expect(world.usage.canRedeemPrepaidCode, isTrue);
    expect(find.byKey(const ValueKey('prepaid_code_entry')), findsOneWidget);
    expect(find.text('Promo code'), findsNothing);
    prepaidCodeRedeemer =
        (code) async => const ApiFailure(ApiProblem(ApiProblemKind.rejected, statusCode: 400, detail: 'not_prepaid'));
    addTearDown(() => prepaidCodeRedeemer = redeemPrepaidCode);
    await tester.tap(find.byKey(const ValueKey('prepaid_code_entry')));
    await tester.pumpAndSettle();
    await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), 'SAVE50');
    await tester.pump();
    await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('prepaid_code_field')), findsNothing);
    expect(find.byKey(const ValueKey('prepaid_code_entry')), findsNothing);
    expect(find.byKey(const ValueKey('plans_sheet_promo_code')), findsOneWidget);
    expect(find.text('SAVE50'), findsOneWidget);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('switch off: the plans sheet keeps only today\'s promo row', (tester) async {
    await _pump(tester, [_response(play: null)]);
    expect(find.byKey(const ValueKey('prepaid_code_entry')), findsNothing);
    expect(find.text('Promo code'), findsOneWidget);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('a prepaid plan shows only its end date: no resubscribe, upgrade, cancel or payment method',
      (tester) async {
    await _pump(tester, [
      _response(
          play: null,
          plan: PlanType.unlimitedV2,
          stripeId: 'sub_prepaid',
          cancelAtPeriodEnd: true,
          prepaid: true,
          prepaidCodeRedeem: true)
    ]);
    expect(find.byKey(const ValueKey('plans_sheet_prepaid')), findsOneWidget);
    expect(find.byKey(const ValueKey('plans_sheet_prepaid_ends')), findsOneWidget);
    expect(find.textContaining('ends'), findsOneWidget);
    expect(find.textContaining('Resubscribe'), findsNothing);
    expect(find.byKey(const ValueKey('plans_sheet_cancel_reassurance')), findsNothing);
    expect(find.byKey(const ValueKey('plans_sheet_upgrade_button')), findsNothing);
    expect(find.textContaining('payment method'), findsNothing);
    expect(find.textContaining('Cancel'), findsNothing);
    expect(find.byKey(const ValueKey('prepaid_code_entry')), findsNothing);
  }, variant: TargetPlatformVariant.all());

  testWidgets('switch off after a redeem: the prepaid plan still shows only its end date', (tester) async {
    await _pump(tester, [
      _response(
          play: null,
          plan: PlanType.unlimitedV2,
          stripeId: 'sub_prepaid',
          cancelAtPeriodEnd: true,
          prepaid: true,
          prepaidCodeRedeem: false)
    ]);
    expect(find.byKey(const ValueKey('plans_sheet_prepaid_ends')), findsOneWidget);
    expect(find.textContaining('Resubscribe'), findsNothing);
    expect(find.byKey(const ValueKey('prepaid_code_entry')), findsNothing);
  }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));
}
