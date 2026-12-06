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
