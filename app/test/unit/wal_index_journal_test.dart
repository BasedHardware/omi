// The append-only journal of the recorded-audio index (`wal_index_journal`): format, switching on and off,
// every crash point of a commit and of a checkpoint, a full disk, and equality with the snapshot-only path.
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/reliability_experiments.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:omi/utils/wal_index_journal.dart';
import 'package:omi/utils/wal_index_save_meter.dart';
import 'package:omi/utils/wal_index_worker.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

Wal _wal(int n, {WalStatus status = WalStatus.synced, int retry = 0}) => Wal(
    timerStart: 1700000000 + n,
    codec: BleAudioCodec.opus,
    seconds: 15,
    storage: WalStorage.disk,
    status: status,
    filePath: 'audio_$n.bin')
  ..retryCount = retry;

Map<String, dynamic> _row(int n, {WalStatus status = WalStatus.synced, int retry = 0}) =>
    _wal(n, status: status, retry: retry).toJson();

String _canonical(Object? row) => jsonEncode(Wal.fromJson(Map<String, dynamic>.from(row as Map)).toJson());

/// The index as every build before the journal wrote it.
String _snapshot(Iterable<Map<String, dynamic>> rows, {int timestamp = 1}) =>
    jsonEncode({'version': 1, 'timestamp': timestamp, 'wals': rows.toList()});

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory dir;
  final writes = <Map<String, Object?>>[];

  Future<void> use(Directory target) async {
    dir = target;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), (_) async => target.path);
    await WalFileManager.init();
  }

  File main() => File('${dir.path}/wals.json');
  File backup() => File('${dir.path}/wals_backup.json');
  File journal() => File('${dir.path}/wals.journal');

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    writes.clear();
    WalIndexSaveMeter.sinkForTesting = (type, fields) {
      if (type == 'wal_index_save') writes.add(fields);
    };
    await use(await Directory.systemTemp.createTemp('wal_journal_'));
  });
  tearDown(() async {
    WalIndexSaveMeter.sinkForTesting = null;
    ReliabilityExperiments.overrideForTesting(null);
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), null);
  });

  /// Rows by token, as the loader hands them to the index owner.
  Future<Map<int, Map<String, dynamic>>> load() async {
    final loaded = await WalFileManager.loadIndexedWals();
    return {for (final wal in loaded) wal.loadedIndexToken!: wal.toJson()};
  }

  Future<List<String>> loadedRows() async =>
      [for (final wal in await WalFileManager.loadIndexedWals()) _canonical(wal.toJson())];
  List<String> rowsOf(Map<int, Map<String, dynamic>> model) =>
      [for (final token in model.keys.toList()..sort()) _canonical(model[token])];

  Future<WalIndexWorker> start({bool seed = true, int maxRecords = 2000, String? fault, bool publish = false}) async {
    final worker = await WalIndexWorker.start(main().path,
        seedFromDisk: seed, journalMaxRecords: maxRecords, faultForTesting: fault, publishProjections: publish);
    addTearDown(worker.close);
    return worker;
  }

  test('a journal cannot attach to a different snapshot of the same size, time and row count', () async {
    await main().writeAsString(_snapshot([_row(1)]));
    final worker = await start();
    await worker.apply({0: _row(1, retry: 8)}, [], journal: true);
    final originalLength = await main().length();
    await main().writeAsString(_snapshot([_row(2)]));
    expect(await main().length(), originalLength);
    expect(await loadedRows(), rowsOf({0: _row(2)}));
  });

  test('a failed checkpoint backup preserves the last acknowledged edit when the primary is lost', () async {
    final base = _snapshot([_row(1)]);
    await main().writeAsString(base);
    await backup().writeAsString(base);
    final worker = await start(maxRecords: 1, fault: 'fail:backup_write');
    await worker.apply({0: _row(1, retry: 6)}, [], journal: true);
    await worker.project(); // Wait for the pending checkpoint.
    worker.close();
    await main().delete();
    expect(await loadedRows(), rowsOf({0: _row(1, retry: 6)}));
  });

  group('overlapping recording writers', () {
    for (final journalMode in [false, true]) {
      for (final foregroundFirst in [false, true]) {
        test('journal=$journalMode foregroundFirst=$foregroundFirst preserves rows and disjoint fields', () async {
          final base = _row(1);
          await main().writeAsString(_snapshot([base]));
          final fg = await start();
          final bg = await start();
          final fgRow = {...base, 'conversation_id': 'foreground'};
          final bgRow = {
            ...base,
            'on_device_conversation': {'id': 'background'}
          };
          final capture = _row(2), transcription = _row(3);
          Future<void> captureWrite() =>
              fg.apply({0: fgRow, 1: capture}, [], journal: journalMode, original: {0: base, 1: null});
          Future<void> resultWrite() =>
              bg.apply({0: bgRow, 1: transcription}, [], journal: journalMode, original: {0: base, 1: null});
          await Future.wait(foregroundFirst ? [captureWrite(), resultWrite()] : [resultWrite(), captureWrite()]);
          // Both new recordings used token 1 before the writes. Later changes
          // must still reach the right recording even after the namespace diverges.
          await fg.apply(
              {
                1: {...capture, 'retry_count': 7}
              },
              [],
              journal: journalMode,
              original: {1: capture});
          await bg.apply({}, [1], journal: journalMode, original: {1: transcription});
          final read = await load();
          expect(read.values.map((r) => r['file_path']), ['audio_1.bin', 'audio_2.bin']);
          expect(read.values.first['conversation_id'], 'foreground');
          expect(read.values.first['on_device_conversation'], {'id': 'background'});
          expect(read.values.last['retry_count'], 7);
        });
      }
    }

    test('same-field conflict rejects the whole delta and repeated stale retries preserve the durable result',
        () async {
      final base = _row(1);
      await main().writeAsString(_snapshot([base]));
      final first = await start(), second = await start();
      await first.apply({
        0: {...base, 'conversation_id': 'saved'}
      }, [], original: {
        0: base
      }, journal: true);
      for (var attempt = 0; attempt < 2; attempt++) {
        await expectLater(
            second.apply({
              1: _row(2),
              0: {...base, 'conversation_id': 'stale'}
            }, [], original: {
              0: base,
              1: null
            }, journal: true),
            throwsA(isA<FileSystemException>()));
        final read = await load();
        expect(read.values.single['conversation_id'], 'saved');
      }
    });
  });

  group('format', () {
    test('the checksum is CRC-32', () {
      expect(walJournalCrc32(ascii.encode('123456789')), 0xCBF43926);
    });

    test('replay stops at the first frame whose length, checksum or sequence does not hold', () {
      final header = walJournalFrame(walJournalHeaderBody('1:2:3', [0, 4]));
      final first = walJournalFrame(walJournalRecordBody(1, {4: jsonEncode(_row(4))}, [0]));
      final second = walJournalFrame(walJournalRecordBody(2, {5: jsonEncode(_row(5))}, []));
      final whole = Uint8List.fromList([...header, ...first, ...second]);
      var scan = scanWalJournal(whole);
      expect([
        scan.snapshotId,
        scan.tokens,
        scan.records.length,
        scan.torn
      ], [
        '1:2:3',
        [0, 4],
        2,
        false
      ]);
      expect(scan.records.first.removed, [0]);

      // Every possible cut inside the last record gives the first record only.
      for (var cut = header.length + first.length; cut < whole.length; cut++) {
        scan = scanWalJournal(Uint8List.sublistView(whole, 0, cut));
        expect(scan.records, hasLength(1), reason: 'cut at $cut');
        expect(scan.validLength, header.length + first.length);
      }
      // One flipped bit anywhere in the first record hides it and everything after it.
      for (var at = header.length; at < header.length + first.length; at++) {
        final flipped = Uint8List.fromList(whole)..[at] ^= 0x10;
        expect(scanWalJournal(flipped).records, isEmpty, reason: 'flip at $at');
      }
      // A valid frame out of sequence is not replayed.
      final gap = Uint8List.fromList([...header, ...second]);
      expect(scanWalJournal(gap).records, isEmpty);
      // A damaged header leaves no journal at all.
      expect(scanWalJournal(Uint8List.fromList(whole)..[9] ^= 1).snapshotId, isNull);
      expect(scanWalJournal(Uint8List(0)).snapshotId, isNull);
    });
  });

  group('switching', () {
    test('an old index with no journal loads exactly as before', () async {
      final rows = [for (var i = 0; i < 20; i++) _row(i)];
      await main().writeAsString(_snapshot(rows));
      final loaded = await WalFileManager.loadIndexedWals();
      expect(loaded.map((w) => w.loadedIndexToken), List.generate(20, (i) => i));
      expect(loaded.map((w) => _canonical(w.toJson())), rows.map(_canonical));
      expect(await journal().exists(), isFalse);
    });

    test('off to on adopts the existing snapshot without rewriting it', () async {
      final model = {for (var i = 0; i < 20; i++) i: _row(i)};
      await main().writeAsString(_snapshot(model.values, timestamp: 77));
      final before = await main().readAsBytes();
      final worker = await start();

      model[3] = _row(3, status: WalStatus.miss, retry: 2);
      model[20] = _row(20);
      model.remove(7);
      await worker.apply({3: model[3]!, 20: model[20]!}, [7], journal: true);

      expect(await main().readAsBytes(), before, reason: 'the snapshot is left as it was');
      expect(await backup().exists(), isFalse);
      final scan = scanWalJournal(await journal().readAsBytes());
      expect(scan.snapshotId, walSnapshotId(jsonDecode(utf8.decode(before)), before.length));
      expect(scan.records, hasLength(1));
      expect(await load(), model.map((token, row) => MapEntry(token, jsonDecode(_canonical(row)))));
      expect(writes.map((w) => w['kind']), ['adopt']);
      expect(writes.single['rows'], 3);
    });

    test('on to off writes a complete snapshot in the old format and removes the journal', () async {
      final model = {for (var i = 0; i < 20; i++) i: _row(i)};
      await main().writeAsString(_snapshot(model.values));
      final worker = await start();
      model[20] = _row(20);
      await worker.apply({20: model[20]!}, [], journal: true);
      model[21] = _row(21);
      await worker.apply({21: model[21]!}, [], journal: true);
      expect(await journal().exists(), isTrue);

      model[2] = _row(2, retry: 5);
      await worker.apply({2: model[2]!}, [], journal: false);
      expect(await journal().exists(), isFalse);
      final saved = jsonDecode(await main().readAsString()) as Map<String, dynamic>;
      expect(saved.keys, ['version', 'timestamp', 'wals'],
          reason: 'nothing a build without the journal does not write');
      expect((saved['wals'] as List).map(_canonical), rowsOf(model));
      expect(await loadedRows(), rowsOf(model));
      expect(writes.map((w) => w['kind']), ['adopt', 'append', 'snapshot']);
    });

    test('on, off and on again in one run keeps every row', () async {
      final model = {for (var i = 0; i < 10; i++) i: _row(i)};
      await main().writeAsString(_snapshot(model.values));
      final worker = await start();
      var next = 10;
      for (final mode in [true, true, false, false, true, true, false, true]) {
        model[next] = _row(next);
        model.remove(next - 9);
        await worker.apply({next: model[next]!}, [next - 9], journal: mode);
        next++;
        expect(await loadedRows(), rowsOf(model), reason: 'after a save with journal=$mode');
        expect(await journal().exists(), mode);
      }
      // The rows left on disk are sparse in token space; a restart must give them the same tokens.
      expect((await load()).keys, model.keys.toList()..sort());
    });

    test('started with the experiment off and a journal present: the journal is folded in, then removed', () async {
      final model = {for (var i = 0; i < 10; i++) i: _row(i)};
      await main().writeAsString(_snapshot(model.values));
      var worker = await start();
      model[10] = _row(10);
      model.remove(4);
      await worker.apply({10: model[10]!}, [4], journal: true);
      model[9] = _row(9, status: WalStatus.miss);
      await worker.apply({9: model[9]!}, [], journal: true);
      worker.close();

      // A new process, experiment off: the load already holds the journal's commits.
      final loaded = await load();
      expect(loaded.keys, [0, 1, 2, 3, 5, 6, 7, 8, 9, 10]);
      expect(loaded.values.map(_canonical), rowsOf(model));
      // Its first save, even one with nothing to change, writes the whole index and removes the journal.
      worker = await start();
      await worker.apply({}, [], journal: false);
      expect(await journal().exists(), isFalse);
      expect((jsonDecode(await main().readAsString())['wals'] as List).map(_canonical), rowsOf(model));
      // And the full-snapshot writer behind the kill switch does the same.
      await journal().writeAsBytes(walJournalFrame(walJournalHeaderBody('stale', null)));
      await WalFileManager.saveWals([for (final row in model.values) Wal.fromJson(row)]);
      expect(await journal().exists(), isFalse);
      expect(await loadedRows(), rowsOf(model));
    });

    test('a journal that names another snapshot is ignored, and replaced on the next journal save', () async {
      final model = {for (var i = 0; i < 5; i++) i: _row(i)};
      await main().writeAsString(_snapshot(model.values));
      await journal().writeAsBytes([
        ...walJournalFrame(walJournalHeaderBody('9:9:9', null)),
        ...walJournalFrame(walJournalRecordBody(1, {0: jsonEncode(_row(999))}, [1, 2])),
      ]);
      expect(await loadedRows(), rowsOf(model));
      final worker = await start();
      model[5] = _row(5);
      await worker.apply({5: model[5]!}, [], journal: true);
      expect(await loadedRows(), rowsOf(model));
      expect(scanWalJournal(await journal().readAsBytes()).snapshotId, isNot('9:9:9'));
    });

    test('a journal whose row tokens do not fit the snapshot is ignored', () async {
      await main().writeAsString(_snapshot([_row(0), _row(1)], timestamp: 5));
      final bytes = await main().readAsBytes();
      final id = walSnapshotId(jsonDecode(utf8.decode(bytes)), bytes.length);
      for (final tokens in [
        [0],
        [1, 0],
        [0, 0],
        [-1, 0]
      ]) {
        await journal().writeAsBytes([
          ...walJournalFrame(walJournalHeaderBody(id, tokens)),
          ...walJournalFrame(walJournalRecordBody(1, {}, [0])),
        ]);
        expect(await loadedRows(), [_canonical(_row(0)), _canonical(_row(1))], reason: '$tokens');
      }
    });

    test('clearing the index clears the journal', () async {
      await main().writeAsString(_snapshot([_row(0)]));
      final worker = await start();
      await worker.apply({1: _row(1)}, [], journal: true);
      worker.close();
      await WalFileManager.clearAll();
      expect(await journal().exists(), isFalse);
      expect(await loadedRows(), isEmpty);
    });
  });

  group('checkpoint', () {
    test('a checkpoint past the record cap keeps tokens across a restart', () async {
      final model = {for (var i = 0; i < 8; i++) i: _row(i)};
      await main().writeAsString(_snapshot(model.values));
      var worker = await start(maxRecords: 3);
      model.remove(2);
      await worker.apply({}, [2], journal: true);
      model.remove(5);
      await worker.apply({}, [5], journal: true);
      model[8] = _row(8);
      await worker.apply({8: model[8]!}, [], journal: true); // third record: a checkpoint follows the reply
      model[6] = _row(6, retry: 9);
      await worker.apply({6: model[6]!}, [], journal: true); // waits for the checkpoint, then appends
      expect(writes.map((w) => w['kind']), ['adopt', 'append', 'append', 'checkpoint', 'append']);

      final snapshot = jsonDecode(await main().readAsString()) as Map<String, dynamic>;
      expect(snapshot.keys, ['version', 'timestamp', 'wals']);
      expect(snapshot['wals'], hasLength(7));
      expect(await backup().readAsBytes(), await main().readAsBytes(), reason: 'the backup is the new snapshot');
      final scan = scanWalJournal(await journal().readAsBytes());
      expect(scan.tokens, [0, 1, 3, 4, 6, 7, 8], reason: 'the header carries the tokens positions no longer give');
      expect(scan.records, hasLength(1));
      worker.close();

      // Restart: loader and worker agree on tokens, so a change to token 7 lands on row 7.
      final loaded = await load();
      expect(loaded.keys, [0, 1, 3, 4, 6, 7, 8]);
      expect(loaded.values.map(_canonical), rowsOf(model));
      worker = await start();
      model[7] = _row(7, status: WalStatus.miss);
      model.remove(0);
      await worker.apply({7: model[7]!}, [0], journal: true);
      // The start-up checkpoint follows that reply; an empty save waits for it, so the files are at rest.
      await worker.apply({}, [], journal: true);
      expect(await load(), model.map((token, row) => MapEntry(token, jsonDecode(_canonical(row)))));
    });

    test('the first journal save after a start with journal records is followed by one checkpoint', () async {
      final model = {for (var i = 0; i < 4; i++) i: _row(i)};
      await main().writeAsString(_snapshot(model.values));
      var worker = await start();
      model[4] = _row(4);
      await worker.apply({4: model[4]!}, [], journal: true);
      worker.close();
      writes.clear();

      worker = await start();
      await worker.apply({}, [], journal: true);
      model[5] = _row(5);
      await worker.apply({5: model[5]!}, [], journal: true);
      expect(writes.map((w) => w['kind']), ['append', 'checkpoint', 'append']);
      expect(jsonDecode(await main().readAsString())['wals'], hasLength(5));
      expect(await backup().readAsBytes(), await main().readAsBytes(),
          reason: 'the backup is a copy of the snapshot, so the journal applies to it as well');
      expect(await loadedRows(), rowsOf(model));

      // An unreadable snapshot falls back to the backup plus the journal: nothing is lost.
      await main().writeAsString('{"version":1,"wals":[');
      expect(await loadedRows(), rowsOf(model));
    });

    test('with projections on, one checkpoint follows the first journal save and commits publish custody', () async {
      final model = {for (var i = 0; i < 4; i++) i: _row(i)};
      await main().writeAsString(_snapshot(model.values));
      final worker = await WalFileManager.createIndexWorker(seedFromDisk: true);
      addTearDown(worker.close);
      model[4] = _row(4);
      await worker.apply({4: model[4]!}, [], journal: true);
      model[5] = _row(5);
      await worker.apply({5: model[5]!}, [], journal: true);
      expect(writes.map((w) => w['kind']), ['adopt', 'checkpoint', 'append']);
      final reads = WalFileManager.indexReadsForTesting;
      final custody = await WalFileManager.loadCustodyIndex();
      expect(custody.index.rows, hasLength(6));
      expect(WalFileManager.indexReadsForTesting, reads, reason: 'the worker published it; the index is not re-read');
    });

    test('a reader that meets a checkpoint or a rollback between its two reads still gets every row', () async {
      final model = {for (var i = 0; i < 6; i++) i: _row(i)};
      await main().writeAsString(_snapshot(model.values));
      final worker = await start(maxRecords: 3);
      model[6] = _row(6);
      await worker.apply({6: model[6]!}, [], journal: true);
      model[2] = _row(2, retry: 4);
      await worker.apply({2: model[2]!}, [], journal: true);

      List<String> read(WalJournalScan? journalReadFirst) {
        final bytes = main().readAsBytesSync();
        final image = overlayWalJournal(
            jsonDecode(utf8.decode(bytes)) as Map<String, dynamic>, bytes.length, journalReadFirst,
            fingerprint: walSnapshotFingerprint(bytes));
        return [for (final entry in image.entries) _canonical(entry)];
      }

      // The reader takes the journal, then a checkpoint replaces snapshot and journal, then it takes the snapshot.
      var early = readWalJournalSync(journal().path);
      expect(early!.records, hasLength(2));
      model[7] = _row(7);
      await worker.apply({7: model[7]!}, [], journal: true); // third record: the checkpoint follows
      await worker.apply({}, [], journal: true);
      expect(writes.map((w) => w['kind']), contains('checkpoint'));
      expect(read(early), rowsOf(model), reason: 'the old journal is ignored; the new snapshot holds its rows');

      // The same with the rollback save in between.
      model[8] = _row(8);
      await worker.apply({8: model[8]!}, [], journal: true);
      early = readWalJournalSync(journal().path);
      model[9] = _row(9);
      await worker.apply({9: model[9]!}, [], journal: false);
      expect(journal().existsSync(), isFalse);
      expect(read(early), rowsOf(model));
    });

    test('a foreign torn journal tail is repaired before appending the pending edit', () async {
      final model = {for (var i = 0; i < 4; i++) i: _row(i)};
      await main().writeAsString(_snapshot(model.values));
      final worker = await start();
      model[4] = _row(4);
      await worker.apply({4: model[4]!}, [], journal: true);
      await journal().writeAsBytes([0, 0, 0, 1], mode: FileMode.append);
      model[5] = _row(5);
      await worker.apply({5: model[5]!}, [], journal: true);
      expect(writes.map((w) => w['kind']), ['adopt', 'append']);
      expect(await loadedRows(), rowsOf(model));
      expect(scanWalJournal(await journal().readAsBytes()).torn, isFalse);
    });
  });

  group('crash', () {
    // Each point ends the worker isolate there, as a killed app would. `fresh` starts from an index that
    // has no journal yet; otherwise the worker starts with a journal that already holds two records.
    const points = [
      (point: 'append', fresh: false),
      (point: 'append_done', fresh: false),
      (point: 'append#2', fresh: false),
      (point: 'checkpoint_write', fresh: false),
      (point: 'checkpoint_tmp', fresh: false),
      (point: 'checkpoint_renamed', fresh: false),
      (point: 'journal_write', fresh: false),
      (point: 'journal_tmp', fresh: false),
      (point: 'journal_renamed', fresh: false),
      (point: 'checkpoint_journal', fresh: false),
      (point: 'backup_write', fresh: false),
      (point: 'backup_tmp', fresh: false),
      (point: 'snapshot_write', fresh: false),
      (point: 'snapshot_renamed', fresh: false),
      (point: 'journal_write', fresh: true),
      (point: 'journal_tmp', fresh: true),
      (point: 'journal_renamed', fresh: true),
      (point: 'snapshot_write', fresh: true),
      (point: 'snapshot_renamed', fresh: true),
    ];
    for (final (:point, :fresh) in points) {
      test('killed at $point${fresh ? ' (no journal yet)' : ''}: loads, and holds every acknowledged save', () async {
        var model = {for (var i = 0; i < 6; i++) i: _row(i)};
        await main().writeAsString(_snapshot(model.values));
        if (!fresh) {
          final setup = await start();
          model[6] = _row(6);
          model.remove(2);
          await setup.apply({6: model[6]!}, [2], journal: true);
          model[1] = _row(1, retry: 1);
          await setup.apply({1: model[1]!}, [], journal: true);
          setup.close();
        }
        model = await load();
        expect(model.values.map(_canonical), rowsOf(model));

        final worker = await start(fault: 'crash:$point');
        final acknowledged = Map.of(model);
        Map<int, Map<String, dynamic>>? inFlight;
        var died = false;
        var next = 100;
        // Journal saves first (a checkpoint follows the first when records were replayed), then
        // snapshot saves, so every point is on the path.
        for (final mode in [true, true, true, false, false]) {
          final attempt = Map.of(acknowledged);
          attempt[next] = _row(next);
          final removed = attempt.keys.first;
          attempt.remove(removed);
          inFlight = attempt;
          try {
            await worker.apply({next: attempt[next]!}, [removed], journal: mode).timeout(const Duration(seconds: 10));
          } on FileSystemException {
            died = true;
            break;
          }
          acknowledged
            ..clear()
            ..addAll(attempt);
          inFlight = null;
          next++;
        }
        expect(died, isTrue, reason: 'the point must be on the path of this scenario');

        final loaded = await loadedRows();
        expect(loaded, anyOf(equals(rowsOf(acknowledged)), equals(rowsOf(inFlight!))),
            reason: 'the state before the interrupted save, or after it; never anything else');

        // The next process carries on: journal save, restart, snapshot save.
        model = await load();
        var survivor = await start();
        model[500] = _row(500);
        await survivor.apply({500: model[500]!}, [], journal: true);
        expect(await loadedRows(), rowsOf(model));
        expect(scanWalJournal(await journal().readAsBytes()).torn, isFalse);
        survivor.close();
        model = await load();
        survivor = await start();
        model[501] = _row(501);
        final dropped = model.keys.first;
        model.remove(dropped);
        await survivor.apply({501: model[501]!}, [dropped], journal: true);
        await survivor.apply({}, [], journal: false);
        expect(await journal().exists(), isFalse);
        expect((jsonDecode(await main().readAsString())['wals'] as List).map(_canonical), rowsOf(model));
      });
    }

    test('a torn last record is cut before the journal is appended to again', () async {
      final model = {for (var i = 0; i < 4; i++) i: _row(i)};
      await main().writeAsString(_snapshot(model.values));
      var worker = await start();
      model[4] = _row(4);
      await worker.apply({4: model[4]!}, [], journal: true);
      worker.close();
      final good = await journal().length();
      final torn = walJournalFrame(walJournalRecordBody(2, {5: jsonEncode(_row(5))}, []));
      await journal().writeAsBytes(torn.sublist(0, torn.length - 3), mode: FileMode.append);

      expect(await loadedRows(), rowsOf(model));
      worker = await start(maxRecords: 100000);
      model[6] = _row(6);
      await worker.apply({6: model[6]!}, [], journal: true);
      worker.close();
      final scan = scanWalJournal(await journal().readAsBytes());
      // The start-up checkpoint may or may not have run before the worker was closed; either way no torn bytes.
      expect(scan.torn, isFalse);
      expect(good, greaterThan(0));
      expect(await loadedRows(), rowsOf(model));
    });
  });

  group('full disk', () {
    test('a failed save and an ended worker are reported, without any path', () async {
      final reports = <Map<String, Object?>>[];
      WalIndexSaveMeter.sinkForTesting = (type, fields) {
        if (type == 'wal_index_save_failed') reports.add(fields);
      };
      await main().writeAsString(_snapshot([_row(0)]));
      final worker = await start(fault: 'fail:append');
      await worker.apply({1: _row(1)}, [], journal: true);
      await expectLater(worker.apply({2: _row(2)}, [], journal: true), throwsA(isA<FileSystemException>()));
      worker.close();
      await Future<void>.delayed(const Duration(milliseconds: 50));
      expect(reports.map((r) => r['what']), ['save', 'worker_ended']);
      expect(reports.first['reason'], contains('No space left'));
      expect(reports.map((r) => '${r['reason']}').join(), isNot(contains(dir.path)));
    });

    test('a failed append leaves no partial record, and the rows it carried reach the next record', () async {
      final model = {for (var i = 0; i < 4; i++) i: _row(i)};
      await main().writeAsString(_snapshot(model.values));
      final worker = await start(fault: 'fail:append#2', maxRecords: 100000);
      model[4] = _row(4);
      await worker.apply({4: model[4]!}, [], journal: true); // adopt
      model[5] = _row(5);
      await worker.apply({5: model[5]!}, [], journal: true); // append 1
      final durable = Map.of(model);
      final length = await journal().length();

      model[6] = _row(6);
      model.remove(0);
      await expectLater(worker.apply({6: model[6]!}, [0], journal: true), throwsA(isA<FileSystemException>()));
      expect(await journal().length(), length, reason: 'the half-written record was cut');
      expect(await loadedRows(), rowsOf(durable));

      // The caller retries with something else entirely: the failed rows still go to disk.
      model[7] = _row(7);
      await worker.apply({7: model[7]!}, [], journal: true);
      expect(await loadedRows(), rowsOf(model));
    });

    test('a failed checkpoint leaves the journal in charge and is tried again later', () async {
      final model = {for (var i = 0; i < 4; i++) i: _row(i)};
      await main().writeAsString(_snapshot(model.values));
      final before = await main().readAsBytes();
      final worker = await start(fault: 'fail:checkpoint_write', maxRecords: 2);
      for (var n = 4; n < 8; n++) {
        model[n] = _row(n);
        await worker.apply({n: model[n]!}, [], journal: true);
        expect(await loadedRows(), rowsOf(model));
      }
      expect(await main().readAsBytes(), before, reason: 'the failed checkpoint did not touch the snapshot');
      expect(writes.where((w) => w['kind'] == 'checkpoint'), isEmpty);
      // 64 more records later the checkpoint runs.
      for (var n = 8; n < 80; n++) {
        model[n] = _row(n);
        await worker.apply({n: model[n]!}, [], journal: true);
      }
      await worker.apply({}, [], journal: true);
      expect(writes.where((w) => w['kind'] == 'checkpoint'), isNotEmpty);
      expect(await loadedRows(), rowsOf(model));
    });

    for (final point in ['journal_write', 'backup_write']) {
      test('a checkpoint that cannot write at $point still leaves every row loadable', () async {
        final model = {for (var i = 0; i < 4; i++) i: _row(i)};
        await main().writeAsString(_snapshot(model.values));
        // The first journal_write is the adoption; the second is inside the checkpoint.
        final worker = await start(fault: 'fail:$point${point == 'journal_write' ? '#2' : ''}', maxRecords: 2);
        for (var n = 4; n < 10; n++) {
          model[n] = _row(n);
          await worker.apply({n: model[n]!}, [], journal: true);
          expect(await loadedRows(), rowsOf(model));
        }
        worker.close();
        expect(await loadedRows(), rowsOf(model));
      });
    }

    test('a failed snapshot save with the experiment off keeps the journal until a save succeeds', () async {
      final model = {for (var i = 0; i < 4; i++) i: _row(i)};
      await main().writeAsString(_snapshot(model.values));
      final worker = await start(fault: 'fail:snapshot_write');
      model[4] = _row(4);
      await worker.apply({4: model[4]!}, [], journal: true);
      final durable = Map.of(model);
      model[5] = _row(5);
      await expectLater(worker.apply({5: model[5]!}, [], journal: false), throwsA(isA<FileSystemException>()));
      expect(await journal().exists(), isTrue);
      expect(await loadedRows(), rowsOf(durable));
      // Retry, experiment back on: nothing on disk is trusted, so this save writes everything.
      await worker.apply({5: model[5]!}, [], journal: true);
      expect(writes.last['kind'], 'checkpoint');
      expect(await loadedRows(), rowsOf(model));
    });
  });

  test('random saves, removals, restarts and switches: the journal path loads what the snapshot path loads', () async {
    final journalDir = dir;
    final plainDir = await Directory.systemTemp.createTemp('wal_plain_');
    for (var seed = 0; seed < 25; seed++) {
      final random = Random(seed);
      // One side per directory: `tokens` maps a row's identity to its token in that directory.
      final sides = [
        (dir: journalDir, tokens: <int, int>{}, journal: true),
        (dir: plainDir, tokens: <int, int>{}, journal: false),
      ];
      final workers = <WalIndexWorker?>[null, null];
      final nextToken = [0, 0];
      final truth = <int, Map<String, dynamic>>{};
      var nextId = 0;
      var journalOn = random.nextBool();
      for (final side in sides) {
        for (final name in ['wals.json', 'wals_backup.json', 'wals.journal']) {
          final file = File('${side.dir.path}/$name');
          if (file.existsSync()) file.deleteSync();
        }
      }

      Future<void> restart() async {
        for (var s = 0; s < 2; s++) {
          workers[s]?.close();
          await use(sides[s].dir);
          final loaded = await WalFileManager.loadIndexedWals();
          expect([
            for (final wal in loaded) _canonical(wal.toJson())
          ], [
            for (final id in truth.keys.toList()..sort()) _canonical(truth[id])
          ], reason: 'seed $seed side $s after restart');
          sides[s].tokens
            ..clear()
            ..addAll({for (final wal in loaded) wal.timerStart - 1700000000: wal.loadedIndexToken!});
          nextToken[s] = loaded.isEmpty ? 0 : loaded.last.loadedIndexToken! + 1;
          workers[s] = await WalIndexWorker.start('${sides[s].dir.path}/wals.json',
              seedFromDisk: loaded.isNotEmpty, journalMaxRecords: 4);
        }
      }

      await restart();
      for (var step = 0; step < 40; step++) {
        final changed = <int>{}, removed = <int>{};
        for (var n = random.nextInt(3) + 1; n > 0; n--) {
          final roll = random.nextInt(10);
          if (roll < 4 || truth.isEmpty) {
            truth[nextId] = _row(nextId, status: WalStatus.miss);
            changed.add(nextId++);
          } else if (roll < 8) {
            final id = truth.keys.elementAt(random.nextInt(truth.length));
            truth[id] = _row(id, status: WalStatus.values[random.nextInt(3)], retry: random.nextInt(50));
            changed.add(id);
          } else {
            final id = truth.keys.elementAt(random.nextInt(truth.length));
            truth.remove(id);
            changed.remove(id);
            removed.add(id);
          }
        }
        for (var s = 0; s < 2; s++) {
          final tokens = sides[s].tokens;
          final delta = <int, Map<String, dynamic>>{};
          final gone = <int>[];
          for (final id in changed) {
            delta[tokens[id] ??= nextToken[s]++] = truth[id]!;
          }
          for (final id in removed) {
            final token = tokens.remove(id);
            if (token != null) gone.add(token);
          }
          await workers[s]!.apply(delta, gone, journal: sides[s].journal && journalOn);
        }
        if (random.nextInt(8) == 0) journalOn = !journalOn;
        if (random.nextInt(7) == 0) await restart();
      }
      await restart();
      // Row for row, field for field: the two directories hold the same index.
      final images = <List<String>>[];
      for (final side in sides) {
        await use(side.dir);
        images.add(await loadedRows());
      }
      expect(images[0], images[1], reason: 'seed $seed');
      for (final worker in workers) {
        worker?.close();
      }
    }
    await use(journalDir);
  }, timeout: const Timeout(Duration(minutes: 3)));

  group('readers outside the loader', () {
    test('audio whose row is only in the journal is not unindexed: receipts stay and the purge keeps the file',
        () async {
      SharedPreferences.setMockInitialValues({'uid': 'owner'});
      await SharedPreferencesUtil.init();
      WalFileManager.liveWalReceiptMaintenanceDelay = const Duration(days: 1);
      addTearDown(WalFileManager.cancelLiveWalReceiptMaintenanceForTesting);
      final id = LiveWalReceipt.newId();
      final name = LiveWalReceipt.uniqueName('audio_device_opus_16000_1_fs160_1.bin', id);
      final audio = File('${dir.path}/$name');
      final wal = Wal(
          codec: BleAudioCodec.opus,
          timerStart: 1,
          seconds: 1,
          totalFrames: 1,
          status: WalStatus.miss,
          storage: WalStorage.disk,
          device: 'device',
          ownerUid: 'owner',
          filePath: name,
          liveFileWriteId: id,
          capturedOnDeviceOnly: false);
      wal.fileSha256 = await LiveWalReceipt.prepare(audio, wal, id, [1, 2]);
      await audio.writeAsBytes([1, 2]);
      final receipt = File('${LiveWalReceipt.directory(dir).path}/$name.json');
      expect(await receipt.exists(), isTrue);

      await main().writeAsString(_snapshot([_row(0)]));
      final worker = await WalFileManager.createIndexWorker(seedFromDisk: true);
      addTearDown(worker.close);
      await worker.apply({1: wal.toJson()}, [], journal: true);
      Future<LiveWalReceiptPurgeResult> purge() => WalFileManager.purgeUnindexedLiveWalReceipts(
          owners: {'owner'}, reservedNames: const {}, mayDelete: (_) => true);

      // Before the first checkpoint the row exists only in the journal.
      await journal().copy('${dir.path}/journal-with-row');
      expect(await purge(), (removed: 0, referenceScanIncomplete: false));
      expect(await audio.exists(), isTrue);
      // After the checkpoint both snapshot files hold the row, so its receipt may retire.
      await worker.apply({}, [], journal: true);
      expect(writes.map((w) => w['kind']), ['adopt', 'checkpoint', 'append']);
      await WalFileManager.retireCommittedLiveWalReceipts();
      expect(await receipt.exists(), isFalse);
      expect(await audio.exists(), isTrue);

      // The purge does remove such a file when no index and no journal names it: the check above is real.
      worker.close();
      final second = LiveWalReceipt.newId();
      final orphanName = LiveWalReceipt.uniqueName('audio_device_opus_16000_1_fs160_2.bin', second);
      final orphan = File('${dir.path}/$orphanName');
      final orphanWal = Wal.fromJson({...wal.toJson(), 'file_path': orphanName, 'live_file_write_id': second});
      orphanWal.fileSha256 = await LiveWalReceipt.prepare(orphan, orphanWal, second, [3, 4]);
      await orphan.writeAsBytes([3, 4]);
      // A journal-only row can be added and removed before the next checkpoint.
      final cleanupWorker = await start();
      addTearDown(cleanupWorker.close);
      await cleanupWorker.apply({2: orphanWal.toJson()}, [], journal: true);
      expect(await purge(), (removed: 0, referenceScanIncomplete: false));
      await cleanupWorker.apply({}, [2], journal: true);
      expect(await purge(), (removed: 1, referenceScanIncomplete: false));
      expect(await orphan.exists(), isFalse);
      expect(await audio.exists(), isTrue);
    });
  });

  group('the app\'s own save path', () {
    test('switching the experiment on, off and on between saves, then a restart', () async {
      ReliabilityExperiments.overrideForTesting({'wal_index_journal'});
      final rows = List.generate(40, _wal);
      var sync = LocalWalSyncImpl(_Listener());
      sync.testWals = rows;
      await sync.persistRetryMetadata(rows.first);
      expect(await journal().exists(), isTrue);
      final snapshot = await main().readAsBytes();

      rows[5].retryCount = 3;
      await sync.persistRetryMetadata(rows[5]);
      sync.testWals.remove(rows[9]);
      await sync.persistRetryMetadata(rows[5]);
      expect(await main().readAsBytes(), snapshot, reason: 'journal saves do not rewrite the index');
      expect((await WalFileManager.loadWals()).map((w) => w.timerStart), isNot(contains(rows[9].timerStart)));

      ReliabilityExperiments.overrideForTesting({});
      rows[6].retryCount = 4;
      await sync.persistRetryMetadata(rows[6]);
      expect(await journal().exists(), isFalse);
      expect(jsonDecode(await main().readAsString())['wals'], hasLength(39));

      ReliabilityExperiments.overrideForTesting({'wal_index_journal'});
      final added = _wal(100);
      sync.testWals.add(added);
      rows[7].retryCount = 5;
      await sync.persistRetryMetadata(added);
      sync.testWals.remove(rows[2]);
      await sync.persistRetryMetadata(added);
      expect(await journal().exists(), isTrue);
      (await sync.indexWorkerForTesting)?.close();
      await sync.stop();

      // A new process with the experiment on: rows, order and later changes line up.
      sync = LocalWalSyncImpl(_Listener());
      await sync.loadForOnDeviceWorker();
      final loaded = sync.testWals;
      expect(
          loaded.map((w) => w.timerStart - 1700000000), [0, 1, 3, 4, 5, 6, 7, 8, for (var i = 10; i < 40; i++) i, 100]);
      expect(loaded.map((w) => w.retryCount).where((n) => n != 0), [3, 4, 5]);
      final target = loaded.singleWhere((w) => w.timerStart == 1700000008)..retryCount = 8;
      await sync.persistRetryMetadata(target);
      sync.testWals.remove(loaded.singleWhere((w) => w.timerStart == 1700000000));
      await sync.persistRetryMetadata(target);
      (await sync.indexWorkerForTesting)?.close();
      await sync.stop();

      // And one more with it off.
      ReliabilityExperiments.overrideForTesting({});
      sync = LocalWalSyncImpl(_Listener());
      await sync.loadForOnDeviceWorker();
      expect(sync.testWals.map((w) => w.timerStart - 1700000000),
          [1, 3, 4, 5, 6, 7, 8, for (var i = 10; i < 40; i++) i, 100]);
      expect(sync.testWals.singleWhere((w) => w.timerStart == 1700000008).retryCount, 8);
      final last = sync.testWals.last..retryCount = 1;
      await sync.persistRetryMetadata(last);
      expect(await journal().exists(), isFalse);
      expect((await WalFileManager.loadWals()).map((w) => w.retryCount).where((n) => n != 0), [3, 4, 5, 8, 1]);
      (await sync.indexWorkerForTesting)?.close();
      await sync.stop();
    });
  });
}
