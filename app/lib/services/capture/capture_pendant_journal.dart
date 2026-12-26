// Saves an enrolled pendant recording in the pendant journal instead of the local safety copy.
// Live delivery is unchanged: the socket gets the same bytes once, at the position the journal committed.
part of 'capture_controller.dart';

extension _PendantJournalCapture on CaptureController {
  /// Whether the pendant journal may save this recording's next frame. Null: not this frame.
  bool? _journalEligible(String deviceId, BleAudioCodec codec) {
    final device = _recordingDevice;
    if (_captureControllerDisposed ||
        device == null ||
        device.id != deviceId ||
        device.type != DeviceType.omi ||
        codec != BleAudioCodec.opusFS320 ||
        _preferences.uid.isEmpty ||
        isPaused ||
        _omiCallActive ||
        _preferences.batchModeEnabled ||
        _shouldEnableNativeBackgroundStreaming ||
        _preferences.customSttConfig.isEnabled ||
        _socket?.customSttMode == true ||
        OnDeviceTranscriptionController.instance.shouldKeepAudioLocal ||
        deviceOnboardingProvider?.isOnboardingActive == true) {
      return false;
    }
    // A parked uplink has no socket to confirm anything. Its upload bursts own that audio until it returns.
    return _lockedPark.parked ? null : PendantJournal.instance.host.cloudStorageOn();
  }

  /// Saves [frame] once, in the journal or in the safety copy, and returns it at its source position.
  (WalFrame, {bool inJournal}) _saveCaptureFrame(
      LocalWalSync phone, WalFrame frame, String deviceId, BleAudioCodec codec, int? fragment) {
    final root = _captureEvidenceRoot;
    final journal = PendantJournal.instance;
    if (fragment == null ||
        phone is! LocalWalSyncImpl ||
        !journal.admits(this, activeRecordingId ?? root, () => _journalEligible(deviceId, codec))) {
      return (phone.onFrameCaptured(frame, captureRoot: root), inJournal: false);
    }
    final owner = _preferences.uid;
    final live = _socketRouteCurrent && _socket?.state == SocketServiceState.connected;
    var inJournal = false;
    final positioned = phone.onJournalFrame(
      frame,
      captureRoot: root,
      commit: (positioned) => inJournal = journal.keep(
        (
          owner: owner,
          captureRoot: positioned.captureRoot!,
          clockEpoch: positioned.sourceClockEpoch!,
          recording: activeRecordingId ?? '',
          device: deviceId,
          deviceModel: _activeSource?.deviceModel,
        ),
        positioned.sourceFramePosition!,
        positioned.payload,
        fragment: fragment,
        live: live,
      ),
    );
    return (positioned, inJournal: inJournal);
  }
}
