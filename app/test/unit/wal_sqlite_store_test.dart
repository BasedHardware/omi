import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_sqlite_store.dart';

const _owner = 'owner-current';

Wal _wal(int n, {WalStatus status = WalStatus.synced, String owner = _owner, int? timerStart, bool hold = false}) =>
    Wal(
      timerStart: timerStart ?? 1700000000 + n * 60,
      codec: BleAudioCodec.opus,
      seconds: 60,
      totalFrames: 3000,
      status: status,
      storage: WalStorage.disk,
      holdForUser: hold,
      device: '0AF24383-0000-0000-0000-${n.toRadixString(16).padLeft(12, '0')}',
      deviceModel: 'Omi DevKit 2',
      ownerUid: owner,
      conversationId: 'conversation-${n ~/ 30}',
      recordingSessionId: 'session-${n ~/ 30}',
      jobId: status == WalStatus.miss ? null : 'job-$n',
      filePath: 'audio_0af24383_opus_16000_1_fs160_$n.bin',
      capturedOnDeviceOnly: false,
    )
      ..fileSha256 = n.toRadixString(16).padLeft(64, 'a')
      ..captureRoot = 'root-${n ~/ 500}'
      ..syncedAt = status == WalStatus.synced ? 1700000000 + n * 60 + 30 : 0;

void main() {
  late Directory dir;
  late WalSqliteStore store;

  setUp(() {
    dir = Directory.systemTemp.createTempSync('omi-wal-sqlite-');
    store = WalSqliteStore.open('${dir.path}/wal_index.sqlite');
  });
  tearDown(() {
    store.dispose();
    dir.deleteSync(recursive: true);
  });

  test('opens in WAL mode with FULL sync and the planned tables', () {
    expect(store.pragma('journal_mode'), 'wal');
    expect(store.pragma('synchronous'), 2, reason: 'FULL');
    expect(store.meta('schema_version'), '${WalSqliteStore.schemaVersion}');
    expect(store.rowCount, 0);
  });

  test('row identity is owner + file, never Wal.id (which collides)', () {
    final a = _wal(1).toJson();
    final b = Map<String, dynamic>.of(a)..['file_path'] = 'other.bin';
    expect(Wal.fromJson(a).id, Wal.fromJson(b).id, reason: 'device_timerStart collides');
    store.applyDelta(changed: [(row: a, original: null), (row: b, original: null)]);
    expect(store.rowCount, 2);
    expect(store.byWalId(Wal.fromJson(a).id), hasLength(2));
  });

  test('single-row update needs the original it was read as; a stale writer conflicts and applies nothing', () {
    final row = _wal(2, status: WalStatus.miss).toJson();
    store.applyDelta(changed: [(row: row, original: null)]);

    final mine = Map<String, dynamic>.of(row)..['status'] = 'uploaded';
    store.applyDelta(changed: [(row: mine, original: row)]);
    expect(store.byFilePath(row['file_path'] as String).single['status'], 'uploaded');

    // A second engine still holding the old image must not overwrite the commit.
    final theirs = Map<String, dynamic>.of(row)..['status'] = 'corrupted';
    final extra = _wal(3).toJson();
    expect(
      () => store.applyDelta(changed: [(row: extra, original: null), (row: theirs, original: row)]),
      throwsA(isA<WalSqliteConflict>()),
    );
    expect(store.byFilePath(row['file_path'] as String).single['status'], 'uploaded');
    expect(store.byFilePath(extra['file_path'] as String), isEmpty, reason: 'the whole delta rolled back');
  });

  test('removal checks its original and a moved identity drops the old key', () {
    final row = _wal(4).toJson();
    store.applyDelta(changed: [(row: row, original: null)]);
    final moved = Map<String, dynamic>.of(row)..['file_path'] = 'renamed.bin';
    store.applyDelta(changed: [(row: moved, original: row)]);
    expect(store.rowCount, 1);
    expect(store.byFilePath('renamed.bin'), hasLength(1));
    expect(() => store.applyDelta(removedOriginals: [row]), returnsNormally, reason: 'already gone');
    store.applyDelta(removedOriginals: [moved]);
    expect(store.rowCount, 0);
  });

  group('removing a row saved before a field existed', () {
    // Always written today, absent from rows saved before the date in the comment.
    const laterFields = [
      'geolocation', // 2026-08-01
      'recording_session_id', // 2026-09-27
      'synced_at', // 2026-10-02
      'on_device_only', // 2026-10-14
      'on_device_conversation', // 2026-10-18
      'frame_size', 'hold_for_user', // 2026-10-22
      'job_pending_confirmed_at', 'upload_rejection_status_code', // 2026-10-28
      'upload_rejected_at', 'upload_refusal_last_attempt_at',
    ];
    // A row whose later fields all hold the value loading gives them.
    Map<String, dynamic> today(int n) => (_wal(n, status: WalStatus.miss)..recordingSessionId = null).toJson();

    for (final missing in [
      for (final field in laterFields) [field],
      laterFields,
    ]) {
      final name = missing.length == 1 ? missing.single : 'every later field';
      test('without $name: one removal deletes it, with and without a peer commit', () {
        for (final direct in [true, false]) {
          final old = today(40)..removeWhere((key, _) => missing.contains(key));
          expect(today(40).keys, containsAll(missing), reason: 'still written today');
          store.applyDelta(changed: [(row: old, original: null)]);
          store.applyDelta(
            removedOriginals: [Wal.fromJson(old).toJson()],
            expectedGeneration: direct ? store.generation : null,
            rebased: !direct,
          );
          expect(store.rowCount, 0, reason: 'direct=$direct');
        }
      });

      test('without $name: a row changed elsewhere is kept', () {
        final seen = today(41)..removeWhere((key, _) => missing.contains(key));
        final original = Wal.fromJson(seen).toJson();
        final peer = Map<String, dynamic>.of(seen)
          ..['status'] = 'uploaded'
          ..['job_id'] = 'peer-job';
        store.applyDelta(changed: [(row: peer, original: null)]);
        store.applyDelta(removedOriginals: [original], expectedGeneration: store.generation, rebased: false);
        expect(store.allRows().single['job_id'], 'peer-job');
        expect(() => store.applyDelta(removedOriginals: [original]), throwsA(isA<WalSqliteConflict>()));
        expect(store.allRows().single['job_id'], 'peer-job');
      });
    }

    test('a later field that a peer has since written with a real value is kept', () {
      final original = today(42);
      final peer = Map<String, dynamic>.of(original)..['upload_refusal_last_attempt_at'] = 1700009999;
      store.applyDelta(changed: [(row: peer, original: null)]);
      expect(() => store.applyDelta(removedOriginals: [original]), throwsA(isA<WalSqliteConflict>()));
      expect(store.rowCount, 1);
    });

    test('a stored row the loader refuses is kept', () {
      final original = today(43);
      store.applyDelta(changed: [(row: Map<String, dynamic>.of(original)..['channel'] = 'one', original: null)]);
      store.applyDelta(removedOriginals: [original], expectedGeneration: store.generation, rebased: false);
      expect(store.rowCount, 1);
    });
  });

  test('migration is one transaction, verified and idempotent; the JSON source is never touched', () {
    final json = File('${dir.path}/wals.json')
      ..writeAsStringSync(jsonEncode({
        'wals': [for (var i = 0; i < 50; i++) _wal(i).toJson()]
      }));
    final before = json.readAsStringSync();
    final rows = ((jsonDecode(before) as Map)['wals'] as List).cast<Map<String, dynamic>>();
    expect(store.migrateFromJson(rows), isTrue);
    expect(store.rowCount, 50);
    expect(store.meta('migrated_from_json'), '1');
    expect(store.migrateFromJson(rows.take(3).toList()), isFalse, reason: 'second boot keeps SQLite authoritative');
    expect(store.rowCount, 50);
    expect(json.readAsStringSync(), before);
  });

  test('a migration killed before commit leaves the store empty and unmarked for the next boot', () {
    final rows = [for (var i = 0; i < 5; i++) _wal(i).toJson()];
    expect(
        () => store.migrateFromJson(rows, beforeCommitForTesting: () => throw StateError('killed')), throwsStateError);
    expect(store.meta('migrated_from_json'), isNull);
    expect(store.rowCount, 0);
    expect(store.migrateFromJson(rows), isTrue);
    expect(store.rowCount, 5);
  });

  test('working set: resident rows of current owners plus a bounded recent terminal window', () {
    final rows = [
      for (var i = 0; i < 300; i++) _wal(i).toJson(),
      for (var i = 300; i < 310; i++) _wal(i, status: WalStatus.miss).toJson(),
      _wal(310, hold: true).toJson(),
      for (var i = 400; i < 450; i++) _wal(i, status: WalStatus.miss, owner: 'owner-foreign').toJson(),
    ];
    store.migrateFromJson(rows);
    final set = store.workingSet(ownerUids: [_owner, null], recentTerminal: 20);
    final statuses = set.map((r) => r['status']).toList();
    expect(statuses.where((s) => s == 'miss'), hasLength(10));
    expect(set.where((r) => r['hold_for_user'] == true), hasLength(1));
    expect(statuses.where((s) => s == 'synced'), hasLength(21), reason: 'held row + 20 newest synced');
    expect(set.any((r) => r['owner_uid'] == 'owner-foreign'), isFalse);
    expect(store.referencedBasenames(), hasLength(rows.length), reason: 'the census still sees every owner');
  });

  test('pendant custody checkpoints persist per device', () {
    store.putCustodyCheckpoint('dev-1', 3, {'durable_seq': 10});
    store.putCustodyCheckpoint('dev-1', 3, {'durable_seq': 11});
    expect(store.custodyCheckpoint('dev-1'), {'durable_seq': 11});
    store.deleteCustodyCheckpoint('dev-1');
    expect(store.custodyCheckpoint('dev-1'), isNull);
  });

  test('SCA-6336 scale: 40,806 rows (31,134 synced, 6,455 miss, 3,217 uploaded)', () {
    final rows = <Map<String, dynamic>>[
      for (var i = 0; i < 31134; i++) _wal(i).toJson(),
      for (var i = 31134; i < 31134 + 6455; i++) _wal(i, status: WalStatus.miss).toJson(),
      for (var i = 37589; i < 40806; i++) _wal(i, status: WalStatus.uploaded).toJson(),
    ];
    final migrate = Stopwatch()..start();
    store.migrateFromJson(rows);
    migrate.stop();
    store.dispose();

    final boot = Stopwatch()..start();
    store = WalSqliteStore.open('${dir.path}/wal_index.sqlite');
    final working = store.workingSetWals(ownerUids: [_owner, null]);
    boot.stop();

    final target = working.firstWhere((w) => w.status == WalStatus.miss);
    final before = target.toJson();
    final upserts = <int>[];
    for (var i = 0; i < 20; i++) {
      final original = target.toJson();
      target.retryCount = i + 1;
      final one = Stopwatch()..start();
      store.applyDelta(changed: [(row: target.toJson(), original: original)]);
      upserts.add(one.elapsedMicroseconds);
    }
    upserts.sort();
    final references = Stopwatch()..start();
    final names = store.referencedBasenames();
    references.stop();

    // ignore: avoid_print
    print('wal_sqlite_scale rows=${rows.length} migrate_ms=${migrate.elapsedMilliseconds} '
        'boot_working_set_ms=${boot.elapsedMilliseconds} working_set=${working.length} '
        'upsert_p50_us=${upserts[upserts.length ~/ 2]} upsert_max_us=${upserts.last} '
        'referenced_ms=${references.elapsedMilliseconds}');
    expect(working.length, 6455 + 3217 + 200, reason: 'active custody rows + 200 newest synced, not 40,806');
    expect(names, hasLength(40806));
    expect(before['retry_count'], 0);
    // Printed numbers are the measurement; the bounds are loose regression guards for loaded CI hosts.
    expect(upserts[upserts.length ~/ 2], lessThan(50000), reason: 'single-row FULL-sync commit, p50');
    expect(boot.elapsedMilliseconds, lessThan(3000));
  });

  test('SCA-6336 scale, mostly settled: 39,806 synced + 1,000 active boots from an index range', () {
    store.migrateFromJson([
      for (var i = 0; i < 39806; i++) _wal(i).toJson(),
      for (var i = 39806; i < 40806; i++) _wal(i, status: WalStatus.miss).toJson(),
    ]);
    store.dispose();
    final boot = Stopwatch()..start();
    store = WalSqliteStore.open('${dir.path}/wal_index.sqlite');
    final working = store.workingSetWals(ownerUids: [_owner, null]);
    boot.stop();
    // ignore: avoid_print
    print('wal_sqlite_scale_settled boot_working_set_ms=${boot.elapsedMilliseconds} working_set=${working.length}');
    expect(working.length, 1200);
    expect(boot.elapsedMilliseconds, lessThan(500));
  });
}
