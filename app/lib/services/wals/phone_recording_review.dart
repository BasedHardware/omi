part of 'local_wal_sync.dart';

/// A single-use approval of the rows behind the displayed amount. No wildcard
/// over future arrivals, and no preference that could outlive this account.
class PhoneRecordingReview {
  PhoneRecordingReview._(this._ledger, this._owner, this._generation, this._revision, this._rows)
      : seconds = _rows.keys.fold<int>(0, (sum, w) => sum + w.seconds);

  final LocalWalSyncImpl _ledger;
  final String _owner;
  final int _generation;
  final int _revision;
  final Map<Wal, int> _rows;
  bool _used = false;
  final int seconds;
  int get count => _rows.length;
}

// The view and the confirmation use the same filter. Build the costly
// cross-recording facts once per ledger revision, never on every widget rebuild.
// Time, owner, claims, active capture and reservations are checked on each read.
class _PhoneReviewIndex {
  final (int, int) key;
  final List<Wal> candidates;
  _PhoneReviewIndex(this.key, this.candidates);

  factory _PhoneReviewIndex.build((int, int) key, List<Wal> rows) {
    final seen = <String>{}, collisions = <String>{}, linkedSessions = <String>{};
    for (final w in rows) {
      for (final key in [
        'id:${w.id}',
        if (w.filePath != null) 'file:${path.basename(w.filePath!)}',
        if (w.fileSha256 != null) 'digest:${w.fileSha256}'
      ]) {
        if (!seen.add(key)) collisions.add(key);
      }
      if (w.recordingSessionId != null && w.hasTranscriptionEvidence) linkedSessions.add(w.recordingSessionId!);
    }
    return _PhoneReviewIndex(key, [
      for (final w in rows)
        if (w.capturedOnDeviceOnly == true &&
            w.filePath != null &&
            !linkedSessions.contains(w.recordingSessionId) &&
            !collisions.contains('id:${w.id}') &&
            !collisions.contains('file:${path.basename(w.filePath!)}') &&
            (w.fileSha256 == null || !collisions.contains('digest:${w.fileSha256}')))
          w,
    ]);
  }
}

extension PhoneRecordingRecovery on LocalWalSyncImpl {
  bool get canReviewPhoneRecordings => _reviewAllowed && _reviewable(_currentWalOwnerUid()).isNotEmpty;

  bool get _reviewAllowed {
    final prefs = SharedPreferencesUtil.rawPreferences;
    if (prefs == null ||
        SharedPreferencesUtil().sttWritePending ||
        _initialIndexAdmissionPending ||
        _currentWalOwnerUid() == 'legacy' ||
        _cloudUploadNeedsHold(prefs) ||
        _keepEverythingOnDeviceEnabled()) {
      return false;
    }
    final allowance = TranscriptionAllowanceCache.currentWithin(SttModeResolver.onDeviceSnapshotMaxAge, now: _now());
    return allowance != null &&
        allowance.isManaged &&
        (allowance.remainingSeconds == null || allowance.remainingSeconds! > 0);
  }

  // A time-based id is not unique on older ledgers. An alias, a replay, or a
  // conversation already known for a sibling must never become a second upload.
  Iterable<Wal> _reviewable(String owner) sync* {
    final now = _now().millisecondsSinceEpoch ~/ 1000;
    final key = (_activeWals.revision, _indexInventory.changes);
    if (_phoneReviewIndex?.key != key) _phoneReviewIndex = _PhoneReviewIndex.build(key, _wals);
    for (final w in _phoneReviewIndex!.candidates) {
      if (w.timerStart <= now - serverSyncLookbackSeconds ||
          w.timerStart > now ||
          w.ownerUid != owner ||
          !w.canReviewPhoneAudio ||
          _claimedForOnDevice(w) ||
          _isDiscardedRecording(w) ||
          _conversationWalReservations[w] != null ||
          (w.recordingSessionId != null && w.recordingSessionId == _activeRecordingSessionId)) {
        continue;
      }
      yield w;
    }
  }

  PhoneRecordingReview? reviewPhoneRecordings() {
    if (!_reviewAllowed) return null;
    final owner = _currentWalOwnerUid();
    final rows = {for (final w in _reviewable(owner)) w: w.persistentFingerprint};
    return rows.isEmpty
        ? null
        : PhoneRecordingReview._(this, owner, _sessionGeneration, SharedPreferencesUtil().sttRevision, rows);
  }

  Future<bool> confirmPhoneRecordings(PhoneRecordingReview review) async {
    bool current() =>
        identical(review._ledger, this) &&
        _isCurrent(review._generation) &&
        review._owner == _currentWalOwnerUid() &&
        review._revision == SharedPreferencesUtil().sttRevision &&
        _reviewAllowed;
    if (review._used || !current()) return false;
    review._used = true;
    final rows = review._rows;
    try {
      // Check files outside the capture I/O queue. No await between the last
      // eligibility check and taking the rows out of the local runner.
      final directory = await getApplicationDocumentsDirectory();
      for (final w in rows.keys) {
        final name = w.filePath;
        if (name == null || await File(path.join(directory.path, path.basename(name))).length() <= 0) return false;
      }
      final released = await _releasePhoneRows(rows.keys, review._generation, validate: () {
        if (!current()) return false;
        final eligible = _reviewable(review._owner).toSet();
        return rows.entries.every((e) => eligible.contains(e.key) && e.key.persistentFingerprint == e.value);
      });
      return released == review.count && review._owner == _currentWalOwnerUid();
    } catch (error) {
      Logger.debug('Phone recording review failed: ${error.runtimeType}');
      return false;
    }
  }
}
