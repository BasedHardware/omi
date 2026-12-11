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
      await _flush(generation);
      if (!current() || cut.any((w) => w.storage != WalStorage.disk || w.data.isNotEmpty)) {
        throw StateError('Audio is still waiting for durable storage');
      }
      _notifyUpdated(generation);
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
  Future<int> _releasePhoneRows(Iterable<Wal> candidates, int generation) async {
    if (!_isCurrent(generation)) return 0;
    final rows = {
      for (final w in candidates)
        if (!_claimedForOnDevice(w))
          w: (captured: w.capturedOnDeviceOnly, kept: w.keptForAllowance, retries: w.retryCount),
    };
    if (rows.isEmpty) return 0;
    for (final w in rows.keys) {
      final route = w.processing;
      w.stageCloudRelease();
      if (route == WalProcessing.phoneDrain) w.capturedOnDeviceOnly = false;
      if (route == WalProcessing.phoneAllowance) {
        w.keptForAllowance = false;
        w.retryCount = 0;
      }
    }
    var saved = false;
    try {
      saved = await _saveWalsToFile(generation);
    } finally {
      for (final entry in rows.entries) {
        final w = entry.key;
        if (!saved) {
          w.capturedOnDeviceOnly = entry.value.captured;
          w.keptForAllowance = entry.value.kept;
          w.retryCount = entry.value.retries;
        }
        w.finishCloudRelease(saved: saved);
      }
      _notifyUpdated(generation);
    }
    return saved && _isCurrent(generation) ? rows.length : 0;
  }
}
