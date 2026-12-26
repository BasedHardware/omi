part of 'local_wal_sync.dart';

extension _WalIndexPersistence on LocalWalSyncImpl {
  Future<bool> _saveWalsToFile(
    int generation, {
    bool Function()? prepare,
    void Function(bool saved)? finish,
  }) async {
    if (!_isCurrent(generation)) return false;
    if (_initialIndexAdmissionPending) {
      await _initializeWals();
      if (_initialIndexAdmissionPending) return false;
    }
    if (_waitingAudioUnreadable) await _retryWaitingAudio();
    if (!_isCurrent(generation)) return false;
    // A save joins all earlier disk writes. After a failure the next caller
    // retries dirty identities; no caller can claim durable before rename.
    final pending = _indexWriteInFlight;
    if (pending != null) {
      await pending;
      if (!_isCurrent(generation)) return false;
      return _saveWalsToFile(generation, prepare: prepare, finish: finish);
    }
    // A phone handoff is staged only when it owns the writer. Queue the
    // entire transaction, including rollback, ahead of the next takeDelta().
    final barrier = Completer<void>();
    _indexWriteInFlight = barrier.future;
    var saved = false;
    try {
      if (prepare != null && !prepare()) return false;
      await _commitIndexDelta();
      saved = true;
      return true;
    } finally {
      try {
        finish?.call(saved);
      } finally {
        _indexWriteInFlight = null;
        barrier.complete();
      }
    }
  }

  Future<void> _commitIndexDelta() async {
    final delta = _indexInventory.takeDelta();
    if (delta.isEmpty && !_forceIndexWrite) {
      _indexInventory.settle(delta);
      return;
    }
    _forceIndexWrite = false;
    // Capture keys at admission, never from mutable rows after an await.
    final confirmedKeys = delta.disk.map(_durableKey).toList();
    try {
      await _writeIndexDelta(delta);
      _indexInventory.settle(delta);
      _confirmedDurableWalKeys.addAll(confirmedKeys);
    } catch (_) {
      _indexInventory.retry(delta);
      _forceIndexWrite = true;
      rethrow;
    }
  }

  Future<void> _writeIndexDelta(WalIndexDelta delta) async {
    // Hermetic tests and the kill switch take full snapshots; normal saves send deltas.
    final persist = _persistWalsOverride;
    if (persist == null && WalFileManager.sqliteIndexActive) {
      // wal_index.sqlite: one FULL-sync transaction per delta, no worker, no wals.json rewrite.
      _indexInventory.sqliteWriter =
          await WalFileManager.commitSqliteDelta(delta, _indexInventory.seedRow, _indexInventory.sqliteWriter);
      return;
    }
    if (persist != null || !await _deltaIndexAllowed) {
      final wals = [
        ..._retiredWals.where((w) => w.storage != WalStorage.mem),
        ..._foreignWals.where((w) => w.storage != WalStorage.mem),
        ..._wals.where((w) => w.storage != WalStorage.mem),
      ];
      if (persist != null) {
        await persist(wals);
      } else {
        _indexInventory.legacySnapshot = await WalFileManager.saveLedgerSnapshot(
            wals, delta, _indexInventory.seedRow, _indexInventory.legacySnapshot);
      }
    } else {
      WalIndexWorker? worker;
      try {
        final rebuild = _rebuildIndexWorker;
        worker = await (_indexWorker ??= WalFileManager.createIndexWorker(
            recover: rebuild,
            seedFromDisk: _indexInventory.seedsExistingIndex,
            seedPath: _indexInventory.seedPath,
            seedRow: _indexInventory.seedRow));
        final recovery = worker.needsRecoverySnapshot ? _indexInventory.recoverySnapshot() : null;
        await worker.apply(delta.changed, delta.removed,
            recovery: recovery, original: delta.original, journal: ReliabilityExperiments.enabled('wal_index_journal'));
        worker.needsRecoverySnapshot = false;
        _rebuildIndexWorker = false;
      } catch (_) {
        if (worker == null || worker.isDead) {
          _indexWorker = null;
          _rebuildIndexWorker = true;
        }
        rethrow;
      }
    }
  }
}

/// What integration tests compare with the files on disk: the ledger's own token for a row and the rows its
/// inventory counts as uploaded.
extension WalIndexLedgerInspection on LocalWalSyncImpl {
  @visibleForTesting
  int? indexTokenForTesting(Wal wal) => _indexInventory.tokenOf(wal);
  @visibleForTesting
  Set<Wal> get indexUploadedForTesting => Set.identity()..addAll(_indexInventory.uploaded);
}
