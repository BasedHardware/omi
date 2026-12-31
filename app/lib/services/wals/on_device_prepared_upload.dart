part of 'local_wal_sync.dart';

extension PreparedSegmentCustody on LocalWalSyncImpl {
  /// Only a build with the retired continuation upload wrote a prepared snapshot. The runner
  /// rejects such a WAL once: the snapshot is dropped, the audio file stays.
  Future<bool> rejectDisabledPreparedUpload(Wal wal, int generation) async {
    if (!_isCurrent(generation) || !_wals.contains(wal) || wal.onDevicePreparedUpload == null) return false;
    final prepared = wal.onDevicePreparedUpload;
    final status = wal.status;
    final reason = wal.onDeviceUploadFailure;
    wal.onDevicePreparedUpload = null;
    wal.onDeviceUploadFailure = 'continuation_disabled';
    wal.markUploadRejected();
    try {
      if (!await _saveWalsToFile(generation)) throw StateError('WAL owner changed');
    } catch (_) {
      wal.onDevicePreparedUpload = prepared;
      wal.status = status;
      wal.onDeviceUploadFailure = reason;
      rethrow;
    }
    _notifyUpdated(generation);
    return true;
  }
}

/// Decoded transcripts wait beside their audio in the WAL index and leave with the same row.
extension OnDeviceTranscriptCustody on LocalWalSyncImpl {
  /// Saves decoded transcripts in one index commit. Audio and custody are unchanged.
  Future<bool> saveOnDeviceTranscripts(Map<Wal, Map<String, dynamic>> transcripts, int generation) async {
    if (!_isCurrent(generation)) return false;
    var changed = false;
    for (final MapEntry(key: wal, value: transcript) in transcripts.entries) {
      // Deleted, or handed back to the cloud path while it was being decoded.
      if (!_wals.contains(wal) || !wal.onDeviceOnly) continue;
      wal.onDeviceTranscript = transcript;
      changed = true;
    }
    return !changed || await _saveWalsToFile(generation);
  }

  /// Saved words leave with the account; its audio stays parked and is decoded again after the next
  /// sign-in. An id the server already accepted stays, so that upload cannot repeat under a new one.
  bool _dropOnDeviceTranscriptsForSignOut() {
    var dropped = false;
    for (final wal in _wals) {
      final transcript = wal.onDeviceTranscript;
      if (transcript == null) continue;
      final session = transcript['session'];
      wal.onDeviceTranscript = session == null ? null : {'session': session};
      dropped = true;
    }
    return dropped;
  }

  /// The server says the user deleted the conversation of [members]. They are finished: nothing is
  /// uploaded or shown again. Automatic cleanup keeps the files: the server never confirmed the audio.
  Future<bool> settleDeletedOnDeviceRecordings(List<Wal> members, int generation) async {
    if (!_isCurrent(generation) || members.any((wal) => !_wals.contains(wal) || !wal.onDeviceOnly)) return false;
    final syncedAt = _now().millisecondsSinceEpoch ~/ 1000;
    for (final wal in members) {
      wal.onDeviceTranscript = null;
      wal.onDeviceUploadFailure = WalProcessingPolicy.conversationDeleted;
      wal.status = WalStatus.synced;
      if (wal.syncedAt == 0) wal.syncedAt = syncedAt;
    }
    await _saveWalsToFile(generation);
    // Audio the server still holds for this recording must not bring the conversation back.
    await _enqueueServerCancelAfterLocalConfirm(members, generation);
    _notifyUpdated(generation);
    return true;
  }
}
