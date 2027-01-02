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

import 'package:omi/services/wals/wal.dart';

part 'held_replay_worker.dart';
part 'wal_file_reservations.dart';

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

/// One row change. [original] is the payload this writer last committed or
/// loaded for the row (null for a row this writer believes is new).
typedef WalSqliteChange = ({Map<String, dynamic> row, Map<String, dynamic>? original});

/// What a commit wrote: the new generation, every row it upserted (by row key,
/// as stored) and every row key it deleted.
typedef WalSqliteCommit = ({int generation, Map<String, Map<String, dynamic>> upserted, List<String> removed});

const _equality = DeepCollectionEquality();

/// Where a row sits in insertion order. The key orders rows that share a [seq].
typedef WalRowPlace = ({int seq, String rowKey});

class WalSqliteStore {
  WalSqliteStore._(this._db) {
    opensForTesting++;
  }

  /// Stores opened on this isolate. Workers are separate isolates, so in a test this counts
  /// opens on the UI isolate only (foreground work budget).
  @visibleForTesting
  static int opensForTesting = 0;

  static const schemaVersion = 1;
  static const fileName = 'wal_index.sqlite';
  static const _authorityKey = 'migrated_from_json';
  static const _generationKey = 'generation';
  // Set when a sign-out could not stamp an ownerless cold row: cold reads then list none.

  /// Terminal statuses whose rows can leave the UI isolate's working set.
  static const terminalStatuses = {'synced', 'outsideRecoveryWindow', 'unsupportedAudio'};

  final Database _db;
  final _reservations = _WalFileReservations();

  /// `synchronous=FULL`: an index commit licenses pendant ring ADVANCE and
  /// receipt retirement, so a commit must survive power loss, not only an app
  /// crash (WAL mode with NORMAL can roll back the last commits on power loss).
  /// [create] false fails instead of creating an empty store: a writer must
  /// never commit into a store nobody imported.
  static WalSqliteStore open(String path, {bool create = true}) {
    final db = sqlite3.open(path, mode: create ? OpenMode.readWriteCreate : OpenMode.readWrite);
    try {
      // First: every later statement, even switching to WAL, waits for another engine's transaction.
      db.execute('PRAGMA busy_timeout=5000');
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
      db.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('schema_version', '$schemaVersion')");
    } catch (_) {
      db.dispose();
      rethrow;
    }
    return WalSqliteStore._(db);
  }

  /// A read-only connection for the cold-history reader worker: it waits for
  /// another engine's lock like a writer would, but never runs schema setup or
  /// writes metadata, so it can open while a long write holds the store.
  static WalSqliteStore openReader(String path) {
    final db = sqlite3.open(path, mode: OpenMode.readOnly);
    try {
      db.execute('PRAGMA busy_timeout=5000');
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
      final selectSeq = _db.prepare('SELECT seq FROM wals WHERE row_key=?');
      final upsert = _db.prepare(_upsertSql);
      final delete = _db.prepare('DELETE FROM wals WHERE row_key=?');
      final upserted = <String, Map<String, dynamic>>{};
      final removed = <String>[];
      var nextSeq = _nextSeq();
      try {
        Map<String, dynamic>? stored(String key) {
          final rows = select.select([key]);
          return rows.isEmpty ? null : jsonDecode(rows.single['payload_json'] as String) as Map<String, dynamic>;
        }

        int? seqOf(String key) {
          final rows = selectSeq.select([key]);
          return rows.isEmpty ? null : rows.single['seq'] as int;
        }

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
          int? seq;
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
              seq = seqOf(oldKey); // a moved identity keeps its place
              drop(oldKey);
            }
          } else if (!direct) {
            final current = stored(rowKey(after));
            if (current != null && !_equality.equals(current, after)) throw WalSqliteConflict(rowKey(after));
          }
          final key = rowKey(next);
          final payload = jsonEncode(next);
          seq ??= seqOf(key) ?? nextSeq++;
          upsert.execute(_columns(key, next, payload, now, seq));
          removed.remove(key);
          upserted[key] = next;
        }
      } finally {
        select.dispose();
        selectSeq.dispose();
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

  static const _upsertSql = '''INSERT OR REPLACE INTO wals(row_key, wal_id, status, storage, owner_uid,
      file_path, timer_start, seconds, synced_at, hold_for_user, audio_evidence, sync_job_id, conversation_id,
      capture_root, storage_total_bytes, resident, updated_at, seq, payload_json)
      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''';

  int _nextSeq() => (_db.select('SELECT MAX(seq) m FROM wals').single['m'] as int? ?? 0) + 1;

  /// Replaces every row (full-snapshot writers such as legacy migrations).
  int replaceAll(Iterable<Map<String, dynamic>> rows, {bool requireAuthority = false, int? nowMs}) {
    final now = nowMs ?? DateTime.now().millisecondsSinceEpoch;
    return transaction(() {
      if (requireAuthority && !authoritative) throw WalSqliteNotAuthoritative();
      final protected = _unreadableKeys().toSet();
      final (kept, args) = _notExcluded(protected);
      _db.execute('DELETE FROM wals WHERE 1$kept', args);
      _insertAll(rows, now, protected: protected);
      return _bumpGeneration();
    });
  }

  /// Replaces the working set only (see [visitRows]): cold rows stay as stored.
  /// For full-snapshot writers whose ledger loaded only the working set.
  int replaceWarm(Iterable<Map<String, dynamic>> rows, int coldBefore, {bool requireAuthority = false, int? nowMs}) {
    final now = nowMs ?? DateTime.now().millisecondsSinceEpoch;
    return transaction(() {
      if (requireAuthority && !authoritative) throw WalSqliteNotAuthoritative();
      final protected = _unreadableKeys().toSet();
      final (kept, args) = _notExcluded(protected);
      _db.execute('DELETE FROM wals WHERE (resident=1 OR timer_start >= ?)$kept', [coldBefore, ...args]);
      _insertAll(rows, now, protected: protected);
      return _bumpGeneration();
    });
  }

  void _insertAll(Iterable<Map<String, dynamic>> rows, int now, {Set<String> protected = const {}}) {
    final insert = _db.prepare(_upsertSql);
    try {
      var seq = _nextSeq();
      for (final row in rows) {
        final key = rowKey(row);
        if (!protected.contains(key)) insert.execute(_columns(key, row, jsonEncode(row), now, seq++));
      }
    } finally {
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
      _db.execute('DELETE FROM wals');
      _insertAll(rows, now);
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
      // JSON has no indexed path to preserve an unreadable sibling's claim.
      if (reservedFiles.isNotEmpty) throw const FormatException('Unresolved shared recording');
      write(allRows(), allCustodyCheckpoints());
      _db.execute('DELETE FROM pendant_custody_checkpoints');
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

  /// Runs [visit] on one row at a time. `select` copies every row out first, which for a long list is
  /// hundreds of MB of JSON text: enough to end the process.
  void _eachRow(String sql, List<Object?> args, void Function(Row row) visit) {
    final statement = _db.prepare(sql);
    try {
      final cursor = statement.selectCursor(args);
      while (cursor.moveNext()) {
        visit(cursor.current);
      }
    } finally {
      statement.dispose();
    }
  }

  static Map<String, dynamic>? _decode(Object? payload) {
    try {
      return jsonDecode(payload as String) as Map<String, dynamic>;
    } catch (_) {
      // Never written by this store's writers.
      return null;
    }
  }

  /// Rows no load can hand to a ledger, so a ledger's snapshot does not name them: replacing the
  /// index must not remove them.
  List<String> _unreadableKeys() {
    final keys = <String>[];
    final blocked = reservedFiles;
    _eachRow('SELECT row_key, file_path, payload_json FROM wals', const [], (row) {
      final key = row['row_key'] as String;
      if (WalFileReservations.reserved(blocked, row['file_path'])) {
        keys.add(key);
        return;
      }
      try {
        decodeWalIndexRow(_decode(row['payload_json']));
      } catch (_) {
        keys.add(key);
      }
    });
    return keys;
  }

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
  /// [limit] bounds a worker reply. Count even hidden rows toward the cursor.
  /// Only display reads can skip damaged rows. Inventory must see all references.
  WalRowPlace? visitRows(
    void Function(Map<String, dynamic>, String?) visit, {
    int? coldBefore,
    bool inventory = false,
    WalRowPlace? after,
    int? limit,
    void Function()? onSkipped,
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
    final blocked = inventory ? const <String>{} : reservedFiles;
    WalRowPlace? last;
    var visited = 0, count = 0, bytes = 0;
    void read(Row record) {
      if (limit != null) {
        visited++;
        last = (seq: record['seq'] as int, rowKey: record['row_key'] as String);
      }
      if (WalFileReservations.reserved(blocked, record['file_path'])) {
        if (onSkipped == null) throw const FormatException('Unresolved shared recording');
        onSkipped();
        return;
      }
      final raw = record['metadata'] as String;
      final conversation = record['conversation'] as String?;
      final size = 2 * (raw.length + (conversation?.length ?? 0));
      if (count > 0 && (bytes + size > pageBytes || count >= pageRows)) {
        onPage?.call(count, bytes);
        count = bytes = 0;
      }
      bytes += size;
      count++;
      final row = _decode(raw);
      if (row == null) {
        if (onSkipped == null) throw const FormatException('Unreadable recording');
        onSkipped();
        return;
      }
      visit(row, conversation);
    }

    final columns = 'row_key, seq, file_path, $projection';
    if (coldBefore == null || after != null) {
      final seek = after == null ? '1' : '(seq, row_key) > (?, ?)';
      final warm = coldBefore == null ? '' : ' AND (resident=1 OR timer_start >= ?)';
      _eachRow(
          'SELECT $columns FROM wals WHERE $seek$warm ORDER BY seq, row_key LIMIT ?',
          [
            if (after != null) ...[after.seq, after.rowKey],
            if (coldBefore != null) coldBefore,
            limit ?? -1
          ],
          read);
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
        'WHERE resident=0 AND timer_start >= ? ORDER BY seq, row_key LIMIT ?',
      );
      try {
        final cursor = keys.selectCursor([coldBefore, limit ?? -1]);
        final byKey = _db.prepare('SELECT $columns FROM wals WHERE row_key=?');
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
    return visited == limit ? last : null;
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
    // The raw inventory must still see every reference and fail on damage.
    final blocked = coldBefore == null ? const <String>{} : reservedFiles;
    final columns = keys ? 'row_key, file_path, payload_json' : 'file_path, payload_json';
    final statement = _db.prepare(coldBefore == null
        ? 'SELECT $columns FROM wals ORDER BY seq'
        : 'SELECT $columns FROM wals WHERE resident=0 AND timer_start < ?$notExcluded'
            "${where.isEmpty ? '' : ' AND ($where)'} ORDER BY timer_start DESC, row_key DESC");
    try {
      final cursor = statement.selectCursor([if (coldBefore != null) coldBefore, ...excludeArgs, ...args]);
      Iterable<(String, Map<String, dynamic>)> payloads() sync* {
        while (cursor.moveNext()) {
          final row = cursor.current;
          if (coldBefore != null && WalFileReservations.reserved(blocked, row['file_path'])) continue;
          final payload = _decode(row['payload_json']);
          if (payload == null) {
            if (coldBefore == null) throw const FormatException('Unreadable inventory row');
            continue;
          }
          // Custody checks use the decoded path but reservations use the indexed one.
          // A disagreement must not let a held row pass under a different name.
          if (keys && coldBefore == null && row['file_path'] != payload['file_path']) {
            throw const FormatException('Recording file reference changed');
          }
          yield (keys ? row['row_key'] as String : '', payload);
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
  /// Rows keyed in [exclude] are left out in SQL, before any payload is decoded. A row whose text
  /// cannot be read has no payload.
  List<({String key, int timerStart, Map<String, dynamic>? row})> coldRows(
    int coldBefore, {
    String where = '',
    List<Object?> args = const [],
    int? limit,
    Iterable<String> exclude = const [],
  }) {
    final (notExcluded, excludeArgs) = _notExcluded(exclude);
    final blocked = reservedFiles;
    final rows = _db.select(
        'SELECT row_key, timer_start, file_path, payload_json FROM wals WHERE resident=0 AND timer_start < ?$notExcluded'
        '${where.isEmpty ? '' : ' AND ($where)'} ORDER BY timer_start DESC, row_key DESC'
        '${limit == null ? '' : ' LIMIT $limit'}',
        [coldBefore, ...excludeArgs, ...args]);
    return [
      for (final row in rows)
        (
          key: row['row_key'] as String,
          timerStart: row['timer_start'] as int,
          row: WalFileReservations.reserved(blocked, row['file_path']) ? null : _decode(row['payload_json']),
        ),
    ];
  }

  /// Sign-out: stamps [uid] on cold rows with no owner, as the ledger stamps the
  /// rows it holds, so the next account cannot admit them. Native batch receipts
  /// (never admitted without an owner) and rows in [exclude] (the ledger's own) keep
  /// no owner. An unresolved shared file keeps all its rows unchanged. A
  /// duplicate device slot can still collapse. Each row keeps its insertion
  /// order. Returns the rows stamped or collapsed. A null [coldBefore] stamps every
  /// ownerless row, warm and resident too (a sign-out the next launch completes).
  int stampOwnerlessCold(int? coldBefore, String uid, {Set<String> exclude = const {}, int? nowMs}) {
    final now = nowMs ?? DateTime.now().millisecondsSinceEpoch;
    return transaction(() {
      if (!authoritative) throw WalSqliteNotAuthoritative();
      final rows = coldBefore == null
          ? _db.select('SELECT row_key, seq, file_path, payload_json FROM wals WHERE owner_uid IS NULL')
          : _db.select(
              'SELECT row_key, seq, file_path, payload_json FROM wals WHERE resident=0 AND timer_start < ? AND owner_uid IS NULL',
              [coldBefore]);
      final blocked = rows.isEmpty ? const <String>{} : reservedFiles;
      final taken = _db.prepare('SELECT 1 FROM wals WHERE row_key=?');
      final delete = _db.prepare('DELETE FROM wals WHERE row_key=?');
      final upsert = _db.prepare(_upsertSql);
      var stamped = 0;
      try {
        for (final row in rows) {
          final key = row['row_key'] as String;
          if (exclude.contains(key) || WalFileReservations.reserved(blocked, row['file_path'])) continue;
          final payload = _decode(row['payload_json']);
          try {
            if (payload == null ||
                payload['file_path'] != row['file_path'] ||
                decodeWalIndexRow(payload).timerStart <= 0) {
              continue;
            }
          } catch (_) {
            continue;
          }
          final file = payload['file_path'];
          if (file is String && file.split('/').last.startsWith('audio_omibatch')) continue;
          payload['owner_uid'] = uid;
          final next = rowKey(payload);
          delete.execute([key]);
          stamped++;
          if (taken.select([next]).isNotEmpty) continue;
          upsert.execute(_columns(next, payload, jsonEncode(payload), now, row['seq'] as int));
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
    final rows = _db.select(
        "SELECT file_path, payload_json FROM wals WHERE status='synced' AND storage='disk' "
        "AND hold_for_user=0 AND file_path IS NOT NULL AND synced_at>0 AND synced_at<=? ORDER BY synced_at",
        [cutoff]);
    final candidates = <Map<String, dynamic>>[];
    for (final stored in rows) {
      final path = stored['file_path'] as String;
      if (shared.contains(path.split('/').last.toLowerCase())) continue;
      final row = _decode(stored['payload_json']);
      if (row == null || row['file_path'] != path) continue;
      try {
        final wal = decodeWalIndexRow(row);
        if (wal.timerStart <= 0 || (wal.ownerUid ?? '').trim().isEmpty || wal.ownerUid == 'legacy') continue;
        if (occupied.add(rowKey({...row, 'file_path': null}))) candidates.add(row);
      } catch (_) {
        // A damaged row never authorizes reclaim.
      }
    }
    return candidates;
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

  /// Whether a row holds sound that came from the storage of [device].
  bool hasStorageAudioFrom(String device) {
    // Playback and recovered rows have different IDs. Compare the actual device
    // using the same decoder as the ledger, never a prefix of the ID.
    final blocked = reservedFiles;
    final target = device.toUpperCase();
    final statement = _db.prepare('''SELECT payload_json FROM wals WHERE CASE
        WHEN json_valid(payload_json) THEN json_extract(payload_json, '\$.original_storage') = 'sdcard'
          OR json_extract(payload_json, '\$.download_ring_id') IS NOT NULL ELSE 0 END''');
    try {
      final cursor = statement.selectCursor();
      while (cursor.moveNext()) {
        final row = _decode(cursor.current['payload_json']);
        try {
          final wal = decodeWalIndexRow(row);
          if (!WalFileReservations.reserved(blocked, wal.filePath) && wal.device.toUpperCase() == target) return true;
        } catch (_) {
          // As at launch, leave an unreadable row stored.
        }
      }
      return false;
    } finally {
      statement.dispose();
    }
  }

  List<Map<String, dynamic>> byConversation(String conversationId) =>
      _payloads(_db.select('SELECT payload_json FROM wals WHERE conversation_id=?', [conversationId]));

  /// Every file name any row references, across all owners: the orphan
  /// census and receipt purges must never treat an indexed file as unindexed.
  Set<String> referencedBasenames({Set<String> exceptOwners = const {}}) {
    final blocked = exceptOwners.isEmpty ? const <String>{} : reservedFiles;
    final rows = _db.select('SELECT owner_uid, file_path FROM wals WHERE file_path IS NOT NULL');
    return {
      for (final row in rows)
        if (!exceptOwners.contains(row['owner_uid']) || WalFileReservations.reserved(blocked, row['file_path']))
          (row['file_path'] as String).split('/').last.toLowerCase(),
    };
  }

  Map<String, int> statusCounts() => {
        for (final row in _db.select('SELECT status, COUNT(*) n FROM wals GROUP BY status'))
          row['status'] as String: row['n'] as int,
      };

  // Pendant ring custody checkpoints, one row per device, replacing the
  // per-device JSON files rewritten through a temp file on every save.
  void putCustodyCheckpoint(String deviceId, int version, Map<String, dynamic> payload, {int? nowMs}) => _db.execute(
      'INSERT OR REPLACE INTO pendant_custody_checkpoints(device_id, version, payload_json, updated_at) VALUES(?,?,?,?)',
      [deviceId, version, jsonEncode(payload), nowMs ?? DateTime.now().millisecondsSinceEpoch]);

  /// Imports a checkpoint read from the JSON file unless a newer row exists.
  void importCustodyCheckpoint(String deviceId, int version, Map<String, dynamic> payload, {int? nowMs}) => _db.execute(
      'INSERT OR IGNORE INTO pendant_custody_checkpoints(device_id, version, payload_json, updated_at) '
      'VALUES(?,?,?,?)',
      [deviceId, version, jsonEncode(payload), nowMs ?? DateTime.now().millisecondsSinceEpoch]);

  Map<String, dynamic>? custodyCheckpoint(String deviceId) {
    final rows = _db.select('SELECT payload_json FROM pendant_custody_checkpoints WHERE device_id=?', [deviceId]);
    return rows.isEmpty ? null : jsonDecode(rows.single['payload_json'] as String) as Map<String, dynamic>;
  }

  Map<String, Map<String, dynamic>> allCustodyCheckpoints() => {
        for (final row in _db.select('SELECT device_id, payload_json FROM pendant_custody_checkpoints'))
          row['device_id'] as String: jsonDecode(row['payload_json'] as String) as Map<String, dynamic>,
      };

  void deleteCustodyCheckpoint(String deviceId) =>
      _db.execute('DELETE FROM pendant_custody_checkpoints WHERE device_id=?', [deviceId]);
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
