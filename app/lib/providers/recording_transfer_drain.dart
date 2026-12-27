// Admits one coordinator pass against the current recording inventory.
// Only eligible work should acquire upload capacity or affect sync progress.
part of 'sync_provider.dart';

extension _RecordingTransferDrain on SyncProvider {
  Future<RecordingTransferDrainResult> _drainWals({
    required bool liveCaptureOnly,
    Duration? maxCaptureAge,
    Duration? burstBudget,
  }) async {
    final generation = _admittedWorkGeneration;
    if (!_isCurrent(generation) || _syncState.isProcessing) {
      return const RecordingTransferDrainResult.contended();
    }
    final syncs = _walService.getSyncs();
    final deviceSyncs = _deviceSyncs;
    final cancellation = deviceSyncs?.uploadCancellation;
    bool cancelled() => generation != _admittedWorkGeneration || cancellation != deviceSyncs?.uploadCancellation;
    // A Manage Storage clear owns the stores. Skipped, not contended: the clear
    // wakes the coordinator itself on release, so no cooldown retry is needed.
    if (deviceSyncs?.transfersHeldForClear == true) return const RecordingTransferDrainResult.skipped();
    final storageSyncing = deviceSyncs?.isLegacyStorageSyncing ?? (syncs.isStorageSyncing == true);
    if (storageSyncing || syncs.isSdCardSyncing) {
      return const RecordingTransferDrainResult.contended();
    }

    // SCA-6839: refused CV1 legacy-ring recordings get a repaired copy, which
    // uploads like any new recording. The refused original is left as it is.
    if (!liveCaptureOnly && syncs is WalSyncs) {
      await syncs.phone.repairRefusedLegacyRingWals();
      if (!_isCurrent(generation) || cancelled()) return const RecordingTransferDrainResult.contended();
    }

    final nowSeconds = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final eligibleWals = [
      ...missingWals,
      ..._allWals.where((wal) => wal.status == WalStatus.uploadRejected && isAutoUploadEligible(wal)),
    ]
        .where((wal) =>
            !wal.holdForUser &&
            (wal.storage == WalStorage.disk
                ? isAutoUploadEligible(wal, nowSeconds: nowSeconds)
                : wal.processing == WalProcessing.deviceDownload) &&
            !(deviceSyncs?.usesIndependentRingDrain == true && wal.storage == WalStorage.sdcard && wal.fileNum == -1) &&
            (!liveCaptureOnly || isLiveCaptureWal(wal, nowSeconds)) &&
            (maxCaptureAge == null || nowSeconds - wal.timerStart <= maxCaptureAge.inSeconds))
        .toList();
    final hadEligibleWals = eligibleWals.isNotEmpty;
    if (!hadEligibleWals) return const RecordingTransferDrainResult.skipped();
    // locked_uplink_park: a pass that began before the park must not dispatch once it holds.
    final coordinator = RecordingTransferCoordinator.instance;
    if (coordinator.holdActiveDispatch()) return const RecordingTransferDrainResult.held();

    // Reconciles a persisted fair-use cooldown the server may already have
    // lifted; without it a stale local deadline outlives the restriction.
    // Deliberately does not gate the drain: pulling audio off the device
    // consumes no upload quota, and the upload phases carry their own guard.
    await _uploadGate.prepareToUpload();
    if (!_isCurrent(generation) || cancelled()) return const RecordingTransferDrainResult.contended();
    if (coordinator.holdActiveDispatch()) return const RecordingTransferDrainResult.held();

    _admittedWorkGeneration = generation;
    _updateSyncState(_syncState.toIdle(), generation);
    _totalWalsToProcess = eligibleWals.length;
    _walsProcessedCount = 0;
    final result = await _performSync(
      operation: () {
        final syncs = _walService.getSyncs();
        if (!liveCaptureOnly) {
          if (burstBudget != null && syncs is WalSyncs) {
            return syncs.phone.syncParkedBurst(progress: this, burstBudget: burstBudget);
          }
          return syncs.syncAll(progress: this);
        }
        // Dynamic dispatch: alternate WAL implementations predate [maxCaptureAge].
        return maxCaptureAge == null
            ? syncs.syncLiveCaptureOnly(progress: this)
            : syncs.syncLiveCaptureOnly(progress: this, maxCaptureAge: maxCaptureAge);
      },
      context: liveCaptureOnly ? 'background live-capture transfer' : 'coordinated recording transfer',
      rethrowOnError: true,
      cancelled: cancelled,
      generation: generation,
    );
    await _refreshWals(generation);
    if (!_isCurrent(generation)) return const RecordingTransferDrainResult.contended();
    final heldOnly = result?.localUploadHeldOnly ?? false;
    return RecordingTransferDrainResult(
      attempted: !heldOnly,
      failed: (result?.localUploadFailures ?? 0) > 0,
      needsReconciliation: uploadedWals.isNotEmpty,
      heldOnly: heldOnly,
      refreshed: true,
    );
  }
}
