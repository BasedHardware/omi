// Recording-level actions for Offline Sync. Keep the original file selection
// and the provider session fixed even when the first action removes the row.
part of 'sync_provider.dart';

/// Snapshot taken before confirmation. A file that changed owner, location
/// or upload state afterwards is no longer covered by that confirmation.
class RecordingDeleteTarget {
  RecordingDeleteTarget(this.wal)
      : account = SharedPreferencesUtil().uid,
        session = SharedPreferencesUtil().accountSession,
        id = wal.id,
        storage = wal.storage,
        status = wal.status,
        job = wal.jobId,
        owner = wal.ownerUid,
        path = wal.filePath;
  final Wal wal;
  final String id, account;
  final int session;
  final WalStorage storage;
  final WalStatus status;
  final String? job, owner, path;

  bool get sessionCurrent =>
      account == SharedPreferencesUtil().uid && session == SharedPreferencesUtil().accountSession;

  bool get unchanged =>
      sessionCurrent &&
      !wal.isSyncing &&
      wal.id == id &&
      wal.storage == storage &&
      wal.status == status &&
      wal.jobId == job &&
      wal.ownerUid == owner &&
      wal.filePath == path;

  bool stillListedBy(SyncProvider provider) =>
      unchanged &&
      (provider.derivedWals.rowsForIds({id}).any((row) => identical(row, wal)) ||
          provider.syncedHistory?.holds(wal) == true);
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
  /// Batches uploaded local files sharing one server job into a single
  /// cancellation tombstone so a fenced server reply never requeues selected
  /// siblings for re-upload, and refreshes the inventory once for the whole
  /// selection. Never continue across sign-out.
  Future<({bool complete, Iterable<SyncJobCancelResult> answers})> deleteRecordingFiles(
    List<RecordingDeleteTarget> selection, {
    String? firmwareVersion,
  }) async {
    final generation = _sessionGeneration;
    bool current() => _isCurrent(generation) && selection.first.sessionCurrent;
    const interrupted = (complete: false, answers: <SyncJobCancelResult>[]);
    if (selection.isEmpty || !current()) return interrupted;
    final answers = <SyncJobCancelOutcome, SyncJobCancelResult>{};
    final remaining = <(String, WalStorage)>{};
    var complete = true;
    final syncs = _walService.getSyncs();
    final phoneSync = syncs is WalSyncs ? syncs.phone : null;

    // Group confirmed uploaded local WALs by shared job ID so every selected
    // member is recorded in the tombstone before server cancellation runs.
    final groupedUploaded = <String, List<RecordingDeleteTarget>>{};
    final standalone = <RecordingDeleteTarget>[];
    for (final target in selection) {
      final job = target.job;
      if (phoneSync != null &&
          !walIsOnDevice(target.wal) &&
          target.status == WalStatus.uploaded &&
          job != null &&
          job.isNotEmpty) {
        groupedUploaded.putIfAbsent(job, () => <RecordingDeleteTarget>[]).add(target);
      } else {
        standalone.add(target);
      }
    }

    for (final entry in groupedUploaded.entries) {
      if (!current()) return interrupted;
      final confirmed = <Wal>[];
      for (final target in entry.value) {
        final wal = target.wal;
        if (!target.unchanged || !derivedWals.rowsForIds({target.id}).any((w) => identical(w, wal))) {
          complete = false;
          continue;
        }
        remaining.add((target.id, target.storage));
        confirmed.add(wal);
      }
      if (confirmed.isEmpty) continue;
      try {
        final answer = await phoneSync!.deleteUploadedJobWals(confirmed, entry.key);
        if (answer != null) answers[answer.outcome] = answer;
      } catch (error) {
        Logger.debug('Offline Sync grouped delete failed: $error');
        complete = false;
      }
    }

    for (final target in standalone) {
      if (!current()) return interrupted;
      final wal = target.wal;
      // A loaded history row lives only in SQLite; deleteWal reads it in and matches it there.
      if (!target.stillListedBy(this)) {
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
    if (!current()) return interrupted;
    if (selection.any((item) => walIsOnDevice(item.wal))) {
      try {
        await syncs.refreshWalsFromDevice(firmwareVersion: firmwareVersion);
      } catch (error) {
        Logger.debug('Offline Sync could not verify device deletion: $error');
        complete = false;
      }
    }
    if (!current()) return interrupted;
    await _refreshWals(generation);
    if (!current()) return interrupted;
    if (allWals.any((w) => remaining.contains((w.id, w.storage)))) complete = false;
    return (complete: complete, answers: answers.values);
  }
}
