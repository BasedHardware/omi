// The mobile-retention-tuning payload: parsing, ranges, defaults, the two id lists, per-account
// caching, the fallback report, and every call site that reads a tunable number.
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/conversations/home/home_setup_reminder.dart';
import 'package:omi/pages/home/widgets/quiet_payer_row.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_onboarding_flow.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';
import 'package:omi/pages/voice_profile/teach_voice_view.dart';
import 'package:omi/services/experiments/pendant_absence.dart';
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/services/sync_health_watchdog.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/widgets/upgrade_alert.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const shipped = {
    RetentionKnob.quietRowDays: 5,
    RetentionKnob.pendantAbsenceDays: 3,
    RetentionKnob.firstRecordingMinWords: 15,
    RetentionKnob.firstRecordingFallbackWords: 60,
    RetentionKnob.firstRecordingVoiceSeconds: 12,
    RetentionKnob.lowBatteryPercent: 20,
    RetentionKnob.setupReminderReturnDays: 30,
    RetentionKnob.syncStallHours: 24,
    RetentionKnob.syncStallAlertCooldownHours: 24,
    RetentionKnob.updateToastAfterDays: 2,
    RetentionKnob.onboardingConnectFirst: 0,
    RetentionKnob.freshLook: 0,
    RetentionKnob.audioUnavailableLine: 0,
  };

  late List<Map<String, String>> reported;
  void report(FallbackEvent event) => reported.add(event.toFields());

  Future<void> signIn(String uid, {Map<String, Object> saved = const {}}) async {
    SharedPreferences.setMockInitialValues({'uid': uid, ...saved});
    await SharedPreferencesUtil.init();
    RetentionTuning.resetForTesting();
  }

  setUp(() async {
    reported = [];
    await signIn('owner');
  });

  tearDown(() {
    AnalyticsManager.resetForTesting();
    RetentionTuning.resetForTesting();
  });

  group('defaults and ranges', () {
    test('the built-in defaults are the numbers the app shipped with', () {
      expect({for (final knob in RetentionKnob.values) knob: knob.fallback}, shipped);
      for (final knob in RetentionKnob.values) {
        expect(knob.value, knob.fallback, reason: '${knob.wireName} with no payload');
        expect(knob.fallback, inInclusiveRange(knob.min, knob.max), reason: knob.wireName);
      }
      expect(RetentionKnob.values.map((knob) => knob.wireName).toSet(), hasLength(RetentionKnob.values.length));
    });

    test('the quiet row can only be lengthened: its title says 5 days', () {
      expect(RetentionKnob.quietRowDays.min, 5);
    });

    test('each knob accepts both ends of its range and refuses one past them', () {
      for (final knob in RetentionKnob.values) {
        for (final ok in [knob.min, knob.max]) {
          final parsed = RetentionTuning.parse({knob.wireName: ok});
          expect(parsed.values, {knob: ok}, reason: '${knob.wireName}=$ok');
          expect(parsed.faults, isEmpty);
        }
        for (final bad in [knob.min - 1, knob.max + 1, if (knob.min > 0) 0, -1]) {
          final parsed = RetentionTuning.parse({knob.wireName: bad});
          expect(parsed.values, isEmpty, reason: '${knob.wireName}=$bad');
          expect(parsed.faults, {RetentionTuningFault.outOfRange});
        }
      }
    });
  });

  group('parsing', () {
    test('no payload is the normal case: defaults, nothing to report', () {
      final parsed = RetentionTuning.parse(null);
      expect(parsed.values, isEmpty);
      expect(parsed.faults, isEmpty);
    });

    test('a JSON object or its text sets only the knobs it names', () {
      const expected = {RetentionKnob.quietRowDays: 7, RetentionKnob.lowBatteryPercent: 15};
      expect(RetentionTuning.parse({'quiet_row_days': 7, 'low_battery_percent': 15}).values, expected);
      expect(RetentionTuning.parse('{"quiet_row_days":7,"low_battery_percent":15}').values, expected);
      expect(RetentionTuning.parse('{"quiet_row_days":7,"low_battery_percent":15}').faults, isEmpty);
    });

    test('keys this build does not know are ignored without a report', () {
      final parsed = RetentionTuning.parse({'quiet_row_days': 6, 'a_later_knob': 99});
      expect(parsed.values, {RetentionKnob.quietRowDays: 6});
      expect(parsed.faults, isEmpty);
    });

    test('a value that is not a whole number keeps its default and is malformed', () {
      for (final bad in <Object?>[
        '7',
        7.0,
        7.5,
        true,
        null,
        [7],
        {'days': 7}
      ]) {
        final parsed = RetentionTuning.parse({'quiet_row_days': bad});
        expect(parsed.values, isEmpty, reason: '$bad');
        expect(parsed.faults, {RetentionTuningFault.malformed}, reason: '$bad');
      }
    });

    test('a payload that is not a JSON object is malformed as a whole', () {
      for (final bad in <Object>[
        'not json',
        '[1,2]',
        '7',
        7,
        [1],
        true
      ]) {
        final parsed = RetentionTuning.parse(bad);
        expect(parsed.values, isEmpty, reason: '$bad');
        expect(parsed.faults, {RetentionTuningFault.malformed}, reason: '$bad');
      }
    });

    test('one bad value does not void the good ones beside it', () {
      final parsed = RetentionTuning.parse({'quiet_row_days': 3, 'pendant_absence_days': 5, 'sync_stall_hours': 'x'});
      expect(parsed.values, {RetentionKnob.pendantAbsenceDays: 5});
      expect(parsed.faults, {RetentionTuningFault.outOfRange, RetentionTuningFault.malformed});
    });
  });

  group('lists', () {
    const order = RetentionList.homePromptOrder;
    const skip = RetentionList.onboardingSkip;

    test('no payload, or no list in it, is the shipped behaviour', () {
      expect(order.value, isEmpty);
      expect(skip.value, isEmpty);
      expect(RetentionTuning.parse({'quiet_row_days': 7}).lists, isEmpty);
      expect(RetentionTuning.parse({'onboarding_skip': <String>[]}).lists, isEmpty);
      expect(RetentionTuning.parse({'onboarding_skip': <String>[]}).faults, isEmpty);
    });

    test('only these ids can ever be listed', () {
      expect(
          order.allowed, ['voice_profile', 'device_guide', 'new_owner_offer', 'free_minutes', 'locked_row', 'review']);
      expect(skip.allowed, ['first_memory', 'device_tutorial', 'about', 'found_omi', 'ai_tools']);
    });

    test('a valid list is kept in payload order, next to the numbers', () {
      final parsed = RetentionTuning.parse({
        'home_prompt_order': ['review', 'voice_profile'],
        'onboarding_skip': ['ai_tools', 'found_omi'],
        'quiet_row_days': 7,
      });
      expect(parsed.lists, {
        order: ['review', 'voice_profile'],
        skip: ['ai_tools', 'found_omi'],
      });
      expect(parsed.values, {RetentionKnob.quietRowDays: 7});
      expect(parsed.faults, isEmpty);
    });

    test('a step or prompt that must stay is refused and the rest of the list still applies', () {
      for (final fixed in [
        'sign_in',
        'consent',
        'name',
        'notifications',
        'location',
        'background',
        'language',
        'pairing'
      ]) {
        final parsed = RetentionTuning.parse({
          'onboarding_skip': [fixed, 'found_omi']
        });
        expect(
            parsed.lists,
            {
              skip: ['found_omi']
            },
            reason: fixed);
        expect(parsed.faults, {RetentionTuningFault.outOfRange}, reason: fixed);
      }
      for (final fixed in ['payment', 'monthly_move', 'phone_only', 'plan_choice', 'yearly_switch']) {
        final parsed = RetentionTuning.parse({
          'home_prompt_order': [fixed]
        });
        expect(parsed.lists, isEmpty, reason: fixed);
        expect(parsed.faults, {RetentionTuningFault.outOfRange}, reason: fixed);
      }
    });

    test('a list of the wrong shape is malformed: not a list, not ids, or an id twice', () {
      for (final bad in <Object?>[
        'found_omi',
        4,
        {'found_omi': true},
        null
      ]) {
        final parsed = RetentionTuning.parse({'onboarding_skip': bad});
        expect(parsed.lists, isEmpty, reason: '$bad');
        expect(parsed.faults, {RetentionTuningFault.malformed}, reason: '$bad');
      }
      final parsed = RetentionTuning.parse({
        'home_prompt_order': ['review', 7, 'review', 'device_guide']
      });
      expect(parsed.lists, {
        order: ['review', 'device_guide']
      });
      expect(parsed.faults, {RetentionTuningFault.malformed});
    });

    test('a list follows the account like the numbers: applied, saved, dropped with the rule', () async {
      RetentionTuning.apply({
        'onboarding_skip': ['found_omi', 'pairing'],
        'home_prompt_order': ['review'],
      }, report: report);
      expect(skip.value, ['found_omi']);
      expect(order.value, ['review']);
      expect(reported.single['reason'], 'out_of_range');

      final saved = SharedPreferencesUtil().getString(RetentionTuning.cacheKey);
      await signIn('owner', saved: {RetentionTuning.cacheKey: saved});
      expect(skip.value, ['found_omi']);
      await signIn('someone-else', saved: {RetentionTuning.cacheKey: saved});
      expect(skip.value, isEmpty);

      await signIn('owner', saved: {RetentionTuning.cacheKey: saved});
      RetentionTuning.apply(null, report: report);
      expect(skip.value, isEmpty);
      expect(order.value, isEmpty);
    });

    test('without tracking consent no list applies', () async {
      RetentionTuning.apply({
        'onboarding_skip': ['found_omi']
      }, report: report);
      await AnalyticsManager().optOutTracking();
      expect(skip.value, isEmpty);
    });

    test('onboarding: a left-out step gives way to the next, the last one to the end of the flow', () {
      const firstMemory = 5, foundOmi = 6, name = 7, agents = 8, done = -1;
      expect(pocketOnboardingAfterSkips(foundOmi, const []), foundOmi);
      expect(pocketOnboardingAfterSkips(agents, const []), agents);
      expect(pocketOnboardingAfterSkips(foundOmi, const ['found_omi']), agents);
      expect(pocketOnboardingAfterSkips(foundOmi, const ['ai_tools']), foundOmi);
      expect(pocketOnboardingAfterSkips(agents, const ['ai_tools']), done);
      expect(pocketOnboardingAfterSkips(foundOmi, const ['found_omi', 'ai_tools']), done);
      // Nothing before "how did you find us" moves, whatever the list holds.
      for (var page = 0; page <= 4; page++) {
        expect(pocketOnboardingAfterSkips(page, skip.allowed), page);
      }
      expect(pocketOnboardingAfterSkips(name, skip.allowed), name);
      expect(pocketOnboardingAfterSkips(firstMemory, const ['found_omi', 'ai_tools']), firstMemory);
    });
  });

  group('the share of accounts that starts onboarding with an Omi', () {
    const knob = RetentionKnob.onboardingConnectFirst;

    /// Which of 1,000 accounts [percent] picks.
    Future<Set<int>> picked(int percent) async {
      final accounts = <int>{};
      for (var i = 0; i < 1000; i++) {
        await SharedPreferencesUtil().saveString('uid', 'account-$i');
        RetentionTuning.apply({'onboarding_connect_first': percent}, report: report);
        if (RetentionTuning.picks(knob)) accounts.add(i);
      }
      return accounts;
    }

    test('0 is nobody, 100 everybody, 90 about nine in ten', () async {
      expect(await picked(0), isEmpty);
      expect((await picked(90)).length, inInclusiveRange(870, 930));
      expect(await picked(100), hasLength(1000));
      expect(reported, isEmpty);
    });

    test('raising the number adds accounts and drops none', () async {
      var before = await picked(5);
      expect(before, isNotEmpty);
      for (final percent in [10, 50, 90, 100]) {
        final now = await picked(percent);
        expect(now.containsAll(before), isTrue, reason: '$percent%');
        expect(now.length, greaterThan(before.length), reason: '$percent%');
        before = now;
      }
    });

    test('nobody without a payload, and nobody signed out', () async {
      expect(RetentionTuning.picks(knob), isFalse);
      await signIn('');
      RetentionTuning.apply({'onboarding_connect_first': 100}, report: report);
      expect(RetentionTuning.picks(knob), isFalse);
    });
  });

  group('the signed-in account', () {
    test('a fresh answer applies at once and survives a cold start for that account only', () async {
      RetentionTuning.apply({'quiet_row_days': 9}, report: report);
      expect(RetentionKnob.quietRowDays.value, 9);
      expect(RetentionKnob.pendantAbsenceDays.value, 3);
      expect(reported, isEmpty);

      final saved = SharedPreferencesUtil().getString(RetentionTuning.cacheKey);
      expect(saved, isNot(contains('owner')), reason: 'the account is kept as a one-way digest');

      await signIn('owner', saved: {RetentionTuning.cacheKey: saved});
      expect(RetentionKnob.quietRowDays.value, 9);

      await signIn('someone-else', saved: {RetentionTuning.cacheKey: saved});
      expect(RetentionKnob.quietRowDays.value, 5);
    });

    test('switching account in one app session drops the previous account answer', () async {
      RetentionTuning.apply({'quiet_row_days': 9}, report: report);
      await SharedPreferencesUtil().saveString('uid', 'someone-else');
      expect(RetentionKnob.quietRowDays.value, 5);
    });

    test('an open screen hears of another account even when nothing is set for it', () async {
      RetentionTuning.apply({'fresh_look': 1});
      var heard = 0;
      void listener() => heard++;
      RetentionTuning.changes.addListener(listener);
      addTearDown(() => RetentionTuning.changes.removeListener(listener));
      await SharedPreferencesUtil().saveString('uid', 'someone-else');
      expect(RetentionKnob.freshLook.value, 0);
      RetentionTuning.apply(null);
      expect(heard, 1);
      RetentionTuning.apply(null);
      expect(heard, 1);
    });

    test('an open screen hears a changed answer, and nothing when it is the same one again', () {
      var heard = 0;
      void listener() => heard++;
      RetentionTuning.changes.addListener(listener);
      addTearDown(() => RetentionTuning.changes.removeListener(listener));
      RetentionTuning.apply({'quiet_row_days': 7});
      RetentionTuning.apply({'quiet_row_days': 7});
      expect(heard, 1);
      RetentionTuning.apply(null);
      expect(heard, 2);
    });

    test('signed out: nothing applies and nothing is saved', () async {
      await signIn('');
      RetentionTuning.apply({'quiet_row_days': 9}, report: report);
      expect(RetentionKnob.quietRowDays.value, 5);
      expect(SharedPreferencesUtil().getString(RetentionTuning.cacheKey), isEmpty);
    });

    test('the rule going away restores the defaults and forgets the saved answer', () {
      RetentionTuning.apply({'quiet_row_days': 9}, report: report);
      RetentionTuning.apply(null, report: report);
      expect(RetentionKnob.quietRowDays.value, 5);
      expect(SharedPreferencesUtil().getString(RetentionTuning.cacheKey), isEmpty);
      expect(reported, isEmpty);
    });

    test('a saved answer is validated again when it is loaded', () async {
      RetentionTuning.apply({'quiet_row_days': 9}, report: report);
      final saved = jsonDecode(SharedPreferencesUtil().getString(RetentionTuning.cacheKey)) as Map<String, dynamic>;
      await signIn('owner', saved: {
        RetentionTuning.cacheKey: jsonEncode({
          ...saved,
          'p': {'quiet_row_days': 4000, 'low_battery_percent': 10}
        }),
      });
      expect(RetentionKnob.quietRowDays.value, 5);
      expect(RetentionKnob.lowBatteryPercent.value, 10);

      await signIn('owner', saved: {RetentionTuning.cacheKey: 'not json'});
      expect(RetentionKnob.quietRowDays.value, 5);
    });

    test('without tracking consent the flag store is never read, so a saved answer is not used', () async {
      RetentionTuning.apply({'quiet_row_days': 9}, report: report);
      await AnalyticsManager().optOutTracking();
      expect(RetentionKnob.quietRowDays.value, 5);
    });
  });

  group('fallback report', () {
    test('a refused value is reported once per payload, with the shared closed fields', () {
      RetentionTuning.apply({'quiet_row_days': 3, 'low_battery_percent': 15}, report: report);
      expect(RetentionKnob.quietRowDays.value, 5);
      expect(RetentionKnob.lowBatteryPercent.value, 15);
      expect(reported, [
        {
          'component': 'remote_tuning',
          'area': 'remote_tuning',
          'from': 'none',
          'to': 'none',
          'reason': 'out_of_range',
          'outcome': 'degraded',
        }
      ]);

      RetentionTuning.apply({'quiet_row_days': 3, 'low_battery_percent': 15}, report: report);
      expect(reported, hasLength(1), reason: 'the same payload on a later flag refresh');

      RetentionTuning.apply('{"quiet_row_days": "soon"}', report: report);
      expect(reported.map((fields) => fields['reason']), ['out_of_range', 'malformed']);
    });

    test('the same refused payload is not reported again after a cold start', () async {
      RetentionTuning.apply({'quiet_row_days': 3}, report: report);
      final saved = SharedPreferencesUtil().getString(RetentionTuning.cacheKey);
      await signIn('owner', saved: {RetentionTuning.cacheKey: saved});
      RetentionTuning.apply({'quiet_row_days': 3}, report: report);
      expect(reported, hasLength(1));
    });

    test('an oversized payload is refused whole and not saved', () {
      RetentionTuning.apply({'quiet_row_days': 9, 'padding': 'x' * RetentionTuning.maxPayloadChars}, report: report);
      expect(RetentionKnob.quietRowDays.value, 5);
      expect(reported.single['reason'], 'malformed');
      expect(SharedPreferencesUtil().getString(RetentionTuning.cacheKey), isEmpty);
    });

    test('the default sink is the shared fallback event', () {
      final emitted = <(String, Map<String, String>)>[];
      recordFallback(
        const RetentionTuningFallbackEvent(RetentionTuningFault.malformed),
        emit: (name, fields) => emitted.add((name, fields)),
      );
      expect(emitted.single.$1, 'fallback_triggered');
      expect(emitted.single.$2['reason'], 'malformed');
    });
  });

  group('reading the flag store', () {
    test('applies the payload the store answers for the registered key', () async {
      expect(RetentionTuning.flag, 'mobile-retention-tuning');
      await RetentionTuning.readNow(
        readPayload: () async => {'pendant_absence_days': 2},
        settledIdentity: () => 'owner',
        report: report,
      );
      expect(RetentionKnob.pendantAbsenceDays.value, 2);
    });

    test('an answer is ignored unless this account still owns the settled identity', () async {
      RetentionTuning.apply({'pendant_absence_days': 2}, report: report);
      // No settled identity: a null answer is "unknown", not "the rule is gone".
      await RetentionTuning.readNow(readPayload: () async => null, settledIdentity: () => null, report: report);
      expect(RetentionKnob.pendantAbsenceDays.value, 2);
      // Another identity settled: its payload is not this account's.
      await RetentionTuning.readNow(
        readPayload: () async => {'pendant_absence_days': 9},
        settledIdentity: () => 'someone-else',
        report: report,
      );
      expect(RetentionKnob.pendantAbsenceDays.value, 2);
      // The account changed while the read was in flight.
      await RetentionTuning.readNow(
        readPayload: () async {
          await SharedPreferencesUtil().saveString('uid', 'someone-else');
          return {'pendant_absence_days': 9};
        },
        settledIdentity: () => 'owner',
        report: report,
      );
      expect(RetentionKnob.pendantAbsenceDays.value, 3);
    });
  });

  group('call sites follow the payload', () {
    const payload = {
      'quiet_row_days': 8,
      'pendant_absence_days': 2,
      'first_recording_min_words': 9,
      'first_recording_fallback_words': 40,
      'first_recording_voice_seconds': 8,
      'setup_reminder_return_days': 14,
      'sync_stall_hours': 36,
      'sync_stall_alert_cooldown_hours': 12,
      'update_toast_after_days': 4,
    };

    test('with no payload every site keeps its shipped number', () {
      expect(quietPayerAfter, const Duration(days: 5));
      expect(TeachVoiceView.minWords, 15);
      expect(TeachVoiceView.voiceFallbackWords, 60);
      expect(PipelineActivationCapture.voiceTargetSeconds, 12);
      expect(HomeSetupReminder.returnAfter, const Duration(days: 30));
      expect(SyncHealthWatchdog.stallThreshold, const Duration(hours: 24));
      expect(SyncHealthWatchdog.alertCooldown, const Duration(hours: 24));
      expect(MyUpgrader.staleAfter, const Duration(days: 2));
    });

    test('with a payload every site reads its value', () {
      RetentionTuning.apply(payload, report: report);
      expect(quietPayerAfter, const Duration(days: 8));
      expect(TeachVoiceView.minWords, 9);
      expect(TeachVoiceView.voiceFallbackWords, 40);
      expect(PipelineActivationCapture.voiceTargetSeconds, 8);
      expect(HomeSetupReminder.returnAfter, const Duration(days: 14));
      expect(SyncHealthWatchdog.stallThreshold, const Duration(hours: 36));
      expect(SyncHealthWatchdog.alertCooldown, const Duration(hours: 12));
      expect(MyUpgrader.staleAfter, const Duration(days: 4));
      expect(reported, isEmpty);
    });

    test('the pendant-stop question waits the tuned number of days', () {
      var now = DateTime(2026, 11, 1, 9);
      final absence = PendantAbsence(now: () => now);
      final pendant = BtDevice(id: 'paired', name: 'Omi', type: DeviceType.omi, rssi: 0);
      int? days() => absence.eligibleDays('owner', paired: pendant, connected: false);

      absence.observeAbsence('owner');
      now = now.add(const Duration(days: 2));
      expect(days(), isNull, reason: 'shipped: 3 days');
      RetentionTuning.apply(payload, report: report);
      expect(days(), 2);
      RetentionTuning.apply(null, report: report);
      expect(days(), isNull);
    });

    test('a return to Home counts after the tuned number of days', () {
      final day = DateTime(2026, 12, 5, 12);
      final reminder = HomeSetupReminder('owner')..beginVisit(day);
      final later = day.add(const Duration(days: 15));
      RetentionTuning.apply(payload, report: report);
      reminder.beginVisit(later);
      expect(reminder.guideFor(later, null), 'return:${later.millisecondsSinceEpoch}');
    });

    test('the sync-stalled verdict uses the tuned hours', () async {
      final device = jsonEncode(BtDevice(id: 'omi-1', name: 'Omi', type: DeviceType.omi, rssi: -55).toJson());
      final now = DateTime(2026, 9, 23, 12);
      await signIn('owner', saved: {
        'btDevice': device,
        'lastSyncTimestamp': now.subtract(const Duration(hours: 30)).millisecondsSinceEpoch,
      });
      final watchdog = SyncHealthWatchdog.forTesting(now: () => now);
      expect(watchdog.evaluateSyncHealth(triggerNotification: false).isStalled, isTrue, reason: 'shipped: 24 h');
      RetentionTuning.apply(payload, report: report);
      expect(watchdog.evaluateSyncHealth(triggerNotification: false).isStalled, isFalse, reason: 'tuned: 36 h');
    });
  });
}
