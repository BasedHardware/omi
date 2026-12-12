// Home confirms an automatic move to monthly once: the row shows until its owner closes it.
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/conversations/home/home_prompt_slot.dart';
import 'package:omi/pages/home/widgets/home_agent_card.dart';
import 'package:omi/pages/home/widgets/monthly_move_row.dart';
import 'package:omi/pages/home/widgets/payment_issue_row.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/billing/play_billing.dart';
import 'package:omi/ui/ui.dart';

import '../../support/fake_play_billing.dart';

// Noon UTC on Dec 13, 2026: the same local day in every time zone a test machine runs in.
const _movedAt = 1797163200;
const _move = MonthlyMove(amount: 2999, currency: 'usd', movedAt: _movedAt);

UserSubscriptionResponse _response({
  MonthlyMove? move,
  PaymentIssue? issue,
  bool showSubscriptionUi = true,
  PlayBillingConfig? play,
}) =>
    UserSubscriptionResponse(
      subscription: Subscription(plan: PlanType.unlimitedV2, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      wordsTranscribedLimit: 0,
      insightsGainedUsed: 0,
      insightsGainedLimit: 0,
      showSubscriptionUi: showSubscriptionUi,
      paymentIssue: issue,
      monthlyMove: move,
      playBilling: play,
    );

class _Backend {
  _Backend(this.current);
  UserSubscriptionResponse current;
}

class _FakeUsage extends UsageProvider {
  _FakeUsage(this.backend, {super.playBilling}) : super(subscriptionRequest: () async => backend.current);
  final _Backend backend;
}

Future<_FakeUsage> _mount(
  WidgetTester tester,
  UserSubscriptionResponse response, {
  String uid = 'owner',
  double textScale = 1,
  Map<String, Object> stored = const {},
}) async {
  SharedPreferences.setMockInitialValues({'uid': uid, ...stored});
  await SharedPreferencesUtil.init();
  final platform = FakePlayPlatform();
  final billing = PlayBilling(platform: () => platform, verify: FakePlayServer().call, store: MemoryTokenStore());
  addTearDown(billing.dispose);
  final usage = _FakeUsage(_Backend(response), playBilling: billing);
  addTearDown(usage.dispose);
  await usage.fetchSubscription();
  await tester.pumpWidget(
    ChangeNotifierProvider<UsageProvider>.value(
      value: usage,
      child: MaterialApp(
        theme: buildOmiTheme(brightness: Brightness.light),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        builder: (context, child) => MediaQuery(
          data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(textScale)),
          child: child!,
        ),
        home: const Scaffold(body: SingleChildScrollView(child: HomePromptSlot())),
      ),
    ),
  );
  await tester.pump();
  return usage;
}

void main() {
  final row = find.byKey(const ValueKey('monthly_move_row'));
  // Read after the app loaded its date symbols.
  String line() => 'On ${shortLocalDate(_movedAt, 'en')}, US\$29.99 was charged and it renews monthly. '
      'Cancel in Settings > Plan & Usage. For a refund, write to help@omi.me.';

  testWidgets('says the plan is monthly now, what was charged and when, where to cancel and ask for a refund',
      (tester) async {
    tester.view.physicalSize = const Size(402, 300);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await _mount(tester, _response(move: _move));

    expect(row, findsOneWidget);
    expect(find.text('You are now on the monthly plan'), findsOneWidget);
    expect(find.text(line()), findsOneWidget);
    expect(find.byType(HomeAgentCard), findsNothing);
  });

  testWidgets('closing it retires it for this move and frees the slot', (tester) async {
    final usage = await _mount(tester, _response(move: _move));
    await tester.tap(find.byKey(const ValueKey('monthly_move_close')));
    await tester.pumpAndSettle();

    expect(row, findsNothing);
    expect(find.byType(HomeAgentCard), findsOneWidget);
    expect(monthlyMoveDue(_move, 'owner'), isFalse);

    // The server keeps sending the move for 30 days: it stays closed.
    await usage.fetchSubscription(fresh: true);
    await tester.pumpAndSettle();
    expect(row, findsNothing);
  });

  testWidgets('a later move is confirmed again; another owner on this phone is asked separately', (tester) async {
    await _mount(tester, _response(move: _move), stored: {'monthlyMoveSeen:owner': _movedAt});
    expect(row, findsNothing);
    expect(
        monthlyMoveDue(const MonthlyMove(amount: 2999, currency: 'usd', movedAt: _movedAt + 86400), 'owner'), isTrue);
    expect(monthlyMoveDue(_move, 'someone-else'), isTrue);
    expect(monthlyMoveDue(_move, ''), isFalse);
    expect(monthlyMoveDue(null, 'owner'), isFalse);
  });

  testWidgets('no row without a move, with subscription UI off, or while a charge is declined', (tester) async {
    await _mount(tester, _response());
    expect(row, findsNothing);

    await _mount(tester, _response(move: _move, showSubscriptionUi: false));
    expect(row, findsNothing);

    await _mount(
      tester,
      _response(move: _move, issue: const PaymentIssue(status: 'past_due', plan: PlanType.unlimitedV2)),
    );
    expect(row, findsNothing);
    expect(find.byType(PaymentIssueRow), findsOneWidget);
  });

  testWidgets('a build that sells through Google Play never shows it: the row names a price', (tester) async {
    final usage = await _mount(tester, _response(move: _move, play: playConfig));

    expect(usage.buysThroughPlay, isTrue);
    expect(row, findsNothing);
    expect(find.textContaining('29.99'), findsNothing);
    expect(monthlyMoveDue(_move, 'owner'), isTrue); // not retired: it shows on a build that may name the price
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('largest text wraps the whole message and keeps Close reachable', (tester) async {
    tester.view.physicalSize = const Size(402, 874);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await _mount(tester, _response(move: _move), textScale: 3.2);

    expect(tester.takeException(), isNull);
    for (final text in ['You are now on the monthly plan', line()]) {
      expect(tester.renderObject<RenderParagraph>(find.text(text)).didExceedMaxLines, isFalse, reason: text);
    }
    expect(tester.getRect(row).right, lessThanOrEqualTo(402));
    await tester.ensureVisible(find.byKey(const ValueKey('monthly_move_close')));
    await tester.tap(find.byKey(const ValueKey('monthly_move_close')));
    await tester.pumpAndSettle();
    expect(row, findsNothing);
  });

  test('the move survives a round-trip through toJson; older servers send none', () {
    final read = UserSubscriptionResponse.fromJson(_response(move: _move).toJson());
    expect(read.monthlyMove, _move);
    expect(UserSubscriptionResponse.fromJson(_response().toJson()).monthlyMove, isNull);
  });
}
