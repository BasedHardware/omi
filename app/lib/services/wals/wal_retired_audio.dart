part of 'local_wal_sync.dart';

/// These rows stay outside the next account's capture and upload lists.
/// The ordinary flush releases their payloads only after index commit.
extension RetiredCaptureAudio on LocalWalSyncImpl {
  Future<bool> preservePreviewTail({
    required String owner,
    required String? recording,
    required BleAudioCodec codec,
    required List<(List<int>, DateTime)> frames,
  }) async {
    final wal = Wal(
      ownerUid: owner,
      recordingSessionId: recording,
      device: 'omimobilebatch${const Uuid().v4().replaceAll('-', '')}',
      deviceModel: 'Omi',
      codec: codec,
      timerStart: frames.first.$2.millisecondsSinceEpoch ~/ 1000,
      seconds: (frames.length / codec.getFramesPerSecond()).ceil(),
      totalFrames: frames.length,
      data: [for (final frame in frames) frame.$1],
      status: WalStatus.miss,
    );
    _pendingRetiredAudio.add(wal);
    _retiredWals.add(wal);
    final generation = _sessionGeneration;
    try {
      await _enqueueBuffer(() => _flush(generation));
    } catch (_) {
      // The ordinary flush will retry this same owner-stamped row.
    }
    if (wal.data.isEmpty) return true;
    Logger.warning('[LivePreview] ${frames.length} suppressed frames awaiting account-change retry');
    return false;
  }

  /// Detach accepted audio from a retiring generation before it clears its frame list.
  /// The next flush writes these same WAL objects, even while another account is signed in.
  void parkMicrophoneTailForRetry({required String owner, required String recording}) {
    if (_deviceId == 'phone-mic' && _recordingOwner == owner && _activeRecordingSessionId == recording) {
      _sealCurrentSession(_sessionGeneration, retainUnconfirmed: true, notifyListeners: false);
    }
    final pending = _wals
        .where((w) =>
            w.device == 'phone-mic' && w.ownerUid == owner && w.recordingSessionId == recording && w.data.isNotEmpty)
        .toList();
    _pendingRetiredAudio.addAll(pending);
    _wals.removeWhere(pending.contains);
    _retiredWals.addAll(pending);
  }
}
