part of 'local_wal_sync.dart';

/// Recordings the reader discarded (Undo on Home's recording bar). The live frames still in memory,
/// when they belong to the recording, and every WAL tagged with it go, in memory or on disk, so
/// offline sync can never turn the recording into a conversation. A WAL that is uploading at the
/// time is never picked again: once its upload settles the next sync pass deletes it, and if the
/// upload landed first, the server-side delete of the recording covers it.
extension _WalDiscard on LocalWalSyncImpl {
  Future<int> _discardRecording(String recordingSessionId) {
    final generation = _sessionGeneration;
    return _enqueueBuffer(() async {
      if (!_isCurrent(generation) || recordingSessionId.isEmpty) return 0;
      if (_activeRecordingSessionId == recordingSessionId && _deviceId == 'phone-mic') {
        _frames = [];
        _frameSynced = [];
        _pendingPhoneOnly = false;
      }
      _discardedRecordingSessionIds.add(recordingSessionId);
      final removed = await _deleteDiscardedWals(generation);
      Logger.debug('discardRecording: removed $removed WALs of the discarded recording');
      return removed;
    });
  }

  /// Runs before the deletion marker of card [id] is retired. The mark on its rows stays, so neither a
  /// restart nor a failed job sends that audio again; the files stay too. False keeps the marker.
  Future<bool> _settleDeletedCard(String owner, String id) async {
    if (!_walReady.isCompleted) return false;
    final generation = _sessionGeneration;
    final time = SharedPreferencesUtil().deletedConversationTimes(owner)[id];
    bool ofCard(Wal wal) =>
        _walOwnedBy(wal, owner) && (wal.conversationId == id || (time != null && _recordedDuring(wal, time)));
    if (!_ledgerRows.any(ofCard)) return true;
    try {
      return await _enqueueBuffer(() async {
        if (!_isCurrent(generation)) return false;
        _ledgerRows.where(ofCard).toList().forEach(_markCardDeleted);
        final saved = await _saveWalsToFile(generation);
        _notifyUpdated(generation);
        return saved;
      });
    } catch (error) {
      Logger.debug('Deleted card mark failed: ${error.runtimeType}');
      return false;
    }
  }

  void _markCardDeleted(Wal wal) {
    if (wal.status != WalStatus.miss || wal.isSyncing || !wal.canAttemptCloudUpload) {
      if (!wal.ofDeletedConversation) wal.onDeviceUploadFailure = WalProcessingPolicy.conversationDeleted;
      return;
    }
    wal.onDeviceUploadFailure = WalProcessingPolicy.conversationDeletedUnsent;
    wal.status = WalStatus.synced;
    if (wal.syncedAt == 0) wal.syncedAt = _now().millisecondsSinceEpoch ~/ 1000;
  }

  /// Undoes [_markCardDeleted] on the files that a deletion held by its time alone, once a conversation next to it
  /// has loaded. A file linked to a card, one the server took, and one whose saved time is gone keep the mark.
  Future<void> _releaseKeptRecordings(String owner) async {
    final generation = _sessionGeneration;
    await _walReady.future;
    if (!_isCurrent(generation)) return;
    bool unsent(Wal wal) =>
        wal.onDeviceUploadFailure == WalProcessingPolicy.conversationDeletedUnsent ||
        wal.ofDeletedConversation && wal.status != WalStatus.synced && wal.status != WalStatus.uploaded;
    List<Wal> released() {
      final times = SharedPreferencesUtil().deletedConversationTimes(owner).values;
      return [
        for (final wal in _ledgerRows)
          if (unsent(wal) &&
              !wal.audioReclaimed &&
              _walOwnedBy(wal, owner) &&
              times.any((time) => _recordedDuring(wal, time, nextToKept: true)) &&
              !times.any((time) => _recordedDuring(wal, time)))
            wal,
      ];
    }

    if (released().isEmpty) return;
    try {
      await _enqueueBuffer(() async {
        if (!_isCurrent(generation)) return;
        for (final wal in released()) {
          wal.onDeviceUploadFailure = null;
          if (wal.status != WalStatus.synced) continue;
          wal.status = WalStatus.miss;
          wal.syncedAt = 0;
        }
        await _saveWalsToFile(generation);
        _notifyUpdated(generation);
      });
    } catch (error) {
      Logger.debug('Kept recording release failed: ${error.runtimeType}');
    }
  }

  bool _isDiscardedRecording(Wal wal) {
    final session = wal.recordingSessionId;
    return session != null && _discardedRecordingSessionIds.contains(session);
  }

  /// Finishes what a discard or a card deletion had to leave because it was uploading, once that
  /// upload has settled.
  Future<void> _dropDiscardedWals(int generation) async {
    final deleted = _autoUploadCandidateWals()
        .where((w) => w.status == WalStatus.miss && !w.isSyncing && w.canAttemptCloudUpload && _uploadTargetDeleted(w))
        .toList();
    if (deleted.isNotEmpty) {
      await _enqueueBuffer(() async {
        deleted.forEach(_markCardDeleted);
        await _saveWalsToFile(generation);
      });
    }
    if (_discardedRecordingSessionIds.isEmpty) return;
    await _enqueueBuffer(() => _deleteDiscardedWals(generation));
  }

  Future<int> _deleteDiscardedWals(int generation) async {
    if (!_isCurrent(generation)) return 0;
    var removed = 0;
    final uploading = <String>{};
    for (final wal in List<Wal>.of(_wals)) {
      if (!_isDiscardedRecording(wal)) continue;
      if (wal.isSyncing) {
        uploading.add(wal.recordingSessionId!);
        continue;
      }
      if (await _deleteWal(wal, generation: generation)) removed++;
    }
    // A recording with nothing left uploading needs no more watching.
    _discardedRecordingSessionIds.retainWhere(uploading.contains);
    if (removed > 0) await _saveWalsToFile(generation);
    _notifyUpdated(generation);
    return removed;
  }
}
