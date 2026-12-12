import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api/payment.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/plan_storefront_api.dart';
import 'package:omi/env/env.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/plan_storefront.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/settings/widgets/plans/prepaid_code_sheet.dart';
import 'package:omi/pages/settings/widgets/plans_sheet.dart';
import 'package:omi/pages/settings/widgets/plans/storefront_plans_content.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'storefront_plans_content_test.dart' as renders;
import '../helpers/render_shells.dart' as shells;

StorefrontTier _plan(PlanStorefront data, String planId) => data.tiers.firstWhere((tier) => tier.planId == planId);

UserSubscriptionResponse _prepaidOffer({bool enabled = true, bool redeemed = false}) => UserSubscriptionResponse(
      subscription: redeemed
          ? Subscription(
              plan: PlanType.unlimitedV2,
              status: SubscriptionStatus.active,
              prepaid: true,
              currentPeriodEnd: DateTime(2027, 11, 26).millisecondsSinceEpoch ~/ 1000,
            )
          : Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      wordsTranscribedLimit: 0,
      insightsGainedUsed: 0,
      insightsGainedLimit: 0,
      prepaidCodeRedeem: enabled,
    );

class _Usage extends UsageProvider {
  String? checkedOutPrice;
  String? sessionPrice;
  String? upgradedPrice;
  UserSubscriptionResponse? nextSubscription;
  int freshSubscriptionReads = 0;

  @override
  Future<void> fetchSubscription({bool fresh = false}) async {
    if (fresh) freshSubscriptionReads++;
    if (nextSubscription case final response?) debugSetSubscription(response);
  }

  @override
  Future<Map<String, dynamic>?> upgradeUserSubscription({required String priceId, String? promotionCode}) async {
    upgradedPrice = priceId;
    checkedOutPrice = priceId;
    return null;
  }

  @override
  Future<void> loadAvailablePlans() async {}
  @override
  Future<Map<String, dynamic>?> createUserCheckoutSession(
      {required String priceId,
      String? promotionCode,
      int? trialDays,
      String? currency,
      bool superwallPaywall = false}) async {
    sessionPrice = priceId;
    checkedOutPrice = priceId;
    return null; // No browser or real payment in hermetic tests.
  }
}

class _Host extends StatefulWidget {
  const _Host(this.data, {this.gate});
  final Future<bool> Function()? gate;
  final PlanStorefront data;
  @override
  State<_Host> createState() => _HostState();
}

class _HostState extends State<_Host> with TickerProviderStateMixin {
  late final animation = AnimationController(vsync: this);
  @override
  void dispose() {
    animation.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => OmiSheetScaffold(
          child: PlansSheet(
        waveController: animation,
        notesController: animation,
        arrowController: animation,
        arrowAnimation: animation,
        initialStorefront: widget.data,
        readStorefrontGate: widget.gate ?? () async => true,
        analyticsSource: 'budget_80',
        storefrontApi: PlanStorefrontApi(
            baseUrl: 'http://127.0.0.1:1/',
            send: (_) async => http.Response(
                File('test/fixtures/storefront_v2/plus_monthly_yearly_toggle.json').readAsStringSync(), 200)),
      ));
}

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    Env.overrideApiBaseUrl('http://127.0.0.1/');
  });
  tearDown(Env.clearApiBaseUrlOverrideForTesting);

  testWidgets('prepaid redemption stays usable on a compact screen at large text with a keyboard', (tester) async {
    final usage = _Usage();
    addTearDown(usage.dispose);
    usage.debugSetSubscription(_prepaidOffer());
    await renders.pumpSheet(
      tester,
      title: null,
      size: const Size(320, 568),
      scale: 2,
      content: Align(
        alignment: Alignment.bottomCenter,
        child: ChangeNotifierProvider<UsageProvider>.value(
          value: usage,
          child: _Host(PlanStorefront.fromJson(renders.fixture('single_plan_omi_pro'))),
        ),
      ),
    );
    final entry = find.byKey(const ValueKey('prepaid_code_entry'));
    expect(entry.hitTestable(), findsOneWidget);
    expect(tester.getSize(entry).height, greaterThanOrEqualTo(44));
    final plan = find.byKey(const Key('storefront_tier_unlimited_v2'));
    final title = find.descendant(of: plan, matching: find.text('Unlimited'));
    final badge = find.descendant(of: plan, matching: find.text('Recommended'));
    expect(tester.getTopLeft(badge).dy, greaterThan(tester.getBottomLeft(title).dy));
    await renders.capture(tester, '003-mobile-ios-compact-prepaid-entry');
    await tester.tap(entry);
    await tester.pumpAndSettle();
    tester.view.viewInsets = const FakeViewPadding(bottom: 250);
    addTearDown(tester.view.resetViewInsets);
    final field = find.byKey(const ValueKey('prepaid_code_field'));
    final redeem = find.byKey(const ValueKey('prepaid_code_redeem'));
    await tester.pumpAndSettle();
    expect(field.hitTestable(), findsOneWidget);
    await tester.enterText(field, 'OMI-PREPAID-FIXTURE');
    await tester.pump();
    prepaidCodeRedeemer = (_) async => const ApiFailure(ApiProblem(ApiProblemKind.rejected, detail: 'has_plan'));
    addTearDown(() => prepaidCodeRedeemer = redeemPrepaidCode);
    await tester.ensureVisible(redeem);
    await tester.tap(redeem);
    await tester.pumpAndSettle();
    expect(find.textContaining('Your code was not used'), findsOneWidget);
    await tester.ensureVisible(redeem);
    await tester.pumpAndSettle();
    expect(redeem.hitTestable(), findsOneWidget);
    expect(usage.checkedOutPrice, isNull);
    expect(tester.takeException(), isNull);
  });

  testWidgets('storefront redeems an offered prepaid code without starting checkout', (tester) async {
    final usage = _Usage();
    addTearDown(usage.dispose);
    usage.debugSetSubscription(_prepaidOffer(enabled: false));
    final data = PlanStorefront.fromJson(renders.fixture('single_plan_omi_pro'));
    await renders.pumpSheet(
      tester,
      title: null,
      content: Align(
        alignment: Alignment.bottomCenter,
        child: ChangeNotifierProvider<UsageProvider>.value(value: usage, child: _Host(data)),
      ),
    );
    final entry = find.byKey(const ValueKey('prepaid_code_entry'));
    final buy = find.byKey(const Key('storefront_buy_unlimited_v2'));
    expect(entry, findsNothing);
    usage.debugSetSubscription(_prepaidOffer());
    await tester.pump();
    expect(entry, findsOneWidget);
    expect(buy, findsOneWidget);
    expect(tester.getTopLeft(entry).dy, lessThan(tester.getTopLeft(buy).dy));
    await renders.capture(tester, '001-mobile-ios-storefront-prepaid-code');

    final received = <String>[];
    prepaidCodeRedeemer = (code) => redeemPrepaidCode(code, send: (request) async {
          expect(request.method, 'POST');
          expect(Uri.parse(request.url).path, '/v1/payments/prepaid-code/redeem');
          final body = jsonDecode(request.body) as Map<String, dynamic>;
          expect(body.keys, ['code']);
          received.add(body['code'] as String);
          usage.nextSubscription = _prepaidOffer(redeemed: true);
          return http.Response(
              jsonEncode({
                'status': 'redeemed',
                'plan': 'Omi Pro',
                'ends_at': DateTime(2027, 11, 26).millisecondsSinceEpoch ~/ 1000,
                'months': 12,
              }),
              200);
        });
    addTearDown(() => prepaidCodeRedeemer = redeemPrepaidCode);

    await tester.tap(entry);
    await tester.pumpAndSettle();
    await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), 'OMI-PREPAID-FIXTURE');
    await tester.pump();
    await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('prepaid_code_success')), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('prepaid_code_done')));
    await tester.pumpAndSettle();
    await tester.pump(const Duration(seconds: 4));

    expect(received, ['OMI-PREPAID-FIXTURE']);
    expect(usage.checkedOutPrice, isNull);
    expect(find.byKey(const ValueKey('plans_sheet_prepaid_ends')), findsOneWidget);
    expect(tester.getSize(find.byKey(const ValueKey('plans_sheet_prepaid'))).height, lessThan(240));
    expect(entry, findsNothing);
    expect(buy, findsNothing);
    await renders.capture(tester, '002-mobile-ios-storefront-prepaid-active');
  });

  testWidgets('storefront identifies prepaid-only entry and gives truthful discount refusal', (tester) async {
    final usage = _Usage();
    addTearDown(usage.dispose);
    usage.debugSetSubscription(_prepaidOffer());
    final received = <String>[];
    prepaidCodeRedeemer = (code) => redeemPrepaidCode(code, send: (request) async {
          expect(Uri.parse(request.url).path, '/v1/payments/prepaid-code/redeem');
          received.add((jsonDecode(request.body) as Map<String, dynamic>)['code'] as String);
          return http.Response(jsonEncode({'detail': 'not_prepaid'}), 400);
        });
    addTearDown(() => prepaidCodeRedeemer = redeemPrepaidCode);
    await tester.runAsync(shells.loadFonts);
    await shells.pumpRenderApp(
      tester,
      Scaffold(
        body: Align(
          alignment: Alignment.bottomCenter,
          child: _Host(PlanStorefront.fromJson(renders.fixture('single_plan_omi_pro'))),
        ),
      ),
      includeDefaultProviders: false,
      providers: [ChangeNotifierProvider<UsageProvider>.value(value: usage)],
    );
    expect(find.text('Redeem a prepaid code'), findsOneWidget);
    expect(find.text('Have a code?'), findsNothing);
    await tester.tap(find.byKey(const ValueKey('prepaid_code_entry')));
    await tester.pumpAndSettle();
    final field = find.byKey(const ValueKey('prepaid_code_field'));
    await tester.enterText(field, 'OMI-DISCOUNT-FIXTURE');
    await tester.pump();
    await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
    await tester.pumpAndSettle();
    expect(received, ['OMI-DISCOUNT-FIXTURE']);
    expect(find.text('Only fully prepaid codes can be redeemed here.'), findsOneWidget);
    expect(find.textContaining('Use it when you choose a plan'), findsNothing);
    expect(find.text('OMI-DISCOUNT-FIXTURE'), findsOneWidget);
    expect(find.byKey(const ValueKey('prepaid_code_success')), findsNothing);
    expect(usage.checkedOutPrice, isNull);
    await shells.captureRenderFrame(tester, '004-mobile-ios-storefront-discount-refusal',
        outputDir: renders.evidence, pixelRatio: 2);
    await tester.enterText(field, 'OMI-PREPAID-FIXTURE');
    await tester.pump();
    expect(find.text('Only fully prepaid codes can be redeemed here.'), findsNothing);
    expect(tester.takeException(), isNull);
  });

  testWidgets('dismissed redemption keeps checkout unavailable until the response arrives', (tester) async {
    final usage = _Usage();
    addTearDown(usage.dispose);
    usage.debugSetSubscription(_prepaidOffer());
    final redemption = Completer<ApiResult<PrepaidCodeRedemption>>();
    var attempts = 0;
    prepaidCodeRedeemer = (_) {
      attempts++;
      return redemption.future;
    };
    addTearDown(() => prepaidCodeRedeemer = redeemPrepaidCode);
    await renders.pumpSheet(
      tester,
      title: null,
      content: Align(
        alignment: Alignment.bottomCenter,
        child: ChangeNotifierProvider<UsageProvider>.value(
          value: usage,
          child: _Host(PlanStorefront.fromJson(renders.fixture('single_plan_omi_pro'))),
        ),
      ),
    );
    final entry = find.byKey(const ValueKey('prepaid_code_entry'));
    final buy = find.byKey(const Key('storefront_buy_unlimited_v2'));
    final previousCheckout = tester.widget<OmiButton>(buy).onPressed!;
    await tester.tap(entry);
    await tester.pumpAndSettle();
    final field = find.byKey(const ValueKey('prepaid_code_field'));
    await tester.enterText(field, 'OMI-PREPAID-FIXTURE');
    await tester.pump();
    await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
    await tester.pump();
    expect(attempts, 1);
    Navigator.of(tester.element(field)).pop();
    await tester.pumpAndSettle();
    expect(tester.widget<OmiButton>(buy).onPressed, isNull);
    expect(entry, findsNothing);
    previousCheckout();
    await tester.pump();
    expect(usage.checkedOutPrice, isNull);

    // The subscription read still reports Free until the entitlement projects.
    final earlierReads = usage.freshSubscriptionReads;
    redemption.complete(ApiSuccess(PrepaidCodeRedemption(plan: 'Omi Pro', endsAt: DateTime(2027, 11, 26), months: 12)));
    await tester.pumpAndSettle();
    expect(usage.freshSubscriptionReads, earlierReads + 1);
    expect(find.byKey(const ValueKey('plans_sheet_prepaid_ends')), findsOneWidget);
    expect(buy, findsNothing);
    previousCheckout();
    await tester.pump();
    expect(usage.checkedOutPrice, isNull);
    usage.clearUserData();
    usage.debugSetSubscription(_prepaidOffer());
    await tester.pump(const Duration(seconds: 4));
    expect(usage.freshSubscriptionReads, earlierReads + 1);
    expect(entry, findsOneWidget);
    expect(tester.widget<OmiButton>(buy).onPressed, isNotNull);
  });

  testWidgets('prepaid receipt arriving after account switch cannot confirm or refresh the new account',
      (tester) async {
    final usage = _Usage();
    addTearDown(usage.dispose);
    usage.debugSetSubscription(_prepaidOffer());
    final response = Completer<http.Response>();
    var requests = 0;
    prepaidCodeRedeemer = (code) => redeemPrepaidCode(code, send: (_) {
          requests++;
          return response.future;
        });
    addTearDown(() => prepaidCodeRedeemer = redeemPrepaidCode);
    await renders.pumpSheet(
      tester,
      title: null,
      content: Align(
        alignment: Alignment.bottomCenter,
        child: ChangeNotifierProvider<UsageProvider>.value(
          value: usage,
          child: _Host(PlanStorefront.fromJson(renders.fixture('single_plan_omi_pro'))),
        ),
      ),
    );
    await tester.tap(find.byKey(const ValueKey('prepaid_code_entry')));
    await tester.pumpAndSettle();
    final field = find.byKey(const ValueKey('prepaid_code_field'));
    await tester.enterText(field, 'OMI-OLD-ACCOUNT');
    await tester.pump();
    await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
    await tester.pump();
    expect(requests, 1);

    usage.clearUserData();
    usage.debugSetSubscription(_prepaidOffer());
    final readsAtSwitch = usage.freshSubscriptionReads;
    response.complete(http.Response('{"status":"redeemed","plan":"Omi Pro","ends_at":2000000000,"months":12}', 200));
    await tester.pumpAndSettle();
    await tester.pump(const Duration(seconds: 5));
    expect(find.byKey(const ValueKey('prepaid_code_success')), findsNothing);
    expect(find.byKey(const ValueKey('plans_sheet_prepaid_ends')), findsNothing);
    expect(usage.freshSubscriptionReads, readsAtSwitch);
    expect(usage.checkedOutPrice, isNull);
    Navigator.of(tester.element(field)).pop();
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('prepaid_code_entry')), findsOneWidget);
    expect(tester.widget<OmiButton>(find.byKey(const Key('storefront_buy_unlimited_v2'))).onPressed, isNotNull);
  });

  for (final current in ['operator', 'architect', 'legacy']) {
    testWidgets('$current subscription rejects Plus checkout even from a stale tap', (tester) async {
      tester.view.physicalSize = const Size(1000, 2200);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final usage = _Usage();
      addTearDown(usage.dispose);
      final json = jsonDecode(File('test/fixtures/storefront_v2/plus_monthly_yearly_toggle.json').readAsStringSync())
          as Map<String, dynamic>;
      json['current']['plan_id'] = current == 'legacy' ? 'unlimited_v2' : current;
      json['current']['legacy'] = current == 'legacy';
      json['current']['legacy_note'] =
          current == 'legacy' ? "We don't sell this plan anymore, but yours stays exactly as it is." : null;
      json['current']['price_id'] = 'fixture_existing';
      final data = PlanStorefront.fromJson(json);
      usage.debugSetSubscription(UserSubscriptionResponse(
        subscription: Subscription(
            plan: PlanType.fromWire(current == 'legacy' ? 'unlimited_v2' : current), status: SubscriptionStatus.active),
        transcriptionSecondsUsed: 0,
        transcriptionSecondsLimit: 0,
        wordsTranscribedUsed: 0,
        wordsTranscribedLimit: 0,
        insightsGainedUsed: 0,
        insightsGainedLimit: 0,
        availablePlans: [],
      ));
      final price = _plan(data, 'plus').priceFor('year')!;
      usage.debugSetAvailablePlans({
        'plans': [
          {
            'id': price.id,
            'plan_id': 'plus',
            'interval': 'year',
            'unit_amount': price.amountMinor,
            'title': 'Plus',
            'price_string': price.headline,
            'is_active': false
          }
        ]
      });
      await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
          value: usage,
          child: MaterialApp(
              localizationsDelegates: AppLocalizations.localizationsDelegates,
              supportedLocales: AppLocalizations.supportedLocales,
              home: Scaffold(body: _Host(data)))));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('storefront_buy_plus')), findsNothing);
      // Invoke the actual sheet handoff to model a tap queued before subscription refresh.
      await tester
          .widget<StorefrontPlansContent>(find.byType(StorefrontPlansContent))
          .onSelect(_plan(data, 'plus'), price);
      await tester.pumpAndSettle();
      expect(usage.checkedOutPrice, isNull);
      expect(find.text('Confirm Upgrade'), findsNothing);
      expect(find.text('Change Plan'), findsNothing);
      expect(tester.takeException(), isNull);
    });
  }
  testWidgets('architect subscription rejects Operator checkout even from a stale tap', (tester) async {
    tester.view.physicalSize = const Size(1000, 2200);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final usage = _Usage();
    addTearDown(usage.dispose);
    final json = jsonDecode(File('test/fixtures/storefront_v2/plus_monthly_yearly_toggle.json').readAsStringSync())
        as Map<String, dynamic>;
    json['current']['plan_id'] = 'architect';
    json['current']['legacy'] = false;
    json['current']['price_id'] = 'fixture_architect_month';
    final data = PlanStorefront.fromJson(json);
    final price = _plan(data, 'operator').priceFor('month')!;
    usage.debugSetSubscription(UserSubscriptionResponse(
      subscription: Subscription(
          plan: PlanType.architect, status: SubscriptionStatus.active, currentPriceId: 'fixture_architect_month'),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      wordsTranscribedLimit: 0,
      insightsGainedUsed: 0,
      insightsGainedLimit: 0,
      availablePlans: [
        SubscriptionPlan(id: 'operator', title: 'Pro', prices: [
          PricingOption(id: price.id!, title: 'Monthly', priceString: price.headline),
        ])
      ],
    ));
    usage.debugSetAvailablePlans({
      'plans': [
        {
          'id': price.id,
          'plan_id': 'operator',
          'interval': 'month',
          'unit_amount': price.amountMinor,
          'title': 'Pro',
          'price_string': price.headline,
          'is_active': false
        }
      ]
    });
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
        value: usage,
        child: MaterialApp(
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            home: Scaffold(body: _Host(data)))));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('storefront_buy_operator')), findsNothing);
    await tester
        .widget<StorefrontPlansContent>(find.byType(StorefrontPlansContent))
        .onSelect(_plan(data, 'operator'), price);
    await tester.pumpAndSettle();
    expect(usage.checkedOutPrice, isNull);
    expect(usage.sessionPrice, isNull);
    expect(find.text('Change Plan'), findsNothing);
    expect(tester.takeException(), isNull);
  });
  testWidgets('annual subscriber has no monthly buy and a stale monthly tap does not check out', (tester) async {
    tester.view.physicalSize = const Size(1000, 2200);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final usage = _Usage();
    addTearDown(usage.dispose);
    final json = jsonDecode(File('test/fixtures/storefront_v2/plus_annual_current.json').readAsStringSync())
        as Map<String, dynamic>;
    final plusTier =
        (json['tiers'] as List).cast<Map<String, dynamic>>().firstWhere((tier) => tier['plan_id'] == 'plus');
    plusTier['action'] = 'checkout';
    plusTier['cta_label'] = 'Get Plus';
    (plusTier['prices'] as List).insert(0, {
      'price_id': 'price_plus_month',
      'interval': 'month',
      'amount_minor': 1999,
      'currency': 'usd',
      'headline': r'$19.99/month',
      'subline': null,
      'renewal_line': 'Renews monthly until you cancel. Cancel anytime in settings.',
    });
    final data = PlanStorefront.fromJson(json);
    final price = _plan(data, 'plus').priceFor('month')!;
    usage.debugSetSubscription(UserSubscriptionResponse(
      subscription:
          Subscription(plan: PlanType.plus, status: SubscriptionStatus.active, currentPriceId: data.current!.priceId),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      wordsTranscribedLimit: 0,
      insightsGainedUsed: 0,
      insightsGainedLimit: 0,
      availablePlans: [
        SubscriptionPlan(id: 'plus', title: 'Plus', prices: [
          PricingOption(id: price.id!, title: 'Monthly', priceString: price.headline),
        ])
      ],
    ));
    usage.debugSetAvailablePlans({
      'plans': [
        {
          'id': price.id,
          'plan_id': 'plus',
          'interval': 'month',
          'unit_amount': price.amountMinor,
          'title': 'Plus',
          'price_string': price.headline,
          'is_active': false
        }
      ]
    });
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
        value: usage,
        child: MaterialApp(
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            home: Scaffold(body: _Host(data)))));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('storefront_buy_plus')), findsNothing);
    await tester
        .widget<StorefrontPlansContent>(find.byType(StorefrontPlansContent))
        .onSelect(_plan(data, 'plus'), price);
    await tester.pumpAndSettle();
    expect(usage.checkedOutPrice, isNull);
    expect(usage.sessionPrice, isNull);
    expect(find.text('Change Plan'), findsNothing);
    expect(tester.takeException(), isNull);
  });
  testWidgets('tapping Switch to yearly reaches upgrade with the yearly price', (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final usage = _Usage();
    addTearDown(usage.dispose);
    final data = PlanStorefront.fromJson(
        jsonDecode(File('test/fixtures/storefront_v2/plus_monthly_yearly_toggle.json').readAsStringSync()));
    await renders.pumpSheet(tester, data: data);
    final price = _plan(data, 'plus').priceFor('year')!;
    expect(price.ctaLabel, r'Switch to yearly · save US$39.98');
    expect(price.id, 'price_plus_year');
    usage.debugSetSubscription(UserSubscriptionResponse(
      subscription:
          Subscription(plan: PlanType.plus, status: SubscriptionStatus.active, currentPriceId: data.current!.priceId),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      wordsTranscribedLimit: 0,
      insightsGainedUsed: 0,
      insightsGainedLimit: 0,
      availablePlans: [
        SubscriptionPlan(id: 'plus', title: 'Plus', prices: [
          PricingOption(id: price.id!, title: 'Yearly', priceString: price.headline),
        ])
      ],
    ));
    usage.debugSetAvailablePlans({
      'plans': [
        {
          'id': price.id,
          'plan_id': 'plus',
          'interval': 'year',
          'unit_amount': price.amountMinor,
          'title': 'Plus',
          'price_string': price.headline,
          'is_active': false
        }
      ]
    });
    await tester.pumpWidget(RepaintBoundary(
        key: renders.boundaryKey,
        child: ChangeNotifierProvider<UsageProvider>.value(
            value: usage,
            child: MaterialApp(
                debugShowCheckedModeBanner: false,
                theme: buildOmiTheme(brightness: Brightness.dark),
                localizationsDelegates: AppLocalizations.localizationsDelegates,
                supportedLocales: AppLocalizations.supportedLocales,
                home: Scaffold(body: _Host(data))))));
    await tester.pumpAndSettle();
    final button = find.text(r'Switch to yearly · save US$39.98');
    await tester.ensureVisible(button);
    await tester.tap(button.hitTestable());
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    for (final line in price.confirmLines) {
      expect(find.text(line), findsOneWidget);
    }
    expect(usage.upgradedPrice, isNull);
    await renders.capture(tester, '019-mobile-yearly-confirmation.png');
    await tester
        .tap(find.descendant(of: find.byType(OmiAlertDialog), matching: find.text(price.ctaLabel!)).last.hitTestable());
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text('Change Plan'), findsNothing);
    expect(usage.upgradedPrice, price.id);
    expect(usage.sessionPrice, isNull);
    expect(tester.takeException(), isNull);
  });
  testWidgets('cancel scheduled taps only Resubscribe and it checks out the current price', (tester) async {
    tester.view.physicalSize = const Size(1000, 2200);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final usage = _Usage();
    addTearDown(usage.dispose);
    final data = PlanStorefront.fromJson(
        jsonDecode(File('test/fixtures/storefront_v2/cancel_scheduled_plus.json').readAsStringSync()));
    final price = _plan(data, 'plus').priceFor('month')!;
    final pro = _plan(data, 'operator').priceFor('month')!;
    usage.debugSetSubscription(UserSubscriptionResponse(
      subscription: Subscription(
          plan: PlanType.plus, status: SubscriptionStatus.active, cancelAtPeriodEnd: true, currentPriceId: price.id),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      wordsTranscribedLimit: 0,
      insightsGainedUsed: 0,
      insightsGainedLimit: 0,
      availablePlans: [
        SubscriptionPlan(id: 'plus', title: 'Plus', prices: [
          PricingOption(id: price.id!, title: 'Monthly', priceString: price.headline),
        ]),
        SubscriptionPlan(id: 'operator', title: 'Pro', prices: [
          PricingOption(id: pro.id!, title: 'Monthly', priceString: pro.headline),
        ]),
      ],
    ));
    usage.debugSetAvailablePlans({
      'plans': [
        {
          'id': price.id,
          'plan_id': 'plus',
          'interval': 'month',
          'unit_amount': price.amountMinor,
          'title': 'Plus',
          'price_string': price.headline,
          'is_active': true
        },
        {
          'id': pro.id,
          'plan_id': 'operator',
          'interval': 'month',
          'unit_amount': pro.amountMinor,
          'title': 'Pro',
          'price_string': pro.headline,
          'is_active': false
        },
        {
          'id': 'fixture_plus_year',
          'plan_id': 'plus',
          'interval': 'year',
          'unit_amount': 19990,
          'title': 'Plus',
          'price_string': r'$16.66/month',
          'is_active': false
        }
      ]
    });
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
        value: usage,
        child: MaterialApp(
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            home: Scaffold(body: _Host(data)))));
    await tester.pumpAndSettle();
    expect(find.text('Upgrade to Pro'), findsNothing);
    expect(find.textContaining('Switch to yearly'), findsNothing);
    expect(find.byKey(const Key('storefront_year')), findsNothing);
    final buys = find.byWidgetPredicate((widget) {
      final key = widget.key;
      return key is ValueKey<String> && key.value.startsWith('storefront_buy_');
    });
    expect(buys, findsOneWidget);
    expect(find.byKey(const Key('storefront_buy_plus')), findsOneWidget);
    expect(find.text('Resubscribe'), findsOneWidget);
    await tester
        .widget<StorefrontPlansContent>(find.byType(StorefrontPlansContent))
        .onSelect(_plan(data, 'operator'), pro);
    await tester.pumpAndSettle();
    expect(usage.sessionPrice, isNull);
    expect(usage.upgradedPrice, isNull);
    await tester.ensureVisible(find.byKey(const Key('storefront_buy_plus')));
    await tester.tap(buys.hitTestable());
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    // Resubscribe is the action. It must not ask the reader to confirm a plan change.
    expect(find.text('Change Plan'), findsNothing);
    expect(usage.sessionPrice, price.id);
    expect(usage.checkedOutPrice, price.id);
    expect(usage.upgradedPrice, isNull);
    expect(tester.takeException(), isNull);
  });
  testWidgets('payload cancel resubscribes through checkout when UsageProvider is still active', (tester) async {
    tester.view.physicalSize = const Size(1000, 2200);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final usage = _Usage();
    addTearDown(usage.dispose);
    final data = PlanStorefront.fromJson(
        jsonDecode(File('test/fixtures/storefront_v2/cancel_scheduled_plus.json').readAsStringSync()));
    final price = _plan(data, 'plus').priceFor('month')!;
    expect(data.current!.cancelAtPeriodEnd, isTrue);
    usage.debugSetSubscription(UserSubscriptionResponse(
      subscription: Subscription(
          plan: PlanType.plus, status: SubscriptionStatus.active, cancelAtPeriodEnd: false, currentPriceId: price.id),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      wordsTranscribedLimit: 0,
      insightsGainedUsed: 0,
      insightsGainedLimit: 0,
      availablePlans: [
        SubscriptionPlan(id: 'plus', title: 'Plus', prices: [
          PricingOption(id: price.id!, title: 'Monthly', priceString: price.headline),
        ]),
      ],
    ));
    usage.debugSetAvailablePlans({
      'plans': [
        {
          'id': price.id,
          'plan_id': 'plus',
          'interval': 'month',
          'unit_amount': price.amountMinor,
          'title': 'Plus',
          'price_string': price.headline,
          'is_active': true
        },
      ]
    });
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
        value: usage,
        child: MaterialApp(
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            home: Scaffold(body: _Host(data)))));
    await tester.pumpAndSettle();
    expect(find.text('Resubscribe'), findsOneWidget);
    await tester.ensureVisible(find.byKey(const Key('storefront_buy_plus')));
    await tester.tap(find.byKey(const Key('storefront_buy_plus')).hitTestable());
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    await tester.tap(find.text('Change Plan').hitTestable());
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    expect(usage.sessionPrice, price.id);
    expect(usage.upgradedPrice, isNull);
    expect(tester.takeException(), isNull);
  });
  testWidgets('transcription usage legacy does not check out from the sheet', (tester) async {
    tester.view.physicalSize = const Size(1000, 2200);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final usage = _Usage();
    addTearDown(usage.dispose);
    final json = jsonDecode(File('test/fixtures/storefront_v2/plus_monthly_yearly_toggle.json').readAsStringSync())
        as Map<String, dynamic>;
    json['usage']['kind'] = 'transcription';
    final data = PlanStorefront.fromJson(json);
    final price = _plan(data, 'operator').priceFor('month')!;
    usage.debugSetSubscription(UserSubscriptionResponse(
      subscription:
          Subscription(plan: PlanType.plus, status: SubscriptionStatus.active, currentPriceId: 'fixture_plus_month'),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      wordsTranscribedLimit: 0,
      insightsGainedUsed: 0,
      insightsGainedLimit: 0,
      availablePlans: [
        SubscriptionPlan(id: 'operator', title: 'Pro', prices: [
          PricingOption(id: price.id!, title: 'Monthly', priceString: price.headline),
        ])
      ],
    ));
    usage.debugSetAvailablePlans({
      'plans': [
        {
          'id': price.id,
          'plan_id': 'operator',
          'interval': 'month',
          'unit_amount': price.amountMinor,
          'title': 'Pro',
          'price_string': price.headline,
          'is_active': false
        }
      ]
    });
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
        value: usage,
        child: MaterialApp(
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            home: Scaffold(body: _Host(data)))));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('storefront_buy_operator')), findsNothing);
    await tester
        .widget<StorefrontPlansContent>(find.byType(StorefrontPlansContent))
        .onSelect(_plan(data, 'operator'), price);
    await tester.pumpAndSettle();
    expect(usage.sessionPrice, isNull);
    expect(usage.upgradedPrice, isNull);
    expect(find.text('Change Plan'), findsNothing);
    expect(tester.takeException(), isNull);
  });
  testWidgets('flag off keeps Plans & Billing and the storefront flag uses Plans', (tester) async {
    late BuildContext sheetContext;
    await tester.pumpWidget(MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: Builder(builder: (context) {
        sheetContext = context;
        return const SizedBox.shrink();
      }),
    ));
    expect(await plansSheetTitle(sheetContext, sheetEnabled: () async => false), 'Plans & Billing');
    expect(await plansSheetTitle(sheetContext, sheetEnabled: () async => true), 'Plans');
  });
  testWidgets('pending storefront gate does not check out live unlimited', (tester) async {
    tester.view.physicalSize = const Size(1000, 2200);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final usage = _Usage();
    addTearDown(usage.dispose);
    final pending = Completer<bool>();
    final data = PlanStorefront.fromJson(
        jsonDecode(File('test/fixtures/storefront_v2/plus_monthly_yearly_toggle.json').readAsStringSync()));
    usage.debugSetSubscription(UserSubscriptionResponse(
      subscription: Subscription(
          plan: PlanType.unlimited, status: SubscriptionStatus.active, stripeSubscriptionId: 'sub_fixture'),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      wordsTranscribedLimit: 0,
      insightsGainedUsed: 0,
      insightsGainedLimit: 0,
      availablePlans: [
        SubscriptionPlan(id: 'plus', title: 'Plus', prices: [
          PricingOption(id: 'fixture_plus_year', title: 'Yearly', priceString: r'$199.90'),
        ])
      ],
    ));
    usage.debugSetAvailablePlans({
      'plans': [
        {
          'id': 'fixture_unlimited_month',
          'plan_id': 'unlimited',
          'interval': 'month',
          'unit_amount': 1999,
          'title': 'Unlimited',
          'price_string': r'$19.99',
          'is_active': true
        },
        {
          'id': 'fixture_plus_year',
          'plan_id': 'plus',
          'interval': 'year',
          'unit_amount': 19990,
          'title': 'Plus',
          'price_string': r'$199.90',
          'is_active': false
        }
      ]
    });
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
        value: usage,
        child: MaterialApp(
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            home: Scaffold(body: _Host(data, gate: () => pending.future)))));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 50));
    expect(find.byType(StorefrontPlansContent), findsNothing);
    final button = find.byKey(const ValueKey('plans_sheet_upgrade_button'));
    await tester.scrollUntilVisible(button, 200, scrollable: find.byType(Scrollable).first);
    await tester.tap(button.hitTestable());
    await tester.pumpAndSettle();
    expect(usage.checkedOutPrice, isNull);
    expect(usage.sessionPrice, isNull);
    expect(find.byType(OmiAlertDialog), findsNothing);
    pending.complete(false);
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
  });
  testWidgets('unresolved storefront flag paints existing plans sheet', (tester) async {
    final usage = _Usage();
    addTearDown(usage.dispose);
    final pending = Completer<bool>();
    final data = PlanStorefront.fromJson(
        jsonDecode(File('test/fixtures/storefront_v2/plus_monthly_yearly_toggle.json').readAsStringSync()));
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
        value: usage,
        child: MaterialApp(
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            home: Scaffold(body: _Host(data, gate: () => pending.future)))));
    await tester.pump();
    expect(find.byType(StorefrontPlansContent), findsNothing);
    expect(find.byType(OmiLoadingState), findsNothing);
    pending.complete(false);
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
  });
  for (final mismatch in ['none', 'id', 'amount', 'interval']) {
    testWidgets('existing checkout receives exact storefront price only when mismatch=$mismatch', (tester) async {
      tester.view.physicalSize = const Size(1000, 2200);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final usage = _Usage();
      addTearDown(usage.dispose);
      final json = jsonDecode(File('test/fixtures/storefront_v2/plus_monthly_yearly_toggle.json').readAsStringSync())
          as Map<String, dynamic>;
      json['current'] = null;
      final plusTier =
          (json['tiers'] as List).cast<Map<String, dynamic>>().firstWhere((tier) => tier['plan_id'] == 'plus');
      plusTier['is_current'] = false;
      plusTier['action'] = 'checkout';
      plusTier['cta_label'] = 'Get Plus';
      (plusTier['prices'] as List).insert(0, {
        'price_id': 'price_plus_month',
        'interval': 'month',
        'amount_minor': 1999,
        'currency': 'usd',
        'headline': r'$19.99/month',
        'subline': null,
        'renewal_line': 'Renews monthly until you cancel. Cancel anytime in settings.',
      });
      final data = PlanStorefront.fromJson(json);
      final price = _plan(data, 'plus').priceFor('month')!;
      final catalogId = mismatch == 'id' ? 'fixture_different_price' : price.id!;
      usage.debugSetSubscription(UserSubscriptionResponse(
        subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.inactive),
        transcriptionSecondsUsed: 0,
        transcriptionSecondsLimit: 0,
        wordsTranscribedUsed: 0,
        wordsTranscribedLimit: 0,
        insightsGainedUsed: 0,
        insightsGainedLimit: 0,
        availablePlans: [
          SubscriptionPlan(id: 'plus', title: 'Plus', prices: [
            PricingOption(id: catalogId, title: 'Monthly', priceString: price.headline),
          ])
        ],
      ));
      usage.debugSetAvailablePlans({
        'plans': [
          {
            'id': catalogId,
            'plan_id': 'plus',
            'title': 'Plus',
            'interval': mismatch == 'interval' ? 'year' : 'month',
            'unit_amount': mismatch == 'amount' ? price.amountMinor + 1 : price.amountMinor,
            'price_string': price.headline,
            'is_active': false
          },
        ]
      });
      await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
          value: usage,
          child: MaterialApp(
              localizationsDelegates: AppLocalizations.localizationsDelegates,
              supportedLocales: AppLocalizations.supportedLocales,
              home: Scaffold(body: _Host(data)))));
      await tester.pumpAndSettle();
      await tester.ensureVisible(find.byKey(const Key('storefront_other_plans')));
      await tester.tap(find.byKey(const Key('storefront_other_plans')).hitTestable());
      await tester.pumpAndSettle();
      await tester.ensureVisible(find.byKey(const Key('storefront_buy_plus')));
      await tester.tap(find.byKey(const Key('storefront_buy_plus')).hitTestable());
      await tester.pumpAndSettle();
      expect(usage.checkedOutPrice, mismatch == 'none' ? price.id : isNull);
      expect(tester.takeException(), isNull);
    });
  }
}
