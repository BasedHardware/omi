// The SQLite transaction is the BLE admission boundary. A socket is never fed
// bytes from the callback. Both transports read the same committed rows.
import 'dart:typed_data';

import 'package:sqlite3/sqlite3.dart';

import 'leaf.dart';

class PendantJournalStore {
  final Database _db;

  PendantJournalStore.open(String path, {int maxPages = 65536}) : _db = sqlite3.open(path) {
    try {
      _db.execute('PRAGMA page_size=4096');
      _db.execute('PRAGMA journal_mode=DELETE');
      _db.execute('PRAGMA synchronous=EXTRA');
      _db.execute('PRAGMA secure_delete=ON');
      _db.execute('PRAGMA foreign_keys=ON');
      _db.execute('PRAGMA max_page_count=$maxPages');
      _db.execute('''CREATE TABLE IF NOT EXISTS sources(
        id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, device TEXT NOT NULL, epoch TEXT NOT NULL,
        generation INTEGER NOT NULL, next INTEGER NOT NULL DEFAULT 0, counter INTEGER, fragment INTEGER, floor INTEGER NOT NULL,
        closed INTEGER NOT NULL DEFAULT 0, end_state INTEGER NOT NULL DEFAULT 0, UNIQUE(owner,device,epoch))''');
      _db.execute('''CREATE TABLE IF NOT EXISTS frames(
        source INTEGER REFERENCES sources(id) ON DELETE CASCADE, seq INTEGER NOT NULL,
        packet BLOB NOT NULL, first_counter INTEGER NOT NULL, stored INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(source,seq)) WITHOUT ROWID''');
      _db.execute('CREATE INDEX IF NOT EXISTS outstanding ON frames(source,stored,seq)');
      _db.execute('CREATE TABLE IF NOT EXISTS erased(owner TEXT PRIMARY KEY, generation INTEGER NOT NULL)');
      // A new process cannot witness continuity with a dead BLE producer.
      _db.execute('UPDATE sources SET closed=1 WHERE closed=0');
    } catch (_) {
      _db.dispose();
      rethrow;
    }
  }

  T _transaction<T>(T Function() apply) {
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

  // Leave four pages for table/index splits. At capacity the old route can
  // take a new source before its first packet. STORED never permits eviction.
  bool get hasWriterCapacity {
    int pages(String pragma) => _db.select('PRAGMA $pragma').single[pragma] as int;
    return pages('max_page_count') - pages('page_count') + pages('freelist_count') >= 4;
  }

  int start(JournalKey key, {int fragmentFloor = 17}) => _transaction(() {
        if (!hasWriterCapacity) throw StateError('Journal capacity reached');
        final tombstone = _db.select('SELECT generation FROM erased WHERE owner=?', [key.owner]);
        if (tombstone.isNotEmpty && tombstone.single['generation'] >= key.generation) {
          throw StateError('Erased generation');
        }
        // Reuse of a closed/crashed epoch is intentionally refused.
        _db.execute('INSERT INTO sources(owner,device,epoch,generation,floor) VALUES(?,?,?,?,?)',
            [key.owner, key.device, key.epoch, key.generation, fragmentFloor]);
        return _db.lastInsertRowId;
      });

  bool append(int source, int counter, int fragment, List<int> payload) => _transaction(() {
        final rows = _db.select('SELECT next,counter,fragment,floor FROM sources WHERE id=? AND closed=0', [source]);
        if (rows.isEmpty) return false;
        final last = rows.single['counter'] as int?;
        final previous = rows.single['fragment'] as int?;
        var seq = rows.single['next'] as int;
        // Fragment zero starts a frame. Firmware supplies no final-fragment bit.
        // Only the next consecutive frame start proves the previous boundary.
        if (payload.isEmpty ||
            payload.length > 1275 ||
            (last != null && counter != ((last + 1) & 65535)) ||
            (fragment != 0 && (previous == null || fragment != previous + 1))) {
          closeSource(source);
          return false;
        }
        if (fragment == 0) {
          if (!isPendantPacket(payload)) {
            closeSource(source);
            return false;
          }
          if (previous != null) seq++;
          _db.execute('INSERT INTO frames(source,seq,packet,first_counter) VALUES(?,?,?,?)',
              [source, seq, Uint8List.fromList(payload), counter]);
        } else {
          final length = _db
              .select('SELECT length(packet) n FROM frames WHERE source=? AND seq=?', [source, seq]).single['n'] as int;
          if (length + payload.length > 1275) {
            closeSource(source);
            return false;
          }
          _db.execute('UPDATE frames SET packet=CAST(packet || ? AS BLOB) WHERE source=? AND seq=?',
              [Uint8List.fromList(payload), source, seq]);
        }
        // An ATT fragment shorter than the minimum possible payload is final.
        final complete = payload.length < (rows.single['floor'] as int);
        _db.execute('UPDATE sources SET next=?,counter=?,fragment=? WHERE id=?',
            [complete ? seq + 1 : seq, counter, complete ? null : fragment, source]);
        return true;
      });

  // The pendant's End marker witnesses the frame boundary itself: firmware sets
  // it to next_packet - 1 only after push_to_gatt has sent every notification of
  // the frame (end_checkpoint_marker), so [counter] is a frame's last
  // notification at any negotiated MTU, even when the fragment floor cannot
  // tell (a single 94-498 byte notification at MTU > 100).
  bool endAt(int source, int counter) => _transaction(() {
        _db.execute(
            'UPDATE sources SET next=CASE WHEN fragment IS NULL THEN next ELSE next+1 END,fragment=NULL,'
            'closed=1,end_state=1 WHERE id=? AND closed=0 AND counter=?',
            [source, counter]);
        return _db.updatedRows == 1;
      });

  Map<String, dynamic>? nextEnd(String owner, int generation) {
    final rows = _db.select(
        'SELECT device,epoch,next FROM sources WHERE owner=? AND generation=? AND end_state=1 ORDER BY id LIMIT 1',
        [owner, generation]);
    if (rows.isEmpty) return null;
    final row = rows.single;
    return {
      'version': 1,
      'operation': 'end',
      'device': row['device'],
      'epoch': row['epoch'],
      'generation': generation,
      'end': row['next']
    };
  }

  void endStored(String owner, Map request, dynamic reply) {
    if (reply is! Map ||
        ['version', 'device', 'epoch', 'generation', 'end'].any((field) => reply[field] != request[field])) {
      throw const FormatException('Unbound End');
    }
    _db.execute(
        'UPDATE sources SET end_state=2 WHERE owner=? AND device=? AND epoch=? AND generation=? AND next=? AND end_state=1',
        [owner, request['device'], request['epoch'], request['generation'], request['end']]);
  }

  void closeSource(int source) => _db.execute('UPDATE sources SET closed=1 WHERE id=?', [source]);

  /// Restrict a fetch to one page, one owner and one generation. Only a closed
  /// writer may publish its short terminal leaf. Replays recover identical cuts.
  List<JournalLeaf> nextPage(String owner, int generation, {required bool live}) {
    final rows = _db.select('''SELECT s.*, (SELECT min(seq) FROM frames
        WHERE source=s.id AND stored=0 AND seq<s.next) AS first FROM sources s
        WHERE owner=? AND generation=? AND first IS NOT NULL
        AND (closed=1 OR next-first >= CASE WHEN ? AND first=0 THEN 50 ELSE 3000-(first%3000) END)
        ORDER BY id LIMIT 1''', [owner, generation, live ? 1 : 0]);
    if (rows.isEmpty) return [];
    final s = rows.single;
    final first = s['first'] as int;
    final pageEnd = first - first % 3000 + 3000;
    final frames = _db.select(
        'SELECT seq,packet FROM frames WHERE source=? AND stored=0 AND seq>=? AND seq<? ORDER BY seq',
        [s['id'], first, pageEnd < s['next'] ? pageEnd : s['next']]);
    final key = (owner: owner, device: s['device'] as String, epoch: s['epoch'] as String, generation: generation);
    final leaves = <JournalLeaf>[];
    var size = 0;
    for (var i = 0; i < frames.length;) {
      final start = frames[i]['seq'] as int;
      if (start % 50 != 0) throw StateError('Incomplete local leaf');
      final packets = <Uint8List>[];
      while (i < frames.length && frames[i]['seq'] == start + packets.length && packets.length < 50) {
        packets.add(frames[i++]['packet'] as Uint8List);
      }
      if (packets.length < 50 && !(s['closed'] == 1 && start + packets.length == s['next'])) break;
      final leaf = JournalLeaf.seal(key, start, packets);
      // Leave room for the pack header and index in the server's 1 MiB limit.
      if (size + leaf.body.length > 1000000) break;
      leaves.add(leaf);
      size += leaf.body.length;
    }
    return leaves;
  }

  void markStored(List<JournalLeaf> leaves) => _transaction(() {
        for (final leaf in leaves) {
          final k = leaf.key;
          _db.execute('''UPDATE frames SET stored=1 WHERE source=(SELECT id FROM sources WHERE
        owner=? AND device=? AND epoch=? AND generation=?) AND seq>=? AND seq<?''',
              [k.owner, k.device, k.epoch, k.generation, leaf.start, leaf.start + leaf.count]);
        }
      });

  // An unproven trailing fragment is kept for inspection. It cannot be sent.
  // A durable End can still need replay after every corresponding frame is STORED.
  bool hasReplayWork(String owner) => _db.select('''SELECT EXISTS(SELECT 1 FROM sources s
    WHERE owner=? AND (end_state=1 OR EXISTS(SELECT 1 FROM frames f
    WHERE f.source=s.id AND f.stored=0 AND f.seq<s.next))) AS pending''', [owner]).single['pending'] == 1;

  // Receipts cover whole leaves. A leaf's first ordinal therefore counts it
  // exactly once, including a short or unproven retained tail.
  int pendingRanges(String owner) => _db.select('''SELECT count(*) AS n FROM sources
    JOIN frames ON sources.id=frames.source WHERE owner=? AND stored=0 AND seq%50=0''', [owner]).single['n'] as int;

  int pendingFrames(String owner) => _db.select('''SELECT count(*) AS n FROM sources
    JOIN frames ON sources.id=frames.source WHERE owner=? AND stored=0''', [owner]).single['n'] as int;

  /// The account boundary and generation tombstone commit with the deletion.
  /// A generation can be admitted again only via a fresh server enrollment, or once the account is restored.
  void erase(String owner, {required bool pendingOnly}) => _transaction(() {
        if (!pendingOnly) {
          _db.execute('''INSERT INTO erased(owner,generation) SELECT owner,max(generation) FROM sources WHERE owner=?
        GROUP BY owner ON CONFLICT(owner) DO UPDATE SET generation=max(generation,excluded.generation)''', [owner]);
        }
        _db.execute('UPDATE sources SET closed=1 WHERE owner=?', [owner]);
        if (pendingOnly) {
          _db.execute(
              'DELETE FROM frames WHERE stored=0 AND source IN (SELECT id FROM sources WHERE owner=?)', [owner]);
        } else {
          _db.execute('DELETE FROM sources WHERE owner=?', [owner]);
        }
      });

  /// Ends the generation tombstone of an account the server says is active again.
  void accountRestored(String owner) => _db.execute('DELETE FROM erased WHERE owner=?', [owner]);

  void dispose() => _db.dispose();
}
