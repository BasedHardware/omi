import 'dart:convert';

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
import 'package:omi/pages/paywall/paywall_router.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../../spine/c7_registry_test.dart' show RecordingAdapter;

// Free owners used to hear about the monthly limit only when it held a recording. Home now says how
// many of the month's free minutes are used at 50% and again at 70%, with Upgrade and a close X.

const _limit = 300 * 60;
final _december = DateTime.utc(2027, 1, 1).millisecondsSinceEpoch ~/ 1000;
final _january = DateTime.utc(2027, 2, 1).millisecondsSinceEpoch ~/ 1000;
DateTime _now = DateTime.utc(2026, 12, 10, 15);

/// A subscription read. [usedSeconds] is what the limit is enforced with: the allowance says how
/// much is left of it. [counterSeconds] is the separate transcription counter.
UserSubscriptionResponse _response({
  int percent = 50,
  int? usedSeconds,
  int? counterSeconds,
  int limit = _limit,
  PlanType plan = PlanType.basic,
  bool prepaid = false,
  bool showUi = true,
  bool trialEligible = true,
  String? stripeSubscriptionId,
  PaymentIssue? issue,
  TranscriptionAllowanceSnapshot? allowance,
  bool noAllowance = false,
  int? resetAt,
  bool noReset = false,
  HeldAudioSummary? held,
}) {
  final used = usedSeconds ?? limit * percent ~/ 100;
  return UserSubscriptionResponse(
    subscription: Subscription(
      plan: plan,
      status: SubscriptionStatus.active,
      prepaid: prepaid,
      stripeSubscriptionId: stripeSubscriptionId,
    ),
    transcriptionSecondsUsed: counterSeconds ?? used,
    transcriptionSecondsLimit: limit,
    wordsTranscribedUsed: 0,
    wordsTranscribedLimit: 0,
    insightsGainedUsed: 0,
    insightsGainedLimit: 0,
    showSubscriptionUi: showUi,
    trialEligible: trialEligible,
    paymentIssue: issue,
    heldAudio: held,
    chatQuotaResetAt: noReset ? null : resetAt ?? _december,
    transcriptionAllowance: noAllowance
        ? null
        : allowance ??
            (used >= limit
                ? const TranscriptionAllowanceSnapshot(
                    mode: 'on_device', reason: 'plan_allowance_exhausted', remainingSeconds: 0)
                : TranscriptionAllowanceSnapshot(
                    mode: 'managed', reason: 'plan_within_allowance', remainingSeconds: limit - used)),
  );
}

UsageProvider _usage(UserSubscriptionResponse response) => UsageProvider()..debugSetSubscription(response);

FreeMinutesWarning? _warning(UserSubscriptionResponse response) {
  final usage = _usage(response);
  addTearDown(usage.dispose);
  return withClock(Clock(() => _now), () => FreeMinutesWarning.of(usage));
}

FreeMinutesWarning _step(int threshold, {int? resetAt}) => FreeMinutesWarning(
      usedMinutes: 300 * threshold ~/ 100,
      limitMinutes: 300,
      threshold: threshold,
      resetsAt: DateTime.fromMillisecondsSinceEpoch((resetAt ?? _december) * 1000, isUtc: true),
    );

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

/// Lets a test refuse the row's write, as a full or failing disk would.
class _Store extends InMemorySharedPreferencesStore {
  _Store(super.data) : super.withData();
  bool refuse = false;
  int refused = 0;

  @override
  Future<bool> setValue(String valueType, String key, Object value) async {
    if (refuse && key.contains('freeMinutesWarningAnswered')) {
      refused++;
      return false;
    }
    return super.setValue(valueType, key, value);
  }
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

  group('who is warned, and with which numbers', () {
    test('nothing under half; 50 from half; 70 from 70%; nothing at the limit', () {
      expect(_warning(_response(percent: 40)), isNull);
      expect(_warning(_response(usedSeconds: _limit ~/ 2 - 1)), isNull);
      expect(_warning(_response(percent: 50)), _step(50));
      expect(_warning(_response(percent: 69))?.threshold, 50);
      expect(_warning(_response(percent: 70)), _step(70));
      expect(_warning(_response(percent: 100)), isNull);
      expect(_warning(_response(percent: 120)), isNull);
    });

    test('the cap comes from the server, never a constant', () {
      final warning = _warning(_response(limit: 500 * 60, usedSeconds: 400 * 60))!;
      expect((warning.usedMinutes, warning.limitMinutes, warning.threshold), (400, 500, 70));
    });

    test('the numbers are the ones the limit is enforced with, not the transcription counter', () {
      // 9,000 s transcribed, but 17,400 s of speech counted against an 18,000 s cap: 10 minutes left.
      final speech = _warning(_response(counterSeconds: 9000, usedSeconds: 17400))!;
      expect((speech.usedMinutes, speech.limitMinutes, speech.threshold), (290, 300, 70));
      // The counter alone past half warns nobody while the allowance says a third is used.
      expect(_warning(_response(counterSeconds: 17400, usedSeconds: 6000)), isNull);
    });

    test('no allowance answer, a different kind of allowance or an inconsistent one: no row', () {
      const snapshot = TranscriptionAllowanceSnapshot.new;
      expect(_warning(_response(noAllowance: true)), isNull, reason: 'an older server sends counters only');
      for (final allowance in [
        snapshot(mode: 'managed', reason: 'byok'),
        snapshot(mode: 'managed', reason: 'plan_unlimited'),
        snapshot(mode: 'managed', reason: 'usage_budget_available'),
        snapshot(mode: 'managed', reason: 'usage_budget_available', remainingSeconds: 9000),
        snapshot(mode: 'on_device', reason: 'allowance_unavailable', remainingSeconds: 0),
        snapshot(mode: 'on_device', reason: 'plan_allowance_exhausted', remainingSeconds: 0),
        snapshot(mode: 'managed', reason: 'plan_within_allowance'),
        snapshot(mode: 'managed', reason: 'plan_within_allowance', remainingSeconds: 0),
        snapshot(mode: 'managed', reason: 'plan_within_allowance', remainingSeconds: _limit + 60),
      ]) {
        expect(_warning(_response(allowance: allowance)), isNull, reason: '${allowance.reason} ${allowance.mode}');
      }
      expect(_warning(_response(limit: 0, usedSeconds: 0)), isNull, reason: 'no finite limit');
    });

    test('small limits never read as nothing, more than the limit, or a negative number', () {
      expect(_warning(_response(usedSeconds: _limit - 10))?.usedMinutes, 299, reason: 'the last half minute');
      expect(_warning(_response(limit: 20, usedSeconds: 15)), isNull, reason: 'a limit under a minute has no row');
      expect(_warning(_response(limit: 80, usedSeconds: 60)), isNull, reason: '"1 of 1" says nothing');
      final two = _warning(_response(limit: 120, usedSeconds: 110))!;
      expect((two.usedMinutes, two.limitMinutes), (1, 2));
      final early = _warning(_response(limit: 120, usedSeconds: 60))!;
      expect((early.usedMinutes, early.limitMinutes), (1, 2));
    });

    test('only a free plan with no billing history the server knows of', () {
      expect(_warning(_response(plan: PlanType.unlimitedV2)), isNull, reason: 'paid or trialing');
      expect(_warning(_response(prepaid: true)), isNull, reason: 'prepaid');
      expect(
        _warning(_response(issue: const PaymentIssue(status: 'past_due', plan: PlanType.unlimitedV2))),
        isNull,
        reason: 'a declined renewal has its own row',
      );
      expect(_warning(_response(showUi: false)), isNull, reason: 'subscription UI hidden');
      expect(FreeMinutesWarning.of(null), isNull);
      final unread = UsageProvider();
      addTearDown(unread.dispose);
      expect(FreeMinutesWarning.of(unread), isNull);
    });

    // Each of these reaches the app as the Free plan with no payment issue. What tells them from a
    // reader who never subscribed is `trial_eligible`, which the server refuses to all of them.
    test('an unresolved or past subscription reads as Free and gets no row', () {
      expect(
        _warning(_response(trialEligible: false, stripeSubscriptionId: 'sub_past_due')),
        isNull,
        reason: 'Stripe past_due with no recovery invoice (a failed first trial charge)',
      );
      expect(
        _warning(_response(trialEligible: false, stripeSubscriptionId: 'sub_lookup_failed')),
        isNull,
        reason: 'the invoice lookup failed, so the server sent no payment issue',
      );
      expect(_warning(_response(trialEligible: false)), isNull, reason: 'Google Play account hold: token still open');
      expect(
        _warning(_response(trialEligible: false, stripeSubscriptionId: 'sub_ended')),
        isNull,
        reason: 'a fully ended subscription: the plans sheet stays theirs, the row does not',
      );
    });

    test('a server that does not say whether the reader ever subscribed gets no row', () {
      final json = _response().toJson()..remove('trial_eligible');
      final older = UserSubscriptionResponse.fromJson(json);
      expect(older.trialEligible, isFalse);
      expect(_warning(older), isNull);
      final current = UserSubscriptionResponse.fromJson({...json, 'trial_eligible': true});
      expect(_warning(current), _step(50), reason: 'the same read from a server that says so');
    });

    test('nothing once a recording is held', () {
      const held = HeldAudioSummary(seconds: 600, resetAt: 0, retainLive: false, count: 1);
      expect(_warning(_response(percent: 70, held: held)), isNull);
      // Recordings waiting in the cloud have their own offer in Activity.
      const waiting = CloudHeldAudio(count: 2, seconds: 900);
      expect(_warning(_response(percent: 70).withCloudHeldAudio(waiting)), isNull);
      expect(_warning(_response(percent: 70).withCloudHeldAudio(null)), isNotNull);
    });
  });

  group('the month the numbers belong to', () {
    test('comes from the server and ends with it, whatever the phone says', () {
      expect(_warning(_response())?.resetsAt, DateTime.utc(2027, 1, 1));
      _now = DateTime.utc(2026, 12, 31, 23, 59, 59);
      expect(_warning(_response()), isNotNull);
      _now = DateTime.utc(2027, 1, 1);
      expect(_warning(_response()), isNull, reason: 'December numbers on January 1');
      _now = DateTime.utc(2027, 1, 20);
      expect(_warning(_response(resetAt: _january))?.resetsAt, DateTime.utc(2027, 2, 1));
    });

    test('a skewed phone clock hides the row instead of dating it wrongly', () {
      _now = DateTime.utc(2027, 1, 3);
      expect(_warning(_response()), isNull, reason: 'phone three days ahead of a December answer');
      _now = DateTime.utc(2026, 11, 20);
      expect(_warning(_response()), isNull, reason: 'phone six weeks behind: the month cannot be placed');
      _now = DateTime.utc(2026, 12, 10, 3);
      expect(_warning(_response())?.resetsAt, DateTime.utc(2027, 1, 1), reason: 'hours off: still the server month');
    });

    test('no month end, or one that is not a month end: no row', () {
      expect(_warning(_response(noReset: true)), isNull);
      expect(_warning(_response(resetAt: 0)), isNull);
      expect(_warning(_response(resetAt: _december + 3600)), isNull);
      expect(_warning(_response(resetAt: DateTime.utc(2026, 12, 15).millisecondsSinceEpoch ~/ 1000)), isNull);
    });

    test('a failed read retires the plan on hand until a read succeeds', () async {
      final server = _Server([_response(), null, null, _response(percent: 72)]);
      final usage = UsageProvider(subscriptionRequest: server.call);
      addTearDown(usage.dispose);
      FreeMinutesWarning? warning() => withClock(Clock(() => _now), () => FreeMinutesWarning.of(usage));

      await usage.fetchSubscription();
      expect(warning(), _step(50));
      await usage.fetchSubscription();
      expect(usage.subscription, isNotNull, reason: 'the provider keeps the earlier plan');
      expect(warning(), isNull);
      final retry = usage.fetchSubscription();
      expect(warning(), isNull, reason: 'still the earlier answer while the retry is in flight');
      await retry;
      expect(warning(), isNull);
      await usage.fetchSubscription();
      expect(warning()?.threshold, 70);
    });

    test('an upgrade the phone could not read back does not leave the free row selling', () async {
      final server = _Server([_response(percent: 70), null]);
      final usage = UsageProvider(subscriptionRequest: server.call);
      addTearDown(usage.dispose);
      await usage.fetchSubscription();
      expect(withClock(Clock(() => _now), () => FreeMinutesWarning.of(usage)), isNotNull);
      // Paid elsewhere; this phone's read of the new plan fails.
      await usage.fetchSubscription(fresh: true);
      expect(withClock(Clock(() => _now), () => FreeMinutesWarning.of(usage)), isNull);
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

    test('not when the reader transcribes with their own provider or on this phone', () async {
      await SharedPreferencesUtil()
          .saveCustomSttConfig(const CustomSttConfig(provider: SttProvider.deepgram, apiKey: 'key'));
      expect(_step(50).due(ownsOmi: true), isFalse);
    });
  });

  test('the paywall it opens is counted under its own source, not unknown', () async {
    expect(PaywallRouter.sourceWire(FreeMinutesRow.source), PaywallVariantShownSource.freeMinutesWarning);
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

  at('the default Upgrade opens the existing trial page for the reader the row is shown to', (tester) async {
    await _pump(tester, open: FreeMinutesRow.open);
    await tester.tap(_upgrade);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 600));
    final page = tester.widget<TrialPaywallPage>(find.byType(TrialPaywallPage));
    expect(page.source, 'free_minutes_warning');
    expect(_row, findsNothing);
  });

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
    final server = _Server([_response(percent: 70), null, null, _response(percent: 50, resetAt: _january)]);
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
