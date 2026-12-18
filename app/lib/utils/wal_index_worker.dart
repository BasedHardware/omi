import 'dart:async';
import 'dart:collection';
import 'dart:convert';
import 'dart:io';
import 'dart:isolate';
import 'dart:math';

import 'package:flutter/foundation.dart';

import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/custody_index.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'isolate_parent_exit.dart';
import 'wal_index_journal.dart';
import 'wal_index_row.dart';
import 'wal_index_rebase.dart';
import 'wal_index_lock.dart';
import 'wal_index_save_meter.dart';
import 'wal_index_snapshot_rows.dart';

typedef WorkerIndexCommit = ({CustodyIndex? custody, RetirementBindings main, RetirementBindings? backup});

/// What one index write did. [kind]: `snapshot` (the whole file, as always before the journal), `append` (one
/// journal record), `adopt` (a journal started for the snapshot on disk, with its first record), `checkpoint`
/// (snapshot written and a new journal started) or `unchanged` (the admitted rows were already the bytes on
/// disk, so no snapshot was rewritten). No names or row content.
typedef WalIndexWrite = ({String kind, int micros, int bytes, int rows, int total});

typedef _WorkerArgs = ({
  String path,
  int? lockFd,
  bool recover,
  String? seedPath,
  String? seedStamp,
  String? seedVersion,
  SendPort events,
  SendPort? beforeWrite,
  bool publish,
  int journalMaxRecords,
  int journalMaxBytes,
  String? fault,
  Isolate parent,
});
typedef _MirrorSync = ({
  bool full,
  List<int>? tokens,
  List<WalRowProjection>? rows,
  Map<int, WalRowProjection>? upserted,
  List<int>? removed,
});

typedef _MirrorCommit = ({_MirrorSync sync, bool isSnapshot, bool copyPreviousMain});

final class _MirrorCheckpoint {
  const _MirrorCheckpoint(this.sync);
  final _MirrorSync sync;
}

typedef _Written = ({int length, int hash});

typedef _SnapshotHashStats = ({int hashed, int reused, int hash});

/// Test receipt for one check that the main index still holds this worker's bytes: [mainRehashed] is
/// false when an unchanged file stat answered it without reading and re-hashing the whole file.
typedef _MainVerification = ({bool mainRehashed});

/// The main index's stat on both sides of the last full read that matched [_Written].
typedef _VerifiedMain = ({_Written written, int size, int modified, int changed, int verifiedAtMs});

/// A main index whose stat is unchanged is re-read and re-hashed at least this often anyway.
const _mainVerifyMaxAge = Duration(minutes: 10);

bool _sameStat(_VerifiedMain stamp, FileStat stat) =>
    stat.type == FileSystemEntityType.file &&
    stat.size == stamp.size &&
    stat.modified.microsecondsSinceEpoch == stamp.modified &&
    stat.changed.microsecondsSinceEpoch == stamp.changed;

const _walSnapshotChunkShift = 18; // 1 << 18 == walSnapshotChunkBytes (256 KiB)

/// Per-chunk hashes and row offsets from the last snapshot written by this
/// worker. Any 256 KiB chunk whose bytes all come from untouched tokens at the
/// exact same offsets (and identical length) reuses its cached chunk hash
/// without re-running [_chunkHash].
final class _SnapshotHashCache {
  _SnapshotHashCache({
    required this.totalLength,
    required this.chunkHashes,
    required this.tokens,
    required this.starts,
  });

  final int totalLength;
  final Int64List chunkHashes;
  final Int64List tokens;
  final Int64List starts;
  final dirtyTokens = <int>{};
}

final _snapshotClosingBytes = Uint8List.fromList(const [0x5d, 0x7d]);

/// A large historical row is rarely read after startup. Keep its canonical UTF-8
/// once instead of retaining another full object graph beside the foreground
/// ledger. Snapshot folds can copy those bytes directly, including after restart.
class _WorkerRows extends MapBase<int, Map<String, dynamic>> {
  final _values = <int, Object>{};
  final _orderedTokens = <int>[];
  bool compact = false;
  List<int> get orderedTokens => _orderedTokens;
  @override
  Iterable<int> get keys => _values.keys;
  @override
  int get length => _values.length;
  @override
  bool containsKey(Object? key) => _values.containsKey(key);
  @override
  Map<String, dynamic>? operator [](Object? key) => _decode(_values[key]);
  Map<String, dynamic>? _decode(Object? value) =>
      value is Uint8List ? jsonDecode(utf8.decode(value)) as Map<String, dynamic> : value as Map<String, dynamic>?;
  @override
  void operator []=(int key, Map<String, dynamic> value) {
    final existed = _values.containsKey(key);
    _values[key] = compact ? utf8.encode(jsonEncode(value)) : value;
    if (!existed) insertSortedInt(_orderedTokens, key);
  }

  void putPacked(int key, Uint8List encoded) {
    final existed = _values.containsKey(key);
    _values[key] = encoded;
    if (!existed) insertSortedInt(_orderedTokens, key);
  }

  Uint8List bytes(int key) {
    final value = _values[key]!;
    return value is Uint8List ? value : utf8.encode(jsonEncode(value));
  }

  String encodedJson(int key) {
    final value = _values[key]!;
    return value is Uint8List ? utf8.decode(value) : jsonEncode(value);
  }

  bool matchesRow(int key, Map<String, dynamic> next) {
    final existing = _values[key];
    if (existing == null) return false;
    if (existing is Uint8List) return listEquals(existing, utf8.encode(jsonEncode(next)));
    return _jsonEqual(existing, next);
  }

  void removeToken(int key) {
    if (_values.remove(key) != null) removeSortedInt(_orderedTokens, key);
  }

  @override
  Map<String, dynamic>? remove(Object? key) {
    final removed = _values.remove(key);
    if (removed == null) return null;
    removeSortedInt(_orderedTokens, key as int);
    return _decode(removed);
  }

  @override
  void clear() {
    _values.clear();
    _orderedTokens.clear();
  }
}

bool _jsonEqual(Object? a, Object? b) {
  if (identical(a, b)) return true;
  if (a is Map && b is Map) {
    if (a.length != b.length) return false;
    for (final entry in a.entries) {
      if (!b.containsKey(entry.key) || !_jsonEqual(entry.value, b[entry.key])) return false;
    }
    return true;
  }
  if (a is List && b is List) {
    if (a.length != b.length) return false;
    for (var i = 0; i < a.length; i++) {
      if (!_jsonEqual(a[i], b[i])) return false;
    }
    return true;
  }
  if (a is num && b is num) return a.runtimeType == b.runtimeType && a == b && a.isNegative == b.isNegative;
  return a == b;
}

/// True when every changed token is already stored as the same canonical JSON.
/// An empty delta is not a skip: callers use it to force a snapshot.
bool _snapshotDeltaAlreadyStored(_WorkerRows rows, Map<int, Map<String, dynamic>> changed) {
  if (changed.isEmpty) return false;
  for (final entry in changed.entries) {
    if (!rows.matchesRow(entry.key, entry.value)) return false;
  }
  return true;
}

// Batch native file I/O on large snapshots while keeping the existing 256 KiB
// fingerprint boundaries and the small-index allocation unchanged.
const _largeSnapshotIoBytes = 2 * 1024 * 1024;

/// Validate cold snapshots in bounded chunks before rotating the backup. The
/// temp is not exposed until its bytes have matched the validated main.
Future<bool> _matchesSnapshot(File file, _Written expected) async {
  if (await file.length() != expected.length) return false;
  final input = await file.open();
  try {
    var hash = 0, count = 0;
    final buffer = Uint8List(min(expected.length, _largeSnapshotIoBytes));
    while (count < expected.length) {
      final size = min(buffer.length, expected.length - count);
      var offset = 0;
      while (offset < size) {
        final n = await input.readInto(buffer, offset, size);
        if (n == 0) return false;
        offset += n;
      }
      hash = walSnapshotFingerprint(Uint8List.sublistView(buffer, 0, size), hash);
      count += size;
    }
    return hash == expected.hash;
  } finally {
    await input.close();
  }
}

/// Writes the exact legacy JSON envelope with one bounded output buffer. A
/// checkpoint or rollback must not allocate another full-index string and byte
/// array while the phone already holds the decoded history.
Future<
    ({
      _Written written,
      Map<int, (int, int)> spans,
      _SnapshotHashCache hashCache,
      int hashedChunks,
      int reusedChunks,
    })> _writeSnapshot(
  File tmp,
  int timestamp,
  List<int> order,
  _WorkerRows rows, {
  Uint8List? source,
  Map<int, (int, int)>? previousSpans,
  _SnapshotHashCache? previousHashCache,
}) async {
  assert(1 << _walSnapshotChunkShift == walSnapshotChunkBytes);
  final output = await tmp.open(mode: FileMode.write);
  final largeIo = rows.compact || (source != null && source.length >= _largeSnapshotIoBytes);
  final buffer = Uint8List(largeIo ? _largeSnapshotIoBytes : walSnapshotChunkBytes);
  final bufChunks = buffer.length >> _walSnapshotChunkShift;
  final spans = <int, (int, int)>{};
  final newStarts = Int64List(order.length);
  final newChunkHashes = <int>[];
  final prev = previousHashCache;
  final prevTokens = prev?.tokens;
  final prevStarts = prev?.starts;
  final prevDirty = prev?.dirtyTokens;
  final prevChunkHashes = prev?.chunkHashes;
  final prevTotalLength = prev?.totalLength ?? -1;
  final prevCount = prevTokens?.length ?? 0;

  var prevIdx = 0;
  var filled = 0, length = 0, flushedBytes = 0, hash = 0;
  var baseChunk = 0;
  var dirtyMask = 0;
  var spillDirtyThroughChunk = -1;
  var hashedChunks = 0, reusedChunks = 0;

  void markDirty(int start, int end) {
    if (prev == null || end <= start) return;
    final firstChunk = start >> _walSnapshotChunkShift;
    final lastChunk = (end - 1) >> _walSnapshotChunkShift;
    final localStart = firstChunk - baseChunk;
    final localEnd = min(lastChunk - baseChunk, bufChunks - 1);
    for (var k = max(0, localStart); k <= localEnd; k++) {
      dirtyMask |= 1 << k;
    }
    if (lastChunk >= baseChunk + bufChunks && lastChunk > spillDirtyThroughChunk) {
      spillDirtyThroughChunk = lastChunk;
    }
  }

  Future<void> flush() async {
    final chunkCount = (filled + walSnapshotChunkBytes - 1) >> _walSnapshotChunkShift;
    for (var k = 0; k < chunkCount; k++) {
      final offset = k << _walSnapshotChunkShift;
      final chunkEndOffset = min(offset + walSnapshotChunkBytes, filled);
      final chunkIndex = baseChunk + k;
      final absEnd = flushedBytes + chunkEndOffset;
      final isDirty = (dirtyMask & (1 << k)) != 0;
      final int digest;
      if (!isDirty &&
          prevChunkHashes != null &&
          chunkIndex < prevChunkHashes.length &&
          absEnd == min((chunkIndex + 1) << _walSnapshotChunkShift, prevTotalLength)) {
        digest = prevChunkHashes[chunkIndex];
        reusedChunks++;
      } else {
        digest = walSnapshotChunkHash(Uint8List.sublistView(buffer, offset, chunkEndOffset));
        hashedChunks++;
      }
      newChunkHashes.add(digest);
      hash = combineWalSnapshotChunkHash(hash, digest);
    }
    await output.writeFrom(Uint8List.sublistView(buffer, 0, filled));
    flushedBytes += filled;
    filled = 0;
    baseChunk = flushedBytes >> _walSnapshotChunkShift;
    dirtyMask = 0;
    if (spillDirtyThroughChunk >= baseChunk) {
      final spillEnd = min(spillDirtyThroughChunk - baseChunk, bufChunks - 1);
      for (var k = 0; k <= spillEnd; k++) {
        dirtyMask |= 1 << k;
      }
    }
  }

  Future<void> overflow(Uint8List bytes, int start, int end) async {
    var offset = start;
    while (offset < end) {
      final take = min(buffer.length - filled, end - offset);
      buffer.setRange(filled, filled + take, bytes, offset);
      filled += take;
      offset += take;
      if (filled == buffer.length) await flush();
    }
  }

  try {
    final header = utf8.encode('{"version":1,"timestamp":$timestamp,"wals":[');
    // Timestamp advances on every snapshot write, so chunk 0's header always changes.
    markDirty(0, header.length);
    buffer.setRange(0, header.length, header);
    length = filled = header.length;
    final compact = rows.compact;
    final useSpans = !compact && source != null && previousSpans != null;
    for (var index = 0; index < order.length; index++) {
      final token = order[index];
      final commaPos = length;
      if (index > 0) {
        if (filled == buffer.length) await flush();
        buffer[filled++] = 0x2c;
        length++;
      }
      final span = useSpans ? previousSpans[token] : null;
      final Uint8List chunk;
      final int start, end;
      if (span != null) {
        chunk = source!;
        start = span.$1;
        end = span.$2;
      } else {
        chunk = rows.bytes(token);
        start = 0;
        end = chunk.length;
      }
      final byteLen = end - start;
      final rowStart = length;
      final rowEnd = rowStart + byteLen;
      newStarts[index] = rowStart;
      if (!compact) spans[token] = (rowStart, rowEnd);

      if (prev != null) {
        while (prevIdx < prevCount && prevTokens![prevIdx] < token) {
          prevIdx++;
        }
        final hasPrev = prevIdx < prevCount && prevTokens![prevIdx] == token;
        final prevEnd = hasPrev ? (prevIdx + 1 < prevCount ? prevStarts![prevIdx + 1] - 1 : prevTotalLength - 2) : -1;
        final rowUnchanged =
            hasPrev && !prevDirty!.contains(token) && prevStarts![prevIdx] == rowStart && prevEnd == rowEnd;
        if (index > 0 && !(rowUnchanged && prevIdx > 0)) {
          markDirty(commaPos, commaPos + 1);
        }
        if (!rowUnchanged) {
          markDirty(rowStart, rowEnd);
        }
      }

      length = rowEnd;
      if (filled + byteLen <= buffer.length) {
        buffer.setRange(filled, filled + byteLen, chunk, start);
        filled += byteLen;
      } else {
        await overflow(chunk, start, end);
      }
    }
    final closingStart = length;
    final totalLength = length + 2;
    if (prev != null && totalLength != prevTotalLength) {
      markDirty(closingStart, totalLength);
    }
    if (filled + 2 <= buffer.length) {
      buffer[filled++] = 0x5d;
      buffer[filled++] = 0x7d;
    } else {
      await overflow(_snapshotClosingBytes, 0, 2);
    }
    if (filled > 0) await flush();
    await output.flush();
    final hashCache = _SnapshotHashCache(
      totalLength: totalLength,
      chunkHashes: Int64List.fromList(newChunkHashes),
      tokens: Int64List.fromList(order),
      starts: newStarts,
    );
    return (
      written: (length: totalLength, hash: hash),
      spans: spans,
      hashCache: hashCache,
      hashedChunks: hashedChunks,
      reusedChunks: reusedChunks,
    );
  } finally {
    await output.close();
  }
}

WalRowProjection _projectRow(Map<String, dynamic> row) {
  CustodyIndexRow? custody;
  try {
    custody = CustodyIndexRow.project(decodeWalIndexRow(row));
  } catch (_) {
    // The disk reader must perform its normal partial-index quarantine/repair.
  }
  return (custody: custody, receipt: LiveWalReceipt.retirementCandidate(row, readable: custody != null));
}

/// Owns serialized index state and all whole-index work off the UI isolate.
/// Requests are serial; success is sent only after flush + atomic rename.
class WalIndexWorker {
  WalIndexWorker._(this._serialize) {
    _events.listen((message) {
      if (message is (SendPort, bool)) {
        needsRecoverySnapshot = message.$2;
        if (!_ready.isCompleted) _ready.complete(message.$1);
      } else if (message is (int, String?, _MirrorCommit?, WalIndexWrite?)) {
        final (id, error, mirrorCommit, write) = message;
        final pending = _pending.remove(id);
        final waited = _sentAt.remove(id);
        if (write != null) {
          lastSaveJournaled = write.kind != 'snapshot' && write.kind != 'unchanged';
          WalIndexSaveMeter.record(write, waitMicros: waited?.elapsedMicroseconds);
        }
        if (error == null) {
          pending?.complete(mirrorCommit == null ? null : _materializeCommit(mirrorCommit));
        } else {
          WalIndexSaveMeter.failed('save', error, waitMicros: waited?.elapsedMicroseconds);
          pending?.completeError(FileSystemException('WAL index worker: $error'));
        }
      } else if (message is _MirrorCheckpoint) {
        _applySync(message.sync);
        final bindings = _mirror.bindingsSnapshot();
        _snapshotBindings = bindings;
        _backupBindings = bindings;
        _previousMain = null;
      } else if (message is (String,)) {
        lastWriteVersion = message.$1;
      } else if (message is _SnapshotHashStats) {
        lastSnapshotHashedChunksForTesting = message.hashed;
        lastSnapshotReusedChunksForTesting = message.reused;
        lastSnapshotHashForTesting = message.hash;
      } else if (message is _MainVerification) {
        if (message.mainRehashed) {
          mainRehashesForTesting++;
        } else {
          mainStatHitsForTesting++;
        }
      } else if (message is WalIndexWrite) {
        // A checkpoint the worker ran between commits; no caller waited for it.
        WalIndexSaveMeter.record(message);
      } else {
        // onExit sends null; onError sends [error, stack]. Both are installed
        // by spawn, before the worker can run (including during startup).
        _fail(FileSystemException('WAL index worker terminated: $message'));
      }
    });
  }

  final Future<void> Function(Future<WorkerIndexCommit?> Function())? _serialize;
  final _events = ReceivePort();
  final _ready = Completer<SendPort>();
  final _pending = <int, Completer<WorkerIndexCommit?>>{};
  final _sentAt = <int, Stopwatch>{};
  final _mirror = WalProjectionMirror();
  RetirementBindings? _previousMain;
  RetirementBindings? _snapshotBindings;
  RetirementBindings? _backupBindings;
  late final Isolate _isolate;
  late final SendPort _port;
  FileSystemException? _failure;
  var _nextRequest = 0;

  void _applySync(_MirrorSync sync) {
    if (sync.full) {
      _mirror.reset(sync.tokens!, sync.rows!);
    } else {
      _mirror.applyDelta(sync.upserted!, sync.removed!);
    }
  }

  WorkerIndexCommit _materializeCommit(_MirrorCommit update) {
    _applySync(update.sync);
    final custody = _mirror.custodySnapshot();
    if (update.isSnapshot) {
      final backup = update.copyPreviousMain ? _previousMain : null;
      final main = _mirror.bindingsSnapshot();
      _previousMain = main;
      _snapshotBindings = main;
      _backupBindings = backup;
      return (custody: custody, main: main, backup: backup);
    }
    return (custody: custody, main: _snapshotBindings!, backup: _backupBindings);
  }

  bool get isDead => _failure != null;

  /// Whether the last acknowledged save went to the journal; only then can [project] answer.
  bool lastSaveJournaled = false;
  String? lastWriteVersion;
  bool needsRecoverySnapshot = false;

  @visibleForTesting
  int lastSnapshotHashedChunksForTesting = 0;
  @visibleForTesting
  int lastSnapshotReusedChunksForTesting = 0;
  @visibleForTesting
  int? lastSnapshotHashForTesting;

  /// Checks that the main index still held this worker's bytes: by a full read and re-hash, or by its stat.
  @visibleForTesting
  int mainRehashesForTesting = 0;
  @visibleForTesting
  int mainStatHitsForTesting = 0;

  /// A journal past either cap is folded into a new snapshot after the commit that crossed it.
  static const defaultJournalMaxRecords = 2000;
  static const defaultJournalMaxBytes = 4 * 1024 * 1024;

  static Future<WalIndexWorker> start(
    String path, {
    bool seedFromDisk = false,
    bool recover = false,
    bool publishProjections = false,
    String? seedPath,
    String? seedStamp,
    String? seedVersion,
    Future<void> Function(Future<WorkerIndexCommit?> Function())? serialize,
    SendPort? beforeWriteForTesting,
    int journalMaxRecords = defaultJournalMaxRecords,
    int journalMaxBytes = defaultJournalMaxBytes,
    String? faultForTesting,
  }) async {
    final handle = WalIndexLockHandle.open('$path.writer.lock');
    // The worker's own descriptor, taken while [handle] is held: once this isolate exits, a collection closes
    // [handle], and its number can name any file opened next.
    final int? workerFd;
    try {
      workerFd = WalIndexLockHandle.dupFd(handle?.fd);
    } catch (_) {
      handle?.close();
      rethrow;
    }
    beforeSpawnForTesting?.call(handle);
    final worker = WalIndexWorker._(serialize);
    final exit = ReceivePort();
    exit.listen((_) {
      handle?.close();
      exit.close();
      worker._events.sendPort.send(null);
    });
    try {
      worker._isolate = await Isolate.spawn(
        _runIndexWorker,
        (
          path: path,
          lockFd: workerFd,
          recover: recover,
          seedPath: seedPath ?? (seedFromDisk ? path : null),
          seedStamp: seedStamp,
          seedVersion: seedVersion,
          events: worker._events.sendPort,
          beforeWrite: beforeWriteForTesting,
          publish: publishProjections,
          journalMaxRecords: journalMaxRecords,
          journalMaxBytes: journalMaxBytes,
          fault: faultForTesting,
          parent: Isolate.current,
        ),
        onExit: exit.sendPort,
        onError: worker._events.sendPort,
        errorsAreFatal: true,
        debugName: 'wal_index_owner',
      );
    } catch (_) {
      exit.close();
      if (workerFd != null) WalIndexLockHandle.closeFd(workerFd);
      handle?.close();
      worker._events.close();
      rethrow;
    }
    try {
      worker._port = await worker._ready.future;
      return worker;
    } catch (_) {
      worker.close();
      rethrow;
    }
  }

  /// Test-only: sees the spawning isolate's lock handle after the worker's descriptor is taken, before the spawn.
  @visibleForTesting
  static void Function(WalIndexLockHandle? handle)? beforeSpawnForTesting;

  /// Test-only: called once when a worker isolate ends, so a test that stands for a killed process can stop
  /// every later write before the next line of the app runs.
  @visibleForTesting
  static void Function(WalIndexWorker worker)? deathHookForTesting;

  void _fail(FileSystemException error) {
    if (_failure != null) return;
    _failure = error;
    WalIndexSaveMeter.failed('worker_ended', error.message);
    deathHookForTesting?.call(this);
    if (!_ready.isCompleted) _ready.completeError(error);
    for (final reply in _pending.values) {
      reply.completeError(error);
    }
    _pending.clear();
    _sentAt.clear();
    _events.close();
  }

  /// [journal] false writes the whole snapshot, as every build before the journal did, and removes a journal
  /// left by an earlier save. True appends one record to the journal and replies once it is flushed.
  Future<void> apply(Map<int, Map<String, dynamic>> changed, List<int> removed,
      {bool journal = false, Map<int, Map<String, dynamic>?>? original, WalIndexRows? recovery}) async {
    final serialize = _serialize;
    if (serialize == null) {
      await _apply(changed, removed, journal, original, recovery);
    } else {
      await serialize(() => _apply(changed, removed, journal, original, recovery));
    }
  }

  Future<WorkerIndexCommit?> _apply(Map<int, Map<String, dynamic>> changed, List<int> removed, bool journal,
      Map<int, Map<String, dynamic>?>? original, WalIndexRows? recovery) async {
    if (_failure != null) throw _failure!;
    final id = _nextRequest++;
    final reply = Completer<WorkerIndexCommit?>();
    _pending[id] = reply;
    _sentAt[id] = Stopwatch()..start();
    _port.send((id, changed, removed, journal, original, recovery));
    return reply.future;
  }

  /// What the index holds after the last journal save, built from the rows the worker keeps in memory: the
  /// custody view of every committed row and the receipt bindings of the two snapshot files. A journal save
  /// does not send these with its reply, so a save costs the same whatever the index size; the few readers
  /// ask here instead of decoding the whole index from disk. Null when the worker cannot vouch for the disk.
  Future<WorkerIndexCommit?> project({bool callerHoldsLock = false}) {
    if (_failure != null) throw _failure!;
    final id = _nextRequest++;
    final reply = Completer<WorkerIndexCommit?>();
    _pending[id] = reply;
    _port.send((id, callerHoldsLock));
    return reply.future;
  }

  /// Killing the isolate also fails outstanding replies via the exit listener.
  void close() => _isolate.kill(priority: Isolate.immediate);

  @visibleForTesting
  Isolate get isolateForTesting => _isolate;
}

void _runIndexWorker(_WorkerArgs args) async {
  // The descriptor the parent took for this worker (see WalIndexWorker.start).
  final lock = WalIndexLockHandle.adopt(args.lockFd);
  WorkerPort? requests;
  Future<void> Function()? closeJournal;
  try {
    // Stop with the isolate that started this worker, so its isolate group can go (see sendWhenParentExits).
    final port = requests = WorkerPort(args.parent);
    await _serveIndex(args, port, lock?.fd, (close) => closeJournal = close);
  } finally {
    await closeJournal?.call();
    lock?.close();
    requests?.close();
  }
}

Future<void> _serveIndex(
    _WorkerArgs args, WorkerPort requests, int? lockFd, void Function(Future<void> Function()) onCloseJournal) async {
  final (
    lockFd: _,
    :path,
    :recover,
    :seedPath,
    :seedStamp,
    :seedVersion,
    :events,
    :beforeWrite,
    :publish,
    :journalMaxRecords,
    :journalMaxBytes,
    fault: faultSpec,
    parent: _
  ) = args;
  final projected = <int, WalRowProjection>{};
  var mirrorSynced = false;
  final mirrorDirty = <int>{};
  final mirrorRemoved = <int>{};
  var hasPreviousMain = false;
  var hasSnapshotBindings = false;
  final rows = _WorkerRows();
  // Each save rewrites the whole index. The backup step already reads the
  // previous main; when it still holds this worker's bytes, unchanged rows are
  // copied from it by offset and only changed rows are encoded. No row cache.
  var spans = <int, (int, int)>{};

  // Length and hash of the exact bytes this worker last wrote as the main index
  // (jsonEncode output, so valid JSON). A main still holding them needs no
  // re-decode before backup, and its row spans are valid for reuse.
  _Written? written;
  _SnapshotHashCache? hashCache;
  // The main still holding [written] needs no full re-read while its size, modification and change
  // times are those seen on both sides of the last full read that matched. Any write through the file
  // system moves the change time, so another writer still forces the full read (SCA-7309).
  _VerifiedMain? verifiedMain;
  final file = File(path);
  final backup = File('${file.parent.path}/wals_backup.json');
  final journalFile = File(walIndexJournalPath(path));

  // Journal state. While [snapshotId] is set, the snapshot at [path] is the one it names, its rows carry
  // [snapshotTokens] (null: their positions), and that snapshot plus the attached journal's records differ
  // from [rows] only in the tokens of [carry]: rows admitted by a commit whose write failed.
  String? snapshotId;
  List<int>? snapshotTokens;
  var snapshotBytes = 0;
  final carry = <int>{};
  RandomAccessFile? journal;
  var journalLength = 0;
  var journalRecords = 0;
  var journalOnDisk = false;
  var checkpointDue = false;
  var checkpointNotBefore = 0;
  var lastTimestamp = 0;

  // Test-only: `crash:<point>` ends the isolate there, as a killed process would; `fail:<point>` throws a
  // disk-full error there. `#n` picks the n-th time the point is reached.
  final faultMatch = faultSpec == null ? null : RegExp(r'^(crash|fail):([a-z_]+)(?:#(\d+))?$').firstMatch(faultSpec);
  var faultCountdown = int.parse(faultMatch?.group(3) ?? '1');
  bool faultAt(String point, String action) {
    if (faultMatch == null || faultMatch.group(1) != action || faultMatch.group(2) != point) return false;
    return --faultCountdown == 0;
  }

  void fault(String point) {
    if (faultMatch == null) return;
    if (faultAt(point, 'crash')) Isolate.exit();
    if (faultAt(point, 'fail')) throw const FileSystemException('injected', '', OSError('No space left on device', 28));
  }

  Future<void> closeJournal() async {
    final handle = journal;
    journal = null;
    journalLength = 0;
    journalRecords = 0;
    try {
      await handle?.close();
    } on FileSystemException catch (_) {}
  }

  onCloseJournal(closeJournal);

  /// True when the main index holds exactly [expected] (this worker's last write). Reads and hashes the
  /// whole file unless its stat is unchanged since a full read matched it less than [_mainVerifyMaxAge] ago.
  Future<bool> mainHoldsWritten(_Written expected) async {
    final before = await file.stat();
    if (before.type != FileSystemEntityType.file) {
      verifiedMain = null;
      return false;
    }
    final stamp = verifiedMain;
    final nowMs = DateTime.now().millisecondsSinceEpoch;
    if (stamp != null &&
        stamp.written == expected &&
        nowMs >= stamp.verifiedAtMs &&
        nowMs - stamp.verifiedAtMs < _mainVerifyMaxAge.inMilliseconds &&
        _sameStat(stamp, before)) {
      events.send((mainRehashed: false));
      return true;
    }
    verifiedMain = null;
    final matches = await _matchesSnapshot(file, expected);
    events.send((mainRehashed: true));
    if (!matches) return false;
    // Trust the stat later only if nothing touched the file while it was read.
    final candidate = (
      written: expected,
      size: before.size,
      modified: before.modified.microsecondsSinceEpoch,
      changed: before.changed.microsecondsSinceEpoch,
      verifiedAtMs: nowMs,
    );
    if (_sameStat(candidate, await file.stat())) verifiedMain = candidate;
    return true;
  }

  final lock = WalIndexLock('$path.writer.lock', lockFd);
  String? seenOwner;
  var rebase = recover;
  WalIndexRebaser? resolver;
  var emptyRecovery = false;

  Future<void> resetState() async {
    await closeJournal();
    snapshotId = null;
    snapshotTokens = null;
    hasSnapshotBindings = hasPreviousMain = false;
    mirrorSynced = false;
    mirrorDirty.clear();
    mirrorRemoved.clear();
    written = null;
    hashCache = null;
    verifiedMain = null;
    spans.clear();
    projected.clear();
    rows.clear();
    resolver = null;
    carry.clear();
    checkpointDue = false;
    checkpointNotBefore = 0;
  }

  Future<void> load(String sourcePath) async {
    final source = File(sourcePath);
    // Journal first, snapshot second, as every reader. The loader assigned row tokens from this same pair.
    final seedJournal = readWalJournalSync(journalFile.path);
    final bytes = await source.readAsBytes();
    final byteLength = bytes.length, hash = walSnapshotFingerprint(bytes);
    final decoded =
        decodeWalWorkerSnapshot(bytes, sliceRows: byteLength > WalIndexWorker.defaultJournalMaxBytes, pack: (row) {
      try {
        return utf8.encode(jsonEncode(Wal.fromJson(row).toJson()));
      } catch (_) {
        // A journal record may have replaced a semantically unreadable row.
        // The effective row still goes through the ordinary decoder below.
        return row;
      }
    });
    final image = overlayWalJournal(decoded, byteLength, seedJournal, fingerprint: hash);
    await resetState();
    // With a journal on either side, the loader's tokens are only right for the exact state it read.
    final stamp = walIndexImageStamp(image, hash);
    if (seedStamp != null && (stamp != seedStamp || seenOwner != seedVersion)) rebase = true;
    final timestamp = decoded['timestamp'];
    if (timestamp is int && timestamp > lastTimestamp) lastTimestamp = timestamp;
    final tokens = image.tokens;
    // Release each decoded source row as it is normalized. In particular, the
    // envelope and the overlay can otherwise retain two entire histories.
    decoded.remove('wals');
    rows.compact = byteLength > WalIndexWorker.defaultJournalMaxBytes;
    for (var i = 0; i < image.entries.length; i++) {
      final raw = image.entries[i];
      image.entries[i] = null;
      final token = tokens == null ? i : tokens[i];
      if (raw is Uint8List) {
        rows.putPacked(token, raw);
      } else {
        rows[token] = Wal.fromJson(raw as Map<String, dynamic>).toJson();
      }
    }
    final scan = image.journal;
    journalOnDisk = journalOnDisk || scan != null;
    if (sourcePath == path) {
      written = (length: byteLength, hash: hash);
      snapshotId = image.snapshotId;
      snapshotBytes = byteLength;
      if (image.journalApplies) {
        snapshotTokens = scan!.tokens;
        try {
          final handle = await journalFile.open(mode: FileMode.append);
          journal = handle;
          if (scan.torn) {
            await handle.truncate(scan.validLength);
            await handle.flush();
          }
          // dart:io append mode only seeks to the end once, at open. Every write below positions itself.
          journalLength = scan.validLength;
          journalRecords = scan.records.length;
          checkpointDue = journalRecords > 0 && snapshotBytes <= WalIndexWorker.defaultJournalMaxBytes;
        } on FileSystemException catch (_) {
          // Rows already include the journal; the next save writes the whole snapshot.
          await closeJournal();
          snapshotId = null;
        }
      }
    }
  }

  Future<void> loadPrimaryOrBackup() async {
    try {
      await load(path);
    } on FormatException {
      if (!await backup.exists()) rethrow;
      await load(backup.path);
    } on TypeError {
      if (!await backup.exists()) rethrow;
      await load(backup.path);
    }
  }

  try {
    await lock.acquire();
    try {
      seenOwner = await readWalWriterVersion(path);
      journalOnDisk = await journalFile.exists();
      if (recover) {
        if (await file.exists()) {
          await loadPrimaryOrBackup();
        } else if (await backup.exists()) {
          await load(backup.path);
        } else {
          emptyRecovery = seenOwner == null;
          rebase = !emptyRecovery;
        }
      } else if (seedPath != null) {
        if (seedPath == backup.path && await file.exists()) {
          // A peer may have restored the primary since the ledger used the backup.
          await loadPrimaryOrBackup();
        } else {
          await load(seedPath);
        }
      } else if (await file.exists()) {
        // Even a ledger that originally loaded no rows can now have a peer.
        await load(path);
        rebase = rows.isNotEmpty;
      }
    } finally {
      await lock.release();
    }
  } catch (error) {
    events.send('startup: $error');
    return;
  }

  Future<void> startJournal(String id, List<int>? tokens, {String? firstRecord}) async {
    await closeJournal();
    final tmp = File('${journalFile.path}.tmp');
    final handle = await tmp.open(mode: FileMode.write);
    var length = 0;
    try {
      final header = walJournalFrame(walJournalHeaderBody(id, tokens, fingerprint: written!.hash));
      await handle.writeFrom(header);
      length = header.length;
      if (firstRecord != null) {
        final frame = walJournalFrame(firstRecord);
        await handle.writeFrom(frame);
        length += frame.length;
      }
      fault('journal_write');
      await handle.flush();
    } finally {
      await handle.close();
    }
    fault('journal_tmp');
    journalOnDisk = true;
    await tmp.rename(journalFile.path);
    fault('journal_renamed');
    journal = await journalFile.open(mode: FileMode.append);
    journalLength = length;
    journalRecords = firstRecord == null ? 0 : 1;
  }

  String recordBody(Iterable<int> tokens) {
    final changed = <int, String>{};
    final removed = <int>[];
    for (final token in tokens) {
      if (rows.containsKey(token)) {
        changed[token] = rows.encodedJson(token);
      } else {
        removed.add(token);
      }
    }
    return walJournalRecordBody(journalRecords + 1, changed, removed);
  }

  _MirrorSync takeMirrorSync([Map<int, Map<String, dynamic>>? freshRows]) {
    if (!mirrorSynced) {
      final orderedTokens = rows.orderedTokens;
      final list = <WalRowProjection>[
        for (final token in orderedTokens) projected[token] ??= _projectRow(freshRows?[token] ?? rows[token]!),
      ];
      mirrorSynced = true;
      mirrorDirty.clear();
      mirrorRemoved.clear();
      return (
        full: true,
        tokens: List<int>.of(orderedTokens, growable: false),
        rows: list,
        upserted: null,
        removed: null
      );
    }
    final upserted = <int, WalRowProjection>{};
    for (final token in mirrorDirty) {
      upserted[token] = projected[token] ??= _projectRow(freshRows?[token] ?? rows[token]!);
    }
    final removedList = mirrorRemoved.isEmpty ? const <int>[] : mirrorRemoved.toList(growable: false);
    mirrorDirty.clear();
    mirrorRemoved.clear();
    return (full: false, tokens: null, rows: null, upserted: upserted, removed: removedList);
  }

  // Publish backup, primary and matching journal in that order. The old
  // primary/journal pair is authoritative until the new backup is durable.
  Future<int> checkpoint([Map<int, Map<String, dynamic>>? freshRows]) async {
    final orderedTokens = rows.orderedTokens;
    var timestamp = DateTime.now().millisecondsSinceEpoch;
    if (timestamp <= lastTimestamp) timestamp = lastTimestamp + 1;
    lastTimestamp = timestamp;
    final tmp = File('$path.tmp');
    fault('checkpoint_write');
    final snapshot = await _writeSnapshot(tmp, timestamp, orderedTokens, rows, previousHashCache: hashCache);
    fault('checkpoint_tmp');
    // Make the replacement backup durable before replacing either live file.
    // If this fails, the old primary and its journal still contain every ack.
    final backupTmp = File('${backup.path}.tmp');
    fault('backup_write');
    await tmp.copy(backupTmp.path);
    final copy = await backupTmp.open(mode: FileMode.append);
    try {
      await copy.flush();
    } finally {
      await copy.close();
    }
    fault('backup_tmp');
    await backupTmp.rename(backup.path);
    written = null;
    hashCache = null;
    hasPreviousMain = false;
    try {
      await tmp.rename(path);
    } catch (_) {
      snapshotId = null;
      await closeJournal();
      rethrow;
    }
    snapshotId = '$timestamp:${snapshot.written.length}:${orderedTokens.length}';
    snapshotBytes = snapshot.written.length;
    written = snapshot.written;
    hashCache = snapshot.hashCache;
    spans = snapshot.spans;
    events.send((hashed: snapshot.hashedChunks, reused: snapshot.reusedChunks, hash: snapshot.written.hash));
    snapshotTokens =
        orderedTokens.isEmpty || orderedTokens.last == orderedTokens.length - 1 ? null : List<int>.of(orderedTokens);
    carry.clear();
    checkpointDue = false;
    checkpointNotBefore = 0;
    hasSnapshotBindings = false;
    await closeJournal();
    fault('checkpoint_renamed');
    try {
      await startJournal(snapshotId!, snapshotTokens);
    } on FileSystemException catch (_) {
      // The snapshot holds every row. The next commit starts the journal.
      await closeJournal();
    }
    fault('checkpoint_journal');
    if (publish) {
      events.send(_MirrorCheckpoint(takeMirrorSync(freshRows)));
      hasSnapshotBindings = true;
    }
    return snapshot.written.length;
  }

  events.send((requests.sendPort, emptyRecovery));
  await for (final message in requests.requests) {
    if (message is (int, bool)) {
      final (requestId, callerHoldsLock) = message;
      _MirrorCommit? projection;
      try {
        if (!callerHoldsLock) await lock.acquire();
        try {
          if (journal != null &&
              carry.isEmpty &&
              publish &&
              hasSnapshotBindings &&
              await readWalWriterVersion(path) == seenOwner) {
            projection = (sync: takeMirrorSync(), isSnapshot: false, copyPreviousMain: false);
          }
        } finally {
          if (!callerHoldsLock) await lock.release();
        }
      } catch (_) {
        // The caller reads the index from disk instead.
      }
      events.send((requestId, null, projection, null));
      continue;
    }
    final (id, incoming, deletions, journalMode, original, recovery) =
        message as (int, WalIndexRows, List<int>, bool, Map<int, Map<String, dynamic>?>?, WalIndexRows?);
    final watch = Stopwatch()..start();
    var changed = incoming;
    var removed = deletions;
    var admitted = false;
    var locked = false;
    try {
      try {
        fault('request');
        if (beforeWrite != null) {
          final resume = ReceivePort();
          beforeWrite.send(resume.sendPort);
          await resume.first;
          resume.close();
        }
        await lock.acquire();
        locked = true;
        final other = await readWalWriterVersion(path);
        var foreign = other != seenOwner ||
            (journalMode &&
                snapshotId != null &&
                (!await file.exists() ||
                    await file.length() != snapshotBytes ||
                    (journal != null && (!await journalFile.exists() || await journalFile.length() != journalLength))));
        // Disk already holds these rows. Rewriting the snapshot would only
        // advance its timestamp and hash the whole history again. Validate the
        // on-disk snapshot matches [written] and no journal remains before
        // skipping; foreign files, removals, journal cleanup, and carry still write.
        if (!journalMode &&
            !foreign &&
            !rebase &&
            carry.isEmpty &&
            removed.isEmpty &&
            journal == null &&
            !journalOnDisk &&
            written != null &&
            _snapshotDeltaAlreadyStored(rows, changed)) {
          if (await file.exists() && await mainHoldsWritten(written!)) {
            if (seenOwner != null) events.send((seenOwner,));
            events.send((
              id,
              null,
              null,
              (kind: 'unchanged', micros: watch.elapsedMicroseconds, bytes: 0, rows: 0, total: rows.length)
            ));
            continue;
          }
          // wals.json changed or disappeared without advancing .writer: fall
          // through to the foreign reload/rebase and snapshot-write path.
          foreign = true;
        }
        final before = original ??
            (foreign || rebase
                ? {
                    for (final token in [...incoming.keys, ...deletions]) token: rows[token]
                  }
                : const <int, Map<String, dynamic>?>{});
        if (foreign) emptyRecovery = false;
        if (foreign || (rebase && original != null && carry.isNotEmpty && await file.exists())) {
          if (await file.exists()) {
            await loadPrimaryOrBackup();
          } else if (await backup.exists()) {
            await load(backup.path);
          } else {
            await resetState();
          }
          rebase = true;
        }
        seenOwner = await advanceWalWriterVersion(path);
        events.send((seenOwner,));
        if (emptyRecovery && !foreign && !rebase && recovery != null) changed = recovery;
        if (rebase) {
          final delta = (resolver ??= WalIndexRebaser(rows)).rebase(rows, incoming, deletions, before);
          changed = delta.changed;
          removed = delta.removed;
        }
        admitted = true;
        rows.addAll(changed);
        for (final token in changed.keys) {
          spans.remove(token);
          projected.remove(token);
          hashCache?.dirtyTokens.add(token);
          if (mirrorSynced) {
            mirrorRemoved.remove(token);
            mirrorDirty.add(token);
          }
        }
        for (final token in removed) {
          rows.removeToken(token);
          spans.remove(token);
          projected.remove(token);
          hashCache?.dirtyTokens.add(token);
          if (mirrorSynced) {
            mirrorDirty.remove(token);
            mirrorRemoved.add(token);
          }
        }
        if (journalMode) {
          final touched = {...changed.keys, ...removed, ...carry};
          var kind = 'append';
          var bytes = 0;
          final attached = journal;
          if (attached != null) {
            if (touched.isNotEmpty) {
              final frame = walJournalFrame(recordBody(touched));
              try {
                await attached.setPosition(journalLength);
                if (faultAt('append', 'crash') || faultAt('append', 'fail')) {
                  await attached.writeFrom(frame, 0, frame.length ~/ 2);
                  await attached.flush();
                  if (faultMatch!.group(1) == 'crash') Isolate.exit();
                  throw const FileSystemException('injected', '', OSError('No space left on device', 28));
                }
                await attached.writeFrom(frame);
                fault('append_written');
                await attached.flush();
              } catch (_) {
                // Cut a partial record: a later record after a torn one would never be replayed.
                try {
                  await attached.truncate(journalLength);
                  await attached.flush();
                } on FileSystemException catch (_) {
                  await closeJournal();
                  snapshotId = null;
                }
                rethrow;
              }
              fault('append_done');
              journalLength += frame.length;
              journalRecords++;
              bytes = frame.length;
            }
          } else if (snapshotId != null) {
            // Adopt the snapshot on disk as it is: no rewrite, the journal starts with this commit.
            kind = 'adopt';
            await closeJournal();
            await startJournal(snapshotId!, snapshotTokens, firstRecord: touched.isEmpty ? null : recordBody(touched));
            bytes = journalLength;
          } else {
            // Nothing on disk is known to match (first save of an empty index, a rebuilt worker, a failed
            // snapshot write): this commit is a checkpoint.
            kind = 'checkpoint';
            bytes = await checkpoint(changed);
          }
          carry.clear();
          // Prime bindings cheaply on small snapshots. Large histories compact only at the normal caps.
          // Until then a projection reader falls back to the durable files.
          if (journal != null &&
              publish &&
              !hasSnapshotBindings &&
              snapshotBytes <= WalIndexWorker.defaultJournalMaxBytes) {
            checkpointDue = true;
          }
          // No projection rides on the reply: readers ask [WalIndexWorker.project] when they need one.
          events.send((
            id,
            null,
            null,
            (kind: kind, micros: watch.elapsedMicroseconds, bytes: bytes, rows: touched.length, total: rows.length)
          ));
        } else {
          // Best effort backup of the previous *durable* snapshot. Validation and
          // copying also stay on this isolate, including first save after restart.
          var copyPreviousMain = false;
          var backupIoFailed = false;
          var foreignMainDetected = false;
          Uint8List? reusable;
          try {
            if (await file.exists()) {
              // Validate the very bytes that become the backup. Never expose a
              // foreign or unreadable source through the census-visible tmp path.
              final last = written;
              final tmp = File('${backup.path}.tmp');
              bool ours;
              if (rows.compact && last != null && await mainHoldsWritten(last)) {
                // The writer lock keeps the validated source stable through the copy.
                ours = true;
                await file.copy(tmp.path);
              } else {
                final current = await file.readAsBytes();
                ours = last != null && current.length == last.length && walSnapshotFingerprint(current) == last.hash;
                if (!ours) jsonDecode(utf8.decode(current));
                if (ours && spans.isNotEmpty) reusable = current;
                await tmp.writeAsBytes(current);
              }
              await tmp.rename(backup.path);
              if (ours) {
                copyPreviousMain = hasPreviousMain;
              } else if (last != null) {
                foreignMainDetected = true;
              }
            }
          } on FileSystemException catch (_) {
            // Write main as before; re-establish both projections from disk.
            backupIoFailed = true;
          } on FormatException catch (_) {
            // Never replace a good backup with an unreadable main index.
            foreignMainDetected = true;
          }
          if (backupIoFailed || foreignMainDetected) {
            hashCache = null;
          }
          // A live memory row can become durable after a later admitted disk row.
          // Tokens retain admission order; map insertion order would reorder ties
          // after restart and change the upload queue's stable tie-breaker.
          final orderedTokens = rows.orderedTokens;
          // Byte-identical to utf8(jsonEncode({'version': 1, 'timestamp': ..., 'wals': [...]})):
          // UTF-8 of a concatenation is the concatenation of each part's UTF-8.
          final timestamp = max(lastTimestamp + 1, DateTime.now().millisecondsSinceEpoch);
          final tmp = File('$path.tmp');
          snapshotId = null;
          fault('snapshot_write');
          final snapshot = await _writeSnapshot(
            tmp,
            timestamp,
            orderedTokens,
            rows,
            source: reusable,
            previousSpans: spans,
            previousHashCache: hashCache,
          );
          await tmp.rename(path);
          written = snapshot.written;
          hashCache = snapshot.hashCache;
          spans = snapshot.spans;
          events.send((hashed: snapshot.hashedChunks, reused: snapshot.reusedChunks, hash: snapshot.written.hash));
          snapshotBytes = snapshot.written.length;
          snapshotId = '$timestamp:$snapshotBytes:${orderedTokens.length}';
          snapshotTokens = orderedTokens.isEmpty || orderedTokens.last == orderedTokens.length - 1
              ? null
              : List<int>.of(orderedTokens);
          if (timestamp > lastTimestamp) lastTimestamp = timestamp;
          carry.clear();
          // The snapshot now holds every row, so a journal left by an earlier save is spent. A build
          // without the journal must never find a newer journal beside an older snapshot.
          fault('snapshot_renamed');
          await closeJournal();
          if (journalOnDisk) {
            try {
              if (await journalFile.exists()) await journalFile.delete();
              journalOnDisk = false;
            } on FileSystemException catch (_) {
              // It names the previous snapshot, so every reader ignores it; the next save retries.
            }
          }
          checkpointDue = false;
          _MirrorCommit? commit;
          hasPreviousMain = false;
          hasSnapshotBindings = false;
          if (publish && !backupIoFailed) {
            commit = (sync: takeMirrorSync(changed), isSnapshot: true, copyPreviousMain: copyPreviousMain);
            hasPreviousMain = true;
            hasSnapshotBindings = true;
          }
          events.send((
            id,
            null,
            commit,
            (
              kind: 'snapshot',
              micros: watch.elapsedMicroseconds,
              bytes: snapshotBytes,
              rows: changed.length + removed.length,
              total: rows.length
            )
          ));
        }
      } catch (error) {
        if (admitted) {
          carry
            ..addAll(changed.keys)
            ..addAll(removed);
        }
        hashCache = null;
        if (!journalMode) await closeJournal();
        events.send((id, error.toString(), null, null));
        continue;
      }
      // Never inside a commit: the reply above has left. A request that arrives meanwhile waits its turn.
      if (journal != null &&
          journalRecords >= checkpointNotBefore &&
          (checkpointDue || journalRecords >= journalMaxRecords || journalLength >= journalMaxBytes)) {
        final watch = Stopwatch()..start();
        try {
          final bytes = await checkpoint(changed);
          final WalIndexWrite write =
              (kind: 'checkpoint', micros: watch.elapsedMicroseconds, bytes: bytes, rows: 0, total: rows.length);
          events.send(write);
        } catch (_) {
          // The journal still holds every commit. Try again after more commits, not on each one.
          hashCache = null;
          checkpointNotBefore = journalRecords + 64;
        }
      }
    } finally {
      if (locked) await lock.release();
    }
  }
}
