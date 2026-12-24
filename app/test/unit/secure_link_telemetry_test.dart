import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/device_health_telemetry.dart';
import 'package:omi/utils/analytics/secure_link_telemetry.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() async {
    await DeviceHealthTelemetry.policySettled;
    await SecureLinkTelemetry.settled;
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  tearDown(() async {
    await DeviceHealthTelemetry.policySettled;
    await SecureLinkTelemetry.settled;
    AnalyticsManager.resetForTesting();
  });

  test('aggregates all closed outcomes and tracks max_seconds_to_admit across concurrent writes', () async {
    final day = DateTime(2026, 12, 23, 14, 30);
    await Future.wait([
      SecureLinkTelemetry.recordOutcome(
        'aa:bb:cc',
        SecureLinkOutcome.admitted,
        timeToAdmit: const Duration(milliseconds: 2400),
        at: day,
      ),
      SecureLinkTelemetry.recordOutcome(
        'AA:BB:CC',
        SecureLinkOutcome.admitted,
        timeToAdmit: const Duration(seconds: 9),
        at: day,
      ),
      SecureLinkTelemetry.recordOutcome(
        'aa:bb:cc',
        SecureLinkOutcome.admitted,
        timeToAdmit: const Duration(seconds: 4),
        at: day,
      ),
      SecureLinkTelemetry.recordOutcome(
        'aa:bb:cc',
        SecureLinkOutcome.staleKey,
        timeToAdmit: const Duration(seconds: 500),
        at: day,
      ),
      SecureLinkTelemetry.recordOutcome('aa:bb:cc', SecureLinkOutcome.refused, at: day),
      SecureLinkTelemetry.recordOutcome('aa:bb:cc', SecureLinkOutcome.cancelled, at: day),
      SecureLinkTelemetry.recordOutcome('aa:bb:cc', SecureLinkOutcome.timeout, at: day),
      SecureLinkTelemetry.recordOutcome('aa:bb:cc', SecureLinkOutcome.failed, at: day),
      SecureLinkTelemetry.recordOutcome('aa:bb:cc', SecureLinkOutcome.featuresUnreadable, at: day),
    ]);

    final prefs = await SharedPreferences.getInstance();
    final record = SecureLinkTelemetry.readDay(prefs, 'aa:bb:cc', day, AnalyticsManager.identityEpoch);
    expect(record, isNotNull);
    expect(record!.toDailyProperties(), {
      'secure_link_outcomes': {
        'admitted': 3,
        'stale_key': 1,
        'refused': 1,
        'cancelled': 1,
        'timeout': 1,
        'failed': 1,
        'features_unreadable': 1,
      },
      'max_seconds_to_admit': 9,
    });
  });

  test('omits max_seconds_to_admit when no admitted duration was recorded or duration is negative', () async {
    final day = DateTime(2026, 12, 23, 10);
    await SecureLinkTelemetry.recordOutcome(
      'dev-1',
      SecureLinkOutcome.refused,
      timeToAdmit: const Duration(seconds: 42),
      at: day,
    );
    await SecureLinkTelemetry.recordOutcome(
      'dev-1',
      SecureLinkOutcome.admitted,
      timeToAdmit: const Duration(seconds: -5),
      at: day,
    );
    await SecureLinkTelemetry.recordOutcome('dev-1', SecureLinkOutcome.admitted, at: day);

    final prefs = await SharedPreferences.getInstance();
    final props = SecureLinkTelemetry.readDay(prefs, 'dev-1', day, AnalyticsManager.identityEpoch)!.toDailyProperties();
    expect(props, {
      'secure_link_outcomes': {'admitted': 2, 'refused': 1},
    });
    expect(props.containsKey('max_seconds_to_admit'), isFalse);
  });

  test('clamps extreme admission durations to 86400 seconds and accepts sub-second 0s admission', () async {
    final dayOne = DateTime(2026, 12, 22, 10);
    final dayTwo = DateTime(2026, 12, 23, 10);
    await SecureLinkTelemetry.recordOutcome(
      'dev-clamp',
      SecureLinkOutcome.admitted,
      timeToAdmit: const Duration(milliseconds: 450),
      at: dayOne,
    );
    await SecureLinkTelemetry.recordOutcome(
      'dev-clamp',
      SecureLinkOutcome.admitted,
      timeToAdmit: const Duration(hours: 48),
      at: dayTwo,
    );

    final prefs = await SharedPreferences.getInstance();
    expect(
      SecureLinkTelemetry.readDay(prefs, 'dev-clamp', dayOne, AnalyticsManager.identityEpoch)!.toDailyProperties(),
      {
        'secure_link_outcomes': {'admitted': 1},
        'max_seconds_to_admit': 0,
      },
    );
    expect(
      SecureLinkTelemetry.readDay(prefs, 'dev-clamp', dayTwo, AnalyticsManager.identityEpoch)!.toDailyProperties(),
      {
        'secure_link_outcomes': {'admitted': 1},
        'max_seconds_to_admit': 86400,
      },
    );
  });

  test('isolates devices, ignores empty device id, and fences by identity epoch', () async {
    final day = DateTime(2026, 12, 23, 12);
    await SecureLinkTelemetry.recordOutcome('   ', SecureLinkOutcome.admitted, at: day);
    await SecureLinkTelemetry.recordOutcome(
      'dev-a',
      SecureLinkOutcome.admitted,
      timeToAdmit: const Duration(seconds: 3),
      at: day,
    );
    await SecureLinkTelemetry.recordOutcome('dev-b', SecureLinkOutcome.timeout, at: day);

    final prefs = await SharedPreferences.getInstance();
    final epoch = AnalyticsManager.identityEpoch;
    expect(prefs.getKeys().where((k) => k.startsWith(SecureLinkTelemetry.keyPrefix)).length, 2);
    expect(SecureLinkTelemetry.readDay(prefs, 'dev-a', day, epoch)!.toDailyProperties(), {
      'secure_link_outcomes': {'admitted': 1},
      'max_seconds_to_admit': 3,
    });
    expect(SecureLinkTelemetry.readDay(prefs, 'dev-b', day, epoch)!.toDailyProperties(), {
      'secure_link_outcomes': {'timeout': 1},
    });
    expect(SecureLinkTelemetry.readDay(prefs, 'dev-c', day, epoch), isNull);
    expect(SecureLinkTelemetry.readDay(prefs, 'dev-a', day, epoch + 1), isNull);
  });

  test('does not persist when device health recording is disabled (signed out)', () async {
    AnalyticsManager().bindIdentity('user-a');
    await DeviceHealthTelemetry.policySettled;
    AnalyticsManager().bindIdentity(null);
    await DeviceHealthTelemetry.policySettled;

    await SecureLinkTelemetry.recordOutcome('dev-optout', SecureLinkOutcome.refused, at: DateTime(2026, 12, 23));
    final prefs = await SharedPreferences.getInstance();
    expect(prefs.getString(SecureLinkTelemetry.storageKey('dev-optout')), isNull);
  });

  test('prunes days older than keptDays window and future keys after clock rollback', () async {
    for (var offset = 0; offset < 12; offset++) {
      await SecureLinkTelemetry.recordOutcome(
        'dev-prune',
        SecureLinkOutcome.admitted,
        at: DateTime(2026, 12, 10 + offset, 9),
      );
    }
    final prefs = await SharedPreferences.getInstance();
    final epoch = AnalyticsManager.identityEpoch;
    // Latest day is Dec 21; oldest cutoff is Dec 21 - 8 = Dec 13 (exclusive), so Dec 14..21 (8 days) survive.
    for (var dayNum = 10; dayNum <= 13; dayNum++) {
      expect(SecureLinkTelemetry.readDay(prefs, 'dev-prune', DateTime(2026, 12, dayNum), epoch), isNull);
    }
    for (var dayNum = 14; dayNum <= 21; dayNum++) {
      expect(SecureLinkTelemetry.readDay(prefs, 'dev-prune', DateTime(2026, 12, dayNum), epoch), isNotNull);
    }

    // A future clock jump followed by rollback drops the future entry and preserves today.
    await SecureLinkTelemetry.recordOutcome(
      'dev-clock',
      SecureLinkOutcome.admitted,
      at: DateTime(2030, 1, 1, 9),
    );
    await SecureLinkTelemetry.recordOutcome(
      'dev-clock',
      SecureLinkOutcome.timeout,
      at: DateTime(2026, 12, 23, 9),
    );
    expect(SecureLinkTelemetry.readDay(prefs, 'dev-clock', DateTime(2030, 1, 1), epoch), isNull);
    expect(SecureLinkTelemetry.readDay(prefs, 'dev-clock', DateTime(2026, 12, 23), epoch)!.toDailyProperties(), {
      'secure_link_outcomes': {'timeout': 1},
    });
  });

  test('buckets UTC timestamps into their local calendar day', () async {
    final utcStamp = DateTime.utc(2026, 12, 23, 1, 30);
    final expectedLocal = utcStamp.toLocal();
    await SecureLinkTelemetry.recordOutcome('dev-utc', SecureLinkOutcome.admitted, at: utcStamp);
    final prefs = await SharedPreferences.getInstance();
    expect(
      SecureLinkTelemetry.readDay(
        prefs,
        'dev-utc',
        DateTime(expectedLocal.year, expectedLocal.month, expectedLocal.day),
        AnalyticsManager.identityEpoch,
      )!
          .toDailyProperties(),
      {
        'secure_link_outcomes': {'admitted': 1}
      },
    );
  });

  test('ignores malformed stored JSON, unknown outcome keys, and non-positive counts', () async {
    final epoch = AnalyticsManager.identityEpoch;
    final day = DateTime(2026, 12, 23);
    SharedPreferences.setMockInitialValues({
      SecureLinkTelemetry.storageKey('corrupt'): '{not valid json',
      SecureLinkTelemetry.storageKey('empty-outcomes'): jsonEncode({
        'identity_epoch': epoch,
        'days': {
          '2026-12-23': {
            'outcomes': {'unknown_key': 5, 'admitted': 0, 'refused': -2, 'failed': '3'},
            'max_seconds_to_admit': 10,
          },
        },
      }),
      SecureLinkTelemetry.storageKey('mixed'): jsonEncode({
        'identity_epoch': epoch,
        'days': {
          '2026-12-23': {
            'outcomes': {'unknown_key': 9, 'stale_key': 2, 'timeout': -1},
            'max_seconds_to_admit': 15, // dropped because admitted count is 0
          },
        },
      }),
    });

    final prefs = await SharedPreferences.getInstance();
    expect(SecureLinkTelemetry.readDay(prefs, 'corrupt', day, epoch), isNull);
    expect(SecureLinkTelemetry.readDay(prefs, 'empty-outcomes', day, epoch), isNull);
    expect(SecureLinkTelemetry.readDay(prefs, 'mixed', day, epoch)!.toDailyProperties(), {
      'secure_link_outcomes': {'stale_key': 2},
    });
  });

  test('identity switch retires prior account rows while preserving post-switch writes', () async {
    final day = DateTime(2026, 12, 23, 12);
    AnalyticsManager().bindIdentity('owner-a');
    await DeviceHealthTelemetry.policySettled;
    await SecureLinkTelemetry.recordOutcome('dev-switch', SecureLinkOutcome.staleKey, at: day);

    AnalyticsManager().bindIdentity('owner-b');
    final postSwitchWrite = SecureLinkTelemetry.recordOutcome(
      'dev-switch',
      SecureLinkOutcome.admitted,
      timeToAdmit: const Duration(seconds: 6),
      at: day,
    );
    await DeviceHealthTelemetry.policySettled;
    await postSwitchWrite;

    final prefs = await SharedPreferences.getInstance();
    final record = SecureLinkTelemetry.readDay(prefs, 'dev-switch', day, AnalyticsManager.identityEpoch);
    expect(record, isNotNull);
    expect(record!.toDailyProperties(), {
      'secure_link_outcomes': {'admitted': 1},
      'max_seconds_to_admit': 6,
    });
  });

  test('daily emitter carries link-readiness counters only for matching device, day, and identity epoch', () async {
    final epoch = AnalyticsManager.identityEpoch;
    final dayOne = DateTime(2026, 11, 15);
    final dayTwo = DateTime(2026, 11, 16);
    SharedPreferences.setMockInitialValues({
      'device_health_day_link-device': '2026-11-13',
      SecureLinkTelemetry.storageKey('link-device'): jsonEncode({
        'identity_epoch': epoch,
        'days': {
          '2026-11-15': {
            'outcomes': {'admitted': 2, 'stale_key': 1},
            'max_seconds_to_admit': 7,
          },
        },
      }),
      // Another device's outcomes never leak onto link-device's daily row.
      SecureLinkTelemetry.storageKey('other-device'): jsonEncode({
        'identity_epoch': epoch,
        'days': {
          '2026-11-16': {
            'outcomes': {'refused': 4},
          },
        },
      }),
    });
    final emitted = <Map<String, dynamic>>[];
    await DeviceHealthTelemetry.maybeEmit(
      BtDevice.empty().copyWith(id: 'link-device'),
      now: DateTime(2026, 11, 17),
      emissionContext: {},
      loadDiagnostics: (_) async => jsonEncode({
        'identity_epoch': epoch,
        'battery_history_v2': [
          for (final day in [DateTime(2026, 11, 14), dayOne, dayTwo])
            {'identity_epoch': epoch, 'ts': day.millisecondsSinceEpoch, 'level': 80},
        ],
      }),
      emit: (_, props) => emitted.add(props),
    );
    expect(emitted.map((e) => e['day']), ['2026-11-14', '2026-11-15', '2026-11-16']);
    expect(emitted[0].containsKey('secure_link_outcomes'), isFalse);
    expect(emitted[0].containsKey('max_seconds_to_admit'), isFalse);
    expect(emitted[1]['secure_link_outcomes'], {'admitted': 2, 'stale_key': 1});
    expect(emitted[1]['max_seconds_to_admit'], 7);
    expect(emitted[2].containsKey('secure_link_outcomes'), isFalse);
    expect(emitted[2].containsKey('max_seconds_to_admit'), isFalse);
  });

  test('daily emitter emits a day with only link-readiness outcomes and preserves no_link_evidence', () async {
    AnalyticsManager().bindIdentity('owner-zero-connected');
    await DeviceHealthTelemetry.policySettled;
    final epoch = AnalyticsManager.identityEpoch;
    final dayOne = DateTime(2026, 11, 15);
    SharedPreferences.setMockInitialValues({
      'device_health_day_zero-connected-device': '2026-11-14',
      DeviceHealthTelemetry.recordingSinceKey('zero-connected-device'): jsonEncode({
        'identity_epoch': epoch,
        'at': DateTime(2026, 11, 14).millisecondsSinceEpoch,
      }),
      SecureLinkTelemetry.storageKey('zero-connected-device'): jsonEncode({
        'identity_epoch': epoch,
        'days': {
          '2026-11-15': {
            'outcomes': {'refused': 3, 'stale_key': 2},
          },
        },
      }),
    });
    final emitted = <Map<String, dynamic>>[];
    await DeviceHealthTelemetry.maybeEmit(
      BtDevice.empty().copyWith(id: 'zero-connected-device', type: DeviceType.omi),
      now: DateTime(2026, 11, 16, 8),
      emissionContext: {'app_build': '1.0.620+1050'},
      loadDiagnostics: (_) async => jsonEncode({'identity_epoch': epoch}),
      emit: (_, props) => emitted.add(props),
    );
    expect(emitted.length, 1);
    expect(emitted.single['day'], '2026-11-15');
    expect(emitted.single['connected_seconds'], 0);
    expect(emitted.single['no_link_evidence'], isTrue);
    expect(emitted.single['secure_link_outcomes'], {'stale_key': 2, 'refused': 3});
    expect(emitted.single.containsKey('max_seconds_to_admit'), isFalse);

    // Without recordingSince (e.g. non-native diagnostics), an outcomes-only day still emits without no_link_evidence.
    SharedPreferences.setMockInitialValues({
      'device_health_day_outcomes-only-device': '2026-11-14',
      SecureLinkTelemetry.storageKey('outcomes-only-device'): jsonEncode({
        'identity_epoch': epoch,
        'days': {
          '2026-11-15': {
            'outcomes': {'timeout': 1},
          },
        },
      }),
    });
    emitted.clear();
    await DeviceHealthTelemetry.maybeEmit(
      BtDevice.empty().copyWith(id: 'outcomes-only-device', type: DeviceType.omi),
      now: DateTime(2026, 11, 16, 8),
      emissionContext: {'app_build': '1.0.620+1050'},
      loadDiagnostics: (_) async => jsonEncode({}),
      emit: (_, props) => emitted.add(props),
    );
    expect(emitted.length, 1);
    expect(emitted.single['day'], '2026-11-15');
    expect(emitted.single.containsKey('no_link_evidence'), isFalse);
    expect(emitted.single['secure_link_outcomes'], {'timeout': 1});

    // Foreign identity epoch is ignored and never fabricates an observation.
    SharedPreferences.setMockInitialValues({
      'device_health_day_foreign-device': '2026-11-14',
      SecureLinkTelemetry.storageKey('foreign-device'): jsonEncode({
        'identity_epoch': epoch - 1,
        'days': {
          SecureLinkTelemetry.dayKey(dayOne): {
            'outcomes': {'refused': 5},
          },
        },
      }),
    });
    emitted.clear();
    await DeviceHealthTelemetry.maybeEmit(
      BtDevice.empty().copyWith(id: 'foreign-device'),
      now: DateTime(2026, 11, 16, 8),
      emissionContext: {},
      loadDiagnostics: (_) async => jsonEncode({'identity_epoch': epoch}),
      emit: (_, props) => emitted.add(props),
    );
    expect(emitted, isEmpty);
  });
}
