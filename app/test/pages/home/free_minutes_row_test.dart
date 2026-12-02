import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:clock/clock.dart';
import 'package:intl/intl.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/pages/conversations/home/home_prompt_slot.dart';
import 'package:omi/pages/home/widgets/free_minutes_row.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/pages/paywall/value_moment_paywall.dart';
import 'package:omi/pages/settings/widgets/plans_sheet.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../../spine/c7_registry_test.dart' show RecordingAdapter;

// Free owners used to hear about the monthly limit only when it held a recording. Home now says how
// many of the month's free minutes are used at 50% and again at 70%, with Upgrade and a close X.
// Who is warned, with which numbers and for which month is the server's answer
// (`free_minutes_warning`, backend/tests/unit/test_free_minutes_warning.py); these tests cover what
// the phone does with it.

const _limit = 300 * 60;
final _december = _seconds(DateTime.utc(2027, 1, 1));
final _january = _seconds(DateTime.utc(2027, 2, 1));

/// What the phone's clock says.
DateTime _now = DateTime.utc(2026, 12, 10, 15);

int _seconds(DateTime time) => time.millisecondsSinceEpoch ~/ 1000;

/// The object the server adds to a subscription read: the seconds the limit is enforced with, the
/// month they belong to and its own clock at that read ([serverNow], the phone's when not given).
FreeMinutesWarningSnapshot _offer({
  int percent = 50,
  int? usedSeconds,
  int limit = _limit,
  int? periodEnd,
  DateTime? serverNow,
}) =>
    FreeMinutesWarningSnapshot(
      usedSeconds: usedSeconds ?? limit * percent ~/ 100,
      limitSeconds: limit,
      periodEnd: periodEnd ?? _december,
      asOf: _seconds(serverNow ?? _now),
    );

/// A subscription read. Like the server, it carries the object from half of the allowance until
/// the allowance is spent; [offer] sends another one and [noOffer] none. [counterSeconds] and
/// [allowanceLeft] are the response's other usage figures, which the row does not read.
UserSubscriptionResponse _response({
  int percent = 50,
  int? usedSeconds,
  int limit = _limit,
  int? resetAt,
  DateTime? serverNow,
  FreeMinutesWarningSnapshot? offer,
  bool noOffer = false,
  bool trialEligible = true,
  int? counterSeconds,
  int? allowanceLeft,
  HeldAudioSummary? held,
  bool prepaidCodeRedeem = false,
  PlayBillingConfig? playBilling,
}) {
  final used = usedSeconds ?? limit * percent ~/ 100;
  final sends = !noOffer && (offer != null || (used * 2 >= limit && used < limit));
  return UserSubscriptionResponse(
    subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
    transcriptionSecondsUsed: counterSeconds ?? used,
    transcriptionSecondsLimit: limit,
    wordsTranscribedUsed: 0,
    wordsTranscribedLimit: 0,
    insightsGainedUsed: 0,
    insightsGainedLimit: 0,
    showSubscriptionUi: true,
    trialEligible: trialEligible,
    heldAudio: held,
    prepaidCodeRedeem: prepaidCodeRedeem,
    playBilling: playBilling,
    transcriptionAllowance: used >= limit
        ? const TranscriptionAllowanceSnapshot(
            mode: 'on_device', reason: 'plan_allowance_exhausted', remainingSeconds: 0)
        : TranscriptionAllowanceSnapshot(
            mode: 'managed', reason: 'plan_within_allowance', remainingSeconds: allowanceLeft ?? limit - used),
    freeMinutesWarning:
        sends ? offer ?? _offer(usedSeconds: used, limit: limit, periodEnd: resetAt, serverNow: serverNow) : null,
  );
}

UsageProvider _usage(UserSubscriptionResponse response) => UsageProvider()..debugSetSubscription(response);

/// The warning for [response], read when the phone said [readAt] (now when not given) and looked
/// at when it says [_now].
FreeMinutesWarning? _warning(UserSubscriptionResponse response, {DateTime? readAt, Stopwatch? age}) {
  final usage = withClock(
    Clock(() => readAt ?? _now),
    () => UsageProvider(stopwatch: age == null ? null : () => age)..debugSetSubscription(response),
  );
  addTearDown(usage.dispose);
  return withClock(Clock(() => _now), () => FreeMinutesWarning.of(usage));
}

/// The warning a read at [_now] gives for a [threshold] of 300 minutes. The row ends one second
/// before the month does: the server's clock is in whole seconds.
FreeMinutesWarning _step(int threshold, {int? resetAt, DateTime? expiresAt}) {
  final resetsAt = DateTime.fromMillisecondsSinceEpoch((resetAt ?? _december) * 1000, isUtc: true);
  return FreeMinutesWarning(
    usedMinutes: 300 * threshold ~/ 100,
    limitMinutes: 300,
    threshold: threshold,
    resetsAt: resetsAt,
    expiresAt: expiresAt ?? resetsAt.subtract(const Duration(seconds: 1)),
  );
}

/// Time since the read on the clock nobody can set, as a test dictates it.
class _Age implements Stopwatch {
  _Age(this.elapsed);
  @override
  Duration elapsed;
  @override
  bool get isRunning => true;
  @override
  int get elapsedMicroseconds => elapsed.inMicroseconds;
  @override
  int get elapsedMilliseconds => elapsed.inMilliseconds;
  @override
  int get elapsedTicks => elapsed.inMicroseconds;
  @override
  int get frequency => 1000000;
  @override
  void start() {}
  @override
  void stop() {}
  @override
  void reset() {}
}

ServerConversation _conversation(ConversationSource source) => ServerConversation(
      id: 'c-${source.name}',
      createdAt: DateTime.utc(2026, 12, 9),
      structured: Structured('Weekly sync', 'Notes.', emoji: '🗓️'),
      source: source,
    );

final _row = find.byKey(const ValueKey('free_minutes_row'));
final _upgrade = find.byKey(const ValueKey('free_minutes_upgrade'));
final _dismiss = find.byKey(const ValueKey('free_minutes_dismiss'));
const _half = '150 of 300 free minutes used';
const _most = '210 of 300 free minutes used';

/// A provider whose reads the test scripts: each read takes the next answer; null is a failed read.
class _Server {
  _Server(this.answers);
  final List<UserSubscriptionResponse?> answers;
  int reads = 0;

  Future<UserSubscriptionResponse?> call() async {
    reads++;
    return answers.length > 1 ? answers.removeAt(0) : answers.first;
  }
}

/// The phone's disk. A test can refuse the row's write, as a full or failing disk would, or hold
/// one write open and decide later how it ends.
class _Store extends InMemorySharedPreferencesStore {
  _Store(super.data) : super.withData();
  bool refuse = false;
  int refused = 0;

  /// The next write of the answer waits for this, and fails when it completes with false.
  Completer<bool>? slow;

  /// Values the row asked the disk to store, in order.
  final asked = <Object>[];

  @override
  Future<bool> setValue(String valueType, String key, Object value) async {
    if (key.contains('freeMinutesWarningAnswered')) {
      asked.add(value);
      final gate = slow;
      slow = null;
      if (refuse || (gate != null && !await gate.future)) {
        refused++;
        return false;
      }
    }
    return super.setValue(valueType, key, value);
  }
}

/// A provider whose plans sheet has prices to show without a server.
class _PlansUsage extends UsageProvider {
  _PlansUsage({required super.subscriptionRequest}) {
    debugSetAvailablePlans({
      'plans': [
        for (final (interval, amount, price) in [('year', 26991, r'$269.91/yr'), ('month', 2999, r'$29.99/mo')])
          {
            'id': 'price_unlimited_v2_$interval',
            'plan_id': 'unlimited_v2',
            'title': 'Omi Pro',
            'interval': interval,
            'unit_amount': amount,
            'price_string': price,
            'is_active': false,
          },
      ],
    });
  }

  @override
  Future<void> loadAvailablePlans() async {}
}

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
  HomeProvider? tabs,
  double textScale = 1,
  Brightness brightness = Brightness.light,
  Locale locale = const Locale('en'),
  Future<void> Function(BuildContext context)? open,
}) async {
  final home = _Home(usage ?? _usage(response ?? _response()));
  if (usage == null) addTearDown(home.usage.dispose);
  tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
  await tester.pumpWidget(
    MultiProvider(
      providers: [
        ChangeNotifierProvider<UsageProvider>.value(value: home.usage),
        if (tabs != null) ChangeNotifierProvider<HomeProvider>.value(value: tabs),
      ],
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
                child: HomePromptSlot(openFreeMinutesPlans: open ?? (context) async => home.opened.add(context)),
              ),
            ],
          ),
        ),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
  return home;
}

void main() {
  late RecordingAdapter analytics;
  late _Store store;

  setUp(() async {
    _now = DateTime.utc(2026, 12, 10, 15);
    FreeMinutesRow.resetSession();
    PaywallPacing.resetSession();
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({});
    store = _Store({
      'flutter.uid': 'free-owner',
      'flutter.btDevice': jsonEncode(BtDevice(name: 'Omi', id: 'AA:BB', type: DeviceType.omi, rssi: 0).toJson()),
    });
    SharedPreferencesStorePlatform.instance = store;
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

  /// A plain test with the phone's clock at [_now].
  void on(String description, FutureOr<void> Function() body) =>
      test(description, () => withClock(Clock(() => _now), body));

  group('the server decides who is warned, and with which numbers', () {
    on('no object, no row: whatever the counters and the allowance in the same read say', () {
      // 210 of 300 minutes by every other figure in the response.
      expect(_warning(_response(percent: 70, noOffer: true)), isNull);
      expect(_warning(_response(percent: 50, noOffer: true)), isNull);
      expect(_warning(_response(percent: 70)), _step(70), reason: 'the same read with the object');
      expect(FreeMinutesWarning.of(null), isNull);
      final unread = UsageProvider();
      addTearDown(unread.dispose);
      expect(FreeMinutesWarning.of(unread), isNull);
    });

    on('an older server, which sends no such field, gets no row', () {
      // What the server sends for this reader, as JSON.
      final json = {..._response(percent: 70).toJson(), 'trial_eligible': true};
      expect(json['free_minutes_warning'], {
        'used_seconds': 12600,
        'limit_seconds': _limit,
        'period_end': _december,
        'as_of': _seconds(_now),
      });
      expect(_warning(UserSubscriptionResponse.fromJson(json)), _step(70));
      expect(_warning(UserSubscriptionResponse.fromJson(json..remove('free_minutes_warning'))), isNull);
      expect(_warning(UserSubscriptionResponse.fromJson({...json, 'free_minutes_warning': null})), isNull);
    });

    on('the numbers are the object\'s, not the counter or the allowance beside it', () {
      // The response's own figures say 290 of 300; admission counts 150, and that is what is sent.
      final enforced = _warning(_response(
        counterSeconds: 17400,
        allowanceLeft: 600,
        offer: _offer(usedSeconds: 9000),
      ))!;
      expect((enforced.usedMinutes, enforced.limitMinutes, enforced.threshold), (150, 300, 50));
      // The limit is the object's too, never a constant.
      final larger = _warning(_response(offer: _offer(limit: 500 * 60, usedSeconds: 400 * 60)))!;
      expect((larger.usedMinutes, larger.limitMinutes, larger.threshold), (400, 500, 70));
    });

    on('50 from half and 70 from 70% of the object\'s numbers; nothing below or at the limit', () {
      FreeMinutesWarning? sent({int? percent, int? usedSeconds}) =>
          _warning(_response(offer: _offer(percent: percent ?? 50, usedSeconds: usedSeconds)));
      expect(sent(percent: 40), isNull);
      expect(sent(usedSeconds: _limit ~/ 2 - 1), isNull);
      expect(sent(percent: 50), _step(50));
      expect(sent(percent: 69)?.threshold, 50);
      expect(sent(percent: 70), _step(70));
      expect(sent(percent: 100), isNull);
      expect(sent(percent: 120), isNull);
      expect(sent(usedSeconds: 0), isNull);
      expect(sent(usedSeconds: -60), isNull);
    });

    on('small limits never read as nothing, more than the limit, or a negative number', () {
      FreeMinutesWarning? sent(int limit, int used) =>
          _warning(_response(offer: _offer(limit: limit, usedSeconds: used)));
      expect(sent(_limit, _limit - 10)?.usedMinutes, 299, reason: 'the last half minute');
      expect(sent(20, 15), isNull, reason: 'a limit under a minute has no row');
      expect(sent(80, 60), isNull, reason: '"1 of 1" says nothing');
      expect(sent(0, 0), isNull);
      final two = sent(120, 110)!;
      expect((two.usedMinutes, two.limitMinutes), (1, 2));
      final early = sent(120, 60)!;
      expect((early.usedMinutes, early.limitMinutes), (1, 2));
    });

    // The two things only this phone knows.
    on('Google Play told this phone the trial is used, or recordings wait in the cloud: no row', () {
      expect(_warning(_response(percent: 70).withTrialEligible(false)), isNull);
      // Recordings waiting in the cloud have their own offer in Activity.
      const waiting = CloudHeldAudio(count: 2, seconds: 900);
      expect(_warning(_response(percent: 70).withCloudHeldAudio(waiting)), isNull);
      expect(_warning(_response(percent: 70).withCloudHeldAudio(null)), isNotNull);
    });
  });

  // Google Play's plans put the code entry under Subscribe, so the row is not shown on a build that
  // sells there: its Upgrade never puts a paid button ahead of a code the reader already bought.
  test('a build that sells through Google Play shows no row; the same answer elsewhere does', () {
    const play = PlayBillingConfig(
      productId: 'omi_pro',
      basePlans: {'monthly': 'month', 'yearly': 'year'},
      trialOfferId: 'trial-7d',
      obfuscatedAccountId: 'acct-hash',
    );
    withClock(Clock(() => _now), () {
      debugDefaultTargetPlatformOverride = TargetPlatform.android;
      try {
        expect(_warning(_response(percent: 70, playBilling: play)), isNull);
        expect(_warning(_response(percent: 70)), _step(70), reason: 'Android buying on Stripe');
        debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
        expect(_warning(_response(percent: 70, playBilling: play)), _step(70), reason: 'Play is Android only');
      } finally {
        debugDefaultTargetPlatformOverride = null;
      }
    });
  });

  group('the month the numbers belong to', () {
    on('comes with the numbers, and the row ends with it', () {
      final read = DateTime.utc(2026, 12, 31, 23, 59);
      _now = read;
      final response = _response();
      expect(_warning(response)?.resetsAt, DateTime.utc(2027, 1, 1));
      _now = DateTime.utc(2026, 12, 31, 23, 59, 58);
      expect(_warning(response, readAt: read), isNotNull);
      _now = DateTime.utc(2026, 12, 31, 23, 59, 59);
      expect(_warning(response, readAt: read), isNull, reason: 'the server counts whole seconds: one early');
      _now = DateTime.utc(2027, 1, 1);
      expect(_warning(response, readAt: read), isNull, reason: 'December numbers on January 1');
      _now = DateTime.utc(2027, 1, 20);
      expect(_warning(_response(resetAt: _january))?.resetsAt, DateTime.utc(2027, 2, 1));
    });

    on('is timed from the server\'s clock: a phone with the wrong date still ends it on time', () {
      // One minute of December is left on the server. The phone believes it is November 19.
      final serverNow = DateTime.utc(2026, 12, 31, 23, 59);
      final read = DateTime.utc(2026, 11, 19, 8);
      final response = _response(percent: 70, serverNow: serverNow);
      _now = read.add(const Duration(seconds: 58));
      final behind = _warning(response, readAt: read)!;
      expect(behind.resetsAt, DateTime.utc(2027, 1, 1), reason: 'the day shown is the server\'s');
      expect(behind.expiresAt, read.add(const Duration(seconds: 59)));
      _now = read.add(const Duration(seconds: 59));
      expect(_warning(response, readAt: read), isNull, reason: 'the month ended, whatever the phone\'s date');

      // A phone three days ahead of a December 10 answer: the row is the server's, and so is its end.
      final ahead = DateTime.utc(2026, 12, 13, 15);
      final early = _response(serverNow: DateTime.utc(2026, 12, 10, 15));
      _now = ahead;
      expect(_warning(early, readAt: ahead)?.expiresAt,
          ahead.add(const Duration(days: 21, hours: 8, minutes: 59, seconds: 59)));
    });

    on('a clock moved after the read never keeps an ended month on screen', () {
      final read = DateTime.utc(2026, 12, 31, 23, 59);
      _now = read;
      final response = _response();
      // The date is set back a day after the read.
      _now = read.subtract(const Duration(days: 1));
      expect(_warning(response, readAt: read), isNull);
      // Set back by seconds, which the date check lets through; the minute has passed all the same.
      _now = read.subtract(const Duration(seconds: 20));
      expect(_warning(response, readAt: read, age: _Age(const Duration(seconds: 58))), isNotNull);
      expect(_warning(response, readAt: read, age: _Age(const Duration(seconds: 59))), isNull);
    });

    on('an object that does not describe a month in progress: no row', () {
      FreeMinutesWarning? sent({int? periodEnd, DateTime? serverNow}) =>
          _warning(_response(offer: _offer(periodEnd: periodEnd, serverNow: serverNow)));
      expect(sent(), isNotNull);
      expect(sent(periodEnd: 0), isNull);
      expect(sent(periodEnd: _december + 3600), isNull, reason: 'not the start of a month');
      expect(sent(periodEnd: _seconds(DateTime.utc(2026, 12, 15))), isNull);
      expect(sent(serverNow: DateTime.utc(2027, 1, 1)), isNull, reason: 'read at the end of its own month');
      expect(sent(serverNow: DateTime.utc(2027, 1, 5)), isNull);
      expect(sent(serverNow: DateTime.utc(2026, 11, 20)), isNull, reason: 'no month is that long');
    });

    on('a slow answer is timed from when it was asked for, so it cannot arrive into the next month', () async {
      // Asked at 23:59:57. The server reads usage at 23:59:58; the answer lands at 00:00:01.
      final asked = DateTime.utc(2026, 12, 31, 23, 59, 57);
      final age = _Age(Duration.zero);
      final usage = UsageProvider(
        stopwatch: () => age,
        subscriptionRequest: () async {
          _now = DateTime.utc(2027, 1, 1, 0, 0, 1);
          age.elapsed = const Duration(seconds: 4);
          return _response(percent: 70, serverNow: DateTime.utc(2026, 12, 31, 23, 59, 58));
        },
      );
      addTearDown(usage.dispose);
      _now = asked;
      await usage.fetchSubscription();
      expect(usage.subscriptionReadAt, asked);
      expect(FreeMinutesWarning.of(usage), isNull, reason: 'December numbers delivered in January');

      // The phone's date was also set back while the answer travelled: the other clock still ends it.
      _now = asked;
      expect(FreeMinutesWarning.of(usage), isNull);

      // The same answer delivered at once is shown until the second before the month ends.
      final quick = UsageProvider(
        stopwatch: () => _Age(Duration.zero),
        subscriptionRequest: () async => _response(percent: 70, serverNow: DateTime.utc(2026, 12, 31, 23, 59, 58)),
      );
      addTearDown(quick.dispose);
      await quick.fetchSubscription();
      expect(FreeMinutesWarning.of(quick)?.threshold, 70);
    });

    on('a failed read retires the plan on hand until a read succeeds', () async {
      final server = _Server([_response(), null, null, _response(percent: 72)]);
      final usage = UsageProvider(subscriptionRequest: server.call);
      addTearDown(usage.dispose);

      await usage.fetchSubscription();
      expect(FreeMinutesWarning.of(usage), _step(50));
      await usage.fetchSubscription();
      expect(usage.subscription?.freeMinutesWarning, isNotNull, reason: 'the provider keeps the earlier answer');
      expect(FreeMinutesWarning.of(usage), isNull);
      final retry = usage.fetchSubscription();
      expect(FreeMinutesWarning.of(usage), isNull, reason: 'still the earlier answer while the retry is in flight');
      await retry;
      expect(FreeMinutesWarning.of(usage), isNull);
      await usage.fetchSubscription();
      expect(FreeMinutesWarning.of(usage)?.threshold, 70);
    });

    on('an upgrade the phone could not read back does not leave the free row selling', () async {
      final server = _Server([_response(percent: 70), null]);
      final usage = UsageProvider(subscriptionRequest: server.call);
      addTearDown(usage.dispose);
      await usage.fetchSubscription();
      expect(FreeMinutesWarning.of(usage), isNotNull);
      // Paid elsewhere; this phone's read of the new plan fails.
      await usage.fetchSubscription(fresh: true);
      expect(FreeMinutesWarning.of(usage), isNull);
    });

    on('a read that brings no object retires the one before it', () async {
      // Subscribed, started a Google Play purchase, or crossed the limit: the next read says nothing.
      final server = _Server([_response(percent: 70), _response(percent: 70, noOffer: true)]);
      final usage = UsageProvider(subscriptionRequest: server.call);
      addTearDown(usage.dispose);
      await usage.fetchSubscription();
      expect(FreeMinutesWarning.of(usage), isNotNull);
      await usage.fetchSubscription(fresh: true);
      expect(FreeMinutesWarning.of(usage), isNull);
    });
  });

  group('when the row is due', () {
    test('an answered step stays away until the next step or the next month', () async {
      final half = _step(50), most = _step(70);
      expect(half.due(ownsOmi: true), isTrue);
      expect(await half.answer(), isTrue);
      expect(half.due(ownsOmi: true), isFalse);
      expect(most.due(ownsOmi: true), isTrue, reason: 'the next step still shows');
      expect(await most.answer(), isTrue);
      expect(await half.answer(), isTrue, reason: 'a lower answer never lowers the stored step');
      expect(half.due(ownsOmi: true), isFalse);
      expect(most.due(ownsOmi: true), isFalse);
      expect(_step(50, resetAt: _january).due(ownsOmi: true), isTrue, reason: 'a new month');
      expect(_step(70, resetAt: _january).due(ownsOmi: true), isTrue);
    });

    test('the answer belongs to the account and the server month, not to the phone clock', () async {
      await _step(70).answer();
      expect(SharedPreferencesUtil().getString('freeMinutesWarningAnswered:free-owner'), '$_december:70');
      // A late December answer after a January one is already stored changes nothing.
      await _step(50, resetAt: _january).answer();
      await _step(70).answer();
      expect(SharedPreferencesUtil().getString('freeMinutesWarningAnswered:free-owner'), '$_january:50');

      await SharedPreferencesUtil().saveString('uid', 'second-account');
      expect(_step(50, resetAt: _january).due(ownsOmi: true), isTrue, reason: 'another account on this phone');
      await SharedPreferencesUtil().saveString('uid', 'free-owner');
      expect(_step(50, resetAt: _january).due(ownsOmi: true), isFalse);
    });

    test('an answer the phone cannot store still holds for the session, and says so', () async {
      store.refuse = true;
      final half = _step(50);
      expect(await half.answer(), isFalse);
      expect(store.refused, 2, reason: 'tried again once');
      expect(half.due(ownsOmi: true), isFalse);
      expect(_step(70).due(ownsOmi: true), isTrue);
    });

    test('a slow, failing write of 50% never replaces the 70% answered after it', () async {
      final half = _step(50), most = _step(70);
      // The 50% answer reaches the disk, which does not answer yet.
      store.slow = Completer<bool>();
      final gate = store.slow!;
      final first = half.answer();
      await Future<void>.delayed(Duration.zero);
      expect(store.asked, ['$_december:50']);
      // 70% is answered meanwhile; then the first write fails.
      final second = most.answer();
      gate.complete(false);
      expect(await first, isTrue);
      expect(await second, isTrue);
      expect(store.asked, ['$_december:50', '$_december:70'], reason: 'the retry stores the newest answer');

      // What the disk holds, with nothing of this session left.
      FreeMinutesRow.resetSession();
      SharedPreferences.resetStatic();
      SharedPreferencesStorePlatform.instance = store;
      await SharedPreferencesUtil.init();
      expect(SharedPreferencesUtil().getString('freeMinutesWarningAnswered:free-owner'), '$_december:70');
      expect(most.due(ownsOmi: true), isFalse);
      expect(half.due(ownsOmi: true), isFalse);
    });

    test('writes go one at a time: a 70% already stored is never followed by an older 50%', () async {
      final half = _step(50), most = _step(70);
      store.slow = Completer<bool>();
      final gate = store.slow!;
      final first = most.answer();
      await Future<void>.delayed(Duration.zero);
      final late = half.answer();
      final next = _step(50, resetAt: _january).answer();
      await Future<void>.delayed(Duration.zero);
      expect(store.asked, ['$_december:70'], reason: 'the others wait their turn');
      gate.complete(true);
      expect(await Future.wait([first, late, next]), [true, true, true]);
      expect(store.asked, ['$_december:70', '$_january:50'], reason: 'the older 50% is never written');
    });

    test('an answer that could not be stored is stored with the next one', () async {
      store.refuse = true;
      expect(await _step(50).answer(), isFalse);
      store.refuse = false;
      expect(await _step(50).answer(), isTrue, reason: 'the same answer again finds the disk behind');
      FreeMinutesRow.resetSession();
      SharedPreferences.resetStatic();
      SharedPreferencesStorePlatform.instance = store;
      await SharedPreferencesUtil.init();
      expect(_step(50).due(ownsOmi: true), isFalse);
    });

    test('a second install has no record of the answer (device-only, like the other Home prompts)', () async {
      await _step(50).answer();
      FreeMinutesRow.resetSession();
      SharedPreferences.resetStatic();
      SharedPreferencesStorePlatform.instance = _Store({'flutter.uid': 'free-owner'});
      await SharedPreferencesUtil.init();
      expect(_step(50).due(ownsOmi: true), isTrue);
    });

    test('not within the paywall pacing window', () {
      PaywallPacing.markShown(now: DateTime.now().subtract(const Duration(hours: 71)));
      expect(_step(50).due(ownsOmi: true), isFalse);
      PaywallPacing.markShown(now: DateTime.now().subtract(const Duration(hours: 73)));
      expect(_step(50).due(ownsOmi: true), isTrue);
    });

    test('not while another paywall is on its way to the screen', () async {
      // An automatic offer decided to open; its page has not drawn yet.
      final page = Completer<void>();
      final opening = PaywallPacing.present(() => page.future);
      expect(_step(70).due(ownsOmi: true), isFalse);
      PaywallPacing.markShown(now: DateTime.now().subtract(const Duration(hours: 73)));
      expect(_step(70).due(ownsOmi: true), isTrue, reason: 'the paywall recorded itself; this one is long ago');
      page.complete();
      await opening;

      // One that ends without ever showing a paywall holds nothing afterwards.
      await PaywallPacing.present(() async {});
      expect(_step(70).due(ownsOmi: true), isTrue);
    });

    test('not while the automatic Home trial offer is still waiting for its turn', () {
      SharedPreferencesUtil().homeTrialSheetPending = true;
      expect(_step(70).due(ownsOmi: true), isFalse);
      SharedPreferencesUtil().homeTrialSheetPending = false;
      expect(_step(70).due(ownsOmi: true), isTrue);
    });

    test('a known Omi owner on any phone; never an account with no Omi behind it', () async {
      final omi = [_conversation(ConversationSource.phone), _conversation(ConversationSource.omi)];
      final phoneOnly = [_conversation(ConversationSource.phone), _conversation(ConversationSource.desktop)];
      expect(FreeMinutesWarning.ownsOmi(null), isTrue, reason: 'an Omi is saved on this phone');

      await SharedPreferencesUtil().saveString('btDevice', '');
      expect(FreeMinutesWarning.ownsOmi(null), isFalse);
      expect(FreeMinutesWarning.ownsOmi(phoneOnly), isFalse);
      expect(FreeMinutesWarning.ownsOmi(omi), isTrue, reason: 'a replacement phone: the Omi shows in the account');

      await SharedPreferencesUtil().saveString(
          'btDevice', jsonEncode(BtDevice(name: 'Other', id: 'CC:DD', type: DeviceType.limitless, rssi: 0).toJson()));
      expect(FreeMinutesWarning.ownsOmi(phoneOnly), isFalse);
      expect(FreeMinutesWarning.ownsOmi(omi), isTrue, reason: 'another wearable is the active device');
      expect(_step(50).due(ownsOmi: false), isFalse);
    });

    test('an Omi saved on this phone counts whichever wearable is selected', () async {
      final prefs = SharedPreferencesUtil();
      final omi = BtDevice(name: 'Omi', id: 'AA:BB', type: DeviceType.omi, rssi: 0);
      final other = BtDevice(name: 'Other', id: 'CC:DD', type: DeviceType.limitless, rssi: 0);
      await prefs.btDeviceAdd(omi);
      await prefs.btDeviceAdd(other);
      expect(prefs.btDevice.id, 'CC:DD', reason: 'the other wearable is the selected one');
      expect(FreeMinutesWarning.ownsOmi(null), isTrue);
      expect(_step(50).due(ownsOmi: FreeMinutesWarning.ownsOmi(null)), isTrue);
      // The first-summary paywall keeps its own audience: the selected wearable.
      expect(ValueMomentPaywall.pairedOmi(), isFalse);

      await prefs.btDeviceForget('AA:BB');
      expect(FreeMinutesWarning.ownsOmi(null), isFalse, reason: 'the Omi was forgotten');
    });

    test('not when the reader transcribes with their own provider or on this phone', () async {
      await SharedPreferencesUtil()
          .saveCustomSttConfig(const CustomSttConfig(provider: SttProvider.deepgram, apiKey: 'key'));
      expect(_step(50).due(ownsOmi: true), isFalse);
    });
  });

  test('the plans it opens are counted under its own source, not unknown', () async {
    PlatformManager.instance.analytics.paywallOpened(FreeMinutesRow.source, currentPlan: 'basic');
    await AnalyticsManager.flushPending(force: true);
    expect(analytics.events.last.$1, 'Paywall Opened');
    expect(analytics.events.last.$2['source'], 'free_minutes_warning');
  });

  at('40% shows nothing; 50% shows the real numbers, the local reset day and a quiet Upgrade', (tester) async {
    await _pump(tester, response: _response(percent: 40));
    expect(_row, findsNothing);

    await _pump(tester, response: _response(percent: 50));
    expect(find.text(_half), findsOneWidget);
    // The month ends at a UTC midnight; the row shows the day that is on this phone.
    expect(find.text('Resets ${DateFormat.MMMd('en').format(DateTime.utc(2027, 1, 1).toLocal())}'), findsOneWidget);
    expect(tester.widget<OmiButton>(_upgrade).variant, OmiButtonVariant.secondary);
    expect(tester.widget<OmiButton>(_upgrade).size, OmiButtonSize.compact);
    expect(tester.getSize(_dismiss).shortestSide, greaterThanOrEqualTo(44));
    expect(tester.widget<Text>(find.text(_half)).style?.fontSize, OmiType.body.fontSize);
    // An ambient row: no card, tile or border of its own behind the text.
    expect(
        find.ancestor(of: find.text(_half), matching: find.byType(DecoratedBox)).evaluate().where((e) {
          final decoration = (e.widget as DecoratedBox).decoration;
          return decoration is BoxDecoration && decoration.color == OmiColors.surface1;
        }),
        isEmpty);
  });

  at('70% shows the row again with its own numbers; the limit shows nothing', (tester) async {
    await _pump(tester, response: _response(percent: 70));
    expect(find.text(_most), findsOneWidget);

    await _pump(tester, response: _response(percent: 100));
    expect(_row, findsNothing);
  });

  at('numbers and nouns follow the locale and the limit', (tester) async {
    String title(String locale, int used, int limit) =>
        lookupAppLocalizations(Locale(locale)).freeMinutesUsedTitle(used, limit);
    expect(title('en', 1, 2), '1 of 2 free minutes used');
    expect(title('en', 600, 1200), '600 of 1,200 free minutes used');
    expect(title('de', 600, 1200), '600 von 1.200 Freiminuten genutzt');
    expect(title('ru', 150, 300), 'Использовано 150 из 300 бесплатных минут');
    expect(title('ru', 10, 21), 'Использовано 10 из 21 бесплатной минуты');
    expect(title('ru', 2, 5), 'Использовано 2 из 5 бесплатных минут');
    expect(title('pl', 2, 22), 'Wykorzystano 2 z 22 darmowych minut');
    expect(title('ar', 150, 300), contains('دقيقة مجانية'));
    expect(title('ar', 2, 5), contains('دقائق مجانية'));
    expect(title('ro', 150, 300), '150 din 300 de minute gratuite folosite');
    expect(title('ro', 2, 5), '2 din 5 minute gratuite folosite');
    expect(title('ja', 150, 300), '無料枠を150/300分使用');
    final day = DateFormat.MMMd('ja').format(DateTime.utc(2027, 1, 1).toLocal());
    expect(lookupAppLocalizations(const Locale('ja')).freeMinutesResets(day), '$dayにリセット');
  });

  at('Shown is counted once per session for an account, month and step', (tester) async {
    final home = await _pump(tester);
    home.usage.notifyListeners();
    await tester.pump();
    await tester.pumpWidget(const SizedBox());
    await _pump(tester);
    expect(await events(tester), [('Plan Minutes Warning Shown', 50)]);

    home.usage.debugSetSubscription(_response(percent: 72));
    await _pump(tester, usage: home.usage);
    expect((await events(tester)).last, ('Plan Minutes Warning Shown', 70));
    expect(await events(tester), hasLength(2));

    await SharedPreferencesUtil().saveString('uid', 'second-account');
    await tester.pumpWidget(const SizedBox());
    await _pump(tester, usage: home.usage);
    expect(await events(tester), hasLength(3), reason: 'another account on this phone is another reader');

    _now = DateTime.utc(2027, 1, 20);
    home.usage.debugSetSubscription(_response(percent: 72, resetAt: _january));
    await tester.pumpWidget(const SizedBox());
    await _pump(tester, usage: home.usage);
    expect(await events(tester), hasLength(4), reason: 'a new month');
  });

  at('Shown waits until the row is in front of the reader: no page over Home', (tester) async {
    final home = await _pump(tester, response: _response(percent: 40));
    final navigator = tester.state<NavigatorState>(find.byType(Navigator));
    navigator.push(MaterialPageRoute<void>(builder: (_) => const Scaffold(body: Text('Settings'))));
    await tester.pumpAndSettle();

    home.usage.debugSetSubscription(_response(percent: 50));
    await tester.pumpAndSettle();
    expect(find.text('Settings'), findsOneWidget);
    expect(await events(tester), isEmpty, reason: 'Home is covered');
    expect(PaywallPacing.homeOfferSeen, isFalse);

    navigator.pop();
    await tester.pumpAndSettle();
    expect(find.text(_half), findsOneWidget);
    expect(await events(tester), [('Plan Minutes Warning Shown', 50)]);
    expect(PaywallPacing.homeOfferSeen, isTrue);
  });

  at('Shown waits for Home\'s tab and for the app to be in the foreground', (tester) async {
    final tabs = HomeProvider()..selectedIndex = HomeProvider.homeTab + 1;
    addTearDown(tabs.dispose);
    await _pump(tester, tabs: tabs);
    expect(await events(tester), isEmpty, reason: 'another tab is selected');

    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    tabs.selectedIndex = HomeProvider.homeTab;
    tabs.notifyListeners();
    await tester.pump();
    await tester.pump();
    expect(await events(tester), isEmpty, reason: 'the app is not in the foreground');

    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await tester.pump();
    await tester.pump();
    expect(await events(tester), [('Plan Minutes Warning Shown', 50)]);
  });

  at('a setting changed on another page is read when Home is in front again', (tester) async {
    await _pump(tester);
    expect(_row, findsOneWidget);
    final navigator = tester.state<NavigatorState>(find.byType(Navigator));
    navigator.push(MaterialPageRoute<void>(builder: (_) => const Scaffold(body: Text('Settings'))));
    await tester.pumpAndSettle();
    await SharedPreferencesUtil()
        .saveCustomSttConfig(const CustomSttConfig(provider: SttProvider.deepgram, apiKey: 'key'));
    navigator.pop();
    await tester.pumpAndSettle();
    expect(_row, findsNothing);
  });

  at('Upgrade sends Tapped at the tap, opens the plans once, and the step does not return', (tester) async {
    final home = await _pump(tester);
    await tester.tap(_upgrade);
    expect((await events(tester)).last, ('Plan Minutes Warning Tapped', 50));
    await tester.pump();

    expect(home.opened, hasLength(1));
    expect(home.opened.single.mounted, isTrue, reason: 'the opener outlives the row');
    expect(_row, findsNothing);

    home.usage.debugSetSubscription(_response(percent: 55));
    await tester.pump();
    expect(_row, findsNothing);
  });

  at('Upgrade looks again at the tap: an ended month or a paywall just shown opens nothing', (tester) async {
    final home = await _pump(tester);
    // The month ends between the frame that drew the row and the tap.
    _now = DateTime.utc(2027, 1, 1, 0, 0, 1);
    await tester.tap(_upgrade);
    await tester.pump();
    expect(home.opened, isEmpty);
    expect(_row, findsNothing);
    expect(SharedPreferencesUtil().getString('freeMinutesWarningAnswered:free-owner'), '$_december:50',
        reason: 'the answer is for the month the row showed, not the one on the clock');

    _now = DateTime.utc(2026, 12, 10, 15);
    FreeMinutesRow.resetSession();
    await SharedPreferencesUtil().remove('freeMinutesWarningAnswered:free-owner');
    await tester.pumpWidget(const SizedBox());
    final again = await _pump(tester);
    expect(_row, findsOneWidget);
    // Another surface showed a paywall and its tick has not rebuilt Home yet.
    await SharedPreferencesUtil().saveInt('paywallLastShownMs:free-owner', DateTime.now().millisecondsSinceEpoch);
    await tester.tap(_upgrade);
    await tester.pump();
    expect(again.opened, isEmpty);
    expect(_row, findsNothing);
  });

  // The trial page is the shipped paywall arm. The row does not go through the arms: a reader whose
  // Omi came with a year they have not applied must meet a code entry before a paid button.
  for (final redeem in [true, false]) {
    at(
        'the default Upgrade opens the native plans with a code action above the paid button '
        '(${redeem ? 'no-card redemption' : 'promo code field'})', (tester) async {
      tester.view.physicalSize = const Size(430, 2400);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final response = _response(prepaidCodeRedeem: redeem);
      final usage = _PlansUsage(subscriptionRequest: () async => response)..debugSetSubscription(response);
      addTearDown(usage.dispose);
      expect(usage.canRedeemPrepaidCode, redeem);
      await _pump(tester, usage: usage, open: FreeMinutesRow.open);

      await tester.tap(_upgrade);
      for (var i = 0; i < 20; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(tester.widget<PlansSheet>(find.byType(PlansSheet)).analyticsSource, 'free_minutes_warning');
      final code = redeem ? find.byKey(const ValueKey('prepaid_code_entry')) : find.text('Promo code');
      final paid = find.byKey(const ValueKey('plans_sheet_upgrade_button'));
      expect(code, findsOneWidget);
      expect(paid, findsOneWidget);
      expect(tester.getRect(code).bottom, lessThanOrEqualTo(tester.getRect(paid).top));
      expect(_row, findsNothing);
    });
  }

  at('the X opens nothing; Dismissed is counted once the row has left; 70% and next month return', (tester) async {
    final home = await _pump(tester);
    await tester.tap(_dismiss);
    expect((await events(tester)).map((e) => e.$1), isNot(contains('Plan Minutes Warning Dismissed')),
        reason: 'the row is still on screen');
    await tester.pump();

    expect(_row, findsNothing);
    expect(home.opened, isEmpty);
    expect((await events(tester)).last, ('Plan Minutes Warning Dismissed', 50));

    home.usage.debugSetSubscription(_response(percent: 60));
    await tester.pump();
    expect(_row, findsNothing, reason: 'still the dismissed step');

    home.usage.debugSetSubscription(_response(percent: 70));
    await tester.pump();
    expect(find.text(_most), findsOneWidget);
    await tester.tap(_dismiss);
    await tester.pump();
    expect(_row, findsNothing);
    expect((await events(tester)).where((e) => e.$1.endsWith('Dismissed')), [
      ('Plan Minutes Warning Dismissed', 50),
      ('Plan Minutes Warning Dismissed', 70),
    ]);

    _now = DateTime.utc(2027, 1, 20);
    home.usage.debugSetSubscription(_response(percent: 50, resetAt: _january));
    await tester.pump();
    expect(_row, findsOneWidget, reason: 'a new month');
  });

  at('the month ends while Home is open: the row leaves, one read follows, a failed read shows nothing',
      (tester) async {
    _now = DateTime.utc(2026, 12, 31, 23, 59, 30);
    final server = _Server([
      _response(percent: 70),
      null,
      null,
      _response(percent: 50, resetAt: _january, serverNow: DateTime.utc(2027, 1, 9)),
    ]);
    final usage = UsageProvider(subscriptionRequest: server.call);
    addTearDown(usage.dispose);
    await tester.runAsync(usage.fetchSubscription);
    await _pump(tester, usage: usage);
    expect(find.text(_most), findsOneWidget);

    // Midnight UTC passes with the app open.
    _now = DateTime.utc(2027, 1, 1, 0, 0, 0);
    await tester.pump(const Duration(seconds: 30));
    expect(_row, findsNothing, reason: 'December numbers are not shown in January');
    expect(server.reads, 1);
    _now = DateTime.utc(2027, 1, 1, 0, 0, 2);
    await tester.pump(const Duration(seconds: 2));
    await tester.runAsync(() => Future<void>.delayed(Duration.zero));
    await tester.pump();
    expect(server.reads, 2, reason: 'one read of the new month');
    expect(_row, findsNothing, reason: 'the read failed');
    expect(SharedPreferencesUtil().getString('freeMinutesWarningAnswered:free-owner'), isEmpty,
        reason: 'nothing was answered for January');

    // The next read still fails: nothing. Then January answers.
    await tester.runAsync(usage.fetchSubscription);
    await tester.pump();
    expect(_row, findsNothing);
    _now = DateTime.utc(2027, 1, 9);
    await tester.runAsync(usage.fetchSubscription);
    await tester.pump();
    expect(find.text(_half), findsOneWidget);
    expect(find.text('Resets ${DateFormat.MMMd('en').format(DateTime.utc(2027, 2, 1).toLocal())}'), findsOneWidget);
  });

  at('a December answer on hand in January is not shown, and a December dismissal does not carry over', (tester) async {
    final home = await _pump(tester);
    await tester.tap(_dismiss);
    await tester.pump();
    expect(_row, findsNothing);

    // The app comes back in January with the December answer still on hand.
    _now = DateTime.utc(2027, 1, 2);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    home.usage.notifyListeners();
    await tester.pump();
    expect(_row, findsNothing);

    home.usage.debugSetSubscription(_response(percent: 50, resetAt: _january));
    await tester.pump();
    expect(find.text(_half), findsOneWidget);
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

  at('a waiting automatic Home trial offer goes first: no row, no Shown, until it has had its turn', (tester) async {
    SharedPreferencesUtil().homeTrialSheetPending = true;
    final home = await _pump(tester, response: _response(percent: 70));
    expect(_row, findsNothing);
    expect(await events(tester), isEmpty);
    expect(PaywallPacing.homeOfferSeen, isFalse);

    // The trial sheet opens: it records itself like every paywall.
    SharedPreferencesUtil().homeTrialSheetPending = false;
    PaywallPacing.markShown();
    await tester.pump();
    await tester.pump();
    home.usage.notifyListeners();
    await tester.pump();
    expect(_row, findsNothing, reason: 'one paywall prompt this session, and the pacing window after it');
    expect(await events(tester), isEmpty);
  });

  at('largest text stacks Upgrade under the copy, on screen, in light and dark', (tester) async {
    tester.view.physicalSize = const Size(402, 874);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    for (final brightness in Brightness.values) {
      await _pump(tester, textScale: 3.2, brightness: brightness);
      expect(tester.takeException(), isNull);
      final title = tester.getRect(find.text(_half));
      final upgrade = tester.getRect(_upgrade);
      expect(upgrade.top, greaterThanOrEqualTo(title.bottom));
      expect(upgrade.right, lessThanOrEqualTo(402));
      expect(tester.getRect(_dismiss).right, lessThanOrEqualTo(402));
    }
  });

  at('Upgrade sits beside the copy while the sentence fits in two lines, and under it when it does not', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    // The test font is one em a letter: the English sentence needs a wide row to stay in two lines.
    tester.view.physicalSize = const Size(900, 874);
    await _pump(tester);
    var title = tester.getRect(find.text(_half)), upgrade = tester.getRect(_upgrade);
    expect(upgrade.left, greaterThanOrEqualTo(title.right));
    expect(upgrade.center.dy, inInclusiveRange(title.top, tester.getRect(_row).bottom));
    expect(title.height, lessThan(OmiType.body.fontSize! * 3), reason: 'two lines at most');

    // The same sentence at phone width would take more lines beside the button than under it.
    tester.view.physicalSize = const Size(402, 874);
    await _pump(tester);
    expect(tester.takeException(), isNull);
    title = tester.getRect(find.text(_half));
    upgrade = tester.getRect(_upgrade);
    expect(upgrade.top, greaterThanOrEqualTo(title.bottom));
    expect(title.right, greaterThan(upgrade.left), reason: 'the copy has the row to itself');
    expect(tester.getRect(_dismiss).size, const Size(44, 44));
  });

  at('long locales wrap without overflow at phone width, and Arabic mirrors the row', (tester) async {
    tester.view.physicalSize = const Size(375, 812);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    for (final locale in const [Locale('de'), Locale('ru'), Locale('ja'), Locale('ar')]) {
      await _pump(tester, locale: locale, response: _response(percent: 70));
      expect(tester.takeException(), isNull, reason: locale.languageCode);
      expect(_row, findsOneWidget);
      final close = tester.getCenter(_dismiss).dx, action = tester.getCenter(_upgrade).dx;
      expect(close < action, locale.languageCode == 'ar', reason: 'the X is at the end of the row');
    }
  });
}
