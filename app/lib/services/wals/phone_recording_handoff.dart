// Serializes the durable boundary for future capture and explicit release of past audio.
// Each caller supplies its own eligible rows. Only the ledger commits a handoff.
part of 'local_wal_sync.dart';

extension _PhoneRecordingHandoff on LocalWalSyncImpl {
  /// The settings write waits for the old cut to reach both disk and index.
  /// The microphone keeps admitting frames during fsync. The next route
  /// boundary in [onFrameCaptured] seals those frames with their original flag.
  Future<void> _sealForRouteChange() {
    final generation = _sessionGeneration;
    final owner = _currentWalOwnerUid();
    bool current() => _isCurrent(generation) && owner == _currentWalOwnerUid();
    return _enqueueBuffer(() async {
      if (!current()) throw StateError('Recording owner changed');
      _sealCurrentSession(generation, retainUnconfirmed: true, notifyListeners: false);
      final cut = _wals.where((w) => w.storage == WalStorage.mem || w.data.isNotEmpty).toList();
      if (cut.isEmpty) return;
      for (var attempt = 0; attempt < 2; attempt++) {
        try {
          await _flush(generation);
        } catch (_) {
          if (!current()) throw StateError('Recording owner changed');
          if (attempt == 1) rethrow;
          continue;
        }
        if (!current()) throw StateError('Recording owner changed');
        if (!cut.any((w) => w.storage != WalStorage.disk || w.data.isNotEmpty)) {
          _notifyUpdated(generation);
          return;
        }
        // Storage admission already queued a retention sweep on disk-reserve
        // refusal; another immediate flush will not free space synchronously.
        if (_retentionRisk?.refusesAudio == true) break;
      }
      throw StateError('Audio is still waiting for durable storage');
    });
  }

  // A ledger reload may replace an object while the runner still owns its
  // file. Release the original claim by identity, protect aliases by file.
  bool _claimedForOnDevice(Wal w) =>
      _onDeviceClaims.contains(w) ||
      (w.filePath != null &&
          _onDeviceClaims.any((c) => c.filePath != null && path.basename(c.filePath!) == path.basename(w.filePath!)));

  /// One transition for all explicit phone-to-cloud actions. Keep the rows
  /// unavailable to both runners until the ledger has acknowledged the write.
  Future<int> _releasePhoneRows(Iterable<Wal> candidates, int generation, {bool Function()? validate}) async {
    if (!_isCurrent(generation)) return 0;
    final owner = _currentWalOwnerUid();
    final selected = {
      for (final w in candidates)
        if (validate != null || !_claimedForOnDevice(w)) w: w.processing
    };
    if (selected.isEmpty) return 0;
    final before = <Wal, ({bool? captured, bool kept, int retries, String? reclaimedJobId})>{};

    bool prepare() {
      if (owner != _currentWalOwnerUid() || validate?.call() == false) return false;
      final active = _wals.toSet();
      for (final entry in selected.entries) {
        final w = entry.key;
        if (!active.contains(w) || w.processing != entry.value || _claimedForOnDevice(w)) return false;
      }
      for (final w in selected.keys) {
        before[w] = (
          captured: w.capturedOnDeviceOnly,
          kept: w.keptForAllowance,
          retries: w.retryCount,
          reclaimedJobId: w.reclaimedServerJobId,
        );
        w.stageCloudRelease();
        if (selected[w] == WalProcessing.phoneDrain) w.capturedOnDeviceOnly = false;
        if (selected[w] == WalProcessing.phoneAllowance || selected[w] == WalProcessing.phoneBackup) {
          w.keptForAllowance = false;
          w.reclaimedServerJobId = null;
          w.retryCount = 0;
        }
      }
      return true;
    }

    void finish(bool saved) {
      for (final entry in before.entries) {
        final w = entry.key;
        if (!saved) {
          w.capturedOnDeviceOnly = entry.value.captured;
          w.keptForAllowance = entry.value.kept;
          w.retryCount = entry.value.retries;
          w.reclaimedServerJobId = entry.value.reclaimedJobId;
        }
        w.finishCloudRelease(saved: saved);
      }
    }

    try {
      final saved = await _saveWalsToFile(generation, prepare: prepare, finish: finish);
      return saved && _isCurrent(generation) ? selected.length : 0;
    } finally {
      if (before.isNotEmpty) _notifyUpdated(generation);
    }
  }
}
