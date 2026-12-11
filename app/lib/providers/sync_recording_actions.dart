// Recording-level actions for Offline Sync. Keep the original file selection
// and the provider session fixed even when the first action removes the row.
part of 'sync_provider.dart';

/// Snapshot taken before confirmation. A file that changed owner, location
/// or upload state afterwards is no longer covered by that confirmation.
class RecordingDeleteTarget {
  RecordingDeleteTarget(this.wal)
      : id = wal.id,
        storage = wal.storage,
        status = wal.status,
        job = wal.jobId,
        owner = wal.ownerUid,
        path = wal.filePath;
  final Wal wal;
  final String id;
  final WalStorage storage;
  final WalStatus status;
  final String? job, owner, path;

  bool get unchanged =>
      !wal.isSyncing &&
      wal.id == id &&
      wal.storage == storage &&
      wal.status == status &&
      wal.jobId == job &&
      wal.ownerUid == owner &&
      wal.filePath == path;
}

extension SyncRecordingActions on SyncProvider {
  /// The row can unmount as soon as its first file changes state. Finish
  /// the selected retries only while they still belong to this session.
  Future<void> retryRecordingFiles(List<Wal> members) async {
    final generation = _sessionGeneration;
    for (final wal in members) {
      if (!_isCurrent(generation)) return;
      if (wal.isSyncing || !derivedWals.rowsForIds({wal.id}).any((w) => identical(w, wal))) continue;
      if (walRetryCanHelp(wal) || wal.syncDisplayState == WalSyncDisplayState.retrying || identical(failedWal, wal)) {
        await syncWal(wal);
      }
    }
  }

  /// Delete exactly the files whose location and server state were confirmed.
  /// Reuse the normal per-file custody/cancellation path, but refresh the
  /// inventory once for the whole selection. Never continue across sign-out.
  Future<({bool complete, Iterable<SyncJobCancelResult> answers})> deleteRecordingFiles(
    List<RecordingDeleteTarget> selection, {
    String? firmwareVersion,
  }) async {
    final generation = _sessionGeneration;
    final answers = <SyncJobCancelOutcome, SyncJobCancelResult>{};
    final remaining = <(String, WalStorage)>{};
    var complete = true;
    final syncs = _walService.getSyncs();
    for (final target in selection) {
      if (!_isCurrent(generation)) return (complete: false, answers: const <SyncJobCancelResult>[]);
      final wal = target.wal;
      if (!target.unchanged || !derivedWals.rowsForIds({target.id}).any((w) => identical(w, wal))) {
        complete = false;
        continue;
      }
      remaining.add((target.id, target.storage));
      try {
        final answer = await syncs.deleteWal(wal);
        if (answer is SyncJobCancelResult) answers[answer.outcome] = answer;
      } catch (error) {
        Logger.debug('Offline Sync delete failed: $error');
        complete = false;
      }
    }
    if (_isCurrent(generation) && selection.any((item) => walIsOnDevice(item.wal))) {
      try {
        await syncs.refreshWalsFromDevice(firmwareVersion: firmwareVersion);
      } catch (error) {
        Logger.debug('Offline Sync could not verify device deletion: $error');
        complete = false;
      }
    }
    await _refreshWals(generation);
    if (!_isCurrent(generation)) return (complete: false, answers: const <SyncJobCancelResult>[]);
    if (allWals.any((w) => remaining.contains((w.id, w.storage)))) complete = false;
    return (complete: complete, answers: answers.values);
  }
}
