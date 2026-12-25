import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_backlog_telemetry.dart';
import 'package:omi/utils/analytics/analytics_manager.dart' show AnalyticsManager;
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  setUp(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  group('daily local failures', () {
    final now = DateTime.utc(2026, 12, 24);
    final nowSeconds = now.millisecondsSinceEpoch ~/ 1000;
    const channel = MethodChannel('plugins.flutter.io/path_provider');
    late Directory directory;
    late WalBacklogTelemetry telemetry;
    final events = <RegisteredEvent>[];

    Wal row(String name, {int age = 0, int seconds = 16, WalStatus status = WalStatus.miss}) => Wal(
          filePath: name,
          timerStart: nowSeconds - age,
          codec: BleAudioCodec.opus,
          seconds: seconds,
          status: status,
          storage: WalStorage.disk,
          retryCount: walMaxAutoRetries,
          lastDiagnosticReceipt: 'opaque-job',
        );

    LocalWalFailures sample(Iterable<Wal> rows) {
      final failures = LocalWalFailures();
      rows.forEach(failures.consider);
      return failures;
    }

    Future<File> seed(String name) => File('${directory.path}/$name').writeAsBytes([1]);

    setUp(() async {
      events.clear();
      telemetry = WalBacklogTelemetry(emit: events.add);
      directory = await Directory.systemTemp.createTemp('wal_failures_');
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(channel, (_) async => directory.path);
      await seed('local.bin');
    });

    tearDown(() async {
      AnalyticsManager.resetForTesting();
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, null);
      await directory.delete(recursive: true);
    });

    test('counts distinct nonempty phone files only, rounds once and emits only aggregate integers', () async {
      await seed('unsupported.bin');
      await File('${directory.path}/empty.bin').create();
      final rows = [
        for (final status in WalStatus.values)
          if (status != WalStatus.miss && status != WalStatus.unsupportedAudio) row('local.bin', status: status),
        for (final storage in WalStorage.values.where((s) => s != WalStorage.disk)) row('local.bin')..storage = storage,
        row('local.bin')..retryCount = 0,
        row('local.bin')..retryCount = walMaxAutoRetries - 1,
        row('local.bin')..isSyncing = true,
        row('local.bin')..markAudioReclaimed(),
        row('missing.bin'),
        row('empty.bin'),
        row(''),
      ];
      await telemetry.localFailures(sample(rows), now);
      expect(events, isEmpty);
      final failed = row('local.bin')..retryCount = walMaxAutoRetries + 1;
      final unsupported = row('unsupported.bin')..markUnsupportedAudio();
      await telemetry.localFailures(sample([failed, row('/old/root/local.bin'), unsupported]), now);
      expect(events.single.wireName, 'WAL Local Failures Daily');
      expect(events.single.properties, {
        'unsupported_audio_count': 1,
        'retry_exhausted_count': 1,
        'audio_minutes': 1,
        'oldest_age_days': 0,
        'age_0_7_count': 2,
        'age_8_30_count': 0,
        'age_31_45_count': 0,
        'age_46_60_count': 0,
        'age_over_60_count': 0,
      });
      expect(failed.retryCount, walMaxAutoRetries + 1);
      expect(unsupported.status, WalStatus.unsupportedAudio);
    });

    test('exact capture-age thresholds are inclusive, one second more crosses each boundary', () async {
      final rows = <Wal>[];
      for (final day in [7, 30, 45, 60]) {
        for (final offset in [0, 1]) {
          final name = 'day_${day}_$offset.bin';
          await seed(name);
          rows.add(row(name, age: day * Duration.secondsPerDay + offset));
        }
      }
      await telemetry.localFailures(sample(rows), now);
      expect(events.single.properties, {
        'unsupported_audio_count': 0,
        'retry_exhausted_count': 8,
        'audio_minutes': 2,
        'oldest_age_days': 61,
        'age_0_7_count': 1,
        'age_8_30_count': 2,
        'age_31_45_count': 2,
        'age_46_60_count': 2,
        'age_over_60_count': 1,
      });
    });

    test('unknown and future capture times count without inventing ages', () async {
      await seed('unknown.bin');
      await telemetry.localFailures(sample([row('local.bin', age: -1), row('unknown.bin')..timerStart = 0]), now);
      final fields = events.single.properties;
      expect(fields['retry_exhausted_count'], 2);
      expect(fields.containsKey('oldest_age_days'), isFalse);
      expect(fields.keys.where((key) => key.startsWith('age_')).map((key) => fields[key]), everyElement(0));
    });

    test('checks only the first 512 distinct candidates even across a large index', () async {
      final rows = [for (var i = 0; i < 6800; i++) row('missing_$i.bin')];
      rows[511] = row('local.bin');
      await seed('past-cap.bin');
      rows[512] = row('past-cap.bin');
      await telemetry.localFailures(sample(rows), now);
      expect(events.single.properties['retry_exhausted_count'], 1);
    });

    test('zero is silent, concurrent calls, restart and clock rollback cannot duplicate a UTC day', () async {
      await telemetry.localFailures(sample([]), now);
      expect(events, isEmpty);
      final files = sample([row('local.bin')]);
      final restart = WalBacklogTelemetry(emit: events.add);
      await Future.wait([
        telemetry.localFailures(files, now),
        telemetry.localFailures(files, now),
        restart.localFailures(files, now)
      ]);
      await restart.localFailures(files, now.add(const Duration(hours: 23)));
      await restart.localFailures(files, now.subtract(const Duration(days: 1)));
      expect(events, hasLength(1));
      await restart.localFailures(files, now.add(const Duration(days: 1)));
      expect(events, hasLength(2));
    });

    test('sign-out discards in-flight work and clears the persisted day for the next account', () async {
      final files = sample([row('local.bin')]);
      final pending = telemetry.localFailures(files, now);
      telemetry.clearUserData();
      await pending;
      expect(events, isEmpty);
      await telemetry.localFailures(files, now);
      expect(events, hasLength(1));
      telemetry.clearUserData();
      await clearPreferencesForSignOut();
      await telemetry.localFailures(files, now);
      expect(events, hasLength(2));
    });

    test('persisted opt-out and revocation during the scan suppress handoff', () async {
      final files = sample([row('local.bin')]);
      final prefs = await SharedPreferences.getInstance();
      await prefs.setBool('product_analytics_enabled', false);
      await telemetry.localFailures(files, now);
      await prefs.setBool('product_analytics_enabled', true);
      final pending = telemetry.localFailures(files, now);
      await AnalyticsManager().optOutTracking();
      await pending;
      expect(events, isEmpty);
    });

    test('unavailable documents and throwing emitter cannot escape or cause a duplicate handoff', () async {
      final files = sample([row('local.bin')]);
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, null);
      await telemetry.localFailures(files, now);
      expect(events, isEmpty);
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(channel, (_) async => directory.path);
      final failing = WalBacklogTelemetry(emit: (event) {
        events.add(event);
        throw StateError('analytics unavailable');
      });
      await failing.localFailures(files, now);
      await failing.localFailures(files, now);
      expect(events, hasLength(1));
    });
  });

  test('drop windows contain counts and closed reasons only, with no empty or duplicate emissions', () {
    final events = <RegisteredEvent>[];
    final telemetry = WalBacklogTelemetry(emit: events.add);
    telemetry.flushPendantDrops();
    expect(events, isEmpty);
    for (var i = 0; i < 3; i++) {
      telemetry.pendantFrameDropped(retentionReason: 'disk_reserve', storageWriteBlocked: false);
    }
    telemetry.pendantFrameDropped(retentionReason: 'disk_space_unknown', storageWriteBlocked: false);
    telemetry.pendantFrameDropped(retentionReason: 'count_cap', storageWriteBlocked: true);
    telemetry.pendantFrameDropped(retentionReason: 'count_cap', storageWriteBlocked: false);
    expect(events, isEmpty, reason: 'no SDK event per frame');
    telemetry.flushPendantDrops();
    expect(events.map((e) => e.wireName), everyElement('Pendant Frames Dropped'));
    expect(events.map((e) => e.properties), [
      {'count': 3, 'reason': 'disk_reserve'},
      {'count': 1, 'reason': 'disk_space_unknown'},
      {'count': 1, 'reason': 'storage_write_failed'},
      {'count': 1, 'reason': 'count_cap'},
    ]);
    telemetry.flushPendantDrops();
    expect(events, hasLength(4));
    telemetry.pendantFrameDropped(retentionReason: 'disk_reserve', storageWriteBlocked: true);
    telemetry.flushPendantDrops();
    expect(events.last.properties, {'count': 1, 'reason': 'disk_reserve'});
  });

  test('reconcile summaries distinguish real transients from local budget/cadence deferrals', () {
    final events = <RegisteredEvent>[];
    final telemetry = WalBacklogTelemetry(emit: events.add);
    telemetry.reconcilePass(backlogJobs: 5000, polledJobs: 18, transientJobs: 5, throttledJobs: 1);
    expect(events.single.wireName, 'WAL Reconcile Poll Summary');
    expect(events.single.properties, {
      'backlog_jobs': 5000,
      'polled_jobs': 18,
      'transient_jobs': 5,
      'throttled_jobs': 1,
      'missing_confirmation_jobs': 0,
      'locally_deferred_jobs': 4982,
    });
    telemetry.reconcilePass(backlogJobs: 5000, polledJobs: 0, transientJobs: 0, throttledJobs: 0);
    expect(events, hasLength(1), reason: 'budget-denied wakes never produce a stream of summary events');
    telemetry.reconcilePass(backlogJobs: 1, polledJobs: 1, transientJobs: 0, throttledJobs: 0);
    expect(events, hasLength(1), reason: 'routine successful/nonterminal polling is not rare-failure telemetry');
  });

  test('account cutover retires pending counters and emitter failures cannot affect producers', () {
    final events = <RegisteredEvent>[];
    final telemetry = WalBacklogTelemetry(emit: events.add);
    telemetry.pendantFrameDropped(retentionReason: 'disk_reserve', storageWriteBlocked: true);
    telemetry.clearUserData();
    telemetry.flushPendantDrops();
    expect(events, isEmpty);
    var attempts = 0;
    final failing = WalBacklogTelemetry(emit: (_) {
      attempts++;
      throw StateError('synthetic unavailable analytics');
    });
    failing.pendantFrameDropped(retentionReason: 'disk_reserve', storageWriteBlocked: true);
    expect(failing.flushPendantDrops, returnsNormally);
    expect(() => failing.reconcilePass(backlogJobs: 1, polledJobs: 1, transientJobs: 1, throttledJobs: 0),
        returnsNormally);
    failing.flushPendantDrops();
    expect(attempts, 2, reason: 'failed handoff is not retried per frame or duplicated in the next window');
  });
}
