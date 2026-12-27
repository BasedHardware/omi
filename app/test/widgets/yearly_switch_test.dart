import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/payment.dart' show paymentErrorFromBody;
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/gen/payments_wire.g.dart' as wire;
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/settings/widgets/yearly_switch.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/experiments/yearly_switch_prompt_gate.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import 'package:omi/app_globals.dart';

import '../helpers/render_shells.dart';
import '../support/recording_analytics.dart';

final _now = DateTime.utc(2026, 10, 26, 12);
const _play = PlayBillingConfig(
  productId: 'omi_pro',
  basePlans: {'monthly': 'month', 'yearly': 'year'},
  trialOfferId: 'trial-7d',
  obfuscatedAccountId: 'acct-hash',
);
final int _prorationDate = _now.millisecondsSinceEpoch ~/ 1000;
final int _renewsAt = DateTime.utc(2027, 10, 26, 12).millisecondsSinceEpoch ~/ 1000;

wire.GeneratedYearlySwitchResponse _offer({
  bool eligible = true,
  String reason = 'eligible',
  bool firstBillingPeriod = false,
  bool preview = false,
  int amountDueToday = 24492,
  int? prorationDate,
  int? firstYearAmount,
  String? experimentArm,
  int? renewsAt,
}) =>
    wire.GeneratedYearlySwitchResponse(
      eligible: eligible,
      reason: reason,
      planId: eligible ? 'unlimited_v2' : null,
      priceId: eligible ? 'price_unlimited_year' : null,
      currency: eligible ? 'usd' : null,
      monthlyAmount: eligible ? 2999 : null,
      yearlyAmount: eligible ? 26991 : null,
      savingsAmount: eligible ? 8997 : null,
      firstBillingPeriod: eligible ? firstBillingPeriod : null,
      amountDueToday: eligible && preview ? amountDueToday : null,
      renewsAt: eligible && preview ? (renewsAt ?? _renewsAt) : null,
      prorationDate: eligible && preview ? (prorationDate ?? _prorationDate) : null,
      firstYearAmount: eligible ? firstYearAmount : null,
      experimentArm: experimentArm,
    );

/// Answers like GET /v1/payments/yearly-switch and the plan-change endpoint.
class _Backend {
  _Backend({this.offer, this.previewFailures = 0, this.switchResult = const {'status': 'success'}});

  wire.GeneratedYearlySwitchResponse? offer;
  int previewFailures;
  Map<String, dynamic>? switchResult;
  int amountDueToday = 24492;
  int? renewsAt;

  /// What a plain lookup answers after a switch whose response was lost (null: unreadable).
  wire.GeneratedYearlySwitchResponse? Function()? afterSwitch;
  final loads = <bool>[];
  final switches = <(String, int, int)>[];
  final firstYearOffers = <bool>[];
  int _previews = 0;

  Future<wire.GeneratedYearlySwitchResponse?> load({bool preview = false}) async {
    loads.add(preview);
    final base = offer;
    if (!preview && switches.isNotEmpty && afterSwitch != null) return afterSwitch!();
    if (base == null) return null;
    if (!preview) return base;
    if (previewFailures > 0) {
      previewFailures--;
      return null;
    }
    // Each preview is a new Stripe proration date, one second after the last.
    return _offer(
      eligible: base.eligible,
      reason: base.reason,
      preview: true,
      amountDueToday: amountDueToday,
      prorationDate: _prorationDate + _previews++,
      firstYearAmount: base.firstYearAmount,
      experimentArm: base.experimentArm,
      renewsAt: renewsAt,
    );
  }

  Future<Map<String, dynamic>?> apply({
    required String priceId,
    required int prorationDate,
    required int expectedAmountDue,
    required bool firstYearOffer,
  }) async {
    switches.add((priceId, prorationDate, expectedAmountDue));
    firstYearOffers.add(firstYearOffer);
    return switchResult;
  }
}

class _Usage extends UsageProvider {
  int fetches = 0;

  @override
  Future<void> fetchSubscription({bool fresh = false}) async => fetches++;

  @override
  Future<void> loadAvailablePlans() async {}
}

/// A monthly subscriber 5 days into the month.
final int _monthlyPeriodEnd = _now.add(const Duration(days: 25)).millisecondsSinceEpoch ~/ 1000;

/// Only the list Home's row reads; the real provider needs the conversation service stack.
class _Conversations extends ChangeNotifier implements ConversationProvider {
  _Conversations(Duration? newestAge)
      : conversations = [
          if (newestAge != null)
            ServerConversation(
              id: 'c1',
              createdAt: DateTime.now().subtract(newestAge),
              startedAt: DateTime.now().subtract(newestAge),
              status: ConversationStatus.completed,
              structured: Structured('Standup', 'Notes.'),
            ),
        ];

  @override
  List<ServerConversation> conversations;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// A renewal [days] from now, in Stripe's seconds.
int _renewsIn(int days) => DateTime.now().add(Duration(days: days)).millisecondsSinceEpoch ~/ 1000;

/// Settings' group around the row, as the drawer builds it.
class _SettingsHost extends StatefulWidget {
  const _SettingsHost({super.key, required this.backend, required this.enabled});

  final _Backend backend;
  final bool enabled;

  @override
  State<_SettingsHost> createState() => _SettingsHostState();
}

class _SettingsHostState extends State<_SettingsHost> {
  late final _offer = YearlySwitchSettingsOffer(
    onChanged: () => setState(() {}),
    load: widget.backend.load,
    apply: widget.backend.apply,
    enabled: () async => widget.enabled,
  );

  @override
  void dispose() {
    _offer.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final row = _offer.row(context, context.watch<UsageProvider>());
    return OmiSettingsGroup(children: [if (row != null) row, const OmiSettingsRow(title: 'Plan & Usage')]);
  }
}

Future<_Usage> _pump(
  WidgetTester tester,
  Widget child, {
  SubscriptionStatus status = SubscriptionStatus.active,
  int? periodEnd,
  PlayBillingConfig? play,
  ConversationProvider? conversations,
  HomeProvider? tabs,
}) async {
  tester.view.physicalSize = const Size(430, 932);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  final usage = _Usage();
  addTearDown(usage.dispose);
  usage.debugSetSubscription(
    UserSubscriptionResponse(
      subscription: Subscription(
        plan: PlanType.unlimitedV2,
        status: status,
        stripeSubscriptionId: 'sub_monthly',
        currentPriceId: 'price_unlimited_month',
        currentPeriodEnd: periodEnd ?? _monthlyPeriodEnd,
      ),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
      playBilling: play,
    ),
  );
  await tester.pumpWidget(
    MultiProvider(
      providers: [
        ChangeNotifierProvider<UsageProvider>.value(value: usage),
        if (conversations != null) ChangeNotifierProvider<ConversationProvider>.value(value: conversations),
        if (tabs != null) ChangeNotifierProvider<HomeProvider>.value(value: tabs),
      ],
      child: MaterialApp(
        theme: buildOmiTheme(),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        locale: const Locale('en'),
        home: Scaffold(body: ListView(children: [child])),
      ),
    ),
  );
  await tester.pumpAndSettle();
  return usage;
}

AppLocalizations _l10n(WidgetTester tester) => AppLocalizations.of(tester.element(find.byType(Scaffold).first));

String _renewsLabel(WidgetTester tester) => OmiDateFormat.of(tester.element(find.byType(Scaffold).first))
    .date(DateTime.fromMillisecondsSinceEpoch(_renewsAt * 1000));

void main() {
  setUpAll(loadFonts);
  late RecordingAnalytics analytics;
  late List<(String, String)> exposures;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    analytics = RecordingAnalytics();
    AnalyticsManager.configure(analytics.adapter);
    await AnalyticsManager.init();
    YearlySwitchOffers.clear();
    YearlySwitchHomeRow.resetSession();
    YearlySwitchSettingsOffer.resetSession();
    YearlySwitchPromptGate.resetSession();
    exposures = [];
    yearlySwitchRecordExposure = (key, arm) => exposures.add((key, arm));
  });

  tearDown(AnalyticsManager.resetForTesting);

  group('Plans & Billing row', () {
    testWidgets('a monthly subscriber sees the saving and confirms the exact preview', (tester) async {
      final backend = _Backend(offer: _offer());
      final usage = await _pump(tester, YearlySwitchPlansRow(load: backend.load, apply: backend.apply));
      final l10n = _l10n(tester);

      expect(find.text(l10n.yearlySwitchTitle), findsOneWidget);
      expect(find.text(l10n.yearlySwitchRowSavings('US\$89.97')), findsOneWidget);
      analytics.expectSingle('Subscription Yearly Switch Shown', {'surface': 'plans'});

      await tester.tap(find.byKey(const Key('yearly_switch_plans_row')));
      await tester.pumpAndSettle();

      analytics.expectSingle('Subscription Yearly Switch Opened', {'surface': 'plans'});
      expect(backend.loads, [false, true]);
      expect(find.text(l10n.yearlySwitchPlanValue('Omi Pro', 'US\$269.91')), findsOneWidget);
      expect(find.text('US\$244.92'), findsOneWidget);
      expect(find.text(_renewsLabel(tester)), findsOneWidget);
      expect(find.text(l10n.yearlySwitchCreditNote), findsOneWidget);
      expect(find.byKey(const Key('yearly_switch_cancel')), findsOneWidget);

      await tester.tap(find.byKey(const Key('yearly_switch_confirm')));
      await tester.pumpAndSettle();

      // The switch is charged at the date Stripe previewed, for the amount on screen only.
      expect(backend.switches, [('price_unlimited_year', _prorationDate, 24492)]);
      expect(find.text(l10n.yearlySwitchDoneTitle), findsOneWidget);
      expect(find.text(l10n.yearlySwitchDoneBody('US\$244.92', _renewsLabel(tester))), findsOneWidget);
      expect(usage.fetches, 1);
      analytics.expectSingle('Subscription Yearly Switch Confirmed', {'surface': 'plans'});
      analytics.expectSingle('Subscription Yearly Switch Succeeded', {'surface': 'plans'});

      await tester.tap(find.byKey(const Key('yearly_switch_done_button')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('yearly_switch_plans_row')), findsNothing);
    });

    for (final way in ['a swipe down', 'the handle of a screen reader']) {
      testWidgets('$way cannot hide the sheet while the card is being charged', (tester) async {
        final backend = _Backend(offer: _offer());
        final charge = Completer<Map<String, dynamic>?>();
        await _pump(
          tester,
          YearlySwitchPlansRow(
            load: backend.load,
            apply: ({
              required String priceId,
              required int prorationDate,
              required int expectedAmountDue,
              required bool firstYearOffer,
            }) =>
                charge.future,
          ),
        );
        final l10n = _l10n(tester);
        await tester.tap(find.byKey(const Key('yearly_switch_plans_row')));
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const Key('yearly_switch_confirm')));
        await tester.pump(const Duration(milliseconds: 100));

        if (way == 'a swipe down') {
          await tester.fling(find.text('US\$244.92'), const Offset(0, 500), 2000);
        } else {
          tester.semantics.tap(find.semantics.byLabel('Dismiss'));
        }
        for (var i = 0; i < 10; i++) {
          await tester.pump(const Duration(milliseconds: 100));
        }
        charge.complete({'error': true, 'status_code': 402});
        await tester.pumpAndSettle();

        expect(find.text(l10n.yearlySwitchDeclined).hitTestable(), findsOneWidget);
        tester.semantics.tap(find.semantics.byLabel('Dismiss'));
        await tester.pumpAndSettle();
        expect(find.byKey(const Key('yearly_switch_confirm')), findsNothing, reason: 'after the answer it closes');
      });
    }

    testWidgets('a declined card keeps the reader on monthly and lets them try again', (tester) async {
      final backend = _Backend(
        offer: _offer(),
        switchResult: {'error': true, 'status_code': 402, 'detail': 'Your card was declined.'},
      );
      final usage = await _pump(tester, YearlySwitchPlansRow(load: backend.load, apply: backend.apply));
      final l10n = _l10n(tester);

      await tester.tap(find.byKey(const Key('yearly_switch_plans_row')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('yearly_switch_confirm')));
      await tester.pumpAndSettle();

      expect(find.text(l10n.yearlySwitchDeclined), findsOneWidget);
      expect(find.text(l10n.yearlySwitchDoneTitle), findsNothing);
      expect(usage.fetches, 0);
      analytics.expectSingle('Subscription Yearly Switch Failed', {'surface': 'plans', 'reason': 'declined'});

      // A second try re-previews first (a fresh proration date and idempotency key), same amount: it goes through.
      backend.switchResult = {'status': 'success'};
      await tester.tap(find.byKey(const Key('yearly_switch_confirm')));
      await tester.pumpAndSettle();
      expect(backend.loads, [false, true, true]);
      expect(backend.switches, [
        ('price_unlimited_year', _prorationDate, 24492),
        ('price_unlimited_year', _prorationDate + 1, 24492),
      ]);
      expect(find.text(l10n.yearlySwitchDoneTitle), findsOneWidget);
    });

    testWidgets('a retry whose amount moved shows the new amount and charges nothing until confirmed', (tester) async {
      final backend = _Backend(offer: _offer(), switchResult: {'error': true, 'status_code': 409});
      await _pump(tester, YearlySwitchPlansRow(load: backend.load, apply: backend.apply));
      await tester.tap(find.byKey(const Key('yearly_switch_plans_row')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('yearly_switch_confirm')));
      await tester.pumpAndSettle();
      expect(backend.switches, hasLength(1));

      backend.amountDueToday = 24312;
      backend.switchResult = {'status': 'success'};
      await tester.tap(find.byKey(const Key('yearly_switch_confirm')));
      await tester.pumpAndSettle();
      expect(find.text('US\$243.12'), findsOneWidget);
      expect(find.text('US\$244.92'), findsNothing);
      expect(backend.switches, hasLength(1));

      await tester.tap(find.byKey(const Key('yearly_switch_confirm')));
      await tester.pumpAndSettle();
      expect(backend.switches.last, ('price_unlimited_year', _prorationDate + 1, 24312));
      expect(find.text(_l10n(tester).yearlySwitchDoneTitle), findsOneWidget);
    });

    testWidgets('a lost response is settled by reading Stripe again, never guessed', (tester) async {
      final backend = _Backend(offer: _offer(), switchResult: null)
        ..afterSwitch = () => _offer(eligible: false, reason: 'not_monthly');
      final usage = await _pump(tester, YearlySwitchPlansRow(load: backend.load, apply: backend.apply));
      await tester.tap(find.byKey(const Key('yearly_switch_plans_row')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('yearly_switch_confirm')));
      await tester.pumpAndSettle();
      // The switch landed even though its response was lost: the reader sees it, not an error.
      expect(find.text(_l10n(tester).yearlySwitchDoneTitle), findsOneWidget);
      expect(usage.fetches, 1);
      analytics.expectSingle('Subscription Yearly Switch Succeeded', {'surface': 'plans'});
    });

    testWidgets('an unreadable outcome does not claim the reader is still monthly', (tester) async {
      final backend = _Backend(offer: _offer(), switchResult: null)..afterSwitch = () => null;
      await _pump(tester, YearlySwitchPlansRow(load: backend.load, apply: backend.apply));
      final l10n = _l10n(tester);
      await tester.tap(find.byKey(const Key('yearly_switch_plans_row')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('yearly_switch_confirm')));
      await tester.pumpAndSettle();
      expect(find.text(l10n.somethingWentWrong), findsOneWidget);
      expect(find.text(l10n.yearlySwitchFailed), findsNothing);
      expect(find.text(l10n.yearlySwitchDoneTitle), findsNothing);
    });

    testWidgets('a refused or failed switch says nothing changed', (tester) async {
      final backend = _Backend(offer: _offer(), switchResult: {'error': true, 'status_code': 409});
      await _pump(tester, YearlySwitchPlansRow(load: backend.load, apply: backend.apply));
      final l10n = _l10n(tester);
      await tester.tap(find.byKey(const Key('yearly_switch_plans_row')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('yearly_switch_confirm')));
      await tester.pumpAndSettle();
      expect(find.text(l10n.yearlySwitchFailed), findsOneWidget);
      analytics.expectSingle('Subscription Yearly Switch Failed', {'surface': 'plans', 'reason': 'refused'});

      backend.switchResult = null;
      await tester.tap(find.byKey(const Key('yearly_switch_confirm')));
      await tester.pumpAndSettle();
      expect(find.text(l10n.yearlySwitchFailed), findsOneWidget);
      expect(analytics.propertiesOf('Subscription Yearly Switch Failed').last['reason'], 'error');
    });

    for (final (code, body, message) in [
      (
        'use_google_play',
        '{"detail": "Subscribe with Google Play in the app.", "code": "use_google_play"}',
        'Subscribe with Google Play in the app.',
      ),
      (
        'play_on_hold',
        '{"detail": "You have a Google Play subscription on hold. Fix the payment in Google Play.", '
            '"code": "play_subscription_on_hold"}',
        'You have a Google Play subscription on hold. Fix the payment in Google Play.',
      ),
    ]) {
      testWidgets('a $code refusal shows the server sentence, never JSON', (tester) async {
        final backend = _Backend(offer: _offer(), switchResult: paymentErrorFromBody(403, body));
        await _pump(tester, YearlySwitchPlansRow(load: backend.load, apply: backend.apply));
        await tester.tap(find.byKey(const Key('yearly_switch_plans_row')));
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const Key('yearly_switch_confirm')));
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull);
        expect(find.text(message), findsOneWidget);
        expect(find.textContaining('{'), findsNothing);
        analytics.expectSingle('Subscription Yearly Switch Failed', {'surface': 'plans', 'reason': 'refused'});
      });
    }

    testWidgets('a build that sells through Google Play never offers or reads the switch', (tester) async {
      final backend = _Backend(offer: _offer());
      await _pump(tester, YearlySwitchPlansRow(load: backend.load, apply: backend.apply), play: _play);
      expect(find.byKey(const Key('yearly_switch_plans_row')), findsNothing);
      expect(backend.loads, isEmpty);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('iOS ignores Play setup and keeps the switch', (tester) async {
      final backend = _Backend(offer: _offer());
      await _pump(tester, YearlySwitchPlansRow(load: backend.load, apply: backend.apply), play: _play);
      expect(find.byKey(const Key('yearly_switch_plans_row')), findsOneWidget);
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

    testWidgets('a preview that fails to load offers Try Again instead of a guess', (tester) async {
      final backend = _Backend(offer: _offer(), previewFailures: 1);
      await _pump(tester, YearlySwitchPlansRow(load: backend.load, apply: backend.apply));
      final l10n = _l10n(tester);

      await tester.tap(find.byKey(const Key('yearly_switch_plans_row')));
      await tester.pumpAndSettle();
      expect(find.text(l10n.yearlySwitchPreviewFailed), findsOneWidget);
      expect(find.byKey(const Key('yearly_switch_confirm')), findsNothing);
      analytics
          .expectSingle('Subscription Yearly Switch Failed', {'surface': 'plans', 'reason': 'preview_unavailable'});

      await tester.tap(find.text(l10n.tryAgain));
      await tester.pumpAndSettle();
      expect(find.text('US\$244.92'), findsOneWidget);
      expect(find.byKey(const Key('yearly_switch_confirm')), findsOneWidget);
    });

    testWidgets('an ineligible subscription (trial, discount, past due) gets no row', (tester) async {
      final backend = _Backend(offer: _offer(eligible: false, reason: 'discounted'));
      await _pump(tester, YearlySwitchPlansRow(load: backend.load, apply: backend.apply));
      expect(find.byKey(const Key('yearly_switch_plans_row')), findsNothing);
      expect(analytics.names, isNot(contains('Subscription Yearly Switch Shown')));
    });

    testWidgets('an inactive subscription is never asked', (tester) async {
      final backend = _Backend(offer: _offer());
      await _pump(
        tester,
        YearlySwitchPlansRow(load: backend.load, apply: backend.apply),
        status: SubscriptionStatus.inactive,
      );
      expect(backend.loads, isEmpty);
      expect(find.byKey(const Key('yearly_switch_plans_row')), findsNothing);
    });
  });

  group('Home cadence', () {
    final renewsAt = DateTime.utc(2026, 12, 20);
    int ms(DateTime at) => at.millisecondsSinceEpoch;
    YearlySwitchHomePrompt at(DateTime now, {DateTime? renews, int shownAt = 0, int answeredAt = 0, int shows = 0}) =>
        yearlySwitchHomePrompt(
          now: now,
          renewsAt: renews ?? renewsAt,
          shownAt: shownAt,
          answeredAt: answeredAt,
          shows: shows,
        );

    test('it starts only in the last 7 days before a renewal', () {
      expect(at(DateTime.utc(2026, 12, 12)), YearlySwitchHomePrompt.hidden);
      expect(at(DateTime.utc(2026, 12, 13, 1)), YearlySwitchHomePrompt.start);
      expect(at(DateTime.utc(2026, 12, 19, 23)), YearlySwitchHomePrompt.start);
      expect(at(DateTime.utc(2026, 12, 20)), YearlySwitchHomePrompt.hidden);
      expect(
        yearlySwitchHomePrompt(now: DateTime.utc(2026, 12, 15), renewsAt: null, shownAt: 0, answeredAt: 0, shows: 0),
        YearlySwitchHomePrompt.hidden,
      );
    });

    test('a showing lasts until it is answered', () {
      final shown = DateTime.utc(2026, 12, 14);
      final now = DateTime.utc(2026, 12, 16);
      expect(at(now, shownAt: ms(shown), shows: 1), YearlySwitchHomePrompt.showing);
      expect(at(now, shownAt: ms(shown), answeredAt: ms(now), shows: 1), YearlySwitchHomePrompt.hidden);
    });

    test('the next renewal is skipped and the one after shows again', () {
      final shown = DateTime.utc(2026, 12, 14);
      final january = DateTime.utc(2027, 1, 15);
      final february = DateTime.utc(2027, 2, 15);
      expect(
        at(january, renews: DateTime.utc(2027, 1, 20), shownAt: ms(shown), shows: 1),
        YearlySwitchHomePrompt.hidden,
      );
      expect(
        at(february, renews: DateTime.utc(2027, 2, 20), shownAt: ms(shown), answeredAt: ms(shown), shows: 1),
        YearlySwitchHomePrompt.start,
      );
    });

    test('after three showings Home stops offering it', () {
      expect(
        at(DateTime.utc(2027, 6, 15),
            renews: DateTime.utc(2027, 6, 20), shownAt: ms(DateTime.utc(2027, 4, 14)), shows: 3),
        YearlySwitchHomePrompt.hidden,
      );
    });
  });

  group('Home row', () {
    const fallback = Text('fallback');
    Widget row(_Backend backend, {bool enabled = true}) => YearlySwitchHomeRow(
          fallback: fallback,
          load: backend.load,
          apply: backend.apply,
          enabled: () async => enabled,
        );
    final rowKey = find.byKey(const ValueKey('yearly_switch_home_row'));

    testWidgets('a monthly payer near their renewal sees the saving once per showing', (tester) async {
      final backend = _Backend(offer: _offer());
      await _pump(
        tester,
        row(backend),
        periodEnd: _renewsIn(3),
        conversations: _Conversations(const Duration(days: 1)),
      );
      final l10n = _l10n(tester);

      expect(rowKey, findsOneWidget);
      expect(find.text(l10n.yearlySwitchRowSavings('US\$89.97')), findsOneWidget);
      expect(find.text(l10n.yearlySwitchHomeSubtitle), findsOneWidget);
      expect(find.text('fallback'), findsNothing);
      analytics.expectSingle('Subscription Yearly Switch Shown', {'surface': 'home'});
      expect(SharedPreferencesUtil().yearlySwitchHomeShows, 1);
      expect(SharedPreferencesUtil().yearlySwitchHomeShownAt, greaterThan(0));
    });

    testWidgets('a rebuild while another tab is in front spends no showing', (tester) async {
      final backend = _Backend(offer: _offer());
      final tabs = HomeProvider()..selectedIndex = HomeProvider.homeTab + 1;
      addTearDown(tabs.dispose);
      final conversations = _Conversations(const Duration(days: 1));
      await _pump(tester, row(backend), periodEnd: _renewsIn(3), conversations: conversations, tabs: tabs);

      // The app resumed on Tasks: Home's kept-alive slot rebuilds behind it.
      await _pump(tester, row(backend), periodEnd: _renewsIn(3), conversations: conversations, tabs: tabs);
      expect(rowKey, findsOneWidget);

      expect(SharedPreferencesUtil().yearlySwitchHomeShows, 0);
      expect(SharedPreferencesUtil().yearlySwitchHomeShownAt, 0);
      expect(analytics.propertiesOf('Subscription Yearly Switch Shown'), isEmpty);
    });

    testWidgets('coming back to Home starts the showing that waited', (tester) async {
      final backend = _Backend(offer: _offer());
      final tabs = HomeProvider()..selectedIndex = HomeProvider.homeTab + 1;
      addTearDown(tabs.dispose);
      await _pump(
        tester,
        row(backend),
        periodEnd: _renewsIn(3),
        conversations: _Conversations(const Duration(days: 1)),
        tabs: tabs,
      );
      expect(SharedPreferencesUtil().yearlySwitchHomeShows, 0);

      tabs.setIndex(HomeProvider.homeTab);
      await tester.pumpAndSettle();

      expect(rowKey, findsOneWidget);
      expect(SharedPreferencesUtil().yearlySwitchHomeShows, 1);
      expect(SharedPreferencesUtil().yearlySwitchHomeShownAt, greaterThan(0));
      analytics.expectSingle('Subscription Yearly Switch Shown', {'surface': 'home'});
    });

    testWidgets('another account on this phone starts its own count', (tester) async {
      final backend = _Backend(offer: _offer());
      SharedPreferencesUtil().uid = 'account-a';
      SharedPreferencesUtil().yearlySwitchHomeShows = YearlySwitchHomeCadence.maxShows;
      SharedPreferencesUtil().uid = 'account-b';
      await _pump(
        tester,
        row(backend),
        periodEnd: _renewsIn(3),
        conversations: _Conversations(const Duration(days: 1)),
      );

      expect(rowKey, findsOneWidget);
      expect(SharedPreferencesUtil().yearlySwitchHomeShows, 1);
    });

    testWidgets('the X closes this showing and it stays closed', (tester) async {
      final backend = _Backend(offer: _offer());
      final conversations = _Conversations(const Duration(days: 1));
      await _pump(tester, row(backend), periodEnd: _renewsIn(3), conversations: conversations);

      await tester.tap(find.byKey(const ValueKey('home-setup-dismiss')));
      await tester.pumpAndSettle();

      expect(rowKey, findsNothing);
      expect(find.text('fallback'), findsOneWidget);
      analytics.expectSingle('Subscription Yearly Switch Dismissed', {'surface': 'home'});

      // A new Home (the app reopened the same week) keeps it closed and counts no new showing.
      await _pump(tester, row(backend), periodEnd: _renewsIn(3), conversations: conversations);
      expect(rowKey, findsNothing);
      expect(SharedPreferencesUtil().yearlySwitchHomeShows, 1);
    });

    testWidgets('opening the offer without switching closes this showing', (tester) async {
      final backend = _Backend(offer: _offer());
      await _pump(
        tester,
        row(backend),
        periodEnd: _renewsIn(3),
        conversations: _Conversations(const Duration(days: 1)),
      );

      await tester.tap(rowKey);
      await tester.pumpAndSettle();
      analytics.expectSingle('Subscription Yearly Switch Opened', {'surface': 'home'});
      expect(find.text('US\$244.92'), findsOneWidget);

      await tester.tap(find.byKey(const Key('yearly_switch_cancel')));
      await tester.pumpAndSettle();

      expect(backend.switches, isEmpty);
      expect(rowKey, findsNothing);
      expect(find.text('fallback'), findsOneWidget);
    });

    testWidgets('the first paid month, a far renewal and a quiet week all leave the slot alone', (tester) async {
      Future<void> expectFallback(_Backend backend, {required int renewsInDays, Duration? newest}) async {
        YearlySwitchOffers.clear();
        await _pump(
          tester,
          row(backend),
          periodEnd: _renewsIn(renewsInDays),
          conversations: _Conversations(newest),
        );
        expect(rowKey, findsNothing);
        expect(find.text('fallback'), findsOneWidget);
      }

      await expectFallback(_Backend(offer: _offer(firstBillingPeriod: true)),
          renewsInDays: 3, newest: const Duration(days: 1));
      await expectFallback(_Backend(offer: _offer()), renewsInDays: 20, newest: const Duration(days: 1));
      await expectFallback(_Backend(offer: _offer()), renewsInDays: 3, newest: const Duration(days: 9));
      await expectFallback(_Backend(offer: _offer()), renewsInDays: 3);
      await expectFallback(_Backend(offer: _offer(eligible: false, reason: 'discounted')),
          renewsInDays: 3, newest: const Duration(days: 1));
      expect(SharedPreferencesUtil().yearlySwitchHomeShows, 0);
      expect(analytics.propertiesOf('Subscription Yearly Switch Shown'), isEmpty);
    });

    testWidgets('with the flag off nothing is read or shown', (tester) async {
      final backend = _Backend(offer: _offer());
      await _pump(
        tester,
        row(backend, enabled: false),
        periodEnd: _renewsIn(3),
        conversations: _Conversations(const Duration(days: 1)),
      );
      expect(backend.loads, isEmpty);
      expect(rowKey, findsNothing);
      expect(find.text('fallback'), findsOneWidget);
    });

    testWidgets('a build that sells through Google Play never offers it', (tester) async {
      final backend = _Backend(offer: _offer());
      await _pump(
        tester,
        row(backend),
        periodEnd: _renewsIn(3),
        play: _play,
        conversations: _Conversations(const Duration(days: 1)),
      );
      expect(backend.loads, isEmpty);
      expect(rowKey, findsNothing);
    });
  });

  group('A switch made elsewhere', () {
    testWidgets('Home drops its row once the subscription is on the yearly price', (tester) async {
      final backend = _Backend(offer: _offer());
      final usage = await _pump(
        tester,
        YearlySwitchHomeRow(
          fallback: const Text('fallback'),
          load: backend.load,
          apply: backend.apply,
          enabled: () async => true,
        ),
        periodEnd: _renewsIn(3),
        conversations: _Conversations(const Duration(days: 1)),
      );
      expect(find.byKey(const ValueKey('yearly_switch_home_row')), findsOneWidget);

      // Plans & Billing, another phone or the web switched it: same subscription, yearly price.
      backend.offer = _offer(eligible: false, reason: 'not_monthly');
      usage.debugSetSubscription(
        UserSubscriptionResponse(
          subscription: Subscription(
            plan: PlanType.unlimitedV2,
            status: SubscriptionStatus.active,
            stripeSubscriptionId: 'sub_monthly',
            currentPriceId: 'price_unlimited_year',
            currentPeriodEnd: _renewsIn(3),
          ),
          transcriptionSecondsUsed: 0,
          transcriptionSecondsLimit: 0,
          wordsTranscribedUsed: 0,
          insightsGainedUsed: 0,
        ),
      );
      await tester.pumpAndSettle();

      expect(find.byKey(const ValueKey('yearly_switch_home_row')), findsNothing);
      expect(find.text('fallback'), findsOneWidget);
    });

    testWidgets('another account on the same phone does not inherit the answer', (tester) async {
      final first = _Backend(offer: _offer());
      SharedPreferencesUtil().uid = 'account-a';
      await _pump(tester, _SettingsHost(backend: first, enabled: true));
      expect(find.byKey(const ValueKey('settings_row_yearlySwitch')), findsOneWidget);

      final second = _Backend(offer: _offer(eligible: false, reason: 'trial'));
      SharedPreferencesUtil().uid = 'account-b';
      await _pump(tester, _SettingsHost(key: UniqueKey(), backend: second, enabled: true));
      expect(second.loads, [false]);
      expect(find.byKey(const ValueKey('settings_row_yearlySwitch')), findsNothing);
    });
  });

  group('Settings row', () {
    final rowKey = find.byKey(const ValueKey('settings_row_yearlySwitch'));

    testWidgets('a monthly payer gets the row above Plan & Usage and it leaves after the switch', (tester) async {
      final backend = _Backend(offer: _offer(firstBillingPeriod: true));
      await _pump(tester, _SettingsHost(backend: backend, enabled: true));
      final l10n = _l10n(tester);

      expect(rowKey, findsOneWidget);
      expect(find.text(l10n.yearlySwitchTitle), findsOneWidget);
      expect(find.text(l10n.yearlySwitchRowSavings('US\$89.97')), findsOneWidget);
      expect(tester.getTopLeft(rowKey).dy, lessThan(tester.getTopLeft(find.text('Plan & Usage')).dy));
      analytics.expectSingle('Subscription Yearly Switch Shown', {'surface': 'settings'});

      await tester.tap(rowKey);
      await tester.pumpAndSettle();
      analytics.expectSingle('Subscription Yearly Switch Opened', {'surface': 'settings'});
      await tester.tap(find.byKey(const Key('yearly_switch_confirm')));
      await tester.pumpAndSettle();
      analytics.expectSingle('Subscription Yearly Switch Succeeded', {'surface': 'settings'});
      await tester.tap(find.byKey(const Key('yearly_switch_done_button')));
      await tester.pumpAndSettle();

      expect(rowKey, findsNothing);
      expect(find.text('Plan & Usage'), findsOneWidget);
    });

    testWidgets('with the flag off, or for a subscription that cannot switch, there is no row', (tester) async {
      final off = _Backend(offer: _offer());
      await _pump(tester, _SettingsHost(backend: off, enabled: false));
      expect(off.loads, isEmpty);
      expect(rowKey, findsNothing);

      final yearly = _Backend(offer: _offer(eligible: false, reason: 'not_monthly'));
      await _pump(tester, _SettingsHost(backend: yearly, enabled: true));
      expect(rowKey, findsNothing);
      expect(find.text('Plan & Usage'), findsOneWidget);
    });
  });

  group('switch price test', () {
    const arm = 'yearly-switch-price-test';

    testWidgets('first_year_199: every row and the sheet say US\$199 then US\$269.91, and the switch asks for it',
        (tester) async {
      final backend = _Backend(
        offer: _offer(firstYearAmount: 19900, experimentArm: 'first_year_199', amountDueToday: 24492 - 7091),
      )..amountDueToday = 24492 - 7091;
      await _pump(tester, YearlySwitchPlansRow(load: backend.load, apply: backend.apply));
      final l10n = _l10n(tester);

      expect(find.text(l10n.yearlySwitchFirstYearHeadline('US\$16.58')), findsOneWidget);
      expect(find.text(l10n.yearlySwitchFirstYearBilled('US\$199.00', 'US\$269.91')), findsOneWidget);
      expect(find.text(l10n.yearlySwitchRowSavings('US\$89.97')), findsNothing);
      expect(exposures, [(arm, 'first_year_199')]);

      await tester.tap(find.byKey(const Key('yearly_switch_plans_row')));
      await tester.pumpAndSettle();
      // The plan row keeps the price it renews at; the first year and today's charge are their own rows.
      expect(find.text(l10n.yearlySwitchPlanValue('Omi Pro', 'US\$269.91')), findsOneWidget);
      expect(find.text(l10n.yearlySwitchFirstYearLabel), findsOneWidget);
      expect(find.text(l10n.yearlySwitchFirstYearValue('US\$16.58', 'US\$199.00')), findsOneWidget);
      expect(find.text('US\$174.01'), findsOneWidget);
      expect(find.text(l10n.yearlySwitchRenewsAt(_renewsLabel(tester), 'US\$269.91')), findsOneWidget);

      await tester.tap(find.byKey(const Key('yearly_switch_confirm')));
      await tester.pumpAndSettle();
      expect(backend.switches, [('price_unlimited_year', _prorationDate, 17401)]);
      expect(backend.firstYearOffers, [true]);
      expect(find.text(l10n.yearlySwitchDoneTitle), findsOneWidget);
    });

    testWidgets('a retry whose first-year price is gone shows the full price and charges nothing', (tester) async {
      final backend = _Backend(
        offer: _offer(firstYearAmount: 19900, experimentArm: 'first_year_199'),
        switchResult: {'error': true, 'status_code': 409, 'detail': 'This offer has ended.'},
      )..amountDueToday = 17401;
      await _pump(tester, YearlySwitchPlansRow(load: backend.load, apply: backend.apply));
      await tester.tap(find.byKey(const Key('yearly_switch_plans_row')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('yearly_switch_confirm')));
      await tester.pumpAndSettle();

      // The rule was switched off: the next preview is today's offer.
      backend.offer = _offer(experimentArm: null);
      backend.amountDueToday = 24492;
      backend.switchResult = {'status': 'success'};
      await tester.tap(find.byKey(const Key('yearly_switch_confirm')));
      await tester.pumpAndSettle();
      expect(find.text('US\$244.92'), findsOneWidget);
      expect(find.byKey(const Key('yearly_switch_first_year')), findsNothing);
      expect(backend.switches, hasLength(1));

      await tester.tap(find.byKey(const Key('yearly_switch_confirm')));
      await tester.pumpAndSettle();
      expect(backend.firstYearOffers, [true, false]);
    });

    testWidgets('control: today\'s rows and sheet, a plain switch and the exposure', (tester) async {
      final backend = _Backend(offer: _offer(experimentArm: 'control'));
      await _pump(tester, YearlySwitchPlansRow(load: backend.load, apply: backend.apply));
      final l10n = _l10n(tester);
      expect(find.text(l10n.yearlySwitchRowSavings('US\$89.97')), findsOneWidget);
      expect(exposures, [(arm, 'control')]);

      await tester.tap(find.byKey(const Key('yearly_switch_plans_row')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('yearly_switch_first_year')), findsNothing);
      expect(find.text(_renewsLabel(tester)), findsOneWidget);
      await tester.tap(find.byKey(const Key('yearly_switch_confirm')));
      await tester.pumpAndSettle();
      expect(backend.firstYearOffers, [false]);
    });

    testWidgets('holdout: no row in Plans & Billing, Settings or Home, and the exposure is still counted',
        (tester) async {
      final backend = _Backend(offer: _offer(eligible: false, reason: 'holdout', experimentArm: 'holdout'));
      await _pump(tester, YearlySwitchPlansRow(load: backend.load, apply: backend.apply));
      expect(find.byKey(const Key('yearly_switch_plans_row')), findsNothing);

      await _pump(tester, _SettingsHost(backend: backend, enabled: true));
      expect(find.byKey(const ValueKey('settings_row_yearlySwitch')), findsNothing);

      await _pump(
        tester,
        YearlySwitchHomeRow(
          fallback: const Text('fallback'),
          load: backend.load,
          apply: backend.apply,
          enabled: () async => true,
        ),
        periodEnd: _renewsIn(3),
        conversations: _Conversations(const Duration(days: 1)),
      );
      expect(find.byKey(const ValueKey('yearly_switch_home_row')), findsNothing);
      expect(find.text('fallback'), findsOneWidget);
      expect(exposures.toSet(), {(arm, 'holdout')});
      expect(analytics.propertiesOf('Subscription Yearly Switch Shown'), isEmpty);
    });

    testWidgets('first_year_199 on Home and in Settings', (tester) async {
      final backend = _Backend(offer: _offer(firstYearAmount: 19900, experimentArm: 'first_year_199'));
      await _pump(tester, _SettingsHost(backend: backend, enabled: true));
      final l10n = _l10n(tester);
      expect(find.text(l10n.yearlySwitchFirstYearHeadline('US\$16.58')), findsOneWidget);
      expect(find.text(l10n.yearlySwitchFirstYearBilled('US\$199.00', 'US\$269.91')), findsOneWidget);

      await _pump(
        tester,
        YearlySwitchHomeRow(
          fallback: const Text('fallback'),
          load: backend.load,
          apply: backend.apply,
          enabled: () async => true,
        ),
        periodEnd: _renewsIn(3),
        conversations: _Conversations(const Duration(days: 1)),
      );
      expect(find.byKey(const ValueKey('yearly_switch_home_row')), findsOneWidget);
      expect(find.text(l10n.yearlySwitchFirstYearHeadline('US\$16.58')), findsOneWidget);
      expect(find.text(l10n.yearlySwitchFirstYearBilled('US\$199.00', 'US\$269.91')), findsOneWidget);
    });

    testWidgets('a reader the test does not enroll records no exposure', (tester) async {
      final backend = _Backend(offer: _offer());
      await _pump(tester, YearlySwitchPlansRow(load: backend.load, apply: backend.apply));
      expect(find.byKey(const Key('yearly_switch_plans_row')), findsOneWidget);
      expect(exposures, isEmpty);
    });
  });

  // Rendered evidence of arms A and B for Nik (light, English, iPhone 390x844). Run with
  // --dart-define=OMI_RENDER_OUTPUT=<dir> to write the PNGs; without it only the layout is checked.
  group('switch price test renders', () {
    // Stripe sandbox run (test4/final/sandbox_proration_runs.jsonl): a payer 10 days into the month
    // switching on Dec 9 2026 is charged US\$179.01 with the coupon (US\$249.92 without) and renews
    // Dec 9 2027.
    final renewsAt = DateTime(2027, 12, 9, 12).millisecondsSinceEpoch ~/ 1000;
    Future<void> render(WidgetTester tester, String name, wire.GeneratedYearlySwitchResponse offer, int due) async {
      final backend = _Backend(offer: offer)
        ..amountDueToday = due
        ..renewsAt = renewsAt;
      final usage = _Usage();
      addTearDown(usage.dispose);
      usage.debugSetSubscription(
        UserSubscriptionResponse(
          subscription: Subscription(
            plan: PlanType.unlimitedV2,
            status: SubscriptionStatus.active,
            stripeSubscriptionId: 'sub_monthly',
            currentPriceId: 'price_unlimited_month',
            currentPeriodEnd: _renewsIn(3),
          ),
          transcriptionSecondsUsed: 0,
          transcriptionSecondsLimit: 0,
          wordsTranscribedUsed: 0,
          insightsGainedUsed: 0,
        ),
      );
      final conversations = _Conversations(const Duration(days: 1));
      Widget caption(String text) => Padding(
            padding: const EdgeInsets.fromLTRB(4, OmiSpacing.lg, 4, OmiSpacing.xs),
            child: Text(text, style: OmiType.footnote.copyWith(color: OmiColors.textTertiary)),
          );
      await pumpRenderApp(
        tester,
        Scaffold(
          body: SafeArea(
            child: ListView(
              padding: const EdgeInsets.symmetric(horizontal: 16),
              children: [
                caption('Home (last 7 days before renewal)'),
                YearlySwitchHomeRow(
                  fallback: const SizedBox.shrink(),
                  load: backend.load,
                  apply: backend.apply,
                  enabled: () async => true,
                ),
                caption('Settings'),
                _SettingsHost(backend: backend, enabled: true),
                caption('Plans & Billing'),
                YearlySwitchPlansRow(load: backend.load, apply: backend.apply),
              ],
            ),
          ),
        ),
        brightness: Brightness.light,
        includeDefaultProviders: false,
        providers: [
          ChangeNotifierProvider<UsageProvider>.value(value: usage),
          ChangeNotifierProvider<ConversationProvider>.value(value: conversations),
        ],
      );
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('yearly_switch_home_row')), findsOneWidget);
      expect(find.byKey(const ValueKey('settings_row_yearlySwitch')), findsOneWidget);
      expect(find.byKey(const Key('yearly_switch_plans_row')), findsOneWidget);
      await captureRenderFrame(tester, '$name-entry-points');

      showYearlySwitchSheet(
        globalNavigatorKey.currentContext!,
        surface: YearlySwitchSurface.settings,
        load: backend.load,
        apply: backend.apply,
      );
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('yearly_switch_preview')), findsOneWidget);
      await captureRenderFrame(tester, '$name-confirm-sheet');
    }

    testWidgets('A control', (tester) async {
      await render(tester, 'test4-a-full-price', _offer(experimentArm: 'control'), 24992);
    });

    testWidgets('B first_year_199', (tester) async {
      await render(
        tester,
        'test4-b-first-year-199',
        _offer(firstYearAmount: 19900, experimentArm: 'first_year_199'),
        17901,
      );
    });
  });
}
