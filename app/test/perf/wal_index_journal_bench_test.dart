// Cost of one index save, whole-snapshot against journal, and the switch-on / switch-off round trip on a
// copy of a real index. Both are skipped unless asked for, so the hermetic suite never runs them:
//
//   OMI_WAL_INDEX_BENCH=1 flutter test test/perf/wal_index_journal_bench_test.dart
//   OMI_WAL_INDEX_COPY=/folder/with/wals.json flutter test test/perf/wal_index_journal_bench_test.dart
//
// The copy is read from the folder given and worked on in a temporary folder; it is never written to, and
// nothing from it is printed but counts.
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:omi/utils/wal_index_journal.dart';
import 'package:omi/utils/wal_index_save_meter.dart';
import 'package:omi/utils/wal_index_worker.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// A row of about 1.4 KB, the size of a pendant file's row on a phone in use.
Map<String, dynamic> _row(int n, {int retry = 0}) {
  final id = n.toRadixString(16).padLeft(32, '0');
  return (Wal(
          timerStart: 1700000000 + n * 15,
          codec: BleAudioCodec.opus,
          seconds: 15,
          totalFrames: 750,
          status: WalStatus.synced,
          storage: WalStorage.disk,
          device: '0AF24383-0000-0000-0000-${n.toRadixString(16).padLeft(12, '0')}',
          deviceModel: 'Omi DevKit 2',
          ownerUid: 'owner-${'u' * 22}',
          conversationId: 'conversation-${'c' * 24}',
          recordingSessionId: 'session-${'s' * 28}',
          jobId: 'job-${'j' * 32}',
          filePath: LiveWalReceipt.uniqueName('audio_0af2438300000000000000000000_opus_16000_1_fs160_$n.bin', id),
          liveFileWriteId: id,
          capturedOnDeviceOnly: false)
        ..fileSha256 = 'f' * 64
        ..captureRoot = 'root-${'r' * 40}'
        ..retryCount = retry
        ..syncedAt = 1700000000 + n)
      .toJson();
}

String _canonical(Object? row) => jsonEncode(Wal.fromJson(Map<String, dynamic>.from(row as Map)).toJson());
String _identity(Object? row) => '${(row as Map)['timer_start']}|${row['file_path']}';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory dir;
  final writes = <Map<String, Object?>>[];
  File file(String name) => File('${dir.path}/$name');

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    dir = await Directory.systemTemp.createTemp('wal_bench_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), (_) async => dir.path);
    await WalFileManager.init();
    WalFileManager.liveWalReceiptMaintenanceDelay = const Duration(days: 1);
    writes.clear();
    WalIndexSaveMeter.sinkForTesting = (type, fields) {
      if (type == 'wal_index_save') writes.add(fields);
    };
  });
  tearDown(() async {
    WalIndexSaveMeter.sinkForTesting = null;
    WalFileManager.cancelLiveWalReceiptMaintenanceForTesting();
    await dir.delete(recursive: true);
  });

  String ms(Iterable<Map<String, Object?>> saves, String field) {
    final values = [for (final save in saves) save[field] as num]..sort();
    return values.isEmpty ? '-' : '${values[values.length ~/ 2]}';
  }

  test('time and bytes per save: whole snapshot against journal', () async {
    final lines = <String>[
      '| rows | index size | path | median wait per save | median write | bytes written per save |',
      '|---|---|---|---|---|---|',
    ];
    for (final count in [1000, 10000, 25000]) {
      for (final (label, journal, projections) in [
        ('whole snapshot (today)', false, true),
        ('journal', true, true),
        ('journal, no custody projection', true, false),
      ]) {
        for (final name in ['wals.json', 'wals_backup.json', 'wals.journal']) {
          if (file(name).existsSync()) file(name).deleteSync();
        }
        await file('wals.json')
            .writeAsString(jsonEncode({'version': 1, 'timestamp': 1, 'wals': List.generate(count, _row)}), flush: true);
        final size = await file('wals.json').length();
        final worker = projections
            ? await WalFileManager.createIndexWorker(seedFromDisk: true)
            : await WalIndexWorker.start(file('wals.json').path, seedFromDisk: true);
        // Warm-up: the first saves of a process pay for seeding, adoption and the start-up checkpoint.
        for (var i = 0; i < 3; i++) {
          await worker.apply({i: _row(i, retry: 1)}, [], journal: journal);
        }
        await worker.apply({}, [], journal: journal);
        writes.clear();
        for (var i = 0; i < 30; i++) {
          // One row changes and one new row arrives, as when a file is sealed and another is uploaded.
          await worker.apply({i + 10: _row(i + 10, retry: 2), count + i: _row(count + i)}, [], journal: journal);
        }
        final saves = writes.where((w) => w['kind'] == (journal ? 'append' : 'snapshot')).toList();
        expect(saves, hasLength(30));
        lines.add('| $count | ${(size / 1e6).toStringAsFixed(1)} MB | $label | ${ms(saves, 'wait_ms')} ms '
            '| ${ms(saves, 'write_ms')} ms | ${ms(saves, 'bytes')} |');
        worker.close();
      }
    }
    // ignore: avoid_print
    print('\n${lines.join('\n')}\n');
  }, skip: Platform.environment['OMI_WAL_INDEX_BENCH'] == null, timeout: const Timeout(Duration(minutes: 10)));

  test('a copy of a real index: on, a few thousand changes, checkpoint, restart, off', () async {
    final source = Directory(Platform.environment['OMI_WAL_INDEX_COPY']!);
    for (final name in ['wals.json', 'wals_backup.json']) {
      final original = File('${source.path}/$name');
      if (original.existsSync()) await original.copy(file(name).path);
    }
    final report = <String>[];
    Map<String, int> statuses(Iterable<Object?> rows) {
      final counts = <String, int>{};
      for (final row in rows) {
        counts.update('${(row as Map)['status']}', (n) => n + 1, ifAbsent: () => 1);
      }
      return counts;
    }

    // 1. Today's reading of the file, independent of the loader: the `wals` list, row by row.
    final rawRows = (jsonDecode(await file('wals.json').readAsString()) as Map)['wals'] as List;
    final before = [for (final row in rawRows) _canonical(row)];
    report.add('rows before: ${rawRows.length} ${statuses(rawRows)}');
    expect({for (final row in rawRows) _identity(row)}, hasLength(rawRows.length), reason: 'row identities are unique');

    // 2. The loader gives the same rows, with positions as tokens.
    var loaded = await WalFileManager.loadIndexedWals();
    expect([for (final wal in loaded) _canonical(wal.toJson())], before);
    expect(loaded.last.loadedIndexToken, loaded.length - 1);
    final model = {for (final wal in loaded) wal.loadedIndexToken!: wal.toJson()};
    final untouched = {for (final token in model.keys) token};

    // 3. Experiment on: the snapshot is adopted as it is.
    final snapshotBytes = await file('wals.json').readAsBytes();
    var worker = await WalFileManager.createIndexWorker(seedFromDisk: true);
    var next = loaded.length;
    Future<void> change(int step, {required bool journal}) async {
      // An existing row changes state, a new row arrives, and now and then an old row is removed.
      final token = (step * 7919) % loaded.length;
      final changed = <int, Map<String, dynamic>>{};
      final removed = <int>[];
      if (model.containsKey(token)) {
        final row = Map<String, dynamic>.from(model[token]!)
          ..['retry_count'] = step
          ..['status'] = step.isEven ? 'synced' : 'miss';
        changed[token] = model[token] = Wal.fromJson(row).toJson();
        untouched.remove(token);
      }
      changed[next] = model[next] = _row(900000 + step);
      next++;
      if (step % 10 == 0) {
        final gone = (step * 104729) % loaded.length;
        if (model.remove(gone) != null) {
          removed.add(gone);
          untouched.remove(gone);
        }
      }
      await worker.apply(changed, removed, journal: journal);
    }

    await change(1, journal: true);
    expect(await file('wals.json').readAsBytes(), snapshotBytes, reason: 'switching on does not rewrite the index');
    for (var step = 2; step <= 3000; step++) {
      await change(step, journal: true);
    }
    final kinds = <String, int>{};
    for (final write in writes) {
      kinds.update(write['kind'] as String, (n) => n + 1, ifAbsent: () => 1);
    }
    report.add('writes with the experiment on: $kinds');
    report.add('median append: wait ${ms(writes.where((w) => w['kind'] == 'append'), 'wait_ms')} ms, '
        'write ${ms(writes.where((w) => w['kind'] == 'append'), 'write_ms')} ms, '
        '${ms(writes.where((w) => w['kind'] == 'append'), 'bytes')} bytes; '
        'checkpoint ${ms(writes.where((w) => w['kind'] == 'checkpoint'), 'write_ms')} ms');
    expect(kinds['checkpoint'], greaterThanOrEqualTo(2), reason: 'start-up checkpoint and the 2,000-record cap');
    worker.close();

    // 4. A new process reads snapshot plus journal: every row, same tokens.
    List<String> expected() => [for (final token in model.keys.toList()..sort()) _canonical(model[token])];
    loaded = await WalFileManager.loadIndexedWals();
    expect(loaded.map((wal) => wal.loadedIndexToken), model.keys.toList()..sort());
    expect([for (final wal in loaded) _canonical(wal.toJson())], expected());
    final journalScan = scanWalJournal(await file('wals.journal').readAsBytes());
    report.add('after restart: ${loaded.length} rows; journal held ${journalScan.records.length} records, '
        '${journalScan.validLength} bytes');

    // 5. Experiment off: the next save writes the whole index and removes the journal.
    worker = await WalFileManager.createIndexWorker(seedFromDisk: true);
    writes.clear();
    await change(3001, journal: false);
    worker.close();
    expect(file('wals.journal').existsSync(), isFalse);
    report.add('whole-snapshot save on this index: wait ${ms(writes, 'wait_ms')} ms, ${ms(writes, 'bytes')} bytes');

    // 6. Read the result the way a build without the journal does.
    final envelope = jsonDecode(await file('wals.json').readAsString()) as Map<String, dynamic>;
    expect(envelope.keys, ['version', 'timestamp', 'wals']);
    final after = envelope['wals'] as List;
    expect([for (final row in after) _canonical(row)], expected(), reason: 'no row lost, added or altered');
    expect({for (final row in after) _identity(row)}, hasLength(after.length), reason: 'no row duplicated');
    final afterByIdentity = {for (final row in after) _identity(row): _canonical(row)};
    var same = 0;
    for (final token in untouched) {
      expect(afterByIdentity[_identity(rawRows[token])], before[token], reason: 'an untouched row changed');
      same++;
    }
    report.add('rows after: ${after.length} ${statuses(after)}; $same untouched rows identical field for field, '
        '${rawRows.length - same} changed or removed on purpose, ${after.length - (model.keys.where((t) => t < rawRows.length).length)} added');
    // ignore: avoid_print
    print('\n${report.join('\n')}\n');
  }, skip: Platform.environment['OMI_WAL_INDEX_COPY'] == null, timeout: const Timeout(Duration(minutes: 20)));
}
