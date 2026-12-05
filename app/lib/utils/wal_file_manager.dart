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
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/off_ui_isolate.dart';
import 'package:omi/utils/wal_index_journal.dart';
import 'package:omi/utils/wal_index_worker.dart';
import 'package:omi/utils/wal_index_row.dart';
import 'wal_index_lock.dart';
import 'wal_index_rebase.dart';
import '../services/wals/wal_index_inventory.dart';
import 'package:omi/utils/wal_index_save_meter.dart';
import 'package:omi/startup/boot_journal.dart';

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
            _observedVersion = version;
          }
          return operation();
        });
      });

  static Future<void> _markMutation() async {
    _observedVersion = await advanceWalWriterVersion(_walFile!.path);
  }

  static Future<void> init() => _saveLock.withResource(_initLocked);

  static Future<void> _initLocked() async {
    _cancelLiveWalReceiptMaintenance();
    _invalidateIndex();
    final directory = await getApplicationDocumentsDirectory();
    _walFile = File('${directory.path}/$_walFileName');
    _walBackupFile = File('${directory.path}/$_walBackupFileName');
  }

  static Future<List<Wal>> loadWals() => _withIndex(_loadWals);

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
    return LiveWalReceipt.retireCommitted(
      primary,
      backup,
      onDirectorySyncFailure: onDirectorySyncFailure,
      loadBindings: _publishIndexProjections
          ? _retirementBindingsLocked
          : LiveWalReceipt.readIndexBindings,
    );
  }

  static void _scheduleLiveWalReceiptRetirement() {
    if (_liveWalReceiptRetirementRunning ||
        _liveWalReceiptRetirementTimer != null) {
      _liveWalReceiptRetirementRequested = true;
      return;
    }
    _armLiveWalReceiptRetirement();
  }

  static void _continueLiveWalReceiptRetirement() {
    if (_liveWalReceiptRetirementRunning ||
        _liveWalReceiptRetirementTimer != null)
      return;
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
  static bool get liveWalReceiptMaintenanceScheduledForTesting =>
      _liveWalReceiptRetirementTimer != null;

  @visibleForTesting
  static Future<void> runLiveWalReceiptMaintenanceForTesting() async {
    _liveWalReceiptRetirementTimer?.cancel();
    _liveWalReceiptRetirementTimer = null;
    await _runScheduledLiveWalReceiptRetirement();
  }

  @visibleForTesting
  static void cancelLiveWalReceiptMaintenanceForTesting() =>
      _cancelLiveWalReceiptMaintenance();

  static Future<LiveWalReceiptPurgeResult> purgeUnindexedLiveWalReceipts({
    required Set<String> owners,
    required Set<String> reservedNames,
    required bool Function(String) mayDelete,
    LiveWalPurgeSnapshot? initialReferenceSnapshot,
    bool initialReferenceScanComplete = true,
    bool Function()? shouldContinue,
  }) async {
    if (owners.isEmpty) return (removed: 0, referenceScanIncomplete: false);
    if (!initialReferenceScanComplete)
      return (removed: 0, referenceScanIncomplete: true);
    File? primary;
    File? backup;
    await _withIndex(() async {
      primary = _walFile;
      backup = _walBackupFile;
    });
    if (primary == null || backup == null)
      return (removed: 0, referenceScanIncomplete: true);

    LiveWalPurgeSnapshot? referenceSnapshot = initialReferenceSnapshot;
    var snapshotAttempted = referenceSnapshot != null;
    var protectedNames = referenceSnapshot?.basenames ?? <String>{};
    if (referenceSnapshot != null &&
        referenceSnapshot.documentsPath != primary!.parent.path) {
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
              referenceSnapshot = await LiveWalReceipt.capturePurgeSnapshot(
                primary!,
                backup!,
                _indexRevision,
              );
            } catch (_) {
              referenceSnapshot = null;
            }
          });
          if (referenceSnapshot == null ||
              referenceSnapshot!.documentsPath != primary!.parent.path) {
            referenceScanIncomplete = true;
            break;
          }
          protectedNames = referenceSnapshot!.basenames;
        }
        final result = await _withIndex(() async {
          final snapshot = referenceSnapshot!;
          if (snapshot.refreshFailed)
            return (removed: 0, referenceScanIncomplete: true);
          if (snapshot.revision != _indexRevision) {
            try {
              final refreshed = await LiveWalReceipt.capturePurgeSnapshot(
                primary!,
                backup!,
                _indexRevision,
              );
              if (refreshed.revision != _indexRevision ||
                  refreshed.documentsPath != snapshot.documentsPath) {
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
        referenceScanIncomplete =
            referenceScanIncomplete || result.referenceScanIncomplete;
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

  static Future<LiveWalPurgeSnapshot?> captureLiveWalPurgeSnapshot() =>
      _withIndex(() async {
        final primary = _walFile;
        final backup = _walBackupFile;
        if (primary == null || backup == null) return null;
        try {
          return await LiveWalReceipt.capturePurgeSnapshot(
            primary,
            backup,
            _indexRevision,
          );
        } catch (_) {
          return null;
        }
      });

  static Future<
    ({LiveWalPurgeSnapshot? snapshot, bool referenceScanIncomplete})
  >
  captureLiveWalPurgeSnapshotForPendingReceipts() =>
      _withIndex(() async {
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
            snapshot: await LiveWalReceipt.capturePurgeSnapshot(
              primary,
              backup,
              _indexRevision,
            ),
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
  ) => _saveLock.withResource(() async {
    final primary = _walFile;
    final backup = _walBackupFile;
    if (primary == null ||
        backup == null ||
        snapshot.documentsPath != primary.parent.path) {
      return false;
    }
    if (snapshot.refreshFailed) return false;
    if (snapshot.revision != _indexRevision) {
      try {
        final refreshed = await LiveWalReceipt.capturePurgeSnapshot(
          primary,
          backup,
          _indexRevision,
        );
        if (refreshed.revision != _indexRevision ||
            refreshed.documentsPath != snapshot.documentsPath)
          return false;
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
    required bool Function(String) mayDelete,
  }) =>
      _saveLock.withResource(() async {
        final primary = _walFile;
        final backup = _walBackupFile;
        if (primary == null || backup == null) return 0;
        try {
          return await MobileBatchBuffer.purgeDeletedJournals(
            primary.parent,
            owners,
            mayDelete: mayDelete,
            protectedNames: () => LiveWalReceipt.indexedBasenames(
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

  static Future<List<Wal>> _loadWals() async {
    final indexed = await _loadIndexedWals();
    return MobileBatchBuffer.recover(_walFile!.parent, indexed);
  }

  static List<Wal> _identity(List<Wal> rows) => rows;
  static Future<List<Wal>> _loadIndexedWals() => _readIndexed(_identity);

  static const _publishIndexProjections = bool.fromEnvironment(
    'OMI_WORKER_INDEX_PROJECTIONS',
    defaultValue: true,
  );
  static final _retirementBindings = <String, RetirementBindings>{};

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
    final main = _walFile!;
    final loaded = await main.exists()
        ? await _loadIndex(main, project, includeBindings: includeBindings)
        : null;
    if (loaded != null) return loaded;
    final backup = _walBackupFile!;
    if (await backup.exists()) {
      final recovered = await _loadIndex(
        backup,
        project,
        includeBindings: includeBindings,
      );
      if (recovered != null) return recovered;
    }
    return project([]);
  }

  // Capture only sendable inputs in the isolate closure.
  static Future<({T value, List<Wal>? repair, RetirementBindings? bindings, String stamp})> _readIndexFile<T>(
      String path, T Function(List<Wal>) project,
      {required bool includeBindings}) {
    indexReadsForTesting++;
    return offUiIsolate(() {
      // Journal first, snapshot second: see readWalJournalSync.
      final journal = readWalJournalSync(walIndexJournalPath(path));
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
        final source = (stamp: result.stamp, version: _observedVersion);
        for (final wal in value) {
          _loadStamps[wal] = source;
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
    } catch (error) {
      await _quarantineIndex(
        file,
        error is FormatException && error.message == 'invalid_schema'
            ? 'invalid_schema'
            : 'unreadable',
      );
      return null;
    }
  }

  // Per loaded row: what the read that gave it its token saw (see walIndexImageStamp).
  static final _loadStamps = Expando<({String stamp, String? version})>('walIndexLoadStamp');

  /// [seedRow] is any row of the load the caller's tokens come from; the worker checks it seeds from that state.
  static Future<WalIndexWorker> createIndexWorker({
    bool seedFromDisk = false,
    bool recover = false,
    String? seedPath,
    Wal? seedRow,
    @visibleForTesting SendPort? beforeWriteForTesting,
  }) =>
      _saveLock.withResource(() async {
        if (_walFile == null) await _initLocked();
        final target = _walFile!.path;
        late final WalIndexWorker worker;
        return worker = await WalIndexWorker.start(target,
            recover: recover,
            publishProjections: _publishIndexProjections,
            seedFromDisk: seedFromDisk,
            seedPath: seedPath,
            seedStamp: seedRow == null ? null : _loadStamps[seedRow]?.stamp,
            seedVersion: seedRow == null ? null : _loadStamps[seedRow]?.version,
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
        _scheduleLiveWalReceiptRetirement();
      },
    );
  });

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
        final diverged = previous?.rebased == true ||
            (previous?.version ?? (seed == null ? null : _loadStamps[seed]?.version)) != _observedVersion;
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
          last != null &&
          last.path == walFile.path &&
          last.length == stat.size &&
          last.modified == stat.modified;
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
        final alreadyTracked = existingWals.any(
          (wal) =>
              wal.filePath == fullPath ||
              wal.filePath == fileName ||
              (wal.filePath != null && wal.filePath!.endsWith(fileName)),
        );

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
      if (wal.storage == WalStorage.flashPage &&
          wal.filePath != null &&
          wal.filePath!.isNotEmpty) {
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
