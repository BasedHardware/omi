part of 'capture_controller.dart';

/// Terminal outcomes for a submitted pendant question. Capture and the tutorial
/// share this path; chat-list projections never establish completion.
/// Written by iOS `OmiBluetoothLaunchDiagnostics.recordButtonTapBeforeFlutter`.
const _buttonTapsBeforeEngineKey = 'pendantButtonTapsBeforeFlutter';

extension _CaptureVoiceQuestions on CaptureController {
  void _recordPendantVoiceQuestionDrop(PendantVoiceQuestionDroppedReason reason) {
    Logger.warning('Pendant voice question dropped: ${reason.wireName}');
    const TypedEvents().emit(PendantVoiceQuestionDropped(reason: reason));
  }

  /// iOS native counts single taps that arrived while no Flutter engine ran (a Bluetooth background
  /// relaunch has no scene). Report them as drops once this engine is up, then clear the count.
  void _reportButtonTapsBeforeEngine() {
    final count = _preferences.getInt(_buttonTapsBeforeEngineKey);
    if (count <= 0) return;
    unawaited(_preferences.remove(_buttonTapsBeforeEngineKey));
    for (var i = 0; i < count && i < 50; i++) {
      _recordPendantVoiceQuestionDrop(PendantVoiceQuestionDroppedReason.noFlutterEngine);
    }
  }

  // Start a 15s timeout timer for voice commands - auto-ends if user forgets to tap again
  void _startVoiceCommandTimeout(String deviceId) {
    _voiceCommandTimeoutTimer?.cancel();
    _voiceCommandTimeoutTimer = _scheduling.once(const Duration(seconds: 15), () {
      debugPrint("Voice command timeout - auto-ending session after 15s");
      if (_voiceCommandSession != null) {
        _endVoiceCommandSession(deviceId, autoSubmitted: true);
      }
    });
  }

  Future<void> _processVoiceCommandBytes(
    String deviceId,
    List<List<int>> data, {
    bool allowWhenDisabled = false,
    bool stoppedByTap = false,
  }) async {
    final submissionGeneration = _voiceCommandSubmissionGeneration;
    final deviceRevision = _deviceIdentityRevision;
    final tutorial = allowWhenDisabled ? deviceOnboardingProvider : null;
    final attempt = tutorial?.questionAttempt;
    bool isCurrent() =>
        !_captureControllerDisposed &&
        submissionGeneration == _voiceCommandSubmissionGeneration &&
        (tutorial == null ||
            (identical(tutorial, deviceOnboardingProvider) && tutorial.acceptsQuestionResult(attempt!)));
    void finish(VoiceQuestionResult result) {
      if (isCurrent()) tutorial?.onVoiceQuestionFinished(result, attempt!);
    }

    if (_omiButtonActionsDisabled && !allowWhenDisabled) {
      _recordPendantVoiceQuestionDrop(PendantVoiceQuestionDroppedReason.actionsDisabled);
      return;
    }
    if (data.isEmpty) {
      _recordPendantVoiceQuestionDrop(PendantVoiceQuestionDroppedReason.emptyFrames);
      finish(const VoiceQuestionResult.failed(VoiceQuestionFailure.noSpeech));
      return;
    }
    if (_recordingDevice?.id != deviceId) {
      _recordPendantVoiceQuestionDrop(PendantVoiceQuestionDroppedReason.noDevice);
      finish(const VoiceQuestionResult.failed(VoiceQuestionFailure.unavailable));
      return;
    }
    late final BleAudioCodec codec;
    try {
      codec = await _getAudioCodec(_recordingDevice!.id).timeout(const Duration(seconds: 10));
    } catch (_) {
      _recordPendantVoiceQuestionDrop(PendantVoiceQuestionDroppedReason.codecLookupFailed);
      finish(const VoiceQuestionResult.failed(VoiceQuestionFailure.unavailable));
      return;
    }
    if (!isCurrent() || deviceRevision != _deviceIdentityRevision) {
      _recordPendantVoiceQuestionDrop(PendantVoiceQuestionDroppedReason.cancelled);
      finish(const VoiceQuestionResult.failed(VoiceQuestionFailure.unavailable));
      return;
    }
    if (_omiButtonActionsDisabled && !allowWhenDisabled) {
      _recordPendantVoiceQuestionDrop(PendantVoiceQuestionDroppedReason.actionsDisabled);
      return;
    }
    try {
      final result = await externalActions.sendVoiceMessageStreamToServer(
        data,
        onFirstChunkRecived: () {
          if (!stoppedByTap && isCurrent()) _playSpeakerHaptic(deviceId, 2);
        },
        codec: codec,
        playResponseAudio: true,
        onNoSpeech: () async {
          if (!isCurrent()) return;
          // A best-effort vibration is not request-completion authority. A
          // stalled BLE lookup/write must not strand the tutorial or its retry.
          unawaited(_playVoiceQuestionFailureHaptic(deviceId).catchError((Object error) {
            Logger.warning('Pendant failure haptic failed: ${error.runtimeType}');
          }));
        },
      );
      finish(result);
    } catch (error) {
      Logger.warning('Pendant voice question failed: ${error.runtimeType}');
      _recordPendantVoiceQuestionDrop(PendantVoiceQuestionDroppedReason.sendFailed);
      finish(const VoiceQuestionResult.failed(VoiceQuestionFailure.unavailable));
    }
  }

  Future<void> _acknowledgeButton(String deviceId, DeviceConnection? link) async {
    // The notification already identifies the live link. A second connection lookup
    // can block behind resume or return null while the button is still delivering taps.
    try {
      final sent = await _playSpeakerHaptic(deviceId, 1, link: link);
      if (!sent) Logger.warning('Pendant button haptic was not sent');
    } catch (error) {
      Logger.warning('Pendant button haptic failed: ${error.runtimeType}');
    }
  }

  Future<bool> _playSpeakerHaptic(String deviceId, int level, {DeviceConnection? link}) async {
    if (_speakerHaptic != null) return _speakerHaptic!(deviceId, level);
    final connection = link ?? await _ensureDeviceConnection(deviceId);
    if (connection == null) {
      return false;
    }
    return connection.performPlayToSpeakerHaptic(level);
  }

  Future<void> _playVoiceQuestionFailureHaptic(String deviceId) async {
    if (!await _playSpeakerHaptic(deviceId, 1)) return;
    await Future<void>.delayed(const Duration(milliseconds: 80));
    await _playSpeakerHaptic(deviceId, 1);
  }
}
