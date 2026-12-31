// Someone whose recordings never leave the phone can have a hundred thousand of them. A launch reads
// their index in parts, and damaged rows reserve their files without hiding unrelated recordings.
import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/recording_inventory.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_cold_history.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/services/wals/wal_sqlite_index.dart';
import 'package:omi/services/wals/wal_sqlite_mode.dart';
import 'package:omi/services/wals/wal_sqlite_store.dart';
import 'package:omi/utils/wal_cleanup_worker.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:sqlite3/sqlite3.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class _NoTimer implements Timer {
  @override
  void cancel() {}
  @override
  bool get isActive => true;
  @override
  int get tick => 0;
}

const _t0 = 1700000000;

Wal _row(int n, {WalStatus status = WalStatus.miss, String device = 'omi-1', WalStorage? original, int? ring}) => Wal(
      timerStart: _t0 + n * 60,
      codec: BleAudioCodec.opus,
      seconds: 60,
      totalFrames: 3000,
      status: status,
      storage: WalStorage.disk,
      originalStorage: original,
      device: device,
      ownerUid: 'owner-a',
      filePath: 'audio_omi1_opus_16000_1_fs160_$n.bin',
      capturedOnDeviceOnly: false,
      syncedAt: status == WalStatus.synced ? _t0 + n * 60 + 120 : 0,
      audioEvidence: status == WalStatus.synced ? WalAudioEvidence.serverAudio : null,
    )..downloadRingId = ring;

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory dir;
  late int partRows;
  final ledgers = <LocalWalSyncImpl>[];

  T store<T>(T Function(WalSqliteStore store) use) => withWalSqliteStore(walSqlitePath(dir.path), use);
  List<int> starts(Iterable<Wal> wals) => [for (final w in wals) (w.timerStart - _t0) ~/ 60];

  void raw(String sql) {
    final db = sqlite3.open(walSqlitePath(dir.path));
    db.execute(sql);
    db.dispose();
  }

  void damage(int n, {String payload = '{"timer_start": 17'}) =>
      raw("UPDATE wals SET payload_json='$payload' WHERE timer_start=${_t0 + n * 60}");

  Future<void> seed(List<Wal> rows) async {
    walSqliteStoreOverride = true;
    await WalFileManager.resetIndexStoreForTesting();
    await WalFileManager.init();
    store((s) => s.replaceAll([for (final wal in rows) wal.toJson()]));
  }

  Future<LocalWalSyncImpl> launch() async {
    final sync = LocalWalSyncImpl(_Listener(), freeDiskBytes: () async => 64 << 30, periodic: (_, __) => _NoTimer());
    ledgers.add(sync);
    sync.start();
    await sync.walReady;
    await pumpEventQueue(times: 20);
    return sync;
  }

  setUp(() async {
    partRows = WalFileManager.ledgerPartRows;
    dir = await Directory.systemTemp.createTemp('wal-launch-load-');
    SharedPreferences.setMockInitialValues({'uid': 'owner-a', 'unlimitedLocalStorageEnabled': true});
    await SharedPreferencesUtil.init();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), (_) async => dir.path);
    WalFileManager.liveWalReceiptMaintenanceDelay = const Duration(days: 1);
  });

  tearDown(() async {
    for (final sync in ledgers) {
      await sync.stop();
    }
    ledgers.clear();
    WalFileManager.ledgerPartRows = partRows;
    WalFileManager.sqliteReaderForTesting.onRequestForTesting = null;
    WalFileManager.sqliteWorkerForTesting.onRequestForTesting = null;
    walSqliteStoreOverride = false;
    WalFileManager.cancelLiveWalReceiptMaintenanceForTesting();
    await WalFileManager.resetIndexStoreForTesting();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), null);
    await dir.delete(recursive: true);
  });

  /// Calls [onPart] with the number of the part about to be read.
  void watchParts(void Function(int part) onPart) {
    var parts = 0;
    void seen(Object? message) {
      if (message is List && message.first == WalSqliteOp.read.index) {
        expect(message, hasLength(8), reason: 'a launch must never issue an unbounded read');
        expect(message.last, WalFileManager.ledgerPartRows);
        onPart(++parts);
      }
    }

    WalFileManager.sqliteWorkerForTesting.onRequestForTesting = seen;
    WalFileManager.sqliteReaderForTesting.onRequestForTesting = seen;
  }

  for (final rows in [0, 1, 6, 7, 8, 21, 25]) {
    test('$rows recordings in parts of 7: each once, in order, as one read gives them', () async {
      await seed([for (var i = 0; i < rows; i++) _row(i)]);
      WalFileManager.ledgerPartRows = 7;
      var parts = 0;
      watchParts((part) => parts = part);
      final sync = await launch();
      expect(starts(sync.testWals), [for (var i = 0; i < rows; i++) i]);
      expect([for (final w in sync.testWals) w.loadedIndexToken], [for (var i = 0; i < rows; i++) i]);
      expect(parts, rows ~/ 7 + 1);
    });
  }

  test('saved edits are shared across pages only within the same owner and revision', () async {
    WalFileManager.ledgerPartRows = 2;
    final rows = [for (var i = 0; i < 5; i++) _row(i)];
    for (final (i, wal) in rows.indexed) {
      wal.onDeviceConversation = {
        'id': 'shared',
        'text': [i == 3 ? 'edit' : 'first']
      };
    }
    rows[2].ownerUid = 'owner-b';
    await seed(rows);
    final loaded = await WalFileManager.loadWals();
    final texts = [for (final wal in loaded) wal.onDeviceConversation!['text'] as List];
    expect(texts.map((text) => text.single), ['first', 'first', 'first', 'edit', 'first']);
    expect(texts.first, same(texts.last));
    expect(texts.first, isNot(same(texts[2])));
    expect(() => texts.first.clear(), throwsUnsupportedError);
  });

  test('rows that share a place in the order are not lost between two parts', () async {
    await seed([for (var i = 0; i < 20; i++) _row(i)]);
    raw('UPDATE wals SET seq=5');
    WalFileManager.ledgerPartRows = 3;
    final sync = await launch();
    expect(starts(sync.testWals)..sort(), [for (var i = 0; i < 20; i++) i]);
  });

  test('every waiting recording is loaded, of the finished ones only the newest', () async {
    await seed([
      for (var i = 0; i < 30; i++) _row(i),
      for (var i = 30; i < 330; i++) _row(i, status: WalStatus.synced),
    ]);
    WalFileManager.ledgerPartRows = 50;
    final sync = await launch();
    final loaded = starts(sync.testWals);
    expect(loaded.where((n) => n < 30), hasLength(30));
    expect(loaded.where((n) => n >= 30), [for (var i = 130; i < 330; i++) i]);
    expect(WalFileManager.sqliteColdBefore, _t0 + 130 * 60);
  });

  test('a mixed first page and its continuation share the same order when sequence numbers tie', () async {
    await seed([for (var i = 0; i < 240; i++) _row(i, status: i.isEven ? WalStatus.miss : WalStatus.synced)]);
    raw('UPDATE wals SET seq=1');
    final previous = WalFileManager.warmTerminalRows;
    addTearDown(() => WalFileManager.warmTerminalRows = previous);
    WalFileManager.warmTerminalRows = 10;
    WalFileManager.ledgerPartRows = 13;
    final sync = await launch();
    final loaded = starts(sync.testWals);
    expect(loaded..sort(), [
      for (var i = 0; i < 240; i++)
        if (i.isEven || i >= 220) i
    ]);
  });

  test('a commit between two parts starts the load again', () async {
    await seed([for (var i = 0; i < 20; i++) _row(i)]);
    WalFileManager.ledgerPartRows = 7;
    watchParts((part) {
      if (part == 2) store((s) => s.replaceAll([for (var i = 5; i < 30; i++) _row(i).toJson()]));
    });
    final sync = await launch();
    expect(starts(sync.testWals), [for (var i = 5; i < 30; i++) i]);
  });

  test('a racing writer switches to a snapshot without a whole-list worker message', () async {
    await seed([for (var i = 0; i < 20; i++) _row(i)]);
    WalFileManager.ledgerPartRows = 7;
    var parts = 0;
    watchParts((part) {
      parts = part;
      if (part == 2) store((s) => s.applyDelta(changed: [(row: _row(20).toJson(), original: null)]));
    });
    final sync = await launch();
    expect(parts, 2);
    expect(starts(sync.testWals), [for (var i = 0; i < 21; i++) i]);
  });

  test('a write during every pinned page cannot grow the snapshot or change its tokens', () async {
    await seed([for (var i = 0; i < 20; i++) _row(i)]);
    damage(2);
    final before = store((s) => s.generation);
    final sizes = <int>[];
    final read = walSqlitePinnedLoad(walSqlitePath(dir.path), 200, 7, onPage: (count) {
      final next = 20 + sizes.length;
      sizes.add(count);
      store((s) => s.applyDelta(changed: [(row: _row(next).toJson(), original: null)]));
    });
    expect(sizes, [6, 7, 6]);
    expect(read.generation, before);
    expect(read.skipped, 1);
    final rows = read.value as List<Wal>;
    expect(starts(rows), [
      for (var i = 0; i < 20; i++)
        if (i != 2) i
    ]);
    expect(rows.map((w) => w.loadedIndexToken), [for (var i = 0; i < 19; i++) i]);
    final sync = await launch();
    expect(starts(sync.testWals), [
      for (var i = 0; i < 23; i++)
        if (i != 2) i
    ]);
    expect(store((s) => s.rowCount), 23);
  });

  test('ten restarts, with saves in between, keep every recording', () async {
    const rows = 3000;
    await seed([for (var i = 0; i < rows; i++) _row(i)]);
    damage(17);
    WalFileManager.ledgerPartRows = 700;
    for (var launches = 0; launches < 10; launches++) {
      final sync = await launch();
      expect(sync.testWals, hasLength(rows - 1 + launches));
      final name = 'audio_new_$launches.bin';
      File('${dir.path}/$name').writeAsBytesSync([1, 2, 3]);
      await sync.addExternalWal(_row(rows + launches)..filePath = name, admittedGeneration: sync.sessionGeneration);
      await sync.stop();
      ledgers.remove(sync);
      await WalFileManager.resetIndexStoreForTesting();
      await WalFileManager.init();
    }
    expect(store((s) => s.rowCount), rows + 10);
  });

  group('a row nobody can read', () {
    for (final (name, payload) in [
      ('half written', '{"timer_start": 17'),
      ('without its identity', '{"codec":"opus"}')
    ]) {
      test('$name: hides no other recording and stays stored', () async {
        await seed([for (var i = 0; i < 10; i++) _row(i)]);
        damage(4, payload: payload);
        final sync = await launch();
        expect(starts(sync.testWals), [0, 1, 2, 3, 5, 6, 7, 8, 9]);
        expect(await WalFileManager.loadIndexedWals(), hasLength(9));
        await WalFileManager.saveWals(sync.testWals);
        expect(store((s) => s.rowCount), 10);
        store((s) => s.replaceAll([for (final wal in sync.testWals) wal.toJson()]));
        expect(store((s) => s.rowCount), 10);
        store((s) => s.replaceWarm([for (final wal in sync.testWals) wal.toJson()], 0));
        expect(store((s) => s.rowCount), 10);
      });
    }

    test('in history: the pages before and after it are shown', () async {
      await seed([for (var i = 0; i < 300; i++) _row(i, status: WalStatus.synced)]);
      damage(50);
      await launch();
      final cold = (await WalFileManager.readColdRows(const WalColdQuery())).rows;
      expect(starts([for (final (_, wal) in cold) wal]), [
        for (var i = 99; i >= 0; i--)
          if (i != 50) i
      ]);
    });

    test('may name any file, so nothing is cleaned up', () async {
      await seed([for (var i = 0; i < 3; i++) _row(i)]);
      File('${dir.path}/audio_unknown_1.bin').writeAsBytesSync([1]);
      Future<RecordingOrphanCensus> census() => captureRecordingCensus(
          documents: dir.path, memoryBuckets: {'active': []}, phoneSeconds: _t0, currentOwner: 'owner-a');
      expect((await census()).complete, isTrue);
      damage(1);
      expect((await census()).complete, isFalse);
      expect(() => walSqliteProjectionsSync(walSqlitePath(dir.path)), throwsFormatException);
    });
  });

  group('a shared recording with uncertain custody', () {
    for (final (slot, fault) in [(0, 'cut'), (4, 'cut'), (8, 'cut'), (7, 'time'), (3, 'owner')]) {
      test('$fault in row $slot protects the file across pages, saves and deletions', () async {
        WalFileManager.ledgerPartRows = 3;
        final rows = [for (var n = 0; n < 9; n++) _row(n)];
        final other = slot == 0 ? 8 : 0;
        final mine = rows[other];
        rows[slot]
          ..ownerUid = fault == 'owner' ? null : 'owner-b'
          ..filePath = mine.filePath;
        await seed(rows);
        if (fault == 'cut') damage(slot);
        if (fault == 'time') {
          raw("UPDATE wals SET payload_json=json_remove(payload_json, '\$.timer_start') WHERE owner_uid='owner-b'");
        }
        final file = File('${dir.path}/${mine.filePath}')..writeAsBytesSync([1, 2, 3]);
        final sync = await launch();
        final allowed = [
          for (var n = 0; n < 9; n++)
            if (n != other && n != slot) n
        ];
        final visible = starts(await sync.getAllWals());
        await sync.deleteWal(mine);
        expect(file.readAsBytesSync(), [1, 2, 3]);
        expect(visible..sort(), allowed);
        expect(starts(await sync.getMissingWals())..sort(), allowed);
        expect(starts(await WalFileManager.loadIndexedWals())..sort(), allowed);
        expect(await sync.syncWal(wal: mine), isNull);
        await sync.deleteAllPendingWals();
        expect(file.readAsBytesSync(), [1, 2, 3]);
        expect(store((s) => s.rowCount), 2);
        await sync.purgeAccountWals('owner-a');
        expect(file.existsSync(), isTrue);
        expect(store((s) => s.rowCount), 2);
        expect(await WalFileManager.loadWals(), isEmpty);
      });
    }

    for (final broken in [0, 201]) {
      test('an old container path protects both sides of the history boundary, damaged row $broken', () async {
        final rows = [for (var n = 0; n < 202; n++) _row(n, status: WalStatus.synced)];
        rows[0]
          ..filePath = '/old/container/${rows[201].filePath}'
          ..ownerUid = 'owner-b';
        await seed(rows);
        damage(broken);
        final path = walSqlitePath(dir.path);
        final pinned = walSqlitePinnedLoad(path, 200, 7);
        expect(starts(pinned.value as List<Wal>), [for (var i = 2; i < 201; i++) i]);
        expect(() => walSqliteProjectionsSync(path), throwsFormatException);
        expect(store((s) => s.retainedCopies(_t0 + 50000)), hasLength(200));
        await launch();
        final cold = (await WalFileManager.readColdRows(const WalColdQuery())).rows;
        expect(starts([for (final (_, wal) in cold) wal]), [1]);
        expect(store((s) => s.referencedBasenames(exceptOwners: {'owner-a', 'owner-b'})), {rows[201].filePath});
      });
    }

    test('a different payload path cannot bypass the shared file reservation in a custody scan', () async {
      final mine = _row(0);
      await seed([
        mine,
        _row(1)
          ..ownerUid = 'owner-b'
          ..filePath = mine.filePath
      ]);
      raw("UPDATE wals SET payload_json=json_set(payload_json, '\$.file_path', 'other.bin') WHERE timer_start=${_t0 + 60}");
      expect(store((s) => s.reservedFiles), {mine.filePath});
      expect(() => walSqliteProjectionsSync(walSqlitePath(dir.path)), throwsFormatException);
    });

    test('a previously visible row loses deletion authority after another writer damages its sibling', () async {
      final a = _row(1);
      final b = _row(2)
        ..ownerUid = 'owner-b'
        ..filePath = a.filePath;
      await seed([a, b]);
      final file = File('${dir.path}/${a.filePath}')..writeAsBytesSync([1, 2, 3]);
      final sync = await launch();
      final stale = (await sync.getAllWals()).single;
      expect(await WalFileManager.reservedFiles(), isEmpty);
      damage(2);
      expect(await WalFileManager.reservedFiles(), {a.filePath});
      await sync.deleteWal(stale);
      await sync.deleteAllPendingWals();
      await sync.purgeAccountWals('owner-a');
      expect(store((s) => s.rowCount), 2);
      expect(file.readAsBytesSync(), [1, 2, 3]);
    });

    test('a damaged shared file blocks cancellation of the entire selected upload job', () async {
      const job = 'bp_shared';
      final a = _row(1, status: WalStatus.uploaded)..jobId = job;
      final b = _row(2)
        ..ownerUid = 'owner-b'
        ..filePath = a.filePath;
      final other = _row(3, status: WalStatus.uploaded)..jobId = job;
      await seed([a, b, other]);
      final files = [
        for (final wal in [a, other]) File('${dir.path}/${wal.filePath}')..writeAsBytesSync([1, 2, 3])
      ];
      final sync = LocalWalSyncImpl(_Listener(),
          persistWals: (_) async {}, serverCancel: (_) async => fail('must not cancel the job'));
      ledgers.add(sync);
      sync.testWals = [a, other];
      expect(await WalFileManager.reservedFiles(), isEmpty);
      damage(2);
      await sync.deleteUploadedJobWals([other, a], job);
      expect(sync.testWals, [a, other]);
      expect(await PreferencesWalServerCancelStore().load(), isEmpty);
      for (final file in files) {
        expect(file.readAsBytesSync(), [1, 2, 3]);
      }
    });

    test('cleanup, stale snapshots and JSON rollback cannot drop a shared claim', () async {
      final a = _row(1);
      final b = _row(2)
        ..ownerUid = 'owner-b'
        ..filePath = a.filePath;
      await seed([a, b]);
      final file = File('${dir.path}/${a.filePath}')..writeAsBytesSync([1, 2, 3]);
      final generation = store((s) => s.generation);
      damage(2);
      final name = a.filePath!;
      final outcome = runWalCleanup(
          walSqlitePath(dir.path),
          generation,
          [
            [file.path, name, null, true]
          ],
          {name: 1},
          false);
      expect(outcome!.removed, isEmpty);
      expect(file.readAsBytesSync(), [1, 2, 3]);
      store((s) => s.replaceWarm([a.toJson(), b.toJson()], 0));
      store((s) => s.replaceAll([]));
      expect(store((s) => s.rowCount), 2);
      expect(store((s) => s.reservedFiles), {name});
      expect(() => walSqliteRelinquishSync(dir.path), throwsFormatException);
      expect(store((s) => s.authoritative), isTrue);
    });

    test('two readable owners keep the file when one deletes their own row', () async {
      final a = _row(1);
      final b = _row(2)
        ..ownerUid = 'owner-b'
        ..filePath = a.filePath;
      await seed([a, b]);
      final file = File('${dir.path}/${a.filePath}')..writeAsBytesSync([1, 2, 3]);
      final sync = await launch();
      final visible = await sync.getAllWals();
      expect(starts(visible), [1]);
      await sync.deleteWal(visible.single);
      expect(file.readAsBytesSync(), [1, 2, 3]);
      expect(store((s) => s.byFilePath(a.filePath!).single['owner_uid']), 'owner-b');
    });
  });

  test('sound from the storage of a pendant is found as a read of every row finds it', () async {
    await seed([
      _row(0, device: 'plain'),
      _row(1, device: 'Aa:01', original: WalStorage.sdcard),
      _row(2, device: 'ring', ring: 7),
      _row(3, device: 'ring_2', ring: 42),
      _row(4, device: 'broken', original: WalStorage.sdcard),
      _row(5, device: 'done', original: WalStorage.sdcard, status: WalStatus.synced),
      _row(6, device: 'prefix_long', ring: 7),
      Wal.fromJson({..._row(7, device: 'copy', ring: 7).toJson(), 'playback_copy': true}),
    ]);
    damage(4);
    final all = await WalFileManager.loadIndexedWals();
    for (final device in [
      'plain',
      'AA:01',
      'aa:01',
      'ring',
      'ring_2',
      'rin',
      'prefix',
      'copy',
      'done',
      'broken',
      'nobody',
      ''
    ]) {
      expect(
          await WalFileManager.hasStorageAudioFrom(device),
          all.any((w) =>
              w.device.toUpperCase() == device.toUpperCase() &&
              (w.originalStorage == WalStorage.sdcard || w.downloadRingId != null)),
          reason: device);
    }
  });

  test('listeners on one row never reach another, also when the lists were shared', () {
    final a = _row(1), b = _row(2);
    final heard = <String>[];
    void first(Wal w) => heard.add('first ${w == a ? 'a' : 'b'}');
    void second(Wal w) => heard.add('second ${w == a ? 'a' : 'b'}');
    a.addChangeListener(first);
    b.addChangeListener(first);
    a.addChangeListener(second);
    a.addChangeListener(second);
    b.status = WalStatus.uploaded;
    expect(heard, ['first b']);
    heard.clear();
    a.status = WalStatus.uploaded;
    expect(heard, ['first a', 'second a']);
    heard.clear();
    a.removeChangeListener(first);
    b.status = WalStatus.miss;
    a.status = WalStatus.miss;
    expect(heard, ['first b', 'second a']);
  });
}
