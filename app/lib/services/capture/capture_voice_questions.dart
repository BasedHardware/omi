part of 'capture_controller.dart';

/// Written by iOS `OmiBluetoothLaunchDiagnostics.recordButtonTapBeforeFlutter`.
const _buttonTapsBeforeEngineKey = 'pendantButtonTapsBeforeFlutter';

/// Application Support folder where iOS `OmiPendingVoiceQuestion` saves questions asked with no engine.
const _nativeVoiceQuestionDirectory = 'pendant-voice-pending';

/// A question that old is no longer what the person is waiting for.
const _nativeVoiceQuestionMaxAge = Duration(hours: 24);

/// Pendant motor pulses: 1 runs 100 ms, 2 runs 300 ms, 3 runs 500 ms (firmware `haptic.c`). A pulse
/// sent while one runs restarts the motor, so separate ticks need a rest between them.
const _questionStartedPulse = 2;
const _questionFailedPulse = 3;

/// From the first tick to the second: 100 ms of motor, then 100 ms of rest.
const _sentToAgentTickGap = Duration(milliseconds: 200);

/// Terminal outcomes for a submitted pendant question. Capture and the tutorial
/// share this path; chat-list projections never establish completion.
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

  /// Sends the questions iOS native recorded on this pendant while no Flutter engine ran, oldest first.
  /// The answer lands in chat; it is not spoken, since the question was asked earlier. A question that
  /// cannot be sent yet (no answer path, a reply in flight) stays for the next connection. So does one
  /// asked under another account, or saved before the file named its account. A deleted account's
  /// questions are removed.
  Future<void> _sendNativeVoiceQuestions(String deviceId) async {
    final owner = _preferences.uid;
    if (owner.isEmpty || _nativeVoiceQuestionsSending) return;
    _nativeVoiceQuestionsSending = true;
    try {
      final directory = Directory('${(await getApplicationSupportDirectory()).path}/$_nativeVoiceQuestionDirectory');
      if (!await directory.exists()) return;
      final files = await directory.list().where((e) => e is File && e.path.endsWith('.json')).cast<File>().toList()
        ..sort((a, b) => a.path.compareTo(b.path));
      final deletedAccounts = await readErasableAccountUids();
      for (final file in files) {
        if (_captureControllerDisposed || _recordingDevice?.id != deviceId || _voiceCommandSession != null) return;
        final question = _NativeVoiceQuestion.parse(await file.readAsString());
        if (_preferences.uid != owner) return;
        if (question != null && question.ownerUid != owner) {
          if (deletedAccounts.contains(question.ownerUid)) await file.delete();
          continue;
        }
        if (question == null || _now().difference(question.createdAt) > _nativeVoiceQuestionMaxAge) {
          _recordPendantVoiceQuestionDrop(PendantVoiceQuestionDroppedReason.noFlutterEngine);
          await file.delete();
          continue;
        }
        if (question.peripheralUuid.toLowerCase() != deviceId.toLowerCase()) continue;
        final codec = await _getAudioCodec(deviceId).timeout(const Duration(seconds: 10));
        if (_preferences.uid != owner) return;
        final result = await externalActions.sendVoiceMessageStreamToServer(
          question.frames,
          onFirstChunkRecived: () {},
          onNoSpeech: () async {},
          codec: codec,
          playResponseAudio: false,
          source: leadAgentVoice?.uploadSource,
        );
        if (result.failure == VoiceQuestionFailure.unavailable || result.failure == VoiceQuestionFailure.busy) return;
        // Not asked, and its account has left. One that was asked goes, so it is never asked twice.
        if (_preferences.uid != owner && result.failure == VoiceQuestionFailure.quota) return;
        await file.delete();
      }
    } catch (error) {
      Logger.warning('Native voice questions not sent: ${error.runtimeType}');
    } finally {
      _nativeVoiceQuestionsSending = false;
    }
  }

  void _dispatchPendantButtonAction(
    PendantButtonAction action,
    String deviceId,
    DeviceConnection? link, {
    int? pendantEndPacket,
  }) {
    switch (action) {
      case PendantButtonAction.none:
        return;
      case PendantButtonAction.askOmi:
        _toggleVoiceCommandSession(deviceId, link);
        return;
      case PendantButtonAction.muteUnmute:
      case PendantButtonAction.starConversation:
      case PendantButtonAction.endConversation:
        if (_isProcessingButtonEvent) {
          Logger.debug("Button action: already processing, ignoring");
          return;
        }
        // Just finished: nothing more to end, so no accepted tick.
        if (action == PendantButtonAction.endConversation && !_finalizeGate.allowsDoubleTap) return;
        _buttonPress++;
        unawaited(_acknowledgeButton(deviceId, link));
        if (action == PendantButtonAction.muteUnmute) {
          _togglePauseByDoubleTap(deviceId, link);
        } else if (action == PendantButtonAction.starConversation) {
          Logger.debug("Button action: marking conversation for starring");
          if (!isConversationMarkedForStarring) {
            markConversationForStarring();
            PlatformManager.instance.analytics.omiDoubleTap(feature: 'star_conversation');
            HapticFeedback.mediumImpact();
          } else {
            unmarkConversationForStarring();
            PlatformManager.instance.analytics.omiDoubleTap(feature: 'unstar_conversation');
            HapticFeedback.lightImpact();
          }
        } else {
          Logger.debug("Button action: processing conversation");
          PlatformManager.instance.analytics.omiDoubleTap(feature: 'process_conversation');
          HapticFeedback.lightImpact(); // The tap's only feedback on the phone until the processing row.
          unawaited(
            forceProcessingCurrentConversation(manualFinish: true, pendant: true, pendantEndPacket: pendantEndPacket)
                .catchError(
              (Object error, StackTrace stack) => _reportDetachedCaptureError(
                'capture_process_now',
                error,
                stack,
              ),
            ),
          );
        }
    }
  }

  void _togglePauseByDoubleTap(String deviceId, DeviceConnection? link) {
    Logger.debug("Double tap: toggling pause/mute");
    final press = _buttonPress;
    _isProcessingButtonEvent = true;
    PlatformManager.instance.analytics.omiDoubleTap(feature: isPaused ? 'unmute' : 'mute');
    final toggled = isPaused
        ? resumeDeviceRecording(source: CaptureMuteSource.pendantDoubleTap)
        : pauseDeviceRecording(source: CaptureMuteSource.pendantDoubleTap);
    unawaited(toggled.catchError((Object error) {
      Logger.debug("Error toggling device recording: $error");
      // The tap was acknowledged, but the Omi did not change. A stalled buzz must not hold the next tap.
      unawaited(_acknowledgeButton(deviceId, link, level: _questionFailedPulse, press: press));
    }).whenComplete(() => _isProcessingButtonEvent = false));
  }

  bool get _justAutoSubmitted {
    final at = _lastVoiceCommandAutoSubmitAt;
    return at != null && _now().difference(at) <= CaptureController._voiceCommandAutoSubmitGrace;
  }

  /// A tap meant to stop a question that has just sent itself. The question becomes this tap's: "got it"
  /// if it is on its way, with the failure pulse to follow if it fails, or that pulse if it already did.
  void _acknowledgeLateStop(String deviceId, DeviceConnection? link) {
    final question = _submittedQuestion;
    if (question == null || question.failed) return _refusePress(deviceId, link);
    question.press = ++_buttonPress;
    unawaited(_acknowledgeButton(deviceId, link));
  }

  /// The tutorial's question takes one press. Answer the others, but not a plain press or release (4, 5).
  void _answerExtraTutorialPress(
      DeviceOnboardingProvider tutorial, int buttonState, String deviceId, DeviceConnection? link) {
    if (buttonState >= 4) return;
    if (buttonState == 1 && (tutorial.aiResponse == null || _justAutoSubmitted)) {
      _acknowledgeLateStop(deviceId, link);
    } else {
      _refusePress(deviceId, link);
    }
  }

  /// The press did nothing, and says so. It does not count, so feedback still due is not cancelled.
  void _refusePress(String deviceId, DeviceConnection? link) =>
      unawaited(_acknowledgeButton(deviceId, link, level: _questionFailedPulse, press: _buttonPress));

  /// Pendant audio never reaches a question while the Omi is paused or an Omi call holds the
  /// microphone. Refuse instead of listening to nothing.
  bool _refuseUnheardQuestion(String deviceId, DeviceConnection? link) {
    if (!isPaused && !_omiCallActive) return false;
    _refusePress(deviceId, link);
    _recordPendantVoiceQuestionDrop(PendantVoiceQuestionDroppedReason.emptyFrames);
    if (deviceOnboardingProvider?.isOnboardingActive == true) {
      deviceOnboardingProvider!
          .onVoiceQuestionFailed(isPaused ? VoiceQuestionFailure.noSpeech : VoiceQuestionFailure.unavailable);
    }
    return true;
  }

  // Auto-ends the voice command if the user forgets to tap again: 15 s, or 60 s for a Lead Agent.
  void _startVoiceCommandTimeout(String deviceId) {
    final limit = leadAgentVoice?.begin(
          tutorial: _voiceCommandStartedDuringOnboarding,
          held: _voiceCommandTrigger == _VoiceCommandTrigger.legacyLongPress,
        ) ??
        LeadAgentVoiceCapture.defaultLimit;
    _voiceCommandTimeoutTimer?.cancel();
    _voiceCommandTimeoutTimer = _scheduling.once(limit, () {
      debugPrint("Voice command timeout - auto-ending session after ${limit.inSeconds}s");
      if (_voiceCommandSession != null) {
        _endVoiceCommandSession(deviceId, autoSubmitted: true);
      }
    });
  }

  /// Ends the question once its speaker has gone quiet, buzzing as a second tap would.
  void _endVoiceCommandAfterSilence(String deviceId, BleAudioCodec codec, List<int> frame) {
    if (leadAgentVoice?.questionEnded(frame, codec) != true) return;
    unawaited(_acknowledgeButton(deviceId, null, press: _buttonPress));
    _endVoiceCommandSession(deviceId, autoSubmitted: true);
  }

  Future<void> _processVoiceCommandBytes(
    String deviceId,
    List<List<int>> data, {
    bool allowWhenDisabled = false,
    bool stoppedByTap = false,
    _SubmittedQuestion? question,
  }) async {
    final asked = question ?? _SubmittedQuestion(_buttonPress);
    final submissionGeneration = _voiceCommandSubmissionGeneration;
    final deviceRevision = _deviceIdentityRevision;
    final tutorial = allowWhenDisabled ? deviceOnboardingProvider : null;
    final attempt = tutorial?.questionAttempt;
    bool isCurrent() =>
        !_captureControllerDisposed &&
        submissionGeneration == _voiceCommandSubmissionGeneration &&
        (tutorial == null ||
            (identical(tutorial, deviceOnboardingProvider) && tutorial.acceptsQuestionResult(attempt!)));
    void pulseFailure() {
      if (asked.failed || !isCurrent()) return;
      asked.failed = true;
      // Not awaited: a stalled BLE lookup or write must not strand the tutorial or its retry.
      unawaited(_acknowledgeButton(deviceId, null, level: _questionFailedPulse, press: asked.press));
    }

    void finish(VoiceQuestionResult result) {
      if (result.failure != null) pulseFailure();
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
          if (!stoppedByTap && isCurrent()) _playSpeakerHaptic(deviceId, 2, press: asked.press);
        },
        codec: codec,
        playResponseAudio: true,
        // The tutorial teaches Omi's own spoken answer, so its question never goes to an agent.
        source: tutorial == null ? leadAgentVoice?.uploadSource : null,
        onNoSpeech: () async => pulseFailure(),
      );
      if (result.routedToAgent && isCurrent()) unawaited(_confirmSentToAgent(deviceId, asked.press));
      finish(result);
    } catch (error) {
      Logger.warning('Pendant voice question failed: ${error.runtimeType}');
      _recordPendantVoiceQuestionDrop(PendantVoiceQuestionDroppedReason.sendFailed);
      finish(const VoiceQuestionResult.failed(VoiceQuestionFailure.unavailable));
    }
  }

  /// Two ticks: the Lead Agent has the question. However it was stopped, this is the only sign,
  /// since the agent replies in its own chat.
  Future<void> _confirmSentToAgent(String deviceId, int press) async {
    await _acknowledgeButton(deviceId, null, press: press);
    _scheduling.once(_sentToAgentTickGap, () => unawaited(_acknowledgeButton(deviceId, null, press: press)));
  }

  /// [press]: the press a later buzz belongs to; it is skipped once a newer press was made.
  Future<void> _acknowledgeButton(String deviceId, DeviceConnection? link, {int level = 1, int? press}) async {
    // The notification already identifies the live link. A second connection lookup
    // can block behind resume or return null while the button is still delivering taps.
    try {
      final sent = await _playSpeakerHaptic(deviceId, level, link: link, press: press);
      if (!sent) Logger.warning('Pendant button haptic was not sent');
    } catch (error) {
      Logger.warning('Pendant button haptic failed: ${error.runtimeType}');
    }
  }

  Future<bool> _playSpeakerHaptic(String deviceId, int level, {DeviceConnection? link, int? press}) async {
    if (press != null && press != _buttonPress) return true;
    if (_speakerHaptic != null) return _speakerHaptic!(deviceId, level);
    final connection = link ?? await _ensureDeviceConnection(deviceId);
    if (connection == null) {
      return false;
    }
    // The lookup can outlast the press it was for.
    if (press != null && press != _buttonPress) return true;
    return connection.performPlayToSpeakerHaptic(level);
  }
}

/// A question handed to the send path: the press waiting on it, and whether it failed.
class _SubmittedQuestion {
  _SubmittedQuestion(this.press);

  int press;
  bool failed = false;
}

/// A question iOS `OmiPendingVoiceQuestion` saved: headerless audio frames from one pendant.
class _NativeVoiceQuestion {
  _NativeVoiceQuestion(this.ownerUid, this.peripheralUuid, this.createdAt, this.frames);

  /// Null in a file saved before it named its account.
  final String? ownerUid;
  final String peripheralUuid;
  final DateTime createdAt;
  final List<List<int>> frames;

  /// Null when the file is unreadable or holds no audio.
  static _NativeVoiceQuestion? parse(String json) {
    try {
      final decoded = jsonDecode(json);
      if (decoded is! Map || decoded['version'] != 1) return null;
      final ownerUid = decoded['owner_uid'];
      final peripheralUuid = decoded['peripheral_uuid'];
      final createdAt = decoded['created_at_ms'];
      final frames = decoded['frames'];
      if (peripheralUuid is! String || createdAt is! int || frames is! List || frames.isEmpty) return null;
      return _NativeVoiceQuestion(
        ownerUid is String && ownerUid.isNotEmpty ? ownerUid : null,
        peripheralUuid,
        DateTime.fromMillisecondsSinceEpoch(createdAt),
        [for (final frame in frames) base64Decode(frame as String)],
      );
    } catch (_) {
      return null;
    }
  }
}
