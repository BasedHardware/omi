import 'package:omi/services/wals/custody_index.dart';
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:isolate';

import 'package:flutter/foundation.dart';

import 'package:path_provider/path_provider.dart';
import 'package:pool/pool.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/mobile_batch_buffer.dart';
import 'package:omi/services/wals/wal_cold_history.dart';
import 'package:omi/services/wals/wal_history_summary.dart';
import 'package:omi/services/wals/wal_sqlite_index.dart';
import 'package:omi/services/wals/wal_sqlite_mode.dart';
import 'package:omi/services/wals/wal_sqlite_store.dart';
import 'package:omi/services/experiments/wal_sqlite_store_gate.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/off_ui_isolate.dart';
import 'package:omi/utils/persistent_isolate.dart';
import 'package:omi/utils/wal_cleanup_worker.dart';
import 'package:omi/utils/wal_index_journal.dart';
import 'package:omi/utils/wal_index_worker.dart';
import 'package:omi/utils/wal_index_row.dart';
import 'wal_index_lock.dart';
import 'wal_index_rebase.dart';
import '../services/wals/wal_index_inventory.dart';
import 'package:omi/utils/wal_index_save_meter.dart';
import 'package:omi/startup/boot_journal.dart';

part 'wal_history_reader.dart';

class WalFileManager {
  static const String _walFileName = 'wals.json';
  static const String _walBackupFileName = 'wals_backup.json';
  static const String _legacyPendingFilesKey = 'flash_page_pending_uploads';
  static const String _migrationCompletedKey = 'limitless_wal_migration_v1';

  static File? _walFile;
  static File? _walBackupFile;
  // Covers worker seeding/writes, legacy writes, and load-time quarantine/repair.
  // Both writers use the same main/backup temporary paths.
  static final _saveLock = Pool(1);
  static Timer? _liveWalReceiptRetirementTimer;
  static bool _liveWalReceiptRetirementRunning = false;
  static bool _liveWalReceiptRetirementRequested = false;

  @visibleForTesting
  static Duration liveWalReceiptMaintenanceDelay = const Duration(seconds: 30);

  static void _cancelLiveWalReceiptMaintenance() {
    _liveWalReceiptRetirementTimer?.cancel();
    _liveWalReceiptRetirementTimer = null;
    _liveWalReceiptRetirementRequested = false;
  }

  // Revokes per-read custody snapshots before any index mutation, including
  // worker writes and recovery. A stale row must never hide a corruption or
  // deletion recorded by another writer while the audio file still exists.
  static int _indexRevision = 0;
  static int get indexRevision => _indexRevision;

  static void _invalidateIndex() {
    _custody = null;
    _retirementBindings.clear();
    _projectionSource = null;
    _indexRevision++;
  }

  // The index worker whose last save was a journal append. It holds every committed row, so it can give the
  // custody view and the snapshot files' receipt bindings without the index being decoded from disk again.
  static WalIndexWorker? _projectionSource;

  // SQLite index (SCA-6336, SCA-7213). Set while wal_index.sqlite is the
  // authoritative index of the current documents directory: every reader and
  // writer below then uses it and never reads or rewrites the JSON generations.
  static String? _sqlitePath;
  static String? _indexStoreResolvedFor;
  static bool _followDiskAuthority = false;
  static Future<bool>? _sqliteStoreAllowed;
  static bool get sqliteIndexActive => _sqlitePath != null;

  // Working set (SCA-6336 PR 2). The last ledger load kept every non-resident
  // row that started before this boundary in SQLite only; null: nothing is cold.
  static int? _coldBefore;
  static int? get sqliteColdBefore => _sqlitePath == null ? null : _coldBefore;

  /// Terminal rows a ledger load keeps warm (tests shrink it).
  @visibleForTesting
  static int warmTerminalRows = walWarmTerminalRows;
  @visibleForTesting
  static String? get sqliteIndexPathForTesting => _sqlitePath;

  /// Forgets the resolved store so the next init resolves it again.
  @visibleForTesting
  static Future<void> resetIndexStoreForTesting() {
    _ownerStampFailed = false;
    failOwnerStampForTesting = false;
    _indexStoreResolvedFor = null;
    _sqlitePath = null;
    _sqliteStoreAllowed = null;
    _followDiskAuthority = false;
    _walFile = null;
    _walBackupFile = null;
    _observedVersion = null;
    _sqliteLastLoadGeneration = null;
    _coldBefore = null;
    _dropMirror();
    _invalidateIndex();
    return Future.wait([_sqliteWorker.dispose(), _sqliteReader.dispose()]);
  }

  // Custody and receipt projections of the SQLite rows. Seeded from one read,
  // then advanced by each of this engine's commits; any other engine's commit
  // (seen through the writer version or a generation gap) drops it.
  static WalProjectionMirror? _mirror;
  static final _mirrorTokens = <String, int>{};
  static var _mirrorNextToken = 0;
  static int? _mirrorGeneration;
  // The last load's generation, for a ledger whose load held no row to carry it (a fresh install).
  static int? _sqliteLastLoadGeneration;

  static void _dropMirror() {
    _mirror = null;
    _mirrorTokens.clear();
    _mirrorNextToken = 0;
    _mirrorGeneration = null;
  }

  // One long-lived isolate runs every SQLite job in order on one open
  // connection. Spawning an isolate per job (Isolate.run) cost 422x the SQLite
  // work and a third of all locked-screen CPU on a phone with ~7,000 WALs;
  // sending a closure instead deep-copied its captures (the delta, the seed
  // row, the ledger) and cost the same third. A job is now a small data
  // message: the op, the path and only the rows it touches.
  static final _sqliteWorker = PersistentIsolate('wal_sqlite', walSqliteWorkerHandle);
  // Cold-history reads (pages, the history summary over tens of thousands of
  // rows, reference counts) run on a second worker with its own read-only
  // connection, which never runs schema setup or writes metadata. In
  // WAL mode a reader never blocks a writer, so a ledger commit during capture
  // never queues behind a summary.
  static final _sqliteReader = PersistentIsolate('wal_sqlite_read', walSqliteReaderHandle);
  @visibleForTesting
  static PersistentIsolate get sqliteWorkerForTesting => _sqliteWorker;
  @visibleForTesting
  static PersistentIsolate get sqliteReaderForTesting => _sqliteReader;

  // Scope the final clock check to this ledger's asynchronous sweep. A purge
  // from another caller, even on the same writer, has no retention deadline.
  static final _retentionClock = Object();

  static Future<int> duringRetention(Future<int> Function() sweep, {required bool Function() clockValid}) =>
      runZoned(sweep, zoneValues: {_retentionClock: clockValid});

  /// The single entry point to the SQLite workers: [op] on [path] with plain-data
  /// [arguments] (see [WalSqliteOp]).
  static Future<T> _sqliteIsolate<T>(WalSqliteOp op, String path, [List<Object?> arguments = const []]) {
    final message = [op.index, path, ...arguments];
    final valid = op == WalSqliteOp.cleanupBatch ? Zone.current[_retentionClock] : null;
    if (valid is bool Function()) {
      return _sqliteWorker.request<T>(message, guard: (allowed: valid, otherwise: null as T));
    }
    return (op.readOnly ? _sqliteReader : _sqliteWorker).request<T>(message);
  }

  static Future<bool> _projectFromWorkerLocked() async {
    final worker = _projectionSource;
    if (worker == null || worker.isDead) return false;
    final revision = _indexRevision;
    try {
      final commit = await worker.project(callerHoldsLock: true);
      if (commit == null || revision != _indexRevision) return false;
      _installCommit(commit, revision);
      return true;
    } catch (_) {
      return false;
    }
  }

  static void _installCommit(WorkerIndexCommit commit, int revision) {
    final custody = commit.custody;
    if (custody != null) _custody = (revision: revision, index: custody);
    _retirementBindings[_walFile!.path] = commit.main;
    final backup = commit.backup;
    if (backup != null) _retirementBindings[_walBackupFile!.path] = backup;
  }

  static String? _observedVersion;

  // The local pool keeps request admission ordered. The filesystem lock also
  // fences other engines during repair, legacy snapshots and receipt deletion.
  static Future<T> _withIndex<T>(Future<T> Function() operation) => _saveLock.withResource(() async {
        if (_walFile == null) await _initLocked();
        final path = _walFile!.path;
        return withWalIndexLock(path, () async {
          final version = await readWalWriterVersion(path);
          if (version != _observedVersion) {
            _invalidateIndex();
            _dropMirror();
            _observedVersion = version;
          }
          return operation();
        });
      });

  /// Completes once every index operation queued so far has finished.
  @visibleForTesting
  static Future<void> indexIdleForTesting() => _saveLock.withResource(() async {});

  static Future<void> _markMutation() async {
    _observedVersion = await advanceWalWriterVersion(_walFile!.path);
  }

  /// [followDiskAuthority]: a headless engine never reads the kill switch; it
  /// uses wal_index.sqlite exactly when the foreground left it authoritative.
  static Future<void> init({bool followDiskAuthority = false}) =>
      _saveLock.withResource(() => _initLocked(followDiskAuthority: followDiskAuthority));

  static Future<void> _initLocked({bool? followDiskAuthority}) async {
    _cancelLiveWalReceiptMaintenance();
    _invalidateIndex();
    if (followDiskAuthority != null) _followDiskAuthority = followDiskAuthority;
    final directory = await getApplicationDocumentsDirectory();
    _walFile = File('${directory.path}/$_walFileName');
    _walBackupFile = File('${directory.path}/$_walBackupFileName');
    if (_indexStoreResolvedFor != directory.path) {
      _sqlitePath = null;
      _sqliteLastLoadGeneration = null;
      _coldBefore = null;
      _dropMirror();
      try {
        await _resolveIndexStore(directory.path);
        _indexStoreResolvedFor = directory.path;
      } catch (_) {
        _walFile = _walBackupFile = null;
        _indexStoreResolvedFor = null;
        rethrow;
      }
    }
  }

  /// Reads the kill switch once per process, and once more after start-up so a
  /// flip that analytics had not resolved yet applies at the next launch.
  static Future<bool> _readSqliteStoreGate() {
    unawaited(Future<void>.delayed(const Duration(minutes: 1), WalSqliteStoreGate.remember));
    return WalSqliteStoreGate.sqliteStoreAllowed();
  }

  static bool _reportedReadFailure = false;

  static void _reportMigration(WalIndexMigration event) {
    if (event.result == WalIndexMigrationResult.readFailed) {
      if (_reportedReadFailure) return;
      _reportedReadFailure = true;
    }
    try {
      const TypedEvents().emit(event);
    } catch (_) {
      // Analytics must never affect the choice of store.
    }
  }

  /// Decides, once per process and documents directory, which store is the
  /// index. Kill switch off (default): import the JSON index once (journal
  /// replay and backup fallback through the normal JSON reader), verified by
  /// row count, leaving every JSON file untouched. Kill switch on: write the
  /// store back to the JSON files before any JSON writer runs. Any failure
  /// leaves this launch on the JSON index, which nothing has changed.
  static Future<void> _resolveIndexStore(String documents) async {
    final path = walSqlitePath(documents);
    bool readingLegacy = false;
    int? sourceRows;
    try {
      if (_followDiskAuthority) {
        if (await _sqliteIsolate<bool>(WalSqliteOp.authority, path)) _sqlitePath = path;
        return;
      }
      final allowed = walSqliteStoreOverride ?? await (_sqliteStoreAllowed ??= _readSqliteStoreGate());
      await withWalIndexLock(_walFile!.path, () async {
        if (!allowed) {
          if (await File(path).exists() && await _sqliteIsolate<bool>(WalSqliteOp.relinquish, documents)) {
            await _markMutation();
            await BootJournal.instance.record('wal_sqlite_index', 'relinquished');
          }
          return;
        }
        if (!await _sqliteIsolate<bool>(WalSqliteOp.authority, path)) {
          readingLegacy = true;
          final legacy = await _readIndexed(_identity);
          readingLegacy = false;
          sourceRows = legacy.length;
          final rows = await offUiIsolate(() => [for (final wal in legacy) wal.toJson()],
              size: legacy.length, threshold: backgroundEncodeThreshold, debugName: 'wal_sqlite_import_encode');
          final imported =
              await _sqliteIsolate<({bool imported, int rows, int generation})>(WalSqliteOp.import, path, [rows]);
          _reportMigration(WalIndexMigration(
            result: imported.imported ? WalIndexMigrationResult.imported : WalIndexMigrationResult.adopted,
            beforeRows: sourceRows,
            afterRows: imported.rows,
          ));
          sourceRows = null;
          await _markMutation();
          Logger.debug('WalFileManager: SQLite index holds ${imported.rows} of ${rows.length} JSON rows');
          await BootJournal.instance.record('wal_sqlite_index', imported.imported ? 'imported' : 'adopted');
        }
        _sqlitePath = path;
      });
    } catch (error) {
      if (readingLegacy) {
        _reportMigration(const WalIndexMigration(result: WalIndexMigrationResult.readFailed));
        rethrow;
      }
      if (sourceRows != null) {
        _reportMigration(WalIndexMigration(result: WalIndexMigrationResult.importFailed, beforeRows: sourceRows));
      }
      // Never switch to JSON unless SQLite is proven non-authoritative:
      // - if relinquish rolled back, SQLite is still authoritative (`true`);
      // - if the existing store cannot be opened/read (`null`), authority is unknown
      //   and falling back to JSON could split writes onto stale `wals.json`.
      bool? authorityState;
      try {
        authorityState = await _sqliteIsolate<bool?>(WalSqliteOp.authorityState, path);
      } catch (_) {
        authorityState = null;
      }
      final keepSqlite = authorityState != false;
      _sqlitePath = keepSqlite ? path : null;
      Logger.debug(keepSqlite
          ? 'WalFileManager: SQLite store authority retained (${authorityState == true ? 'authoritative' : 'unreadable'}): $error'
          : 'WalFileManager: SQLite index unavailable, keeping the JSON index: $error');
      await BootJournal.instance.record('wal_sqlite_index', keepSqlite ? 'relinquish_failed' : 'failed');
    }
  }

  static Future<List<Wal>> loadWals() async {
    // A sign-out stamp needs the index slot: wait for it before taking the slot, never inside it.
    await _ownerStamp;
    // A sign-out whose stamp never committed: every ownerless row (warm, resident or cold) is the
    // outgoing account's. One transaction stamps them all, then the marker clears ([stampOwnerlessCold]).
    final pending = pendingOwnerStamp;
    if (pending.isNotEmpty) await stampOwnerlessCold(pending, everywhere: true);
    return _withIndex(_loadWals);
  }

  /// Custody must never mistake a replayed, unindexed journal for an index
  /// commit. This reader deliberately excludes journal discovery/repair.
  static Future<List<Wal>> loadIndexedWals() => _withIndex(_loadIndexedWals);

  /// Runs one immediate page during startup. Further pages are scheduled in
  /// the background, and normal index writes also request maintenance.
  static Future<void> retireCommittedLiveWalReceipts({
    void Function()? onDirectorySyncFailure,
  }) async {
    final hasMore = await _withIndex(
      () => _retireCommittedLiveWalReceiptsLocked(
        onDirectorySyncFailure: onDirectorySyncFailure,
      ),
    );
    if (hasMore) _continueLiveWalReceiptRetirement();
  }

  static Future<bool> _retireCommittedLiveWalReceiptsLocked({
    void Function()? onDirectorySyncFailure,
  }) async {
    final primary = _walFile;
    final backup = _walBackupFile;
    if (primary == null || backup == null) return false;
    final sqlite = _sqlitePath;
    if (sqlite != null) {
      // One store, committed with synchronous=FULL, stands for both JSON generations.
      final index = File(sqlite);
      return LiveWalReceipt.retireCommitted(
        index,
        index,
        onDirectorySyncFailure: onDirectorySyncFailure,
        loadBindings: (_) => _sqliteBindingsLocked(),
      );
    }
    return LiveWalReceipt.retireCommitted(
      primary,
      backup,
      onDirectorySyncFailure: onDirectorySyncFailure,
      loadBindings: _publishIndexProjections ? _retirementBindingsLocked : LiveWalReceipt.readIndexBindings,
    );
  }

  static void _scheduleLiveWalReceiptRetirement() {
    if (_liveWalReceiptRetirementRunning || _liveWalReceiptRetirementTimer != null) {
      _liveWalReceiptRetirementRequested = true;
      return;
    }
    _armLiveWalReceiptRetirement();
  }

  static void _continueLiveWalReceiptRetirement() {
    if (_liveWalReceiptRetirementRunning || _liveWalReceiptRetirementTimer != null) return;
    _armLiveWalReceiptRetirement();
  }

  static void _armLiveWalReceiptRetirement() {
    _liveWalReceiptRetirementTimer = Timer(liveWalReceiptMaintenanceDelay, () {
      _liveWalReceiptRetirementTimer = null;
      unawaited(_runScheduledLiveWalReceiptRetirement());
    });
  }

  static Future<void> _runScheduledLiveWalReceiptRetirement() async {
    if (_liveWalReceiptRetirementRunning) {
      _liveWalReceiptRetirementRequested = true;
      return;
    }
    _liveWalReceiptRetirementRunning = true;
    var hasMore = false;
    try {
      hasMore = await _withIndex(_retireCommittedLiveWalReceiptsLocked);
    } catch (_) {
      // A maintenance pass never changes the result of an index write.
    } finally {
      _liveWalReceiptRetirementRunning = false;
      if (hasMore) {
        _continueLiveWalReceiptRetirement();
      } else if (_liveWalReceiptRetirementRequested) {
        _liveWalReceiptRetirementRequested = false;
        _continueLiveWalReceiptRetirement();
      }
    }
  }

  @visibleForTesting
  static bool get liveWalReceiptMaintenanceScheduledForTesting => _liveWalReceiptRetirementTimer != null;

  @visibleForTesting
  static Future<void> runLiveWalReceiptMaintenanceForTesting() async {
    _liveWalReceiptRetirementTimer?.cancel();
    _liveWalReceiptRetirementTimer = null;
    await _runScheduledLiveWalReceiptRetirement();
  }

  @visibleForTesting
  static void cancelLiveWalReceiptMaintenanceForTesting() => _cancelLiveWalReceiptMaintenance();

  static Future<LiveWalReceiptPurgeResult> purgeUnindexedLiveWalReceipts({
    required Set<String> owners,
    required Set<String> reservedNames,
    required bool Function(String) mayDelete,
    LiveWalPurgeSnapshot? initialReferenceSnapshot,
    bool initialReferenceScanComplete = true,
    bool Function()? shouldContinue,
  }) async {
    if (owners.isEmpty) return (removed: 0, referenceScanIncomplete: false);
    if (!initialReferenceScanComplete) return (removed: 0, referenceScanIncomplete: true);
    File? primary;
    File? backup;
    await _withIndex(() async {
      primary = _walFile;
      backup = _walBackupFile;
    });
    if (primary == null || backup == null) return (removed: 0, referenceScanIncomplete: true);

    LiveWalPurgeSnapshot? referenceSnapshot = initialReferenceSnapshot;
    var snapshotAttempted = referenceSnapshot != null;
    var protectedNames = referenceSnapshot?.basenames ?? <String>{};
    if (referenceSnapshot != null && referenceSnapshot.documentsPath != primary!.parent.path) {
      return (removed: 0, referenceScanIncomplete: true);
    }
    var removed = 0;
    var referenceScanIncomplete = false;
    try {
      await for (final page in LiveWalReceipt.pendingReceiptPages(
        primary!.parent,
      )) {
        if (shouldContinue != null && !shouldContinue()) {
          referenceScanIncomplete = true;
          break;
        }
        if (!snapshotAttempted) {
          snapshotAttempted = true;
          await _withIndex(() async {
            try {
              referenceSnapshot = await _capturePurgeSnapshotLocked(primary!, backup!);
            } catch (_) {
              referenceSnapshot = null;
            }
          });
          if (referenceSnapshot == null || referenceSnapshot!.documentsPath != primary!.parent.path) {
            referenceScanIncomplete = true;
            break;
          }
          protectedNames = referenceSnapshot!.basenames;
        }
        final result = await _withIndex(() async {
          final snapshot = referenceSnapshot!;
          if (snapshot.refreshFailed) return (removed: 0, referenceScanIncomplete: true);
          if (snapshot.revision != _indexRevision) {
            try {
              final refreshed = await _capturePurgeSnapshotLocked(primary!, backup!);
              if (refreshed.revision != _indexRevision || refreshed.documentsPath != snapshot.documentsPath) {
                throw const FileSystemException(
                  'WAL purge reference refresh changed identity',
                );
              }
              snapshot
                ..basenames = refreshed.basenames
                ..revision = refreshed.revision;
            } catch (_) {
              snapshot.refreshFailed = true;
              return (removed: 0, referenceScanIncomplete: true);
            }
          }
          return LiveWalReceipt.purgeUnindexed(
            primary!,
            owners: owners,
            indexedNames: snapshot.basenames,
            reservedNames: reservedNames,
            mayDelete: mayDelete,
            entries: page,
            protectedNames: protectedNames,
          );
        });
        removed += result.removed;
        referenceScanIncomplete = referenceScanIncomplete || result.referenceScanIncomplete;
        if (result.referenceScanIncomplete) break;
        // Yield between small batches so WAL admission, capture and foreground
        // work continue while a large deleted-owner archive is drained.
        await Future<void>.delayed(const Duration(milliseconds: 10));
      }
    } catch (_) {
      referenceScanIncomplete = true;
    }
    return (removed: removed, referenceScanIncomplete: referenceScanIncomplete);
  }

  static Future<LiveWalPurgeSnapshot?> captureLiveWalPurgeSnapshot() => _withIndex(() async {
        final primary = _walFile;
        final backup = _walBackupFile;
        if (primary == null || backup == null) return null;
        try {
          return await _capturePurgeSnapshotLocked(primary, backup);
        } catch (_) {
          return null;
        }
      });

  static Future<({LiveWalPurgeSnapshot? snapshot, bool referenceScanIncomplete})>
      captureLiveWalPurgeSnapshotForPendingReceipts() => _withIndex(() async {
            final primary = _walFile;
            final backup = _walBackupFile;
            if (primary == null || backup == null) {
              return (snapshot: null, referenceScanIncomplete: true);
            }
            try {
              if (!await LiveWalReceipt.hasPendingReceiptEntries(primary.parent)) {
                return (snapshot: null, referenceScanIncomplete: false);
              }
              return (
                snapshot: await _capturePurgeSnapshotLocked(primary, backup),
                referenceScanIncomplete: false,
              );
            } catch (_) {
              return (snapshot: null, referenceScanIncomplete: true);
            }
          });

  static Future<bool> matchesPendingLiveWalPurge(
    File audio,
    Wal wal,
    LiveWalPurgeSnapshot snapshot,
  ) =>
      _saveLock.withResource(() async {
        final primary = _walFile;
        final backup = _walBackupFile;
        if (primary == null || backup == null || snapshot.documentsPath != primary.parent.path) {
          return false;
        }
        if (snapshot.refreshFailed) return false;
        if (snapshot.revision != _indexRevision) {
          try {
            final refreshed = await _capturePurgeSnapshotLocked(primary, backup);
            if (refreshed.revision != _indexRevision || refreshed.documentsPath != snapshot.documentsPath) return false;
            snapshot
              ..basenames = refreshed.basenames
              ..revision = refreshed.revision;
          } catch (_) {
            // A stale snapshot grants no deletion authority if refresh is incomplete.
            snapshot.refreshFailed = true;
            return false;
          }
        }
        if (snapshot.revision != _indexRevision) return false;
        return LiveWalReceipt.matchesPendingPurgeInSnapshot(audio, wal, snapshot);
      });

  static Future<int> purgeDeletedBatchJournals(
    Set<String> owners, {
    bool worker = false,
    required bool Function(String) mayDelete,
  }) =>
      _saveLock.withResource(() async {
        final primary = _walFile;
        final backup = _walBackupFile;
        if (primary == null || backup == null) return 0;
        try {
          final journals = worker
              ? await _sqliteIsolate<List<String>>(WalSqliteOp.batchJournals, _sqlitePath!, [primary.parent.path])
              : null;
          if (journals != null && journals.isEmpty) return 0;
          return await MobileBatchBuffer.purgeDeletedJournals(
            primary.parent,
            owners,
            journals: journals,
            mayDelete: mayDelete,
            protectedNames: () => _indexedBasenamesLocked(
              primary,
              backup,
              exceptOwners: owners,
            ),
          );
        } catch (error) {
          Logger.debug('Batch journal purge deferred: ${error.runtimeType}');
          return 0;
        }
      });

  static Future<LiveWalPurgeSnapshot> _capturePurgeSnapshotLocked(File primary, File backup) async {
    final revision = _indexRevision;
    if (_sqlitePath == null) return LiveWalReceipt.capturePurgeSnapshot(primary, backup, revision);
    return LiveWalPurgeSnapshot(await _indexedBasenamesLocked(primary, backup), revision, primary.parent.path);
  }

  /// Every basename an index row names. Only deletion paths read this, so with
  /// the SQLite index the JSON files still count too: a name only they hold
  /// (a backup row from before the import, a quarantined copy) can keep a file,
  /// never release one.
  static Future<Set<String>> _indexedBasenamesLocked(
    File primary,
    File backup, {
    Set<String> exceptOwners = const <String>{},
  }) async {
    final names = await LiveWalReceipt.indexedBasenames(primary, backup, exceptOwners: exceptOwners);
    final sqlite = _sqlitePath;
    if (sqlite == null) return names;
    return names..addAll(await _sqliteIsolate<Set<String>>(WalSqliteOp.basenames, sqlite, [exceptOwners.toList()]));
  }

  static Future<List<Wal>> _loadWals() async {
    if (_walFile == null) await _initLocked();
    final sqlite = _sqlitePath;
    if (sqlite == null) return MobileBatchBuffer.recover(_walFile!.parent, await _loadIndexedWals());
    // The ledger takes the working set; cold history stays in the store, where a
    // leftover batch journal still finds the row that names its audio.
    final indexed = await _readSqlite(sqlite, _identity, warmTerminal: warmTerminalRows);
    return MobileBatchBuffer.recover(_walFile!.parent, indexed,
        indexedElsewhere: (name) => _sqliteIsolate<bool>(WalSqliteOp.fileKnown, sqlite, [
              [name]
            ]));
  }

  // A sign-out's stamp of ownerless cold rows; loads and cold reads wait for it.
  static Future<void>? _ownerStamp;
  // The stamp failed: this process lists no ownerless cold row (see walColdRowsSync).
  static bool _ownerStampFailed = false;

  /// The uid of a sign-out whose stamp of every ownerless row has not committed yet.
  /// It survives sign-out and restarts: until the next load's stamp with it commits,
  /// loads stamp with it (never the signed-in uid), no account admits an ownerless
  /// row and cold reads list none.
  static const ownerStampPendingKey = SharedPreferencesUtil.ownerStampPendingKey;
  static String get pendingOwnerStamp => SharedPreferencesUtil().getString(ownerStampPendingKey);

  /// Fails the next owner stamps (tests: a stamp that cannot commit).
  @visibleForTesting
  static bool failOwnerStampForTesting = false;

  /// Stamps [uid] on ownerless cold rows outside [exclude] (the ledger's own rows),
  /// as sign-out stamps the rows the ledger holds ([WalSqliteStore.stampOwnerlessCold]).
  /// The next load and every cold read wait for it. [signOut] first records the
  /// outgoing uid ([ownerStampPendingKey]; an older pending one wins), so a stamp
  /// the process never finishes is completed with that uid by the next load.
  /// [everywhere] stamps warm and resident rows too, whatever the cold boundary;
  /// only that stamp clears the marker (the ledger's warm rows carry the outgoing
  /// uid in memory until its next save).
  static Future<void> stampOwnerlessCold(String uid,
      {Set<String> exclude = const {}, bool signOut = false, bool admissionPending = false, bool everywhere = false}) {
    final path = _sqlitePath, before = everywhere ? null : _coldBefore;
    // During a deferred import the outgoing account's rows may still be
    // unreadable. Preserve its identity until a complete load can stamp them.
    if (signOut && (path != null || admissionPending || _indexStoreResolvedFor == null) && uid != 'legacy') {
      final pending = pendingOwnerStamp;
      if (pending.isEmpty) {
        unawaited(SharedPreferencesUtil().saveString(ownerStampPendingKey, uid));
      } else {
        uid = pending;
      }
    }
    if (path == null || (before == null && !everywhere)) return Future.value();
    final previous = _ownerStamp;
    late final Future<void> stamp;
    stamp = _ownerStamp = () async {
      await previous;
      try {
        await _withIndex(() async {
          _invalidateIndex();
          if (failOwnerStampForTesting) throw const FileSystemException('injected owner stamp failure');
          final stamped = await _sqliteIsolate<int>(WalSqliteOp.ownerStamp, path, [before, uid, exclude.toList()]);
          if (stamped == 0) return;
          await _markMutation();
          _dropMirror();
          Logger.debug('WalFileManager: stamped $stamped ownerless cold rows at sign-out');
        });
        if (everywhere && pendingOwnerStamp == uid) await SharedPreferencesUtil().remove(ownerStampPendingKey);
      } catch (e) {
        _ownerStampFailed = true;
        Logger.debug('WalFileManager: ownerless cold rows not stamped: $e');
      } finally {
        if (identical(_ownerStamp, stamp)) _ownerStamp = null;
      }
    }();
    return stamp;
  }

  /// Inspect the authoritative index, including cold rows. Never fall back to
  /// a backup or silently repair a damaged snapshot for an ownership decision.
  static Future<bool> hasOnlyRecordingOwner(String uid) => _withIndex(() async {
        if (_ownerStampFailed || uid.isEmpty || uid == 'legacy') return false;
        final sqlite = _sqlitePath;
        if (sqlite != null) return _sqliteIsolate<bool>(WalSqliteOp.singleOwner, sqlite, [uid]);
        final result = await _readIndexFile(
            _walFile!.path, (rows) => rows.isNotEmpty && rows.every((row) => row.ownerUid == uid),
            includeBindings: false, strict: true);
        return result.repair == null && result.value;
      });

  /// Whether a stored row of any owner, cold history included, names [fileName].
  static Future<bool> fileIndexed(String fileName) {
    final sqlite = _sqlitePath;
    if (sqlite == null) return Future.value(false);
    return _sqliteIsolate<bool>(WalSqliteOp.fileKnown, sqlite, [
      [fileName]
    ]);
  }

  /// Recheck detached actions against the durable references, including cold rows.
  static Future<Set<String>> reservedFiles() async {
    final sqlite = _sqlitePath;
    if (sqlite == null) return const {};
    return _sqliteIsolate<Set<String>>(WalSqliteOp.reservedFiles, sqlite);
  }

  /// Whether a stored row of any owner holds sound that came from the storage of [device].
  static Future<bool> hasStorageAudioFrom(String device) => _withIndex(() async {
        final sqlite = _sqlitePath;
        if (sqlite != null) return _sqliteIsolate<bool>(WalSqliteOp.storageAudioFrom, sqlite, [device]);
        return (await _loadIndexedWals()).any((w) =>
            w.device.toUpperCase() == device.toUpperCase() &&
            (w.originalStorage == WalStorage.sdcard || w.downloadRingId != null));
      });

  /// Cold reads requested in this process (history, references, summaries).
  @visibleForTesting
  static int coldReadsForTesting = 0;

  /// Cold rows matching [query], newest first. Empty while nothing is cold.
  static Future<WalColdRead> readColdRows(WalColdQuery query, {Set<String> exclude = const {}}) async {
    await _ownerStamp;
    coldReadsForTesting++;
    final path = _sqlitePath, before = _coldBefore;
    if (path == null || before == null) return (rows: const <(String, Wal)>[], scanned: 0, last: null);
    return _sqliteIsolate<WalColdRead>(WalSqliteOp.coldRows, path, WalHistoryReader.arguments(before, query, exclude));
  }

  /// Runs after each cold reference read, before its caller sees it (tests change the cold set mid-read).
  @visibleForTesting
  static Future<void> Function()? afterColdReferenceRead;

  /// Cold rows naming each of [basenames] (keyed by [walStoredFileKey]), not counting [exclude].
  static Future<Map<String, int>> coldFileReferences(Set<String> basenames, {Set<String> exclude = const {}}) async {
    await _ownerStamp;
    coldReadsForTesting++;
    final path = _sqlitePath, before = _coldBefore;
    if (path == null || before == null || basenames.isEmpty) return const {};
    final counts = await _sqliteIsolate<Map<String, int>>(
        WalSqliteOp.coldReferences, path, [before, basenames.toList(), exclude.toList(), walStorageFoldsCase]);
    await afterColdReferenceRead?.call();
    return counts;
  }

  /// Runs [summarize] on the reader worker over every cold row matching [query].
  /// [summarize] must be a top-level or static function: it is sent, and a
  /// closure would copy everything it captures.
  static Future<T?> summarizeColdRows<T>(
    WalColdQuery query,
    T Function(List<Wal> rows) summarize, {
    Set<String> exclude = const {},
  }) async {
    await _ownerStamp;
    coldReadsForTesting++;
    final path = _sqlitePath, before = _coldBefore;
    if (path == null || before == null) return null;
    return _sqliteIsolate<T>(
        WalSqliteOp.coldSummary, path, [...WalHistoryReader.arguments(before, query, exclude), summarize]);
  }

  static List<Wal> _identity(List<Wal> rows) => rows;
  static Future<List<Wal>> _loadIndexedWals() => _readIndexed(_identity);

  static const _publishIndexProjections = bool.fromEnvironment(
    'OMI_WORKER_INDEX_PROJECTIONS',
    defaultValue: true,
  );
  static final _retirementBindings = <String, RetirementBindings>{};

  static Future<RetirementBindings> _sqliteBindingsLocked() async {
    final path = _sqlitePath!;
    final cached = _retirementBindings[path];
    if (cached != null) return cached;
    final revision = _indexRevision;
    final bindings = (await _sqliteMirrorLocked()).bindingsSnapshot();
    if (revision == _indexRevision) _retirementBindings[path] = bindings;
    return bindings;
  }

  static Future<WalProjectionMirror> _sqliteMirrorLocked() async {
    final existing = _mirror;
    if (existing != null) return existing;
    final path = _sqlitePath!;
    final seed = await _sqliteIsolate<WalSqliteProjections>(WalSqliteOp.projections, path);
    _dropMirror();
    final mirror = WalProjectionMirror()..reset(List<int>.generate(seed.keys.length, (i) => i), seed.rows);
    for (final (token, key) in seed.keys.indexed) {
      _mirrorTokens[key] = token;
    }
    _mirrorNextToken = seed.keys.length;
    _mirrorGeneration = seed.generation;
    return _mirror = mirror;
  }

  /// Advances the projections by exactly the rows a commit wrote, as the
  /// worker publishes them for a journal append.
  static void _applyCommitToMirror(WalSqliteCommit commit, int revision) {
    final mirror = _mirror;
    if (mirror == null) return;
    if (_mirrorGeneration != commit.generation - 1) {
      _dropMirror();
      return;
    }
    final upserted = <int, WalRowProjection>{
      for (final entry in commit.upserted.entries)
        _mirrorTokens[entry.key] ??= _mirrorNextToken++: projectWalSqliteRow(entry.value),
    };
    final removed = [
      for (final key in commit.removed)
        if (_mirrorTokens.remove(key) case final token?) token,
    ];
    mirror.applyDelta(upserted, removed);
    _mirrorGeneration = commit.generation;
    if (revision != _indexRevision) return;
    final custody = mirror.custodySnapshot();
    if (custody != null) _custody = (revision: revision, index: custody);
    _retirementBindings[_sqlitePath!] = mirror.bindingsSnapshot();
  }

  static Future<WalCleanupPlan> cleanupPlan(List<String> warm, List<String> shadow, List<String> targets) async {
    await _ownerStamp;
    final plan = await _sqliteIsolate<WalCleanupPlan>(
        WalSqliteOp.cleanupPlan, _sqlitePath!, [warm, shadow, targets, walStorageFoldsCase]);
    if (_coldBefore != null) await afterColdReferenceRead?.call();
    return plan;
  }

  static Future<WalCleanupResult?> cleanupBatch(int generation, List<List<Object?>> rows, Map<String, int> counts,
          {bool reclaim = false}) =>
      _sqliteIsolate(WalSqliteOp.cleanupBatch, _sqlitePath!, [generation, rows, counts, reclaim]);

  static Future<List<int?>> cleanupLengths(List<String?> paths, {required bool existenceOnly}) =>
      _sqliteIsolate(WalSqliteOp.cleanupLengths, _sqlitePath!, [paths, existenceOnly]);

  /// Select by confirmation time off the UI isolate. A second engine can
  /// invalidate the result while the caller yields between unlink batches.
  static Future<({int generation, List<Map<String, dynamic>> rows})> retainedCopies(int cutoff) async {
    return _sqliteIsolate(WalSqliteOp.retainedCopies, _sqlitePath!, [cutoff]);
  }

  /// Hold the same cross-engine lock as every ledger writer from the last
  /// generation check through the synchronous, bounded file unlinks.
  static Future<bool> withRetentionFence(int generation, void Function() unlink) => _withIndex(() async {
        final path = _sqlitePath;
        if (path == null || !await _sqliteIsolate<bool>(WalSqliteOp.retentionFence, path, [generation])) {
          return false;
        }
        unlink();
        return true;
      });

  /// Commits one ledger delta to wal_index.sqlite in a single synchronous=FULL
  /// transaction, off the UI isolate. [previous] is this ledger's last commit;
  /// before its first, the generation its rows were loaded at ([seed]) is the
  /// optimistic check. Once another engine has committed, every later commit
  /// rebases field by field, as the JSON writer does after a peer wrote.
  static Future<({int generation, bool rebased})?> commitSqliteDelta(
          WalIndexDelta delta, Wal? seed, ({int generation, bool rebased})? previous) =>
      _withIndex(() async {
        final path = _sqlitePath;
        if (path == null) throw WalSqliteNotAuthoritative();
        // Only these rows cross to the worker: never the delta, the seed or a closure over them.
        final changes = walSqliteChangePairs([
          for (final entry in delta.changed.entries) (row: entry.value, original: delta.original[entry.key]),
        ]);
        final removals = <Map<String, dynamic>>[
          for (final token in delta.removed)
            if (delta.original[token] case final original?) original,
        ];
        if (changes.isEmpty && removals.isEmpty) return previous;
        final expected =
            previous?.generation ?? (seed == null ? _sqliteLastLoadGeneration : seed.loadStamp?.generation);
        final rebased = previous?.rebased ?? false;
        _invalidateIndex();
        final revision = _indexRevision;
        final watch = Stopwatch()..start();
        final commit =
            await _sqliteIsolate<WalSqliteCommit>(WalSqliteOp.commit, path, [changes, removals, expected, rebased]);
        await _markMutation();
        _applyCommitToMirror(commit, revision);
        WalIndexSaveMeter.record((
          kind: 'sqlite',
          micros: watch.elapsedMicroseconds,
          bytes: 0,
          rows: changes.length + removals.length,
          total: commit.upserted.length,
        ));
        _scheduleLiveWalReceiptRetirement();
        final direct = !rebased && expected != null && commit.generation == expected + 1;
        return (generation: commit.generation, rebased: !direct);
      });

  static Future<RetirementBindings> _retirementBindingsLocked(File file) async {
    var cached = _retirementBindings[file.path];
    if (cached == null && await _projectFromWorkerLocked()) cached = _retirementBindings[file.path];
    if (cached != null) return cached;
    final revision = _indexRevision;
    RetirementBindings bindings;
    if (file.path == _walFile?.path) {
      // A cold retirement pass can also warm custody, but only its normal
      // reader may quarantine/repair. Invalid schemas have no bindings.
      try {
        final read = await _readIndexFile(
          file.path,
          CustodyIndex.new,
          includeBindings: true,
        );
        bindings = read.bindings!;
        if (read.repair == null && revision == _indexRevision) {
          _custody = (revision: revision, index: read.value);
        }
      } on FormatException catch (error) {
        if (error.message != 'invalid_schema') rethrow;
        bindings = {};
      }
    } else {
      bindings = await LiveWalReceipt.readIndexBindings(file);
    }
    if (_indexRevision == revision) _retirementBindings[file.path] = bindings;
    return bindings;
  }

  static ({int revision, CustodyIndex index})? _custody;
  @visibleForTesting
  static int custodyLoads = 0;

  static Future<({int revision, CustodyIndex index})> loadCustodyIndex() => _withIndex(() async {
        if (_walFile == null) await _initLocked();
        final revision = _indexRevision;
        var cached = _custody;
        if (cached == null && await _projectFromWorkerLocked()) cached = _custody;
        if (cached != null && cached.revision == revision) return cached;
        custodyLoads++;
        if (_sqlitePath != null) {
          // The projection mirror answers without decoding the index again;
          // a store holding an undecodable row falls back to a full read.
          final CustodyIndex index =
              (await _sqliteMirrorLocked()).custodySnapshot() ?? await _readIndexed(CustodyIndex.new);
          final result = (revision: revision, index: index);
          if (revision == _indexRevision) _custody = result;
          return result;
        }
        final index = await _readIndexed(CustodyIndex.new, includeBindings: _publishIndexProjections);
        final result = (revision: revision, index: index);
        if (revision == _indexRevision) {
          _custody = result;
          return result;
        }
        // This read may itself quarantine a source and return its readable rows.
        // Preserve that one read's authority without installing a cache entry.
        // An admitted save still has to acquire this lock and invalidate again.
        return (revision: _indexRevision, index: index);
      });

  static Future<T> _readIndexed<T>(
    T Function(List<Wal>) project, {
    bool includeBindings = false,
  }) async {
    if (_walFile == null) await _initLocked();
    final sqlite = _sqlitePath;
    if (sqlite != null) return _readSqlite(sqlite, project);
    final loaded = await _loadIndex(_walFile!, project, includeBindings: includeBindings);
    if (loaded != null) return loaded;
    final recovered = await _loadIndex(_walBackupFile!, project, includeBindings: includeBindings);
    if (recovered != null) return recovered;
    return project([]);
  }

  // Capture only sendable inputs in the isolate closure.
  static Future<({T value, List<Wal>? repair, RetirementBindings? bindings, String stamp})> _readIndexFile<T>(
      String path, T Function(List<Wal>) project,
      {required bool includeBindings, bool strict = false}) {
    indexReadsForTesting++;
    return offUiIsolate(() {
      // Journal first, snapshot second: see readWalJournalSync.
      final journal = readWalJournalSync(walIndexJournalPath(path));
      if (strict && journal?.torn == true) throw const FormatException('Incomplete recording index');
      // The raw bytes are dropped before the text is decoded: the length and fingerprint bind the journal to the same bytes.
      final (text, byteLength, fingerprint) = (() {
        // omi-perf-allow: sync-file-io -- runs inside wal_index_decode with a zero threshold.
        final bytes = File(path).readAsBytesSync();
        return (utf8.decode(bytes), bytes.length, walSnapshotFingerprint(bytes));
      })();
      final envelope = jsonDecode(text);
      if (envelope is! Map<String, dynamic> || envelope['wals'] is! List) {
        throw const FormatException('invalid_schema');
      }
      // A journal that names this snapshot holds the commits made since it was written. They are part of
      // the index whatever the experiment says now: a build with the journal off must fold it in, not skip it.
      final image = overlayWalJournal(envelope, byteLength, journal, fingerprint: fingerprint);
      final result = _decodeIndex(image.entries, image.tokens, path);
      // Bindings describe what this snapshot file itself holds; receipt retirement wants two such files.
      final entries = envelope['wals'] as List;
      final snapshotRowsRead = !result.invalid && image.appliedRecords == 0;
      final bindings = includeBindings
          ? LiveWalReceipt.retirementBindings(entries
              .map((entry) => LiveWalReceipt.retirementCandidate(entry, readable: snapshotRowsRead ? true : null)))
          : null;
      return (
        value: project(result.wals),
        repair: result.invalid ? result.wals : null,
        bindings: bindings,
        stamp: walIndexImageStamp(image, fingerprint)
      );
    }, size: 1, threshold: 0, debugName: 'wal_index_decode');
  }

  @visibleForTesting
  static int indexReadsForTesting = 0;

  /// Every SQLite row, decoded off the UI isolate with the generation it was
  /// read at. Tokens number the rows like a JSON snapshot's positions, so a
  /// fresh ledger adopts them without rewriting any row.
  /// [warmTerminal]: a ledger load. Only the working set is read (see
  /// [WalSqliteStore.coldBefore]) and its boundary becomes [sqliteColdBefore].
  static Future<T> _readSqlite<T>(String path, T Function(List<Wal>) project, {int? warmTerminal}) async {
    indexReadsForTesting++;
    // The worker decodes the rows and builds the working set's row keys; only the two projections
    // this file reads cross back.
    final custody = identical(project, CustodyIndex.new);
    assert(custody || identical(project, _identity), 'SQLite reads project to List<Wal> or CustodyIndex only');
    final read = warmTerminal == null
        ? await _sqliteIsolate<WalSqliteRead>(WalSqliteOp.read, path, [custody, null])
        : await _readLedgerParts(path, warmTerminal);
    if (warmTerminal != null) _coldBefore = read.coldBefore;
    if (read.skipped > 0) Logger.debug('WalFileManager: ${read.skipped} undecodable SQLite index rows left in place');
    final value = read.value as T;
    if (value is List<Wal>) {
      _sqliteLastLoadGeneration = read.generation;
      final source = (stamp: 'sqlite:${read.generation}', version: _observedVersion, generation: read.generation);
      for (final wal in value) {
        wal.loadStamp = source;
      }
    }
    return value;
  }

  /// Rows per part of a ledger load. Someone whose recordings never leave the phone can have a hundred
  /// thousand: read at once, their text, the decoded rows and the copy sent here are in memory together.
  @visibleForTesting
  static int ledgerPartRows = 2000;

  /// The normal load reuses the worker. On the first concurrent commit,
  /// discard those pages and finish in one snapshot, still in bounded parts.
  static Future<WalSqliteRead> _readLedgerParts(String path, int warmTerminal) async {
    final limit = ledgerPartRows;
    final rows = <Wal>[];
    WalSqliteRead? read;
    var skipped = 0;
    do {
      final part = await _sqliteIsolate<WalSqliteRead>(
          WalSqliteOp.read, path, [false, warmTerminal, read?.next, read?.coldBefore, rows.length, limit]);
      // A shared conversation must be decoded only once across page boundaries.
      // Keep that cache on the snapshot isolate, never on the UI or a persistent worker.
      final page = part.value as List<Wal>;
      if ((read != null && part.generation != read.generation) ||
          (part.next != null && page.any((wal) => wal.onDeviceConversation != null))) {
        rows.clear();
        return compute(_pinnedLoad, (path, warmTerminal, limit), debugLabel: 'wal_launch_snapshot');
      }
      read = part;
      skipped += part.skipped;
      rows.addAll(page);
    } while (read.next != null);
    return (generation: read.generation, value: rows, skipped: skipped, coldBefore: read.coldBefore, next: null);
  }

  // Only the path and page settings cross to the retry isolate.
  static WalSqliteRead _pinnedLoad((String, int, int) args) => walSqlitePinnedLoad(args.$1, args.$2, args.$3);

  static Future<T?> _loadIndex<T>(
    File file,
    T Function(List<Wal>) project, {
    required bool includeBindings,
  }) async {
    try {
      final revision = _indexRevision;
      final result = await _readIndexFile(
        file.path,
        project,
        includeBindings: includeBindings,
      );
      final bindings = result.bindings;
      if (bindings != null && revision == _indexRevision) _retirementBindings[file.path] = bindings;
      final value = result.value;
      if (value is List<Wal>) {
        final source = (stamp: result.stamp, version: _observedVersion, generation: null);
        for (final wal in value) {
          wal.loadStamp = source;
        }
      }
      final loaded = result.repair;
      if (loaded != null) {
        await _quarantineIndex(file, 'invalid_entry');
        if (identical(file, _walFile)) {
          try {
            await _saveWals(loaded);
          } catch (_) {
            // The archived source remains available for another recovery.
          }
        }
      }
      return result.value;
    } on PathNotFoundException catch (error) {
      if (error.path == file.path) return null;
      rethrow;
    } on FileSystemException {
      // A temporarily inaccessible snapshot or journal may hold unsent recordings.
      // Let admission retry instead of making a stale backup authoritative in SQLite.
      rethrow;
    } catch (error) {
      await _quarantineIndex(
        file,
        error is FormatException && error.message == 'invalid_schema' ? 'invalid_schema' : 'unreadable',
      );
      return null;
    }
  }

  /// [seedRow] is any row of the load the caller's tokens come from; the worker checks it seeds from that state.
  static Future<WalIndexWorker> createIndexWorker({
    bool seedFromDisk = false,
    bool recover = false,
    String? seedPath,
    Wal? seedRow,
    @visibleForTesting SendPort? beforeWriteForTesting,
  }) =>
      _saveLock.withResource(
        () async {
          if (_walFile == null) await _initLocked();
          final target = _walFile!.path;
          late final WalIndexWorker worker;
          return worker = await WalIndexWorker.start(target,
              recover: recover,
              publishProjections: _publishIndexProjections,
              seedFromDisk: seedFromDisk,
              seedPath: seedPath,
              seedStamp: seedRow?.loadStamp?.stamp,
              seedVersion: seedRow?.loadStamp?.version,
              journalMaxRecords: journalMaxRecordsForTesting ?? WalIndexWorker.defaultJournalMaxRecords,
              journalMaxBytes: journalMaxBytesForTesting ?? WalIndexWorker.defaultJournalMaxBytes,
              faultForTesting: indexWorkerFaultForTesting,
              beforeWriteForTesting: beforeWriteForTesting, serialize: (write) async {
            await _saveLock.withResource(() async {
              _invalidateIndex();
              final revision = _indexRevision;
              final commit = await write();
              _observedVersion = worker.lastWriteVersion;
              if (revision == _indexRevision && target == _walFile?.path) {
                if (commit != null) {
                  _installCommit(commit, revision);
                } else if (worker.lastSaveJournaled) {
                  _projectionSource = worker;
                }
              }
            });
            _scheduleLiveWalReceiptRetirement();
          });
        },
      );

  /// [tokens] is null when the rows carry their positions, as in every index without a journal.
  @visibleForTesting
  static int? journalMaxRecordsForTesting;
  @visibleForTesting
  static int? journalMaxBytesForTesting;
  @visibleForTesting
  static String? indexWorkerFaultForTesting;

  /// A whole-snapshot save holds every row, so a journal beside it is spent. It names the previous snapshot
  /// and every reader already ignores it; removing it keeps the folder as a build without the journal expects.
  static Future<void> _removeSpentJournal() async {
    final main = _walFile;
    if (main == null) return;
    try {
      final journal = File(walIndexJournalPath(main.path));
      if (await journal.exists()) await journal.delete();
    } on FileSystemException catch (e) {
      Logger.debug('WalFileManager: Failed to remove spent index journal: $e');
    }
  }

  static ({List<Wal> wals, bool invalid}) _decodeIndex(List<Object?> entries, List<int>? tokens, String path) {
    final loaded = <Wal>[];
    var invalid = false;
    for (final entry in entries) {
      try {
        loaded.add(decodeWalIndexRow(entry));
      } catch (_) {
        invalid = true;
      }
    }
    if (!invalid) {
      for (var i = 0; i < loaded.length; i++) {
        loaded[i].loadedIndexToken = tokens == null ? i : tokens[i];
        loaded[i].loadedIndexSource = path;
      }
    }
    return (wals: loaded, invalid: invalid);
  }

  @visibleForTesting
  static Future<void> Function(File file)? quarantineRenameForTesting;

  static Future<void> _quarantineIndex(File file, String reason) async {
    _invalidateIndex();
    try {
      if (await file.exists()) {
        await _markMutation();
        final rename = quarantineRenameForTesting;
        if (rename != null) {
          await rename(file);
        } else {
          await file.rename(
            '${walIndexQuarantinePrefix(file.path)}${DateTime.now().microsecondsSinceEpoch}',
          );
        }
      }
      await BootJournal.instance.record(
        'quarantine:${file.uri.pathSegments.last}',
        reason,
      );
    } catch (_) {
      await BootJournal.instance.record(
        'quarantine:${file.uri.pathSegments.last}',
        'rename_failed',
      );
    }
  }

  /// Indexes at or above this size are JSON-encoded on a background isolate.
  /// The index is rewritten whole on every save and grows with every recording
  /// a user keeps, so encoding it on the UI isolate stalls scrolling during
  /// sync. Small indexes stay inline: spawning costs more than it saves.
  @visibleForTesting
  static int backgroundEncodeThreshold = 200;

  /// The save queued behind the one in flight, if any. Every caller passes a
  /// full snapshot of the in-memory index, and the last snapshot written always
  /// wins on disk, so a newer request may replace a queued (not yet started)
  /// one: the final file is identical and the superseded caller resolves only
  /// after a write at least as new as its own. The newest superseded snapshot
  /// becomes the backup, exactly as if each save had been written in turn.
  static _QueuedSave? _queued;

  /// Length and modification time of the index as this process last wrote it.
  /// While the file still matches, it is known-valid JSON (we encoded it), so
  /// the backup can be copied without reading and decoding the whole index.
  static ({String path, int length, DateTime modified})? _lastWritten;

  static Future<bool> saveWals(List<Wal> wals) {
    _invalidateIndex();
    final queued = _queued;
    if (queued != null) {
      queued.superseded = queued.wals;
      queued.wals = wals;
      return queued.completer.future;
    }
    final save = _QueuedSave(wals);
    _queued = save;
    _withIndex(() {
      if (identical(_queued, save)) _queued = null;
      return _saveWals(save.wals, superseded: save.superseded);
    }).then(save.completer.complete, onError: save.completer.completeError);
    return save.completer.future;
  }

  /// The full-snapshot kill switch stays independent of the isolate writer.
  /// Once a peer has committed, the local inventory is incomplete even on
  /// later uncontended saves. Fold just its pending edits into durable history.
  static Future<({String version, bool rebased})> saveLedgerSnapshot(
          List<Wal> wals, WalIndexDelta delta, Wal? seed, ({String version, bool rebased})? previous) =>
      _withIndex(() async {
        final diverged =
            previous?.rebased == true || (previous?.version ?? seed?.loadStamp?.version) != _observedVersion;
        if (diverged) {
          final loaded = await _loadIndexedWals();
          final changed = delta.changed, removed = delta.removed, original = delta.original;
          final result = await offUiIsolate(() {
            final rows = <int, Map<String, dynamic>>{for (final (i, wal) in loaded.indexed) i: wal.toJson()};
            final rebased = WalIndexRebaser(rows).rebase(rows, changed, removed, original);
            rows.addAll(rebased.changed);
            for (final key in rebased.removed) {
              rows.remove(key);
            }
            return [for (final row in rows.values) Wal.fromJson(row)];
          }, size: loaded.length, threshold: backgroundEncodeThreshold, debugName: 'wal_snapshot_reconcile');
          await _saveWals(result);
        } else {
          await _saveWals(wals);
        }
        return (version: _observedVersion!, rebased: diverged);
      });

  static Future<bool> _saveWals(List<Wal> wals, {List<Wal>? superseded}) async {
    _invalidateIndex();
    if (_walFile == null) {
      await _initLocked();
    }

    if (_walFile == null) {
      Logger.debug('WAL file is null, cannot save');
      return false;
    }

    final sqlite = _sqlitePath;
    if (sqlite != null) {
      final watch = Stopwatch()..start();
      final rows = await offUiIsolate(() => [for (final wal in wals) wal.toJson()],
          size: wals.length, threshold: backgroundEncodeThreshold, debugName: 'wal_sqlite_snapshot_encode');
      // A ledger that loaded only its working set replaces only that: cold history is not in [wals].
      await _sqliteIsolate<int>(WalSqliteOp.replaceAll, sqlite, [rows, true, _coldBefore]);
      await _markMutation();
      _dropMirror();
      WalIndexSaveMeter.record(
          (kind: 'sqlite_full', micros: watch.elapsedMicroseconds, bytes: 0, rows: rows.length, total: rows.length));
      _scheduleLiveWalReceiptRetirement();
      return true;
    }

    await _markMutation();
    if (superseded != null && _walBackupFile != null) {
      // Serial saves would have left the newest superseded snapshot on disk as
      // the backup; write it there directly. Best effort, like _createBackup:
      // a backup failure must never block the index write.
      try {
        final backupTmp = File('${_walBackupFile!.path}.tmp');
        await backupTmp.writeAsString(
          await _encodeIndex(superseded),
          flush: true,
        );
        await backupTmp.rename(_walBackupFile!.path);
      } on FileSystemException catch (e) {
        Logger.debug('WalFileManager: Failed to write superseded backup: $e');
      }
    } else {
      await _createBackup();
    }

    final watch = Stopwatch()..start();
    final jsonString = await _encodeIndex(wals);
    final tmp = File('${_walFile!.path}.tmp');
    await tmp.writeAsString(jsonString, flush: true);
    await tmp.rename(_walFile!.path);
    await _recordWrite(_walFile!);
    await _removeSpentJournal();
    WalIndexSaveMeter.record((
      kind: 'full',
      micros: watch.elapsedMicroseconds,
      bytes: _lastWritten?.length ?? 0,
      rows: wals.length,
      total: wals.length
    ));

    Logger.debug('Successfully saved ${wals.length} WALs to file');
    _scheduleLiveWalReceiptRetirement();
    return true;
  }

  static Future<String> _encodeIndex(List<Wal> wals) {
    // Copy WAL objects into the worker before expanding them into thousands
    // of JSON maps. Encoding alone leaves that allocation work on the UI.
    return offUiIsolate(
      () {
        final jsonData = {
          'version': 1,
          'timestamp': DateTime.now().millisecondsSinceEpoch,
          'wals': wals.map((wal) => wal.toJson()).toList(),
        };
        return jsonEncode(jsonData);
      },
      size: wals.length,
      threshold: backgroundEncodeThreshold,
      debugName: 'wal_index_encode',
    );
  }

  static Future<void> _recordWrite(File file) async {
    try {
      final stat = await FileStat.stat(file.path);
      _lastWritten = (
        path: file.path,
        length: stat.size,
        modified: stat.modified,
      );
    } on FileSystemException {
      _lastWritten = null;
    }
  }

  static Future<void> _createBackup() async {
    try {
      final walFile = _walFile;
      final backupFile = _walBackupFile;
      if (walFile == null || backupFile == null) return;
      final stat = await FileStat.stat(walFile.path);
      if (stat.type == FileSystemEntityType.notFound) return;
      final last = _lastWritten;
      final unchangedSinceOurWrite =
          last != null && last.path == walFile.path && last.length == stat.size && last.modified == stat.modified;
      if (!unchangedSinceOurWrite) {
        // Written by an earlier process or changed under us: prove it parses
        // before it may replace the last good backup.
        final content = await walFile.readAsString();
        if (content.isEmpty) return;
        await offUiIsolate(
          () {
            jsonDecode(content);
            return true;
          },
          size: content.length,
          threshold: 0,
          debugName: 'wal_backup_validate',
        );
      }
      await walFile.copy(backupFile.path);
    } on FileSystemException catch (e) {
      Logger.debug('WalFileManager: Failed to create backup: $e');
    } on FormatException catch (e) {
      Logger.debug('WalFileManager: Not backing up unreadable WAL file: $e');
    }
  }

  static Future<bool> migrateFromPreferences(List<Wal> prefsWals) async {
    if (prefsWals.isEmpty) {
      Logger.debug('No WALs to migrate from preferences');
      return true;
    }

    final success = await saveWals(prefsWals);
    if (success) {
      Logger.debug(
        'Successfully migrated ${prefsWals.length} WALs from preferences to file',
      );
    }
    return success;
  }

  static Future<void> clearAll() => _withIndex(() async {
        await _markMutation();
        _invalidateIndex();
        final sqlite = _sqlitePath;
        if (sqlite != null) {
          await _sqliteIsolate<int>(WalSqliteOp.replaceAll, sqlite, [const <Map<String, dynamic>>[], false, null]);
          _coldBefore = null;
          _dropMirror();
        }
        if (_walFile != null && _walFile!.existsSync()) {
          await _walFile!.delete();
        }
        if (_walBackupFile != null && _walBackupFile!.existsSync()) {
          await _walBackupFile!.delete();
        }
        if (_walFile != null) {
          // The journal holds index rows too; clearing the index clears it.
          for (final name in [walIndexJournalPath(_walFile!.path), '${walIndexJournalPath(_walFile!.path)}.tmp']) {
            final journal = File(name);
            if (await journal.exists()) await journal.delete();
          }
        }
        Logger.debug('Cleared all WAL files');
      });

  static Future<Map<String, int>> getFileInfo() async {
    int mainFileSize = 0;
    int backupFileSize = 0;

    if (_walFile != null && _walFile!.existsSync()) {
      mainFileSize = await _walFile!.length();
    }

    if (_walBackupFile != null && _walBackupFile!.existsSync()) {
      backupFileSize = await _walBackupFile!.length();
    }

    return {'mainFileSize': mainFileSize, 'backupFileSize': backupFileSize};
  }

  /// Migrate legacy Limitless pending files from SharedPreferences to the new WAL system.
  /// This handles files that were saved under the old 'flash_page_pending_uploads' key.
  /// The old implementation stored full absolute paths like '/path/to/docs/audio_limitless_...bin'
  /// Returns the number of files migrated.
  static Future<int> migrateLegacyLimitlessFiles(List<Wal> existingWals) async {
    final prefs = SharedPreferencesUtil();

    // Check if migration was already done
    if (prefs.getBool(_migrationCompletedKey)) {
      Logger.debug(
        'WalFileManager: Legacy Limitless migration already completed',
      );
      return 0;
    }

    // Get legacy pending files from SharedPreferences (stored as full absolute paths)
    final legacyFiles = prefs.getStringList(_legacyPendingFilesKey);
    if (legacyFiles.isEmpty) {
      Logger.debug('WalFileManager: No legacy Limitless files to migrate');
      prefs.saveBool(_migrationCompletedKey, true);
      return 0;
    }

    Logger.debug(
      'WalFileManager: Found ${legacyFiles.length} legacy Limitless files to migrate',
    );

    int migratedCount = 0;
    final newWals = <Wal>[];

    for (final fullPath in legacyFiles) {
      try {
        // Old implementation stored full absolute paths
        final file = File(fullPath);
        if (!file.existsSync()) {
          Logger.debug(
            'WalFileManager: Legacy file not found, skipping: $fullPath',
          );
          continue;
        }

        // Extract just the filename for WAL storage (consistent with new system)
        final fileName = fullPath.split('/').last;

        // Check if this file is already tracked in existing WALs
        final sqlite = _sqlitePath;
        final alreadyTracked = existingWals.any(
              (wal) =>
                  wal.filePath == fullPath ||
                  wal.filePath == fileName ||
                  (wal.filePath != null && wal.filePath!.endsWith(fileName)),
            ) ||
            // Cold history is not in [existingWals]; the store knows every row.
            (sqlite != null &&
                await _sqliteIsolate<bool>(WalSqliteOp.fileKnown, sqlite, [
                  [fileName, fullPath]
                ]));

        if (alreadyTracked) {
          Logger.debug(
            'WalFileManager: File already tracked, skipping: $fileName',
          );
          continue;
        }

        // Parse info from filename
        // Expected format: audio_limitless_opus_16000_1_fs320_r{random}_{timestampMs}.bin
        int timerStart = DateTime.now().millisecondsSinceEpoch ~/ 1000;
        int seconds = 30; // Default estimate

        // Try to extract timestamp from filename (13-digit millisecond timestamp)
        final timestampMatch = RegExp(r'_(\d{13})\.bin$').firstMatch(fileName);
        if (timestampMatch != null) {
          timerStart = int.parse(timestampMatch.group(1)!) ~/ 1000;
        }

        // Estimate duration from file size (~8KB per second for opus)
        final fileSize = await file.length();
        seconds = (fileSize / 8000).ceil();
        if (seconds < 1) seconds = 1;

        // Create WAL entry for this file
        // Store just the filename (new system uses Wal.getFilePath() to resolve full path)
        final wal = Wal(
          timerStart: timerStart,
          codec: BleAudioCodec.opus,
          channel: 1,
          sampleRate: 16000,
          seconds: seconds,
          status: WalStatus.miss,
          storage: WalStorage.disk,
          filePath: fileName,
          device: 'limitless',
          deviceModel: 'Limitless',
          originalStorage: WalStorage.flashPage,
        );

        newWals.add(wal);
        migratedCount++;
        Logger.debug(
          'WalFileManager: Migrated legacy file: $fileName (${seconds}s)',
        );
      } catch (e) {
        Logger.debug('WalFileManager: Error migrating file $fullPath: $e');
      }
    }

    // Save migrated WALs
    if (newWals.isNotEmpty) {
      final allWals = List<Wal>.from(existingWals)..addAll(newWals);
      await saveWals(allWals);
      Logger.debug('WalFileManager: Saved ${newWals.length} migrated WALs');
    }

    // Clear legacy SharedPreferences and mark migration complete
    prefs.saveStringList(_legacyPendingFilesKey, []);
    prefs.saveBool(_migrationCompletedKey, true);

    Logger.debug(
      'WalFileManager: Legacy Limitless migration complete. Migrated $migratedCount files.',
    );
    return migratedCount;
  }

  /// Also migrate any WALs that might be in inconsistent state from old implementation.
  /// This fixes WALs that have storage=flashPage but already have a local file.
  static Future<bool> migrateInconsistentWals(
    List<Wal> wals, {
    Future<void> Function()? persist,
  }) async {
    bool needsSave = false;

    for (var wal in wals) {
      // Case 1: FlashPage WAL that has a file locally - was downloaded but not transitioned
      if (wal.storage == WalStorage.flashPage && wal.filePath != null && wal.filePath!.isNotEmpty) {
        Logger.debug(
          'WalFileManager: Fixing inconsistent WAL ${wal.id} - has file but storage=flashPage',
        );
        wal.storage = WalStorage.disk;
        wal.originalStorage = WalStorage.flashPage;
        needsSave = true;
      }

      // Case 2: Limitless device WAL on disk without originalStorage tracking
      if (wal.storage == WalStorage.disk &&
          wal.originalStorage == null &&
          (wal.deviceModel?.toLowerCase().contains('limitless') == true ||
              wal.filePath?.contains('limitless') == true)) {
        Logger.debug(
          'WalFileManager: Setting originalStorage=flashPage for Limitless WAL ${wal.id}',
        );
        wal.originalStorage = WalStorage.flashPage;
        needsSave = true;
      }
    }

    if (needsSave) {
      if (persist != null) {
        await persist();
      } else {
        await saveWals(wals);
      }
      Logger.debug('WalFileManager: Saved WALs after inconsistency fixes');
    }

    return needsSave;
  }
}

class _QueuedSave {
  _QueuedSave(this.wals);

  List<Wal> wals;
  List<Wal>? superseded;
  final completer = Completer<bool>();
}
