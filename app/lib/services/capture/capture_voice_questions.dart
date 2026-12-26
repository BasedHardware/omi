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
      final deletedAccounts = await readDeletedAccountUids();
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
          // Native names the file once, so every send of it is the same question, also after a restart.
          questionId: file.uri.pathSegments.last.replaceFirst(RegExp(r'\.json$'), ''),
        );
        // The recording goes only after an answer or a final refusal.
        switch (result.failure) {
          case VoiceQuestionFailure.unavailable || VoiceQuestionFailure.busy:
            return;
          case VoiceQuestionFailure.unanswered:
            continue;
          // Not asked, and its account has left. One that was asked goes, so it is never asked twice.
          case VoiceQuestionFailure.quota when _preferences.uid != owner:
            return;
          case null || VoiceQuestionFailure.noSpeech || VoiceQuestionFailure.quota || VoiceQuestionFailure.closed:
            await file.delete();
        }
      }
    } catch (error) {
      Logger.warning('Native voice questions not sent: ${error.runtimeType}');
    } finally {
      _nativeVoiceQuestionsSending = false;
    }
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
    unawaited(_acknowledgeButton(deviceId, null));
    _endVoiceCommandSession(deviceId, autoSubmitted: true);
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
        // The tutorial teaches Omi's own spoken answer, so its question never goes to an agent.
        source: tutorial == null ? leadAgentVoice?.uploadSource : null,
        onNoSpeech: () async {
          if (!isCurrent()) return;
          // A best-effort vibration is not request-completion authority. A
          // stalled BLE lookup/write must not strand the tutorial or its retry.
          unawaited(_playVoiceQuestionFailureHaptic(deviceId).catchError((Object error) {
            Logger.warning('Pendant failure haptic failed: ${error.runtimeType}');
          }));
        },
      );
      if (result.routedToAgent && isCurrent()) unawaited(_confirmSentToAgent(deviceId));
      finish(result);
    } catch (error) {
      Logger.warning('Pendant voice question failed: ${error.runtimeType}');
      _recordPendantVoiceQuestionDrop(PendantVoiceQuestionDroppedReason.sendFailed);
      finish(const VoiceQuestionResult.failed(VoiceQuestionFailure.unavailable));
    }
  }

  /// Two ticks: the Lead Agent has the question. However it was stopped, this is the only sign,
  /// since the agent replies in its own chat.
  Future<void> _confirmSentToAgent(String deviceId) async {
    await _acknowledgeButton(deviceId, null);
    _scheduling.once(_sentToAgentTickGap, () => unawaited(_acknowledgeButton(deviceId, null)));
  }

  Future<void> _acknowledgeButton(String deviceId, DeviceConnection? link, {int level = 1}) async {
    // The notification already identifies the live link. A second connection lookup
    // can block behind resume or return null while the button is still delivering taps.
    try {
      final sent = await _playSpeakerHaptic(deviceId, level, link: link);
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
    await _playSpeakerHaptic(deviceId, _questionFailedPulse);
  }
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
