// Counts, custody immutability, report privacy and durable scheduling for the dry run.
// The dry run must never move, delete or rewrite a recording; these tests pin that.
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/services/wals/recording_inventory.dart';
import 'package:omi/services/wals/orphan_dry_run_report.dart';

// Simulate external writers changing metadata or audio between listing and
// validation. Only the injected filesystem fixture performs mutations.
Future<FileStat> _racingStat(File f) async {
  if (f.path.endsWith('/denied')) throw const FileSystemException('denied');
  final stamp = await f.stat();
  if (f.path.endsWith('/boot_stages.json') || f.path.contains('audio_racing_')) {
    await f.setLastModified(stamp.modified.add(const Duration(seconds: 2)));
  }
  return stamp;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory docs;
  late SharedPreferences prefs;
  final now = DateTime.utc(2029, 1, 1);
  final old = now.subtract(const Duration(days: 100));
  final secs = now.millisecondsSinceEpoch ~/ 1000;
  final past = old.millisecondsSinceEpoch ~/ 1000;
  String name(int t, [String device = 'privateDevice']) => 'audio_${device}_opus_16000_1_fs160_$t.bin';
  Future<File> write(String path, String body, {bool fresh = false}) async {
    final file = File('${docs.path}/$path');
    await file.writeAsString(body);
    await file.setLastModified(fresh ? now : old);
    return file;
  }

  Future<Map<String, Object?>> scan({bool off = false, List<String> extra = const []}) async {
    final result = await captureRecordingCensus(
        documents: docs.path,
        currentOwner: 'secret-owner',
        memoryBuckets: {'active': []},
        phoneSeconds: secs,
        additionalDirectories: extra,
        dryRunObservation: (at: now, reclaimOff: off),
        freeBytes: 12345);
    return result.dryRun!;
  }

  Future<Map<String, Object?>> image() async {
    final result = <String, Object?>{};
    await for (final entry in docs.list(recursive: true, followLinks: false)) {
      final stat = await entry.stat();
      result[entry.path] = [
        stat.type.toString(),
        stat.modified.microsecondsSinceEpoch,
        if (entry is File) base64Encode(await entry.readAsBytes())
      ];
    }
    return result;
  }

  setUp(() async {
    docs = await Directory.systemTemp.createTemp('dry-run-private');
    SharedPreferences.setMockInitialValues({});
    prefs = await SharedPreferences.getInstance();
  });
  tearDown(() async => docs.delete(recursive: true));

  test('one aggregate per installation and version after a clean, consented pass', () async {
    final reports = <Map<String, Object>>[];
    var day = 0;
    Future<void> observe(String version, {bool interrupted = false, bool stable = true, bool complete = true}) async {
      final reporter = OrphanDryRunReporter();
      final at = now.add(Duration(days: day++));
      expect(await reporter.begin(docs, prefs, at), isTrue);
      final report = {
        'schema_version': 1,
        'census_complete': complete,
        'sources_stable': stable,
        'offline_sync_coverage': {'proven_unsent': 0, 'ambiguous': 5, 'unknown_owner': 2, 'sqlite_rows': 0},
      };
      await reporter.finish(docs, prefs, at, report,
          interrupted: interrupted,
          emit: (_) async {},
          appVersion: () async => version,
          emitCoverage: (event) => reports.add(event.properties));
    }

    await observe('1.0.1', interrupted: true);
    await observe('1.0.1', complete: false);
    await observe('1.0.1', stable: false);
    await prefs.setBool('product_analytics_enabled', false);
    await observe('1.0.1');
    expect(reports, isEmpty);
    await prefs.setBool('product_analytics_enabled', true);
    await observe('1.0.1');
    await prefs.clear();
    await observe('1.0.1');
    expect(reports.single, {'proven_unsent': 0, 'ambiguous': 5, 'unknown_owner': 2, 'sqlite_rows': 0});
    await observe('1.0.2');
    expect(reports, hasLength(2));
  });

  test('evaluation preserves every listing, mtime and byte and reports bounded categories', () async {
    final ref = name(past, 'reserved');
    await write(
        'wals.json',
        jsonEncode({
          'wals': [
            {'codec': 'opus', 'timer_start': past, 'storage': 'disk', 'file_path': ref, 'owner_uid': 'secret-owner'}
          ]
        }));
    await write('wals_backup.json', '{"wals":[]}');
    await write(ref, '123');
    await write(name(past), '1234');
    await write('${name(past)}.geolocation.json', '{}');
    await write(name(past - 1), 'abcd', fresh: true);
    await write(name(secs), 'a');
    await write('audio_ambiguous.bin', 'aa');
    await write('audio_work.bin.part', 'aaa');
    await write('audio_device_wr00000000000000000000000000000000_1.bin', 'x');
    final external = await Directory('${docs.path}/external').create();
    await write('external/${name(past)}', 'xyz');
    final jd = await Directory('${docs.path}/orphan_audio_reclaim').create();
    await File('${jd.path}/tombstones.json').writeAsString('malformed');
    final before = await image();
    final rootStamp = (await docs.stat()).modified;
    final report = await scan(off: true, extra: [external.path]);
    expect(await image(), before);
    expect((await docs.stat()).modified, rootStamp);
    final predicates = report['file_predicate'] as Map;
    for (final key in [
      'referenced',
      'candidate',
      'mtime_too_young',
      'capture_too_young',
      'unknown_capture_time',
      'working',
      'managed_receipt',
      'outside_documents'
    ]) {
      expect(predicates[key]?['files'], 1, reason: key);
    }
    expect(predicates['candidate']['logical_bytes'], 4);
    expect(predicates['candidate']['allocated_bytes'], isA<int>());
    expect((report['blocking_gates'] as Map).keys, containsAll(['reclaim_off', 'journal_unavailable']));
    expect(report['server_confirmed_duplicate_files'], isNull);
    expect(report['free_disk_bytes'], 12345);
    expect(report['census_process_cpu_seconds'], isA<num>());
    final text = jsonEncode(report);
    for (final secret in [docs.path, 'privateDevice', 'secret-owner', ref, 'tombstones.json', 'abcd']) {
      expect(text, isNot(contains(secret)));
    }
    final reporter = OrphanDryRunReporter();
    expect(await reporter.begin(docs, prefs, now, allowed: true), true);
    final emitted = <Map<String, Object?>>[];
    await reporter.finish(docs, prefs, now, report, interrupted: false, emit: (e) async => emitted.add(e));
    final after = await image();
    expect(after.keys.toSet().difference(before.keys.toSet()), {'${docs.path}/${OrphanDryRunReporter.filename}'});
    after.remove('${docs.path}/${OrphanDryRunReporter.filename}');
    expect(after, before);
    expect(jsonDecode(await File('${docs.path}/${OrphanDryRunReporter.filename}').readAsString()), emitted.single);
    final event = OrphanDryRunReporter.eventFor(emitted.single);
    expect(event.wireName, 'Orphan Reclaim Dry Run');
    expect(event.properties['predicate_working_files'], 1);
    expect(event.properties['predicate_candidate_logical_bytes'], 4);
    expect(event.properties['gate_reclaim_off_files'], greaterThan(0));
    expect(event.properties['server_proof_known'], false);
    expect(event.properties.values.every((v) => v is int || v is bool), true);
  });

  test('an incomplete pass is written locally, throttled, and never replaces the daily report', () async {
    await write('wals.json', 'invalid');
    final reporter = OrphanDryRunReporter();
    final incomplete = await scan();
    expect((incomplete['blocking_gates'] as Map).keys, containsAll(['incomplete_census', 'unreadable_metadata']));
    expect(incomplete['files_observed'], isNotNull, reason: 'counts are kept even when the census is incomplete');
    expect(await reporter.begin(docs, prefs, now, allowed: true), isTrue);
    expect(await reporter.begin(docs, prefs, now, allowed: true), isFalse);
    var emitted = 0;
    await reporter.finish(docs, prefs, now, incomplete, interrupted: false, emit: (_) async => emitted++);
    final file = File('${docs.path}/${OrphanDryRunReporter.filename}');
    final incompleteFile = File('${docs.path}/${OrphanDryRunReporter.incompleteFilename}');
    expect(await file.exists(), false, reason: 'incomplete passes never take the clean report\'s place');
    final written = jsonDecode(await incompleteFile.readAsString()) as Map;
    expect(written['census_complete'], false);
    expect(written['would_pass_snapshot']['files'], 0, reason: 'an incomplete census admits nothing');
    expect(emitted, 0, reason: 'only a complete census emits the daily event');

    final later = now.add(OrphanDryRunReporter.incompleteInterval);
    expect(await reporter.begin(docs, prefs, later.subtract(const Duration(minutes: 1)), allowed: true), false,
        reason: 'incomplete passes are throttled');
    await write('wals.json', '{"wals":[]}');
    final complete = await scan();
    // A relaunch between passes keeps the incomplete-pass history.
    final restarted = OrphanDryRunReporter();
    expect(await restarted.begin(docs, prefs, later, allowed: true), true);
    await restarted.finish(docs, prefs, later, complete, interrupted: true, interruptionReason: 'generation_changed',
        emit: (value) async {
      emitted++;
      expect(value['prior_incomplete_passes'], 1);
      expect((value['last_incomplete'] as Map)['census_evidence'], isNotNull);
      expect(value['completed'], false);
      expect(value['lifecycle_result'], 'generation_changed');
    });
    expect(emitted, 1);
    expect(await restarted.begin(docs, prefs, later.add(const Duration(days: 2)), allowed: true), false);
    final relaunched = OrphanDryRunReporter();
    expect(await relaunched.begin(docs, prefs, later.add(const Duration(hours: 23)), allowed: true), false);
    final nextDay = later.add(const Duration(hours: 24));
    expect(await relaunched.begin(docs, prefs, nextDay, allowed: true), true);
    await relaunched.finish(docs, prefs, nextDay, incomplete, interrupted: false, emit: (_) async => emitted++);
    expect((jsonDecode(await file.readAsString()) as Map)['census_complete'], true,
        reason: 'a later incomplete pass leaves the last clean report on disk');
    final second = jsonDecode(await incompleteFile.readAsString()) as Map;
    expect(second['prior_incomplete_passes'], 0, reason: 'history older than the clean report is not carried');
    expect(emitted, 1);
  });

  test('partial census records each observed failure without attempting a destructive pass', () async {
    await write('boot_stages.json', '[]');
    await write(
        'wals.json',
        jsonEncode({
          'wals': [
            {'storage': 'disk', 'codec': 'opus', 'timer_start': past},
            {'storage': 'disk', 'codec': 'opus', 'timer_start': past, 'file_path': 'missing-private-audio.bin'}
          ]
        }));
    await write('wals_backup.json', 'not json');
    await write(name(past), 'a');
    await write('denied', 'a');
    await Link('${docs.path}/alias').create('${docs.path}/denied');
    final c = await captureRecordingCensus(
        documents: docs.path,
        phoneSeconds: secs,
        memoryBuckets: {'active': []},
        dryRunObservation: (at: now, reclaimOff: false),
        additionalDirectories: ['${docs.path}/absent'],
        legacyPreferencesComplete: false,
        statForTesting: _racingStat);
    final report = c.dryRun!;
    final observed = (report['census_evidence'] as Map);
    for (final key in [
      'unreadable_metadata',
      'changed_metadata',
      'invalid_rows',
      'missing_reference_identity',
      'missing_file_references',
      'stat_errors',
      'links_skipped',
      'unreadable_directories',
      'incomplete_preferences'
    ]) {
      expect(observed[key], greaterThan(0), reason: key);
      if (key != 'missing_file_references') expect((report['blocking_gates'] as Map)[key]['files'], 1, reason: key);
    }
    expect(report['census_complete'], false);
  });

  test('post-stat file changes and uncheckable source scope block the simulated candidate', () async {
    await write(name(past, 'racing'), 'a');
    final extra = <String>[];
    // Documents plus five extra roots exceed the five-directory commit fence.
    for (var i = 0; i < 5; i++) {
      extra.add((await Directory('${docs.path}/extra$i').create()).path);
    }
    final c = await captureRecordingCensus(
        documents: docs.path,
        phoneSeconds: secs,
        memoryBuckets: {},
        dryRunObservation: (at: now, reclaimOff: false),
        additionalDirectories: extra,
        statForTesting: _racingStat);
    final report = c.dryRun!;
    expect((report['file_predicate'] as Map)['file_changed']['files'], 1);
    expect((report['blocking_gates'] as Map).keys, containsAll(['memory_unavailable', 'sources_changed']));
    expect(report['snapshot_gate_open'], false);
  });

  test('a process killed during the previous census is reported after relaunch', () async {
    final first = OrphanDryRunReporter();
    expect(await first.begin(docs, prefs, now), true);
    final restarted = OrphanDryRunReporter();
    expect(await restarted.begin(docs, prefs, now), true);
    final report = await scan();
    await restarted.finish(docs, prefs, now, report, interrupted: false, emit: (out) async {
      expect(out['prior_interrupted'], true);
    });
    await File('${docs.path}/${OrphanDryRunReporter.filename}').delete();
    expect(await OrphanDryRunReporter().begin(docs, prefs, now), false);
  });

  test('build switch selects report admission without touching protected files', () async {
    final reporter = OrphanDryRunReporter();
    expect(await reporter.begin(docs, prefs, now, allowed: false), false);
    expect(prefs.getKeys(), isEmpty);
    expect(await reporter.begin(docs, prefs, now), OrphanDryRunReporter.enabled);
    expect(await docs.list().isEmpty, true);
    if (!OrphanDryRunReporter.enabled) {
      final c = await captureRecordingCensus(
          documents: docs.path, phoneSeconds: secs, memoryBuckets: {}, dryRunObservation: (at: now, reclaimOff: false));
      expect(c.dryRun, isNull);
    }
  });

  test('oldest 2000 are considered and a non-file sidecar excludes its candidate', () async {
    for (var i = 0; i < 2001; i++) {
      final file = await write(name(past + i), 'x');
      await file.setLastModified(old.add(Duration(seconds: i)));
    }
    await Directory('${docs.path}/${name(past)}.geolocation.json').create();
    final report = await scan();
    final reasons = report['file_predicate'] as Map;
    expect(reasons['pass_cap']['files'], 1);
    expect(reasons['sidecar_type']['files'], 1);
    expect(reasons['candidate']['files'], 1999);
  });
}
