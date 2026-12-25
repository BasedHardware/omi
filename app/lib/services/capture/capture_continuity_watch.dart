part of 'capture_controller.dart';

/// Feeds [CaptureContinuityMonitor]: every check reports whether a connected
/// pendant that should be captured has capture's audio subscription. The
/// timer runs only while a pendant is connected, so an idle app holds none.
extension _CaptureContinuityWatch on CaptureController {
  void _syncContinuityWatch() {
    if (_captureControllerDisposed) return;
    if (_recordingDevice == null) {
      _continuityTimer?.cancel();
      _continuityTimer = null;
      PendantJournal.instance.disconnect(this, keepSending: true);
      // Resolves an open episode: no pendant, nothing to capture.
      _observeContinuity();
      return;
    }
    unawaited(PendantJournal.instance.prepare());
    // A live subscription rules out connected_not_capturing. Its removal re-arms
    // the watchdog even in the background, including a start that never completes.
    if (_appSuspended && _bleBytesStream != null && LockedParkV2.enabled) {
      _continuityTimer?.cancel();
      _continuityTimer = null;
      _observeContinuity();
      return;
    }
    _continuityTimer ??= lifetime.periodic(CaptureContinuityMonitor.checkInterval, (_) => _observeContinuity());
  }

  void _observePendantSubscription() {
    CaptureIntervals.active?.listen(
        _preferences.uid,
        _recordingDevice?.type == DeviceType.omi &&
            _bleBytesStream != null &&
            !isPaused &&
            !_omiCallActive &&
            !_preferences.batchModeEnabled &&
            !_preferences.useCustomStt &&
            !LocalSttCustody.keepsPhoneAudio &&
            !OnDeviceTranscriptionController.instance.shouldKeepAudioLocal);
  }

  void _observeContinuity() {
    if (_captureControllerDisposed) return;
    final device = _recordingDevice;
    try {
      _observePendantSubscription();
      CaptureContinuityMonitor.instance.observe(CaptureContinuityProbe(
        deviceId: device?.id,
        source: (device == null ? null : conversationSourceForDeviceType(device.type)) ?? 'none',
        captureExpected: device != null && _orphanAudioAdmitted(device.id) && !isPaused,
        capturing: _bleBytesStream != null,
        phase: _capture.stagedReadModel.phase.name,
        syncFenced: SyncWakeScope.syncOnly,
      ));
    } catch (error) {
      Logger.debug('[Capture] continuity check failed: $error');
    }
  }
}
