// Runs the encrypted replay queue's transactions off the UI isolate.
// The database is separate from the audio index so retiring a WAL or switching
// index formats cannot discard a prepared commit. All messages are plain data.
part of 'wal_sqlite_store.dart';

typedef HeldReceipt = ({String key, int captureMs, String reason});
typedef HeldRow = ({String key, String reason, Uint8List? payload, String? token});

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
      manual INTEGER NOT NULL DEFAULT 0, batch TEXT, payload BLOB) WITHOUT ROWID''');
    db.execute("CREATE INDEX IF NOT EXISTS work_settled ON work(due) WHERE reason='settled'");
    db.execute('CREATE INDEX IF NOT EXISTS work_batch ON work(batch)');
    db.execute('CREATE TABLE IF NOT EXISTS backoff(id INTEGER PRIMARY KEY, until_ms INTEGER NOT NULL)');
  }

  static bool _limited(Database db, int now) => db.select('SELECT 1 FROM backoff WHERE until_ms>?', [now]).isNotEmpty;

  static int _retry(int now) => now + const Duration(hours: 1).inMilliseconds + 1 + Random.secure().nextInt(300000);

  static HeldRow _row(Row r) => (
        key: r['id'] as String,
        reason: r['reason'] as String,
        payload: r['payload'] as Uint8List?,
        token: r['token'] as String?
      );

  static bool _ready(Row row, int now, bool rollback) {
    if (row['batch'] != null || row['reason'] == 'settled') return false;
    if (row['reason'] == 'prepared') return true;
    if (row['token'] != null && row['due'] > now) return false;
    return rollback || row['manual'] == 1 || (row['attempts'] < 2 && row['due'] <= now);
  }

  Object? run(Object op) {
    switch (op) {
      case 'open':
        _initialize(db);
        return null;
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
        final query = db.prepare('SELECT reason,batch,token,due,manual,attempts FROM work WHERE id=?');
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

      case ('claim', String key, int capture, int now, bool rollback, bool commit):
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
        final reason = commit ? 'commit_interrupted' : 'interrupted';
        db.execute('''INSERT INTO work(id,capture,reason,attempts,due,token) VALUES(?,?,?,1,?,?)
      ON CONFLICT(id) DO UPDATE SET attempts=attempts+1,reason=excluded.reason,
      token=excluded.token,due=excluded.due,manual=0''', [key, capture, reason, _retry(now), token]);
        return (
          key: key,
          reason: reason,
          token: token,
          payload: rows.isEmpty ? null : rows.single['payload'] as Uint8List?
        );

      case ('finish', String key, String token, String reason, int now, Uint8List? prepared):
        db.execute('''UPDATE work SET reason=?,token=NULL,due=?,payload=coalesce(?,payload)
      WHERE id=? AND token=?''', [reason, _retry(now), prepared, key, token]);
        return db.updatedRows == 1;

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
      VALUES(?,?,'commit_interrupted',1,?,?,?)""", [key, capture, _retry(now), token, payload]);
        for (final member in keys) {
          db.execute("UPDATE work SET batch=?,payload=NULL,reason='frozen' WHERE id=?", [key, member]);
        }
        return (key: key, reason: 'commit_interrupted', token: token, payload: payload);

      case ('batches', int now):
        return <HeldRow>[
          for (final row in db.select("""SELECT * FROM work WHERE id GLOB 'b-*' AND
          ((manual=1 AND (token IS NULL OR due<=?)) OR (attempts<2 AND due<=?)) ORDER BY capture DESC""", [now, now]))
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
      case ('retry', String key, int now):
        if (_limited(db, now)) return false;
        db.execute('''UPDATE work SET manual=1 WHERE id=? AND batch IS NULL AND reason!='prepared'
      AND attempts>=2 AND manual=0
      AND (token IS NULL OR due<=?)''', [key, now]);
        return db.updatedRows == 1;

      default:
        throw StateError('Invalid replay operation');
    }
  }
}
