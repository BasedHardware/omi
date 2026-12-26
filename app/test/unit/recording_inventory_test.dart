import 'dart:convert';
import 'dart:io';
import 'dart:isolate';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/recording_inventory.dart';

Future<FileStat> _addReferenceAfterListing(File file) async {
  await File('${file.parent.path}/wals_backup.json').writeAsString('{"wals":[]}');
  return file.stat();
}

Future<FileStat> _workerStat(File file) async {
  if (Isolate.current.debugName != 'recording_census') throw StateError('wrong isolate');
  return file.stat();
}

Future<FileStat> _fixtureStat(File file) async {
  if (file.path.endsWith('/denied')) throw const FileSystemException('stat denied');
  if (file.path.endsWith('/vanished')) await file.delete();
  return file.stat();
}

void main() {
  late Directory dir;
  const now = 1794744000;
  Map<String, Object?> row(String file, {int time = now, String status = 'miss'}) => {
        'file_path': file,
        'timer_start': time,
        'status': status,
        'storage': 'disk',
        'codec': 'opus_fs320',
        'total_frames': 100,
        'seconds': 2,
        'storage_total_bytes': 3,
        'owner_uid': 'private-owner',
        'transcript': 'private-content',
        'title': 'private-content',
      };
  Future<File> file(String name, List<int> bytes) => File('${dir.path}/$name').writeAsBytes(bytes);
  Future<File> json(String name, Object value) => File('${dir.path}/$name').writeAsString(jsonEncode(value));
  setUp(() async {
    dir = await Directory.systemTemp.createTemp('read-only-recording-inventory');
  });
  tearDown(() async {
    await dir.delete(recursive: true);
  });

  test('CV1 legacy receipts are readable and protect audio, malformed receipts block orphan cleanup', () async {
    final ring = await Directory('${dir.path}/pendant_ring_custody').create();
    const device = '00000000-0000-0000-0000-000000000001';
    final receipts = <Object>[];
    final body = {'version': 1, 'device': device, 'owner': 'a' * 28, 'receipts': receipts};
    final target = File('${ring.path}/legacy_receipts_$device.json');
    Future<RecordingOrphanCensus> scan() async {
      await target.writeAsString(jsonEncode(body));
      return captureRecordingCensus(documents: dir.path, phoneSeconds: now, memoryBuckets: {'active': []});
    }

    expect((await scan()).complete, isTrue);
    expect(await target.length(), 114);
    await file('audio_private-held.bin', [1, 2, 3]);
    receipts.add({
      'file': 'audio_private-held.bin',
      'bytes': 3,
      'frames': 1,
      'sha256': 'a' * 64,
      'created': 1,
      'start': 0,
      'count': 1,
      'fps': base64Encode(List.filled(16, 0)),
    });
    final census = await scan();
    expect(census.complete, isTrue);
    expect(census.orphans, isEmpty);
    receipts.add({'file': 'unknown.bin'});
    expect((await scan()).complete, isFalse);
  });

  test('census finds orphan, missing row, retired bucket and journals without modifying files', () async {
    await file('audio_private-active.bin', [1, 2, 3]);
    await file('audio_private-retired.bin', [1, 2, 3, 4]);
    await file('audio_private-orphan.bin', [1, 2, 3, 4, 5]);
    await file('audio_private-journal.bin', [1, 2]);
    await json('wals.json', {
      'wals': [row('audio_private-active.bin'), row('audio_private-missing.bin', time: 0)]
    });
    await json('wals_backup.json', {
      'wals': [row('audio_private-retired.bin', time: now + 86401)]
    });
    await json('audio_private-journal.bin.batch-journal', row('audio_private-journal.bin', time: 51));
    await json('omibatch_owners.json', {'audio_private-active.bin': 'private-owner'});
    await json('boot_stages.json', [
      {'stage': 'quarantine:wals.json', 'state': 'invalid_entry', 'at_ms': 123}
    ]);
    final before = <String, (List<int>, DateTime)>{};
    await for (final entry in dir.list()) {
      if (entry is File) before[entry.path] = (await entry.readAsBytes(), (await entry.stat()).modified);
    }
    final result = await captureRecordingInventory(
        documents: dir.path,
        phoneSeconds: now,
        currentOwner: 'private-owner',
        freeBytes: 123456,
        memoryBuckets: {
          'retired': [
            const RecordingInventoryRow(
                status: 'miss',
                captureSeconds: now + 86401,
                audioSeconds: 2,
                indexBytes: 4,
                disk: true,
                filePath: 'audio_private-retired.bin',
                owner: 'private-other-owner')
          ]
        });
    final directory = (result['directories'] as List).single as Map;
    expect(directory['audio_files'], 4);
    expect(directory['audio_bytes'], 14);
    expect(directory['referenced_audio_files'], 3);
    expect(directory['unreferenced_audio_files'], 1);
    expect(directory['unreferenced_audio_bytes'], 5);
    final buckets = result['buckets'] as Map;
    expect(buckets['main_index']['rows'], 2);
    expect(buckets['main_index']['rows_with_missing_file'], 1);
    expect(buckets['main_index']['by_capture_time'], {'plausible': 1, 'zero': 1});
    expect(buckets['retired']['by_capture_time'], {'future': 1});
    expect(buckets['retired']['by_owner_class'], {'foreign': 1});
    expect(buckets['batch_journal']['by_capture_time'], {'before_2024': 1});
    expect(result['free_disk_bytes'], 123456);
    expect(result['last_recorded_loader_or_recovery'],
        {'category': 'index_quarantine', 'result': 'invalid_entry', 'at_ms': 123});
    expect(result['orphan_census_complete'], true);
    expect(jsonEncode(result), isNot(contains('private')));
    expect(jsonEncode(result), isNot(contains('file_path')));
    expect(directory['oldest_creation_ms'], null);
    for (final entry in before.entries) {
      expect(await File(entry.key).readAsBytes(), entry.value.$1);
      expect((await File(entry.key).stat()).modified, entry.value.$2);
    }
    expect((await dir.list().toList()).length, before.length);
  });
  test('receipt sidecars fence references without appearing in exported index sources', () async {
    final receiptDirectory = LiveWalReceipt.directory(dir);
    await receiptDirectory.create();
    final id = List.filled(32, 'a').join();
    await File('${receiptDirectory.path}/audio_device_wr${id}_1.bin.json').writeAsString('{}');

    final result = await captureRecordingInventory(documents: dir.path, phoneSeconds: now, memoryBuckets: {});

    final indexFiles = result['index_files'] as List;
    expect(indexFiles.where((item) => (item as Map)['kind'] == 'live_receipt'), isEmpty);
    expect((result['buckets'] as Map).containsKey('live_receipt'), isFalse);
    expect(result['receipt_scan_errors'], 1);
  });
  test('a failed stat on an active index cannot establish a sole account', () async {
    await json('wals.json', {
      'wals': [row('audio_private-held.bin')]
    });
    final census = await captureRecordingCensus(
        documents: dir.path,
        phoneSeconds: now,
        currentOwner: 'another-owner',
        memoryBuckets: {'active': []},
        statForTesting: (_) async => throw const FileSystemException('stat denied'));
    expect(census.summary['file_stat_errors'], 1);
    expect(census.noOtherAccount, isFalse);
  });

  test('a readable owner in a damaged archive still counts', () async {
    await json('wals.json.corrupt-123', {
      'wals': [row('audio_private-held.bin')]
    });
    await file('wals.json.corrupt-456', [0xff]);
    final census = await captureRecordingCensus(
        documents: dir.path, phoneSeconds: now, currentOwner: 'another-owner', memoryBuckets: {'active': []});
    expect(census.complete, isFalse);
    expect(census.noOtherAccount, isFalse);
  });

  test('quarantine, legacy preferences and malformed indexes stay read-only and explicitly incomplete', () async {
    await file('audio_private-legacy.bin', [9]);
    await json('wals.json.corrupt-123', {
      'wals': [row('audio_private-missing.bin', time: -5)]
    });
    await File('${dir.path}/wals.json').writeAsString('{invalid');
    final result = await captureRecordingInventory(
        documents: dir.path,
        phoneSeconds: now,
        memoryBuckets: {},
        legacyFiles: ['${dir.path}/audio_private-legacy.bin'],
        legacyJobs: jsonEncode({'audio_private-missing.bin': 'private-job'}),
        corruptLegacyJobs: '{invalid');
    expect((result['buckets'] as Map)['quarantine_index']['rows'], 1);
    expect((result['buckets'] as Map)['legacy_preference_files']['rows'], 1);
    expect(result['unreadable_metadata_files'], 2);
    expect(result['orphan_census_complete'], false);
    expect(await File('${dir.path}/wals.json').readAsString(), '{invalid');
    expect(await File('${dir.path}/wals.json.corrupt-123').exists(), true);
    expect(jsonEncode(result), isNot(contains('private')));
  });
  for (final bounded in [false, true]) {
    test('new same-tick reference during listing breaks the source fence, bounded=$bounded', () async {
      await file('audio_fixture.bin', [1]);
      final census = await captureRecordingCensus(
          documents: dir.path,
          phoneSeconds: now,
          memoryBuckets: {'active': []},
          bounded: bounded,
          statForTesting: _addReferenceAfterListing);
      expect(census.sourcesUnchanged(), isFalse);
    });
  }
  test('large 16000-row index decode and summaries run off UI with no fallback', () async {
    await json('wals.json', {'wals': List.generate(16000, (i) => row('audio_private-$i.bin'))});
    final census = await captureRecordingCensus(
        documents: dir.path, phoneSeconds: now, memoryBuckets: {}, bounded: true, statForTesting: _workerStat);
    final result = census.summary;
    expect((result['buckets'] as Map)['main_index']['rows'], 16000);
    expect((result['buckets'] as Map)['main_index']['rows_with_missing_file'], 16000);
    expect(result['file_stat_errors'], 0);
  });
  test('streamed and legacy walks preserve all observations across batches and failures', () async {
    await Future.wait(List.generate(139, (i) => file('audio_fixture_${now - i}.bin', [1, 0, 0, 0, i])));
    await file('historical.raw', [1]);
    await file('denied', []);
    await file('wals_backup.json', [0xff]);
    await json('wals.json', {
      'wals': [row('historical.raw')]
    });
    await Link('${dir.path}/alias').create('${dir.path}/historical.raw');
    final ring = await Directory('${dir.path}/pendant_ring_custody').create();
    await File('${ring.path}/receipt.json').writeAsString('{}');
    await Directory('${ring.path}/nested').create();
    Future<RecordingOrphanCensus> scan(bool bounded) async {
      await file('vanished', []);
      return captureRecordingCensus(
          documents: dir.path,
          phoneSeconds: now,
          currentOwner: 'private-owner',
          memoryBuckets: {'active': []},
          bounded: bounded,
          statForTesting: _fixtureStat);
    }

    final legacy = await scan(false), bounded = await scan(true);
    Map<String, Object?> comparable(RecordingOrphanCensus census) => {...census.summary}
      ..remove('started_at_ms')
      ..remove('completed_at_ms');
    expect(comparable(bounded), comparable(legacy));
    final root = (bounded.summary['directories'] as List).single as Map;
    expect(root['regular_files_seen'], 142);
    expect(root['unreferenced_audio_files'], 139);
    expect(root['unreferenced_audio_bytes'], 695);
    expect(bounded.summary['file_stat_errors'], 2);
    expect(bounded.summary['symlinks_skipped'], 2);
    expect(bounded.complete, isFalse);
    List<Object?> identities(RecordingOrphanCensus census) => [
          for (final f in census.orphans)
            [f.filePath, f.bytes, f.modifiedUs, f.changedUs, f.classification, f.frames, f.clockRun]
        ];
    expect(identities(bounded), identities(legacy));
    expect(bounded.sourcesUnchanged(), isFalse);
    expect(legacy.sourcesUnchanged(), isFalse);
  });
  test('both walks produce interchangeable framing caches across multiple batches', () async {
    const count = 131;
    for (var i = 0; i < count; i++) {
      await file('audio_device_opus_16000_1_fs160_${now - i}.bin', i.isEven ? [1, 0, 0, 0, 17] : [5, 0, 0, 0, 17]);
    }
    await json('wals.json', {
      'wals': [row('missing.bin')]
    });
    Future<RecordingOrphanCensus> scan(bool bounded, OrphanAudioFrameCache cache) => captureRecordingCensus(
        documents: dir.path,
        phoneSeconds: now,
        memoryBuckets: {'active': []},
        currentOwner: 'private-owner',
        bounded: bounded,
        frameCache: cache);
    final old = await scan(false, const OrphanAudioFrameCache.empty());
    final fresh = await scan(true, const OrphanAudioFrameCache.empty());
    expect(old.complete && fresh.complete, isTrue);
    for (final results in [(old, fresh), (await scan(true, old.frameCache), await scan(false, fresh.frameCache))]) {
      expect(results.$1.summary['orphan_classification'], results.$2.summary['orphan_classification']);
      expect([for (final f in results.$1.orphans) (f.filePath, f.classification, f.frames, f.info?.timerStart)],
          [for (final f in results.$2.orphans) (f.filePath, f.classification, f.frames, f.info?.timerStart)]);
    }
    final cached = await scan(true, old.frameCache);
    expect((cached.summary['orphan_classification'] as Map)['frame_cache_hits'], count);
  });

  test('referenced historical filename is not declared missing by the audio-name filter', () async {
    await file('historical-recording.raw', [1, 2]);
    await json('wals.json', {
      'wals': [row('historical-recording.raw')]
    });
    final result = await captureRecordingInventory(documents: dir.path, phoneSeconds: now, memoryBuckets: {});
    expect((result['buckets'] as Map)['main_index']['rows_with_missing_file'], 0);
    expect(result['unique_missing_file_references'], 0);
  });
  test('malformed rows and absent disk references cannot assert a complete orphan census', () async {
    await file('audio_private-orphan.bin', [1]);
    await json('wals.json', {
      'wals': [
        'private-malformed-row',
        {...row('ignored'), 'file_path': null}
      ]
    });
    final result = await captureRecordingInventory(documents: dir.path, phoneSeconds: now, memoryBuckets: {});
    expect(result['invalid_minimum_schema_rows'], 2);
    expect(result['rows_without_file_reference'], 1);
    expect(result['orphan_census_complete'], false);
    expect(jsonEncode(result), isNot(contains('private')));
  });
  test('directory walk stats every file across parallel batches, preserving counts and bytes', () async {
    // More files than one stat batch, plus a partial final batch.
    const count = 64 * 3 + 7;
    for (var i = 0; i < count; i++) {
      await file('audio_private-$i.bin', List.filled(i % 5 + 1, 0));
    }
    await json('wals.json', {
      'wals': [row('audio_private-0.bin'), row('audio_private-1.bin')]
    });
    final result = await captureRecordingInventory(documents: dir.path, phoneSeconds: now, memoryBuckets: {});
    final documents = (result['directories'] as List).single as Map;
    expect(documents['audio_files'], count);
    expect(documents['regular_files_seen'], count + 1);
    expect(documents['referenced_audio_files'], 2);
    expect(documents['unreferenced_audio_files'], count - 2);
    expect(documents['audio_bytes'], List.generate(count, (i) => i % 5 + 1).fold<int>(0, (a, b) => a + b));
    expect(result['file_stat_errors'], 0);
    expect((result['buckets'] as Map)['main_index']['rows_with_missing_file'], 0);
  });
}
