// Routes encoded audio from every live input to the shared capture destinations.
// WAL admission and live delivery use the same packets.
part of 'capture_controller.dart';

extension _CaptureFrameRouting on CaptureController {
  bool get _sendsLive =>
      _socketRouteCurrent &&
      _socket?.state == SocketServiceState.connected &&
      !OnDeviceTranscriptionController.instance.shouldKeepAudioLocal;

  @hotPath
  void _consumeCaptureFrames({
    required String deviceId,
    required BleAudioCodec codec,
    required List<WalFrame> frames,
    required List<int> payload,
    required bool journalEligible,
    int? packetIndex,
    int? fragmentIndex,
    bool microphone = false,
  }) {
    _syncCaptureRoute();
    if (journalEligible) _captureFrameListeners.emit(payload, null);
    _checkLocalPreviewGate(codec);

    // Keep pendant frames durable until a ConversationEvent confirms a
    // transcript. In batch mode the native layer owns the file instead.
    // Decided before Standard batch routing: a batch that owns every frame from
    // the first must not leave WAL support unset (the park would never engage).
    var checkWalSupported = !_preferences.batchModeEnabled &&
        (microphone || _recordingDevice?.type == DeviceType.omi || _recordingDevice?.type == DeviceType.openglass) &&
        codec.isOpusSupported();
    if (checkWalSupported != _isWalSupported) {
      setIsWalSupported(checkWalSupported);
    }

    // Batch routing happens before either ordinary WAL or WS ownership.
    // A journal refusal leaves this frame on the normal capture path.
    if (journalEligible && _mobileStandardBatch != null) {
      final batched = _mobileStandardBatch!.route(
        payload,
        codec: codec,
        realtimeConsumer: LocalSttCustody.keepsPhoneAudio ||
            OnDeviceTranscriptionController.instance.shouldKeepAudioLocal ||
            // Command audio is already copied into _commandBytes above; a
            // local-preview session keeps journaling it like any frame.
            (_voiceCommandSession != null && !_localPreview.admitted) ||
            deviceOnboardingProvider?.isOnboardingActive == true ||
            _socket?.customSttMode == true ||
            _preferences.batchModeEnabled ||
            !_preferences.autoSyncOfflineRecordings ||
            (!microphone && _recordingDevice?.type != DeviceType.omi),
        geolocation: _sessionGeolocation,
        recordingSessionId: activeRecordingId,
        windowRevision: _conversationWindowRevision,
        deviceId: deviceId,
        packetCounter: packetIndex,
        fragmentIndex: fragmentIndex,
        microphone: microphone,
        micSampleStart: microphone ? frames.single.micSampleStart : null,
        micEpoch: microphone ? frames.single.micEpoch : null,
      );
      // No wall timer: the silence end is checked as packets arrive.
      if (batched) {
        if (microphone) _micUsedBatch = true;
        if (homeRowTelemetry case final telemetry?) {
          if (_homeCaptureKey case final key?) telemetry.batchFrame(key);
        }
        _reportCaptureEnd(_captureEnd.packet(activeRecordingId, _batchSilenceNow()));
      }
      // The End's closing packet went into the batch file: seal it there and upload it now.
      if (batched && packetIndex != null && _pendingEnd?.closedBy(packetIndex) == true) _closeEndInBatch(_pendingEnd!);
      if (batched != _mobileBatchOwnsSocketAudio) {
        _mobileBatchOwnsSocketAudio = batched;
        final handle = _wedgeSession?.handle;
        if (handle != null && handle >= 0) _wedgeMonitor.setTranscriptExpected(handle, !batched);
      }
      if (batched) {
        FullPhoneNotice.instance.onFrameAccepted();
        return;
      }
    }

    // Local safety copy. A connected socket proves only that send() accepted
    // bytes locally; it does not prove the server produced a transcript.
    // Process bytes through audio source and feed to WAL
    WalFrame? positionedFrame;
    // Confirmed custody: only frames the safety WAL actually kept may be
    // held off the socket by the local-preview paths.
    var walAccepted = false;
    if (_isWalSupported) {
      final phone = _wal.getSyncs().phone;
      walAccepted = frames.isNotEmpty && phone is LocalWalSyncImpl;
      for (final frame in frames) {
        final positioned = phone.onFrameCaptured(frame, captureRoot: _captureEvidenceRoot);
        if (frames.length == 1) positionedFrame = positioned;
        if (phone is LocalWalSyncImpl && !phone.lastFrameAccepted) walAccepted = false;
      }
      if (frames.isNotEmpty && phone is LocalWalSyncImpl) {
        if (walAccepted || !phone.storageRefusedFrame || (!microphone && _sendsLive)) {
          FullPhoneNotice.instance.onFrameAccepted();
        } else {
          final recording = activeRecordingId;
          final bytes = payload.length;
          FullPhoneNotice.instance.onSoundRefused(
            capture: (deviceId, recording, phone.sessionGeneration, _preferences.uid),
            microphone: microphone,
            requiredFreeBytes: phone.requiredFrameSpace(bytes),
            stillBlocked: () async =>
                await phone.cannotSaveFrame(bytes) && (microphone || (activeRecordingId == recording && !_sendsLive)),
          );
        }
      }
    }

    if (_lockedPark.parked && frames.isNotEmpty) {
      _checkParkedCustody(walAccepted, payload);
    } else if (!walAccepted &&
        _lockedPark.awaitingReconnect &&
        frames.isNotEmpty &&
        _socket?.state != SocketServiceState.connected) {
      _lockedPark.holdRefusedFrame(payload);
    }
    if (microphone && !walAccepted) throw StateError('Microphone audio could not be journaled');

    // Send WS. A local-preview socket may hold the frame until its verdict.
    if (_sendsLive) {
      _localPreview.routePendant(
        HeldPendantFrame(payload, positionedFrame, walAccepted, _now(), packetIndex),
        socketDeclared: _socket?.localPreview == true,
        send: _sendPendantToSocket,
      );
    }
  }
}
