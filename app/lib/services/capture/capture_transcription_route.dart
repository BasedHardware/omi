// Owns the capture side of switching transcription sources.
// Invalidate old socket delivery at the frame boundary, then reconnect in session order.
part of 'capture_controller.dart';

extension _CaptureTranscriptionRoute on CaptureController {
  Future<void> _sealSttRoute() async {
    if (_captureControllerDisposed) return;
    _lockedPark.unpark('route_changed');
    if (_microphone != null || _bleBytesStream != null || _captureInstance?.state.active != null) {
      await _mobileStandardBatch?.finishRecording();
      final phone = _wal.getSyncs().phone;
      if (phone is LocalWalSyncImpl) await phone.sealForRouteChange();
      if (_lockedPark.hasRefusedFrames) throw StateError('Audio is still waiting for durable storage');
    }
    if (_preferences.getBool('nativeBleStreamingEnabled') &&
        !await _preferences.saveBool('nativeBleStreamingEnabled', false)) {
      throw StateError('Could not pause background streaming');
    }
  }

  // A tap can deliver frames before socket setup, while offline, or between
  // a preference write and the queued settings event. Never decode settings
  // on the packet hot path unless the selected configuration changed.
  void _syncCaptureRoute() {
    final revision = _preferences.sttRevision;
    if (_captureSttRevision == revision) return;
    _captureSttRevision = revision;
    LocalSttCustody.selectedLocalRoute = _preferences.onDeviceSttSelected;
  }

  bool get _socketRouteCurrent =>
      _socket != null &&
      _socketSttRevision[_socket!] == _preferences.sttRevision &&
      _lastPublishedSocketOnDeviceLiveStt == LocalSttCustody.keepsPhoneAudio;

  Future<void> _transcriptionSettingsChangedBody() async {
    Logger.debug("Transcription settings changed, refreshing socket connection");
    _syncCaptureRoute();
    _refreshLimitlessCustomLiveWatch();
    await _reconcileNativeBackgroundStreamingPolicy();

    if (_microphone != null) {
      await _abandonTranscriptionSocket(reason: 'transcription settings changed');
      await _connectMicrophoneSocket();
      return;
    }
    final device = _recordingDevice;
    final stagedPhase = _capture.stagedReadModel.phase;
    final pendantStreamPhase = stagedPhase == CapturePhase.pendantLive || stagedPhase == CapturePhase.pendantPaused;
    if (device != null && pendantStreamPhase && _pendantSuspension == null) {
      if (isPaused) return;
      final deviceRevision = _deviceIdentityRevision;
      await _abandonTranscriptionSocket(reason: 'transcription settings changed');
      BleAudioCodec codec = await _getAudioCodec(device.id);
      if (_recordingDevice?.id != device.id ||
          _deviceIdentityStale(deviceRevision) ||
          _pendantSuspension != null ||
          _capture.stagedReadModel.phase != stagedPhase ||
          _capture.stagedReadModel.callActive) {
        return;
      }
      await _initiateWebsocket(audioCodec: codec, force: true, source: _getConversationSourceFromDevice());
      return;
    }
  }
}
