import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' show ClientException;
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/settings/widgets/cancel_subscription_sheet.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../spine/c7_registry_test.dart' show RecordingAdapter;

// The cancel flow's last step while the subscription is still in its free trial: when it ends, that nothing is
// charged before then, and Keep My Trial. Paid plans see the last step exactly as before.

class _Usage extends UsageProvider {
  _Usage() : super(deviceTimeZone: () async => 'UTC');

  int cancels = 0;
  bool Function(int attempt)? cancelResult;

  @override
  Future<void> fetchSubscription({bool fresh = false}) async {}

  @override
  Future<bool> cancelUserSubscription({String? reason, String? reasonDetails}) async {
    cancels++;
    return cancelResult?.call(cancels) ?? true;
  }
}

UserSubscriptionResponse _response(Subscription sub) => UserSubscriptionResponse(
      subscription: sub,
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      wordsTranscribedLimit: 0,
      insightsGainedUsed: 0,
      insightsGainedLimit: 0,
    );

int _at(Duration fromNow) => DateTime.now().add(fromNow).millisecondsSinceEpoch ~/ 1000;

Subscription _paid() => Subscription(
      plan: PlanType.unlimitedV2,
      status: SubscriptionStatus.active,
      currentPeriodEnd: _at(const Duration(days: 25)),
      stripeSubscriptionId: 'sub_paid',
    );

Subscription _trial({Duration left = const Duration(days: 7)}) => Subscription(
      plan: PlanType.unlimitedV2,
      status: SubscriptionStatus.active,
      currentPeriodEnd: _at(left),
      trialStart: _at(left - const Duration(days: 7)),
      trialEnd: _at(left),
      stripeSubscriptionId: 'sub_trial',
    );

final _trialNotice = find.byKey(const ValueKey('cancel_trial_notice'));
final _keepTrial = find.byKey(const ValueKey('cancel_keep_trial'));

Finder _button(String label) => find.widgetWithText(OmiButton, label);

void main() {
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

  Future<List<(String, Map<String, Object>)>> events(WidgetTester tester, [String? name]) async {
    await tester.runAsync(() => AnalyticsManager.flushPending(force: true));
    const context = {'app_platform', 'app_version', 'app_build'};
    return [
      for (final e in analytics.events)
        if (name == null || e.$1 == name) (e.$1, {...e.$2}..removeWhere((k, _) => context.contains(k))),
    ];
  }

  Future<List<(String, Map<String, Object>)>> trialOutcomes(WidgetTester tester) async {
    const names = {'Subscription Cancel Confirmed', 'Subscription Cancel Kept Plan', 'Subscription Cancel Abandoned'};
    return [
      for (final event in await events(tester))
        if (names.contains(event.$1) && event.$2['trial_notice'] == 1) event,
    ];
  }

  /// Opens the flow over a home page, picks Too expensive, skips feedback and lands on the last step.
  Future<(AppLocalizations, _Usage, Future<bool?>)> toLastStep(WidgetTester tester, Subscription sub) async {
    tester.view.physicalSize = const Size(402, 874);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final usage = _Usage()..debugSetSubscription(_response(sub));
    late BuildContext home;
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
      value: usage,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        theme: buildOmiTheme(brightness: Brightness.light),
        home: Builder(builder: (context) {
          home = context;
          return const Scaffold(body: Text('home'));
        }),
      ),
    ));
    final result = Navigator.of(home)
        .push<bool>(MaterialPageRoute(builder: (_) => CancelSubscriptionFlow(loadOffer: () async => null)));
    await tester.pumpAndSettle();
    final l10n = AppLocalizations.of(tester.element(find.byType(CancelSubscriptionFlow)));
    await tester.tap(find.text(l10n.cancelReasonTooExpensive));
    await tester.pumpAndSettle();
    await tester.tap(_button(l10n.continueButton));
    await tester.pumpAndSettle();
    await tester.tap(_button(l10n.skipForNow));
    await tester.pumpAndSettle();
    expect(find.text(l10n.justAMoment), findsOneWidget);
    return (l10n, usage, result);
  }

  String date(WidgetTester tester, int seconds) => OmiDateFormat.of(tester.element(find.byType(Navigator)))
      .date(DateTime.fromMillisecondsSinceEpoch(seconds * 1000));

  testWidgets('a paid plan sees the last step exactly as before', (tester) async {
    final sub = _paid();
    final (l10n, usage, result) = await toLastStep(tester, sub);

    expect(find.text(l10n.cancelBillingPeriodInfo(date(tester, sub.currentPeriodEnd!))), findsOneWidget);
    expect(_trialNotice, findsNothing);
    expect(_keepTrial, findsNothing);
    expect(_button(l10n.keepMyTrial), findsNothing);
    expect(_button(l10n.keepSubscription), findsOneWidget);
    expect(_button(l10n.cancelSubscription), findsOneWidget);

    await tester.tap(_button(l10n.keepSubscription));
    await tester.pumpAndSettle();
    expect(await result, isFalse);
    expect(usage.cancels, 0);
    final kept = await events(tester, 'Subscription Cancel Kept Plan');
    expect(kept.single.$2, {'step': 3, 'reason': 'too_expensive'});
  });

  /// Back from the last step (nothing logged yet), then out of the flow from step 1.
  Future<void> leaveFromLastStep(WidgetTester tester, AppLocalizations l10n) async {
    await tester.pageBack();
    await tester.pumpAndSettle();
    expect(find.text(l10n.justAMoment), findsNothing);
    expect(await events(tester, 'Subscription Cancel Abandoned'), isEmpty);
    await tester.pageBack();
    await tester.pumpAndSettle();
    await tester.pageBack();
    await tester.pumpAndSettle();
    expect(find.text('home'), findsOneWidget);
  }

  testWidgets('a paid plan that leaves from the last step logs one abandon, as before', (tester) async {
    final (l10n, _, _) = await toLastStep(tester, _paid());
    await leaveFromLastStep(tester, l10n);
    final abandoned = await events(tester, 'Subscription Cancel Abandoned');
    expect(abandoned.single.$2, {'step': 1, 'reason': 'too_expensive'});
  });

  testWidgets('a paid cancel confirms without the trial property', (tester) async {
    final (l10n, usage, result) = await toLastStep(tester, _paid());
    await tester.tap(_button(l10n.cancelSubscription));
    await tester.pumpAndSettle();
    expect(await result, isTrue);
    expect(usage.cancels, 1);
    final confirmed = await events(tester, 'Subscription Cancel Confirmed');
    expect(confirmed.single.$2, {'reason': 'too_expensive', 'has_details': false});
  });

  testWidgets('a Stripe trial shows when it ends, no charge before then, and Keep My Trial', (tester) async {
    final sub = _trial();
    final (l10n, usage, result) = await toLastStep(tester, sub);

    expect(_trialNotice, findsOneWidget);
    expect(find.text(l10n.cancelTrialNotice(date(tester, sub.trialEnd!))), findsOneWidget);
    expect(find.textContaining('Your plan will remain active'), findsNothing);
    expect(_button(l10n.keepMyTrial), findsOneWidget);
    expect(_button(l10n.keepSubscription), findsNothing);
    // Cancel stays one tap away.
    expect(_button(l10n.cancelSubscription).hitTestable(), findsOneWidget);

    await tester.tap(_keepTrial);
    await tester.pumpAndSettle();
    expect(await result, isFalse);
    expect(usage.cancels, 0);
    final kept = await events(tester, 'Subscription Cancel Kept Plan');
    expect(kept.single.$2, {'step': 3, 'reason': 'too_expensive', 'trial_notice': 1});
  });

  testWidgets('a trial reader can still cancel in one tap, logged with the trial property', (tester) async {
    final (l10n, usage, result) = await toLastStep(tester, _trial());
    await tester.tap(_button(l10n.cancelSubscription));
    await tester.pumpAndSettle();
    expect(await result, isTrue);
    expect(usage.cancels, 1);
    final confirmed = await events(tester, 'Subscription Cancel Confirmed');
    expect(confirmed.single.$2, {'reason': 'too_expensive', 'has_details': false, 'trial_notice': 1});
  });

  testWidgets('a trial cancellation retried after a network error logs one confirmed outcome', (tester) async {
    final (l10n, usage, result) = await toLastStep(tester, _trial());
    usage.cancelResult = (attempt) {
      if (attempt == 1) throw ClientException('connection lost');
      return true;
    };

    await tester.tap(_button(l10n.cancelSubscription));
    await tester.pumpAndSettle();
    // The failure is a line above the buttons, never a toast over them: Cancel Subscription is the retry.
    expect(find.text(l10n.anErrorOccurredTryAgain), findsOneWidget);
    expect(find.byType(SnackBar), findsNothing);
    await tester.tap(_button(l10n.cancelSubscription));
    await tester.pumpAndSettle();

    expect(await result, isTrue);
    expect(usage.cancels, 2);
    final outcomes = await trialOutcomes(tester);
    expect(outcomes, hasLength(1));
    final (name, properties) = outcomes.single;
    expect(name, 'Subscription Cancel Confirmed');
    expect(properties, {'reason': 'too_expensive', 'has_details': false, 'trial_notice': 1});
  });

  testWidgets('a failed trial cancellation followed by exit logs one abandoned outcome', (tester) async {
    final (l10n, usage, result) = await toLastStep(tester, _trial());
    usage.cancelResult = (_) => false;

    await tester.tap(_button(l10n.cancelSubscription));
    await tester.pumpAndSettle();
    expect(find.text(l10n.failedToCancelSubscription), findsOneWidget);
    await leaveFromLastStep(tester, l10n);

    expect(await result, isNull);
    expect(usage.cancels, 1);
    final outcomes = await trialOutcomes(tester);
    expect(outcomes, hasLength(1));
    final (name, properties) = outcomes.single;
    expect(name, 'Subscription Cancel Abandoned');
    expect(properties, {'step': 1, 'reason': 'too_expensive', 'trial_notice': 1});
  });

  testWidgets('one visit that saw the trial notice logs Abandoned once, with the trial property', (tester) async {
    final (l10n, _, _) = await toLastStep(tester, _trial());
    await leaveFromLastStep(tester, l10n);
    final abandoned = await events(tester, 'Subscription Cancel Abandoned');
    expect(abandoned.single.$2, {'step': 1, 'reason': 'too_expensive', 'trial_notice': 1});
  });

  testWidgets('the notice shows for any trial still running, even with 2 days left', (tester) async {
    final sub = _trial(left: const Duration(days: 2));
    final (l10n, _, _) = await toLastStep(tester, sub);
    expect(find.text(l10n.cancelTrialNotice(date(tester, sub.trialEnd!))), findsOneWidget);
    expect(find.textContaining('notification'), findsNothing);
    expect(_button(l10n.keepMyTrial), findsOneWidget);
  });

  test('trial detection: running trials only; ended trials, paid and free plans are not trials', () {
    final now = DateTime.now();
    expect(cancelFlowTrialEnd(_trial(), now), isNotNull);
    expect(cancelFlowTrialEnd(_trial(left: const Duration(seconds: -5)), now), isNull);
    expect(cancelFlowTrialEnd(_paid(), now), isNull);
    expect(cancelFlowTrialEnd(null, now), isNull);
    expect(
        cancelFlowTrialEnd(
            Subscription(
                plan: PlanType.basic, status: SubscriptionStatus.active, trialEnd: _at(const Duration(days: 3))),
            now),
        isNull);
  });
}
