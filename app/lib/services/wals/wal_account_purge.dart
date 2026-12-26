part of 'local_wal_sync.dart';

/// Rows a file-ownership check compared (foreground work budget: O(rows + doomed) per sweep).
@visibleForTesting
int walReferenceCheckVisitsForTesting = 0;

/// Recordings of accounts deleted from this phone, and the file-ownership checks
/// every deletion of a recording goes through.
extension _WalAccountPurge on LocalWalSyncImpl {
  /// Scans the lists in place against memoized basenames: no list copy or path split per row.
  /// [sameStoredFile]: names differing in case are one file only on case-insensitive storage.
  bool _fileReferencedByOtherWal(Wal wal, String fileName) {
    bool names(List<Wal> list) {
      for (final other in list) {
        walReferenceCheckVisitsForTesting++;
        if (!identical(other, wal) && sameStoredFile(other.fileBasename, fileName)) return true;
      }
      return false;
    }

    return names(_retiredWals) || names(_foreignWals) || names(_wals);
  }

  bool _isTrackedWal(Wal wal) {
    bool inList(List<Wal> list) =>
        list is WalTrackedList ? list.containsIdentity(wal) : list.any((w) => identical(w, wal));
    return inList(_wals) || inList(_retiredWals) || inList(_foreignWals);
  }

  /// A journal can name four files. Reuse one snapshot for the pass rather
  /// than copying every bucket before each unlink. If membership changes,
  /// leave the rest for the next tombstone retry.
  Future<int> _purgeBatchJournals(Set<String> owners, int generation) {
    final revision = _retentionRevision;
    late final reserved = {
      for (final wal in _ledgerRows)
        if (!owners.contains(wal.ownerUid)) walStoredFileKey(wal.fileBasename),
    };
    return WalFileManager.purgeDeletedBatchJournals(owners,
        worker: _workerCleanup,
        mayDelete: (name) =>
            _isCurrent(generation) &&
            revision == _retentionRevision &&
            !_liveWalWrites.contains(name) &&
            !reserved.contains(walStoredFileKey(name)));
  }

  /// Foreign-owner records left by accounts deleted from this phone are removed at
  /// load instead of parked forever: the user asked for that data to go, and a parked
  /// backlog of a dead account would otherwise be rewritten into the index on every
  /// save for the life of the install. Returns false when the session moved on.
  Future<bool> _purgeDeletedAccountWalsAtLoad(int generation) async {
    final deleted = _deletedOwners;
    final receiptPurgeOwners = LiveWalReceipt.purgeEnabled ? deleted : const <String>{};
    // Keep old index/backup references before any purge or later save can rewrite them.
    final startupReferences =
        receiptPurgeOwners.isEmpty ? null : await WalFileManager.captureLiveWalPurgeSnapshotForPendingReceipts();
    _deletedAccountReceiptPurgeOwners = receiptPurgeOwners;
    _deletedAccountReceiptPurgeSnapshot = startupReferences?.snapshot;
    _deletedAccountReceiptPurgeReferencesComplete =
        receiptPurgeOwners.isEmpty || startupReferences == null || !startupReferences.referenceScanIncomplete;
    if (deleted.isNotEmpty) {
      // A deletion can be interrupted after the tombstone, even with no WAL rows left.
      for (final uid in deleted.toList()) {
        if (!_isCurrent(generation)) break;
        await HeldReplayQueue.purge(uid);
        await _purgeCoverageWaits(uid);
      }
      await StorageSpoolFile.purge(deleted);
      if (!_isCurrent(generation)) {
        if (!_walReady.isCompleted) _walReady.complete();
        return false;
      }
      await _purgeBatchJournals(deleted, generation);
    }
    if (deleted.isNotEmpty && _coldBefore != null) {
      await _hydrateCold(WalColdQuery(owners: deleted.toList()));
      if (!_isCurrent(generation)) {
        if (!_walReady.isCompleted) _walReady.complete();
        return false;
      }
    }
    final doomed = deleted.isEmpty ? const <Wal>[] : _foreignWals.where((w) => deleted.contains(w.ownerUid)).toList();
    final removed = <String, int>{};
    final gone = await _purgeRows(doomed, generation, (wal) => deleted.contains(wal.ownerUid));
    for (final wal in gone) {
      removed.update(wal.ownerUid!, (n) => n + 1, ifAbsent: () => 1);
    }
    if (removed.isNotEmpty && _isCurrent(generation)) await _saveWalsToFile(generation);
    for (final entry in removed.entries) {
      DebugLogManager.logEvent('wal_orphan_purge', {
        'phase': 'load',
        'owner_uid': entry.key,
        'count': entry.value,
        'reference_scan_incomplete': !_deletedAccountReceiptPurgeReferencesComplete,
      });
    }
    if (_isCurrent(generation)) return true;
    if (!_walReady.isCompleted) _walReady.complete();
    return false;
  }

  /// Purges active, retired and foreign recordings owned by [uid], one purge at a time and never
  /// beside a retention sweep (which stops at its next row while a purge is pending).
  Future<int> _purgeAccountWals(String uid) {
    _accountPurges++;
    final previous = _purgeTail;
    final run = _purgeAccountWalsAfter(uid, previous);
    _purgeTail = run.then<void>((_) {}, onError: (Object _) {});
    return run.whenComplete(() => _accountPurges--);
  }

  /// Unstamped index rows count as the signed-in account's. Unindexed files
  /// need an exact receipt.
  Future<int> _purgeAccountWalsAfter(String uid, Future<void> previous) async {
    if (uid.isEmpty) return 0;
    _deletedOwners.add(uid);
    _reconcileCurrentOwnerSync();
    final generation = _sessionGeneration;
    // A repair stops before its next write once the owner is listed above.
    await _cv1RepairSettled();
    // Startup may still be admitting a receipt into the index.
    await _initializationInFlight;
    await previous;
    await _retentionSweepInFlight?.then<void>((_) {}, onError: (Object _) {});
    if (!_isCurrent(generation)) return 0;
    final ownerless = _ownerlessOwnerUid();
    bool owned(Wal wal) => (wal.ownerUid ?? ownerless) == uid;
    if (_coldBefore != null) {
      // The account's cold history goes too: read all of it in by owner_uid.
      await _hydrateCold(WalColdQuery(owners: [uid, if (uid == ownerless) null]));
      if (!_isCurrent(generation)) return 0;
    }
    final doomed = [..._wals, ..._retiredWals, ..._foreignWals].where(owned).toList();
    final unindexedPurge = await _purgeUnindexedAccountWals({uid}, generation);
    final unindexedRemoved = unindexedPurge.removed;
    var referenceScanIncomplete = unindexedPurge.referenceScanIncomplete;
    final needsPurgeSnapshot = doomed.any((wal) =>
        LiveWalReceipt.isManagedBasename(path.basename(wal.filePath ?? '')) &&
        !_confirmedDurableWalKeys.contains(_durableKey(wal)));
    final LiveWalPurgeSnapshot? purgeSnapshot;
    if (needsPurgeSnapshot && !referenceScanIncomplete) {
      purgeSnapshot = await WalFileManager.captureLiveWalPurgeSnapshot();
      if (purgeSnapshot == null) referenceScanIncomplete = true;
    } else {
      purgeSnapshot = null;
    }
    final removed = (await _purgeRows(doomed, generation, owned, accountPurge: true, snapshot: purgeSnapshot)).length;
    referenceScanIncomplete = referenceScanIncomplete || purgeSnapshot?.refreshFailed == true;
    if (removed > 0 && _isCurrent(generation)) {
      await _saveWalsToFile(generation);
      _notifyUpdated(generation);
    }
    await HeldReplayQueue.purge(uid);
    await _purgeCoverageWaits(uid);
    await StorageSpoolFile.purge({uid});
    if (_isCurrent(generation)) _evictCold();
    DebugLogManager.logEvent('wal_orphan_purge', {
      'phase': 'account_deleted',
      'owner_uid': uid,
      'count': removed,
      'unindexed_removed': unindexedRemoved,
      'reference_scan_incomplete': referenceScanIncomplete,
      'requested': doomed.length,
    });
    return removed + unindexedRemoved;
  }

  Future<Set<Wal>> _purgeRows(List<Wal> doomed, int generation, bool Function(Wal) owned,
      {bool accountPurge = false, LiveWalPurgeSnapshot? snapshot}) async {
    if (doomed.isEmpty) return const {};
    // Nobody can say that such a file is the account's own: only its row goes.
    final gone = HashSet<Wal>.identity()..addAll(doomed.where((wal) => wal.ownerUnproven));
    if (gone.isNotEmpty) {
      doomed = doomed.where((wal) => !gone.contains(wal)).toList();
      for (final wals in [_wals, _retiredWals, _foreignWals]) {
        wals.removeWhere(gone.contains);
      }
    }
    if (_workerCleanup) {
      final erased = await _cleanupRows(doomed, generation,
          eligible: owned, purge: true, checkPending: accountPurge, snapshot: snapshot);
      return gone..addAll(erased);
    }
    if (_coldBefore != null) await _prefetchColdReferences(doomed.map(_WalWorkingSet._fileNameOf));
    for (final wal in doomed) {
      if (!_isCurrent(generation)) break;
      if (await _deleteWal(wal, generation: generation, accountPurge: accountPurge, liveWalPurgeSnapshot: snapshot)) {
        gone.add(wal);
      }
    }
    return gone;
  }

  /// Ring markers the app wrote but died before indexing: they can hold raw pendant
  /// bytes (PENDANT_RING_CUSTODY.md §11) and no row leads to them. Only a file that
  /// names one of [owners] goes; a file that cannot be read is left alone.
  Future<int> _purgeUnindexedRingMarkers(Set<String> owners, int generation) async {
    var removed = 0;
    try {
      final indexed = {for (final wal in _ledgerRows) walStoredFileKey(wal.fileBasename)};
      final documents = await getApplicationDocumentsDirectory();
      await for (final entry in documents.list(followLinks: false)) {
        if (!_isCurrent(generation)) break;
        final name = path.basename(entry.path);
        if (entry is! File || !isRingMarkerName(name) || indexed.contains(walStoredFileKey(name))) continue;
        try {
          if (!ringMarkerNamesOwner(await entry.readAsBytes(), owners)) continue;
          if (!_isCurrent(generation)) break;
          await entry.delete();
          removed++;
        } catch (_) {
          // The next load after the deletion tries again.
        }
      }
    } catch (error) {
      Logger.debug('Ring marker purge deferred: ${error.runtimeType}');
    }
    return removed;
  }

  Future<LiveWalReceiptPurgeResult> _purgeUnindexedAccountWals(
    Set<String> owners,
    int generation, {
    LiveWalPurgeSnapshot? initialReferenceSnapshot,
    bool initialReferenceScanComplete = true,
  }) async {
    if (owners.isEmpty || !_isCurrent(generation)) {
      return (removed: 0, referenceScanIncomplete: false);
    }
    var removed = await _purgeBatchJournals(owners, generation) + await _purgeUnindexedRingMarkers(owners, generation);
    if (!LiveWalReceipt.purgeEnabled || !_isCurrent(generation)) {
      return (removed: removed, referenceScanIncomplete: false);
    }
    final revision = _referenceRevision;
    final receipts = await WalFileManager.purgeUnindexedLiveWalReceipts(
      owners: owners,
      reservedNames: _liveWalReservedNames(),
      mayDelete: (name) =>
          _isCurrent(generation) &&
          revision == _referenceRevision &&
          !_liveWalWrites.any((writer) => writer.toLowerCase() == name.toLowerCase()),
      initialReferenceSnapshot: initialReferenceSnapshot,
      initialReferenceScanComplete: initialReferenceScanComplete,
      shouldContinue: () => _isCurrent(generation),
    );
    removed += receipts.removed;
    return (removed: removed, referenceScanIncomplete: receipts.referenceScanIncomplete);
  }

  Future<void> _purgeDeletedAccountReceiptsAfterReady(
    Set<String> owners,
    int generation, {
    LiveWalPurgeSnapshot? initialReferenceSnapshot,
    bool initialReferenceScanComplete = true,
  }) async {
    final result = await _purgeUnindexedAccountWals(
      owners,
      generation,
      initialReferenceSnapshot: initialReferenceSnapshot,
      initialReferenceScanComplete: initialReferenceScanComplete,
    );
    if (!_isCurrent(generation)) return;
    DebugLogManager.logEvent('wal_orphan_purge', {
      'phase': 'load_unindexed_receipts',
      'count': 0,
      'unindexed_removed': result.removed,
      'reference_scan_incomplete': result.referenceScanIncomplete,
    });
  }

  /// Synchronously reconciles active (`_wals`), foreign (`_foreignWals`), and
  /// retired (`_retiredWals`) buckets when a signed-in user is present.
  bool _reconcileCurrentOwnerSync() {
    final uid = SharedPreferencesUtil().uid;
    if (uid.isEmpty) return false;
    var changed = false;

    bool belongsToCurrent(Wal wal) => _walAdmittedAtLoad(wal);

    if (_wals.any((wal) => !belongsToCurrent(wal))) {
      final retained = <Wal>[];
      for (final wal in _wals) {
        if (belongsToCurrent(wal)) {
          retained.add(wal);
        } else {
          _foreignWals.add(wal);
        }
      }
      _wals = retained;
      changed = true;
    }

    final restored = <Wal>[];
    _foreignWals.removeWhere((wal) {
      if (belongsToCurrent(wal)) {
        restored.add(wal);
        return true;
      }
      return false;
    });
    _retiredWals.removeWhere((wal) {
      if (belongsToCurrent(wal)) {
        restored.add(wal);
        return true;
      }
      return false;
    });

    if (restored.isNotEmpty) {
      changed = true;
      final existingKeys = _wals.map((w) => (w.id, w.codec, w.seconds, w.totalFrames, w.filePath)).toSet();
      final nextActive = List<Wal>.from(_wals);
      for (final wal in restored) {
        wal.isSyncing = false;
        wal.syncStartedAt = null;
        wal.syncEtaSeconds = null;
        if (existingKeys.add((wal.id, wal.codec, wal.seconds, wal.totalFrames, wal.filePath))) {
          nextActive.add(wal);
          changed = true;
        }
      }
      if (changed) {
        _wals = nextActive;
      }
    }

    if (changed) {
      heldRevision.value++;
      _coldChanged();
    }
    return changed;
  }

  /// A row can become unproven again while the app runs: a transcript that has to be repaired, for example.
  void _parkUnproven() {
    final unproven = _wals.where((wal) => wal.ownerUnproven).toList();
    if (unproven.isEmpty) return;
    _foreignWals.addAll(unproven);
    _wals = _wals.where((wal) => !wal.ownerUnproven).toList();
    heldRevision.value++;
    _coldChanged();
  }

  /// The last check before audio leaves the phone. A file that a parked row names waits as well.
  bool _maySend(Wal wal) =>
      !wal.ownerUnproven &&
      ![_wals, _foreignWals, _retiredWals]
          .any((rows) => rows.any((row) => row.ownerUnproven && sameStoredFile(row.fileBasename, wal.fileBasename)));

  Future<void> _reconcileAndPersistCurrentOwner() async {
    final generation = _sessionGeneration;
    if (_reconcileCurrentOwnerSync() && _isCurrent(generation)) {
      await _saveWalsToFile(generation);
      _notifyUpdated(generation);
    }
  }

  Future<void> _rehydrateForCurrentUser() async {
    final generation = _sessionGeneration;
    final uid = SharedPreferencesUtil().uid;
    await walReady;
    if (!_isCurrent(generation) || uid != SharedPreferencesUtil().uid) return;
    await _reconcileAndPersistCurrentOwner();
  }
}
