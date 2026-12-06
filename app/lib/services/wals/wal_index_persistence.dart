part of 'local_wal_sync.dart';

extension _WalIndexPersistence on LocalWalSyncImpl {
  Future<bool> _saveWalsToFile(int generation) async {
    if (!_isCurrent(generation)) return false;
    if (_initialIndexAdmissionPending) {
      await _initializeWals();
      if (_initialIndexAdmissionPending) return false;
    }
    if (!_isCurrent(generation)) return false;
    // A save joins all earlier disk writes. After a failure the next caller
    // retries dirty identities; no caller can claim durable before rename.
    final pending = _indexWriteInFlight;
    if (pending != null) {
      try {
        await pending;
      } catch (_) {/* retry below */}
      if (!_isCurrent(generation)) return false;
      return _saveWalsToFile(generation);
    }
    final delta = _indexInventory.takeDelta();
    if (delta.isEmpty && !_forceIndexWrite) return true;
    _forceIndexWrite = false;
    // Capture keys at admission, never from mutable rows after an await.
    final confirmedKeys = delta.disk.map(_durableKey).toList();
    final write = _writeIndexDelta(delta);
    _indexWriteInFlight = write;
    try {
      await write;
      _confirmedDurableWalKeys.addAll(confirmedKeys);
      return true;
    } catch (_) {
      _indexInventory.retry(delta);
      _forceIndexWrite = true;
      rethrow;
    } finally {
      if (identical(_indexWriteInFlight, write)) _indexWriteInFlight = null;
    }
  }

  Future<void> _writeIndexDelta(WalIndexDelta delta) async {
    // Hermetic tests and the kill switch take full snapshots; normal saves send deltas.
    final persist = _persistWalsOverride;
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
