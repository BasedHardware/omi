import '../support/android_batch_journal_fixtures.dart';
import '../support/wal_audio_proof.dart';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/utils/wal_cleanup_worker.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/experiments/wal_sqlite_store_gate.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/recording_inventory.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_index_inventory.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/services/wals/wal_sqlite_index.dart';
import 'package:omi/services/wals/wal_sqlite_mode.dart';
import 'package:omi/services/wals/wal_sqlite_store.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:omi/utils/wal_index_journal.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:sqlite3/sqlite3.dart' show sqlite3;

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

const _owner = 'owner';

Wal _row(int n, {String owner = _owner, WalStatus status = WalStatus.miss, String? file}) => Wal(
      timerStart: 1700000000 + n,
      codec: BleAudioCodec.opus,
      seconds: 10,
      totalFrames: 500,
      status: status,
      storage: WalStorage.disk,
      device: 'device',
      ownerUid: owner,
      filePath: file ?? 'audio_device_opus_16000_1_fs160_$n.bin',
      capturedOnDeviceOnly: false,
    );

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory dir;
  File file(String name) => File('${dir.path}/$name');
  String sqlite() => walSqlitePath(dir.path);

  void writeIndex(String name, List<Wal> wals) => file(name).writeAsStringSync(jsonEncode({
        'version': 1,
        'timestamp': 0,
        'wals': [for (final wal in wals) wal.toJson()]
      }));

  Future<void> boot({bool sqliteOn = true, bool follow = false}) async {
    walSqliteStoreOverride = sqliteOn;
    await WalFileManager.resetIndexStoreForTesting();
    await WalFileManager.init(followDiskAuthority: follow);
  }

  T store<T>(T Function(WalSqliteStore store) use) => withWalSqliteStore(sqlite(), use);

  PendantCustodyStore custodyStore() =>
      PendantCustodyStore(directoryProvider: () async => Directory('${dir.path}/$pendantCustodyDirectoryName'));

  setUp(() async {
    dir = await Directory.systemTemp.createTemp('wal-sqlite-index-');
    SharedPreferences.setMockInitialValues({'uid': _owner});
    await SharedPreferencesUtil.init();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), (_) async => dir.path);
    WalFileManager.liveWalReceiptMaintenanceDelay = const Duration(days: 1);
  });

  tearDown(() async {
    custodyLookupOverride = null;
    walSqliteStoreOverride = false;
    WalFileManager.cancelLiveWalReceiptMaintenanceForTesting();
    await WalFileManager.resetIndexStoreForTesting();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), null);
    await dir.delete(recursive: true);
  });

  group('kill switch wal_sqlite_store_off', () {
    test('only an explicit true keeps the JSON index; an unresolved launch uses the last resolved answer', () async {
      expect(await WalSqliteStoreGate.sqliteStoreAllowed(readFlag: (_) async => null), isTrue, reason: 'never seen');
      expect(await WalSqliteStoreGate.sqliteStoreAllowed(readFlag: (_) async => throw StateError('offline')), isTrue);
      await WalSqliteStoreGate.remember(readFlag: (_) async => true);
      expect(await WalSqliteStoreGate.sqliteStoreAllowed(readFlag: (_) async => null), isFalse,
          reason: 'flags not loaded yet at this launch: the flip seen last launch holds');
      expect(await WalSqliteStoreGate.sqliteStoreAllowed(readFlag: (_) async => false), isTrue);
      expect(await WalSqliteStoreGate.sqliteStoreAllowed(readFlag: (_) async => null), isTrue);
      expect(await WalSqliteStoreGate.sqliteStoreAllowed(readFlag: (_) async => true), isFalse);
    });
  });

  for (final reclaim in [false, true]) {
    test('SQLite rejects retention queued before the clock went back, reclaim=$reclaim', () async {
      writeIndex('wals.json', []);
      await boot();
      const name = 'audio_queued.bin';
      final audio = file(name)..writeAsBytesSync([1]);
      final submitted = DateTime.now().add(const Duration(hours: 1)).microsecondsSinceEpoch;
      final result = runWalCleanup(
          sqlite(),
          store((s) => s.generation),
          [
            [
              audio.path,
              name,
              null,
              if (!reclaim) true,
              confirmedDigest([1]),
              submitted
            ]
          ],
          {name: 1},
          reclaim);
      expect(result?.removed, isEmpty);
      expect(audio.existsSync(), isTrue);
    });
  }

  test('SQLite cleanup forgets a missing row without unlinking its replacement', () async {
    writeIndex('wals.json', []);
    await boot();
    final generation = store((s) => s.generation);
    const name = 'audio_omibatch_race.bin';
    final audio = file(name)..writeAsBytesSync([1]);
    final io = ReappearingWal(audio, probe: 2);
    final result = IOOverrides.runWithIOOverrides(
        () => runWalCleanup(
            sqlite(),
            generation,
            [
              [
                audio.path,
                name,
                null,
                true,
                confirmedDigest([1])
              ]
            ],
            {name: 1},
            false),
        io);
    expect(io.replaced, isTrue);
    expect(audio.readAsBytesSync(), [9]);
    expect(io.sidecar.readAsBytesSync(), [8]);
    expect(result?.removed, [0]);
    expect(result?.remaining[name], 0);
  });

  group('existing install confirmed retention', () {
    const now = 1794873600;
    Wal eligible(int i) => _row(i, status: WalStatus.synced)
      ..custodyDigest = confirmedDigest()
      ..audioEvidence = WalAudioEvidence.serverAudio
      ..syncedAt = now - 8 * 86400;

    test('indexed selection includes unloaded rows, excludes shared paths and preserves metadata', () async {
      final ready = eligible(1), shared = eligible(2), held = eligible(3)..holdForUser = true;
      final alias = _row(4, owner: 'foreign', file: '/old/${shared.filePath!.toUpperCase()}');
      final transcriptOnly = eligible(5)
        ..syncedAt = now - 80 * 86400
        ..audioEvidence = WalAudioEvidence.transcriptOnly;
      final legacy = eligible(6)
        ..audioEvidence = null
        ..uploadedAt = now - 91 * 86400
        ..syncedAt = now - 90 * 86400
        ..conversationId = 'legacy';
      writeIndex('wals.json', []);
      await boot();
      final replaced = eligible(7);
      file(replaced.filePath!).writeAsBytesSync([4, 5, 6]);
      for (final row in [ready, shared, held, transcriptOnly, legacy]) {
        file(row.filePath!).writeAsBytesSync([1, 2, 3]);
      }
      final sync = LocalWalSyncImpl(_Listener(),
          existingRetentionOff: () async => false, now: () => DateTime.fromMillisecondsSinceEpoch(now * 1000));
      sync.start();
      addTearDown(sync.stop);
      await sync.walReady;
      // Nonresident rows: committed to SQLite after the ledger loaded, so only the indexed query sees them.
      store((s) => s.applyDelta(changed: [
            for (final row in [ready, shared, alias, held, transcriptOnly, legacy, replaced])
              (original: null, row: row.toJson())
          ]));
      expect(sync.testWals, isEmpty);
      expect(await sync.applySyncedCopyRetention(), 1);
      expect(file(ready.filePath!).existsSync(), isFalse);
      expect(file(shared.filePath!).existsSync(), isTrue);
      expect(file(held.filePath!).existsSync(), isTrue);
      final rows = await WalFileManager.loadWals();
      expect(rows, hasLength(7));
      expect(file(replaced.filePath!).readAsBytesSync(), [4, 5, 6]);
      expect(rows.singleWhere((row) => row.filePath == replaced.filePath).toJson(), replaced.toJson());
      for (final original in [transcriptOnly, legacy]) {
        expect(file(original.filePath!).readAsBytesSync(), [1, 2, 3]);
        expect(rows.singleWhere((row) => row.filePath == original.filePath).toJson(), original.toJson());
      }
      expect(rows.first.toJson(), {...ready.toJson(), 'file_path': null, 'audio_reclaimed': true});
      expect(await sync.applySyncedCopyRetention(), 0);
      final census = await captureRecordingCensus(
          documents: dir.path, memoryBuckets: {'active': []}, phoneSeconds: now, currentOwner: _owner);
      expect(census.complete, isTrue, reason: census.summary.toString());
    });

    test('loaded copy is cleared in RAM and after restart, even with a colliding device time', () async {
      final a = eligible(1)..custodyDigest = confirmedDigest([7]);
      final b = eligible(1)
        ..custodyDigest = confirmedDigest([7])
        ..filePath = 'second.bin';
      writeIndex('wals.json', [a, b]);
      await boot();
      for (final row in [a, b]) {
        file(row.filePath!).writeAsBytesSync([7]);
      }
      var enabled = false;
      SharedPreferencesUtil().autoRemoveSyncedCopies = true;
      final sync = LocalWalSyncImpl(_Listener(),
          existingRetentionOff: () async => !enabled, now: () => DateTime.fromMillisecondsSinceEpoch(now * 1000));
      sync.start();
      addTearDown(sync.stop);
      await sync.walReady;
      await sync.intakeNativeRecordings();
      enabled = true;
      expect(await sync.applySyncedCopyRetention(), 1);
      expect(sync.testWals.where((w) => w.audioReclaimed), hasLength(1));
      final rows = await WalFileManager.loadWals();
      expect(rows, hasLength(2));
      expect(rows.where((w) => w.audioReclaimed), hasLength(1));
      expect(await sync.applySyncedCopyRetention(), 0);
      expect(file(rows.singleWhere((w) => !w.audioReclaimed).filePath!).existsSync(), isTrue);
    });

    test('a peer hold committed after selection fences the unlink', () async {
      final ready = eligible(5);
      writeIndex('wals.json', [ready]);
      await boot();
      file(ready.filePath!).writeAsBytesSync([3]);
      var reads = 0;
      final sync = LocalWalSyncImpl(_Listener(),
          existingRetentionOff: () async {
            if (++reads == 2) {
              final before = ready.toJson();
              store((s) => s.applyDelta(changed: [
                    (original: before, row: {...before, 'hold_for_user': true})
                  ]));
            }
            return false;
          },
          now: () => DateTime.fromMillisecondsSinceEpoch(now * 1000));
      sync.start();
      addTearDown(sync.stop);
      await sync.walReady;
      reads = 0;
      expect(await sync.applySyncedCopyRetention(), 0);
      expect(file(ready.filePath!).existsSync(), isTrue);
      expect((await WalFileManager.loadWals()).single.holdForUser, isTrue);
    });
  });

  group('one-shot import', () {
    for (final blocked in ['snapshot', 'journal', 'backup']) {
      test('temporary $blocked read failure cannot make a stale import authoritative', () async {
        await boot(sqliteOn: false);
        final main = file('wals.json');
        final worker = await WalFileManager.createIndexWorker();
        await worker.apply({0: _row(0).toJson()}, []);
        await worker.apply({1: _row(1).toJson()}, [], journal: true);
        worker.close();
        expect(File(walIndexJournalPath(main.path)).existsSync(), isTrue);
        final backup = file('wals_backup.json');
        writeIndex('wals_backup.json', [_row(0)]);
        if (blocked == 'backup') main.deleteSync();
        final locked = switch (blocked) {
          'journal' => File(walIndexJournalPath(main.path)),
          'backup' => backup,
          _ => main,
        };
        final before = locked.readAsBytesSync();
        expect((await Process.run('chmod', ['000', locked.path])).exitCode, 0);
        try {
          await expectLater(boot(), throwsA(isA<FileSystemException>()));
          expect(WalFileManager.sqliteIndexActive, isFalse);
          await expectLater(WalFileManager.loadWals(), throwsA(isA<FileSystemException>()));
          expect(locked.existsSync(), isTrue);
        } finally {
          if (locked.existsSync()) await Process.run('chmod', ['600', locked.path]);
        }
        expect(locked.readAsBytesSync(), before);
        final expected = [_row(0).filePath, if (blocked != 'backup') _row(1).filePath];
        expect((await WalFileManager.loadWals()).map((w) => w.filePath), expected);
        expect(WalFileManager.sqliteIndexActive, isTrue, reason: 'retry must not need another cold launch');
        await boot();
        expect(WalFileManager.sqliteIndexActive, isTrue);
        expect((await WalFileManager.loadWals()).map((w) => w.filePath), expected);
      }, skip: Platform.isWindows);
    }

    test('switching accounts while locked keeps unowned legacy rows with the outgoing account', () async {
      writeIndex('wals.json', [_row(0)..ownerUid = null]);
      final main = file('wals.json');
      expect((await Process.run('chmod', ['000', main.path])).exitCode, 0);
      try {
        await expectLater(boot(), throwsA(isA<FileSystemException>()));
        LocalWalSyncImpl(_Listener()).clearUserData(ownerUid: _owner);
        expect(WalFileManager.pendingOwnerStamp, _owner);
        SharedPreferencesUtil().uid = 'new-owner';
        await WalFileManager.stampOwnerlessCold('new-owner', signOut: true);
        expect(WalFileManager.pendingOwnerStamp, _owner);
      } finally {
        await Process.run('chmod', ['600', main.path]);
      }
      await boot();
      final sync = LocalWalSyncImpl(_Listener());
      await sync.loadForOnDeviceWorker();
      expect(sync.testWals, isEmpty);
      expect((await WalFileManager.loadWals()).single.ownerUid, _owner);
      expect(WalFileManager.pendingOwnerStamp, isEmpty);
    }, skip: Platform.isWindows);

    test('JSON fallback remembers an outgoing owner when the first load is locked', () async {
      writeIndex('wals.json', [_row(0)..ownerUid = null]);
      final main = file('wals.json');
      await boot(sqliteOn: false);
      expect((await Process.run('chmod', ['000', main.path])).exitCode, 0);
      try {
        final oldSession = LocalWalSyncImpl(_Listener());
        await expectLater(oldSession.loadForOnDeviceWorker(), throwsStateError);
        oldSession.clearUserData(ownerUid: _owner);
        expect(WalFileManager.pendingOwnerStamp, _owner);
      } finally {
        await Process.run('chmod', ['600', main.path]);
      }
      SharedPreferencesUtil().uid = 'next';
      await boot(sqliteOn: false);
      final next = LocalWalSyncImpl(_Listener());
      await next.loadForOnDeviceWorker();
      expect(next.testWals, isEmpty);
      expect(WalFileManager.pendingOwnerStamp, _owner);
      await boot();
      expect((await WalFileManager.loadWals()).single.ownerUid, _owner);
      expect(WalFileManager.pendingOwnerStamp, isEmpty);
    }, skip: Platform.isWindows);

    test('upgrade preserves every unsent file in a large queue through restart and rollback', () async {
      final rows = [for (var i = 0; i < 2700; i++) _row(i)];
      writeIndex('wals.json', rows);
      writeIndex('wals_backup.json', rows.take(10).toList());
      for (final sqliteOn in [true, true, false, true]) {
        await boot(sqliteOn: sqliteOn);
        expect(WalFileManager.sqliteIndexActive, sqliteOn);
        final loaded = await WalFileManager.loadWals();
        expect(loaded.map((w) => w.filePath), rows.map((w) => w.filePath));
        expect(loaded.every((w) => w.status == WalStatus.miss && w.ownerUid == _owner), isTrue);
      }
    });

    test('imports wals.json once, verified, and leaves every JSON file byte-identical', () async {
      writeIndex('wals.json', [for (var i = 0; i < 5; i++) _row(i)]);
      writeIndex('wals_backup.json', [for (var i = 0; i < 4; i++) _row(i)]);
      final main = file('wals.json').readAsStringSync(), backup = file('wals_backup.json').readAsStringSync();

      await boot();
      expect(WalFileManager.sqliteIndexActive, isTrue);
      expect((await WalFileManager.loadWals()).map((w) => w.timerStart), [for (var i = 0; i < 5; i++) 1700000000 + i]);
      expect(store((s) => (s.authoritative, s.rowCount, s.meta('migrated_rows'))), (true, 5, '5'));
      expect(file('wals.json').readAsStringSync(), main);
      expect(file('wals_backup.json').readAsStringSync(), backup);

      // A later launch keeps SQLite authoritative even if a stale JSON file changes.
      writeIndex('wals.json', [_row(99)]);
      await boot();
      expect(await WalFileManager.loadWals(), hasLength(5));
    });

    test('replays the JSON journal and falls back to the backup through the normal reader', () async {
      await boot(sqliteOn: false);
      final worker = await WalFileManager.createIndexWorker();
      await worker.apply({0: _row(0).toJson(), 1: _row(1).toJson()}, []);
      await worker.apply({1: (_row(1)..retryCount = 7).toJson()}, [], journal: true);
      worker.close();
      expect(File(walIndexJournalPath(file('wals.json').path)).existsSync(), isTrue);

      await boot();
      final loaded = await WalFileManager.loadWals();
      expect(loaded.singleWhere((w) => w.timerStart == 1700000001).retryCount, 7, reason: 'journal record replayed');

      // Unreadable main index: the JSON reader's own backup fallback feeds the import.
      final first = dir;
      addTearDown(() => first.delete(recursive: true));
      dir = await Directory.systemTemp.createTemp('wal-sqlite-backup-');
      file('wals.json').writeAsStringSync('{"wals": [');
      writeIndex('wals_backup.json', [_row(5), _row(6), _row(7)]);
      await boot();
      expect(await WalFileManager.loadWals(), hasLength(3));
    });

    test('an import that cannot finish keeps this launch on the untouched JSON index', () async {
      writeIndex('wals.json', [_row(1)]);
      Directory(sqlite()).createSync(); // a directory where the database must go
      await boot();
      expect(WalFileManager.sqliteIndexActive, isFalse);
      expect(await WalFileManager.loadWals(), hasLength(1));
    });
  });

  group('ledger persistence (LocalWalSyncImpl)', () {
    test('deltas commit to SQLite: no worker, no wals.json rewrite', () async {
      writeIndex('wals.json', [_row(1)]);
      final before = file('wals.json').readAsStringSync();
      await boot();
      final rows = [for (var i = 0; i < 20; i++) _row(i)];
      final sync = LocalWalSyncImpl(_Listener());
      sync.testWals = rows;
      rows.last.retryCount = 2;
      await sync.persistRetryMetadata(rows.last);
      rows.first.retryCount = 3;
      await sync.persistRetryMetadata(rows.first);
      expect(sync.indexWorkerForTesting, isNull);
      expect(file('wals.json').readAsStringSync(), before);
      expect(File(walIndexJournalPath(file('wals.json').path)).existsSync(), isFalse);
      final stored = await WalFileManager.loadWals();
      expect(stored, hasLength(20));
      expect(stored.singleWhere((w) => w.timerStart == rows.last.timerStart).retryCount, 2);
      expect(stored.singleWhere((w) => w.timerStart == rows.first.timerStart).retryCount, 3);
      await sync.stop();
    });

    test('every SQLite job of a session runs on one persistent worker isolate', () async {
      writeIndex('wals.json', [_row(1)]);
      final worker = WalFileManager.sqliteWorkerForTesting;
      final spawns = worker.spawnCountForTesting;
      await boot();
      final rows = [for (var i = 0; i < 10; i++) _row(i)];
      final sync = LocalWalSyncImpl(_Listener());
      sync.testWals = rows;
      for (final row in rows) {
        row.retryCount = 1;
        await sync.persistRetryMetadata(row);
      }
      for (final row in rows) {
        row.retryCount = 2;
      }
      await Future.wait([for (final row in rows) sync.persistRetryMetadata(row)]);
      final stored = await WalFileManager.loadWals();
      expect(stored.map((w) => w.retryCount), everyElement(2));
      expect(worker.spawnCountForTesting, spawns + 1, reason: 'boot, 20 commits and a read share one isolate');
      await sync.stop();
    });

    // M6B (iPhone, locked): sending the commit closure deep-copied its captures
    // (delta, seed row, ledger) and cost 32.7% of locked CPU. A commit is data.
    test('a commit sends only its own rows as data: no closure, same size at 10 and 5,000 rows', () async {
      Future<List<Object?>> commitMessage(int indexRows) async {
        // The index and the ledger both hold [indexRows] rows; one ledger row changes.
        writeIndex('wals.json', [for (var i = 0; i < indexRows; i++) _row(i, file: 'indexed_$i.bin')]);
        final rows = [for (var i = 0; i < indexRows; i++) _row(i)];
        await boot();
        final sync = LocalWalSyncImpl(_Listener());
        sync.testWals = rows;
        // The ledger's first commit writes every row it holds; the next one only what changed.
        rows[0].retryCount = 1;
        await sync.persistRetryMetadata(rows[0]);
        final worker = WalFileManager.sqliteWorkerForTesting;
        final sent = <Object?>[];
        worker.onRequestForTesting = sent.add;
        addTearDown(() => worker.onRequestForTesting = null);
        rows[7].retryCount = 5;
        await sync.persistRetryMetadata(rows[7]);
        worker.onRequestForTesting = null;
        await sync.stop();
        final stored = await WalFileManager.loadWals();
        expect(stored, hasLength(2 * indexRows));
        expect(stored.singleWhere((w) => w.filePath == rows[7].filePath).retryCount, 5,
            reason: 'the awaited commit is on disk');
        final commits = sent.cast<List<Object?>>().where((m) => m[0] == WalSqliteOp.commit.index).toList();
        expect(commits, hasLength(1));
        return commits.single;
      }

      void expectPlainData(Object? value) {
        if (value == null || value is String || value is num || value is bool) return;
        if (value is List) return value.forEach(expectPlainData);
        if (value is Map) {
          value.keys.forEach(expectPlainData);
          return value.values.forEach(expectPlainData);
        }
        fail('not plain data: ${value.runtimeType}');
      }

      final small = await commitMessage(10);
      await WalFileManager.resetIndexStoreForTesting();
      for (final entity in dir.listSync()) {
        entity.deleteSync(recursive: true);
      }
      final large = await commitMessage(5000);
      expectPlainData(small);
      expectPlainData(large);
      final smallBytes = utf8.encode(jsonEncode(small)).length;
      final largeBytes = utf8.encode(jsonEncode(large)).length;
      expect(smallBytes, lessThan(4096), reason: 'one changed row and its original');
      expect(largeBytes, smallBytes, reason: 'the message does not grow with the index');
    });

    test('rows keep the JSON index order: imports, updates and moved identities keep their place', () async {
      writeIndex('wals.json', [_row(3), _row(1), _row(2)]);
      await boot();
      final loaded = await WalFileManager.loadWals();
      expect(loaded.map((w) => w.timerStart - 1700000000), [3, 1, 2]);
      final inventory = WalIndexInventory()..primeLoaded(loaded);
      final tracked = inventory.track(loaded);
      loaded[0].retryCount = 1;
      loaded[1].filePath = 'audio_moved.bin';
      tracked.add(_row(0));
      await WalFileManager.commitSqliteDelta(inventory.takeDelta(), inventory.seedRow, null);
      expect((await WalFileManager.loadWals()).map((w) => (w.timerStart - 1700000000, w.filePath)), [
        (3, 'audio_device_opus_16000_1_fs160_3.bin'),
        (1, 'audio_moved.bin'),
        (2, 'audio_device_opus_16000_1_fs160_2.bin'),
        (0, 'audio_device_opus_16000_1_fs160_0.bin'),
      ]);
    });

    test('a fresh install (empty load) still takes the single-writer path', () async {
      await boot();
      expect(await WalFileManager.loadWals(), isEmpty);
      final inventory = WalIndexInventory()..primeLoaded(const []);
      inventory.track([_row(1)]);
      final state = await WalFileManager.commitSqliteDelta(inventory.takeDelta(), inventory.seedRow, null);
      expect(state?.rebased, isFalse);
    });

    test('a loaded ledger adopts the stored rows without rewriting any of them', () async {
      writeIndex('wals.json', [for (var i = 0; i < 30; i++) _row(i)]);
      await boot();
      final loaded = await WalFileManager.loadWals();
      final inventory = WalIndexInventory()..primeLoaded(loaded);
      inventory.track(loaded);
      expect(inventory.takeDelta().isEmpty, isTrue);
      loaded[3].retryCount = 1;
      final delta = inventory.takeDelta();
      expect(delta.changed, hasLength(1));
      final state = await WalFileManager.commitSqliteDelta(delta, inventory.seedRow, null);
      expect(state?.rebased, isFalse, reason: 'single writer: the optimistic generation check held');
    });
  });

  test('a deleted row saved before a field existed does not come back after a restart', () async {
    writeIndex('wals.json', [_row(2)]);
    await boot();
    final old = _row(1).toJson()..remove('upload_refusal_last_attempt_at');
    store((s) => s.applyDelta(changed: [(row: old, original: null)]));

    final loaded = await WalFileManager.loadWals();
    final inventory = WalIndexInventory()..primeLoaded(loaded);
    final tracked = inventory.track(loaded);
    tracked.remove(tracked.singleWhere((w) => w.filePath == old['file_path']));
    await WalFileManager.commitSqliteDelta(inventory.takeDelta(), inventory.seedRow, null);

    await boot();
    expect([for (final wal in await WalFileManager.loadWals()) wal.filePath], [_row(2).filePath]);
  });

  group('dual writer (foreground + headless engine)', () {
    test('a peer commit rebases field by field; the same field changed twice conflicts and applies nothing', () async {
      writeIndex('wals.json', [_row(1), _row(2)]);
      await boot();
      final a = await WalFileManager.loadWals(), b = await WalFileManager.loadWals();
      final inventoryA = WalIndexInventory()..primeLoaded(a), inventoryB = WalIndexInventory()..primeLoaded(b);
      inventoryA.track(a);
      final trackedB = inventoryB.track(b);

      a.first.retryCount = 5;
      final stateA = await WalFileManager.commitSqliteDelta(inventoryA.takeDelta(), inventoryA.seedRow, null);
      expect(stateA!.rebased, isFalse);

      b.first.status = WalStatus.corrupted;
      final stateB = await WalFileManager.commitSqliteDelta(inventoryB.takeDelta(), inventoryB.seedRow, null);
      expect(stateB!.rebased, isTrue, reason: 'B saw A commit after its load');
      final merged = (await WalFileManager.loadWals()).first;
      expect((merged.retryCount, merged.status), (5, WalStatus.corrupted), reason: 'neither edit lost');

      b.first.retryCount = 9; // B never saw A's 5
      final conflict = inventoryB.takeDelta();
      await expectLater(
          WalFileManager.commitSqliteDelta(conflict, inventoryB.seedRow, stateB), throwsA(isA<WalSqliteConflict>()));
      expect((await WalFileManager.loadWals()).first.retryCount, 5, reason: 'conflicting delta rolled back');

      // B removing a row A changed since B read it must not delete A's commit.
      a[1].retryCount = 1;
      await WalFileManager.commitSqliteDelta(inventoryA.takeDelta(), inventoryA.seedRow, stateA);
      trackedB.remove(b[1]);
      await expectLater(WalFileManager.commitSqliteDelta(inventoryB.takeDelta(), inventoryB.seedRow, stateB),
          throwsA(isA<WalSqliteConflict>()));
      expect(await WalFileManager.loadWals(), hasLength(2));
    });

    test('a headless engine follows the on-disk authority and never reads the kill switch', () async {
      writeIndex('wals.json', [_row(1)]);
      await boot(sqliteOn: false, follow: true);
      expect(WalFileManager.sqliteIndexActive, isFalse);
      expect(File(sqlite()).existsSync(), isFalse, reason: 'a follower never creates or imports the store');
      await boot();
      await boot(sqliteOn: false, follow: true);
      expect(WalFileManager.sqliteIndexActive, isTrue);
    });
  });

  group('rollback writeback (wal_sqlite_store_off = true)', () {
    test('writes every row and checkpoint back to JSON before the JSON writers run, losing nothing', () async {
      writeIndex('wals.json', [_row(1)]);
      File(walIndexJournalPath(file('wals.json').path)).writeAsStringSync('stale journal');
      await boot();
      final sync = LocalWalSyncImpl(_Listener());
      final rows = [_row(1), _row(2), _row(3)];
      sync.testWals = rows;
      rows[2].retryCount = 4;
      await sync.persistRetryMetadata(rows[2]);
      await sync.stop();
      await custodyStore().saveJson('omi-1', RingCustodyCheckpoint(deviceId: 'omi-1', ringId: 0x42).toJson());

      await boot(sqliteOn: false);
      expect(WalFileManager.sqliteIndexActive, isFalse);
      for (final name in ['wals.json', 'wals_backup.json']) {
        final rowsOnDisk = (jsonDecode(file(name).readAsStringSync())['wals'] as List).cast<Map>();
        expect(rowsOnDisk, hasLength(3), reason: name);
        expect(rowsOnDisk.singleWhere((r) => r['timer_start'] == 1700000003)['retry_count'], 4, reason: name);
      }
      expect(File(walIndexJournalPath(file('wals.json').path)).existsSync(), isFalse);
      expect(store((s) => s.authoritative), isFalse);
      expect(store((s) => s.allCustodyCheckpoints()), isEmpty);
      expect((await WalFileManager.loadWals()).singleWhere((w) => w.timerStart == 1700000003).retryCount, 4);
      expect((await custodyStore().load('omi-1'))?.ringId, 0x42, reason: 'checkpoint back in its JSON file');

      // The JSON writers own the index now; turning SQLite back on imports their changes.
      final legacy = await WalFileManager.loadWals();
      legacy.first.retryCount = 8;
      await WalFileManager.saveWals(legacy);
      await boot();
      expect((await WalFileManager.loadWals()).first.retryCount, 8);
    });
  });

  group('readers', () {
    late Wal wal;
    late CustodyWalRef ref;
    late File receipt;
    late List<int> receiptBytes;

    Future<void> seedReceiptRow() async {
      final id = LiveWalReceipt.newId();
      final name = LiveWalReceipt.uniqueName('audio_device_opus_16000_1_fs160_1.bin', id);
      wal = Wal(
          codec: BleAudioCodec.opus,
          timerStart: 1,
          seconds: 1,
          totalFrames: 1,
          status: WalStatus.synced,
          storage: WalStorage.disk,
          device: 'device',
          ownerUid: _owner,
          liveRingId: 7,
          liveOrdinalStart: 0,
          liveOrdinalEnd: 1,
          liveDeviceId: 'device',
          filePath: name,
          liveFileWriteId: id,
          capturedOnDeviceOnly: false);
      wal.fileSha256 = await LiveWalReceipt.prepare(file(name), wal, id, [1, 2]);
      await file(name).writeAsBytes([1, 2]);
      ref = CustodyWalRef(
          fileName: name,
          bytes: 2,
          frames: 1,
          ownerUid: _owner,
          liveDeviceId: 'device',
          liveRingId: 7,
          liveOrdinalStart: 0,
          liveOrdinalEnd: 1,
          fileSha256: wal.fileSha256);
      receipt = File('${LiveWalReceipt.directory(dir).path}/$name.json');
      receiptBytes = await receipt.readAsBytes();
    }

    test('keyed projections preserve order and never grant release from a partial scan', () async {
      await seedReceiptRow();
      final rows = [wal, _row(42), _row(3, owner: 'other')];
      writeIndex('wals.json', rows);
      await boot();
      custodyLookupOverride = true;
      final db = sqlite3.open(sqlite());
      addTearDown(db.dispose);
      final stored = db.select('SELECT row_key, payload_json FROM wals ORDER BY seq');
      final keys = stored.map((r) => r['row_key']).toList();
      expect(keys, hasLength(3));
      final snapshot = walSqliteProjectionsSync(sqlite());
      expect(snapshot.keys, keys);
      expect(snapshot.rows.map((r) => r.custody?.custodyPath), rows.map((w) => w.filePath));

      void replaceMiddle(String payload) =>
          db.execute('UPDATE wals SET payload_json=? WHERE row_key=?', [payload, keys[1]]);
      replaceMiddle('{');
      final seen = <String>[];
      expect(() => store((s) => s.visitKeyedRows((key, _) => seen.add(key))), throwsFormatException);
      expect(seen, [keys.first], reason: 'the first row is consumed before the second is decoded');
      expect(() => walSqliteProjectionsSync(sqlite()), throwsFormatException);
      final custody = PendantRingCustody();
      final incomplete = await custody.createReadValidator();
      expect(await incomplete(ref), isFalse, reason: 'even the valid first file must stay on the pendant');
      expect(await receipt.readAsBytes(), receiptBytes);

      replaceMiddle(stored[1]['payload_json'] as String);
      final complete = await custody.createReadValidator();
      expect(await complete(ref), isTrue, reason: 'the same proof passes after a complete scan');
      expect(await incomplete(ref), isFalse);
    });

    test('receipt retirement and pendant custody read SQLite, never the stale JSON', () async {
      await seedReceiptRow();
      writeIndex('wals.json', [wal]);
      writeIndex('wals_backup.json', [wal]);
      await boot();
      custodyLookupOverride = true;
      expect(await walFileManagerCustodyValidator(ref), isTrue);
      await WalFileManager.retireCommittedLiveWalReceipts();
      expect(await receipt.exists(), isFalse, reason: 'committed in SQLite: retired');

      // Remove the row from SQLite only; both JSON files still name it.
      final loaded = await WalFileManager.loadWals();
      final inventory = WalIndexInventory()..primeLoaded(loaded);
      final tracked = inventory.track(loaded);
      tracked.clear();
      final reads = WalFileManager.indexReadsForTesting;
      await WalFileManager.commitSqliteDelta(inventory.takeDelta(), inventory.seedRow, null);
      expect(await walFileManagerCustodyValidator(ref), isFalse, reason: 'custody follows SQLite');
      expect(await (await PendantRingCustody().createReadValidator())(ref), isFalse);
      expect(WalFileManager.indexReadsForTesting, reads, reason: 'the projection mirror advanced in place');
      await receipt.writeAsBytes(receiptBytes);
      await WalFileManager.retireCommittedLiveWalReceipts();
      expect(await receipt.exists(), isTrue, reason: 'not in SQLite: the receipt keeps its authority');
    });

    test('purge snapshot and batch-journal purge protect SQLite rows as well as every JSON copy', () async {
      const device = 'omimobilebatchaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa';
      String batch(int n) => 'audio_${device}_opus_16000_1_fs320_$n.bin';
      await boot();
      await WalFileManager.saveWals([_row(1, file: batch(1))]); // only SQLite names batch 1
      writeIndex('wals_backup.json', [_row(2, file: batch(2))]); // a pre-import backup row
      writeIndex('wals.json.corrupt-1', [_row(3, file: 'audio_quarantined.bin')]);

      final snapshot = (await WalFileManager.captureLiveWalPurgeSnapshot())!;
      expect(
          snapshot.basenames, containsAll([batch(1).toLowerCase(), batch(2).toLowerCase(), 'audio_quarantined.bin']));

      for (final n in [1, 2, 3]) {
        file(batch(n)).writeAsBytesSync([1]);
        file('${batch(n)}.batch-journal')
            .writeAsStringSync(jsonEncode({'file_path': batch(n), 'owner_uid': 'deleted', 'device': device}));
      }
      expect(await WalFileManager.purgeDeletedBatchJournals({'deleted'}, mayDelete: (_) => true), 1);
      expect(file(batch(1)).existsSync(), isTrue, reason: 'a SQLite row names it');
      expect(file(batch(2)).existsSync(), isTrue, reason: 'a JSON copy still names it: kept, never released');
      expect(file(batch(3)).existsSync(), isFalse, reason: 'unindexed audio of the deleted account');
    });

    test('a live receipt supplies ownership without overriding another owner or authorizing cleanup', () async {
      await boot();
      await seedReceiptRow();
      Future<Object?> coverage(String owner) async {
        final census = await captureRecordingCensus(
          documents: dir.path,
          phoneSeconds: 1800000000,
          memoryBuckets: {'active': []},
          currentOwner: owner,
          dryRunObservation: (at: DateTime.utc(2027), reclaimOff: true),
        );
        expect(census.orphans, isEmpty);
        return census.dryRun!['offline_sync_coverage'];
      }

      const ambiguous = {'proven_unsent': 0, 'ambiguous': 1, 'unknown_owner': 0, 'sqlite_rows': 0};
      const unknown = {'proven_unsent': 0, 'ambiguous': 0, 'unknown_owner': 1, 'sqlite_rows': 0};
      expect(await coverage(_owner), ambiguous);
      expect(await coverage('other'), unknown);
      writeIndex('wals_backup.json', [_row(21, owner: 'other', file: wal.filePath)]);
      expect(await coverage('other'), unknown);
      expect(await coverage(_owner), unknown);
      expect(await receipt.readAsBytes(), receiptBytes);
      expect(store((s) => s.rowCount), 0);
    });

    test('count disk audio outside SQLite independently of backup references and ownership', () async {
      Future<Map<String, Object?>> scan() async {
        final census = await captureRecordingCensus(
          documents: dir.path,
          phoneSeconds: 1800000000,
          memoryBuckets: {'active': []},
          currentOwner: _owner,
          dryRunObservation: (at: DateTime.utc(2027), reclaimOff: true),
        );
        return census.dryRun!;
      }

      const field = 'audio_files_outside_sqlite';
      expect((await scan())[field], isNull);
      await boot();
      await WalFileManager.saveWals([_row(1, file: 'AUDIO_old_1.bin', owner: 'another')]);
      file('audio_old_1.bin').writeAsBytesSync([1]);
      file('audio_empty_3.bin').createSync();
      file('audio_temp_4.bin.part').writeAsBytesSync([1]);
      expect((await scan())[field], 0);
      final old = [for (var i = 0; i < 2700; i++) _row(i + 10, file: 'audio_legacy_$i.bin')];
      writeIndex('wals_backup.json', old);
      for (final wal in old) {
        file(wal.filePath!).writeAsBytesSync([1]);
      }
      final report = await scan();
      expect(report[field], 2700);
      expect(report['offline_sync_coverage'],
          {'proven_unsent': 0, 'ambiguous': 2700, 'unknown_owner': 0, 'sqlite_rows': 1});
      expect(report['snapshot_candidate_files'], 0);
      expect(jsonEncode(report), isNot(contains('audio_legacy')));
      expect(store((s) => s.rowCount), 1);
      file('audio_unknown_5.wav').writeAsBytesSync([1]);
      writeIndex('wals.json', [_row(101, owner: 'different', file: 'audio_legacy_1.bin')]);
      expect((await scan())['offline_sync_coverage'],
          {'proven_unsent': 0, 'ambiguous': 2699, 'unknown_owner': 2, 'sqlite_rows': 1});
      file('wals_backup.json').writeAsStringSync('{');
      expect((await scan())[field], isNull);
      expect(file('audio_legacy_2699.bin').readAsBytesSync(), [1]);
    });

    test('orphan census counts SQLite rows and checkpoints as references', () async {
      await boot();
      await WalFileManager.saveWals([_row(1, file: 'audio_indexed_1.bin')]);
      store((s) => s.putCustodyCheckpoint('omi-1', 1, {
            'version': 1,
            'device_id': 'omi-1',
            'live_ranges': [],
            'ring_ranges': [
              {
                'start_seq': 0,
                'end_seq': 1,
                'wals': [
                  {'file': 'audio_ring_2.bin', 'bytes': 1, 'frames': 1}
                ],
              }
            ],
          }));
      for (final name in ['audio_indexed_1.bin', 'audio_ring_2.bin', 'audio_orphan_3.bin']) {
        file(name).writeAsBytesSync([1, 0, 0, 0, 1]);
      }
      final census = await captureRecordingCensus(
          documents: dir.path, phoneSeconds: 1800000000, memoryBuckets: {'active': []}, bounded: false);
      expect([for (final orphan in census.orphans) orphan.filePath.split('/').last], ['audio_orphan_3.bin']);
      final buckets = census.summary['buckets'] as Map;
      expect((buckets['sqlite_index'] as Map)['rows'], 1);
    });
  });

  group('PendantCustodyStore checkpoints (SCA-7213)', () {
    test('first read imports the JSON file; saves and deletes go to SQLite only', () async {
      await boot();
      final json = File('${dir.path}/$pendantCustodyDirectoryName/${pendantCustodyFileName('omi-1')}')
        ..createSync(recursive: true)
        ..writeAsStringSync(
            jsonEncode({'version': 1, ...RingCustodyCheckpoint(deviceId: 'omi-1', ringId: 1).toJson()}));
      final before = json.readAsStringSync();
      final custody = custodyStore();
      expect((await custody.load('omi-1'))?.ringId, 1);
      expect(store((s) => s.custodyCheckpoint('omi-1')?['ring_id']), isNotNull);

      await custody.saveJson('omi-1', RingCustodyCheckpoint(deviceId: 'omi-1', ringId: 2).toJson());
      expect((await custodyStore().load('omi-1'))?.ringId, 2);
      expect(json.readAsStringSync(), before, reason: 'no temp-file rewrite; the JSON copy is the rollback backup');
      expect(File('${json.path}.tmp').existsSync(), isFalse);

      await custody.delete('omi-1');
      expect(await custodyStore().load('omi-1'), isNull);
      expect(json.existsSync(), isFalse, reason: 'a deleted checkpoint cannot be re-imported');
    });

    test('without an authoritative store the JSON file stays the checkpoint', () async {
      final custody = custodyStore();
      await custody.saveJson('omi-1', RingCustodyCheckpoint(deviceId: 'omi-1', ringId: 3).toJson());
      expect(File(sqlite()).existsSync(), isFalse);
      expect((await custodyStore().load('omi-1'))?.ringId, 3);
    });

    test('failed kill-switch relinquish keeps SQLite authoritative so new saves are not lost (F2)', () async {
      await boot();
      await WalFileManager.saveWals([_row(1, file: 'audio_before_1.bin')]);
      expect(WalFileManager.sqliteIndexActive, isTrue);

      // Force relinquish to fail mid-export (after wals_backup.json, before wals.json).
      final blockingTmp = Directory('${dir.path}/wals.json.tmp')..createSync();
      await boot(sqliteOn: false);
      expect(
        WalFileManager.sqliteIndexActive,
        isTrue,
        reason: 'SQLite kept authority when relinquish failed; must not split-brain onto JSON',
      );

      // Subsequent saves still commit durably to SQLite while the fault persists.
      await WalFileManager.saveWals([_row(1, file: 'audio_before_1.bin'), _row(2, file: 'audio_after_2.bin')]);

      // Clearing the fault lets the next kill-switch launch relinquish both rows cleanly to JSON.
      blockingTmp.deleteSync();
      await boot(sqliteOn: false);
      expect(WalFileManager.sqliteIndexActive, isFalse);
      final loaded = await WalFileManager.loadWals();
      expect(loaded.map((w) => w.filePath).toSet(), {'audio_before_1.bin', 'audio_after_2.bin'});
    });

    test('unreadable SQLite store fails closed and does not fall back to JSON (F2)', () async {
      // An existing but unreadable wal_index.sqlite has unknown authority: must NOT switch to JSON.
      File(sqlite()).writeAsStringSync('not a valid sqlite database');
      expect(walSqliteAuthorityStateSync(sqlite()), isNull);
      await boot(sqliteOn: false);
      expect(
        WalFileManager.sqliteIndexActive,
        isTrue,
        reason: 'unreadable authority check must fail closed on SQLite rather than writing to stale JSON',
      );
    });
  });

  group('Android background batch journal writer-to-reader SQLite handover', () {
    test(
      'recovers both Opus formats into SQLite, survives two restarts and owner switch, and blocks stale sidecar replay over warm terminal and cold rows',
      () async {
        final fixtures = loadAndroidHandoverFixtures();
        final fs160Torn = fixtures['opus_fs160_checkpoint_tail_torn']!;
        final fs320Torn = fixtures['opus_fs320_checkpoint_tail_torn']!;
        final fs160Job = fixtures['opus_fs160_persisted_job']!;
        final fs320Job = fixtures['opus_fs320_persisted_job']!;
        final allFixtures = [fs160Torn, fs320Torn, fs160Job, fs320Job];

        SharedPreferences.setMockInitialValues({'uid': 'owner-a'});
        await SharedPreferencesUtil.init();
        final previousWarmTerminal = WalFileManager.warmTerminalRows;
        addTearDown(() => WalFileManager.warmTerminalRows = previousWarmTerminal);

        // 1. Materialize genuine frozen Android writer artifacts into Documents and boot SQLite index.
        await boot();
        for (final fixture in allFixtures) {
          await fixture.writeTo(dir);
        }

        // 2. First real Flutter recovery via WalFileManager.loadWals() -> commit to SQLite.
        final recovered = await WalFileManager.loadWals();
        expect(recovered, hasLength(4));
        final byFile = {for (final wal in recovered) wal.filePath!: wal};
        expect(byFile[fs160Torn.audioFilename]!.status, WalStatus.miss);
        expect(byFile[fs160Torn.audioFilename]!.codec, BleAudioCodec.opus);
        expect(byFile[fs160Torn.audioFilename]!.frameSize, 160);
        expect(byFile[fs160Torn.audioFilename]!.totalFrames, fs160Torn.expectedCompleteFrames);
        expect(byFile[fs160Torn.audioFilename]!.audioEvidence, isNull);
        expect(file(fs160Torn.audioFilename).readAsBytesSync(), fs160Torn.expectedCompleteAudioBytes);
        expect(file('${fs160Torn.audioFilename}.torn').readAsBytesSync(), fs160Torn.rawAudioBytes);

        expect(byFile[fs320Torn.audioFilename]!.status, WalStatus.miss);
        expect(byFile[fs320Torn.audioFilename]!.codec, BleAudioCodec.opusFS320);
        expect(byFile[fs320Torn.audioFilename]!.frameSize, 320);
        expect(byFile[fs320Torn.audioFilename]!.totalFrames, fs320Torn.expectedCompleteFrames);
        expect(byFile[fs320Torn.audioFilename]!.audioEvidence, isNull);
        expect(file(fs320Torn.audioFilename).readAsBytesSync(), fs320Torn.expectedCompleteAudioBytes);
        expect(file('${fs320Torn.audioFilename}.torn').readAsBytesSync(), fs320Torn.rawAudioBytes);

        expect(byFile[fs160Job.audioFilename]!.status, WalStatus.uploaded);
        expect(byFile[fs160Job.audioFilename]!.jobId, fs160Job.jobId);
        expect(byFile[fs160Job.audioFilename]!.uploadedAt, fs160Job.uploadedAt);
        expect(byFile[fs160Job.audioFilename]!.audioEvidence, isNull);
        expect(byFile[fs320Job.audioFilename]!.status, WalStatus.uploaded);
        expect(byFile[fs320Job.audioFilename]!.jobId, fs320Job.jobId);
        expect(byFile[fs320Job.audioFilename]!.uploadedAt, fs320Job.uploadedAt);
        expect(byFile[fs320Job.audioFilename]!.audioEvidence, isNull);

        await WalFileManager.saveWals(recovered);
        expect(store((s) => s.rowCount), 4);

        // 3. Restart #1 with sidecars still present: exact 1 row per file, no duplicate upload or inferred receipt.
        await boot(follow: true);
        final afterRestart1 = await WalFileManager.loadWals();
        expect(afterRestart1, hasLength(4));
        expect(store((s) => s.rowCount), 4);
        final restart1ByFile = {for (final wal in afterRestart1) wal.filePath!: wal};
        for (final fixture in allFixtures) {
          final wal = restart1ByFile[fixture.audioFilename]!;
          expect(wal.ownerUid, 'owner-a');
          expect(file(fixture.audioFilename).readAsBytesSync(), fixture.expectedCompleteAudioBytes);
          expect(wal.audioEvidence, isNull);
        }
        expect(restart1ByFile[fs160Job.audioFilename]!.jobId, fs160Job.jobId);
        expect(restart1ByFile[fs320Job.audioFilename]!.jobId, fs320Job.jobId);

        // 4. Finalize fs320Job (older) and fs160Job (newer) as terminal synced rows with distinct evidence,
        //    plus a newer terminal row so warmTerminalRows=2 keeps fs160Job warm and pushes fs320Job cold.
        final warmSynced = restart1ByFile[fs160Job.audioFilename]!
          ..timerStart = 1766850200
          ..status = WalStatus.synced
          ..syncedAt = 1766850210
          ..conversationId = 'conv-warm-fs160'
          ..audioEvidence = WalAudioEvidence.transcriptOnly;
        final coldSynced = restart1ByFile[fs320Job.audioFilename]!
          ..timerStart = 1766850030
          ..status = WalStatus.synced
          ..syncedAt = 1766850060
          ..conversationId = 'conv-cold-fs320'
          ..audioEvidence = WalAudioEvidence.serverAudio;
        final newestTerminal = _row(
          900,
          owner: 'owner-a',
          status: WalStatus.synced,
          file: 'audio_device_opus_16000_1_fs160_newest.bin',
        )
          ..timerStart = 1766850300
          ..syncedAt = 1766850310
          ..audioEvidence = WalAudioEvidence.serverAudio;
        await WalFileManager.saveWals([...afterRestart1, newestTerminal]);
        expect(store((s) => s.rowCount), 5);

        // 5. Replay stale persisted-job sidecars over BOTH the warm terminal row and the cold row, then Restart #2.
        WalFileManager.warmTerminalRows = 2;
        await fs160Job.writeSidecarOnly(dir);
        await fs320Job.writeSidecarOnly(dir);
        await boot(follow: true);
        final afterRestart2 = await WalFileManager.loadWals();
        expect(store((s) => s.rowCount), 5, reason: 'stale sidecar replay must never create duplicate rows');

        final restart2ByFile = {for (final wal in afterRestart2) wal.filePath!: wal};
        // Warm terminal row stayed synced with transcriptOnly evidence intact.
        final warmReloaded = restart2ByFile[warmSynced.filePath!]!;
        expect(warmReloaded.status, WalStatus.synced);
        expect(warmReloaded.audioEvidence, WalAudioEvidence.transcriptOnly);
        expect(warmReloaded.jobId, fs160Job.jobId);
        expect(warmReloaded.conversationId, 'conv-warm-fs160');
        expect(warmReloaded.ownerUid, 'owner-a');
        // Cold terminal row stayed cold (not resurrected into working set) and intact in SQLite.
        expect(restart2ByFile.containsKey(coldSynced.filePath!), isFalse);
        final allSqliteRows = store((s) => [for (final r in s.allRows()) Wal.fromJson(r)]);
        expect(allSqliteRows.where((w) => w.filePath == coldSynced.filePath), hasLength(1));
        final coldReloaded = allSqliteRows.singleWhere((w) => w.filePath == coldSynced.filePath);
        expect(coldReloaded.status, WalStatus.synced);
        expect(coldReloaded.audioEvidence, WalAudioEvidence.serverAudio);
        expect(coldReloaded.jobId, fs320Job.jobId);
        expect(coldReloaded.conversationId, 'conv-cold-fs320');
        expect(coldReloaded.ownerUid, 'owner-a');

        // 6. Switch owner to owner-b and replay a cross-owner stale sidecar over an owner-a file.
        await WalFileManager.stampOwnerlessCold('owner-a', signOut: true);
        SharedPreferencesUtil().uid = 'owner-b';
        await fs160Torn.writeSidecarOnly(dir, journalOverrides: {
          'owner_uid': 'owner-b',
          'job_id': 'bp_wrong_owner_job',
          'syncJobId': 'bp_wrong_owner_job',
          'status': 'uploaded',
          'uploaded_at': 1766850999,
        });
        await boot(follow: true);
        final afterOwnerSwitch = await WalFileManager.loadWals();
        final finalSqliteRows = store((s) => [for (final r in s.allRows()) Wal.fromJson(r)]);
        expect(finalSqliteRows, hasLength(5), reason: 'owner switch + cross-owner sidecar must not duplicate rows');
        for (final fixture in allFixtures) {
          final matching = finalSqliteRows.where((w) => w.filePath == fixture.audioFilename).toList();
          expect(matching, hasLength(1));
          expect(matching.single.ownerUid, 'owner-a', reason: 'owner-b must never adopt owner-a custody');
        }
        final tornAfterSwitch = afterOwnerSwitch.singleWhere((w) => w.filePath == fs160Torn.audioFilename);
        expect(tornAfterSwitch.ownerUid, 'owner-a');
        expect(tornAfterSwitch.status, WalStatus.miss);
        expect(tornAfterSwitch.jobId, isNull);
        expect(file(fs160Torn.audioFilename).readAsBytesSync(), fs160Torn.expectedCompleteAudioBytes);
      },
    );
  });
}
