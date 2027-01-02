// Synchronous `wal_index.sqlite` operations. They run off the UI isolate: a
// synchronous=FULL commit fsyncs, and that must never stall the UI isolate.
// `WalFileManager` sends them as [WalSqliteOp] data messages to one persistent
// worker ([walSqliteWorkerHandle]), which keeps one connection open; anywhere
// else each operation opens its own short-lived connection.
// omi-perf-allow comments below mark file I/O that only ever runs in those isolates.
import 'dart:convert';
import 'dart:io';

import 'package:omi/services/wals/custody_index.dart';
import 'package:omi/services/playback/local_conversation_audio.dart';
import 'wal_history_summary.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_cold_history.dart';
import 'package:omi/services/wals/wal_sqlite_store.dart';
import 'package:omi/utils/off_ui_isolate.dart';
import 'package:omi/utils/persistent_isolate.dart';
import 'package:omi/utils/wal_cleanup_worker.dart';
import 'package:omi/utils/wal_index_journal.dart';
import 'package:omi/utils/wal_index_row.dart';

String walSqlitePath(String documentsPath) => '$documentsPath/${WalSqliteStore.fileName}';

/// The JSON file name `PendantCustodyStore` uses for a device's checkpoint.
String pendantCustodyFileName(String deviceId) => 'custody_${deviceId.replaceAll(RegExp(r'[^a-zA-Z0-9_-]'), '_')}.json';

const pendantCustodyDirectoryName = 'pendant_ring_custody';
const pendantCustodyFileVersion = 1;

T withWalSqliteStore<T>(String path, T Function(WalSqliteStore store) use, {bool create = false}) {
  if (_workerConnection case final connection?) return connection.use(path, use, create: create);
  final store = WalSqliteStore.open(path, create: create);
  try {
    return use(store);
  } finally {
    store.dispose();
  }
}

// Set only on the persistent SQLite worker isolate (each isolate has its own
// copy of this variable): there the connection stays open between messages.
_WorkerConnection? _workerConnection;

/// The worker's one open connection. Opening costs a dozen PRAGMA and schema
/// statements; a commit is a few rows. It is reopened when [path] changes,
/// when the file is gone (a deleted store must fail like a fresh open would,
/// never be written through a stale handle) and after any error.
class _WorkerConnection {
  _WorkerConnection({this.readOnly = false});

  /// The cold-history reader: opened read-only, it never runs schema setup.
  final bool readOnly;
  String? _path;
  WalSqliteStore? _store;

  T use<T>(String path, T Function(WalSqliteStore store) use, {required bool create}) {
    var store = _store;
    // omi-perf-allow: sync-file-io -- runs on the wal_sqlite worker isolate.
    if (store == null || _path != path || !File(path).existsSync()) {
      close();
      store = readOnly ? WalSqliteStore.openReader(path) : WalSqliteStore.open(path, create: create);
      _store = store;
      _path = path;
    }
    try {
      return use(store);
    } catch (_) {
      close();
      rethrow;
    }
  }

  void close() {
    final store = _store;
    _store = null;
    _path = null;
    store?.dispose();
  }
}

/// The jobs [walSqliteWorkerHandle] runs. A message is `[op.index, path,
/// ...arguments]`, every element a String, num, bool, null, or a List or Map of
/// those: never a closure, and never more than the rows the job touches.
enum WalSqliteOp {
  authority,
  authorityState,
  relinquish,
  import,
  projections,
  basenames,
  retainedCopies,
  retentionFence,
  cleanupPlan,
  cleanupBatch,
  cleanupLengths,
  commit,
  replaceAll,
  ownerStamp,
  // Read-only cold-history ops: WalFileManager runs these on its second
  // (reader) worker, so a long history summary never delays a commit.
  coldRows,
  read,
  batchJournals,
  coldSummary,
  coldPage,
  coldTotals,
  coldPlayback,
  coldReferences,
  fileKnown,
  singleOwner,
  reservedFiles,
  storageAudioFrom;

  bool get readOnly => index >= coldRows.index;
}

/// [PersistentIsolateHandler] of the SQLite reader isolate: [WalSqliteOp.readOnly]
/// ops only, on a read-only connection.
Object? walSqliteReaderHandle(Object? message) {
  final connection = _workerConnection ??= _WorkerConnection(readOnly: true);
  if (message is List && !WalSqliteOp.values[message[0] as int].readOnly) {
    throw StateError('wal_sqlite_read: ${WalSqliteOp.values[message[0] as int].name} writes');
  }
  if (!connection.readOnly) throw StateError('wal_sqlite_read: writer connection');
  return walSqliteWorkerHandle(message);
}

/// [PersistentIsolateHandler] of the SQLite worker isolate.
Object? walSqliteWorkerHandle(Object? message) {
  final connection = _workerConnection ??= _WorkerConnection();
  if (message == PersistentIsolate.stop) {
    connection.close();
    return null;
  }
  final m = message as List<Object?>;
  final path = m[1] as String;
  switch (WalSqliteOp.values[m[0] as int]) {
    case WalSqliteOp.authority:
      return walSqliteAuthoritativeSync(path);
    case WalSqliteOp.authorityState:
      return walSqliteAuthorityStateSync(path);
    case WalSqliteOp.relinquish:
      return walSqliteRelinquishSync(path);
    case WalSqliteOp.import:
      return walSqliteImportSync(path, _rows(m[2]));
    case WalSqliteOp.projections:
      return walSqliteProjectionsSync(path);
    case WalSqliteOp.basenames:
      return walSqliteReferencedBasenamesSync(path, exceptOwners: (m[2] as List<Object?>).cast<String>().toSet());
    case WalSqliteOp.read:
      return walSqliteReadSync(path,
          custody: m[2] as bool,
          skipUnreadable: !(m[2] as bool),
          warmTerminal: m[3] as int?,
          part: m.length < 5
              ? null
              : (after: m[4] as WalRowPlace?, coldBefore: m[5] as int?, token: m[6] as int, limit: m[7] as int));
    case WalSqliteOp.retainedCopies:
      return withWalSqliteStore(
          path,
          (store) => store.snapshot(() {
                if (!store.authoritative) throw WalSqliteNotAuthoritative();
                return (generation: store.generation, rows: store.retainedCopies(m[2] as int));
              }));
    case WalSqliteOp.cleanupPlan:
      return planWalCleanup(path, _strings(m[2]), _strings(m[3]), _strings(m[4]), m[5] as bool);
    case WalSqliteOp.cleanupBatch:
      return runWalCleanup(path, m[2] as int, m[3] as List<List<Object?>>, m[4] as Map<String, int>, m[5] as bool);
    case WalSqliteOp.cleanupLengths:
      return walCleanupLengths(m[2] as List<String?>, m[3] as bool);
    case WalSqliteOp.retentionFence:
      return withWalSqliteStore(path, (store) => store.authoritative && store.generation == m[2] as int);
    case WalSqliteOp.commit:
      return walSqliteCommitSync(path, m[2] as List<Object?>, _rows(m[3]),
          expectedGeneration: m[4] as int?, rebased: m[5] as bool);
    case WalSqliteOp.replaceAll:
      final coldBefore = m[4] as int?;
      return withWalSqliteStore(
          path,
          (store) => coldBefore == null
              ? store.replaceAll(_rows(m[2]), requireAuthority: m[3] as bool)
              : store.replaceWarm(_rows(m[2]), coldBefore, requireAuthority: m[3] as bool));
    case WalSqliteOp.ownerStamp:
      return withWalSqliteStore(
          path, (store) => store.stampOwnerlessCold(m[2] as int?, m[3] as String, exclude: _strings(m[4]).toSet()));
    case WalSqliteOp.batchJournals:
      return walBatchJournals(m[2] as String);
    case WalSqliteOp.coldRows:
      return _coldRows(path, m);
    case WalSqliteOp.coldPage:
      final read = _coldRows(path, m);
      return WalColdPage(read.rows.map((e) => e.$2).where((wal) => !walNeedsBatchOwner(wal)),
          next: read.scanned >= (m[5] as int) ? read.last : null);
    case WalSqliteOp.coldTotals:
    case WalSqliteOp.coldPlayback:
      return _coldView(path, m);
    case WalSqliteOp.coldSummary:
      // The one function argument: a top-level summary (no captured context),
      // because its grouping rules live in the app layer, not here.
      final summarize = m[8] as Object? Function(List<Wal>);
      return summarize([for (final (_, wal) in _coldRows(path, m).rows) wal]);
    case WalSqliteOp.coldReferences:
      return withWalSqliteStore(
          path,
          (store) => store.coldFileReferences(m[2] as int, _strings(m[3]).toSet(),
              exclude: _strings(m[4]), foldCase: m[5] as bool));
    case WalSqliteOp.singleOwner:
      return withWalSqliteStore(path, (store) => store.authoritative && store.onlyRecordingOwner(m[2] as String));
    case WalSqliteOp.fileKnown:
      return withWalSqliteStore(path, (store) => _strings(m[2]).any((name) => store.namesFile(name)));
    case WalSqliteOp.reservedFiles:
      return withWalSqliteStore(path, (store) => store.snapshot(() => store.reservedFiles));
    case WalSqliteOp.storageAudioFrom:
      return withWalSqliteStore(path, (store) => store.snapshot(() => store.hasStorageAudioFrom(m[2] as String)));
  }
}

List<Map<String, dynamic>> _rows(Object? rows) => (rows as List<Object?>).cast<Map<String, dynamic>>();

List<String> _strings(Object? values) => (values as List<Object?>).cast<String>();

/// `[op, path, coldBefore, where, args, limit, exclude, dropOwnerless]`.
WalColdRead _coldRows(String path, List<Object?> m) =>
    walColdRowsWhereSync(path, m[2] as int, m[3] as String, m[4] as List<Object?>, m[5] as int?, _strings(m[6]),
        dropOwnerless: m[7] as bool);

/// Stream one snapshot on the read-only worker. Only accepted playback rows
/// cross the isolate boundary. Totals never build row keys or retain WALs.
Object _coldView(String path, List<Object?> m) {
  final playback = m[0] == WalSqliteOp.coldPlayback.index;
  Object project(Iterable<(String, Map<String, dynamic>)> raw) {
    Iterable<(String, Wal)> decoded() sync* {
      for (final (key, row) in raw) {
        final wal = decodeColdRow(row, dropOwnerless: m[7] as bool);
        if (wal != null) yield (key, wal);
      }
    }

    if (!playback) return countColdHistory(decoded().map((entry) => entry.$2));
    final owner = m[8] as String, id = m[9] as String;
    final start = m[10] as double, end = m[11] as double;
    final rows = <Wal>[];
    for (final (key, wal) in decoded()) {
      if (!LocalConversationAudio.isCandidate(wal, owner, id, start, end)) continue;
      rows.add(wal);
      if (rows.length == walColdHistoryPageSize) {
        return WalColdPage(rows, next: (timerStart: wal.timerStart, rowKey: key));
      }
    }
    return WalColdPage(rows, next: null);
  }

  return withWalSqliteStore(
      path,
      (store) => store.snapshot(() => store.withPayloads(project,
          coldBefore: m[2] as int,
          where: m[3] as String,
          args: m[4] as List<Object?>,
          exclude: _strings(m[6]),
          keys: playback)));
}

/// The commit message's changed rows, as `[row, original]` pairs.
List<List<Map<String, dynamic>?>> walSqliteChangePairs(Iterable<WalSqliteChange> changes) => [
      for (final change in changes) [change.row, change.original]
    ];

/// Applies one ledger delta in a single synchronous=FULL transaction.
/// [changePairs] comes from [walSqliteChangePairs].
WalSqliteCommit walSqliteCommitSync(String path, List<Object?> changePairs, List<Map<String, dynamic>> removals,
        {required int? expectedGeneration, required bool rebased}) =>
    withWalSqliteStore(
      path,
      (store) => store.applyDelta(
        changed: [
          for (final pair in changePairs.cast<List<Object?>>())
            (row: pair[0] as Map<String, dynamic>, original: pair[1] as Map<String, dynamic>?),
        ],
        removedOriginals: removals,
        expectedGeneration: expectedGeneration,
        rebased: rebased,
        requireAuthority: true,
      ),
    );

typedef WalSqliteRead = ({int generation, Object value, int skipped, int? coldBefore, WalRowPlace? next});
typedef WalSqlitePart = ({WalRowPlace? after, int? coldBefore, int token, int limit});

/// Every row's JSON brings its own copy of the account, the device and the recording it belongs to.
Map<String, dynamic> _shareStrings(Map<String, dynamic> row, Map<String, String> shared) {
  for (final field in const [
    'owner_uid', 'device', 'device_model', 'live_device_id', 'conversation_id', 'recording_session_id', //
    'capture_root', 'batch_live_session', 'clock_run',
  ]) {
    final value = row[field];
    if (value is String) row[field] = shared[value] ??= value;
  }
  return row;
}

Object? _immutableJson(Object? value) {
  if (value is Map<String, dynamic>) {
    return Map<String, dynamic>.unmodifiable(value.map((key, item) => MapEntry(key, _immutableJson(item))));
  }
  if (value is List) return List<dynamic>.unmodifiable(value.map(_immutableJson));
  return value;
}

/// A standalone read never upgrades the schema. The worker reuses its read-only connection.
WalSqliteRead walSqliteReadSync(String path,
    {required bool custody, int? warmTerminal, WalSqlitePart? part, bool skipUnreadable = false}) {
  WalSqliteRead read(WalSqliteStore store) => store.snapshot(() {
        final boundary = part?.after != null
            ? part!.coldBefore
            : warmTerminal == null
                ? null
                : store.coldBefore(warmTerminal);
        return _readRows(store, path, custody, boundary, part, {}, skipUnreadable: skipUnreadable);
      });
  if (_workerConnection case final connection?) return connection.use(path, read, create: false);
  final store = WalSqliteStore.openReader(path);
  try {
    return read(store);
  } finally {
    store.dispose();
  }
}

WalSqliteRead _readRows(WalSqliteStore store, String path, bool custody, int? coldBefore, WalSqlitePart? part,
    Map<(String, String), Map<String, dynamic>> conversations,
    {required bool skipUnreadable}) {
  final wals = <Wal>[];
  var skipped = 0;
  final shared = <String, String>{};
  final next = store.visitRows((row, text) {
    // SQLite removes the first occurrence. For duplicate keys keep Dart's last value.
    // An ID alone cannot distinguish revisions or owners.
    if (text != null && !row.containsKey('on_device_conversation')) {
      final owner = row['owner_uid'];
      Map<String, dynamic> decode() => _immutableJson(jsonDecode(text)) as Map<String, dynamic>;
      row['on_device_conversation'] = owner is String && owner.trim().isNotEmpty && owner != 'legacy'
          ? conversations.putIfAbsent((owner, text), decode)
          : decode();
    }
    try {
      final wal = decodeWalIndexRow(_shareStrings(row, shared))
        ..loadedIndexToken = (part?.token ?? 0) + wals.length
        ..loadedIndexSource = path;
      if (coldBefore != null && wal.timerStart < coldBefore) walRowKey(wal);
      wals.add(wal);
    } catch (_) {
      skipped++;
    }
  },
      coldBefore: coldBefore,
      after: part?.after,
      limit: part?.limit,
      onPage: (_, __) => shared.clear(),
      onSkipped: skipUnreadable ? () => skipped++ : null);
  return (
    generation: store.generation,
    value: custody ? CustodyIndex(wals) : wals,
    skipped: skipped,
    coldBefore: coldBefore,
    next: next,
  );
}

/// A writer overtook the paged load. Pin one read-only snapshot so writers can
/// keep committing without invalidating another page. Run on a fresh isolate
/// so its final list transfers to the caller without a second full copy.
WalSqliteRead walSqlitePinnedLoad(String path, int warmTerminal, int limit, {void Function(int)? onPage}) {
  if (limit <= 0) throw ArgumentError.value(limit, 'limit');
  final store = WalSqliteStore.openReader(path);
  try {
    return store.snapshot(() {
      final generation = store.generation;
      final boundary = store.coldBefore(warmTerminal);
      final rows = <Wal>[];
      var skipped = 0;
      final conversations = <(String, String), Map<String, dynamic>>{};
      WalRowPlace? after;
      do {
        final part = _readRows(store, path, false, boundary,
            (after: after, coldBefore: boundary, token: rows.length, limit: limit), conversations,
            skipUnreadable: true);
        final page = part.value as List<Wal>;
        rows.addAll(page);
        skipped += part.skipped;
        after = part.next;
        onPage?.call(page.length);
      } while (after != null);
      return (generation: generation, value: rows, skipped: skipped, coldBefore: boundary, next: null);
    });
  } finally {
    store.dispose();
  }
}

/// True when [path] exists and holds the authoritative index.
/// Throws when [path] exists but cannot be opened or read so callers never
/// mistake a busy/unreadable SQLite store for a non-authoritative one.
bool walSqliteAuthoritativeSync(String path) {
  // omi-perf-allow: sync-file-io -- runs in a wal_sqlite isolate.
  if (!File(path).existsSync()) return false;
  return withWalSqliteStore(path, (store) => store.authoritative);
}

/// Three-valued authority probe used during error recovery:
/// - `true`: store exists and is authoritative;
/// - `false`: store does not exist, or exists and explicitly reports non-authoritative;
/// - `null`: store exists but could not be opened/read (fail closed — never treat as non-authoritative).
bool? walSqliteAuthorityStateSync(String path) {
  // omi-perf-allow: sync-file-io -- runs in a wal_sqlite isolate.
  if (!File(path).existsSync()) return false;
  try {
    return withWalSqliteStore(path, (store) => store.authoritative);
  } catch (_) {
    return null;
  }
}

/// One-shot import (see [WalSqliteStore.migrateFromJson]); false when the store
/// was already authoritative.
({bool imported, int rows, int generation}) walSqliteImportSync(String path, List<Map<String, dynamic>> rows) =>
    withWalSqliteStore(path, (store) {
      final imported = store.migrateFromJson(rows);
      return (imported: imported, rows: store.rowCount, generation: store.generation);
    }, create: true);

/// Writes the store back to the JSON files and hands authority back to them.
/// Everything happens inside one IMMEDIATE transaction: no engine can commit
/// between the export and the marker. A crash before the marker commits leaves
/// the store authoritative, and the next kill-switch launch writes again.
bool walSqliteRelinquishSync(String documentsPath, {int? nowMs}) {
  final path = walSqlitePath(documentsPath);
  // omi-perf-allow: sync-file-io -- runs in a wal_sqlite isolate.
  if (!File(path).existsSync()) return false;
  return withWalSqliteStore(path, (store) {
    return store.relinquish((rows, checkpoints) {
      final now = nowMs ?? DateTime.now().millisecondsSinceEpoch;
      final index = jsonEncode({'version': 1, 'timestamp': now, 'wals': rows});
      // Both generations hold the same rows, as after two serial JSON saves.
      for (final name in ['wals_backup.json', 'wals.json']) {
        _writeDurably('$documentsPath/$name', index);
      }
      // The journal names the JSON snapshot it extends; that snapshot is gone.
      final main = '$documentsPath/wals.json';
      for (final journal in [walIndexJournalPath(main), '${walIndexJournalPath(main)}.tmp']) {
        final file = File(journal);
        // omi-perf-allow: sync-file-io -- runs in a wal_sqlite isolate.
        if (file.existsSync()) file.deleteSync();
      }
      if (checkpoints.isEmpty) return;
      final directory = Directory('$documentsPath/$pendantCustodyDirectoryName');
      // omi-perf-allow: sync-file-io -- runs in a wal_sqlite isolate.
      directory.createSync(recursive: true);
      for (final entry in checkpoints.entries) {
        _writeDurably('${directory.path}/${pendantCustodyFileName(entry.key)}', jsonEncode(entry.value));
      }
    }, nowMs: nowMs);
  });
}

void _writeDurably(String target, String body) {
  final tmp = File('$target.tmp');
  // omi-perf-allow: sync-file-io -- runs in a wal_sqlite isolate.
  tmp.writeAsStringSync(body, flush: true);
  // omi-perf-allow: sync-file-io -- runs in a wal_sqlite isolate.
  tmp.renameSync(target);
}

/// The custody and receipt projection of one stored row, exactly as the JSON
/// index worker projects it.
WalRowProjection projectWalSqliteRow(Map<String, dynamic> row) {
  CustodyIndexRow? custody;
  try {
    custody = CustodyIndexRow.project(decodeWalIndexRow(row));
  } catch (_) {
    // An undecodable row grants no custody; its receipt binding stays unreadable.
  }
  return (custody: custody, receipt: LiveWalReceipt.retirementCandidate(row, readable: custody != null));
}

typedef WalSqliteProjections = ({int generation, List<String> keys, List<WalRowProjection> rows});

/// Every row's projection, read in one snapshot with the generation it reflects.
WalSqliteProjections walSqliteProjectionsSync(String path) => withWalSqliteStore(path, (store) {
      return store.snapshot(() {
        final keys = <String>[];
        final rows = <WalRowProjection>[];
        final blocked = store.reservedFiles;
        store.visitKeyedRows((key, row) {
          keys.add(key);
          rows.add(WalFileReservations.reserved(blocked, row['file_path'])
              ? (custody: null, receipt: null)
              : projectWalSqliteRow(row));
        });
        return (generation: store.generation, keys: keys, rows: rows);
      });
    });

/// Basenames every row names, as [LiveWalReceipt.indexedBasenames] reads them
/// from the JSON generations.
Set<String> walSqliteReferencedBasenamesSync(String path, {Set<String> exceptOwners = const {}}) =>
    withWalSqliteStore(path, (store) => store.snapshot(() => store.referencedBasenames(exceptOwners: exceptOwners)));

/// Result of a pendant checkpoint operation against the store: [handled] false
/// means the store is not authoritative and the caller uses the JSON file.
typedef WalSqliteCheckpointRead = ({bool handled, Map<String, dynamic>? payload});

/// Loads a device checkpoint. The first read of a device without a row imports
/// its JSON file (left on disk as the rollback copy); a row always wins over it.
WalSqliteCheckpointRead walSqliteLoadCheckpointSync(String documentsPath, String deviceId) {
  final path = walSqlitePath(documentsPath);
  if (!walSqliteAuthoritativeSync(path)) return (handled: false, payload: null);
  return withWalSqliteStore(path, (store) {
    return store.transaction(() {
      if (!store.authoritative) return (handled: false, payload: null);
      final stored = store.custodyCheckpoint(deviceId);
      if (stored != null) return (handled: true, payload: stored);
      final file = File('$documentsPath/$pendantCustodyDirectoryName/${pendantCustodyFileName(deviceId)}');
      Map<String, dynamic>? imported;
      try {
        // omi-perf-allow: sync-file-io -- runs in a wal_sqlite isolate.
        if (file.existsSync()) {
          // omi-perf-allow: sync-file-io -- runs in a wal_sqlite isolate.
          final decoded = jsonDecode(file.readAsStringSync());
          if (decoded is Map<String, dynamic>) imported = decoded;
        }
      } catch (_) {
        // An unreadable legacy file is no checkpoint, as in the JSON store.
      }
      if (imported != null) {
        final version = imported['version'];
        store.importCustodyCheckpoint(deviceId, version is int ? version : 0, imported);
      }
      return (handled: true, payload: imported);
    });
  });
}

/// Saves a device checkpoint; false when the caller must use the JSON file.
bool walSqliteSaveCheckpointSync(String documentsPath, String deviceId, Map<String, dynamic> payload) {
  final path = walSqlitePath(documentsPath);
  if (!walSqliteAuthoritativeSync(path)) return false;
  return withWalSqliteStore(path, (store) {
    return store.transaction(() {
      if (!store.authoritative) return false;
      store.putCustodyCheckpoint(deviceId, pendantCustodyFileVersion, payload);
      return true;
    });
  });
}

/// Deletes a device checkpoint. The JSON copy goes too, so a later first read
/// cannot import a checkpoint the store already deleted.
bool walSqliteDeleteCheckpointSync(String documentsPath, String deviceId) {
  final path = walSqlitePath(documentsPath);
  if (!walSqliteAuthoritativeSync(path)) return false;
  return withWalSqliteStore(path, (store) {
    return store.transaction(() {
      if (!store.authoritative) return false;
      final file = File('$documentsPath/$pendantCustodyDirectoryName/${pendantCustodyFileName(deviceId)}');
      // omi-perf-allow: sync-file-io -- runs in a wal_sqlite isolate.
      if (file.existsSync()) file.deleteSync();
      store.deleteCustodyCheckpoint(deviceId);
      return true;
    });
  });
}

// PendantCustodyStore entry points. [directory] is its pendant_ring_custody
// folder; the store sits in the documents folder above it. While the store is
// authoritative a save is one FULL-sync row write off the UI isolate instead of
// a temp-file rewrite; otherwise these answer null/false and the JSON file
// stays the checkpoint. A missing store costs one stat, no isolate.
Future<T?> _pendantCheckpointSqlite<T>(Directory directory, T? Function(String documents) run, String debugName) async {
  final segments = directory.uri.pathSegments.where((s) => s.isNotEmpty);
  if (segments.isEmpty || segments.last != pendantCustodyDirectoryName) return null;
  final documents = directory.parent.path;
  if (!await File(walSqlitePath(documents)).exists()) return null;
  return offUiIsolate(() => run(documents), size: 1, threshold: 0, debugName: debugName);
}

/// Null: use the JSON file. Otherwise the stored (or just imported) payload.
Future<({Map<String, dynamic>? payload})?> loadPendantCheckpointFromSqlite(Directory directory, String deviceId) =>
    _pendantCheckpointSqlite(directory, (documents) {
      final read = walSqliteLoadCheckpointSync(documents, deviceId);
      return read.handled ? (payload: read.payload) : null;
    }, 'pendant_custody_sqlite_load');

Future<bool> savePendantCheckpointToSqlite(Directory directory, String deviceId, Map<String, dynamic> body) async =>
    await _pendantCheckpointSqlite(directory, (documents) => walSqliteSaveCheckpointSync(documents, deviceId, body),
        'pendant_custody_sqlite_save') ==
    true;

Future<bool> deletePendantCheckpointFromSqlite(Directory directory, String deviceId) async =>
    await _pendantCheckpointSqlite(directory, (documents) => walSqliteDeleteCheckpointSync(documents, deviceId),
        'pendant_custody_sqlite_delete') ==
    true;
