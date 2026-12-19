// Runs the encrypted replay queue's transactions off the UI isolate.
// The database is separate from the audio index so retiring a WAL or switching
// index formats cannot discard a prepared commit. All messages are plain data.
part of 'wal_sqlite_store.dart';

typedef HeldReceipt = ({String key, int captureMs, String reason});
typedef HeldRow = ({int attempts, String key, String reason, Uint8List? payload, String? token});

String heldKey(String id) => 'u-${sha256.convert(utf8.encode(id))}';

Object? heldReplayWorker(Object? message) {
  if (message == PersistentIsolate.stop) return null;
  final (path, op) = message as (String, Object);
  final db = sqlite3.open(path, mode: op == 'open' ? OpenMode.readWriteCreate : OpenMode.readWrite);
  try {
    db.execute('PRAGMA busy_timeout=5000');
    db.execute('PRAGMA synchronous=FULL');
    db.execute('BEGIN IMMEDIATE');
    final result = _ReplayTransaction(db).run(op);
    db.execute('COMMIT');
    return result;
  } finally {
    db.dispose(); // Also rolls back an exception before COMMIT.
  }
}

class _ReplayTransaction {
  _ReplayTransaction(this.db);
  final Database db;
  static void _initialize(Database db) {
    db.execute('''CREATE TABLE IF NOT EXISTS work(
      id TEXT PRIMARY KEY, capture INTEGER NOT NULL, reason TEXT NOT NULL,
      attempts INTEGER NOT NULL, due INTEGER NOT NULL, token TEXT,
      batch TEXT, payload BLOB) WITHOUT ROWID''');
    // Version 0 scheduled every attempt one hour ahead, then stopped at two.
    // Preserve the original jitter and elapsed time, even across repeated opens.
    if (db.userVersion == 0) {
      db.execute("""UPDATE work SET due=due+CASE WHEN attempts=2 THEN ? ELSE ? END
        WHERE attempts>=2 AND batch IS NULL AND reason NOT IN ('prepared','settled')""",
          [const Duration(hours: 23).inMilliseconds, const Duration(hours: 71).inMilliseconds]);
      db.userVersion = 1;
    }
    db.execute('CREATE TABLE IF NOT EXISTS failures(reason TEXT PRIMARY KEY, n INTEGER NOT NULL)');
    db.execute('CREATE INDEX IF NOT EXISTS work_claims ON work(due) WHERE token IS NOT NULL');
    db.execute("CREATE INDEX IF NOT EXISTS work_settled ON work(due) WHERE reason='settled'");
    db.execute('CREATE INDEX IF NOT EXISTS work_batch ON work(batch)');
    db.execute('CREATE TABLE IF NOT EXISTS backoff(id INTEGER PRIMARY KEY, until_ms INTEGER NOT NULL)');
  }

  static bool _limited(Database db, int now) => db.select('SELECT 1 FROM backoff WHERE until_ms>?', [now]).isNotEmpty;

  static int _retry(int now, int attempts) {
    if (attempts >= 3) return now + const Duration(hours: 72).inMilliseconds;
    return now + Duration(hours: attempts == 1 ? 1 : 24).inMilliseconds + 1 + Random.secure().nextInt(300000);
  }

  static HeldRow _row(Row r) => (
        attempts: r['attempts'] as int,
        key: r['id'] as String,
        reason: r['reason'] as String,
        payload: r['payload'] as Uint8List?,
        token: r['token'] as String?
      );

  static bool _ready(Row row, int now, bool rollback) {
    if (row['batch'] != null || row['reason'] == 'settled') return false;
    if (row['reason'] == 'prepared') return true;
    if (row['token'] != null && row['due'] > now) return false;
    return rollback || row['due'] <= now;
  }

  Object? run(Object op) {
    switch (op) {
      case 'open':
        _initialize(db);
        return null;
      case ('takeFailures', int now):
        // Consume expired claims once, even if the manifest no longer lists them.
        // Never send a token, owner, recording identifier or error string.
        db.execute('UPDATE work SET token=NULL WHERE token IS NOT NULL AND due<=?', [now]);
        final interrupted = db.updatedRows;
        final counts = <String, int>{
          if (interrupted > 0) 'interrupted': interrupted,
          for (final row in db.select('SELECT reason,n FROM failures')) row['reason'] as String: row['n'] as int,
        };
        if (counts.isNotEmpty) db.execute('DELETE FROM failures');
        return counts;
      case ('limited', int now):
        return _limited(db, now);
      case ('throttle', int until):
        db.execute(
            'INSERT INTO backoff VALUES(1,?) ON CONFLICT(id) DO UPDATE SET until_ms=max(until_ms,excluded.until_ms)',
            [until]);

        return null;
      case ('eligible', List<String> ids, int now, bool rollback):
        final result = <String, bool>{};
        db.execute("DELETE FROM work WHERE reason='settled' AND due<=?", [now]);
        final query = db.prepare('SELECT reason,batch,token,due FROM work WHERE id=?');
        try {
          for (final id in ids) {
            final rows = query.select([heldKey(id)]);
            if (rows.isEmpty || _ready(rows.single, now, rollback)) {
              result[id] = rows.isNotEmpty && rows.single['reason'] == 'prepared';
            }
          }
        } finally {
          query.dispose();
        }
        return result;

      case ('claim', String key, int capture, int now, bool rollback, bool commit, bool probe):
        if (_limited(db, now)) return null;
        final rows = db.select('SELECT * FROM work WHERE id=?', [key]);
        if (rows.isNotEmpty) {
          final row = rows.single;
          if (!_ready(row, now, rollback)) return null;
          if (row['reason'] == 'prepared') return _row(row);
        } else if (commit) {
          return null;
        }
        final token = const Uuid().v4();
        final attempts = rows.isEmpty ? 1 : (rows.single['attempts'] as int) + 1;
        final reason = probe ? 'commit_probe' : (commit ? 'commit_interrupted' : 'interrupted');
        db.execute('''INSERT INTO work(id,capture,reason,attempts,due,token) VALUES(?,?,?,1,?,?)
      ON CONFLICT(id) DO UPDATE SET attempts=attempts+1,reason=excluded.reason,
      token=excluded.token,due=excluded.due''', [key, capture, reason, _retry(now, attempts), token]);
        return (
          attempts: attempts,
          key: key,
          reason: reason,
          token: token,
          payload: rows.isEmpty ? null : rows.single['payload'] as Uint8List?
        );

      case ('finish', String key, String token, int attempts, String reason, int now, Uint8List? prepared, bool report):
        db.execute('''UPDATE work SET reason=?,token=NULL,due=?,payload=coalesce(?,payload)
      WHERE id=? AND token=?''', [reason, _retry(now, attempts), prepared, key, token]);
        if (db.updatedRows != 1) return false;
        if (report && const {'empty', 'invalid', 'quarantined'}.contains(reason)) {
          db.execute('INSERT INTO failures VALUES(?,1) ON CONFLICT(reason) DO UPDATE SET n=n+1', [reason]);
        }
        return true;

      case ('freeze', String key, List<String> keys, int capture, Uint8List payload, int now):
        // A competing freezer loses before any member is changed.
        if (_limited(db, now)) return null;
        for (final member in keys) {
          if (db.select("SELECT 1 FROM work WHERE id=? AND reason='prepared' AND batch IS NULL", [member]).isEmpty) {
            return null;
          }
        }
        final token = const Uuid().v4();
        db.execute("""INSERT INTO work(id,capture,reason,attempts,due,token,payload)
      VALUES(?,?,'commit_interrupted',1,?,?,?)""", [key, capture, _retry(now, 1), token, payload]);
        for (final member in keys) {
          db.execute("UPDATE work SET batch=?,payload=NULL,reason='frozen' WHERE id=?", [key, member]);
        }
        return (attempts: 1, key: key, reason: 'commit_interrupted', token: token, payload: payload);

      case ('batches', int now):
        return <HeldRow>[
          for (final row in db.select("""SELECT * FROM work WHERE id GLOB 'b-*' AND
          due<=? ORDER BY capture DESC""", [now]))
            if (_ready(row, now, false)) _row(row)
        ];
      case ('ack', String key, String token, int now):
        db.execute('DELETE FROM work WHERE id=? AND token=?', [key, token]);
        if (db.updatedRows != 1) return false;
        // An overlapping engine can still hold an older manifest. Keep only
        // a short-lived digest after deleting the encrypted batch.
        db.execute("UPDATE work SET reason='settled',attempts=0,capture=0,batch=NULL,due=? WHERE batch=?",
            [now + const Duration(hours: 1).inMilliseconds, key]);
        return true;

      case ('receipts', int now):
        return <HeldReceipt>[
          for (final row in db.select("""SELECT id,capture,reason FROM work WHERE batch IS NULL
      AND reason!='prepared' AND attempts>=2 AND (token IS NULL OR due<=?) ORDER BY capture DESC""", [now]))
            (key: row['id'] as String, captureMs: row['capture'] as int, reason: row['reason'] as String)
        ];
      default:
        throw StateError('Invalid replay operation');
    }
  }
}
