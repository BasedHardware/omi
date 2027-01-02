import 'dart:async';
import 'dart:convert';

import 'package:crypto/crypto.dart';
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
  var metricKitDiagnosticTakes = 0;
  Future<List<Object?>?> Function()? metricKit;
  Future<List<Object?>?> Function()? metricKitDiagnostics;
  // Fake native OmiMetricKitSubscriber: bounded queues behind a collection gate.
  late List<Object?> nativeQueue;
  late List<Object?> nativeDiagnosticsQueue;
  late bool nativeCollecting;
  late List<String> controlCalls;
  void deliver(Object? summary) {
    if (!nativeCollecting) return;
    nativeQueue.add(summary);
    if (nativeQueue.length > 3) nativeQueue.removeAt(0);
  }

  void deliverDiagnostic(Object? summary) {
    if (!nativeCollecting) return;
    nativeDiagnosticsQueue.add(summary);
    if (nativeDiagnosticsQueue.length > 5) nativeDiagnosticsQueue.removeAt(0);
  }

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
          if (metricKit != null) return metricKit!();
          final taken = [...nativeQueue];
          nativeQueue.clear();
          return taken;
        },
        readMetricKitDiagnostics: () async {
          metricKitDiagnosticTakes++;
          if (metricKitDiagnostics != null) return metricKitDiagnostics!();
          final taken = [...nativeDiagnosticsQueue];
          nativeDiagnosticsQueue.clear();
          return taken;
        },
        metricKitControl: (method, [argument]) async {
          controlCalls.add(argument == null ? method : '$method:$argument');
          if (method == 'clearMetricKitPayloads') {
            nativeQueue.clear();
            nativeDiagnosticsQueue.clear();
          }
          if (method == 'setMetricKitCollection') {
            nativeCollecting = argument == true;
            if (!nativeCollecting) {
              nativeQueue.clear();
              nativeDiagnosticsQueue.clear();
            }
          }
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
    metricKitDiagnosticTakes = 0;
    metricKit = null;
    metricKitDiagnostics = null;
    nativeQueue = [];
    nativeDiagnosticsQueue = [];
    nativeCollecting = true;
    controlCalls = [];
    counters = {
      'charge_counter_uah': 3000000,
      'app_cpu_ms': 5000,
      'app_uid_tx_bytes': 10000,
      'app_uid_rx_bytes': 20000,
      'boot_count': 7,
      // Native plug/unplug observer attached before the first read; no charge seen.
      'charging_coverage_known': true,
      'charging_coverage_since_elapsed_ms': 0,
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
    counters = {...counters, 'app_cpu_ms': 9000, 'app_uid_tx_bytes': 10500, 'charge_counter_uah': 2990000};
    now = now.add(const Duration(minutes: 15));
    elapsedMs += const Duration(minutes: 15).inMilliseconds;
    sampler = build();
    await foreground(tester);
    final sample = events.last.properties;
    expect(sample['battery_interval_validity'], 'same_build');
    expect(sample['interval_app_cpu_ms'], isNull);
    expect(sample['interval_app_tx_bytes'], 500);
    // A restart could hide an unobserved charge cycle: no charge drop either.
    expect(sample['interval_charge_uah_drop'], isNull);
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

  testWidgets('a charge cycle between two discharging samples voids the charge drop', (tester) async {
    await foreground(tester);
    final previousElapsed = elapsedMs;
    // Plugged in and unplugged between reads: both endpoints report charging=false.
    final second = await nextTimerSample(tester, {
      'charge_counter_uah': 2995000,
      'last_charging_elapsed_ms': previousElapsed + const Duration(minutes: 7).inMilliseconds,
    });
    expect(second['battery_charging'], isFalse);
    expect(second['previous_battery_charging'], isFalse);
    expect(second['interval_charge_uah_drop'], isNull);
    expect(second['interval_app_cpu_ms'], 0); // other counters are unaffected
    // The next interval has no charge after its start and is valid again.
    final third = await nextTimerSample(tester, {'charge_counter_uah': 2985000});
    expect(third['interval_charge_uah_drop'], 10000);
    sampler.dispose();
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('clean same-process discharge with charging coverage emits the exact drop', (tester) async {
    await foreground(tester);
    final second = await nextTimerSample(tester, {'charge_counter_uah': 2987654});
    expect(second['interval_charge_uah_drop'], 12346);
    sampler.dispose();
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('missing or late charging coverage voids the charge drop', (tester) async {
    counters = {...counters, 'charging_coverage_known': false, 'charging_coverage_since_elapsed_ms': null};
    await foreground(tester);
    final uncovered = await nextTimerSample(tester, {'charge_counter_uah': 2990000});
    expect(uncovered['interval_charge_uah_drop'], isNull);
    // Observer (re)attached after the previous read: the start of the interval was unobserved.
    final late = await nextTimerSample(tester, {
      'charge_counter_uah': 2980000,
      'charging_coverage_known': true,
      'charging_coverage_since_elapsed_ms': elapsedMs + const Duration(minutes: 5).inMilliseconds,
    });
    expect(late['interval_charge_uah_drop'], isNull);
    final covered = await nextTimerSample(tester, {'charge_counter_uah': 2970000});
    expect(covered['interval_charge_uah_drop'], 10000);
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

    String fence(String id) => sha256.convert(utf8.encode(id)).toString();

    Future<void> resume(WidgetTester tester) async {
      sampler.didChangeAppLifecycleState(AppLifecycleState.paused);
      sampler.didChangeAppLifecycleState(AppLifecycleState.resumed);
      await settle(tester);
    }

    testWidgets('emits only the newest valid, allow-listed payload per drain', (tester) async {
      await foreground(tester); // records the owner of the native queue
      deliver(payload());
      deliver(payload(start: 1764892800000));
      deliver(payload(cpu: -1));
      await resume(tester);
      final emitted = metricKitEvents();
      expect(emitted, hasLength(1));
      expect(emitted.single, {
        'schema_version': 1,
        'window_start_ms': 1764892800000,
        'window_end_ms': 1764892800000 + Duration.millisecondsPerDay,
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
      expect(emitted.single.containsKey('device_name'), isFalse);
      expect(nativeQueue, isEmpty);
      sampler.dispose();
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

    testWidgets('at most one daily event per 24h and never an older window', (tester) async {
      await foreground(tester);
      deliver(payload());
      await resume(tester);
      expect(metricKitEvents(), hasLength(1));
      deliver(payload(start: 1764892800000));
      now = now.add(const Duration(hours: 23));
      await resume(tester);
      expect(metricKitEvents(), hasLength(1)); // inside 24h: dropped
      deliver(payload()); // a repeated old window
      now = now.add(const Duration(hours: 2));
      await resume(tester);
      expect(metricKitEvents(), hasLength(1));
      deliver(payload(start: 1764979200000));
      await resume(tester);
      expect(metricKitEvents(), hasLength(2));
      expect(metricKitEvents().last['window_start_ms'], 1764979200000);
      sampler.dispose();
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

    testWidgets('a summary queued under account A is cleared and never emitted for account B', (tester) async {
      await foreground(tester);
      expect(prefs.getString(PhoneBatterySampleTelemetry.metricKitOwnerKey), fence('user-a'));
      deliver(payload()); // MetricKit delivers while A is signed in, not yet drained
      identity = 'user-b';
      identityChanges.value++;
      await settle(tester);
      expect(nativeQueue, isEmpty);
      expect(controlCalls, contains('clearMetricKitPayloads'));
      await resume(tester);
      expect(metricKitEvents(), isEmpty);
      expect(prefs.getString(PhoneBatterySampleTelemetry.metricKitOwnerKey), fence('user-b'));
      sampler.dispose();
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

    testWidgets('sign-out clears the queue; payloads never reach the next sign-in', (tester) async {
      await foreground(tester);
      deliver(payload());
      identity = null;
      identityChanges.value++;
      await settle(tester);
      expect(nativeQueue, isEmpty);
      deliver(payload(start: 1764892800000)); // arrives while signed out
      identity = 'user-a';
      identityChanges.value++;
      await settle(tester);
      await resume(tester);
      expect(metricKitEvents(), isEmpty);
      sampler.dispose();
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

    testWidgets('consent off clears and stops collection; opting back in never emits old summaries', (tester) async {
      await foreground(tester);
      deliver(payload());
      consent.value = false;
      await settle(tester);
      expect(nativeCollecting, isFalse);
      expect(nativeQueue, isEmpty);
      deliver(payload(start: 1764892800000)); // dropped natively while consent is off
      expect(nativeQueue, isEmpty);
      consent.value = true;
      await settle(tester);
      expect(nativeCollecting, isTrue);
      await resume(tester);
      expect(metricKitEvents(), isEmpty);
      expect(nativeQueue, isEmpty);
      sampler.dispose();
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

    testWidgets('first start cannot prove ownership of a pre-start queue and clears it', (tester) async {
      deliver(payload());
      await foreground(tester);
      expect(metricKitEvents(), isEmpty);
      expect(nativeQueue, isEmpty);
      sampler.dispose();
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

    testWidgets('cold start clears a queue owned by another account before draining', (tester) async {
      await prefs.setString(PhoneBatterySampleTelemetry.metricKitOwnerKey, fence('user-z'));
      deliver(payload()); // delivered at launch, before Dart started
      await foreground(tester);
      expect(metricKitEvents(), isEmpty);
      expect(nativeQueue, isEmpty);
      expect(prefs.getString(PhoneBatterySampleTelemetry.metricKitOwnerKey), fence('user-a'));
      sampler.dispose();
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

    testWidgets('same-account relaunch keeps a payload delivered before Dart started', (tester) async {
      await foreground(tester);
      sampler.dispose();
      deliver(payload());
      sampler = build();
      await foreground(tester);
      expect(metricKitEvents(), hasLength(1));
      sampler.dispose();
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

    testWidgets('never takes payloads without consent, identity, or with the kill switch off', (tester) async {
      deliver(payload());
      consent.value = false;
      await foreground(tester);
      expect(metricKitTakes, 0);
      expect(nativeCollecting, isFalse);
      sampler.dispose();
      consent.value = true;
      identity = null;
      nativeCollecting = true;
      deliver(payload());
      sampler = build();
      await foreground(tester);
      expect(metricKitTakes, 0);
      sampler.dispose();
      identity = 'user-a';
      v2Enabled = false;
      sampler = build();
      await foreground(tester);
      expect(metricKitTakes, 0);
      expect(nativeCollecting, isFalse);
      expect(nativeQueue, isEmpty);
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
      deliver(payload());
      await foreground(tester);
      expect(metricKitTakes, 0);
      expect(controlCalls, isEmpty);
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
      final withExits = PhoneBatterySampleTelemetry.metricKitProperties({
        ...payload(),
        'exit_fg_memory_limit': 2,
        'exit_fg_watchdog': 1,
        'exit_bg_memory_pressure': 3,
      });
      expect(withExits?['exit_fg_memory_limit'], 2);
      expect(withExits?['exit_fg_watchdog'], 1);
      expect(withExits?['exit_bg_memory_pressure'], 3);
      expect(withExits?.containsKey('exit_bg_cpu_limit'), isFalse);
      expect(
        PhoneBatterySampleTelemetry.metricKitProperties({...payload(), 'exit_fg_memory_limit': -1}),
        isNull,
      );
      expect(
        PhoneBatterySampleTelemetry.metricKitProperties({...payload(), 'exit_fg_watchdog': '1'}),
        isNull,
      );
    });
  });

  group('MetricKit Diagnostic', () {
    Map<String, Object?> diagnostic({
      String kind = 'crash',
      int start = 1764806400000,
      int? end,
      Map<String, Object?> extra = const {},
    }) =>
        {
          'diagnostic_id': 'internal-id-not-emitted',
          'kind': kind,
          'window_start_ms': start,
          'window_end_ms': end ?? start + 1000,
          'app_version': '1.0.622',
          'app_build': '1996',
          'os_version': 'iOS 27.2.1',
          'exception_type': 1,
          'signal': 6,
          'termination_namespace': 'SPRINGBOARD',
          'termination_code': '0x8badf00d',
          'top_binary': 'Runner',
          'top_offset': 4096,
          'top_uuid': '12345678-1234-1234-1234-1234567890AB',
          'frames': ['Runner+0x1000', 'Flutter+0x100'],
          'user_email': 'leak-me@example.com',
          ...extra,
        };

    List<Map<String, dynamic>> diagnosticEvents() => [
          for (final e in events)
            if (e.name == PhoneBatterySampleTelemetry.metricKitDiagnosticEventName) e.properties,
        ];

    Future<void> resume(WidgetTester tester) async {
      sampler.didChangeAppLifecycleState(AppLifecycleState.paused);
      sampler.didChangeAppLifecycleState(AppLifecycleState.resumed);
      await settle(tester);
    }

    testWidgets('drains allow-listed diagnostic summaries and drops unknown keys', (tester) async {
      await foreground(tester);
      deliverDiagnostic(diagnostic());
      deliverDiagnostic(diagnostic(kind: 'hang', extra: {'hang_duration_ms': 2500}));
      deliverDiagnostic(diagnostic(kind: 'invalid_kind'));
      await resume(tester);
      final emitted = diagnosticEvents();
      expect(emitted, hasLength(2));
      expect(emitted[0]['kind'], 'crash');
      expect(emitted[0]['termination_namespace'], 'SPRINGBOARD');
      expect(emitted[0]['termination_code'], '0x8badf00d');
      expect(emitted[0]['frames'], ['Runner+0x1000', 'Flutter+0x100']);
      expect(emitted[0].containsKey('user_email'), isFalse);
      expect(emitted[0].containsKey('diagnostic_id'), isFalse);
      expect(emitted[1]['kind'], 'hang');
      expect(emitted[1]['hang_duration_ms'], 2500);
      expect(nativeDiagnosticsQueue, isEmpty);
      sampler.dispose();
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

    testWidgets('diagnostics respect identity switch, consent off, and kill switch', (tester) async {
      await foreground(tester);
      deliverDiagnostic(diagnostic());
      identity = 'user-b';
      identityChanges.value++;
      await settle(tester);
      expect(nativeDiagnosticsQueue, isEmpty);
      await resume(tester);
      expect(diagnosticEvents(), isEmpty);

      deliverDiagnostic(diagnostic());
      consent.value = false;
      await settle(tester);
      expect(nativeDiagnosticsQueue, isEmpty);
      consent.value = true;
      await settle(tester);
      await resume(tester);
      expect(diagnosticEvents(), isEmpty);

      v2Enabled = false;
      metricKitDiagnosticTakes = 0;
      sampler.dispose();
      sampler = build();
      deliverDiagnostic(diagnostic());
      await foreground(tester);
      expect(metricKitDiagnosticTakes, 0);
      expect(diagnosticEvents(), isEmpty);
      sampler.dispose();
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

    test('diagnostic validation rejects unknown kinds, bad windows, and malformed fields', () {
      expect(PhoneBatterySampleTelemetry.metricKitDiagnosticProperties(diagnostic()), isNotNull);
      expect(PhoneBatterySampleTelemetry.metricKitDiagnosticProperties(diagnostic(kind: 'unknown')), isNull);
      expect(PhoneBatterySampleTelemetry.metricKitDiagnosticProperties(diagnostic(end: 1764806399999)), isNull);
      expect(
        PhoneBatterySampleTelemetry.metricKitDiagnosticProperties(diagnostic(extra: {'hang_duration_ms': -1})),
        isNull,
      );
      expect(
        PhoneBatterySampleTelemetry.metricKitDiagnosticProperties(diagnostic(extra: {'frames': 'not-a-list'})),
        isNull,
      );
      expect(
        PhoneBatterySampleTelemetry.metricKitDiagnosticProperties(diagnostic(extra: {'app_build': 'x' * 33})),
        isNull,
      );
    });
  });
}
