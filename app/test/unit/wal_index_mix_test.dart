// The daily census counts the main WAL index by row class and counts exact copies of old synced rows.
// Counts only: the census never rewrites the index, and no path, owner or row content leaves the report.
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/services/wals/orphan_dry_run_report.dart';
import 'package:omi/services/wals/recording_inventory.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory docs;
  final now = DateTime.utc(2029, 1, 1);
  final secs = now.millisecondsSinceEpoch ~/ 1000;
  final old = secs - 100 * 86400, recent = secs - 2 * 86400;

  Map<String, Object?> row(String file,
          {String status = 'synced',
          int? syncedAt,
          int? start,
          String owner = 'secret-owner',
          String storage = 'disk'}) =>
      {
        'timer_start': start ?? old,
        'codec': 'opus',
        'status': status,
        'storage': storage,
        'hold_for_user': false,
        'on_device_only': false,
        'file_path': file,
        'owner_uid': owner,
        'job_id': null,
        'synced_at': syncedAt ?? old + 60,
      };

  setUp(() async => docs = await Directory.systemTemp.createTemp('wal-index-mix-private'));
  tearDown(() => docs.delete(recursive: true));

  test('counts each row class once and only exact old synced copies with audio as extra', () async {
    for (final file in ['audio_dup.bin', 'audio_variant.bin', 'audio_live.bin', 'audio_single.bin']) {
      await File('${docs.path}/$file').writeAsString('a');
    }
    final dup = row('audio_dup.bin');
    final rows = [
      dup, dup, dup, // two extra copies, audio present
      row('audio_gone.bin'), row('audio_gone.bin'), // one extra copy, audio missing
      row('audio_variant.bin'), row('audio_variant.bin', syncedAt: old + 61), // same path, different content
      row('audio_live.bin'), row('audio_live.bin'), row('audio_live.bin', status: 'miss'), // path shared with pending
      row('audio_single.bin'),
      row('audio_recent.bin', syncedAt: recent),
      row('audio_unconfirmed.bin', syncedAt: 0),
      row('audio_pending.bin', status: 'miss'),
      {...row('audio_held.bin'), 'hold_for_user': true},
      {...row('audio_job.bin'), 'job_id': 'job-1'},
      {...row('audio_copy.bin'), 'playback_copy': true},
      row('custody_empty_1.ring-empty'),
      row('', storage: 'disk'), // a disk row with no path fails the census's minimum schema
      row('audio_mem.bin', storage: 'mem'),
      {'codec': 'opus'},
    ];
    final main = jsonEncode({'version': 1, 'timestamp': 1, 'wals': rows});
    await File('${docs.path}/wals.json').writeAsString(main);

    final census = await captureRecordingCensus(
        documents: docs.path,
        currentOwner: 'secret-owner',
        memoryBuckets: {'active': []},
        phoneSeconds: secs,
        dryRunObservation: (at: now, reclaimOff: false));
    final mix = census.dryRun!['wal_index_mix'] as Map;
    final classes = mix['by_class'] as Map;
    int rowsOf(String kind) => (classes[kind] as Map)['rows'] as int;

    expect(mix['rows'], rows.length);
    expect(mix['encoded_bytes'], rows.fold<int>(0, (sum, r) => sum + utf8.encode(jsonEncode(r)).length + 1));
    expect(rowsOf('synced_old'), 10);
    expect(rowsOf('pending'), 2);
    expect(rowsOf('synced_recent'), 1);
    expect(rowsOf('synced_unconfirmed'), 1);
    expect(rowsOf('protected'), 2);
    expect(rowsOf('playback_copy'), 1);
    expect(rowsOf('empty_ring_marker'), 1);
    expect(rowsOf('not_disk'), 1);
    expect(rowsOf('invalid'), 2);
    expect(census.summary['invalid_minimum_schema_rows'], 2, reason: 'one validity rule for both counts');
    expect(mix['duplicate_groups'], 1);
    expect(mix['duplicate_extra_rows'], 2);
    expect(mix['duplicate_extra_bytes'], 2 * (utf8.encode(jsonEncode(dup)).length + 1));
    expect(mix['duplicate_file_missing_rows'], 1);
    expect(mix['same_path_variant_rows'], 4);

    expect(await File('${docs.path}/wals.json').readAsString(), main, reason: 'the census never rewrites the index');
    final report = jsonEncode(census.dryRun);
    for (final secret in ['audio_dup', 'secret-owner', 'job-1']) {
      expect(report, isNot(contains(secret)));
    }
    final event = OrphanDryRunReporter.indexMixEventFor(census.dryRun!)!;
    expect(event.wireName, 'WAL Index Mix');
    expect(event.properties['duplicate_extra_rows'], 2);
    expect(event.properties.values.every((v) => v is int || v is bool), true);
  });

  test('finish emits one WAL Index Mix per written report, complete or incomplete', () async {
    await File('${docs.path}/audio_a.bin').writeAsString('a');
    await File('${docs.path}/wals.json').writeAsString(jsonEncode({
      'wals': [row('audio_a.bin'), row('audio_a.bin')]
    }));
    SharedPreferences.setMockInitialValues({});
    final prefs = await SharedPreferences.getInstance();
    final counts = (await captureRecordingCensus(
            documents: docs.path,
            currentOwner: 'secret-owner',
            memoryBuckets: {'active': []},
            phoneSeconds: secs,
            dryRunObservation: (at: now, reclaimOff: false)))
        .dryRun!;
    final mixes = <WalIndexMix>[];
    var dryRuns = 0;
    for (final (complete, at) in [(false, now), (true, now.add(const Duration(hours: 7)))]) {
      final reporter = OrphanDryRunReporter();
      expect(await reporter.begin(docs, prefs, at, allowed: true), isTrue);
      await reporter.finish(docs, prefs, at, {...counts, 'census_complete': complete},
          interrupted: false, emit: (_) async => dryRuns++, emitIndexMix: mixes.add);
    }
    expect(mixes.map((m) => m.censusComplete), [false, true]);
    expect(mixes.every((m) => m.duplicateExtraRows == 1), isTrue);
    expect(dryRuns, 1, reason: 'only the clean census emits the dry-run event');
  });

  test('no mix without the dry-run audit', () async {
    await File('${docs.path}/wals.json').writeAsString(jsonEncode({
      'wals': [row('audio_a.bin')]
    }));
    final census =
        await captureRecordingCensus(documents: docs.path, memoryBuckets: {'active': []}, phoneSeconds: secs);
    expect(census.dryRun, isNull);
  });
}
