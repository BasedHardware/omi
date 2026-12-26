// One committed row per pendant frame. The commit comes before the frame reaches the live socket.
// A row leaves only by a matching server receipt, a durable offline recording or the owner's deletion.
import 'dart:convert';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart' show visibleForTesting;
import 'package:sqlite3/sqlite3.dart';

import 'package:omi/backend/schema/audio_custody_event.dart';

/// One recording on one capture clock of one account. It never changes for a stored row. The clock runs on
/// through every recording of a session, so a position is unique without naming the recording.
typedef JournalSource = ({
  String owner,
  String captureRoot,
  int clockEpoch,
  String recording,
  String device,
  String? deviceModel,
});

/// Consecutive frames without a pause between them.
typedef JournalRun = ({JournalSource source, int sourceId, int first, int startMs, List<Uint8List> packets});

/// The frames [first] to [end], which the offline recording [file] holds now.
typedef JournalAdoption = ({int first, int end, String file});

/// Only the released, single-frame, mono 20 ms Opus profile is journaled.
bool isPendantPacket(List<int> packet) {
  if (packet.isEmpty || packet.length > 1275 || packet.first & 7 != 0) return false;
  final config = packet.first >> 3;
  if (config >= 16) return config % 4 == 3;
  if (config >= 12) return config.isOdd;
  return config % 4 == 1;
}

/// One persisted cut of a gap. Every attempt sends the same frames and neighbours.
class JournalGap {
  JournalGap._(this.id, this.source, this.first, this.packets, this._row);

  final int id;
  final JournalSource source;
  final int first;
  final List<Uint8List> packets;
  final Row _row;

  Map<String, dynamic> toJson() => {
        'conversation_id': _row['conversation_id'],
        'recording_session_id': _row['recording_session_id'],
        'capture_root': source.captureRoot,
        'clock_epoch': source.clockEpoch,
        'first_frame': first,
        'attempt': _row['attempt'],
        ...jsonDecode(_row['neighbours'] as String) as Map<String, dynamic>,
        'frames': [for (final packet in packets) base64Encode(packet)],
      };
}

class PendantJournalStore {
  /// What happens to a frame without a receipt. A receipt can still arrive in every state.
  static const _undecided = 0, _cut = 1, _refused = 2, _conflicting = 3;

  /// Whether a recording still runs, has ended, or has ended with nothing left to decide, send or hand over.
  static const _open = 0, _ended = 1, _settled = 2;

  static const pieceFrames = 3000; // 60 s, the server's limit per request.
  static const receiptWaitMs = 90000;
  static const maxAttempt = 2;
  static const _pauseMs = 2000;
  static const _reservePages = 64;
  static const _evictFrames = 3000;

  PendantJournalStore.open(String path, {this.maxPages = 65536}) : _db = sqlite3.open(path) {
    try {
      _db.execute('PRAGMA page_size=4096');
      // A commit survives the app. It survives the phone from the next checkpoint on, so [evidence] and every
      // deletion force one.
      _db.execute('PRAGMA journal_mode=WAL');
      _db.execute('PRAGMA synchronous=NORMAL');
      _db.execute('PRAGMA secure_delete=ON');
      _db.execute('PRAGMA foreign_keys=ON');
      _db.execute('PRAGMA max_page_count=$maxPages');
      if (_db.select('PRAGMA user_version').single['user_version'] != 2) _create();
      // The offline recording that holds frames after [release], so that it proves them to the pendant instead. The
      // pendant may ask long after, so a row names its position itself and only [erase] removes it.
      _db.execute('''CREATE TABLE IF NOT EXISTS adopted(
          owner TEXT NOT NULL, capture_root TEXT NOT NULL, clock_epoch INTEGER NOT NULL, first_frame INTEGER NOT NULL,
          end_frame INTEGER NOT NULL, file TEXT NOT NULL,
          PRIMARY KEY(owner,capture_root,clock_epoch,first_frame)) WITHOUT ROWID''');
      // A new process cannot continue a dead producer's clock.
      _db.execute('UPDATE sources SET closed=$_ended WHERE closed=$_open');
    } catch (_) {
      _db.dispose();
      rethrow;
    }
  }

  final Database _db;
  final int maxPages;

  /// Prepared once each and used again for every frame until [dispose].
  @visibleForTesting
  Iterable<PreparedStatement> get statements => _statements.values;
  final _statements = <String, PreparedStatement>{};
  int _appended = 0;

  /// The first version never admitted a recording, so its tables hold no audio.
  void _create() => _transaction(() {
        for (final table in ['frames', 'sources', 'erased']) {
          _db.execute('DROP TABLE IF EXISTS $table');
        }
        _db.execute('''CREATE TABLE sources(
          id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, capture_root TEXT NOT NULL,
          clock_epoch INTEGER NOT NULL, recording TEXT NOT NULL, device TEXT NOT NULL, device_model TEXT,
          closed INTEGER NOT NULL DEFAULT $_open, UNIQUE(owner,capture_root,clock_epoch,recording))''');
        _db.execute('CREATE INDEX unsettled ON sources(owner,id) WHERE closed<$_settled');
        _db.execute('''CREATE TABLE frames(
          source INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE, frame INTEGER NOT NULL,
          timestamp_ms INTEGER NOT NULL, packet BLOB NOT NULL, sha256 BLOB NOT NULL, live INTEGER NOT NULL,
          stored INTEGER NOT NULL DEFAULT 0, state INTEGER NOT NULL DEFAULT 0,
          PRIMARY KEY(source,frame)) WITHOUT ROWID''');
        _db.execute('CREATE INDEX unreceipted ON frames(source,state,frame) WHERE stored=0');
        _db.execute('CREATE INDEX receipted ON frames(source,frame) WHERE stored=1');
        // An edge of -1 was not verified against this phone's bytes.
        _db.execute('''CREATE TABLE receipts(
          source INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE, path TEXT NOT NULL,
          generation TEXT NOT NULL, conversation_id TEXT, recording_session_id TEXT,
          start_ts REAL NOT NULL, end_ts REAL NOT NULL, first_frame INTEGER NOT NULL, end_frame INTEGER NOT NULL,
          UNIQUE(source,path,generation,first_frame,end_frame))''');
        _db.execute('CREATE INDEX receipt_starts ON receipts(source,first_frame)');
        _db.execute('CREATE INDEX receipt_ends ON receipts(source,end_frame)');
        _db.execute('''CREATE TABLE gap_pieces(
          id INTEGER PRIMARY KEY AUTOINCREMENT, source INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
          first_frame INTEGER NOT NULL, end_frame INTEGER NOT NULL, conversation_id TEXT NOT NULL,
          recording_session_id TEXT NOT NULL, neighbours TEXT NOT NULL, attempt INTEGER NOT NULL DEFAULT 0,
          status TEXT NOT NULL DEFAULT 'pending', failures INTEGER NOT NULL DEFAULT 0,
          retry_at INTEGER NOT NULL DEFAULT 0)''');
        _db.execute("CREATE INDEX pending_pieces ON gap_pieces(source,id) WHERE status='pending'");
        _db.execute('CREATE TABLE erased(owner TEXT PRIMARY KEY)');
        _db.execute('PRAGMA user_version=2');
      });

  PreparedStatement _sql(String sql) => _statements[sql] ??= _db.prepare(sql, persistent: true);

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

  /// Moves every commit into the database file and waits for the disk. [mode] FULL is enough for a proof;
  /// TRUNCATE also empties the log, where deleted audio would otherwise stay readable.
  bool _checkpoint(String mode) => _sql('PRAGMA wal_checkpoint($mode)').select().single.columnAt(0) == 0;

  void _forget() {
    if (!_checkpoint('TRUNCATE')) throw StateError('Deleted audio is still in the log');
  }

  // ---- Recording ------------------------------------------------------------------------------------

  int get _freePages {
    int pages(String pragma) => _sql('PRAGMA $pragma').select().single[pragma] as int;
    return maxPages - pages('page_count') + pages('freelist_count');
  }

  /// Room for more frames, after removing the oldest receipted ones if needed. Frames without a receipt stay.
  bool makeRoom() {
    while (_freePages < _reservePages) {
      final evicted = _transaction(() {
        // A cut piece keeps all its frames until it is answered: a retry sends exactly the same ones.
        _sql('''DELETE FROM frames WHERE (source,frame) IN
          (SELECT source,frame FROM frames WHERE stored=1 AND state<>$_cut ORDER BY source,frame LIMIT $_evictFrames)''')
            .execute();
        final frames = _db.updatedRows;
        _sql('DELETE FROM sources WHERE closed<>$_open AND NOT EXISTS(SELECT 1 FROM frames WHERE source=sources.id)')
            .execute();
        return frames + _db.updatedRows;
      });
      if (evicted == 0) return false;
      _forget();
    }
    return true;
  }

  int start(JournalSource source) {
    if (!makeRoom()) throw StateError('Journal is full');
    if (_sql('SELECT 1 FROM erased WHERE owner=?').select([source.owner]).isNotEmpty) {
      throw StateError('Erased account');
    }
    // A pendant that comes back within one recording continues it.
    return _sql('''INSERT INTO sources(owner,capture_root,clock_epoch,recording,device,device_model) VALUES(?,?,?,?,?,?)
        ON CONFLICT(owner,capture_root,clock_epoch,recording) DO UPDATE SET closed=$_open RETURNING id''').select([
      source.owner,
      source.captureRoot,
      source.clockEpoch,
      source.recording,
      source.device,
      source.deviceModel,
    ]).single['id'] as int;
  }

  /// Commits one frame. [live] means it goes to a connected socket next, so a receipt may still come.
  bool append(int source, int frame, int timestampMs, List<int> packet, {required bool live}) {
    if (!isPendantPacket(packet) || (_appended % 50 == 0 && !makeRoom())) return false;
    _sql('INSERT INTO frames(source,frame,timestamp_ms,packet,sha256,live) VALUES(?,?,?,?,?,?)').execute([
      source,
      frame,
      timestampMs,
      packet is Uint8List ? packet : Uint8List.fromList(packet),
      sha256.convert(packet).bytes,
      live ? 1 : 0,
    ]);
    _appended++;
    return true;
  }

  /// Removes [frame] again: it was only the first part of a packet, and all parts belong in one copy.
  bool takeBack(int source, int frame) {
    _sql('DELETE FROM frames WHERE source=? AND frame=? AND stored=0').execute([source, frame]);
    return _db.updatedRows == 1;
  }

  void closeSource(int source) => _sql('UPDATE sources SET closed=$_ended WHERE id=?').execute([source]);

  /// The packets this journal holds of [count] frames from [first], by position, and the offline recordings that
  /// took the others over. The pendant deletes its own copy on this proof, so all of it is on the disk first.
  ({Map<int, List<int>> packets, List<JournalAdoption> adopted})? held(
      String owner, String captureRoot, int clockEpoch, int first, int count) {
    if (!_checkpoint('FULL')) return null;
    final range = [owner, captureRoot, clockEpoch, first, first + count];
    return (
      packets: {
        for (final row in _sql('''SELECT f.frame,f.packet FROM sources s JOIN frames f ON f.source=s.id
            WHERE s.owner=? AND s.capture_root=? AND s.clock_epoch=? AND f.frame>=? AND f.frame<?''').select(range))
          row['frame'] as int: row['packet'] as Uint8List
      },
      adopted: [
        for (final row in _sql('''SELECT first_frame,end_frame,file FROM adopted
            WHERE owner=? AND capture_root=? AND clock_epoch=? AND end_frame>? AND first_frame<?''').select(range))
          (first: row['first_frame'], end: row['end_frame'], file: row['file'])
      ],
    );
  }

  /// The proof of [count] frames from [first], or null when this journal does not hold them all.
  ({int bytes, String digest})? evidence(String owner, String captureRoot, int clockEpoch, int first, int count) {
    final packets = held(owner, captureRoot, clockEpoch, first, count)?.packets;
    return packets == null ? null : proof(packets, first, count);
  }

  /// The byte count and digest of [count] frames from [first], or null when [packets] does not have them all.
  static ({int bytes, String digest})? proof(Map<int, List<int>> packets, int first, int count) {
    final bytes = BytesBuilder(copy: false);
    for (var frame = first; frame < first + count; frame++) {
      final packet = packets[frame];
      if (packet == null) return null;
      bytes.add(packet);
    }
    return (bytes: bytes.length, digest: sha256.convert(bytes.takeBytes()).toString());
  }

  ResultSet _packets(int source, int first, int end) =>
      _sql('SELECT frame,timestamp_ms,packet FROM frames WHERE source=? AND frame>=? AND frame<? ORDER BY frame')
          .select([source, first, end]);

  // ---- Receipts -------------------------------------------------------------------------------------

  /// Marks exactly the frames whose position and bytes [event] names, and returns those newly confirmed.
  List<JournalRun> applyReceipt(String owner, AudioCustodyEvent event) {
    if (event.owner != owner) return const [];
    final wire = event.toJson();
    final receipt = wire['receipt'] as Map<String, dynamic>;
    final rate = receipt['sample_rate'] as int;
    final confirmed = <JournalRun>[];
    _transaction(() {
      for (final run in _receiptRuns(wire['frames'] as List)) {
        final position = run.first['source'] as Map;
        final root = position['capture_root'] as String, epoch = position['clock_epoch'] as int;
        final first = position['source_frame'] as int, end = first + run.length;
        final source = _sql('''SELECT id FROM sources s WHERE owner=? AND capture_root=? AND clock_epoch=?
            AND EXISTS(SELECT 1 FROM frames WHERE source=s.id AND frame>=? AND frame<?)''')
            .select([owner, root, epoch, first, end]).firstOrNull?['id'] as int?;
        if (source == null) continue;
        final held =
            _sql('SELECT frame,timestamp_ms,packet,sha256,stored FROM frames WHERE source=? AND frame>=? AND frame<? '
                    'ORDER BY frame')
                .select([source, first, end]);
        final matched = <Row>[
          for (final row in held)
            if (_hex(row['sha256'] as Uint8List) == run[(row['frame'] as int) - first]['sha256']) row
        ];
        if (matched.isEmpty) continue;
        final fresh = [
          for (final row in matched)
            if (row['stored'] == 0) row
        ];
        for (final part in _runs(_source(source), source, fresh)) {
          _sql('UPDATE frames SET stored=1 WHERE source=? AND frame>=? AND frame<? AND stored=0')
              .execute([source, part.first, part.first + part.packets.length]);
          confirmed.add(part);
        }
        final last = run.last;
        _sql('''INSERT OR IGNORE INTO receipts(source,path,generation,conversation_id,recording_session_id,
            start_ts,end_ts,first_frame,end_frame) VALUES(?,?,?,?,?,?,?,?,?)''').execute([
          source,
          receipt['path'],
          receipt['generation'],
          event.conversationId,
          event.recordingSessionId,
          (run.first['start'] as num).toDouble(),
          (last['start'] as num) + (last['samples'] as int) / rate,
          matched.first['frame'] == first ? first : -1,
          matched.last['frame'] == end - 1 ? end : -1,
        ]);
        _finishPieces(source);
      }
    });
    return confirmed;
  }

  static String _hex(Uint8List bytes) => bytes.map((byte) => byte.toRadixString(16).padLeft(2, '0')).join();

  /// The rows of one receipt, split wherever their source positions do not continue.
  static Iterable<List<Map>> _receiptRuns(List frames) sync* {
    var run = <Map>[];
    for (final row in frames.cast<Map>()) {
      final at = row['source'] as Map?;
      final before = run.isEmpty ? null : run.last['source'] as Map;
      if (before != null &&
          (at == null ||
              at['capture_root'] != before['capture_root'] ||
              at['clock_epoch'] != before['clock_epoch'] ||
              at['source_frame'] != before['source_frame'] + 1)) {
        yield run;
        run = [];
      }
      if (at != null) run.add(row);
    }
    if (run.isNotEmpty) yield run;
  }

  JournalSource _source(int id) {
    final row = _sql('SELECT * FROM sources WHERE id=?').select([id]).single;
    return (
      owner: row['owner'],
      captureRoot: row['capture_root'],
      clockEpoch: row['clock_epoch'],
      recording: row['recording'],
      device: row['device'],
      deviceModel: row['device_model'],
    );
  }

  static Iterable<JournalRun> _runs(JournalSource source, int id, List<Row> rows) sync* {
    for (var i = 0; i < rows.length;) {
      final start = i++;
      while (i < rows.length &&
          rows[i]['frame'] == rows[i - 1]['frame'] + 1 &&
          (rows[i]['timestamp_ms'] - rows[i - 1]['timestamp_ms']).abs() <= _pauseMs) {
        i++;
      }
      yield (
        source: source,
        sourceId: id,
        first: rows[start]['frame'],
        startMs: rows[start]['timestamp_ms'],
        packets: [for (final row in rows.getRange(start, i)) row['packet'] as Uint8List],
      );
    }
  }

  // ---- Gaps -----------------------------------------------------------------------------------------

  /// Decides every stretch whose receipts can no longer come: cut it once into gap pieces when a verified
  /// receipt touches both sides, else leave it to [nextOffline] once the recording has ended. Without [repairGaps]
  /// that is every stretch, cut or not.
  void decide(String owner, int nowMs, {bool repairGaps = true}) => _transaction(() {
        for (final (:id, :ended) in unsettled(owner)) {
          if (!repairGaps) {
            for (final piece in _sql("SELECT * FROM gap_pieces WHERE source=? AND status='pending'").select([id])) {
              _endPiece(piece['id'], id, piece['first_frame'], piece['end_frame'], 'off', _refused);
            }
          }
          _decideMissing(id, ended, nowMs - receiptWaitMs, repairGaps);
          if (!ended) continue;
          _sql('UPDATE frames SET state=$_refused WHERE source=? AND state=$_conflicting AND stored=0').execute([id]);
          _sql('''UPDATE sources SET closed=$_settled WHERE id=?
              AND NOT EXISTS(SELECT 1 FROM frames WHERE source=sources.id AND stored=0)''').execute([id]);
        }
      });

  /// The recordings a round has to look at. Settled ones never cost anything again.
  @visibleForTesting
  List<({int id, bool ended})> unsettled(String owner) => [
        for (final row
            in _sql('SELECT id,closed FROM sources WHERE owner=? AND closed<$_settled ORDER BY id').select([owner]))
          (id: row['id'], ended: row['closed'] == _ended)
      ];

  int? _firstUndecided(int source, int from) =>
      _sql('SELECT min(frame) AS n FROM frames WHERE source=? AND state=$_undecided AND stored=0 AND frame>=?')
          .select([source, from]).single['n'] as int?;

  /// The end of the unbroken undecided run from [first].
  int _undecidedEnd(int source, int first) => (_sql('''SELECT frame FROM frames f
      WHERE source=?1 AND state=$_undecided AND stored=0 AND frame>=?2 AND NOT EXISTS(
        SELECT 1 FROM frames n WHERE n.source=?1 AND n.frame=f.frame+1 AND n.stored=0 AND n.state=$_undecided)
      ORDER BY frame LIMIT 1''').select([source, first]).single['frame'] as int) + 1;

  void _setState(int source, int first, int end, int state) =>
      _sql('UPDATE frames SET state=? WHERE source=? AND frame>=? AND frame<?').execute([state, source, first, end]);

  void _decideMissing(int source, bool ended, int cutoffMs, bool repairGaps) {
    var from = 0;
    while (true) {
      final first = _firstUndecided(source, from);
      if (first == null) return;
      // Constant work while the live tail waits: nothing after it has a receipt yet.
      final confirmedAfter = _sql('SELECT min(frame) AS n FROM frames WHERE source=? AND stored=1 AND frame>?')
          .select([source, first]).single['n'];
      if (confirmedAfter == null && !ended) return;
      final head =
          _sql('SELECT timestamp_ms,live FROM frames WHERE source=? AND frame=?').select([source, first]).single;
      if (head['live'] == 1 && head['timestamp_ms'] > cutoffMs) return;
      final end = _undecidedEnd(source, first);
      final sent = _sql('SELECT max(timestamp_ms) AS n FROM frames WHERE source=? AND frame>=? AND frame<? AND live=1')
          .select([source, first, end]).single['n'] as int?;
      if (sent != null && sent > cutoffMs) return;
      if (!repairGaps || !_cutGap(source, first, end)) _setState(source, first, end, _refused);
      from = end;
    }
  }

  bool _cutGap(int source, int first, int end) {
    final sides = _sql('''SELECT a.path AS before_path,a.generation AS before_generation,a.end_ts,
        b.path AS after_path,b.generation AS after_generation,b.start_ts,a.conversation_id,
        coalesce(a.recording_session_id,b.recording_session_id) AS session
        FROM receipts a JOIN receipts b ON a.source=b.source AND a.conversation_id=b.conversation_id
        WHERE a.source=? AND a.end_frame=? AND b.first_frame=? AND session IS NOT NULL LIMIT 1''')
        .select([source, first, end]).firstOrNull;
    if (sides == null) return false;
    final neighbours = jsonEncode({
      'before_receipt': {
        'path': sides['before_path'],
        'generation': sides['before_generation'],
        'end_ts': sides['end_ts'],
        'end_frame': first,
      },
      'after_receipt': {
        'path': sides['after_path'],
        'generation': sides['after_generation'],
        'start_ts': sides['start_ts'],
        'start_frame': end,
      },
    });
    for (var at = first; at < end; at += pieceFrames) {
      _addPiece(source, at, at + pieceFrames < end ? at + pieceFrames : end, sides['conversation_id'], sides['session'],
          neighbours);
    }
    _setState(source, first, end, _cut);
    return true;
  }

  void _addPiece(int source, int first, int end, String conversation, String session, String neighbours,
          {int attempt = 0}) =>
      _sql('''INSERT INTO gap_pieces(source,first_frame,end_frame,conversation_id,recording_session_id,neighbours,
          attempt) VALUES(?,?,?,?,?,?,?)''').execute([source, first, end, conversation, session, neighbours, attempt]);

  JournalGap? nextGap(String owner, int nowMs) {
    final row = _sql('''SELECT p.* FROM gap_pieces p JOIN sources s ON s.id=p.source
        WHERE s.owner=? AND s.closed<$_settled AND p.status='pending' AND p.retry_at<=? ORDER BY p.id LIMIT 1''')
        .select([owner, nowMs]).firstOrNull;
    if (row == null) return null;
    final first = row['first_frame'] as int;
    final frames = _packets(row['source'], first, row['end_frame']);
    return JournalGap._(row['id'], _source(row['source']), first, [for (final f in frames) f['packet']], row);
  }

  bool isPending(JournalGap gap) =>
      _sql("SELECT 1 FROM gap_pieces WHERE id=? AND status='pending'").select([gap.id]).isNotEmpty;

  void _finishPieces(int source) {
    final done = _sql('''SELECT id,first_frame,end_frame FROM gap_pieces p WHERE source=? AND status='pending'
        AND NOT EXISTS(SELECT 1 FROM frames WHERE source=p.source AND frame>=p.first_frame AND frame<p.end_frame
        AND stored=0)''').select([source]);
    for (final piece in done) {
      _endPiece(piece['id'], source, piece['first_frame'], piece['end_frame'], 'done', _undecided);
    }
  }

  void _endPiece(int id, int source, int first, int end, String status, int state) {
    _sql('UPDATE gap_pieces SET status=? WHERE id=?').execute([status, id]);
    _setState(source, first, end, state);
  }

  /// The server's final answer: it did not and will not use this piece.
  void closed(JournalGap gap) =>
      _transaction(() => _endPiece(gap.id, gap._row['source'], gap.first, gap._row['end_frame'], 'closed', _refused));

  /// The server holds other bytes at a position of this piece, so it is not offered again. Its frames count as
  /// refused once the recording has ended.
  void conflicted(JournalGap gap) => _transaction(
      () => _endPiece(gap.id, gap._row['source'], gap.first, gap._row['end_frame'], 'conflict', _conflicting));

  /// Replaces a piece the server holds in part by its frames without a receipt, at the same attempt and between
  /// the same neighbours. False when no frame of it was confirmed, so asking again at once would change nothing.
  bool sendRest(JournalGap gap) => _transaction(() {
        final row = gap._row, source = row['source'] as int, end = row['end_frame'] as int;
        final rest = _sql('''SELECT frame,timestamp_ms,packet FROM frames WHERE source=? AND frame>=? AND frame<?
            AND stored=0 ORDER BY frame''').select([source, gap.first, end]);
        if (rest.length == gap.packets.length) return false;
        _endPiece(gap.id, source, gap.first, end, 'partial', _undecided);
        for (final run in _runs(gap.source, source, rest.toList())) {
          final last = run.first + run.packets.length;
          _addPiece(source, run.first, last, row['conversation_id'], row['recording_session_id'], row['neighbours'],
              attempt: row['attempt']);
          _setState(source, run.first, last, _cut);
        }
        return true;
      });

  /// An unknown outcome keeps the audio and the cut. The wait doubles from one minute to one hour.
  void failed(JournalGap gap, int nowMs, {bool counted = true}) {
    final failures = gap._row['failures'] as int;
    final wait = failures >= 6 ? 3600000 : 60000 << failures;
    _sql('UPDATE gap_pieces SET attempt=min(attempt+?,$maxAttempt),failures=failures+1,retry_at=? WHERE id=?')
        .execute([counted ? 1 : 0, nowMs + wait, gap.id]);
  }

  /// Up to one minute of audio the server will not get any other way, once its recording has ended: until then a
  /// receipt can still prove it. One frame is enough, as in the ordinary safety copy.
  JournalRun? nextOffline(String owner) {
    final row = _sql('''SELECT f.source,f.frame FROM sources s JOIN frames f ON f.source=s.id
        WHERE s.owner=? AND s.closed<$_settled AND s.closed=$_ended AND f.stored=0 AND f.state=$_refused
        ORDER BY f.source,f.frame LIMIT 1''').select([owner]).firstOrNull;
    if (row == null) return null;
    final source = row['source'] as int, first = row['frame'] as int;
    final rows = _sql('''SELECT frame,timestamp_ms,packet FROM frames WHERE source=? AND state=$_refused AND stored=0
        AND frame>=? AND frame<? ORDER BY frame''').select([source, first, first + pieceFrames]);
    return _runs(_source(source), source, rows.toList()).first;
  }

  /// The offline queue holds [run] durably in [file] now, so this copy goes.
  void release(JournalRun run, String file) {
    final end = run.first + run.packets.length, source = run.source;
    _transaction(() {
      _sql('DELETE FROM frames WHERE source=? AND frame>=? AND frame<?').execute([run.sourceId, run.first, end]);
      // The owner erased the recording in the meantime.
      if (_db.updatedRows == 0) return;
      _sql('''INSERT OR REPLACE INTO adopted(owner,capture_root,clock_epoch,first_frame,end_frame,file)
          VALUES(?,?,?,?,?,?)''').execute([source.owner, source.captureRoot, source.clockEpoch, run.first, end, file]);
    });
    _forget();
  }

  // ---- Account --------------------------------------------------------------------------------------

  /// Whether audio of [owner] still waits for a decision, an answer or the offline queue.
  bool hasWork(String owner) =>
      _sql('''SELECT EXISTS(SELECT 1 FROM sources s WHERE owner=? AND closed<$_settled AND (
      EXISTS(SELECT 1 FROM gap_pieces WHERE source=s.id AND status='pending') OR
      (closed=$_ended AND EXISTS(SELECT 1 FROM frames WHERE source=s.id AND stored=0)))) AS n''')
          .select([owner]).single['n'] ==
      1;

  @visibleForTesting
  int pendingFrames(String owner) =>
      _sql('SELECT count(*) AS n FROM sources s JOIN frames f ON s.id=f.source WHERE s.owner=? AND f.stored=0')
          .select([owner]).single['n'] as int;

  int pendingRanges(String owner) => _sql('''SELECT count(*) AS n FROM sources s JOIN gap_pieces p ON s.id=p.source
      WHERE s.owner=? AND p.status='pending' ''').select([owner]).single['n'] as int;

  /// Deletes only [owner]'s rows. A deleted account cannot record here again until it is restored.
  void erase(String owner, {required bool accountDeleted}) {
    _transaction(() {
      if (accountDeleted) _sql('INSERT OR IGNORE INTO erased(owner) VALUES(?)').execute([owner]);
      _sql('DELETE FROM sources WHERE owner=?').execute([owner]);
      _sql('DELETE FROM adopted WHERE owner=?').execute([owner]);
    });
    _forget();
  }

  void accountRestored(String owner) => _sql('DELETE FROM erased WHERE owner=?').execute([owner]);

  void dispose() {
    for (final statement in _statements.values) {
      statement.dispose();
    }
    _statements.clear();
    _db.dispose();
  }
}
