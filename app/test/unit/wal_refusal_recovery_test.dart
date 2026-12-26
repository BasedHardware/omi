import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/sync_upload_refusal.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal_backlog_telemetry.dart';
import 'package:omi/utils/analytics/analytics_manager.dart' show AnalyticsManager;
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  final start = DateTime.utc(2026, 12, 27, 12);
  late DateTime now;
  late RecordingWaitDeferrals waits;

  RecordingWaitDeferrals open() => RecordingWaitDeferrals(() => now, persist: true);

  setUp(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'owner';
    now = start;
    waits = open();
  });

  Map<String, Object> zero(Map<String, Object> fields) => {
        'recovered_count': 0,
        'recording_wait_count': 0,
        'wait_under_10m_count': 0,
        'wait_10_60m_count': 0,
        'wait_1_6h_count': 0,
        'wait_6_24h_count': 0,
        'wait_1_3d_count': 0,
        'wait_over_3d_count': 0,
        'still_waiting_count': 0,
        ...fields,
      };

  test('counts each file once, by the time since its first refusal, and starts again at zero', () async {
    const limits = [
      Duration(minutes: 10),
      Duration(hours: 1),
      Duration(hours: 6),
      Duration(days: 1),
      Duration(days: 3),
    ];
    for (final (i, limit) in limits.indexed) {
      for (final (j, waited) in [limit - const Duration(milliseconds: 1), limit].indexed) {
        now = start;
        await waits.defer({'wal:$i-$j', 'group:$i-$j'}, 30);
        now = start.add(waited ~/ 2);
        await waits.defer({'wal:$i-$j'}, 30);
        now = start.add(waited);
        await waits.clear({'wal:$i-$j', 'group:$i-$j'});
        await waits.clear({'wal:$i-$j'});
      }
    }
    expect(
      waits.takeRefusalRecovery()!.properties,
      zero({
        'recovered_count': 10,
        'wait_under_10m_count': 1,
        'wait_10_60m_count': 2,
        'wait_1_6h_count': 2,
        'wait_6_24h_count': 2,
        'wait_1_3d_count': 2,
        'wait_over_3d_count': 1,
        'longest_wait_minutes': 3 * 24 * 60,
      }),
    );
    expect(waits.takeRefusalRecovery(), isNull);
  });

  test('a file that a 409 held, that was never refused, or that the server left on the phone is not counted', () async {
    await waits.defer({'wal:held'}, null, park: true, allowDailyRetry: true);
    now = now.add(const Duration(days: 1));
    await waits.defer({'wal:held'}, 30);
    await waits.defer({'wal:refused-then-held'}, 30);
    await waits.defer({'wal:refused-then-held'}, null, park: true, allowDailyRetry: true);
    await waits.defer({'wal:refused-then-parked'}, 30);
    await waits.parkRefusal('owner', {'wal:refused-then-parked'});
    await waits.defer({'wal:kept'}, 30);
    await waits.clear({'wal:kept'}, accepted: false);
    await waits.clear({'wal:held', 'wal:refused-then-held', 'wal:refused-then-parked', 'wal:never', 'group:never'});
    expect(waits.takeRefusalRecovery(), isNull);
  });

  test('only a file that every refusal held for its own recording counts as a recording wait', () async {
    await waits.defer({'wal:own', 'group:own'}, 30, recordingOnly: true);
    await waits.defer({'wal:own', 'group:own'}, 30, recordingOnly: true);
    await waits.defer({'wal:both', 'group:both'}, 30, recordingOnly: true);
    await waits.defer({'wal:both'}, 30);
    await waits.clear({'wal:own', 'wal:both', 'group:own', 'group:both'});
    final fields = waits.takeRefusalRecovery()!.properties;
    expect(fields['recovered_count'], 2);
    expect(fields['recording_wait_count'], 1);
  });

  test('a file on the daily retry still tells a general refusal from one for its own recording', () async {
    await waits.defer({'wal:own', 'wal:both'}, 30, recordingOnly: true);
    for (final own in [true, false]) {
      now = now.add(const Duration(days: 4));
      await waits.defer({'wal:own'}, 30, recordingOnly: true);
      await waits.defer({'wal:both'}, 30, recordingOnly: own);
    }
    await waits.clear({'wal:own', 'wal:both'});
    final fields = waits.takeRefusalRecovery()!.properties;
    expect(fields['wait_over_3d_count'], 2);
    expect(fields['recording_wait_count'], 1);
  });

  test('a waiting file is a snapshot of every day until two days after its last try was due', () async {
    await waits.defer({'wal:gone'}, 3600);
    now = now.add(const Duration(hours: 5));
    await waits.defer({'wal:waits'}, 3600);
    expect(
      waits.takeRefusalRecovery()!.properties,
      zero({'still_waiting_count': 2, 'oldest_waiting_hours': 5}),
    );
    now = now.add(const Duration(days: 2));
    expect(
      waits.takeRefusalRecovery()!.properties,
      zero({'still_waiting_count': 1, 'oldest_waiting_hours': 48}),
    );
    now = now.add(const Duration(hours: 2));
    expect(waits.takeRefusalRecovery(), isNull);
    await waits.clear({'wal:gone'});
    expect(waits.takeRefusalRecovery()!.properties, containsPair('wait_1_3d_count', 1));
  });

  test('the counts survive a restart and leave the waits that older builds read as they were', () async {
    await waits.defer({'wal:a', 'wal:b', 'group:g'}, 30);
    now = now.add(const Duration(hours: 2));
    await open().clear({'wal:a'});
    final prefs = await SharedPreferences.getInstance();
    final key = prefs.getKeys().singleWhere((k) => k.contains('Waits'));
    final row = jsonDecode(prefs.getString(key)!) as Map<String, dynamic>;
    expect((row['waits'] as Map).values, everyElement(isA<List>().having((t) => t.length, 'length', 3)));
    expect(jsonEncode(row), isNot(contains('wal:')));
    expect(
      open().takeRefusalRecovery()!.properties,
      zero({
        'recovered_count': 1,
        'wait_1_6h_count': 1,
        'longest_wait_minutes': 120,
        'still_waiting_count': 1,
        'oldest_waiting_hours': 2,
      }),
    );
    await pumpEventQueue();
    expect(open().takeRefusalRecovery()!.properties, zero({'still_waiting_count': 1, 'oldest_waiting_hours': 2}));
  });

  test('a row of an older build, or a broken one, counts nothing and keeps its waits', () async {
    await waits.defer({'wal:a'}, 3600);
    final prefs = await SharedPreferences.getInstance();
    final key = prefs.getKeys().singleWhere((k) => k.contains('Waits'));
    final row = jsonDecode(prefs.getString(key)!) as Map<String, dynamic>;
    for (final broken in [
      {...row}..remove('refused503'),
      {
        ...row,
        'refused503': 'x',
        'recovered503': [1, 2]
      },
      {
        ...row,
        'refused503': {'unknown': 1},
        'recovered503': [0, 0, -1, 0, 0, 0, 0, 0],
      },
    ]) {
      await prefs.setString(key, jsonEncode(broken));
      final next = open();
      expect(next.isWaiting('wal:a'), isTrue);
      expect(next.takeRefusalRecovery(), isNull);
      await next.defer({'wal:b'}, 3600);
      expect(prefs.getString(key), isNot(contains('unknown')));
    }
  });

  test('another account on the phone starts at zero, and the first one finds its own counts again', () async {
    await waits.defer({'wal:a', 'wal:b'}, 30);
    now = now.add(const Duration(minutes: 30));
    await waits.clear({'wal:a'});
    SharedPreferencesUtil().uid = 'other';
    expect(waits.takeRefusalRecovery(), isNull);
    SharedPreferencesUtil().uid = 'owner';
    expect(
      waits.takeRefusalRecovery()!.properties,
      zero({
        'recovered_count': 1,
        'wait_10_60m_count': 1,
        'longest_wait_minutes': 30,
        'still_waiting_count': 1,
        'oldest_waiting_hours': 0,
      }),
    );
  });

  test('sign-out drops the counts, also next to a park that it keeps', () async {
    await waits.defer({'wal:a', 'wal:b'}, 30);
    await waits.clear({'wal:a'});
    await waits.parkRefusal('owner', {'wal:parked'});
    await clearPreferencesForSignOut();
    SharedPreferencesUtil().uid = 'owner';
    final next = open();
    expect(next.isParked('wal:parked'), isTrue);
    expect(next.takeRefusalRecovery(), isNull);
  });

  group('the gate', () {
    final file = File('/tmp/audio_a.bin');
    late Object answer;
    late SyncUploadGate gate;

    setUp(() {
      SyncRateLimiter.instance
        ..clockForTesting = (() => now)
        ..clear();
      gate = SyncUploadGate(
        limiter: SyncRateLimiter.instance,
        clock: () => now,
        recordingWaits: waits,
        fairUseStatusLoader: () async => null,
        uploader: (files,
            {onUploadProgress,
            conversationId,
            captureEvidence,
            recordingSessionId,
            audioStartSeconds,
            audioEndSeconds,
            claimLiveCapture = false,
            geolocation}) async {
          if (answer case final UploadFilesResult result) return result;
          throw answer;
        },
      );
    });
    tearDown(() => SyncRateLimiter.instance
      ..clockForTesting = null
      ..clear());

    Future<void> send(Object next, {Duration after = Duration.zero}) async {
      now = now.add(after);
      answer = next;
      try {
        await gate.upload([file], recordingGroup: 'g');
      } on SyncUploadHttpException {
        // The refusal is the point.
      } on SyncRateLimitedException {
        // The refusal is the point.
      }
    }

    for (final (name, refusal, own) in [
      ('a general 503', const SyncUploadHttpException(503, 'busy', retryAfterSeconds: 30), 0),
      (
        'a paced 503',
        SyncRateLimitedException(kind: SyncRateLimitKind.backendCapacity, statusCode: 503, retryAfterSeconds: 30),
        0
      ),
      (
        'a recording wait',
        const SyncUploadHttpException(503, 'wait', reasonCode: recordCapturePending, retryAfterSeconds: 30),
        1
      ),
    ]) {
      test('$name is counted when a later upload is accepted', () async {
        await send(refusal);
        await send(refusal, after: const Duration(minutes: 5));
        await send(UploadFilesResult.queued('job'), after: const Duration(minutes: 25));
        final fields = gate.takeRefusalRecovery()!.properties;
        expect(fields['recovered_count'], 1);
        expect(fields['recording_wait_count'], own);
        expect(fields['wait_10_60m_count'], 1);
        expect(fields['longest_wait_minutes'], 30);
        expect(fields['still_waiting_count'], 0);
      });
    }

    test('an answer that keeps the audio on the phone is no arrival, and other failures are no refusal', () async {
      await send(const SyncUploadHttpException(503, 'busy', retryAfterSeconds: 30));
      await send(UploadFilesResult.kept(), after: const Duration(minutes: 5));
      expect(waits.isWaiting('wal:audio_a.bin'), isFalse);
      await send(const SyncUploadHttpException(500, 'broken'), after: const Duration(minutes: 5));
      await send(UploadFilesResult.queued('job'), after: const Duration(minutes: 5));
      expect(gate.takeRefusalRecovery(), isNull);
    });
  });

  group('the daily event', () {
    final events = <RegisteredEvent>[];
    late WalBacklogTelemetry telemetry;
    setUp(() {
      events.clear();
      telemetry = WalBacklogTelemetry(emit: events.add);
    });
    tearDown(AnalyticsManager.resetForTesting);

    Future<void> recover(String key) async {
      await waits.defer({key}, 30);
      await waits.clear({key});
    }

    test('goes once a UTC day with the sums since the last one', () async {
      await recover('wal:a');
      await waits.defer({'wal:waits'}, 30);
      await Future.wait([for (var i = 0; i < 3; i++) telemetry.refusalRecovery(waits.takeRefusalRecovery, now)]);
      expect(events.single.wireName, 'WAL Refusal Recovery Daily');
      expect(events.single.properties['recovered_count'], 1);
      await recover('wal:b');
      await telemetry.refusalRecovery(waits.takeRefusalRecovery, now.add(const Duration(hours: 11)));
      await telemetry.refusalRecovery(waits.takeRefusalRecovery, now.subtract(const Duration(days: 1)));
      await recover('wal:c');
      expect(events, hasLength(1));
      await telemetry.refusalRecovery(waits.takeRefusalRecovery, now.add(const Duration(hours: 12)));
      expect(events.last.properties['recovered_count'], 2);
      await waits.clear({'wal:waits'}, accepted: false);
      await telemetry.refusalRecovery(waits.takeRefusalRecovery, now.add(const Duration(days: 2)));
      expect(events, hasLength(2));
    });

    test('what was counted without consent is never sent', () async {
      final prefs = await SharedPreferences.getInstance();
      await recover('wal:a');
      await prefs.setBool('product_analytics_enabled', false);
      await telemetry.refusalRecovery(waits.takeRefusalRecovery, now);
      await recover('wal:b');
      await prefs.setBool('product_analytics_enabled', true);
      await telemetry.refusalRecovery(waits.takeRefusalRecovery, now);
      expect(events, isEmpty);
    });

    test('a sign-out during the check, or an emitter that throws, sends nothing twice', () async {
      await recover('wal:a');
      final pending = telemetry.refusalRecovery(waits.takeRefusalRecovery, now);
      telemetry.clearUserData();
      await pending;
      expect(events, isEmpty);
      final failing = WalBacklogTelemetry(emit: (event) {
        events.add(event);
        throw StateError('analytics unavailable');
      });
      final next = now.add(const Duration(days: 1));
      await failing.refusalRecovery(waits.takeRefusalRecovery, next);
      await failing.refusalRecovery(waits.takeRefusalRecovery, next);
      expect(events, hasLength(1));
    });
  });
}
