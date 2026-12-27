import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:package_info_plus/package_info_plus.dart';

import 'package:omi/backend/http/api/payment.dart' show paymentErrorFromBody;
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/home/widgets/monthly_switch_sheet.dart';
import 'package:omi/pages/home/widgets/payment_issue_row.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/billing/play_billing.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../../spine/c7_registry_test.dart' show RecordingAdapter;
import '../../support/fake_play_billing.dart';
import '../../support/surface_render.dart';

UserSubscriptionResponse _response({
  PlanType plan = PlanType.basic,
  PaymentIssue? issue,
  bool showSubscriptionUi = true,
  PlayBillingConfig? play,
}) =>
    UserSubscriptionResponse(
      subscription: Subscription(plan: plan, status: SubscriptionStatus.active),
      playBilling: play,
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
      showSubscriptionUi: showSubscriptionUi,
      paymentIssue: issue,
    );

const _pastDue = PaymentIssue(status: 'past_due', plan: PlanType.unlimitedV2);
const _trialDeclined = PaymentIssue(status: 'past_due', plan: PlanType.unlimitedV2, kind: 'trial_charge_declined');
const _yearlyPastDue = PaymentIssue(
  status: 'past_due',
  plan: PlanType.unlimitedV2,
  monthlySwitch: MonthlySwitchOffer(
    priceId: 'price_1TuIa81F8wnoWYvw0iX0j5M8',
    amount: 2999,
    currency: 'usd',
    yearlyAmount: 26991,
  ),
);

/// The backend answer and the portal are fakes; the row, its opener and the refresh are real.
class _FakeUsage extends UsageProvider {
  _FakeUsage(this.backend, {this.portalUrl, this.portalReady, super.playBilling})
      : super(subscriptionRequest: () async => backend.current);

  final _Backend backend;
  final String? portalUrl;
  final Completer<void>? portalReady;
  int portalOpens = 0;

  @override
  Future<Map<String, String>?> openCustomerPortal() async {
    portalOpens++;
    await portalReady?.future;
    return portalUrl == null ? null : {'url': portalUrl!};
  }
}

class _Backend {
  _Backend(this.current);
  UserSubscriptionResponse current;
}

Future<_FakeUsage> _pump(
  WidgetTester tester,
  UserSubscriptionResponse response, {
  String? portalUrl,
  double textScale = 1,
  Completer<void>? portalReady,
  MonthlySwitchApplier? applyMonthlySwitch,
  bool inHomeList = false,
}) async {
  final platform = FakePlayPlatform();
  final billing = PlayBilling(platform: () => platform, verify: FakePlayServer().call, store: MemoryTokenStore());
  addTearDown(billing.dispose);
  final usage = _FakeUsage(_Backend(response), portalUrl: portalUrl, portalReady: portalReady, playBilling: billing);
  addTearDown(usage.dispose);
  await usage.fetchSubscription();
  final row = PaymentIssueRow(
    applyMonthlySwitch: applyMonthlySwitch,
    portalPage: (url, onLoaded) => Scaffold(
      body: Column(
        children: [
          Text('portal $url'),
          TextButton(onPressed: onLoaded, child: const Text('Finish loading portal')),
          Builder(
            builder: (context) =>
                TextButton(onPressed: () => Navigator.of(context).pop(), child: const Text('Back to Omi')),
          ),
        ],
      ),
    ),
  );
  await tester.pumpWidget(
    ChangeNotifierProvider<UsageProvider>.value(
      value: usage,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        builder: (context, child) => MediaQuery(
          data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(textScale)),
          child: child!,
        ),
        home: Scaffold(
          body: inHomeList ? CustomScrollView(slivers: [SliverToBoxAdapter(child: row)]) : row,
        ),
      ),
    ),
  );
  return usage;
}

void main() {
  setUpAll(loadSurfaceRenderFonts);
  late RecordingAdapter analytics;
  setUp(() async {
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({});
    PackageInfo.setMockInitialValues(
      appName: 'Omi Test',
      packageName: 'com.omi.test',
      version: '1.0.0',
      buildNumber: '1',
      buildSignature: '',
    );
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    analytics = RecordingAdapter();
    AnalyticsManager.configure(analytics);
    await AnalyticsManager.init();
  });
  tearDown(AnalyticsManager.resetForTesting);

  Future<List<String>> events(WidgetTester tester) async {
    await tester.runAsync(() => AnalyticsManager.flushPending(force: true));
    return analytics.events.map((event) => event.$1).toList();
  }

  final row = find.byKey(const ValueKey('payment_issue_row'));

  /// A declined yearly renewal asks which way back when the row is tapped.
  Future<void> openActions(WidgetTester tester) async {
    await tester.ensureVisible(row);
    await tester.tap(row);
    await tester.pumpAndSettle();
  }

  testWidgets('a past_due renewal shows one row that opens Update', (tester) async {
    tester.view.physicalSize = const Size(402, 300);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await _pump(tester, _response(issue: _pastDue));

    expect(find.byKey(const ValueKey('payment_issue_row')), findsOneWidget);
    expect(find.text('Your card was declined'), findsOneWidget);
    expect(find.text('Update it to get Omi Pro back'), findsOneWidget);
    // A row like every Home row: the whole card is the action, no button on it.
    expect(find.byType(OmiButton), findsNothing);
    expect(find.byIcon(Icons.chevron_right_rounded), findsOneWidget);
    await writeSurfaceRender(tester, 'home-row-payment');
  });

  testWidgets('the same past_due issue switches from keep to get back when grace ends', (tester) async {
    final usage = await _pump(tester, _response(plan: PlanType.unlimitedV2, issue: _pastDue));
    expect(find.text('Update it to keep Omi Pro'), findsOneWidget);
    expect(find.text('Update it to get Omi Pro back'), findsNothing);

    usage.backend.current = _response(issue: _pastDue);
    await usage.fetchSubscription(fresh: true);
    await tester.pump();
    expect(find.text('Update it to keep Omi Pro'), findsNothing);
    expect(find.text('Update it to get Omi Pro back'), findsOneWidget);
  });

  testWidgets('a yearly renewal during grace still offers both actions', (tester) async {
    await _pump(tester, _response(plan: PlanType.unlimitedV2, issue: _yearlyPastDue));
    expect(find.text('Update it to keep Omi Pro'), findsOneWidget);
    await openActions(tester);
    expect(find.byKey(const ValueKey('payment_issue_update')), findsOneWidget);
    expect(find.byKey(const ValueKey('payment_issue_monthly')), findsOneWidget);
  });

  testWidgets('largest text keeps the copy readable and the row reachable on iPhone', (tester) async {
    tester.view.physicalSize = const Size(402, 874);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await _pump(tester, _response(issue: _pastDue),
        portalUrl: 'https://billing.stripe.com/test', textScale: 3.2, inHomeList: true);

    expect(tester.takeException(), isNull);
    for (final text in ['Your card was declined', 'Update it to get Omi Pro back']) {
      expect(tester.renderObject<RenderParagraph>(find.text(text)).didExceedMaxLines, isFalse, reason: text);
    }
    expect(tester.getRect(row).right, lessThanOrEqualTo(402));

    await tester.tap(find.text('Your card was declined'));
    await tester.pumpAndSettle();
    expect(find.text('portal https://billing.stripe.com/test'), findsOneWidget);
  });

  group('a build that sells through Google Play', () {
    testWidgets('grace names the plan without claiming it is paused or directing payment', (tester) async {
      final usage = await _pump(tester, _response(plan: PlanType.unlimitedV2, issue: _pastDue, play: playConfig));
      expect(find.text('Your card was declined'), findsOneWidget);
      expect(find.text('Omi Pro'), findsOneWidget);
      expect(find.textContaining('paused'), findsNothing);
      expect(find.textContaining('Update it'), findsNothing);
      await tester.tap(row);
      await tester.pump();
      expect(usage.portalOpens, 0);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    for (final scale in [1.0, 3.2]) {
      testWidgets('says to update the card on the web and opens nothing (text x$scale)', (tester) async {
        tester.view.physicalSize = const Size(412, 915);
        tester.view.devicePixelRatio = 1;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);
        final usage = await _pump(tester, _response(issue: _yearlyPastDue, play: playConfig),
            portalUrl: 'https://billing.stripe.com/test', textScale: scale, inHomeList: true);

        expect(tester.takeException(), isNull);
        expect(find.text('Your card was declined'), findsOneWidget);
        // One line, no repeat of "Update it".
        expect(find.text('Your Omi Pro plan is paused.'), findsOneWidget);
        // Neutral: no place or way to pay.
        expect(find.textContaining('omi.me'), findsNothing);
        expect(find.textContaining('card at'), findsNothing);
        expect(find.text('Update it to get Omi Pro back'), findsNothing);
        expect(find.textContaining('a month'), findsNothing);
        expect(find.byKey(const ValueKey('payment_issue_update')), findsNothing);
        expect(find.byKey(const ValueKey('payment_issue_monthly')), findsNothing);
        expect(find.byType(OmiButton), findsNothing);
        await writeSurfaceRender(tester, 'payment-issue-row-play-${scale == 1 ? 'default' : 'xxxl'}');

        await tester.tap(find.byKey(const ValueKey('payment_issue_row')));
        await tester.pumpAndSettle();
        expect(usage.portalOpens, 0);
        expect(find.textContaining('portal'), findsNothing);
      }, variant: TargetPlatformVariant.only(TargetPlatform.android));
    }

    testWidgets('no Monthly Shown event for a switch that is hidden', (tester) async {
      await _pump(tester, _response(issue: _yearlyPastDue, play: playConfig));
      await tester.pump();
      final names = await events(tester);
      expect(names, contains('Subscription Payment Issue Shown'));
      expect(names, isNot(contains('Subscription Payment Issue Monthly Shown')));
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('a refresh that only adds Play setup hides Update and Switch to Monthly', (tester) async {
      final usage = await _pump(tester, _response(issue: _yearlyPastDue), portalUrl: 'https://billing.stripe.com/x');
      expect(find.byIcon(Icons.chevron_right_rounded), findsOneWidget);
      usage.backend.current = _response(issue: _yearlyPastDue, play: playConfig);
      await usage.fetchSubscription(fresh: true);
      await tester.pumpAndSettle();
      expect(usage.buysThroughPlay, isTrue);
      expect(find.byIcon(Icons.chevron_right_rounded), findsNothing);
      await tester.tap(row);
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('payment_issue_update')), findsNothing);
      expect(find.byKey(const ValueKey('payment_issue_monthly')), findsNothing);
      expect(find.text('Your Omi Pro plan is paused.'), findsOneWidget);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('an already-open monthly switch sheet charges nothing once Play setup arrives', (tester) async {
      var charges = 0;
      final usage = await _pump(tester, _response(issue: _yearlyPastDue),
          applyMonthlySwitch: ({required priceId, required expectedAmount}) async {
        charges++;
        return {'status': 'ok'};
      });
      await openActions(tester);
      await tester.tap(find.byKey(const ValueKey('payment_issue_monthly')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('monthly_switch_confirm')), findsOneWidget);
      usage.backend.current = _response(issue: _yearlyPastDue, play: playConfig);
      await usage.fetchSubscription(fresh: true);
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('monthly_switch_confirm')));
      await tester.pumpAndSettle();
      expect(charges, 0);
      expect(find.byKey(const Key('monthly_switch_confirm')), findsNothing);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('a portal link that answers after Play setup arrived is never opened', (tester) async {
      final ready = Completer<void>();
      final usage = await _pump(tester, _response(issue: _pastDue),
          portalUrl: 'https://billing.stripe.com/test', portalReady: ready);
      await tester.tap(row);
      await tester.pump();
      usage.backend.current = _response(issue: _pastDue, play: playConfig);
      await usage.fetchSubscription(fresh: true);
      ready.complete();
      await tester.pumpAndSettle();
      expect(usage.portalOpens, 1);
      expect(find.textContaining('portal https://'), findsNothing);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('iOS ignores the Play setup: Update and Switch to Monthly stay', (tester) async {
      await _pump(tester, _response(issue: _yearlyPastDue, play: playConfig));
      await openActions(tester);
      expect(find.byKey(const ValueKey('payment_issue_update')), findsOneWidget);
      expect(find.byKey(const ValueKey('payment_issue_monthly')), findsOneWidget);
      expect(find.text('Your Omi Pro plan is paused.'), findsNothing);
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

    testWidgets('Android without Play setup keeps Update and Switch to Monthly', (tester) async {
      await _pump(tester, _response(issue: _yearlyPastDue));
      await openActions(tester);
      expect(find.byKey(const ValueKey('payment_issue_update')), findsOneWidget);
      expect(find.byKey(const ValueKey('payment_issue_monthly')), findsOneWidget);
      expect(find.text('Your Omi Pro plan is paused.'), findsNothing);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  });

  testWidgets('a legacy plan names that plan, not Omi Pro', (tester) async {
    await _pump(tester, _response(issue: const PaymentIssue(status: 'unpaid', plan: PlanType.operator)));

    expect(find.text('Update it to get Operator back'), findsOneWidget);
  });

  for (final (name, response) in [
    ('active Omi Pro', _response(plan: PlanType.unlimitedV2)),
    ('canceled by choice', _response()),
    ('trial that ended', _response()),
    ('hidden subscription UI', _response(issue: _pastDue, showSubscriptionUi: false)),
  ]) {
    testWidgets('no row for $name', (tester) async {
      await _pump(tester, response);

      expect(find.byKey(const ValueKey('payment_issue_row')), findsNothing);
      expect(find.text('Your card was declined'), findsNothing);
      expect(await events(tester), isEmpty);
    });
  }

  testWidgets('Update opens the billing portal and the row leaves once the invoice is paid', (tester) async {
    final usage =
        await _pump(tester, _response(issue: _pastDue), portalUrl: 'https://billing.stripe.com/p/session/test');

    await tester.tap(row);
    await tester.pumpAndSettle();

    expect(usage.portalOpens, 1);
    expect(find.text('portal https://billing.stripe.com/p/session/test'), findsOneWidget);

    // The reader pays in the portal: the next subscription read has no payment issue.
    usage.backend.current = _response(plan: PlanType.unlimitedV2);
    await tester.tap(find.text('Back to Omi'));
    await tester.pumpAndSettle();

    expect(find.byKey(const ValueKey('payment_issue_row')), findsNothing);
  });

  testWidgets('a portal that cannot open keeps the row and says so', (tester) async {
    final usage = await _pump(tester, _response(issue: _pastDue));

    await tester.tap(row);
    await tester.pumpAndSettle();

    expect(usage.portalOpens, 1);
    expect(find.text('Could not open payment settings. Please try again.'), findsOneWidget);
    expect(find.byKey(const ValueKey('payment_issue_row')), findsOneWidget);
  });

  testWidgets('the row survives a subscription round-trip through toJson', (tester) async {
    final json = _response(issue: _pastDue).toJson();

    expect(json['payment_issue'], {
      'kind': 'renewal_declined',
      'plan': 'unlimited_v2',
      'status': 'past_due',
      'monthly_switch': null,
      'auto_monthly': null,
    });
    expect(UserSubscriptionResponse.fromJson(json).paymentIssue, _pastDue);
    expect(UserSubscriptionResponse.fromJson(_response(issue: _yearlyPastDue).toJson()).paymentIssue, _yearlyPastDue);
  });

  testWidgets('a server that predates the offer still yields the Update-only row', (tester) async {
    final json = _response(issue: _pastDue).toJson();
    (json['payment_issue'] as Map<String, dynamic>).remove('monthly_switch');
    final usage = _FakeUsage(_Backend(UserSubscriptionResponse.fromJson(json)));
    addTearDown(usage.dispose);

    expect(UserSubscriptionResponse.fromJson(json).paymentIssue?.monthlySwitch, isNull);
    await _pump(tester, UserSubscriptionResponse.fromJson(json));
    expect(find.byKey(const ValueKey('payment_issue_monthly')), findsNothing);
    expect(find.text('Update it to get Omi Pro back'), findsOneWidget);
  });

  group('declined first charge after a free trial', () {
    const trialLine = 'Your Omi plan did not start. Update your card to turn it on.';

    testWidgets('has its own line, no price, and Update opens the billing portal', (tester) async {
      tester.view.physicalSize = const Size(402, 300);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      final usage =
          await _pump(tester, _response(issue: _trialDeclined), portalUrl: 'https://billing.stripe.com/p/session/t');

      expect(find.text('Your card was declined'), findsOneWidget);
      expect(find.text(trialLine), findsOneWidget);
      expect(find.text('Update it to get Omi Pro back'), findsNothing);
      expect(find.textContaining(r'$'), findsNothing);
      expect(find.byIcon(Icons.chevron_right_rounded), findsOneWidget);
      await writeSurfaceRender(tester, 'home-row-payment-trial');

      await tester.tap(row);
      await tester.pumpAndSettle();
      expect(usage.portalOpens, 1);
      expect(find.text('portal https://billing.stripe.com/p/session/t'), findsOneWidget);

      // Paid in the portal: the next read has no payment issue and the plan is on.
      usage.backend.current = _response(plan: PlanType.unlimitedV2);
      await tester.tap(find.text('Back to Omi'));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('payment_issue_row')), findsNothing);
    });

    testWidgets('never offers Switch to Monthly, even if a server sent an offer', (tester) async {
      const withOffer = PaymentIssue(
        status: 'past_due',
        plan: PlanType.unlimitedV2,
        kind: 'trial_charge_declined',
        monthlySwitch: MonthlySwitchOffer(
          priceId: 'price_1TuIa81F8wnoWYvw0iX0j5M8',
          amount: 2999,
          currency: 'usd',
          yearlyAmount: 26991,
        ),
      );
      final usage = await _pump(tester, _response(issue: withOffer), portalUrl: 'https://billing.stripe.com/x');

      expect(find.text(trialLine), findsOneWidget);
      await tester.tap(row);
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('payment_issue_monthly')), findsNothing);
      expect(usage.portalOpens, 1);
      expect(await events(tester), isNot(contains('Subscription Payment Issue Monthly Shown')));
    });

    testWidgets('events carry trial_charge_declined; a renewal does not', (tester) async {
      await _pump(tester, _response(issue: _trialDeclined), portalUrl: 'https://billing.stripe.com/x');
      await tester.tap(row);
      await tester.pumpAndSettle();
      await tester.tap(find.text('Finish loading portal'));
      await tester.pumpAndSettle();
      await tester.runAsync(() => AnalyticsManager.flushPending(force: true));

      expect(
        analytics.events.map((e) => (e.$1, e.$2['trial_charge_declined'])).toList(),
        [
          ('Subscription Payment Issue Shown', 1),
          ('Subscription Payment Issue Update Tapped', 1),
          ('Subscription Payment Issue Portal Opened', 1),
        ],
      );
    });

    testWidgets('a renewal Shown event has no trial_charge_declined', (tester) async {
      await _pump(tester, _response(issue: _pastDue));
      await tester.pump();
      await tester.runAsync(() => AnalyticsManager.flushPending(force: true));

      final shown = analytics.events.firstWhere((e) => e.$1 == 'Subscription Payment Issue Shown');
      expect(shown.$2.containsKey('trial_charge_declined'), isFalse);
    });

    testWidgets('largest text keeps the line readable and the row reachable on iPhone', (tester) async {
      tester.view.physicalSize = const Size(402, 874);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      await _pump(tester, _response(issue: _trialDeclined), textScale: 3.2, inHomeList: true);

      expect(tester.takeException(), isNull);
      // The row may be taller than the screen at this size (Home scrolls); it never runs off the side.
      expect(tester.getRect(row).right, lessThanOrEqualTo(402));
      // Every word reads: no "Your car..." or "Your Omi plan did n..." cut.
      for (final text in ['Your card was declined', trialLine]) {
        expect(tester.renderObject<RenderParagraph>(find.text(text)).didExceedMaxLines, isFalse, reason: text);
      }
      await writeSurfaceRender(tester, 'home-row-payment-trial-largest-text');
    });

    testWidgets('a Play build shows the same neutral line and opens nothing', (tester) async {
      final usage = await _pump(tester, _response(issue: _trialDeclined, play: playConfig),
          portalUrl: 'https://billing.stripe.com/test', inHomeList: true);

      expect(find.text('Your Omi Pro plan is paused.'), findsOneWidget);
      expect(find.text(trialLine), findsNothing);
      await tester.tap(row);
      await tester.pumpAndSettle();
      expect(usage.portalOpens, 0);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('the kind survives a round-trip; a missing or unknown kind reads as a renewal', (tester) async {
      final json = _response(issue: _trialDeclined).toJson();
      expect((json['payment_issue'] as Map)['kind'], 'trial_charge_declined');
      expect(UserSubscriptionResponse.fromJson(json).paymentIssue, _trialDeclined);

      (json['payment_issue'] as Map<String, dynamic>).remove('kind');
      expect(UserSubscriptionResponse.fromJson(json).paymentIssue?.isTrialChargeDeclined, isFalse);
      (json['payment_issue'] as Map<String, dynamic>)['kind'] = 'something_new';
      await _pump(tester, UserSubscriptionResponse.fromJson(json));
      expect(find.text('Update it to get Omi Pro back'), findsOneWidget);
    });
  });

  group('declined yearly renewal', () {
    testWidgets('offers the plan monthly price; the row asks Update or Switch to Monthly', (tester) async {
      tester.view.physicalSize = const Size(402, 300);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await _pump(tester, _response(issue: _yearlyPastDue));

      expect(find.text('Your card was declined'), findsOneWidget);
      expect(find.text('Update it, or get Omi Pro back for US\$29.99 a month'), findsOneWidget);
      expect(find.byKey(const ValueKey('payment_issue_monthly')), findsNothing);
      expect(await events(tester), ['Subscription Payment Issue Shown', 'Subscription Payment Issue Monthly Shown']);

      await writeSurfaceRender(tester, 'home-row-payment-monthly');
      await openActions(tester);
      expect(find.byKey(const ValueKey('payment_issue_update')), findsOneWidget);
      expect(find.byKey(const ValueKey('payment_issue_monthly')), findsOneWidget);
      expect(find.text('Switch to Monthly'), findsOneWidget);
      // Update, the main way back, comes first.
      expect(
        tester.getRect(find.byKey(const ValueKey('payment_issue_update'))).top,
        lessThan(tester.getRect(find.byKey(const ValueKey('payment_issue_monthly'))).top),
      );
    });

    testWidgets('both actions stay on screen and separate for screen readers at the largest text', (tester) async {
      tester.view.physicalSize = const Size(402, 874);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final semantics = tester.ensureSemantics();
      // Home shows the row in its scrolling sliver list (conversations_page.dart), so at this size the
      // row may scroll; nothing inside it may clip and each action must scroll fully into view.
      await _pump(tester, _response(issue: _yearlyPastDue), textScale: 3.2, inHomeList: true);
      await openActions(tester);

      expect(tester.takeException(), isNull);
      for (final key in ['payment_issue_monthly', 'payment_issue_update']) {
        await tester.ensureVisible(find.byKey(ValueKey(key)));
        await tester.pumpAndSettle();
        final rect = tester.getRect(find.byKey(ValueKey(key)));
        expect(rect.top, greaterThanOrEqualTo(0));
        expect(rect.right, lessThanOrEqualTo(402));
        expect(rect.bottom, lessThanOrEqualTo(874));
      }
      expect(find.bySemanticsLabel('Switch to Monthly'), findsOneWidget);
      expect(find.bySemanticsLabel('Update'), findsOneWidget);
      // Update, the primary, comes first.
      expect(
        tester.getRect(find.byKey(const ValueKey('payment_issue_update'))).top,
        lessThan(tester.getRect(find.byKey(const ValueKey('payment_issue_monthly'))).top),
      );
      semantics.dispose();
    });

    testWidgets('the sheet shows the plan, what is charged today and the replaced yearly charge', (tester) async {
      await _pump(tester, _response(issue: _yearlyPastDue));
      await openActions(tester);
      await tester.tap(find.byKey(const ValueKey('payment_issue_monthly')));
      await tester.pumpAndSettle();

      expect(find.text('Omi Pro, US\$29.99 a month'), findsOneWidget);
      expect(find.text('Due today'), findsOneWidget);
      expect(find.byKey(const Key('monthly_switch_due_today')), findsOneWidget);
      expect(tester.widget<Text>(find.byKey(const Key('monthly_switch_due_today'))).data, 'US\$29.99');
      expect(
          find.text('Replaces the unpaid US\$269.91 yearly charge. Renews monthly. Cancel anytime.'), findsOneWidget);
      expect(find.byKey(const Key('monthly_switch_cancel')), findsOneWidget);
    });

    testWidgets('at the largest text the sheet scrolls and Confirm stays reachable', (tester) async {
      tester.view.physicalSize = const Size(402, 874);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      var calls = 0;
      await _pump(tester, _response(issue: _yearlyPastDue), textScale: 3.2, inHomeList: true,
          applyMonthlySwitch: ({required priceId, required expectedAmount}) async {
        calls++;
        return {'error': true, 'status_code': 402};
      });
      await openActions(tester);
      await tester.ensureVisible(find.byKey(const ValueKey('payment_issue_monthly')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('payment_issue_monthly')));
      await tester.pumpAndSettle();

      expect(tester.takeException(), isNull);
      // The amount reads whole, under its label.
      expect(tester.widget<Text>(find.byKey(const Key('monthly_switch_due_today'))).data, 'US\$29.99');
      await tester.ensureVisible(find.byKey(const Key('monthly_switch_confirm')));
      await tester.pumpAndSettle();
      final confirm = tester.getRect(find.byKey(const Key('monthly_switch_confirm')));
      expect(confirm.bottom, lessThanOrEqualTo(874));
      await tester.tap(find.byKey(const Key('monthly_switch_confirm')));
      await tester.pumpAndSettle();
      expect(calls, 1);
      expect(tester.takeException(), isNull);
    });

    testWidgets('Cancel closes the sheet without any request', (tester) async {
      var calls = 0;
      await _pump(tester, _response(issue: _yearlyPastDue),
          applyMonthlySwitch: ({required priceId, required expectedAmount}) async {
        calls++;
        return {'status': 'switched'};
      });
      await openActions(tester);
      await tester.tap(find.byKey(const ValueKey('payment_issue_monthly')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('monthly_switch_cancel')));
      await tester.pumpAndSettle();

      expect(calls, 0);
      expect(find.byKey(const Key('monthly_switch_preview')), findsNothing);
      expect(find.byKey(const ValueKey('payment_issue_row')), findsOneWidget);
    });

    testWidgets('Confirm charges only the shown amount once, then the row leaves', (tester) async {
      final requests = <(String, int)>[];
      final answer = Completer<Map<String, dynamic>?>();
      late _FakeUsage usage;
      usage = await _pump(tester, _response(issue: _yearlyPastDue),
          applyMonthlySwitch: ({required priceId, required expectedAmount}) {
        requests.add((priceId, expectedAmount));
        return answer.future;
      });
      await openActions(tester);
      await tester.tap(find.byKey(const ValueKey('payment_issue_monthly')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('monthly_switch_confirm')));
      await tester.pump();
      await tester.tap(find.byKey(const Key('monthly_switch_confirm')), warnIfMissed: false);
      await tester.pump();

      expect(requests, [('price_1TuIa81F8wnoWYvw0iX0j5M8', 2999)]);
      usage.backend.current = _response(plan: PlanType.unlimitedV2);
      answer.complete({'status': 'switched', 'message': "You're on monthly now."});
      await tester.pumpAndSettle();

      expect(find.text("You're on monthly"), findsOneWidget);
      expect(find.text('US\$29.99 paid today. Renews monthly.'), findsOneWidget);
      await tester.tap(find.byKey(const Key('monthly_switch_done_button')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('payment_issue_row')), findsNothing);
      expect(await events(tester), [
        'Subscription Payment Issue Shown',
        'Subscription Payment Issue Monthly Shown',
        'Subscription Payment Issue Monthly Tapped',
        'Subscription Payment Issue Monthly Switched',
      ]);
    });

    testWidgets('a declined card says nothing changed and keeps the row and the retry', (tester) async {
      var calls = 0;
      await _pump(tester, _response(issue: _yearlyPastDue),
          applyMonthlySwitch: ({required priceId, required expectedAmount}) async {
        calls++;
        return {'error': true, 'status_code': 402, 'detail': 'Your card was declined.'};
      });
      await openActions(tester);
      await tester.tap(find.byKey(const ValueKey('payment_issue_monthly')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('monthly_switch_confirm')));
      await tester.pumpAndSettle();

      expect(find.text("Payment declined. Your plan didn't change."), findsOneWidget);
      expect(find.byKey(const Key('monthly_switch_confirm')), findsOneWidget);
      await tester.tap(find.byKey(const Key('monthly_switch_confirm')));
      await tester.pumpAndSettle();
      expect(calls, 2);

      await tester.tap(find.byKey(const Key('monthly_switch_cancel')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('payment_issue_row')), findsOneWidget);
      final names = await events(tester);
      expect(names.where((name) => name == 'Subscription Payment Issue Monthly Failed').length, 2);
      expect(names, isNot(contains('Subscription Payment Issue Monthly Switched')));
    });

    for (final way in ['a swipe down', 'the handle of a screen reader']) {
      testWidgets('$way cannot hide the sheet while the card is being charged', (tester) async {
        final answer = Completer<Map<String, dynamic>?>();
        await _pump(tester, _response(issue: _yearlyPastDue),
            applyMonthlySwitch: ({required priceId, required expectedAmount}) => answer.future);
        await openActions(tester);
        await tester.tap(find.byKey(const ValueKey('payment_issue_monthly')));
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const Key('monthly_switch_confirm')));
        await tester.pump(const Duration(milliseconds: 100));

        if (way == 'a swipe down') {
          await tester.fling(find.byKey(const Key('monthly_switch_due_today')), const Offset(0, 500), 2000);
        } else {
          tester.semantics.tap(find.semantics.byLabel('Dismiss'));
        }
        for (var i = 0; i < 10; i++) {
          await tester.pump(const Duration(milliseconds: 100));
        }
        answer.complete({'error': true, 'status_code': 402, 'detail': 'Your card was declined.'});
        await tester.pumpAndSettle();
        expect(find.text("Payment declined. Your plan didn't change.").hitTestable(), findsOneWidget);

        tester.semantics.tap(find.semantics.byLabel('Dismiss'));
        await tester.pumpAndSettle();
        expect(find.byKey(const Key('monthly_switch_preview')), findsNothing, reason: 'after the answer it closes');
      });
    }

    testWidgets('a refusal hides Confirm and points at Update', (tester) async {
      await _pump(tester, _response(issue: _yearlyPastDue),
          applyMonthlySwitch: ({required priceId, required expectedAmount}) async =>
              {'error': true, 'status_code': 409});
      await openActions(tester);
      await tester.tap(find.byKey(const ValueKey('payment_issue_monthly')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('monthly_switch_confirm')));
      await tester.pumpAndSettle();

      expect(find.text("Switching isn't available right now. Update your card instead."), findsOneWidget);
      expect(find.byKey(const Key('monthly_switch_confirm')), findsNothing);
      expect(find.byKey(const Key('monthly_switch_cancel')), findsOneWidget);
    });

    // The backend's real statuses and top-level shape (backend/routers/payment.py).
    for (final (code, status, body, message, retryable) in [
      (
        'use_google_play',
        409,
        '{"detail": "Subscribe with Google Play in the app.", "code": "use_google_play"}',
        'Subscribe with Google Play in the app.',
        false,
      ),
      (
        'play_on_hold',
        400,
        '{"detail": "You have a Google Play subscription on hold. Fix the payment in Google Play.", '
            '"code": "play_subscription_on_hold"}',
        'You have a Google Play subscription on hold. Fix the payment in Google Play.',
        false,
      ),
      (
        'play_check_unavailable',
        400,
        '{"detail": "We could not check your Google Play subscription. Try again in a minute.", '
            '"code": "play_check_unavailable"}',
        'We could not check your Google Play subscription. Try again in a minute.',
        true,
      ),
    ]) {
      testWidgets('a $code refusal shows the server sentence, never JSON', (tester) async {
        var calls = 0;
        await _pump(tester, _response(issue: _yearlyPastDue),
            applyMonthlySwitch: ({required priceId, required expectedAmount}) async {
          calls++;
          return paymentErrorFromBody(status, body);
        });
        await openActions(tester);
        await tester.tap(find.byKey(const ValueKey('payment_issue_monthly')));
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const Key('monthly_switch_confirm')));
        await tester.pumpAndSettle();

        expect(tester.takeException(), isNull);
        expect(find.text(message), findsOneWidget);
        expect(find.textContaining('{'), findsNothing);
        // A Play check that could not run is transient: Confirm stays so the reader can try again.
        expect(find.byKey(const Key('monthly_switch_confirm')), retryable ? findsOneWidget : findsNothing);
        if (retryable) {
          await tester.tap(find.byKey(const Key('monthly_switch_confirm')));
          await tester.pumpAndSettle();
          expect(calls, 2);
        }
      });
    }

    testWidgets('no answer reads the plan again before claiming a switch', (tester) async {
      late _FakeUsage usage;
      usage = await _pump(tester, _response(issue: _yearlyPastDue),
          applyMonthlySwitch: ({required priceId, required expectedAmount}) async {
        usage.backend.current = _response(plan: PlanType.unlimitedV2); // it landed; the answer was lost
        return null;
      });
      await openActions(tester);
      await tester.tap(find.byKey(const ValueKey('payment_issue_monthly')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('monthly_switch_confirm')));
      await tester.pumpAndSettle();

      expect(find.text("You're on monthly"), findsOneWidget);
    });

    testWidgets('no answer and no change says so and keeps the retry', (tester) async {
      await _pump(tester, _response(issue: _yearlyPastDue),
          applyMonthlySwitch: ({required priceId, required expectedAmount}) async => null);
      await openActions(tester);
      await tester.tap(find.byKey(const ValueKey('payment_issue_monthly')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('monthly_switch_confirm')));
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('monthly_switch_error')), findsOneWidget);
      expect(find.text("You're on monthly"), findsNothing);
      expect(find.byKey(const Key('monthly_switch_confirm')), findsOneWidget);
    });
  });

  group('yearly-decline-step-down test', () {
    const offer = MonthlySwitchOffer(
      priceId: 'price_1TuIa81F8wnoWYvw0iX0j5M8',
      amount: 2999,
      currency: 'usd',
      yearlyAmount: 26991,
    );
    const trialLine = 'Your Omi plan did not start. Update your card to turn it on.';
    const monthlyLine = 'Update it, or get Omi Pro back for US\$29.99 a month';
    // Noon UTC on Dec 14, 2026: the same local day in every time zone a test machine runs in.
    const moveAt = 1797249600;
    const announced = PaymentIssueAutoMonthly(
      arm: 'auto_monthly',
      moveNotBefore: moveAt,
      monthlyAmount: 2999,
      yearlyAmount: 26991,
      currency: 'usd',
    );
    // Read after the app loaded its date symbols.
    String noticeLine() => 'Your yearly payment of US\$269.91 did not go through. On or after '
        '${shortLocalDate(moveAt, 'en')} we will move you to the monthly plan at US\$29.99 a month. '
        'Update your card to stay yearly, or cancel in Update > Manage Payment Method.';

    PaymentIssue trial({PaymentIssueAutoMonthly? test, MonthlySwitchOffer? monthly = offer}) => PaymentIssue(
          status: 'past_due',
          plan: PlanType.unlimitedV2,
          kind: 'trial_charge_declined',
          monthlySwitch: monthly,
          autoMonthly: test,
        );

    late List<(String, String)> exposures;
    late void Function(String, String) realExposure;
    setUp(() {
      exposures = [];
      realExposure = paymentIssueRecordExposure;
      paymentIssueRecordExposure = (key, arm) => exposures.add((key, arm));
    });
    tearDown(() => paymentIssueRecordExposure = realExposure);

    testWidgets('outside the test nothing is reported and the row is unchanged', (tester) async {
      await _pump(tester, _response(issue: _yearlyPastDue));
      await tester.pump();
      expect(find.text(monthlyLine), findsOneWidget);
      expect(exposures, isEmpty);
    });

    testWidgets('control: a trial decline keeps its line and only Update, and reports control', (tester) async {
      final usage = await _pump(
        tester,
        _response(issue: trial(test: const PaymentIssueAutoMonthly(arm: 'control'))),
        portalUrl: 'https://billing.stripe.com/x',
      );
      await tester.pump();

      expect(find.text(trialLine), findsOneWidget);
      expect(find.textContaining(r'$'), findsNothing);
      expect(exposures, [('yearly-decline-step-down', 'control')]);
      await tester.tap(row);
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('payment_issue_monthly')), findsNothing);
      expect(usage.portalOpens, 1);
      expect(await events(tester), isNot(contains('Subscription Payment Issue Monthly Shown')));
    });

    testWidgets('control: a renewal keeps the monthly offer it has today', (tester) async {
      const renewal = PaymentIssue(
        status: 'past_due',
        plan: PlanType.unlimitedV2,
        monthlySwitch: offer,
        autoMonthly: PaymentIssueAutoMonthly(arm: 'control'),
      );
      await _pump(tester, _response(issue: renewal));
      await tester.pump();
      expect(find.text(monthlyLine), findsOneWidget);
      await openActions(tester);
      expect(find.byKey(const ValueKey('payment_issue_monthly')), findsOneWidget);
      expect(exposures, [('yearly-decline-step-down', 'control')]);
    });

    testWidgets('auto_monthly: a trial decline offers Switch to Monthly from the first decline', (tester) async {
      tester.view.physicalSize = const Size(402, 874);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      var charged = 0;
      final usage = await _pump(
        tester,
        _response(issue: trial(test: const PaymentIssueAutoMonthly(arm: 'auto_monthly'))),
        portalUrl: 'https://billing.stripe.com/x',
        applyMonthlySwitch: ({required priceId, required expectedAmount}) async {
          charged = expectedAmount;
          return {'status': 'ok'};
        },
      );
      await tester.pump();

      expect(find.text(monthlyLine), findsOneWidget);
      expect(find.text(trialLine), findsNothing);
      expect(exposures, [('yearly-decline-step-down', 'auto_monthly')]);
      expect(await events(tester), ['Subscription Payment Issue Shown', 'Subscription Payment Issue Monthly Shown']);

      await openActions(tester);
      expect(find.byKey(const ValueKey('payment_issue_update')), findsOneWidget);
      await tester.tap(find.byKey(const ValueKey('payment_issue_monthly')));
      await tester.pumpAndSettle();
      expect(find.text('Omi Pro, US\$29.99 a month'), findsOneWidget);
      expect(tester.widget<Text>(find.byKey(const Key('monthly_switch_due_today'))).data, 'US\$29.99');
      expect(
          find.text('Replaces the unpaid US\$269.91 yearly charge. Renews monthly. Cancel anytime.'), findsOneWidget);

      usage.backend.current = _response(plan: PlanType.unlimitedV2);
      await tester.tap(find.byKey(const Key('monthly_switch_confirm')));
      await tester.pumpAndSettle();
      expect(charged, 2999);
      expect(find.byKey(const Key('monthly_switch_done')), findsOneWidget);
    });

    testWidgets('auto_monthly: Update from a trial decline still tags the trial charge', (tester) async {
      await _pump(
        tester,
        _response(issue: trial(test: const PaymentIssueAutoMonthly(arm: 'auto_monthly'))),
        portalUrl: 'https://billing.stripe.com/x',
      );
      await openActions(tester);
      await tester.tap(find.byKey(const ValueKey('payment_issue_update')));
      await tester.pumpAndSettle();
      await tester.runAsync(() => AnalyticsManager.flushPending(force: true));
      final tapped = analytics.events.firstWhere((e) => e.$1 == 'Subscription Payment Issue Update Tapped');
      expect(tapped.$2['trial_charge_declined'], 1);
    });

    testWidgets('auto_monthly without an offer from the server keeps the trial line and only Update', (tester) async {
      final usage = await _pump(
        tester,
        _response(issue: trial(test: const PaymentIssueAutoMonthly(arm: 'auto_monthly'), monthly: null)),
        portalUrl: 'https://billing.stripe.com/x',
      );
      expect(find.text(trialLine), findsOneWidget);
      await tester.tap(row);
      await tester.pumpAndSettle();
      expect(usage.portalOpens, 1);
    });

    testWidgets('auto_monthly: the announced move names both amounts, the date and the two ways out', (tester) async {
      tester.view.physicalSize = const Size(402, 420);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await _pump(tester, _response(issue: trial(test: announced)),
          portalUrl: 'https://billing.stripe.com/x', inHomeList: true);
      await tester.pump();

      expect(find.text('Your card was declined'), findsOneWidget);
      expect(find.text(noticeLine()), findsOneWidget);
      expect(exposures, [('yearly-decline-step-down', 'auto_monthly')]);

      // Both ways back stay one tap away.
      await openActions(tester);
      expect(find.byKey(const ValueKey('payment_issue_update')), findsOneWidget);
      expect(find.byKey(const ValueKey('payment_issue_monthly')), findsOneWidget);
    });

    testWidgets('grace leads with keep and preserves the announced move and both actions', (tester) async {
      const renewal = PaymentIssue(
        status: 'past_due',
        plan: PlanType.unlimitedV2,
        monthlySwitch: offer,
        autoMonthly: announced,
      );
      final usage = await _pump(tester, _response(plan: PlanType.unlimitedV2, issue: renewal));
      final message = 'Update it to keep Omi Pro\n${noticeLine()}';
      expect(find.text(message), findsOneWidget);
      await openActions(tester);
      expect(find.text(message), findsNWidgets(2));
      expect(find.byKey(const ValueKey('payment_issue_update')), findsOneWidget);
      expect(find.byKey(const ValueKey('payment_issue_monthly')), findsOneWidget);

      Navigator.of(tester.element(find.byKey(const ValueKey('payment_issue_update')))).pop();
      await tester.pumpAndSettle();
      usage.backend.current = _response(issue: renewal);
      await usage.fetchSubscription(fresh: true);
      await tester.pump();
      expect(find.text(noticeLine()), findsOneWidget);
      expect(find.textContaining('Update it to keep'), findsNothing);
    });

    testWidgets('auto_monthly: the notice wraps in full at the largest text', (tester) async {
      tester.view.physicalSize = const Size(402, 874);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await _pump(tester, _response(issue: trial(test: announced)), textScale: 3.2, inHomeList: true);

      expect(tester.takeException(), isNull);
      expect(tester.renderObject<RenderParagraph>(find.text(noticeLine())).didExceedMaxLines, isFalse);
      expect(tester.getRect(row).right, lessThanOrEqualTo(402));
    });

    testWidgets('a notice with a figure missing is not shown', (tester) async {
      const partial = PaymentIssueAutoMonthly(arm: 'auto_monthly', moveNotBefore: moveAt, monthlyAmount: 2999);
      await _pump(tester, _response(issue: trial(test: partial)));
      expect(find.text(monthlyLine), findsOneWidget);
      expect(find.textContaining('On or after'), findsNothing);
    });

    testWidgets('control never shows a notice, even if a server sent its figures', (tester) async {
      const wrong = PaymentIssueAutoMonthly(
        arm: 'control',
        moveNotBefore: moveAt,
        monthlyAmount: 2999,
        yearlyAmount: 26991,
        currency: 'usd',
      );
      await _pump(tester, _response(issue: trial(test: wrong)));
      expect(find.text(trialLine), findsOneWidget);
      expect(find.textContaining('On or after'), findsNothing);
    });

    testWidgets('a Play build keeps its neutral line: no notice, no amounts, nothing opens', (tester) async {
      final usage = await _pump(tester, _response(issue: trial(test: announced), play: playConfig),
          portalUrl: 'https://billing.stripe.com/x');
      await tester.pump();
      expect(find.text('Your Omi Pro plan is paused.'), findsOneWidget);
      expect(find.textContaining(r'$'), findsNothing);
      await tester.tap(row);
      await tester.pumpAndSettle();
      expect(usage.portalOpens, 0);
      expect(find.byKey(const ValueKey('payment_issue_monthly')), findsNothing);
      expect(exposures, [('yearly-decline-step-down', 'auto_monthly')]);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('the arm and the announced move survive a round-trip through toJson', (tester) async {
      final sent = _response(issue: trial(test: announced));
      final read = UserSubscriptionResponse.fromJson(sent.toJson());
      expect(read.paymentIssue, sent.paymentIssue);
      expect(read.paymentIssue?.autoMonthly?.announcesMove, isTrue);
      final control = UserSubscriptionResponse.fromJson(
          _response(issue: trial(test: const PaymentIssueAutoMonthly(arm: 'control'))).toJson());
      expect(control.paymentIssue?.autoMonthly?.isAutoMonthly, isFalse);
      expect(control.paymentIssue?.offersMonthlySwitch, isFalse);
      expect(UserSubscriptionResponse.fromJson(_response(issue: _trialDeclined).toJson()).paymentIssue?.autoMonthly,
          isNull);
    });
  });

  testWidgets('shown counts a visible issue once across refreshes and again after it reappears', (tester) async {
    final usage = await _pump(tester, _response(issue: _pastDue));
    await usage.fetchSubscription();
    await tester.pump();
    expect(await events(tester), ['Subscription Payment Issue Shown']);

    usage.backend.current = _response();
    await usage.fetchSubscription();
    await tester.pump();
    usage.backend.current = _response(issue: _pastDue);
    await usage.fetchSubscription();
    await tester.pump();
    expect(await events(tester), ['Subscription Payment Issue Shown', 'Subscription Payment Issue Shown']);
  });

  testWidgets('a pending portal URL is discarded when the account changes', (tester) async {
    final portalReady = Completer<void>();
    final usage = await _pump(tester, _response(issue: _pastDue),
        portalUrl: 'https://billing.stripe.com/test', portalReady: portalReady);
    await tester.tap(row);
    expect(usage.portalOpens, 1);
    usage.clearUserData();
    usage.debugSetSubscription(_response(issue: _pastDue));
    portalReady.complete();
    await tester.pumpAndSettle();
    expect(find.text('Finish loading portal'), findsNothing);
    expect(row, findsOneWidget);
  });

  testWidgets('tapped counts once and portal opened waits for successful page load', (tester) async {
    final portalReady = Completer<void>();
    await _pump(tester, _response(issue: _pastDue),
        portalUrl: 'https://billing.stripe.com/test', portalReady: portalReady);
    await tester.tap(row);
    await tester.tap(row);
    portalReady.complete();
    await tester.pumpAndSettle();

    expect(await events(tester), ['Subscription Payment Issue Shown', 'Subscription Payment Issue Update Tapped']);
    await tester.tap(find.text('Finish loading portal'));
    await tester.pump();
    expect(await events(tester), [
      'Subscription Payment Issue Shown',
      'Subscription Payment Issue Update Tapped',
      'Subscription Payment Issue Portal Opened',
    ]);
    expect(analytics.events.every((event) => event.$1.toLowerCase().contains('subscri')), isTrue);
  });

  testWidgets('a failed portal attempt has no opened event and keeps the visible issue', (tester) async {
    await _pump(tester, _response(issue: _pastDue));
    await tester.tap(row);
    await tester.pumpAndSettle();

    expect(await events(tester), ['Subscription Payment Issue Shown', 'Subscription Payment Issue Update Tapped']);
    expect(find.byKey(const ValueKey('payment_issue_row')), findsOneWidget);
  });
}
