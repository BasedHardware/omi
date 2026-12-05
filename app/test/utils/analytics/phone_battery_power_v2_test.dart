import 'dart:async';
import 'dart:convert';

import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/utils/analytics/phone_battery_sample_telemetry.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// SCA-7048: additive app-attributed interval deltas and MetricKit Daily Power.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late SharedPreferences prefs;
  late ValueNotifier<bool> consent;
  late ValueNotifier<int> identityChanges;
  late DateTime now;
  late int elapsedMs;
  late List<({String name, Map<String, dynamic> properties})> events;
  late Map<String, Object?> counters;
  late PhoneBatterySampleTelemetry sampler;
  String? identity;
  bool? v2Enabled;
  var charging = false;
  var metricKitTakes = 0;
  Future<List<Object?>?> Function()? metricKit;

  PhoneBatterySampleTelemetry build() => PhoneBatterySampleTelemetry(
        preferences: () async => prefs,
        readBuild: () async => '100',
        identity: () => identity,
        identityChanges: identityChanges,
        trackingConsent: consent,
        emit: (name, properties) => events.add((name: name, properties: properties)),
        now: () => now,
        monotonicMs: () => elapsedMs,
        supported: true,
        powerTelemetryV2Enabled: v2Enabled == null ? null : () => v2Enabled!,
        readMetricKitPayloads: () async {
          metricKitTakes++;
          return metricKit?.call();
        },
        readBattery: () async => {
          'battery_level': 70,
          'battery_charging': charging,
          'os_battery_saver': false,
          'elapsed_realtime_ms': elapsedMs,
          ...counters,
        },
      );

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    prefs = await SharedPreferences.getInstance();
    consent = ValueNotifier(true);
    identityChanges = ValueNotifier(0);
    now = DateTime.utc(2026, 12, 5);
    elapsedMs = 1000000;
    events = [];
    identity = 'user-a';
    v2Enabled = null;
    charging = false;
    metricKitTakes = 0;
    metricKit = null;
    counters = {
      'charge_counter_uah': 3000000,
      'app_cpu_ms': 5000,
      'app_uid_tx_bytes': 10000,
      'app_uid_rx_bytes': 20000,
      'boot_count': 7,
    };
    sampler = build();
  });

  tearDown(() {
    sampler.dispose();
    consent.dispose();
    identityChanges.dispose();
  });

  Future<void> settle(WidgetTester tester) async {
    for (var i = 0; i < 10; i++) {
      await tester.pump();
      await tester.runAsync(() => Future<void>.delayed(Duration.zero));
    }
  }

  Future<void> foreground(WidgetTester tester) async {
    await tester.runAsync(sampler.start);
    sampler.didChangeAppLifecycleState(AppLifecycleState.resumed);
    await settle(tester);
  }

  Future<Map<String, dynamic>> nextTimerSample(WidgetTester tester, Map<String, Object?> update) async {
    counters = {...counters, ...update};
    now = now.add(const Duration(minutes: 15));
    elapsedMs += const Duration(minutes: 15).inMilliseconds;
    await tester.pump(const Duration(minutes: 15));
    await settle(tester);
    return events.where((e) => e.name == PhoneBatterySampleTelemetry.eventName).last.properties;
  }

  testWidgets('first sample carries null interval keys; existing v2 keys are unchanged', (tester) async {
    await foreground(tester);
    final first = events.single.properties;
    expect(first['schema_version'], 2);
    expect(events.single.name, 'Phone Battery Sample');
    expect(first['interval_charge_uah_drop'], isNull);
    expect(first['interval_app_cpu_ms'], isNull);
    expect(first['interval_app_tx_bytes'], isNull);
    expect(first['interval_app_rx_bytes'], isNull);
    expect(first.containsKey('interval_app_cpu_ms'), isTrue);
    // Raw cumulative counters stay local; only deltas are emitted.
    for (final raw in ['charge_counter_uah', 'app_cpu_ms', 'app_uid_tx_bytes', 'app_uid_rx_bytes', 'boot_count']) {
      expect(first.containsKey(raw), isFalse, reason: raw);
    }
    final persisted = jsonDecode(prefs.getString(PhoneBatterySampleTelemetry.snapshotKey)!) as Map<String, dynamic>;
    expect(persisted['charge_uah'], 3000000);
    expect(persisted['boot'], 7);
    sampler.dispose();
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('same process and boot yields exact non-negative deltas', (tester) async {
    await foreground(tester);
    final second = await nextTimerSample(tester, {
      'charge_counter_uah': 2990000,
      'app_cpu_ms': 6500,
      'app_uid_tx_bytes': 14096,
      'app_uid_rx_bytes': 20000,
    });
    expect(second['battery_interval_validity'], 'same_build');
    expect(second['interval_charge_uah_drop'], 10000);
    expect(second['interval_app_cpu_ms'], 1500);
    expect(second['interval_app_tx_bytes'], 4096);
    expect(second['interval_app_rx_bytes'], 0);
    sampler.dispose();
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('counters that go backwards emit null, never a negative delta', (tester) async {
    await foreground(tester);
    final second = await nextTimerSample(tester, {
      'charge_counter_uah': 3100000,
      'app_cpu_ms': 10,
      'app_uid_tx_bytes': 5,
      'app_uid_rx_bytes': 6,
    });
    for (final key in [
      'interval_charge_uah_drop',
      'interval_app_cpu_ms',
      'interval_app_tx_bytes',
      'interval_app_rx_bytes'
    ]) {
      expect(second.containsKey(key), isTrue, reason: key);
      expect(second[key], isNull, reason: key);
    }
    sampler.dispose();
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('a reboot voids per-boot counters but not same-process CPU', (tester) async {
    await foreground(tester);
    final second = await nextTimerSample(tester, {
      'boot_count': 8,
      'charge_counter_uah': 2990000,
      'app_cpu_ms': 5100,
      'app_uid_tx_bytes': 10100,
      'app_uid_rx_bytes': 20100,
    });
    expect(second['interval_charge_uah_drop'], isNull);
    expect(second['interval_app_tx_bytes'], isNull);
    expect(second['interval_app_rx_bytes'], isNull);
    expect(second['interval_app_cpu_ms'], 100);
    sampler.dispose();
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('unknown boot epoch never differences per-boot counters', (tester) async {
    counters.remove('boot_count');
    await foreground(tester);
    final second = await nextTimerSample(tester, {'charge_counter_uah': 2990000, 'app_uid_tx_bytes': 10100});
    expect(second['interval_charge_uah_drop'], isNull);
    expect(second['interval_app_tx_bytes'], isNull);
    sampler.dispose();
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('baseline from another process never yields a CPU delta', (tester) async {
    await foreground(tester);
    sampler.dispose();
    final stored = jsonDecode(prefs.getString(PhoneBatterySampleTelemetry.snapshotKey)!) as Map<String, dynamic>;
    await prefs.setString(PhoneBatterySampleTelemetry.snapshotKey, jsonEncode({...stored, 'process': 'other'}));
    await prefs.remove(PhoneBatterySampleTelemetry.lastSampleKey);
    counters = {...counters, 'app_cpu_ms': 9000, 'app_uid_tx_bytes': 10500};
    now = now.add(const Duration(minutes: 15));
    elapsedMs += const Duration(minutes: 15).inMilliseconds;
    sampler = build();
    await foreground(tester);
    final sample = events.last.properties;
    expect(sample['battery_interval_validity'], 'same_build');
    expect(sample['interval_app_cpu_ms'], isNull);
    expect(sample['interval_app_tx_bytes'], 500);
    sampler.dispose();
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('charging at either endpoint voids the charge drop', (tester) async {
    await foreground(tester);
    charging = true;
    final plugged = await nextTimerSample(tester, {'charge_counter_uah': 2990000});
    expect(plugged['interval_charge_uah_drop'], isNull);
    charging = false;
    final afterPlug = await nextTimerSample(tester, {'charge_counter_uah': 2980000});
    expect(afterPlug['interval_charge_uah_drop'], isNull); // previous endpoint was charging
    final clean = await nextTimerSample(tester, {'charge_counter_uah': 2970000});
    expect(clean['interval_charge_uah_drop'], 10000);
    sampler.dispose();
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('passive charging callback inside the interval voids the charge drop', (tester) async {
    await foreground(tester);
    now = now.add(const Duration(minutes: 1));
    sampler.recordPassiveCharging(true);
    now = now.subtract(const Duration(minutes: 1));
    final second = await nextTimerSample(tester, {'charge_counter_uah': 2990000});
    expect(second['charging_observed_in_interval'], isTrue);
    expect(second['interval_charge_uah_drop'], isNull);
    expect(second['interval_app_cpu_ms'], 0);
    sampler.dispose();
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('identity change resets the counter baseline', (tester) async {
    await foreground(tester);
    identity = 'user-b';
    identityChanges.value++;
    await settle(tester);
    final second = await nextTimerSample(tester, {'app_cpu_ms': 6000});
    expect(second['battery_interval_validity'], 'identity_changed');
    expect(second['interval_app_cpu_ms'], isNull);
    final third = await nextTimerSample(tester, {'app_cpu_ms': 6100});
    expect(third['interval_app_cpu_ms'], 100);
    sampler.dispose();
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('kill switch removes every additive key and leaves the v2 event intact', (tester) async {
    v2Enabled = false;
    sampler.dispose();
    sampler = build();
    await foreground(tester);
    final second = await nextTimerSample(tester, {'app_cpu_ms': 6000});
    expect(second['schema_version'], 2);
    expect(second['battery_interval_validity'], 'same_build');
    expect(second.keys.where((k) => k.startsWith('interval_')), isEmpty);
    sampler.dispose();
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('kill switch is readable from preferences and defaults on', (tester) async {
    await foreground(tester);
    expect(sampler.powerTelemetryV2Enabled, isTrue);
    await prefs.setBool(PhoneBatterySampleTelemetry.powerTelemetryV2PreferenceKey, false);
    expect(sampler.powerTelemetryV2Enabled, isFalse);
    final second = await nextTimerSample(tester, {'app_cpu_ms': 6000});
    expect(second.keys.where((k) => k.startsWith('interval_')), isEmpty);
    sampler.dispose();
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('platforms without a counter emit no key for it', (tester) async {
    counters = {'app_cpu_ms': 100};
    await foreground(tester);
    final first = events.single.properties;
    expect(first.containsKey('interval_app_cpu_ms'), isTrue);
    expect(first.containsKey('interval_charge_uah_drop'), isFalse);
    expect(first.containsKey('interval_app_tx_bytes'), isFalse);
    sampler.dispose();
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  group('MetricKit Daily Power', () {
    Map<String, Object?> payload({int start = 1764806400000, int? end, Object? cpu = 1200}) => {
          'window_start_ms': start,
          'window_end_ms': end ?? start + Duration.millisecondsPerDay,
          'cpu_time_ms': cpu,
          'cellular_up_bytes': 1,
          'cellular_down_bytes': 2,
          'wifi_up_bytes': 3,
          'wifi_down_bytes': 4,
          'fg_time_ms': 5,
          'bg_time_ms': 6,
          'bg_audio_time_ms': 7,
          'bg_location_time_ms': null,
          'disk_write_bytes': 9,
          'device_name': 'leak-me',
        };

    List<Map<String, dynamic>> metricKitEvents() => [
          for (final e in events)
            if (e.name == PhoneBatterySampleTelemetry.metricKitEventName) e.properties,
        ];

    testWidgets('emits bounded, allow-listed payloads on foreground resume', (tester) async {
      metricKit = () async => [payload(), payload(start: 1764892800000), payload(cpu: -1), 'junk', payload()];
      await foreground(tester);
      final emitted = metricKitEvents();
      expect(emitted, hasLength(2)); // first three taken; the negative one is rejected
      expect(emitted.first, {
        'schema_version': 1,
        'window_start_ms': 1764806400000,
        'window_end_ms': 1764806400000 + Duration.millisecondsPerDay,
        'cpu_time_ms': 1200,
        'cellular_up_bytes': 1,
        'cellular_down_bytes': 2,
        'wifi_up_bytes': 3,
        'wifi_down_bytes': 4,
        'fg_time_ms': 5,
        'bg_time_ms': 6,
        'bg_audio_time_ms': 7,
        'bg_location_time_ms': null,
        'disk_write_bytes': 9,
      });
      expect(emitted.first.containsKey('device_name'), isFalse);
      sampler.dispose();
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

    testWidgets('never takes payloads before consent, without identity, or with the kill switch off', (tester) async {
      metricKit = () async => [payload()];
      consent.value = false;
      await foreground(tester);
      expect(metricKitTakes, 0);
      sampler.dispose();
      consent.value = true;
      identity = null;
      sampler = build();
      await foreground(tester);
      expect(metricKitTakes, 0);
      sampler.dispose();
      identity = 'user-a';
      v2Enabled = false;
      sampler = build();
      await foreground(tester);
      expect(metricKitTakes, 0);
      expect(metricKitEvents(), isEmpty);
      sampler.dispose();
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

    testWidgets('identity change while taking drops the payloads', (tester) async {
      final pending = Completer<List<Object?>?>();
      metricKit = () => pending.future;
      await foreground(tester);
      expect(metricKitTakes, 1);
      identity = 'user-b';
      identityChanges.value++;
      pending.complete([payload()]);
      await settle(tester);
      expect(metricKitEvents(), isEmpty);
      sampler.dispose();
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

    testWidgets('Android never asks for MetricKit', (tester) async {
      metricKit = () async => [payload()];
      await foreground(tester);
      expect(metricKitTakes, 0);
      sampler.dispose();
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    test('payload validation rejects malformed windows and values', () {
      expect(PhoneBatterySampleTelemetry.metricKitProperties(payload()), isNotNull);
      expect(PhoneBatterySampleTelemetry.metricKitProperties(payload(end: 1764806400000)), isNull);
      expect(PhoneBatterySampleTelemetry.metricKitProperties(payload(end: 1764806400000 + 3 * 86400000)), isNull);
      expect(PhoneBatterySampleTelemetry.metricKitProperties(payload(cpu: 1.5)), isNull);
      expect(PhoneBatterySampleTelemetry.metricKitProperties(payload(cpu: '12')), isNull);
      expect(PhoneBatterySampleTelemetry.metricKitProperties(null), isNull);
      expect(PhoneBatterySampleTelemetry.metricKitProperties({'window_start_ms': 1}), isNull);
    });
  });
}
