// SQLite home for the WAL index (SCA-6336, SCA-7213). Standalone store only:
// nothing reads or writes it yet; wiring it under WalFileManager is the next
// phase. Rows are keyed by the durable identity the multi-writer rebaser uses
// (`wal_index_rebase.dart`), because `Wal.id` is `device_timerStart` and can collide.
import 'dart:convert';

import 'package:sqlite3/sqlite3.dart';

import 'package:omi/services/wals/wal.dart';

/// Another writer (a headless engine in the same process, or a second
/// foreground engine) changed a row since this writer read it. Nothing from
/// the transaction is applied; the caller reloads and rebases.
class WalSqliteConflict implements Exception {
  WalSqliteConflict(this.rowKey);
  final String rowKey;
  @override
  String toString() => 'WalSqliteConflict($rowKey)';
}

/// One row change. [original] is the payload this writer last committed or
/// loaded for the row (null for a row this writer believes is new).
typedef WalSqliteChange = ({Map<String, dynamic> row, Map<String, dynamic>? original});

class WalSqliteStore {
  WalSqliteStore._(this._db);

  static const schemaVersion = 1;

  /// Terminal statuses whose rows can leave the UI isolate's working set.
  static const terminalStatuses = {'synced', 'outsideRecoveryWindow', 'unsupportedAudio'};

  final Database _db;

  /// `synchronous=FULL`: an index commit licenses pendant ring ADVANCE and
  /// receipt retirement, so a commit must survive power loss, not only an app
  /// crash (WAL mode with NORMAL can roll back the last commits on power loss).
  static WalSqliteStore open(String path) {
    final db = sqlite3.open(path);
    try {
      db.execute('PRAGMA journal_mode=WAL');
      db.execute('PRAGMA synchronous=FULL');
      db.execute('PRAGMA busy_timeout=5000');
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
        payload_json TEXT NOT NULL) WITHOUT ROWID''');
      db.execute('CREATE INDEX IF NOT EXISTS wals_working_set ON wals(owner_uid, resident, timer_start DESC)');
      db.execute('CREATE INDEX IF NOT EXISTS wals_file_path ON wals(file_path)');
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

  void dispose() => _db.dispose();

  /// Durable identity of an index row: owner + file for file-backed rows,
  /// otherwise the device-storage coordinates. Matches `WalIndexRebaser`.
  static String rowKey(Map<String, dynamic> row) {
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

  /// Applies one index delta atomically. A change whose [original] no longer
  /// matches the stored payload (another writer got there first) aborts the
  /// whole delta with [WalSqliteConflict]. Removals carry their original too.
  void applyDelta({
    Iterable<WalSqliteChange> changed = const [],
    Iterable<Map<String, dynamic>> removedOriginals = const [],
    int? nowMs,
  }) {
    final now = nowMs ?? DateTime.now().millisecondsSinceEpoch;
    transaction(() {
      final select = _db.prepare('SELECT payload_json FROM wals WHERE row_key=?');
      final upsert = _db.prepare('''INSERT OR REPLACE INTO wals(row_key, wal_id, status, storage, owner_uid,
          file_path, timer_start, seconds, synced_at, hold_for_user, audio_evidence, sync_job_id, conversation_id,
          capture_root, storage_total_bytes, resident, updated_at, payload_json)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''');
      final delete = _db.prepare('DELETE FROM wals WHERE row_key=?');
      try {
        String? stored(String key) {
          final rows = select.select([key]);
          return rows.isEmpty ? null : rows.single['payload_json'] as String;
        }

        for (final original in removedOriginals) {
          final key = rowKey(original);
          final current = stored(key);
          if (current == null) continue;
          if (current != jsonEncode(original)) throw WalSqliteConflict(key);
          delete.execute([key]);
        }
        for (final change in changed) {
          final row = change.row;
          final key = rowKey(row);
          final payload = jsonEncode(row);
          final current = stored(key);
          final original = change.original;
          if (current != null && current != payload) {
            // Overwriting a row this writer never saw, or one another writer changed since.
            if (original == null || current != jsonEncode(original)) throw WalSqliteConflict(key);
          }
          // A row whose identity moved (new file path) leaves its old key behind.
          if (original != null) {
            final oldKey = rowKey(original);
            if (oldKey != key) {
              final previous = stored(oldKey);
              if (previous != null && previous != jsonEncode(original)) throw WalSqliteConflict(oldKey);
              delete.execute([oldKey]);
            }
          }
          upsert.execute(_columns(key, row, payload, now));
        }
      } finally {
        select.dispose();
        upsert.dispose();
        delete.dispose();
      }
    });
  }

  /// Replaces every row (one-shot migration and full-snapshot writers).
  void replaceAll(Iterable<Map<String, dynamic>> rows, {int? nowMs}) {
    final now = nowMs ?? DateTime.now().millisecondsSinceEpoch;
    transaction(() {
      _db.execute('DELETE FROM wals');
      _insertAll(rows, now);
    });
  }

  void _insertAll(Iterable<Map<String, dynamic>> rows, int now) {
    final insert = _db.prepare('''INSERT OR REPLACE INTO wals(row_key, wal_id, status, storage, owner_uid,
        file_path, timer_start, seconds, synced_at, hold_for_user, audio_evidence, sync_job_id, conversation_id,
        capture_root, storage_total_bytes, resident, updated_at, payload_json)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''');
    try {
      for (final row in rows) {
        insert.execute(_columns(rowKey(row), row, jsonEncode(row), now));
      }
    } finally {
      insert.dispose();
    }
  }

  static List<Object?> _columns(String key, Map<String, dynamic> row, String payload, int now) => [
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
        payload,
      ];

  /// One-shot import from the JSON index. Idempotent: a store already marked
  /// migrated is left alone. The row count is verified inside the transaction
  /// before the marker is written, so a crash leaves the store unmarked and
  /// the next boot imports again from the untouched JSON files.
  bool migrateFromJson(List<Map<String, dynamic>> rows, {int? nowMs, void Function()? beforeCommitForTesting}) {
    if (meta('migrated_from_json') == '1') return false;
    final now = nowMs ?? DateTime.now().millisecondsSinceEpoch;
    final expected = {for (final row in rows) rowKey(row)}.length;
    transaction(() {
      _db.execute('DELETE FROM wals');
      _insertAll(rows, now);
      final count = _db.select('SELECT COUNT(*) n FROM wals').single['n'] as int;
      if (count != expected) throw StateError('WAL index migration count mismatch: $count != $expected');
      _setMeta('migrated_from_json', '1');
      _setMeta('migrated_rows', '$count');
      _setMeta('migrated_at_ms', '$now');
      beforeCommitForTesting?.call();
    });
    return true;
  }

  String? meta(String key) {
    final rows = _db.select('SELECT value FROM meta WHERE key=?', [key]);
    return rows.isEmpty ? null : rows.single['value'] as String;
  }

  void setMeta(String key, String value) => _setMeta(key, value);
  void _setMeta(String key, String value) =>
      _db.execute('INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)', [key, value]);

  /// Committed by any connection since this one last looked. Readers use it
  /// to drop caches when another engine writes.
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

  List<Map<String, dynamic>> allRows() => _payloads(_db.select('SELECT payload_json FROM wals'));

  List<Map<String, dynamic>> byWalId(String walId) =>
      _payloads(_db.select('SELECT payload_json FROM wals WHERE wal_id=?', [walId]));

  List<Map<String, dynamic>> byFilePath(String filePath) =>
      _payloads(_db.select('SELECT payload_json FROM wals WHERE file_path=?', [filePath]));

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
  void putCustodyCheckpoint(String deviceId, int version, Map<String, dynamic> payload, {int? nowMs}) => _db.execute(
      'INSERT OR REPLACE INTO pendant_custody_checkpoints(device_id, version, payload_json, updated_at) VALUES(?,?,?,?)',
      [deviceId, version, jsonEncode(payload), nowMs ?? DateTime.now().millisecondsSinceEpoch]);

  Map<String, dynamic>? custodyCheckpoint(String deviceId) {
    final rows = _db.select('SELECT payload_json FROM pendant_custody_checkpoints WHERE device_id=?', [deviceId]);
    return rows.isEmpty ? null : jsonDecode(rows.single['payload_json'] as String) as Map<String, dynamic>;
  }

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
