import 'dart:convert';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/device_health_telemetry.dart';

/// Rows of `Mobile Device Health Daily` must not vanish silently: a missing row
/// means lost, a day without a pendant link is a 0 h row, and every deferral or
/// loss is reported through the shared fallback helper.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  late List<Map<String, String>> fallbacks;
  late List<Map<Object?, Object?>> policyCalls;

  void mockPolicyChannel({bool fail = false}) {
    messenger.setMockMethodCallHandler(DeviceHealthTelemetry.policyChannel, (call) async {
      policyCalls.add(Map<Object?, Object?>.from(call.arguments as Map));
      if (fail) throw PlatformException(code: 'policy_write_failed');
      return null;
    });
  }

  Future<int> bindAccount() async {
    AnalyticsManager().bindIdentity('wearer');
    await DeviceHealthTelemetry.policySettled;
    policyCalls.clear();
    fallbacks.clear();
    return AnalyticsManager.identityEpoch;
  }

  int ms(DateTime at) => at.millisecondsSinceEpoch;

  Future<List<Map<String, dynamic>>> emitDays(
    BtDevice device, {
    required DateTime now,
    required Map<String, dynamic> diagnostics,
    void Function(String, Map<String, dynamic>)? emit,
  }) async {
    final rows = <Map<String, dynamic>>[];
    await DeviceHealthTelemetry.maybeEmit(
      device,
      now: now,
      emissionContext: {},
      dropoffDisabled: () async => false,
      loadDiagnostics: (_) async => jsonEncode(diagnostics),
      emit: emit ?? (_, props) => rows.add(props),
    );
    return rows;
  }

  final omi = BtDevice.empty().copyWith(id: 'pendant', type: DeviceType.omi);

  setUp(() async {
    await DeviceHealthTelemetry.policySettled;
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    fallbacks = [];
    policyCalls = [];
    DeviceHealthTelemetry.fallbackSink = (event) => fallbacks.add(event.toFields());
    DeviceHealthTelemetry.resetFallbackReportsForTesting();
    mockPolicyChannel();
  });

  tearDown(() async {
    await DeviceHealthTelemetry.policySettled;
    messenger.setMockMethodCallHandler(DeviceHealthTelemetry.policyChannel, null);
    DeviceHealthTelemetry.fallbackSink = recordFallback;
    DeviceHealthTelemetry.nativeStoreExpectedOverride = null;
    AnalyticsManager.resetForTesting();
  });

  Map<String, String> fallback(String reason, String outcome) => {
        'component': 'device_health',
        'area': 'device_health',
        'from': 'none',
        'to': 'none',
        'reason': reason,
        'outcome': outcome,
      };

  test('identity mismatch re-sends the policy and reports the day at the next opportunity', () async {
    final epoch = await bindAccount();
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString('device_health_day_pendant', '2026-11-18');
    final now = DateTime(2026, 11, 21, 12);
    final foreign = await emitDays(omi, now: now, diagnostics: {
      'identity_epoch': epoch + 7,
      'battery_history_v2': [
        {'identity_epoch': epoch + 7, 'ts': ms(DateTime(2026, 11, 20, 9)), 'level': 80},
      ],
    });
    expect(foreign, isEmpty, reason: 'another epoch never reports for this account');
    expect(policyCalls, [
      {'enabled': true, 'epoch': epoch, 'retire': false}
    ]);
    expect(fallbacks, [fallback('identity_mismatch', 'degraded')]);
    expect(prefs.getString('device_health_day_pendant'), '2026-11-18', reason: 'nothing was consumed');

    // Native now records this epoch: the next opportunity sends the day.
    final healed = await emitDays(omi, now: now.add(const Duration(minutes: 5)), diagnostics: {
      'identity_epoch': epoch,
      'battery_history_v2': [
        {'identity_epoch': epoch, 'ts': ms(DateTime(2026, 11, 20, 15)), 'level': 70},
      ],
    });
    expect(healed.map((row) => row['day']), ['2026-11-20']);
    expect(healed.single.containsKey('no_link_evidence'), isFalse);
  });

  test('an unbound identity never re-sends its provisional epoch to native', () async {
    final epoch = AnalyticsManager.identityEpoch;
    final rows = await emitDays(omi, now: DateTime(2026, 11, 21, 12), diagnostics: {
      'identity_epoch': epoch + 3,
      'battery_history_v2': [
        {'identity_epoch': epoch + 3, 'ts': ms(DateTime(2026, 11, 20, 9)), 'level': 80},
      ],
    });
    expect(rows, isEmpty);
    expect(policyCalls, isEmpty);
    expect(fallbacks, isEmpty);
  });

  test('a missing start handshake is re-sent and no day is called unworn', () async {
    final epoch = await bindAccount();
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString('device_health_day_pendant', '2026-11-16');
    await DeviceHealthTelemetry.recordOutage('pendant', at: DateTime(2026, 11, 19, 10));
    final rows = await emitDays(omi, now: DateTime(2026, 11, 21, 12), diagnostics: {});
    expect(policyCalls, [
      {'enabled': true, 'epoch': epoch, 'retire': false}
    ]);
    // Dart's own outage evidence still reports; native-less days stay missing.
    expect(rows.map((row) => row['day']), ['2026-11-19', '2026-11-20']);
    expect(rows.where((row) => row.containsKey('no_link_evidence')), isEmpty);
    expect(fallbacks, [fallback('policy_missing', 'degraded'), fallback('day_unobserved', 'exhausted')]);
    expect(prefs.getKeys().where((key) => key.startsWith('device_health_native_since_')), isEmpty);
  });

  test('a handshake this engine cannot deliver is reported as exhausted', () async {
    await bindAccount();
    messenger.setMockMethodCallHandler(DeviceHealthTelemetry.policyChannel, null);
    DeviceHealthTelemetry.nativeStoreExpectedOverride = true;
    final rows = await emitDays(omi, now: DateTime(2026, 11, 21, 12), diagnostics: {});
    expect(rows, isEmpty);
    expect(fallbacks, [
      fallback('policy_unavailable', 'degraded'),
      fallback('policy_missing', 'exhausted'),
      fallback('day_unobserved', 'exhausted'),
    ]);
  });

  test('a failed policy call is reported and never blocks later emission', () async {
    final epoch = await bindAccount();
    mockPolicyChannel(fail: true);
    await DeviceHealthTelemetry.syncPolicy(enabled: true, retire: false);
    await DeviceHealthTelemetry.policySettled;
    expect(fallbacks, [fallback('policy_failed', 'degraded')]);
    final rows = await emitDays(omi, now: DateTime(2026, 11, 21, 12), diagnostics: {
      'identity_epoch': epoch,
      'battery_history_v2': [
        {'identity_epoch': epoch, 'ts': ms(DateTime(2026, 11, 20, 9)), 'level': 80},
      ],
    });
    expect(rows.map((row) => row['day']), ['2026-11-20']);
  });

  test('days after native began recording with no link evidence are sent as 0 h rows', () async {
    final epoch = await bindAccount();
    final prefs = await SharedPreferences.getInstance();
    // First sighting of native recording for this identity: nothing before it is unworn.
    final first = await emitDays(omi, now: DateTime(2026, 11, 18, 12), diagnostics: {'identity_epoch': epoch});
    expect(first, isEmpty);
    expect(fallbacks, [fallback('day_unobserved', 'exhausted')]);
    expect(jsonDecode(prefs.getString(DeviceHealthTelemetry.recordingSinceKey('pendant'))!),
        {'identity_epoch': epoch, 'at': ms(DateTime(2026, 11, 18, 12))});

    await prefs.setString('device_health_day_pendant', '2026-11-16');
    final now = DateTime(2026, 11, 21, 12);
    final rows = await emitDays(omi, now: now, diagnostics: {
      'identity_epoch': epoch,
      'observed_at': ms(now),
      'battery_history_v2': [
        {'identity_epoch': epoch, 'ts': ms(DateTime(2026, 11, 18, 15)), 'level': 80},
      ],
    });
    // Nov 17 and the morning of Nov 18 predate native recording: no row (lost).
    expect(rows.map((row) => row['day']), ['2026-11-18', '2026-11-19', '2026-11-20']);
    expect(rows[0].containsKey('no_link_evidence'), isFalse, reason: 'existing rows are unchanged');
    for (final zero in rows.skip(1)) {
      expect(zero['no_link_evidence'], isTrue);
      expect(zero['connected_hours'], 0);
      expect(zero['connected_time_fraction'], 0);
      expect(zero['connected_seconds'], 0);
      expect(zero['schema_version'], 3);
    }
    expect(
        rows[1].keys,
        containsAll([
          'day',
          'disconnects_by_reason',
          'lost_audio_seconds',
          'unresolved_outage_open',
          'firmware',
          'hardware_revision',
          'app_version',
          'emission_app_build',
          'device_model',
        ]),
        reason: 'a 0 h row is the same envelope plus the flag');
    expect(prefs.getString('device_health_day_pendant'), '2026-11-20');
  });

  test('0 h rows stay inside retained native history and only for an Omi', () async {
    final epoch = await bindAccount();
    final prefs = await SharedPreferences.getInstance();
    await emitDays(omi, now: DateTime(2026, 11, 1, 12), diagnostics: {'identity_epoch': epoch});
    await prefs.setString('device_health_day_pendant', '2026-11-01');
    final now = DateTime(2026, 11, 21, 12);
    final rows = await emitDays(omi, now: now, diagnostics: {'identity_epoch': epoch, 'observed_at': ms(now)});
    // Nov 14 begins before the seven-day native horizon, so its history is incomplete.
    expect(rows.map((row) => row['day']),
        ['2026-11-15', '2026-11-16', '2026-11-17', '2026-11-18', '2026-11-19', '2026-11-20']);
    expect(rows.every((row) => row['no_link_evidence'] == true), isTrue);

    final plaud = BtDevice.empty().copyWith(id: 'plaud', type: DeviceType.plaud);
    await emitDays(plaud, now: DateTime(2026, 11, 1, 12), diagnostics: {'identity_epoch': epoch});
    await prefs.setString('device_health_day_plaud', '2026-11-18');
    expect(await emitDays(plaud, now: now, diagnostics: {'identity_epoch': epoch, 'observed_at': ms(now)}), isEmpty);
  });

  test('an open link from an earlier day is never a 0 h day', () async {
    final epoch = await bindAccount();
    final prefs = await SharedPreferences.getInstance();
    await emitDays(omi, now: DateTime(2026, 11, 10, 12), diagnostics: {'identity_epoch': epoch});
    await prefs.setString('device_health_day_pendant', '2026-11-18');
    fallbacks.clear();
    final now = DateTime(2026, 11, 21, 12);
    final rows = await emitDays(omi, now: now, diagnostics: {
      'identity_epoch': epoch,
      'observed_at': ms(now),
      'connected_at': ms(DateTime(2026, 11, 18, 22)),
    });
    expect(rows, isEmpty);
    expect(fallbacks, [fallback('day_unobserved', 'exhausted')]);
  });

  test('one row per day, including 0 h rows, across concurrent and repeated runs', () async {
    final epoch = await bindAccount();
    final prefs = await SharedPreferences.getInstance();
    await emitDays(omi, now: DateTime(2026, 11, 10, 12), diagnostics: {'identity_epoch': epoch});
    await prefs.setString('device_health_day_pendant', '2026-11-17');
    final now = DateTime(2026, 11, 21, 12);
    final diagnostics = {
      'identity_epoch': epoch,
      'observed_at': ms(now),
      'battery_history_v2': [
        {'identity_epoch': epoch, 'ts': ms(DateTime(2026, 11, 19, 9)), 'level': 80},
      ],
    };
    final rows = <Map<String, dynamic>>[];
    void collect(String _, Map<String, dynamic> props) => rows.add(props);
    await Future.wait([
      emitDays(omi, now: now, diagnostics: diagnostics, emit: collect),
      emitDays(omi, now: now, diagnostics: diagnostics, emit: collect),
    ]);
    await emitDays(omi, now: now.add(const Duration(hours: 1)), diagnostics: diagnostics, emit: collect);
    expect(rows.map((row) => row['day']), ['2026-11-18', '2026-11-19', '2026-11-20']);
    expect(rows.map((row) => row['no_link_evidence']), [true, null, true]);
  });

  test('a failed run is reported, keeps its days and the next run sends them once', () async {
    final epoch = await bindAccount();
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString('device_health_day_pendant', '2026-11-19');
    final now = DateTime(2026, 11, 21, 12);
    final diagnostics = {
      'identity_epoch': epoch,
      'battery_history_v2': [
        {'identity_epoch': epoch, 'ts': ms(DateTime(2026, 11, 20, 9)), 'level': 80},
      ],
    };
    await emitDays(omi, now: now, diagnostics: diagnostics, emit: (_, __) => throw StateError('sink down'));
    expect(fallbacks, [fallback('emit_failed', 'degraded')]);
    expect(prefs.getString('device_health_day_pendant'), '2026-11-19');

    await DeviceHealthTelemetry.maybeEmit(omi,
        now: now, emissionContext: {}, loadDiagnostics: (_) async => 'not json', emit: (_, __) {});
    expect(fallbacks.last, fallback('diagnostics_unreadable', 'degraded'));

    final rows = await emitDays(omi, now: now, diagnostics: diagnostics);
    final again = await emitDays(omi, now: now, diagnostics: diagnostics);
    expect(rows.map((row) => row['day']), ['2026-11-20']);
    expect(again, isEmpty);
  });

  test('each reason is reported once per local day', () async {
    await bindAccount();
    for (final hour in [12, 13, 14]) {
      await DeviceHealthTelemetry.maybeEmit(omi,
          now: DateTime(2026, 11, 21, hour), emissionContext: {}, loadDiagnostics: (_) async => 'x', emit: (_, __) {});
    }
    expect(fallbacks, [fallback('diagnostics_unreadable', 'degraded')]);
    await DeviceHealthTelemetry.maybeEmit(omi,
        now: DateTime(2026, 11, 22, 9), emissionContext: {}, loadDiagnostics: (_) async => 'x', emit: (_, __) {});
    expect(fallbacks, hasLength(2));
  });

  test('device-health fallback uses the shared closed fields on the existing event', () {
    final emitted = <(String, Map<String, String>)>[];
    recordFallback(
      const DeviceHealthFallbackEvent(
          reason: DeviceHealthFallbackReason.identityMismatch, outcome: ApiFallbackOutcome.degraded),
      emit: (name, fields) => emitted.add((name, fields)),
    );
    expect(emitted.single.$1, 'fallback_triggered');
    expect(emitted.single.$2, fallback('identity_mismatch', 'degraded'));
    expect(DeviceHealthFallbackReason.values.map((reason) => reason.wireName).toSet(), hasLength(7));
  });
}
