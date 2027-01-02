// SQLite home for the WAL index and pendant ring custody checkpoints (SCA-6336, SCA-7213).
// `wal_index.sqlite` replaces wals.json / wals_backup.json / wals.journal and the per-device
// pendant_ring_custody/custody_*.json checkpoints while `wal_sqlite_store_off` is not true.
// Rows are keyed by the durable identity the multi-writer rebaser uses (`wal_index_rebase.dart`),
// because `Wal.id` is `device_timerStart` and can collide.
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';
import 'dart:math';

import 'package:crypto/crypto.dart' show sha256;
import 'package:uuid/uuid.dart';
import 'package:omi/utils/persistent_isolate.dart';
import 'package:omi/utils/wal_index_row.dart';

import 'package:collection/collection.dart';
import 'package:flutter/foundation.dart' show visibleForTesting;
import 'package:sqlite3/sqlite3.dart';

import 'package:omi/services/wals/audio_backlog.dart';
import 'package:omi/services/wals/custody_legacy_projection.dart';
import 'package:omi/services/wals/custody_state_machine.dart';
import 'package:omi/services/wals/wal.dart';

part 'held_replay_worker.dart';

/// Tests set this to model one kind of storage; null reads the platform.
bool? walStorageFoldsCaseOverride;

/// iOS (APFS) and Android app storage are case-sensitive: names differing only in case are two
/// files, and a reference to one never keeps the other. Only macOS's default volume folds case.
bool get walStorageFoldsCase => walStorageFoldsCaseOverride ?? Platform.isMacOS;

/// The key two stored file names share exactly when they are one file on this phone's storage.
String walStoredFileKey(String name, {bool? foldCase}) => (foldCase ?? walStorageFoldsCase) ? name.toLowerCase() : name;

bool sameStoredFile(String a, String b) => walStoredFileKey(a) == walStoredFileKey(b);

/// Another writer (a headless engine, or a second foreground engine) changed a
/// row this writer also changed. Nothing from the transaction is applied; the
/// delta stays pending and the caller retries it.
class WalSqliteConflict implements Exception {
  WalSqliteConflict(this.rowKey, [this.field]);
  final String rowKey;
  final String? field;
  @override
  String toString() => 'WalSqliteConflict($rowKey${field == null ? '' : ', $field'})';
}

/// The store was handed back to the JSON index (`wal_sqlite_store_off`), or was
/// never imported. A commit here would be lost on the next JSON boot.
class WalSqliteNotAuthoritative implements Exception {
  @override
  String toString() => 'WalSqliteNotAuthoritative';
}

/// The file was written by a newer app whose schema this build does not know. Nothing was written to
/// it. Callers see an unreadable store, never an empty one.
class WalSqliteNewerSchema implements Exception {
  WalSqliteNewerSchema(this.found);
  final String found;
  @override
  String toString() => 'WalSqliteNewerSchema($found)';
}

/// What one shadow pass found (SCA-9544): counts only, never a recording.
typedef CustodyShadowReport = ({
  int remaining,
  int checked,
  int mismatched,
  int unsafeReleases,
  Map<String, int> pairs,
  int legacyPhoneSeconds,
  AudioBacklog backlog,
});

/// One row change. [original] is the payload this writer last committed or
/// loaded for the row (null for a row this writer believes is new).
typedef WalSqliteChange = ({Map<String, dynamic> row, Map<String, dynamic>? original});

/// What a commit wrote: the new generation, every row it upserted (by row key,
/// as stored) and every row key it deleted.
typedef WalSqliteCommit = ({int generation, Map<String, Map<String, dynamic>> upserted, List<String> removed});

const _equality = DeepCollectionEquality();

class WalSqliteStore {
  WalSqliteStore._(this._db) {
    opensForTesting++;
  }

  /// Stores opened on this isolate. Workers are separate isolates, so in a test this counts
  /// opens on the UI isolate only (foreground work budget).
  @visibleForTesting
  static int opensForTesting = 0;

  /// v2 (SCA-9544) only adds nullable columns, indexes and a table, so a v1 build still opens, reads
  /// and writes the file: its `INSERT OR REPLACE` leaves the new columns null, and
  /// [custodyShadowPass] fills them in again.
  static const schemaVersion = 2;
  static const fileName = 'wal_index.sqlite';
  static const _authorityKey = 'migrated_from_json';
  static const _generationKey = 'generation';
  // Set when a sign-out could not stamp an ownerless cold row: cold reads then list none.

  /// Terminal statuses whose rows can leave the UI isolate's working set.
  static const terminalStatuses = {'synced', 'outsideRecoveryWindow', 'unsupportedAudio'};

  final Database _db;

  /// `synchronous=FULL`: an index commit licenses pendant ring ADVANCE and
  /// receipt retirement, so a commit must survive power loss, not only an app
  /// crash (WAL mode with NORMAL can roll back the last commits on power loss).
  /// [create] false fails instead of creating an empty store: a writer must
  /// never commit into a store nobody imported.
  static WalSqliteStore open(String path, {bool create = true}) {
    // A writable connection can checkpoint a newer build's WAL even on close after rejection.
    // omi-perf-allow: sync-file-io -- runs on the wal_sqlite worker isolate.
    if (File(path).existsSync()) openReader(path).dispose();
    final db = sqlite3.open(path, mode: create ? OpenMode.readWriteCreate : OpenMode.readWrite);
    try {
      // First: every later statement, even switching to WAL, waits for another engine's transaction.
      db.execute('PRAGMA busy_timeout=5000');
      _checkSchema(db);
      db.execute('PRAGMA journal_mode=WAL');
      db.execute('PRAGMA synchronous=FULL');
      db.execute('PRAGMA foreign_keys=ON');
      db.execute('''CREATE TABLE IF NOT EXISTS wals(
        row_key TEXT PRIMARY KEY NOT NULL,
        wal_id TEXT NOT NULL,
        status TEXT NOT NULL,
        storage TEXT NOT NULL,
        owner_uid TEXT,
        file_path TEXT,
        timer_start INTEGER NOT NULL,
        seconds INTEGER NOT NULL,
        synced_at INTEGER NOT NULL,
        hold_for_user INTEGER NOT NULL,
        audio_evidence TEXT,
        sync_job_id TEXT,
        conversation_id TEXT,
        capture_root TEXT,
        storage_total_bytes INTEGER NOT NULL,
        resident INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        seq INTEGER NOT NULL,
        payload_json TEXT NOT NULL) WITHOUT ROWID''');
      // Insertion order, as rows sat in wals.json: custody proofs take the first or last of duplicate names.
      db.execute('CREATE INDEX IF NOT EXISTS wals_seq ON wals(seq)');
      db.execute('CREATE INDEX IF NOT EXISTS wals_working_set ON wals(owner_uid, resident, timer_start DESC)');
      // Cold history (SCA-6336 PR 2): the recent-terminal boundary and every cold range are one index range.
      db.execute('CREATE INDEX IF NOT EXISTS wals_terminal_recent ON wals(resident, timer_start DESC)');
      db.execute('CREATE INDEX IF NOT EXISTS wals_file_path ON wals(file_path)');
      db.execute("CREATE INDEX IF NOT EXISTS wals_retention ON wals(synced_at) "
          "WHERE status='synced' AND storage='disk' AND hold_for_user=0 AND file_path IS NOT NULL");
      db.execute('CREATE INDEX IF NOT EXISTS wals_wal_id ON wals(wal_id)');
      db.execute('CREATE INDEX IF NOT EXISTS wals_sync_job ON wals(sync_job_id)');
      db.execute('CREATE INDEX IF NOT EXISTS wals_conversation ON wals(conversation_id)');
      db.execute('CREATE INDEX IF NOT EXISTS wals_capture_root ON wals(capture_root)');
      db.execute('''CREATE TABLE IF NOT EXISTS pendant_custody_checkpoints(
        device_id TEXT PRIMARY KEY NOT NULL,
        version INTEGER NOT NULL,
        payload_json TEXT NOT NULL,
        updated_at INTEGER NOT NULL)''');
      db.execute('CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY NOT NULL, value TEXT NOT NULL)');
      db.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('schema_version', '1')");
      _upgrade(db);
    } catch (_) {
      db.dispose();
      rethrow;
    }
    return WalSqliteStore._(db);
  }

  static String? _storedVersion(Database db) {
    if (db.select("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").isEmpty) return null;
    final rows = db.select("SELECT value FROM meta WHERE key='schema_version'");
    return rows.isEmpty ? null : rows.single['value'] as String;
  }

  /// Runs before any statement that can write, `journal_mode` included.
  static void _checkSchema(Database db) {
    final found = _storedVersion(db);
    if (found == '1' || found == '$schemaVersion') return;
    if (found == null && db.select('SELECT 1 FROM sqlite_master LIMIT 1').isEmpty) return;
    throw WalSqliteNewerSchema(found ?? 'missing');
  }

  /// v1 to v2 in one transaction: a crash leaves v1 whole and the next open starts again. No row is
  /// read or rewritten here, so a long history never holds the write lock.
  static void _upgrade(Database db) {
    if (_storedVersion(db) != '1') return;
    db.execute('BEGIN IMMEDIATE');
    try {
      // Another engine may have upgraded while this one waited for the lock.
      if (_storedVersion(db) == '1') {
        for (final column in const [
          'id INTEGER',
          'custody_state TEXT',
          'custody_reason TEXT',
          'route TEXT',
          'next_attempt_at INTEGER',
          'attempts INTEGER',
          'lease_owner TEXT',
          'lease_until INTEGER',
          'job_id TEXT',
          'proof_digest TEXT',
        ]) {
          db.execute('ALTER TABLE wals ADD COLUMN $column');
        }
        db.execute('CREATE UNIQUE INDEX wals_id ON wals(id) WHERE id IS NOT NULL');
        // The same identity `row_key` already enforces. An empty path is keyed by device, so it is left
        // out: a v1 build's INSERT OR REPLACE would otherwise delete another recording's row.
        db.execute('CREATE UNIQUE INDEX wals_owner_file ON wals(owner_uid, file_path) '
            "WHERE file_path IS NOT NULL AND file_path<>''");
        db.execute('CREATE INDEX wals_custody ON wals(owner_uid, custody_state, seconds)');
        db.execute('CREATE INDEX wals_custody_pending ON wals(row_key) WHERE custody_state IS NULL');
        db.execute('''CREATE TABLE pendant_ranges(
          device TEXT NOT NULL,
          ring_id INTEGER NOT NULL,
          seq_start INTEGER NOT NULL,
          seq_end INTEGER NOT NULL,
          proof TEXT,
          observed_at INTEGER NOT NULL,
          PRIMARY KEY(device, ring_id, seq_start)) WITHOUT ROWID''');
        db.execute("UPDATE meta SET value='$schemaVersion' WHERE key='schema_version'");
        beforeUpgradeCommitForTesting?.call();
      }
      db.execute('COMMIT');
    } catch (_) {
      if (!db.autocommit) db.execute('ROLLBACK');
      rethrow;
    }
  }

  @visibleForTesting
  static void Function()? beforeUpgradeCommitForTesting;

  /// A read-only connection for the cold-history reader worker: it waits for
  /// another engine's lock like a writer would, but never runs schema setup or
  /// writes metadata, so it can open while a long write holds the store.
  static WalSqliteStore openReader(String path) {
    final db = sqlite3.open(path, mode: OpenMode.readOnly);
    try {
      db.execute('PRAGMA busy_timeout=5000');
      _checkSchema(db);
    } catch (_) {
      db.dispose();
      rethrow;
    }
    return WalSqliteStore._(db);
  }

  // A normal open can create/remove -wal and -shm, invalidating the directory
  // fence of our own census. A checkpointed DB needs no side files. If a WAL
  // exists we must read it too; the census fences both files and their parent.
  static WalSqliteStore openInventory(String path) {
    // omi-perf-allow: sync-file-io -- only on the recording census worker.
    if (File('$path-wal').existsSync()) {
      return WalSqliteStore._(sqlite3.open(path, mode: OpenMode.readOnly));
    }
    return WalSqliteStore._(sqlite3.open('${Uri.file(path)}?immutable=1', uri: true, mode: OpenMode.readOnly));
  }

  void dispose() => _db.dispose();

  /// Row keys built on this isolate (one jsonEncode each), for the locked-minute budget test.
  static int rowKeysForTesting = 0;

  /// Durable identity of an index row: owner + file for file-backed rows,
  /// otherwise the device-storage coordinates. Matches `WalIndexRebaser`.
  static String rowKey(Map<String, dynamic> row) {
    rowKeysForTesting++;
    final path = row['file_path'];
    if (path is String && path.isNotEmpty) return jsonEncode(['f', row['owner_uid'], path]);
    return jsonEncode([
      'd',
      row['owner_uid'],
      row['device'],
      row['timer_start'],
      row['codec'],
      row['file_num'],
      row['storage_offset']
    ]);
  }

  /// Rows the UI isolate keeps in RAM regardless of age: anything still in
  /// custody or waiting on the user/on-device path.
  static bool residentRow(Map<String, dynamic> row) =>
      !terminalStatuses.contains(row['status']) ||
      row['hold_for_user'] == true ||
      row['on_device_only'] == true ||
      row['on_device_conversation'] != null ||
      row['playback_copy'] == true ||
      row['mobile_batch_hold_state'] != null ||
      row['batch_live_session'] != null ||
      (row['synced_at'] ?? 0) == 0;

  /// Runs [apply] in one IMMEDIATE transaction; any throw rolls it all back.
  T transaction<T>(T Function() apply) {
    _db.execute('BEGIN IMMEDIATE');
    try {
      final result = apply();
      _db.execute('COMMIT');
      return result;
    } catch (_) {
      if (!_db.autocommit) _db.execute('ROLLBACK');
      rethrow;
    }
  }

  /// Runs [read] in one read transaction, so every select sees the same commit.
  T snapshot<T>(T Function() read) {
    _db.execute('BEGIN');
    try {
      final result = read();
      _db.execute('COMMIT');
      return result;
    } catch (_) {
      if (!_db.autocommit) _db.execute('ROLLBACK');
      rethrow;
    }
  }

  /// True while this store, not wals.json, is the durable index.
  bool get authoritative => meta(_authorityKey) == '1';

  /// Bumped by every commit, whichever engine made it.
  int get generation => int.tryParse(meta(_generationKey) ?? '') ?? 0;

  int _bumpGeneration() {
    final next = generation + 1;
    _setMeta(_generationKey, '$next');
    return next;
  }

  /// Applies one index delta atomically.
  ///
  /// When [expectedGeneration] still matches (no other engine committed since
  /// this writer's load or last commit) and the writer has never rebased, the
  /// delta is written as is, exactly like the single-writer JSON index.
  /// Otherwise every row is rebased the way `WalIndexRebaser` does: a removal
  /// needs the stored row to equal its original, an update applies only the
  /// fields this writer changed and fails with [WalSqliteConflict] when another
  /// writer changed the same field. Any conflict aborts the whole delta.
  WalSqliteCommit applyDelta({
    Iterable<WalSqliteChange> changed = const [],
    Iterable<Map<String, dynamic>> removedOriginals = const [],
    int? expectedGeneration,
    bool rebased = true,
    bool requireAuthority = false,
    int? nowMs,
  }) {
    final now = nowMs ?? DateTime.now().millisecondsSinceEpoch;
    return transaction(() {
      if (requireAuthority && !authoritative) throw WalSqliteNotAuthoritative();
      final direct = !rebased && expectedGeneration != null && expectedGeneration == generation;
      final select = _db.prepare('SELECT payload_json FROM wals WHERE row_key=?');
      final selectKept = _db.prepare(_keptSql);
      final upsert = _db.prepare(_upsertSql);
      final delete = _db.prepare('DELETE FROM wals WHERE row_key=?');
      final shadow = _CustodyShadow(this, now);
      final upserted = <String, Map<String, dynamic>>{};
      final removed = <String>[];
      var nextSeq = _nextSeq();
      try {
        Map<String, dynamic>? stored(String key) {
          final rows = select.select([key]);
          return rows.isEmpty ? null : jsonDecode(rows.single['payload_json'] as String) as Map<String, dynamic>;
        }

        Row? keptOf(String key) => selectKept.select([key]).firstOrNull;

        void drop(String key) {
          delete.execute([key]);
          upserted.remove(key);
          removed.add(key);
        }

        for (final original in removedOriginals) {
          final key = rowKey(original);
          final current = stored(key);
          if (current == null) continue;
          // A different stored image is another writer's (or an in-memory duplicate's) row: never
          // delete it on this writer's stale view.
          if (!_equality.equals(current, original)) {
            if (direct) continue;
            throw WalSqliteConflict(key);
          }
          drop(key);
        }
        for (final change in changed) {
          final after = change.row;
          final original = change.original;
          Map<String, dynamic> next = after;
          Row? kept;
          if (original != null) {
            final oldKey = rowKey(original);
            if (!direct) {
              final current = stored(oldKey);
              if (current == null) throw WalSqliteConflict(oldKey);
              next = _merge(oldKey, current, original, after);
            }
            final key = rowKey(next);
            if (key != oldKey) {
              if (!direct && stored(key) != null) throw WalSqliteConflict(key);
              kept = keptOf(oldKey); // a moved identity keeps its place, id and custody
              drop(oldKey);
            }
          } else if (!direct) {
            final current = stored(rowKey(after));
            if (current != null && !_equality.equals(current, after)) throw WalSqliteConflict(rowKey(after));
          }
          final key = rowKey(next);
          final payload = jsonEncode(next);
          kept ??= keptOf(key);
          final seq = kept?['seq'] as int? ?? nextSeq++;
          upsert.execute([..._columns(key, next, payload, now, seq), ...shadow.columns(kept, original, next)]);
          removed.remove(key);
          upserted[key] = next;
        }
        shadow.save();
      } finally {
        select.dispose();
        selectKept.dispose();
        upsert.dispose();
        delete.dispose();
      }
      return (generation: _bumpGeneration(), upserted: upserted, removed: removed);
    });
  }

  /// Field-wise rebase, identical to `WalIndexRebaser.rebase` for one row.
  static Map<String, dynamic> _merge(
      String key, Map<String, dynamic> current, Map<String, dynamic> before, Map<String, dynamic> after) {
    final merged = {...current};
    for (final field in {...before.keys, ...after.keys}) {
      if (_equality.equals(before[field], after[field]) && before.containsKey(field) == after.containsKey(field)) {
        continue;
      }
      final matchesBefore =
          current.containsKey(field) == before.containsKey(field) && _equality.equals(current[field], before[field]);
      final matchesAfter =
          current.containsKey(field) == after.containsKey(field) && _equality.equals(current[field], after[field]);
      if (!matchesBefore && !matchesAfter) throw WalSqliteConflict(key, field);
      if (after.containsKey(field)) {
        merged[field] = after[field];
      } else {
        merged.remove(field);
      }
    }
    return merged;
  }

  static const _upsertSql = '''INSERT INTO wals(row_key, wal_id, status, storage, owner_uid,
      file_path, timer_start, seconds, synced_at, hold_for_user, audio_evidence, sync_job_id, conversation_id,
      capture_root, storage_total_bytes, resident, updated_at, seq, payload_json,
      id, custody_state, custody_reason, route, next_attempt_at, attempts, lease_owner, lease_until, job_id,
      proof_digest)
      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
      ON CONFLICT(row_key) DO UPDATE SET wal_id=excluded.wal_id, status=excluded.status, storage=excluded.storage,
      owner_uid=excluded.owner_uid, file_path=excluded.file_path, timer_start=excluded.timer_start,
      seconds=excluded.seconds, synced_at=excluded.synced_at, hold_for_user=excluded.hold_for_user,
      audio_evidence=excluded.audio_evidence, sync_job_id=excluded.sync_job_id,
      conversation_id=excluded.conversation_id, capture_root=excluded.capture_root,
      storage_total_bytes=excluded.storage_total_bytes, resident=excluded.resident, updated_at=excluded.updated_at,
      seq=excluded.seq, payload_json=excluded.payload_json, id=excluded.id, custody_state=excluded.custody_state,
      custody_reason=excluded.custody_reason, route=excluded.route, next_attempt_at=excluded.next_attempt_at,
      attempts=excluded.attempts, lease_owner=excluded.lease_owner, lease_until=excluded.lease_until,
      job_id=excluded.job_id, proof_digest=excluded.proof_digest''';

  /// What survives a rewrite of a row: its place, its id and its shadow custody.
  static const _keptSql = 'SELECT seq, id, $_custodyColumns FROM wals WHERE row_key=?';
  static const _custodyColumns = 'custody_state, custody_reason, route, next_attempt_at, attempts, lease_owner, '
      'lease_until, job_id, proof_digest';

  int _nextSeq() => (_db.select('SELECT MAX(seq) m FROM wals').single['m'] as int? ?? 0) + 1;

  /// Replaces every row (full-snapshot writers such as legacy migrations).
  int replaceAll(Iterable<Map<String, dynamic>> rows, {bool requireAuthority = false, int? nowMs}) {
    final now = nowMs ?? DateTime.now().millisecondsSinceEpoch;
    return transaction(() {
      if (requireAuthority && !authoritative) throw WalSqliteNotAuthoritative();
      _replaceRows('DELETE FROM wals', const [], rows, now);
      return _bumpGeneration();
    });
  }

  /// Replaces the working set only (see [visitRows]): cold rows stay as stored.
  /// For full-snapshot writers whose ledger loaded only the working set.
  int replaceWarm(Iterable<Map<String, dynamic>> rows, int coldBefore, {bool requireAuthority = false, int? nowMs}) {
    final now = nowMs ?? DateTime.now().millisecondsSinceEpoch;
    return transaction(() {
      if (requireAuthority && !authoritative) throw WalSqliteNotAuthoritative();
      _replaceRows('DELETE FROM wals WHERE resident=1 OR timer_start >= ?', [coldBefore], rows, now);
      return _bumpGeneration();
    });
  }

  /// Runs [delete], then inserts [rows] in order. A row that was stored before keeps its id and custody.
  void _replaceRows(String delete, List<Object?> args, Iterable<Map<String, dynamic>> rows, int now) {
    final select = _db.prepare(_keptSql), insert = _db.prepare(_upsertSql);
    final shadow = _CustodyShadow(this, now);
    try {
      final keyed = [for (final row in rows) (rowKey(row), row)];
      final kept = {
        for (final (key, _) in keyed) key: select.select([key]).firstOrNull
      };
      _db.execute(delete, args);
      var seq = _nextSeq();
      for (final (key, row) in keyed) {
        insert.execute([
          ..._columns(key, row, jsonEncode(row), now, seq++),
          ...shadow.columns(kept[key], null, row),
        ]);
      }
      shadow.save();
    } finally {
      select.dispose();
      insert.dispose();
    }
  }

  static List<Object?> _columns(String key, Map<String, dynamic> row, String payload, int now, int seq) => [
        key,
        '${row['device'] ?? 'phone'}_${row['timer_start']}',
        row['status'] ?? 'inProgress',
        row['storage'] ?? 'mem',
        row['owner_uid'],
        row['file_path'],
        row['timer_start'] ?? 0,
        row['seconds'] ?? 0,
        row['synced_at'] ?? 0,
        row['hold_for_user'] == true ? 1 : 0,
        row['audio_evidence'],
        row['job_id'],
        row['conversation_id'],
        row['capture_root'],
        row['storage_total_bytes'] ?? 0,
        residentRow(row) ? 1 : 0,
        now,
        seq,
        payload,
      ];

  /// One-shot import from the JSON index; also makes this store authoritative.
  /// Idempotent: a store already authoritative is left alone. The row count is
  /// verified inside the transaction before the marker is written, so a crash
  /// leaves the store unmarked and the next boot imports again from the
  /// untouched JSON files. A store handed back to JSON imports again in full.
  bool migrateFromJson(List<Map<String, dynamic>> rows, {int? nowMs, void Function()? beforeCommitForTesting}) {
    if (authoritative) return false;
    final now = nowMs ?? DateTime.now().millisecondsSinceEpoch;
    final expected = {for (final row in rows) rowKey(row)}.length;
    transaction(() {
      if (authoritative) return;
      _replaceRows('DELETE FROM wals', const [], rows, now);
      final count = _db.select('SELECT COUNT(*) n FROM wals').single['n'] as int;
      if (count != expected) throw StateError('WAL index migration count mismatch: $count != $expected');
      _setMeta(_authorityKey, '1');
      _setMeta('migrated_rows', '$count');
      _setMeta('migrated_source_rows', '${rows.length}');
      _setMeta('migrated_at_ms', '$now');
      _bumpGeneration();
      beforeCommitForTesting?.call();
    });
    return true;
  }

  /// Hands the index back to the JSON files (kill switch). Inside one IMMEDIATE
  /// transaction, so no other engine commits between the export and the
  /// marker: [write] gets every row and checkpoint and must make them durable
  /// before it returns. Returns false when the store was not authoritative.
  bool relinquish(void Function(List<Map<String, dynamic>> rows, Map<String, Map<String, dynamic>> checkpoints) write,
      {int? nowMs}) {
    return transaction(() {
      if (!authoritative) return false;
      write(allRows(), allCustodyCheckpoints());
      _db.execute('DELETE FROM pendant_custody_checkpoints');
      _db.execute('DELETE FROM pendant_ranges');
      _setMeta(_authorityKey, '0');
      _setMeta('relinquished_at_ms', '${nowMs ?? DateTime.now().millisecondsSinceEpoch}');
      _bumpGeneration();
      return true;
    });
  }

  String? meta(String key) {
    final rows = _db.select('SELECT value FROM meta WHERE key=?', [key]);
    return rows.isEmpty ? null : rows.single['value'] as String;
  }

  void setMeta(String key, String value) => _setMeta(key, value);
  void _setMeta(String key, String value) =>
      _db.execute('INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)', [key, value]);

  /// Committed by any connection since this one last looked.
  int get dataVersion => _db.select('PRAGMA data_version').single['data_version'] as int;

  Object? pragma(String name) => _db.select('PRAGMA $name').single.values.first;

  int get rowCount => _db.select('SELECT COUNT(*) n FROM wals').single['n'] as int;

  List<Map<String, dynamic>> _payloads(ResultSet rows) =>
      [for (final row in rows) jsonDecode(row['payload_json'] as String) as Map<String, dynamic>];

  /// The rows the UI isolate holds: every resident row of [ownerUids] (null
  /// matches unstamped legacy rows), plus, per owner, the newest
  /// [recentTerminal] terminal rows and, when given, every terminal row that
  /// started at or after [recentSince]. Each branch is an index range on
  /// `(owner_uid, resident, timer_start DESC)`: no sort, no table scan.
  List<Map<String, dynamic>> workingSet({
    required List<String?> ownerUids,
    int recentTerminal = 200,
    int? recentSince,
  }) {
    final since = recentSince ?? 1 << 62;
    final resident = _db.prepare('SELECT payload_json FROM wals WHERE owner_uid IS ? AND resident=1');
    final recent =
        _db.prepare('SELECT payload_json FROM wals WHERE owner_uid IS ? AND resident=0 AND timer_start >= ?');
    final newest = _db.prepare('SELECT payload_json FROM wals WHERE owner_uid IS ? AND resident=0 AND timer_start < ? '
        'ORDER BY timer_start DESC LIMIT ?');
    try {
      return [
        for (final owner in ownerUids.toSet()) ...[
          ..._payloads(resident.select([owner])),
          if (recentSince != null) ..._payloads(recent.select([owner, since])),
          ..._payloads(newest.select([owner, since, recentTerminal])),
        ],
      ];
    } finally {
      resident.dispose();
      recent.dispose();
      newest.dispose();
    }
  }

  /// The cold boundary of a load that keeps the newest [recentTerminal]
  /// non-resident rows: the timer_start of the [recentTerminal]-th newest one.
  /// Cold history is every non-resident row that started strictly before it.
  /// Null when there are no more than [recentTerminal] such rows: nothing is cold.
  int? coldBefore(int recentTerminal) {
    if (recentTerminal <= 0) return null;
    final rows = _db.select(
        'SELECT timer_start FROM wals WHERE resident=0 ORDER BY timer_start DESC LIMIT 1 OFFSET ?', [recentTerminal]);
    if (rows.isEmpty) return null;
    // The (N+1)-th newest exists, so the N-th newest bounds the kept window.
    final kept = _db.select('SELECT timer_start FROM wals WHERE resident=0 ORDER BY timer_start DESC LIMIT 1 OFFSET ?',
        [recentTerminal - 1]);
    final boundary = kept.single['timer_start'] as int;
    // Rows tied with the boundary stay warm; cold only when something is strictly older.
    final older = _db.select('SELECT 1 FROM wals WHERE resident=0 AND timer_start < ? LIMIT 1', [boundary]);
    return older.isEmpty ? null : boundary;
  }

  /// Walk one snapshot without materializing a ResultSet. The cursor holds just
  /// the current row. Account for the decoded Dart strings (at most two bytes
  /// per UTF-16 code unit), including the detached conversation. An oversized
  /// row runs alone. Only the caller's final projection survives a page.
  void visitRows(
    void Function(Map<String, dynamic>, String?) visit, {
    int? coldBefore,
    bool inventory = false,
    int pageBytes = 1024 * 1024,
    int pageRows = 1000,
    void Function(int rows, int bytes)? onPage,
  }) {
    if (pageBytes <= 0 || pageRows <= 0) throw ArgumentError('Invalid recording page budget');
    // Separate the large value before Dart decodes it. Never repair broken
    // JSON here: feed the original to the decoder so the snapshot fails closed.
    const field = r'$.on_device_conversation';
    const hasText = "CASE WHEN json_valid(payload_json) THEN json_type(payload_json, '$field') = 'object' ELSE 0 END";
    final text = inventory ? 'NULL' : "CASE WHEN $hasText THEN json_extract(payload_json, '$field') END";
    final projection =
        "CASE WHEN $hasText THEN json_remove(payload_json, '$field') ELSE payload_json END AS metadata, $text AS conversation";
    var count = 0, bytes = 0;
    void read(Row record) {
      final raw = record['metadata'] as String;
      final conversation = record['conversation'] as String?;
      final size = 2 * (raw.length + (conversation?.length ?? 0));
      if (count > 0 && (bytes + size > pageBytes || count >= pageRows)) {
        onPage?.call(count, bytes);
        count = bytes = 0;
      }
      bytes += size;
      count++;
      visit(jsonDecode(raw) as Map<String, dynamic>, conversation);
    }

    if (coldBefore == null) {
      final statement = _db.prepare('SELECT $projection FROM wals ORDER BY seq');
      try {
        final cursor = statement.selectCursor();
        while (cursor.moveNext()) {
          read(cursor.current);
        }
      } finally {
        statement.dispose();
      }
    } else {
      // Seek both ranges and order only keys. Scanning in sequence order
      // would visit all retired history, even on a small active ledger.
      // The first released stores lacked this index, and a read-only connection cannot add it.
      const index = 'wals_terminal_recent';
      final indexed = _db.select("SELECT 1 FROM sqlite_master WHERE type='index' AND name='$index'").isNotEmpty;
      final from = indexed ? 'wals INDEXED BY $index' : 'wals';
      final keys = _db.prepare(
        'SELECT row_key, seq FROM $from WHERE resident=1 '
        'UNION ALL SELECT row_key, seq FROM $from '
        'WHERE resident=0 AND timer_start >= ? ORDER BY seq, row_key',
      );
      try {
        final cursor = keys.selectCursor([coldBefore]);
        final byKey = _db.prepare('SELECT $projection FROM wals WHERE row_key=?');
        try {
          while (cursor.moveNext()) {
            read(byKey.select([cursor.current['row_key']]).single);
          }
        } finally {
          byKey.dispose();
        }
      } finally {
        keys.dispose();
      }
    }
    if (count > 0) onPage?.call(count, bytes);
  }

  /// Consume each payload inside the statement lifetime. Census and totals need
  /// one consistent snapshot, but neither needs a list of every payload.
  T withPayloads<T>(
    T Function(Iterable<(String, Map<String, dynamic>)>) read, {
    int? coldBefore,
    String where = '',
    List<Object?> args = const [],
    Iterable<String> exclude = const [],
    bool keys = false,
  }) {
    final (notExcluded, excludeArgs) = _notExcluded(exclude);
    final columns = keys ? 'row_key, payload_json' : 'payload_json';
    final statement = _db.prepare(coldBefore == null
        ? 'SELECT $columns FROM wals ORDER BY seq'
        : 'SELECT $columns FROM wals WHERE resident=0 AND timer_start < ?$notExcluded'
            "${where.isEmpty ? '' : ' AND ($where)'} ORDER BY timer_start DESC, row_key DESC");
    try {
      final cursor = statement.selectCursor([if (coldBefore != null) coldBefore, ...excludeArgs, ...args]);
      Iterable<(String, Map<String, dynamic>)> payloads() sync* {
        while (cursor.moveNext()) {
          yield (
            keys ? cursor.current['row_key'] as String : '',
            jsonDecode(cursor.current['payload_json'] as String) as Map<String, dynamic>
          );
        }
      }

      return read(payloads());
    } finally {
      statement.dispose();
    }
  }

  /// Cold rows (non-resident, started before [coldBefore]) matching [where],
  /// newest first, with their row keys. [where] and [args] are fixed SQL
  /// fragments built by [WalColdQuery]; nothing here interpolates row data.
  /// Rows keyed in [exclude] are left out in SQL, before any payload is decoded.
  List<(String, Map<String, dynamic>)> coldRows(
    int coldBefore, {
    String where = '',
    List<Object?> args = const [],
    int? limit,
    Iterable<String> exclude = const [],
  }) {
    final (notExcluded, excludeArgs) = _notExcluded(exclude);
    final rows = _db.select(
        'SELECT row_key, payload_json FROM wals WHERE resident=0 AND timer_start < ?$notExcluded'
        '${where.isEmpty ? '' : ' AND ($where)'} ORDER BY timer_start DESC, row_key DESC'
        '${limit == null ? '' : ' LIMIT $limit'}',
        [coldBefore, ...excludeArgs, ...args]);
    return [
      for (final row in rows)
        (row['row_key'] as String, jsonDecode(row['payload_json'] as String) as Map<String, dynamic>),
    ];
  }

  /// Sign-out: stamps [uid] on cold rows with no owner, as the ledger stamps the
  /// rows it holds, so the next account cannot admit them. Native batch receipts
  /// (never admitted without an owner) and rows in [exclude] (the ledger's own) keep
  /// no owner. A terminal row whose stamped identity is already taken is a twin of
  /// that account's row (same file or device slot): only the twin's row goes, its
  /// file stays with the row that owns it, so no later stamp, load, warm promotion
  /// or JSON export can hand it to another account. Each row keeps its insertion
  /// order. Returns the rows stamped or collapsed. A null [coldBefore] stamps every
  /// ownerless row, warm and resident too (a sign-out the next launch completes).
  int stampOwnerlessCold(int? coldBefore, String uid, {Set<String> exclude = const {}, int? nowMs}) {
    final now = nowMs ?? DateTime.now().millisecondsSinceEpoch;
    return transaction(() {
      if (!authoritative) throw WalSqliteNotAuthoritative();
      final rows = coldBefore == null
          ? _db.select('SELECT row_key, seq, id, $_custodyColumns, payload_json FROM wals WHERE owner_uid IS NULL')
          : _db.select(
              'SELECT row_key, seq, id, $_custodyColumns, payload_json FROM wals '
              'WHERE resident=0 AND timer_start < ? AND owner_uid IS NULL',
              [coldBefore]);
      final taken = _db.prepare('SELECT 1 FROM wals WHERE row_key=?');
      final delete = _db.prepare('DELETE FROM wals WHERE row_key=?');
      final upsert = _db.prepare(_upsertSql);
      var stamped = 0;
      try {
        for (final row in rows) {
          final key = row['row_key'] as String;
          if (exclude.contains(key)) continue;
          final payload = jsonDecode(row['payload_json'] as String) as Map<String, dynamic>;
          final file = payload['file_path'];
          if (file is String && file.split('/').last.startsWith('audio_omibatch')) continue;
          payload['owner_uid'] = uid;
          final next = rowKey(payload);
          delete.execute([key]);
          stamped++;
          if (taken.select([next]).isNotEmpty) continue;
          upsert.execute([
            ..._columns(next, payload, jsonEncode(payload), now, row['seq'] as int),
            row['id'],
            for (final column in _custodyColumns.split(', ')) row[column],
          ]);
        }
      } finally {
        taken.dispose();
        delete.dispose();
        upsert.dispose();
      }
      if (stamped > 0) _bumpGeneration();
      return stamped;
    });
  }

  /// Paths outside a cleanup's memory snapshot. Include every owner and
  /// resident status, even rows committed by another engine after load.
  Iterable<String> unloadedFilePaths(List<String> shadow) {
    final (where, args) = _notExcluded(shadow);
    return _db
        .select('SELECT file_path FROM wals WHERE file_path IS NOT NULL$where', args)
        .map((row) => row['file_path'] as String);
  }

  /// Cold rows naming each of [basenames] (keyed by [walStoredFileKey] with [foldCase]), counted per name.
  /// [exclude] row keys (rows the caller already holds) do not count.
  Map<String, int> coldFileReferences(int coldBefore, Set<String> basenames,
      {Iterable<String> exclude = const [], bool foldCase = true}) {
    final counts = <String, int>{};
    if (basenames.isEmpty) return counts;
    final (notExcluded, excludeArgs) = _notExcluded(exclude);
    final rows = _db.select(
        'SELECT file_path FROM wals WHERE resident=0 AND timer_start < ? AND file_path IS NOT NULL$notExcluded',
        [coldBefore, ...excludeArgs]);
    for (final row in rows) {
      final name = walStoredFileKey((row['file_path'] as String).split('/').last, foldCase: foldCase);
      if (!basenames.contains(name)) continue;
      counts.update(name, (n) => n + 1, ifAbsent: () => 1);
    }
    return counts;
  }

  /// An anti-join on [exclude] row keys, bound as one JSON array: rows the
  /// caller already holds are skipped by SQLite, never decoded.
  static (String, List<Object?>) _notExcluded(Iterable<String> exclude) => exclude.isEmpty
      ? ('', const [])
      : (' AND row_key NOT IN (SELECT value FROM json_each(?))', [jsonEncode(exclude.toList())]);

  /// Candidate payloads only. Reserve aliases across owners with a covering
  /// file-path index scan, including rows outside the loaded working set.
  List<Map<String, dynamic>> retainedCopies(int cutoff) {
    final seen = <String>{}, shared = <String>{};
    for (final row in _db.select('SELECT file_path FROM wals WHERE file_path IS NOT NULL')) {
      final name = (row['file_path'] as String).split('/').last.toLowerCase();
      if (!seen.add(name)) shared.add(name);
    }
    // Clearing file_path moves a row to its device coordinates. Never let a
    // colliding identity overwrite another recording, including a prior clear.
    final occupied = {for (final r in _db.select('SELECT row_key FROM wals WHERE file_path IS NULL')) r['row_key']};
    final rows = _payloads(_db.select(
        "SELECT payload_json FROM wals WHERE status='synced' AND storage='disk' "
        "AND hold_for_user=0 AND file_path IS NOT NULL AND synced_at>0 AND synced_at<=? ORDER BY synced_at",
        [cutoff]));
    return [
      for (final row in rows)
        if (!shared.contains((row['file_path'] as String).split('/').last.toLowerCase()) &&
            occupied.add(rowKey({...row, 'file_path': null})))
          row,
    ];
  }

  // Validate payloads too. A corrupt or unowned cold row cannot be skipped.
  bool onlyRecordingOwner(String uid) {
    var seen = false;
    final statement = _db.prepare('SELECT owner_uid, payload_json FROM wals');
    try {
      final rows = statement.selectCursor();
      while (rows.moveNext()) {
        final row = rows.current;
        if (row['owner_uid'] != uid || decodeWalIndexRow(jsonDecode(row['payload_json'] as String)).ownerUid != uid) {
          return false;
        }
        seen = true;
      }
      return seen;
    } finally {
      statement.dispose();
    }
  }

  /// Every row in insertion order, as the JSON index held them.
  List<Map<String, dynamic>> allRows() => _payloads(_db.select('SELECT payload_json FROM wals ORDER BY seq'));

  /// Visit in [allRows] order. A bad payload aborts the entire projection.
  void visitKeyedRows(void Function(String, Map<String, dynamic>) visit) {
    withPayloads((rows) {
      for (final (key, row) in rows) {
        visit(key, row);
      }
    }, keys: true);
  }

  List<Map<String, dynamic>> byWalId(String walId) =>
      _payloads(_db.select('SELECT payload_json FROM wals WHERE wal_id=?', [walId]));

  List<Map<String, dynamic>> byFilePath(String filePath) =>
      _payloads(_db.select('SELECT payload_json FROM wals WHERE file_path=?', [filePath]));

  /// Whether a row names [name] as its whole file path or as that path's basename
  /// (a row may keep an old container's absolute path to the same file).
  bool namesFile(String name) => _db.select(
      "SELECT 1 FROM wals WHERE file_path=?1 OR substr(file_path, -length(?1) - 1)='/' || ?1 LIMIT 1",
      [name]).isNotEmpty;

  List<Map<String, dynamic>> byConversation(String conversationId) =>
      _payloads(_db.select('SELECT payload_json FROM wals WHERE conversation_id=?', [conversationId]));

  /// Every file name any row references, across all owners: the orphan
  /// census and receipt purges must never treat an indexed file as unindexed.
  Set<String> referencedBasenames({Set<String> exceptOwners = const {}}) {
    final rows = _db.select('SELECT owner_uid, file_path FROM wals WHERE file_path IS NOT NULL');
    return {
      for (final row in rows)
        if (!exceptOwners.contains(row['owner_uid'])) (row['file_path'] as String).split('/').last.toLowerCase(),
    };
  }

  Map<String, int> statusCounts() => {
        for (final row in _db.select('SELECT status, COUNT(*) n FROM wals GROUP BY status'))
          row['status'] as String: row['n'] as int,
      };

  // Pendant ring custody checkpoints, one row per device, replacing the
  // per-device JSON files rewritten through a temp file on every save.
  void putCustodyCheckpoint(String deviceId, int version, Map<String, dynamic> payload, {int? nowMs}) {
    final now = nowMs ?? DateTime.now().millisecondsSinceEpoch;
    _db.execute(
        'INSERT OR REPLACE INTO pendant_custody_checkpoints(device_id, version, payload_json, updated_at) '
        'VALUES(?,?,?,?)',
        [deviceId, version, jsonEncode(payload), now]);
    if (custodyShadowOn) _putPendantRanges(deviceId, pendantRangesFromCheckpoint(payload, now: now ~/ 1000));
  }

  void _putPendantRanges(String device, List<PendantRange> ranges) {
    _db.execute('DELETE FROM pendant_ranges WHERE device=?', [device]);
    for (final r in ranges) {
      _db.execute(
          'INSERT INTO pendant_ranges(device, ring_id, seq_start, seq_end, proof, observed_at) VALUES(?,?,?,?,?,?)',
          [device, r.ringId, r.seqStart, r.seqEnd, r.proof, r.observedAt]);
    }
  }

  List<PendantRange> pendantRanges() => [
        for (final r in _db.select('SELECT * FROM pendant_ranges ORDER BY device, ring_id, seq_start'))
          (
            device: r['device'] as String,
            ringId: r['ring_id'] as int,
            seqStart: r['seq_start'] as int,
            seqEnd: r['seq_end'] as int,
            proof: r['proof'] as String?,
            observedAt: r['observed_at'] as int,
          ),
      ];

  /// Imports a checkpoint read from the JSON file unless a newer row exists.
  void importCustodyCheckpoint(String deviceId, int version, Map<String, dynamic> payload, {int? nowMs}) {
    final now = nowMs ?? DateTime.now().millisecondsSinceEpoch;
    _db.execute(
        'INSERT OR IGNORE INTO pendant_custody_checkpoints(device_id, version, payload_json, updated_at) '
        'VALUES(?,?,?,?)',
        [deviceId, version, jsonEncode(payload), now]);
    if (_db.updatedRows != 0 && custodyShadowOn) {
      _putPendantRanges(deviceId, pendantRangesFromCheckpoint(payload, now: now ~/ 1000));
    }
  }

  Map<String, dynamic>? custodyCheckpoint(String deviceId) {
    final rows = _db.select('SELECT payload_json FROM pendant_custody_checkpoints WHERE device_id=?', [deviceId]);
    return rows.isEmpty ? null : jsonDecode(rows.single['payload_json'] as String) as Map<String, dynamic>;
  }

  Map<String, Map<String, dynamic>> allCustodyCheckpoints() => {
        for (final row in _db.select('SELECT device_id, payload_json FROM pendant_custody_checkpoints'))
          row['device_id'] as String: jsonDecode(row['payload_json'] as String) as Map<String, dynamic>,
      };

  void deleteCustodyCheckpoint(String deviceId) {
    _db.execute('DELETE FROM pendant_custody_checkpoints WHERE device_id=?', [deviceId]);
    _db.execute('DELETE FROM pendant_ranges WHERE device=?', [deviceId]);
  }

  // Custody shadow (SCA-9544 Stage 1). Nothing outside this section reads what it stores.

  static const _shadowOffKey = 'custody_shadow_off';
  // Never read the old unscoped totals, even when only one account remains.
  static String _shadowCountsKey(String owner) => 'custody_shadow_counts:$owner';
  static const _nextIdKey = 'custody_next_id';
  static const _unreadable = 'unreadable';

  /// The kill switch lives in the store so that every engine and worker obeys one answer.
  bool get custodyShadowOn => meta(_shadowOffKey) != '1';

  void setCustodyShadow({required bool on}) {
    if (on != custodyShadowOn) _setMeta(_shadowOffKey, on ? '0' : '1');
  }

  /// The stored shadow custody of one row; null when the shadow has not read it.
  CustodyRow? custodyOf(String key) {
    final row = _db.select(_keptSql, [key]).firstOrNull;
    return row == null ? null : _CustodyShadow.decode(row);
  }

  int? idOf(String key) => _db.select('SELECT id FROM wals WHERE row_key=?', [key]).firstOrNull?['id'] as int?;

  /// Reads at most [limit] rows the shadow has not seen: everything after the upgrade, and whatever a
  /// v1 build or a switched-off shadow wrote since. Each pass commits alone, so a crash loses at most
  /// one pass and never repeats or drops a row. Then reports for [owner], and with [takeCounts] starts
  /// the counts again at zero.
  CustodyShadowReport custodyShadowPass(
      {required String? owner,
      required Set<String> pairedDevices,
      int limit = 500,
      bool takeCounts = false,
      int? nowMs}) {
    final now = nowMs ?? DateTime.now().millisecondsSinceEpoch;
    return transaction(() {
      final shadow = _CustodyShadow(this, now);
      if (shadow.on) {
        final update = _db.prepare('UPDATE wals SET id=?, custody_state=?, custody_reason=?, route=?, '
            'next_attempt_at=?, attempts=?, lease_owner=?, lease_until=?, job_id=?, proof_digest=? WHERE row_key=?');
        try {
          for (final row in _db.select(
              'SELECT row_key, seq, id, $_custodyColumns, payload_json FROM wals WHERE custody_state IS NULL LIMIT ?',
              [limit])) {
            var columns = _CustodyShadow.unwritten;
            try {
              columns = shadow.columns(row, null, jsonDecode(row['payload_json'] as String) as Map<String, dynamic>);
            } catch (_) {
              // Falls through to unreadable.
            }
            // Marked, so that one bad row cannot fill every later pass; it still counts as unknown.
            if (columns[1] == null) columns = [...columns]..[1] = _unreadable;
            update.execute([...columns, row['row_key']]);
          }
        } finally {
          update.dispose();
        }
        shadow.save();
      }
      final remaining = _db.select('SELECT COUNT(*) n FROM wals WHERE custody_state IS NULL').single['n'] as int;
      final counts = owner == null || owner.isEmpty ? <String, int>{} : _shadowCounts(owner);
      if (takeCounts && owner != null && counts.isNotEmpty) _setMeta(_shadowCountsKey(owner), '{}');
      return (
        remaining: remaining,
        checked: counts['checked'] ?? 0,
        mismatched: counts['mismatched'] ?? 0,
        unsafeReleases: counts['unsafe'] ?? 0,
        pairs: {
          for (final entry in counts.entries)
            if (entry.key.contains('>')) entry.key: entry.value
        },
        // What the legacy pages call waiting to leave the phone: not held, not for on-device use.
        legacyPhoneSeconds: _db
            .select(
                "SELECT TOTAL(MAX(seconds, 0)) s FROM wals WHERE owner_uid IS ? AND resident=1 AND status='miss' "
                "AND storage='disk' AND hold_for_user=0 AND route IS NOT 'phone'",
                [owner])
            .single['s']
            .toInt(),
        backlog: AudioBacklog.project(
          seconds: {
            for (final row in _db.select(
                'SELECT custody_state, SUM(MAX(seconds, 0)) s FROM wals '
                'WHERE owner_uid IS ? AND custody_state IS NOT NULL GROUP BY custody_state',
                [owner]))
              if (CustodyState.parse(row['custody_state']) case final state?) state: row['s'] as int,
          },
          ranges: pendantRanges(),
          pairedDevices: pairedDevices,
          now: now ~/ 1000,
          unprojectedRows: remaining +
              (_db.select('SELECT COUNT(*) n FROM wals WHERE owner_uid IS ? AND custody_state=?',
                  [owner, _unreadable]).single['n'] as int),
        ),
      );
    });
  }

  Map<String, int> _shadowCounts(String owner) {
    try {
      return (jsonDecode(meta(_shadowCountsKey(owner)) ?? '{}') as Map<String, dynamic>).cast<String, int>();
    } catch (_) {
      return {};
    }
  }
}

/// The shadow's share of one write transaction. It can never fail the legacy write it rides on: a row
/// it cannot read is stored with null custody and stays pending.
class _CustodyShadow {
  _CustodyShadow(this._store, int nowMs)
      : on = _store.custodyShadowOn,
        _now = nowMs ~/ 1000;

  final WalSqliteStore _store;
  final bool on;
  final int _now;
  final _counts = <String, Map<String, int>>{};
  int? _nextId;

  static const unwritten = <Object?>[null, null, null, null, null, null, null, null, null, null];

  static CustodyRow? decode(Row row) {
    final state = CustodyState.parse(row['custody_state']);
    if (state == null) return null;
    return CustodyRow(
      state,
      reason: CustodyReason.parse(row['custody_reason']),
      route: CustodyRoute.parse(row['route']) ?? CustodyRoute.cloud,
      nextAttemptAt: row['next_attempt_at'] as int?,
      attempts: row['attempts'] as int? ?? 0,
      leaseOwner: row['lease_owner'] as String?,
      leaseUntil: row['lease_until'] as int?,
      jobId: row['job_id'] as String?,
      proofDigest: row['proof_digest'] as String?,
    );
  }

  /// `id` and the custody columns for a row being written. [kept] is its stored row, if any.
  List<Object?> columns(Row? kept, Map<String, dynamic>? before, Map<String, dynamic> after) {
    if (!on) return unwritten;
    try {
      final prior = kept == null ? null : decode(kept);
      final step = shadowCustodyStep(prior, before, after, now: _now);
      final owner = after['owner_uid'];
      if (prior != null && owner is String && owner.isNotEmpty && (before == null || before['owner_uid'] == owner)) {
        final counts = _counts.putIfAbsent(owner, () => {});
        void count(String key) => counts.update(key, (n) => n + 1, ifAbsent: () => 1);
        count('checked');
        if (!step.agreed) {
          count('mismatched');
          count('${prior.state.name}>${step.row.state.name}');
          if (step.row.state == CustodyState.reclaimed) count('unsafe');
        }
      }
      final row = step.row;
      return [
        kept?['id'] ?? _allocate(),
        row.state.name,
        row.reason?.name,
        row.route.name,
        row.nextAttemptAt,
        row.attempts,
        row.leaseOwner,
        row.leaseUntil,
        row.jobId,
        row.proofDigest,
      ];
    } catch (_) {
      return unwritten;
    }
  }

  // Never reuses an id, even after its row is deleted.
  int _allocate() {
    final next = _nextId ??
        max(int.tryParse(_store.meta(WalSqliteStore._nextIdKey) ?? '') ?? 1,
            (_store._db.select('SELECT MAX(id) m FROM wals WHERE id IS NOT NULL').single['m'] as int? ?? 0) + 1);
    _nextId = next + 1;
    return next;
  }

  /// Call once, last, inside the same transaction.
  void save() {
    try {
      if (_nextId case final next?) _store._setMeta(WalSqliteStore._nextIdKey, '$next');
      _counts.forEach((owner, counts) {
        final total = _store._shadowCounts(owner);
        counts.forEach((key, n) => total.update(key, (sum) => sum + n, ifAbsent: () => n));
        _store._setMeta(WalSqliteStore._shadowCountsKey(owner), jsonEncode(total));
      });
    } catch (_) {
      // Lost counts. If SQLite itself gave up on the transaction, its COMMIT still fails.
    }
  }
}

/// Convenience for callers holding live rows.
extension WalSqliteRows on WalSqliteStore {
  List<Wal> workingSetWals({required List<String?> ownerUids, int recentTerminal = 200, int? recentSince}) => [
        for (final row in workingSet(ownerUids: ownerUids, recentTerminal: recentTerminal, recentSince: recentSince))
          Wal.fromJson(row),
      ];
}

/// One-shot cleanup for the retired, shared pendant database. Runs off the UI isolate.
Future<void> eraseLegacyPendantInIsolate((String, String) args) async {
  final (filePath, owner) = args;
  // Never recreate the retired database if another erasure already removed it.
  final db = sqlite3.open(filePath, mode: OpenMode.readWrite);
  try {
    db.execute('PRAGMA secure_delete=ON');
    db.execute('BEGIN IMMEDIATE');
    final tables = db
        .select("SELECT name FROM sqlite_master WHERE type='table' AND name != 'sqlite_sequence'")
        .map((row) => row['name'] as String)
        .toSet();
    if (tables.contains('sources')) {
      if (tables.contains('frames')) {
        db.execute('DELETE FROM frames WHERE source IN (SELECT id FROM sources WHERE owner = ?)', [owner]);
      }
      db.execute('DELETE FROM sources WHERE owner = ?', [owner]);
    }
    if (tables.contains('erased')) db.execute('DELETE FROM erased WHERE owner = ?', [owner]);
    db.execute('COMMIT');

    // No writer remains in this build. Preserve unfamiliar schemas and any surviving rows.
    for (final table in tables) {
      if (!const {'sources', 'frames', 'erased'}.contains(table) ||
          db.select('SELECT 1 FROM $table LIMIT 1').isNotEmpty) {
        return;
      }
    }
  } finally {
    db.dispose();
  }
  for (final suffix in ['-wal', '-shm', '']) {
    final target = File('$filePath$suffix');
    if (await target.exists()) await target.delete();
  }
}
