import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:clock/clock.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/pages/conversations/home/home_prompt_slot.dart';
import 'package:omi/pages/home/widgets/free_minutes_row.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/pages/paywall/paywall_router.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../../spine/c7_registry_test.dart' show RecordingAdapter;

// Free owners used to hear about the monthly limit only when it held a recording. Home now says how
// many of the month's free minutes are used at 50% and again at 70%, with Upgrade and a close X.

const _limit = 300 * 60;
DateTime _now = DateTime.utc(2026, 12, 10, 15);

UserSubscriptionResponse _response({
  int percent = 50,
  int? usedSeconds,
  PlanType plan = PlanType.basic,
  bool prepaid = false,
  bool showUi = true,
  bool trialEligible = true,
  PaymentIssue? issue,
  TranscriptionAllowanceSnapshot? allowance,
  bool noAllowance = false,
}) {
  final used = usedSeconds ?? _limit * percent ~/ 100;
  return UserSubscriptionResponse(
    subscription: Subscription(plan: plan, status: SubscriptionStatus.active, prepaid: prepaid),
    transcriptionSecondsUsed: used,
    transcriptionSecondsLimit: _limit,
    wordsTranscribedUsed: 0,
    wordsTranscribedLimit: 0,
    insightsGainedUsed: 0,
    insightsGainedLimit: 0,
    showSubscriptionUi: showUi,
    trialEligible: trialEligible,
    paymentIssue: issue,
    transcriptionAllowance: noAllowance
        ? null
        : allowance ??
            (used >= _limit
                ? const TranscriptionAllowanceSnapshot(
                    mode: 'on_device', reason: 'plan_allowance_exhausted', remainingSeconds: 0)
                : TranscriptionAllowanceSnapshot(
                    mode: 'managed', reason: 'plan_within_allowance', remainingSeconds: _limit - used)),
  );
}

UsageProvider _usage(UserSubscriptionResponse response) => UsageProvider()..debugSetSubscription(response);

FreeMinutesWarning? _warning(UserSubscriptionResponse response) {
  final usage = _usage(response);
  addTearDown(usage.dispose);
  return FreeMinutesWarning.of(usage);
}

final _row = find.byKey(const ValueKey('free_minutes_row'));
final _upgrade = find.byKey(const ValueKey('free_minutes_upgrade'));
final _dismiss = find.byKey(const ValueKey('free_minutes_dismiss'));

class _Home {
  _Home(this.usage);
  final UsageProvider usage;
  final opened = <BuildContext>[];
}

/// Home's prompt slot as the page mounts it, over a real [UsageProvider].
Future<_Home> _pump(
  WidgetTester tester, {
  UserSubscriptionResponse? response,
  UsageProvider? usage,
  double textScale = 1,
  Brightness brightness = Brightness.light,
  Locale locale = const Locale('en'),
}) async {
  final home = _Home(usage ?? _usage(response ?? _response()));
  if (usage == null) addTearDown(home.usage.dispose);
  await tester.pumpWidget(
    ChangeNotifierProvider<UsageProvider>.value(
      value: home.usage,
      child: MaterialApp(
        theme: buildOmiTheme(brightness: brightness),
        locale: locale,
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        builder: (context, child) => MediaQuery(
          data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(textScale)),
          child: child!,
        ),
        home: Scaffold(
          body: CustomScrollView(
            slivers: [
              SliverToBoxAdapter(
                child: HomePromptSlot(openFreeMinutesPlans: (context) async => home.opened.add(context)),
              ),
            ],
          ),
        ),
      ),
    ),
  );
  await tester.pump();
  return home;
}

void main() {
  late RecordingAdapter analytics;

  setUp(() async {
    _now = DateTime.utc(2026, 12, 10, 15);
    FreeMinutesRow.resetSession();
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({
      'uid': 'free-owner',
      'btDevice': jsonEncode(BtDevice(name: 'Omi', id: 'AA:BB', type: DeviceType.omi, rssi: 0).toJson()),
    });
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

  /// The row's events as (name, threshold), without the build's provenance properties.
  Future<List<(String, Object?)>> events(WidgetTester tester) async {
    await tester.runAsync(() => AnalyticsManager.flushPending(force: true));
    return [
      for (final event in analytics.events)
        if (event.$1.startsWith('Plan Minutes Warning')) (event.$1, event.$2['threshold']),
    ];
  }

  void at(String description, Future<void> Function(WidgetTester tester) body) =>
      testWidgets(description, (tester) => withClock(Clock(() => _now), () => body(tester)));

  group('who is warned, and with which numbers', () {
    test('nothing under half; 50 from half; 70 from 70%; nothing at the limit', () {
      expect(_warning(_response(percent: 40)), isNull);
      expect(_warning(_response(usedSeconds: _limit ~/ 2 - 1)), isNull);
      expect(
        _warning(_response(percent: 50)),
        const FreeMinutesWarning(usedMinutes: 150, limitMinutes: 300, threshold: 50),
      );
      expect(_warning(_response(percent: 69))?.threshold, 50);
      expect(
        _warning(_response(percent: 70)),
        const FreeMinutesWarning(usedMinutes: 210, limitMinutes: 300, threshold: 70),
      );
      expect(_warning(_response(percent: 100)), isNull);
      expect(_warning(_response(percent: 120)), isNull);
    });

    test('the cap comes from the server, never a constant', () {
      final usage = UsageProvider()
        ..debugSetSubscription(UserSubscriptionResponse(
          subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
          transcriptionSecondsUsed: 400 * 60,
          transcriptionSecondsLimit: 500 * 60,
          wordsTranscribedUsed: 0,
          wordsTranscribedLimit: 0,
          insightsGainedUsed: 0,
          insightsGainedLimit: 0,
        ));
      addTearDown(usage.dispose);
      expect(
        FreeMinutesWarning.of(usage),
        const FreeMinutesWarning(usedMinutes: 400, limitMinutes: 500, threshold: 70),
      );
    });

    test('the last half minute never reads as the whole allowance', () {
      expect(_warning(_response(usedSeconds: _limit - 10))?.usedMinutes, 299);
    });

    test('only a free plan that still spends cloud minutes', () {
      expect(_warning(_response(plan: PlanType.unlimitedV2)), isNull, reason: 'paid or trialing');
      expect(_warning(_response(prepaid: true)), isNull, reason: 'prepaid');
      expect(
        _warning(_response(issue: const PaymentIssue(status: 'past_due', plan: PlanType.unlimitedV2))),
        isNull,
        reason: 'a declined renewal has its own row',
      );
      expect(_warning(_response(showUi: false)), isNull, reason: 'subscription UI hidden');
      expect(
        _warning(_response(allowance: const TranscriptionAllowanceSnapshot(mode: 'managed', reason: 'byok'))),
        isNull,
        reason: 'unlimited through the reader\'s own key',
      );
      expect(
        _warning(_response(
            allowance: const TranscriptionAllowanceSnapshot(
                mode: 'on_device', reason: 'plan_allowance_exhausted', remainingSeconds: 0))),
        isNull,
        reason: 'already at the limit',
      );
      expect(_warning(_response(noAllowance: true))?.threshold, 50, reason: 'an older server sends counters only');
      expect(FreeMinutesWarning.of(null), isNull);
      final unread = UsageProvider();
      addTearDown(unread.dispose);
      expect(FreeMinutesWarning.of(unread), isNull);
    });
  });

  group('when the row is due', () {
    const half = FreeMinutesWarning(usedMinutes: 150, limitMinutes: 300, threshold: 50);
    const most = FreeMinutesWarning(usedMinutes: 210, limitMinutes: 300, threshold: 70);

    test('an answered step stays away until the next step or the next month', () async {
      await withClock(Clock(() => _now), () async {
        expect(half.due, isTrue);
        await half.answer();
        expect(half.due, isFalse);
        expect(most.due, isTrue, reason: 'the next step still shows');
        await most.answer();
        expect(half.due, isFalse, reason: 'usage read lower again: the higher answer covers it');
        expect(most.due, isFalse);
        _now = DateTime.utc(2027, 1, 2);
        expect(half.due, isTrue, reason: 'a new month');
        expect(most.due, isTrue);
      });
    });

    test('not within the paywall pacing window', () {
      withClock(Clock(() => _now), () {
        PaywallPacing.markShown(now: DateTime.now().subtract(const Duration(hours: 71)));
        expect(half.due, isFalse);
        PaywallPacing.markShown(now: DateTime.now().subtract(const Duration(hours: 73)));
        expect(half.due, isTrue);
      });
    });

    test('only with an Omi paired', () async {
      await SharedPreferencesUtil().saveString('btDevice', '');
      expect(half.due, isFalse);
      await SharedPreferencesUtil().saveString(
          'btDevice', jsonEncode(BtDevice(name: 'Other', id: 'CC:DD', type: DeviceType.limitless, rssi: 0).toJson()));
      expect(half.due, isFalse);
    });

    test('not when the reader transcribes with their own provider or on this phone', () async {
      await SharedPreferencesUtil()
          .saveCustomSttConfig(const CustomSttConfig(provider: SttProvider.deepgram, apiKey: 'key'));
      expect(half.due, isFalse);
    });
  });

  test('the paywall it opens is counted under its own source, not unknown', () async {
    expect(PaywallRouter.sourceWire(FreeMinutesRow.source), PaywallVariantShownSource.freeMinutesWarning);
    PlatformManager.instance.analytics.paywallOpened(FreeMinutesRow.source, currentPlan: 'basic');
    await AnalyticsManager.flushPending(force: true);
    expect(analytics.events.last.$1, 'Paywall Opened');
    expect(analytics.events.last.$2['source'], 'free_minutes_warning');
  });

  at('40% shows nothing; 50% shows the real numbers, the reset date and Upgrade', (tester) async {
    await _pump(tester, response: _response(percent: 40));
    expect(_row, findsNothing);

    await _pump(tester, response: _response(percent: 50));
    expect(_row, findsOneWidget);
    expect(find.text("You've used 150 of 300 free minutes"), findsOneWidget);
    expect(find.text('Resets Jan 1, 2027'), findsOneWidget);
    expect(find.widgetWithText(OmiButton, 'Upgrade'), findsOneWidget);
    expect(tester.getSize(_dismiss).shortestSide, greaterThanOrEqualTo(44));
  });

  at('70% shows the row again with its own numbers; the limit shows nothing', (tester) async {
    await _pump(tester, response: _response(percent: 70));
    expect(find.text("You've used 210 of 300 free minutes"), findsOneWidget);

    await _pump(tester, response: _response(percent: 100));
    expect(_row, findsNothing);
  });

  at('Shown is sent once per session per step, with the step', (tester) async {
    final home = await _pump(tester);
    home.usage.notifyListeners();
    await tester.pump();
    await tester.pumpWidget(const SizedBox());
    await _pump(tester);
    expect(await events(tester), [('Plan Minutes Warning Shown', 50)]);

    home.usage.debugSetSubscription(_response(percent: 72));
    await _pump(tester, usage: home.usage);
    expect((await events(tester)).last, ('Plan Minutes Warning Shown', 70));
  });

  at('Upgrade opens the plans once, sends Tapped, and the step does not return', (tester) async {
    final home = await _pump(tester);
    await tester.tap(_upgrade);
    await tester.pump();

    expect(home.opened, hasLength(1));
    expect(home.opened.single.mounted, isTrue, reason: 'the opener outlives the row');
    expect(_row, findsNothing);
    expect((await events(tester)).last, ('Plan Minutes Warning Tapped', 50));

    home.usage.debugSetSubscription(_response(percent: 55));
    await tester.pump();
    expect(_row, findsNothing);
  });

  at('the X sends Dismissed and opens nothing; the row returns at 70% and next month', (tester) async {
    final home = await _pump(tester);
    await tester.tap(_dismiss);
    await tester.pump();

    expect(_row, findsNothing);
    expect(home.opened, isEmpty);
    expect((await events(tester)).last, ('Plan Minutes Warning Dismissed', 50));

    home.usage.debugSetSubscription(_response(percent: 60));
    await tester.pump();
    expect(_row, findsNothing, reason: 'still the dismissed step');

    home.usage.debugSetSubscription(_response(percent: 70));
    await tester.pump();
    expect(find.text("You've used 210 of 300 free minutes"), findsOneWidget);
    await tester.tap(_dismiss);
    await tester.pump();
    expect(_row, findsNothing);

    _now = DateTime.utc(2027, 1, 20);
    home.usage.debugSetSubscription(_response(percent: 50));
    await tester.pump();
    expect(_row, findsOneWidget, reason: 'a new month');
  });

  at('the row leaves when any paywall appears, and stays away for the pacing window', (tester) async {
    final home = await _pump(tester);
    expect(_row, findsOneWidget);

    PaywallPacing.markShown();
    await tester.pump();
    expect(_row, findsNothing);

    home.usage.notifyListeners();
    await tester.pump();
    expect(_row, findsNothing);
  });

  at('largest text stacks Upgrade under the copy, on screen, in light and dark', (tester) async {
    tester.view.physicalSize = const Size(402, 874);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    for (final brightness in Brightness.values) {
      await _pump(tester, textScale: 3.2, brightness: brightness);
      expect(tester.takeException(), isNull);
      final title = tester.getRect(find.text("You've used 150 of 300 free minutes"));
      final upgrade = tester.getRect(_upgrade);
      expect(upgrade.top, greaterThanOrEqualTo(title.bottom));
      expect(upgrade.right, lessThanOrEqualTo(402));
      expect(tester.getRect(_dismiss).right, lessThanOrEqualTo(402));
    }
  });

  at('a long locale wraps without overflow at phone width', (tester) async {
    tester.view.physicalSize = const Size(375, 812);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    for (final locale in const [Locale('de'), Locale('ru'), Locale('ja'), Locale('ar')]) {
      await _pump(tester, locale: locale, response: _response(percent: 70));
      expect(tester.takeException(), isNull, reason: locale.languageCode);
      expect(_row, findsOneWidget);
    }
  });
}
