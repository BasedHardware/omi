import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:isolate';
import 'dart:typed_data';

import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/custody_index.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'wal_index_row.dart';

typedef WorkerIndexCommit = ({CustodyIndex? custody, RetirementBindings main, RetirementBindings? backup});
typedef _Projection = ({CustodyIndexRow? custody, RetirementCandidate? receipt});

typedef _Written = ({int length, int hash});

/// Detects a main index changed by another writer (accidental, not adversarial)
/// in ~1% of the time a SHA-256 of the same tens of megabytes takes.
int _indexHash(Uint8List bytes) {
  final words = ByteData.sublistView(bytes);
  var h = 0xcbf29ce484222325 ^ bytes.length;
  final aligned = bytes.length & ~7;
  for (var i = 0; i < aligned; i += 8) {
    h = (h ^ words.getUint64(i, Endian.little)) * 0x100000001b3;
    h ^= h >>> 29;
  }
  for (var i = aligned; i < bytes.length; i++) {
    h = (h ^ bytes[i]) * 0x100000001b3;
  }
  return h;
}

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
      } else if (message is (int, String?, WorkerIndexCommit?)) {
        final (id, error, commit) = message;
        final pending = _pending.remove(id);
        if (error == null) {
          pending?.complete(commit);
        } else {
          pending?.completeError(FileSystemException('WAL index worker: $error'));
        }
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
  late final Isolate _isolate;
  late final SendPort _port;
  FileSystemException? _failure;
  var _nextRequest = 0;

  bool get isDead => _failure != null;

  static Future<WalIndexWorker> start(
    String path, {
    bool seedFromDisk = false,
    bool publishProjections = false,
    String? seedPath,
    Future<void> Function(Future<WorkerIndexCommit?> Function())? serialize,
    SendPort? beforeWriteForTesting,
  }) async {
    final worker = WalIndexWorker._(serialize);
    try {
      worker._isolate = await Isolate.spawn(
        _runIndexWorker,
        (
          path,
          seedPath ?? (seedFromDisk ? path : null),
          worker._events.sendPort,
          beforeWriteForTesting,
          publishProjections,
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

  void _fail(FileSystemException error) {
    if (_failure != null) return;
    _failure = error;
    if (!_ready.isCompleted) _ready.completeError(error);
    for (final reply in _pending.values) {
      reply.completeError(error);
    }
    _pending.clear();
    _events.close();
  }

  Future<void> apply(Map<int, Map<String, dynamic>> changed, List<int> removed) async {
    final serialize = _serialize;
    if (serialize == null) {
      await _apply(changed, removed);
    } else {
      await serialize(() => _apply(changed, removed));
    }
  }

  Future<WorkerIndexCommit?> _apply(Map<int, Map<String, dynamic>> changed, List<int> removed) async {
    if (_failure != null) throw _failure!;
    final id = _nextRequest++;
    final reply = Completer<WorkerIndexCommit?>();
    _pending[id] = reply;
    _port.send((id, changed, removed));
    return reply.future;
  }

  /// Killing the isolate also fails outstanding replies via the exit listener.
  void close() => _isolate.kill(priority: Isolate.immediate);
}

void _runIndexWorker((String, String?, SendPort, SendPort?, bool) args) async {
  final (path, seedPath, events, beforeWrite, publish) = args;
  final projected = <int, _Projection>{};
  RetirementBindings? previousMain;
  final requests = ReceivePort();
  final rows = <int, Map<String, dynamic>>{};
  // Each save rewrites the whole index. The backup step already reads the
  // previous main; when it still holds this worker's bytes, unchanged rows are
  // copied from it by offset and only changed rows are encoded. No row cache.
  var spans = <int, (int, int)>{};

  // Length and hash of the exact bytes this worker last wrote as the main index
  // (jsonEncode output, so valid JSON). A main still holding them needs no
  // re-decode before backup, and its row spans are valid for reuse.
  _Written? written;
  final file = File(path);
  final backup = File('${file.parent.path}/wals_backup.json');
  if (seedPath != null) {
    try {
      final source = File(seedPath);
      final decoded = jsonDecode(await source.readAsString()) as Map<String, dynamic>;
      final entries = decoded['wals'] as List;
      for (var i = 0; i < entries.length; i++) {
        rows[i] = Wal.fromJson(Map<String, dynamic>.from(entries[i] as Map)).toJson();
      }
    } catch (error) {
      events.send('startup: $error');
      requests.close();
      return;
    }
  }
  events.send(requests.sendPort);
  await for (final message in requests) {
    final (id, changed, removed) = message as (int, Map<int, Map<String, dynamic>>, List<int>);
    // Keep admitted state on write failure: a later retry overwrites these same
    // tokens. No failed delta may silently vanish from a subsequent save.
    rows.addAll(changed);
    changed.keys.forEach(spans.remove);
    changed.keys.forEach(projected.remove);
    for (final token in removed) {
      rows.remove(token);
      spans.remove(token);
      projected.remove(token);
    }
    try {
      if (beforeWrite != null) {
        final resume = ReceivePort();
        beforeWrite.send(resume.sendPort);
        await resume.first;
        resume.close();
      }
      // Best effort backup of the previous *durable* snapshot. Validation and
      // copying also stay on this isolate, including first save after restart.
      RetirementBindings? copiedBindings;
      var backupIoFailed = false;
      Uint8List? reusable;
      try {
        if (await file.exists()) {
          // Validate the very bytes that become the backup. Never expose a
          // foreign or unreadable source through the census-visible tmp path.
          final current = await file.readAsBytes();
          final last = written;
          final ours = last != null && current.length == last.length && _indexHash(current) == last.hash;
          if (!ours) jsonDecode(utf8.decode(current));
          if (ours) reusable = current;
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
      // Byte-identical to utf8(jsonEncode({'version': 1, 'timestamp': ..., 'wals': [...]})):
      // UTF-8 of a concatenation is the concatenation of each part's UTF-8.
      final out = BytesBuilder(copy: false)
        ..add(utf8.encode('{"version":1,"timestamp":${DateTime.now().millisecondsSinceEpoch},"wals":['));
      final nextSpans = <int, (int, int)>{};
      final source = reusable;
      for (final (index, token) in orderedTokens.indexed) {
        if (index > 0) out.addByte(0x2C); // ','
        final start = out.length;
        final span = source == null ? null : spans[token];
        out.add(
          source == null || span == null
              ? utf8.encode(jsonEncode(rows[token]))
              : Uint8List.sublistView(source, span.$1, span.$2),
        );
        nextSpans[token] = (start, out.length);
      }
      out.add(const [0x5D, 0x7D]); // ']}'
      final bytes = out.takeBytes();
      final tmp = File('$path.tmp');
      written = null;
      spans = {};
      await tmp.writeAsBytes(bytes, flush: true);
      await tmp.rename(path);
      written = (length: bytes.length, hash: _indexHash(bytes));
      spans = nextSpans;
      WorkerIndexCommit? commit;
      previousMain = null;
      if (publish && !backupIoFailed) {
        final ordered = [
          for (final token in orderedTokens)
            projected[token] ??= _projectEncodedRow(
              utf8.decode(Uint8List.sublistView(bytes, nextSpans[token]!.$1, nextSpans[token]!.$2)),
            ),
        ];
        final main = LiveWalReceipt.retirementBindings(ordered.map((row) => row.receipt));
        final custody = ordered.any((row) => row.custody == null)
            ? null
            : CustodyIndex.fromRows(ordered.map((row) => row.custody!));
        commit = (custody: custody, main: main, backup: copiedBindings);
        previousMain = main;
      }
      events.send((id, null, commit));
    } catch (error) {
      events.send((id, error.toString(), null));
    }
  }
}
