import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:isolate';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';

import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/custody_index.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'wal_index_journal.dart';
import 'wal_index_row.dart';
import 'wal_index_save_meter.dart';

typedef WorkerIndexCommit = ({CustodyIndex? custody, RetirementBindings main, RetirementBindings? backup});

/// What one index write did. [kind]: `snapshot` (the whole file, as always before the journal), `append` (one
/// journal record), `adopt` (a journal started for the snapshot on disk, with its first record) or `checkpoint`
/// (snapshot written and a new journal started). No names or row content.
typedef WalIndexWrite = ({String kind, int micros, int bytes, int rows, int total});

typedef _WorkerArgs = ({
  String path,
  String? seedPath,
  String? seedStamp,
  SendPort events,
  SendPort? beforeWrite,
  bool publish,
  int journalMaxRecords,
  int journalMaxBytes,
  String? fault,
});
typedef _Projection = ({CustodyIndexRow? custody, RetirementCandidate? receipt});

const _encodedRowCacheBudget = 4 * 1024 * 1024;

// Allow two bytes per UTF-16 code unit plus a per-entry charge, including
// small rows whose strings would otherwise barely count against the budget.
int _encodedRowCacheCost(String encoded) => 2 * encoded.length + 64;

_Projection _projectEncodedRow(String encoded) {
  final row = jsonDecode(encoded);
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
      if (message is SendPort) {
        if (!_ready.isCompleted) _ready.complete(message);
      } else if (message is (int, String?, WorkerIndexCommit?, WalIndexWrite?)) {
        final (id, error, commit, write) = message;
        final pending = _pending.remove(id);
        final waited = _sentAt.remove(id);
        if (write != null) {
          lastSaveJournaled = write.kind != 'snapshot';
          WalIndexSaveMeter.record(write, waitMicros: waited?.elapsedMicroseconds);
        }
        if (error == null) {
          pending?.complete(commit);
        } else {
          WalIndexSaveMeter.failed('save', error, waitMicros: waited?.elapsedMicroseconds);
          pending?.completeError(FileSystemException('WAL index worker: $error'));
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
  late final Isolate _isolate;
  late final SendPort _port;
  FileSystemException? _failure;
  var _nextRequest = 0;

  bool get isDead => _failure != null;

  /// Whether the last acknowledged save went to the journal; only then can [project] answer.
  bool lastSaveJournaled = false;

  /// A journal past either cap is folded into a new snapshot after the commit that crossed it.
  static const defaultJournalMaxRecords = 2000;
  static const defaultJournalMaxBytes = 4 * 1024 * 1024;

  static Future<WalIndexWorker> start(
    String path, {
    bool seedFromDisk = false,
    bool publishProjections = false,
    String? seedPath,
    String? seedStamp,
    Future<void> Function(Future<WorkerIndexCommit?> Function())? serialize,
    SendPort? beforeWriteForTesting,
    int journalMaxRecords = defaultJournalMaxRecords,
    int journalMaxBytes = defaultJournalMaxBytes,
    String? faultForTesting,
  }) async {
    final worker = WalIndexWorker._(serialize);
    try {
      worker._isolate = await Isolate.spawn(
        _runIndexWorker,
        (
          path: path,
          seedPath: seedPath ?? (seedFromDisk ? path : null),
          seedStamp: seedStamp,
          events: worker._events.sendPort,
          beforeWrite: beforeWriteForTesting,
          publish: publishProjections,
          journalMaxRecords: journalMaxRecords,
          journalMaxBytes: journalMaxBytes,
          fault: faultForTesting,
        ),
        onExit: worker._events.sendPort,
        onError: worker._events.sendPort,
        errorsAreFatal: true,
        debugName: 'wal_index_owner',
      );
    } catch (_) {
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
  Future<void> apply(Map<int, Map<String, dynamic>> changed, List<int> removed, {bool journal = false}) async {
    final serialize = _serialize;
    if (serialize == null) {
      await _apply(changed, removed, journal);
    } else {
      await serialize(() => _apply(changed, removed, journal));
    }
  }

  Future<WorkerIndexCommit?> _apply(Map<int, Map<String, dynamic>> changed, List<int> removed, bool journal) async {
    if (_failure != null) throw _failure!;
    final id = _nextRequest++;
    final reply = Completer<WorkerIndexCommit?>();
    _pending[id] = reply;
    _sentAt[id] = Stopwatch()..start();
    _port.send((id, changed, removed, journal));
    return reply.future;
  }

  /// What the index holds after the last journal save, built from the rows the worker keeps in memory: the
  /// custody view of every committed row and the receipt bindings of the two snapshot files. A journal save
  /// does not send these with its reply, so a save costs the same whatever the index size; the few readers
  /// ask here instead of decoding the whole index from disk. Null when the worker cannot vouch for the disk.
  Future<WorkerIndexCommit?> project() {
    if (_failure != null) throw _failure!;
    final id = _nextRequest++;
    final reply = Completer<WorkerIndexCommit?>();
    _pending[id] = reply;
    _port.send(id);
    return reply.future;
  }

  /// Killing the isolate also fails outstanding replies via the exit listener.
  void close() => _isolate.kill(priority: Isolate.immediate);
}

void _runIndexWorker(_WorkerArgs args) async {
  final (
    :path,
    :seedPath,
    :seedStamp,
    :events,
    :beforeWrite,
    :publish,
    :journalMaxRecords,
    :journalMaxBytes,
    fault: faultSpec
  ) = args;
  final projected = <int, _Projection>{};
  RetirementBindings? previousMain;
  final requests = ReceivePort();
  final rows = <int, Map<String, dynamic>>{};
  // A snapshot write encodes every row. Reuse encoded rows within a fixed
  // budget and encode uncached rows only for the current save.
  final encodedRows = <int, String>{};
  var encodedRowCacheCost = 0;
  void removeEncodedRow(int token) {
    final encoded = encodedRows.remove(token);
    if (encoded != null) encodedRowCacheCost -= _encodedRowCacheCost(encoded);
  }

  String encodedRow(int token) {
    final cached = encodedRows[token];
    if (cached != null) return cached;
    final encoded = jsonEncode(rows[token]);
    final cost = _encodedRowCacheCost(encoded);
    if (encodedRowCacheCost + cost <= _encodedRowCacheBudget) {
      encodedRows[token] = encoded;
      encodedRowCacheCost += cost;
    }
    return encoded;
  }

  // Digest of the exact bytes this worker last wrote as the main index (jsonEncode
  // output, so valid JSON). A main still holding them needs no re-decode before
  // backup. A digest, not a copy: the index can be tens of megabytes.
  Digest? written;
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
  // What the two snapshot files hold, for receipt retirement. They change only when a snapshot is written.
  RetirementBindings? snapshotBindings, backupBindings;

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

  // A worker that starts without a seed (an empty index, a rebuilt worker) must still know a journal is there,
  // or a whole-file save would leave it behind.
  try {
    journalOnDisk = await journalFile.exists();
  } on FileSystemException catch (_) {
    journalOnDisk = true;
  }
  if (seedPath != null) {
    try {
      final source = File(seedPath);
      // Journal first, snapshot second, as every reader. The loader assigned row tokens from this same pair.
      final seedJournal = readWalJournalSync(journalFile.path);
      // The raw bytes are dropped before the text is decoded: only their count is needed afterwards.
      final (text, byteLength) = await (() async {
        final bytes = await source.readAsBytes();
        return (utf8.decode(bytes), bytes.length);
      })();
      final decoded = jsonDecode(text) as Map<String, dynamic>;
      final image = overlayWalJournal(decoded, byteLength, seedJournal);
      // With a journal on either side, the loader's tokens are only right for the exact state it read.
      final stamp = walIndexImageStamp(image);
      if (seedStamp != null && stamp != seedStamp && !(stamp.endsWith('|-') && seedStamp.endsWith('|-'))) {
        throw const FileSystemException('index changed between its load and the worker seed');
      }
      final tokens = image.tokens;
      for (var i = 0; i < image.entries.length; i++) {
        rows[tokens == null ? i : tokens[i]] =
            Wal.fromJson(Map<String, dynamic>.from(image.entries[i] as Map)).toJson();
      }
      final scan = image.journal;
      journalOnDisk = journalOnDisk || scan != null;
      if (seedPath == path) {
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
            checkpointDue = journalRecords > 0;
          } on FileSystemException catch (_) {
            // Rows already include the journal; the next save writes the whole snapshot.
            await closeJournal();
            snapshotId = null;
          }
        }
      }
    } catch (error) {
      events.send('startup: $error');
      requests.close();
      return;
    }
  }

  Future<void> startJournal(String id, List<int>? tokens, {String? firstRecord}) async {
    await closeJournal();
    final tmp = File('${journalFile.path}.tmp');
    final handle = await tmp.open(mode: FileMode.write);
    var length = 0;
    try {
      final header = walJournalFrame(walJournalHeaderBody(id, tokens));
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
        changed[token] = encodedRow(token);
      } else {
        removed.add(token);
      }
    }
    return walJournalRecordBody(journalRecords + 1, changed, removed);
  }

  WorkerIndexCommit? journalCommit() {
    final main = snapshotBindings;
    if (!publish || main == null) return null;
    final orderedTokens = rows.keys.toList()..sort();
    final ordered = [for (final token in orderedTokens) projected[token] ??= _projectEncodedRow(encodedRow(token))];
    final custody =
        ordered.any((row) => row.custody == null) ? null : CustodyIndex.fromRows(ordered.map((row) => row.custody!));
    return (custody: custody, main: main, backup: backupBindings);
  }

  // The only place the journal writes the whole index. Each step leaves a loadable state: the old snapshot
  // with its journal, then the new snapshot beside a journal that names the old one (ignored), then the new
  // snapshot with its own empty journal, and last the backup, a copy of the new snapshot.
  Future<int> checkpoint() async {
    final orderedTokens = rows.keys.toList()..sort();
    final wals = [for (final token in orderedTokens) encodedRow(token)];
    var timestamp = DateTime.now().millisecondsSinceEpoch;
    if (timestamp <= lastTimestamp) timestamp = lastTimestamp + 1;
    lastTimestamp = timestamp;
    final bytes = utf8.encode('{"version":1,"timestamp":$timestamp,"wals":[${wals.join(',')}]}');
    final tmp = File('$path.tmp');
    fault('checkpoint_write');
    await tmp.writeAsBytes(bytes, flush: true);
    fault('checkpoint_tmp');
    written = null;
    previousMain = null;
    try {
      await tmp.rename(path);
    } catch (_) {
      snapshotId = null;
      await closeJournal();
      rethrow;
    }
    snapshotId = '$timestamp:${bytes.length}:${orderedTokens.length}';
    snapshotBytes = bytes.length;
    snapshotTokens = orderedTokens.isEmpty || orderedTokens.last == orderedTokens.length - 1 ? null : orderedTokens;
    carry.clear();
    checkpointDue = false;
    checkpointNotBefore = 0;
    snapshotBindings = null;
    await closeJournal();
    fault('checkpoint_renamed');
    try {
      await startJournal(snapshotId!, snapshotTokens);
    } on FileSystemException catch (_) {
      // The snapshot holds every row. The next commit starts the journal.
      await closeJournal();
    }
    fault('checkpoint_journal');
    var backedUp = false;
    try {
      final backupTmp = File('${backup.path}.tmp');
      fault('backup_write');
      await backupTmp.writeAsBytes(bytes, flush: true);
      fault('backup_tmp');
      await backupTmp.rename(backup.path);
      backedUp = true;
    } on FileSystemException catch (_) {
      // The previous backup stays; it names an older snapshot, so the journal is not applied to it.
    }
    if (publish) {
      final ordered = [
        for (final (index, token) in orderedTokens.indexed) projected[token] ??= _projectEncodedRow(wals[index])
      ];
      snapshotBindings = LiveWalReceipt.retirementBindings(ordered.map((row) => row.receipt));
      if (backedUp) backupBindings = snapshotBindings;
    }
    if (!backedUp) backupBindings = null;
    return bytes.length;
  }

  events.send(requests.sendPort);
  await for (final message in requests) {
    if (message is int) {
      WorkerIndexCommit? projection;
      try {
        if (journal != null && carry.isEmpty) projection = journalCommit();
      } catch (_) {
        // The caller reads the index from disk instead.
      }
      events.send((message, null, projection, null));
      continue;
    }
    final (id, changed, removed, journalMode) = message as (int, Map<int, Map<String, dynamic>>, List<int>, bool);
    final watch = Stopwatch()..start();
    // Keep admitted state on write failure: a later retry overwrites these same
    // tokens. No failed delta may silently vanish from a subsequent save.
    rows.addAll(changed);
    changed.keys.forEach(removeEncodedRow);
    changed.keys.forEach(projected.remove);
    for (final token in removed) {
      rows.remove(token);
      removeEncodedRow(token);
      projected.remove(token);
    }
    try {
      fault('request');
      if (beforeWrite != null) {
        final resume = ReceivePort();
        beforeWrite.send(resume.sendPort);
        await resume.first;
        resume.close();
      }
      if (journalMode) {
        final touched = {...changed.keys, ...removed, ...carry};
        var kind = 'append';
        var bytes = 0;
        var attached = journal;
        if (attached != null) {
          // Another writer (a second isolate, a full-snapshot save) replaced or grew the journal: stop
          // trusting the disk and write everything, as a snapshot save always has.
          var ours = false;
          try {
            ours = await journalFile.length() == journalLength && await file.length() == snapshotBytes;
          } on FileSystemException catch (_) {}
          if (!ours) {
            await closeJournal();
            snapshotId = null;
            attached = null;
          }
        } else if (snapshotId != null) {
          var ours = false;
          try {
            ours = await file.length() == snapshotBytes;
          } on FileSystemException catch (_) {}
          if (!ours) snapshotId = null;
        }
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
          bytes = await checkpoint();
        }
        carry.clear();
        // The first commit of a process is followed by one checkpoint, so replay stays short, both
        // snapshot files hold every committed row, and their bindings are known without re-reading them.
        if (journal != null && (publish && snapshotBindings == null)) checkpointDue = true;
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
        RetirementBindings? copiedBindings;
        var backupIoFailed = false;
        try {
          if (await file.exists()) {
            // Validate the very bytes that become the backup. Never expose a
            // foreign or unreadable source through the census-visible tmp path.
            final current = await file.readAsBytes();
            final ours = written != null && sha256.convert(current) == written;
            if (!ours) jsonDecode(utf8.decode(current));
            final tmp = File('${backup.path}.tmp');
            await tmp.writeAsBytes(current);
            await tmp.rename(backup.path);
            if (ours) copiedBindings = previousMain;
          }
        } on FileSystemException catch (_) {
          // Write main as before; re-establish both projections from disk.
          backupIoFailed = true;
        } on FormatException catch (_) {
          // Never replace a good backup with an unreadable main index.
        }
        // A live memory row can become durable after a later admitted disk row.
        // Tokens retain admission order; map insertion order would reorder ties
        // after restart and change the upload queue's stable tie-breaker.
        final orderedTokens = rows.keys.toList()..sort();
        // Byte-identical to jsonEncode({'version': 1, 'timestamp': ..., 'wals': [...]}).
        final wals = [for (final token in orderedTokens) encodedRow(token)];
        final timestamp = DateTime.now().millisecondsSinceEpoch;
        final content = '{"version":1,"timestamp":$timestamp,"wals":[${wals.join(',')}]}';
        final tmp = File('$path.tmp');
        written = null;
        // Until the rename is known to have happened, the snapshot on disk is not known.
        snapshotId = null;
        final bytes = utf8.encode(content);
        fault('snapshot_write');
        await tmp.writeAsBytes(bytes, flush: true);
        await tmp.rename(path);
        written = sha256.convert(bytes);
        snapshotId = '$timestamp:${bytes.length}:${orderedTokens.length}';
        snapshotBytes = bytes.length;
        snapshotTokens = orderedTokens.isEmpty || orderedTokens.last == orderedTokens.length - 1 ? null : orderedTokens;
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
        WorkerIndexCommit? commit;
        previousMain = null;
        snapshotBindings = null;
        backupBindings = null;
        if (publish && !backupIoFailed) {
          final ordered = [
            for (final (index, token) in orderedTokens.indexed) projected[token] ??= _projectEncodedRow(wals[index])
          ];
          final main = LiveWalReceipt.retirementBindings(ordered.map((row) => row.receipt));
          final custody = ordered.any((row) => row.custody == null)
              ? null
              : CustodyIndex.fromRows(ordered.map((row) => row.custody!));
          commit = (custody: custody, main: main, backup: copiedBindings);
          previousMain = main;
          snapshotBindings = main;
          backupBindings = copiedBindings;
        }
        events.send((
          id,
          null,
          commit,
          (
            kind: 'snapshot',
            micros: watch.elapsedMicroseconds,
            bytes: bytes.length,
            rows: changed.length + removed.length,
            total: rows.length
          )
        ));
      }
    } catch (error) {
      carry
        ..addAll(changed.keys)
        ..addAll(removed);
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
        final bytes = await checkpoint();
        final WalIndexWrite write =
            (kind: 'checkpoint', micros: watch.elapsedMicroseconds, bytes: bytes, rows: 0, total: rows.length);
        events.send(write);
      } catch (_) {
        // The journal still holds every commit. Try again after more commits, not on each one.
        checkpointNotBefore = journalRecords + 64;
      }
    }
  }
}
