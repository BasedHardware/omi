import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/connectors/device_connection.dart' show RingInfo;
import 'package:omi/services/devices/ring_protocol.dart' show RingProtocol;
import 'package:omi/services/wals/custody_shadow.dart';
import 'package:omi/services/wals/custody_state_machine.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_sqlite_index.dart';
import 'package:omi/services/wals/wal_sqlite_store.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:sqlite3/sqlite3.dart';

final _digest = 'a' * 64;

Map<String, dynamic> _row(int n, {WalStatus status = WalStatus.miss, String? owner = 'owner-a', String? path}) => (Wal(
      timerStart: 1700000000 + n * 60,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: status,
      storage: WalStorage.disk,
      device: 'device-$n',
      ownerUid: owner,
      filePath: path ?? 'audio_$n.bin',
    )..syncedAt = status == WalStatus.synced ? 1700000000 : 0)
        .toJson();

/// The last v1 build, from its frozen SQL: how it opens the file and how it writes a row.
class _PriorBuild {
  _PriorBuild(String path) : db = sqlite3.open(path) {
    db.execute('PRAGMA journal_mode=WAL');
    db.execute(File('test/fixtures/wal_index_v1.sql').readAsStringSync());
  }
  final Database db;
  final _upsert = File('test/fixtures/wal_index_v1_upsert.sql').readAsStringSync();

  void put(Map<String, dynamic> row, int seq) => db.execute(_upsert, [
        WalSqliteStore.rowKey(row),
        '${row['device']}_${row['timer_start']}',
        row['status'],
        row['storage'],
        row['owner_uid'],
        row['file_path'],
        row['timer_start'],
        row['seconds'],
        row['synced_at'],
        0,
        row['audio_evidence'],
        row['job_id'],
        row['conversation_id'],
        row['capture_root'],
        row['storage_total_bytes'],
        WalSqliteStore.residentRow(row) ? 1 : 0,
        1,
        seq,
        jsonEncode(row),
      ]);

  void authoritative() => db.execute("INSERT OR REPLACE INTO meta VALUES('migrated_from_json', '1')");

  List<Map<String, dynamic>> rows() => [
        for (final r in db.select('SELECT payload_json FROM wals ORDER BY seq'))
          jsonDecode(r['payload_json'] as String) as Map<String, dynamic>
      ];
}

/// Everything a reader could see: schema, and every row of every table.
Object _dump(String path) {
  final db = sqlite3.open(path, mode: OpenMode.readOnly);
  try {
    final schema = db.select('SELECT type, name, sql FROM sqlite_master ORDER BY name').rows;
    return [
      schema,
      for (final table in db.select("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"))
        db.select('SELECT * FROM ${table['name']} ORDER BY 1').rows,
    ];
  } finally {
    db.dispose();
  }
}

void main() {
  late Directory dir;
  late String path;
  final rows = [
    _row(0),
    _row(1, status: WalStatus.synced),
    _row(1, owner: 'owner-b'), // the same file name under another account
    _row(2, owner: null),
    _row(3, path: ''), // keyed by device, as two rows without a file are
    _row(4, path: ''),
  ];

  setUp(() {
    dir = Directory.systemTemp.createTempSync('omi-custody-shadow-');
    path = '${dir.path}/${WalSqliteStore.fileName}';
  });
  tearDown(() {
    WalSqliteStore.beforeUpgradeCommitForTesting = null;
    dir.deleteSync(recursive: true);
  });

  void priorFixture({String? version}) {
    final prior = _PriorBuild(path);
    for (final (i, row) in rows.indexed) {
      prior.put(row, i + 1);
    }
    prior.authoritative();
    if (version != null) prior.db.execute("UPDATE meta SET value=? WHERE key='schema_version'", [version]);
    prior.db.dispose();
  }

  T use<T>(T Function(WalSqliteStore store) body) {
    final store = WalSqliteStore.open(path);
    try {
      return body(store);
    } finally {
      store.dispose();
    }
  }

  CustodyShadowReport pass(WalSqliteStore store, {int limit = 500, bool take = false, int? nowMs}) =>
      store.custodyShadowPass(owner: 'owner-a', pairedDevices: {}, limit: limit, takeCounts: take, nowMs: nowMs);

  test('Stage 2 waits survive SQLite reopen in typed columns and the downgrade payload', () {
    final row = _row(0);
    final wal = Wal.fromJson(row)
      ..noteRecordWait(
          nowSeconds: 100, longestServerHint: false, reason: CustodyReason.recordCaptureConflict, retryAt: 86500);
    use((store) {
      store.applyDelta(changed: [(row: row, original: null)]);
      store.applyDelta(changed: [(row: wal.toJson(), original: row)]);
    });
    use((store) {
      final custody = store.custodyOf(WalSqliteStore.rowKey(row))!;
      expect(custody.state, CustodyState.waitingServer);
      expect(custody.reason, CustodyReason.recordCaptureConflict);
      expect(custody.nextAttemptAt, 86500);
      expect(store.allRows().single, wal.toJson());
    });
  });

  group('battery-RC2 1/2', () {
    test('an interrupted upgrade, opened again twice, keeps every row and identity once', () {
      priorFixture();
      final before = _dump(path);
      WalSqliteStore.beforeUpgradeCommitForTesting = () => throw StateError('killed');
      expect(() => WalSqliteStore.open(path), throwsStateError);
      expect(_dump(path), before, reason: 'a crash leaves the v1 file whole');
      WalSqliteStore.beforeUpgradeCommitForTesting = null;

      // Interrupted between shadow passes too.
      use((store) => expect(pass(store, limit: 2).remaining, rows.length - 2));
      final ids = <String, int>{};
      for (var retry = 0; retry < 2; retry++) {
        use((store) {
          pass(store);
          expect(pass(store).remaining, 0);
          expect(store.allRows(), rows);
          expect(store.meta('schema_version'), '2');
          for (final row in rows) {
            final key = WalSqliteStore.rowKey(row), id = store.idOf(key)!;
            expect(ids.putIfAbsent(key, () => id), id, reason: 'an id never changes');
          }
          expect(ids.values.toSet(), hasLength(rows.length));
          expect(store.custodyOf(WalSqliteStore.rowKey(rows[1]))!.state, CustodyState.settledUnproved);
        });
      }
    });

    test('an unsupported schema is refused before any write, by writers and readers', () {
      for (final version in ['0', '-1', '01', '3', 'three']) {
        priorFixture(version: version);
        final before = _dump(path), bytes = File(path).readAsBytesSync();
        expect(() => WalSqliteStore.open(path), throwsA(isA<WalSqliteNewerSchema>()));
        expect(() => WalSqliteStore.openReader(path), throwsA(isA<WalSqliteNewerSchema>()));
        expect(walSqliteAuthorityStateSync(path), isNull, reason: 'unknown, so nobody falls back to stale JSON');
        expect(File(path).readAsBytesSync(), bytes);
        expect(_dump(path), before);
        File(path).deleteSync();
      }
    });

    test('a newer version in an uncheckpointed WAL leaves both files byte-for-byte intact', () {
      final source = '$path.source';
      final prior = _PriorBuild(source);
      prior.db.execute('PRAGMA wal_checkpoint(TRUNCATE)');
      prior.db.execute("UPDATE meta SET value='3' WHERE key='schema_version'");
      // Model a crash with no open connection to keep a writable probe from checkpointing on close.
      final db = File(source).copySync(path);
      final wal = File('$source-wal').copySync('$path-wal');
      prior.db.dispose();
      final bytes = db.readAsBytesSync(), pending = wal.readAsBytesSync();
      expect(pending, isNotEmpty);
      expect(
          () => WalSqliteStore.open(path), throwsA(isA<WalSqliteNewerSchema>().having((e) => e.found, 'version', '3')));
      expect(db.readAsBytesSync(), bytes);
      expect(wal.readAsBytesSync(), pending);
    });

    test('only an empty database can start without a stored version', () {
      final db = sqlite3.open(path);
      db.execute('CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)');
      db.dispose();
      final bytes = File(path).readAsBytesSync();
      expect(() => WalSqliteStore.open(path), throwsA(isA<WalSqliteNewerSchema>()));
      expect(File(path).readAsBytesSync(), bytes);
      File(path).writeAsBytesSync([]);
      use((store) => expect(store.meta('schema_version'), '2'));
    });

    test('checkpoint loads propagate unknown SQLite authority and the queue can retry', () async {
      final custody =
          PendantCustodyStore(directoryProvider: () async => Directory('${dir.path}/$pendantCustodyDirectoryName'));
      await custody.saveJson('d', RingCustodyCheckpoint(deviceId: 'd', ringId: 7).toJson());
      priorFixture(version: '3');
      final ring = PendantRingCustody(store: custody);
      final info =
          RingInfo(readSeq: 0, writeSeq: 9, capacityPackets: 100, droppedPackets: 0, packetSize: 444, ringId: 7);
      await expectLater(ring.beginConnection('d', 1, info, effectiveCaps: RingProtocol.capRingId),
          throwsA(isA<WalSqliteNewerSchema>()));
      expect(ring.hasConnection('d', 1), isFalse);
      File(path).writeAsStringSync('not a database' * 50);
      await expectLater(custody.load('d'), throwsA(isA<SqliteException>()));
      File(path).deleteSync();
      expect((await custody.load('d'))?.ringId, 7);
    });

    test('a newer file that is not in WAL mode keeps its journal mode', () {
      final db = sqlite3.open(path);
      db.execute("CREATE TABLE meta(key TEXT PRIMARY KEY NOT NULL, value TEXT NOT NULL)");
      db.execute("INSERT INTO meta VALUES('schema_version', '3')");
      db.dispose();
      final bytes = File(path).readAsBytesSync();
      expect(() => WalSqliteStore.open(path), throwsA(isA<WalSqliteNewerSchema>()));
      expect(File(path).readAsBytesSync(), bytes);
    });

    test('the prior build opens, reads and writes the upgraded file, and its rows come back', () {
      priorFixture();
      use(pass);
      final prior = _PriorBuild(path);
      expect(prior.rows(), rows, reason: 'payload_json is complete');
      final edited = {...rows[0], 'status': 'uploaded', 'job_id': 'job-1'};
      prior.put(edited, 1);
      prior.put(_row(9), 7);
      prior.put({...rows[4], 'seconds': 61}, 6);
      expect(prior.rows(), hasLength(rows.length + 1), reason: 'no unique index deletes a neighbour');
      prior.db.dispose();

      use((store) {
        final key = WalSqliteStore.rowKey(edited);
        expect(store.custodyOf(key), isNull, reason: 'a v1 write never leaves a stale shadow behind');
        expect(pass(store).remaining, 0);
        expect(store.custodyOf(key)!.state, CustodyState.serverProcessing);
        expect(store.rowCount, rows.length + 1);
      });
    });

    test('export and restore keep row parity, with all three authority answers', () {
      expect(walSqliteAuthorityStateSync(path), isFalse, reason: 'absent');
      priorFixture();
      use(pass);
      expect(walSqliteAuthorityStateSync(path), isTrue);

      expect(() => use((store) => store.relinquish((_, __) => throw const FileSystemException('disk full'))),
          throwsA(isA<FileSystemException>()));
      expect(walSqliteAuthorityStateSync(path), isTrue, reason: 'a failed export keeps the source');
      use((store) => expect(store.allRows(), rows));

      expect(walSqliteRelinquishSync(dir.path), isTrue);
      expect(walSqliteAuthorityStateSync(path), isFalse, reason: 'handed back');
      final exported = (jsonDecode(File('${dir.path}/wals.json').readAsStringSync()) as Map)['wals'] as List;
      expect(exported, rows, reason: 'the prior build reads exactly these rows');
      use((store) {
        expect(store.migrateFromJson(exported.cast<Map<String, dynamic>>()), isTrue);
        expect(store.allRows(), rows);
      });

      final source = File(path).readAsBytesSync();
      File(path).writeAsStringSync('not a database, but certainly here ' * 40);
      expect(walSqliteAuthorityStateSync(path), isNull, reason: 'unreadable is not absent');
      File(path).writeAsBytesSync(source);
      expect(walSqliteAuthorityStateSync(path), isTrue);
    });
  });

  test('a commit advances the shadow beside the legacy row, and a conflict rolls both back', () {
    use((store) {
      var row = _row(0);
      final key = WalSqliteStore.rowKey(row);
      void commit(Map<String, dynamic> change) {
        final next = {...row, ...change};
        store.applyDelta(changed: [(row: next, original: row)]);
        row = next;
      }

      store.applyDelta(changed: [(row: row, original: null)]);
      final id = store.idOf(key);
      expect(store.custodyOf(key)!.state, CustodyState.queued);
      commit({'status': 'uploaded', 'job_id': 'job-1'});
      expect(store.custodyOf(key)!.state, CustodyState.serverProcessing);
      expect(
          () => store.applyDelta(changed: [
                (row: {...row, 'status': 'corrupted'}, original: _row(0))
              ]),
          throwsA(isA<WalSqliteConflict>()));
      expect(store.custodyOf(key)!.state, CustodyState.serverProcessing);
      commit({'status': 'synced', 'synced_at': 5, 'audio_evidence': 'server_audio', 'custody_sha256': _digest});
      expect(store.custodyOf(key)!.proofDigest, _digest);
      expect(store.idOf(key), id);
      expect((pass(store).checked, pass(store).mismatched), (2, 0));

      // A renamed file is the same recording.
      commit({'file_path': 'renamed.bin'});
      expect(store.idOf(WalSqliteStore.rowKey(row)), id);
      // A full-snapshot writer keeps ids too, and a deleted id is never handed out again.
      store.replaceAll([row]);
      expect(store.idOf(WalSqliteStore.rowKey(row)), id);
      store.applyDelta(removedOriginals: [row]);
      store.applyDelta(changed: [(row: _row(1), original: null)]);
      expect(store.idOf(WalSqliteStore.rowKey(_row(1))), greaterThan(id!));
    });
  });

  test('mismatches are counted once per change, and the legacy row still wins', () {
    use((store) {
      final synced = _row(0, status: WalStatus.synced);
      store.applyDelta(changed: [(row: synced, original: null)]);
      final gone = {...synced, 'file_path': null, 'audio_reclaimed': true};
      store.applyDelta(changed: [(row: gone, original: synced)]);
      final report = pass(store, take: true);
      expect((report.checked, report.mismatched, report.unsafeReleases), (1, 1, 1));
      expect(report.pairs, {'settledUnproved>reclaimed': 1});
      expect(store.allRows().single, gone);
      expect(pass(store).checked, 0, reason: 'taking the counts starts them again');
      final event = CustodyShadow.event(report);
      expect(event.properties['top_mismatch_from'], 'settled_unproved');
      expect(event.properties['top_mismatch_to'], 'reclaimed');
    });
  });

  test('taking counts is isolated by row owner even for a mixed commit and sign-out', () {
    use((store) {
      final a = _row(0, status: WalStatus.synced), b = _row(1, owner: 'owner-b'), unowned = _row(2, owner: null);
      store.replaceAll([a, b, unowned]);
      store.applyDelta(changed: [
        (row: {...a, 'file_path': null, 'audio_reclaimed': true}, original: a),
        (row: {...b, 'seconds': 61}, original: b),
        (row: {...unowned, 'seconds': 62}, original: unowned),
      ]);
    });
    use((store) {
      CustodyShadowReport take(String? owner) =>
          store.custodyShadowPass(owner: owner, pairedDevices: {}, takeCounts: true);
      expect(take(null).checked, 0);
      expect(take('').checked, 0);
      final other = take('owner-b');
      expect((other.checked, other.mismatched, other.unsafeReleases), (1, 0, 0));
      expect(other.pairs, isEmpty);
      final first = take('owner-a');
      expect((first.checked, first.mismatched, first.unsafeReleases), (1, 1, 1));
      expect(first.pairs, {'settledUnproved>reclaimed': 1});
      expect(take('owner-a').checked, 0);
      expect(take('owner-b').checked, 0);
    });
  });

  test('every state has its own telemetry name', () {
    String snake(String name) => name.replaceAllMapped(RegExp('[A-Z]'), (m) => '_${m[0]!.toLowerCase()}');
    expect([for (final v in WalCustodyShadowDailyTopMismatchFrom.values) v.wireName],
        [for (final s in CustodyState.values) snake(s.name)]);
    expect([for (final v in WalCustodyShadowDailyTopMismatchTo.values) v.wireName],
        [for (final s in CustodyState.values) snake(s.name)]);
  });

  test('switched off, writes carry no shadow; switched on again, a pass restores it', () {
    use((store) {
      store.applyDelta(changed: [(row: _row(0), original: null)]);
      store.setCustodyShadow(on: false);
      final next = {..._row(0), 'seconds': 61};
      store.applyDelta(changed: [(row: next, original: _row(0))]);
      store.putCustodyCheckpoint(
          'd', 1, {'device_id': 'd', 'ring_id': 1, 'reported_read_seq': 0, 'reported_write_seq': 9});
      expect(store.custodyOf(WalSqliteStore.rowKey(next)), isNull);
      expect(store.pendantRanges(), isEmpty);
      expect(pass(store).remaining, 1);
      store.setCustodyShadow(on: true);
      expect(pass(store).remaining, 0);
      expect(store.allRows().single, next);
    });
  });

  test('an unreadable payload is unknown, and never blocks the rows after it', () {
    priorFixture();
    use((store) => store.transaction(() {}));
    final db = sqlite3.open(path);
    db.execute("UPDATE wals SET payload_json='{' WHERE seq=1");
    db.dispose();
    use((store) {
      pass(store, limit: 3);
      final report = pass(store, limit: 3);
      expect(report.remaining, 0);
      expect(report.backlog.unprojectedRows, 1);
      expect(report.backlog.headlineSeconds(secondsPerRecord: 1), isNull);
    });
  });

  test('only a successful checkpoint import projects ranges, respecting the kill switch', () {
    use((store) {
      final payload = {'device_id': 'd', 'ring_id': 1, 'reported_read_seq': 0, 'reported_write_seq': 9};
      store.importCustodyCheckpoint('d', 1, payload, nowMs: 5000000);
      final ranges = store.pendantRanges();
      expect(ranges.single.seqEnd, 9);
      expect(ranges.single.observedAt, 5000);
      store.importCustodyCheckpoint('d', 1, {...payload, 'reported_write_seq': 99});
      expect(store.pendantRanges(), ranges);
      store.deleteCustodyCheckpoint('d');
      store.setCustodyShadow(on: false);
      store.importCustodyCheckpoint('d', 1, payload);
      expect(store.pendantRanges(), isEmpty);
    });
  });

  test('a checkpoint save records the pendant ranges; deleting it forgets them', () {
    use((store) {
      store.putCustodyCheckpoint(
          'd',
          1,
          {
            'device_id': 'd',
            'ring_id': 1,
            'reported_read_seq': 0,
            'reported_write_seq': 100,
            'ring_ranges': [
              {'start_seq': 0, 'end_seq': 40}
            ],
          },
          nowMs: 5000000);
      final report = store.custodyShadowPass(owner: 'owner-a', pairedDevices: {'d'}, nowMs: 5000000);
      expect(report.backlog.pendantRecords, 60);
      expect(
          store.custodyShadowPass(owner: 'owner-a', pairedDevices: {'d', 'e'}, nowMs: 5000000).backlog.pendantRecords,
          isNull);
      store.deleteCustodyCheckpoint('d');
      expect(store.pendantRanges(), isEmpty);
    });
  });
}
