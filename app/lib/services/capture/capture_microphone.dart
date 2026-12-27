// Binds an explicitly started microphone to coordinator-owned capture effects.
// Stop drains the input and verifies its final accepted audio before processing.
part of 'capture_controller.dart';

extension _MicrophoneCapture on CaptureController {
  Future<bool> _checkPhonePermission() async {
    final intent = _micIntent;
    final uid = _preferences.uid;
    final draft = _phoneDraft;
    if (!_phoneEnabled || draft?._current == false) return false;
    if (!await _requestMicrophone()) {
      _micPermissionDenied = intent == _micIntent && uid == _preferences.uid;
      return false;
    }
    return draft?._current != false &&
        intent == _micIntent &&
        _micCallEpoch == _callCaptureEpoch &&
        !_captureControllerDisposed &&
        !_omiCallActive &&
        _phoneEnabled &&
        uid == _preferences.uid &&
        _capture.stagedReadModel.state.active?.accountId == uid;
  }

  Future<String> _startPhoneMicSession({_PhoneDraft? draft}) async {
    if (!canStartPhoneMic) throw StateError('Capture unavailable');
    _micIntent++;
    _micStarting = true;
    _phoneDraft = draft;
    _micPermissionDenied = false;
    _requestedMicIntent = _micIntent;
    _micCallEpoch = _callCaptureEpoch;
    _publishCaptureChange();
    try {
      final outcome = await _capture.dispatch(const MicrophoneStartRequested());
      if (_micPermissionDenied) throw const MicrophonePermissionDenied();
      outcome.throwIfFailed();
      final session = outcome.state.active;
      if (!outcome.admitted ||
          outcome.result == false ||
          !outcome.state.phoneOwns ||
          session?.deviceId != 'phone-mic') {
        throw StateError('Capture unavailable');
      }
      return session!.sessionKey;
    } finally {
      if (draft != null && draft.sessionKey == null && identical(_phoneDraft, draft)) _phoneDraft = null;
      _micStarting = false;
      _requestedMicIntent = null;
      if (!_captureControllerDisposed) _publishCaptureChange();
    }
  }

  bool _ownsPhoneMicSession(String key) {
    final state = _capture.stagedReadModel.state;
    return !_captureControllerDisposed &&
        state.phoneOwns &&
        state.active?.sessionKey == key &&
        state.active?.accountId == _preferences.uid;
  }

  Future<void> _stopPhoneMic({String? requiredSession}) async {
    if (requiredSession != null && !_ownsPhoneMicSession(requiredSession)) return;
    _micIntent++;
    final sessionKey = requiredSession ?? _capture.stagedReadModel.state.active?.sessionKey;
    if (sessionKey == null) return;
    final outcome =
        await _capture.dispatch(PhoneStopRequested(reason: 'user_stopped', userStop: true, sessionKey: sessionKey));
    outcome.throwIfFailed();
  }

  Future<void> _refreshMicrophoneGate() async {
    final answer = await PhoneMicrophoneGate.refresh();
    if (answer == null ||
        _captureControllerDisposed ||
        answer == _preferences.getBool(PhoneMicrophoneGate.killSwitchFlag)) {
      return;
    }
    await _preferences.saveBool(PhoneMicrophoneGate.killSwitchFlag, answer);
    if (_captureControllerDisposed) return;
    if (answer && _capture.readModel.phoneOwnsCapture) _queueMicrophoneStop('operator_disabled');
    _publishCaptureChange();
  }

  void _queueMicrophoneStop(String reason) {
    final sessionKey = _capture.stagedReadModel.state.active?.sessionKey;
    if (sessionKey == null) return;
    unawaited(_dispatchLogged(PhoneStopRequested(reason: reason, userStop: true, sessionKey: sessionKey)));
  }

  String _microphoneRestoreKey(String owner) => CapturePolicy.beforePhoneRecordingKey(owner);

  Future<void> _writeMicrophoneRestore(bool muted) async {
    final uid = _preferences.uid;
    if (uid.isEmpty || uid != _capture.stagedReadModel.state.active?.accountId) {
      throw StateError('Capture owner changed');
    }
    if (!await _preferences.saveString(_microphoneRestoreKey(uid), muted ? 'muted' : 'open')) {
      throw StateError('Could not preserve capture policy');
    }
  }

  Future<void> _restoreMicrophonePolicy(bool? muted) async {
    final uid = _capture.state.active?.accountId;
    _recordingTelemetry.complete(reason: _micStopReason);
    final byUser = _micStopReason == 'user_stopped' || _micStopReason == 'user_discarded';
    await _abandonTranscriptionSocket(reason: byUser ? 'microphone stopped' : 'microphone interrupted', userStop: true);
    _rollCaptureSession('stopped');
    if (uid == _preferences.uid) {
      if (muted != null && muted != isPaused) await _setCaptureMuted(muted);
      if (uid != null) await _preferences.saveString(_microphoneRestoreKey(uid), '');
    }
    updateRecordingState(RecordingState.stop);
  }

  Future<void> _startMicrophoneSession() async {
    final sync = _wal.getSyncs().phone;
    await sync.finalizeCurrentSession();
    // The private take writes no live safety copy. Binding it as the ongoing
    // WAL session would hide its saved audio from the phone review picker.
    if (_phoneDraft == null) _bindSafetyWalRecordingSession();
    _rollCaptureSession('phone-mic');
    await _abandonTranscriptionSocket(reason: 'microphone start');
    _localPreview.pendantCodec = BleAudioCodec.opus;
    _micUsedBatch = false;
    _sessionRecordingDevice = null;
    _sessionTransportInterrupted = false;
    _clearSessionLocation();
    await sync.onAudioCodecChanged(BleAudioCodec.opus, deviceInfo: (id: 'phone-mic', model: 'Phone Microphone'));
    final starting = _capture.stagedReadModel.state.active;
    try {
      _phoneDraft?.bind(starting);
      await _openMicrophone();
      await _connectMicrophoneSocket();
      _reconcileTranscriptionKeepAlive();
    } catch (_) {
      // The tap may deliver frames before recorder or socket startup finishes.
      await _finishMicrophoneInput('start_interrupted', owner: starting?.accountId, recording: starting?.recordingId);
      rethrow;
    }
  }

  Future<void> _connectMicrophoneSocket() async {
    if (_phoneDraft != null ||
        _microphone == null ||
        !_auth.isSignedIn() ||
        _omiCallActive ||
        !_connectivity.isConnected) {
      return;
    }
    await _initiateWebsocket(audioCodec: BleAudioCodec.opus, channels: 1, source: ConversationSource.phone.name);
  }

  Future<void> _openMicrophone() async {
    final uid = _preferences.uid;
    final intent = _requestedMicIntent ?? _micIntent;
    final input = _makeMicrophone();
    final draft = _phoneDraft;
    final session = activeRecordingId;
    bool owned() =>
        draft?._current != false &&
        !_captureControllerDisposed &&
        uid.isNotEmpty &&
        uid == _preferences.uid &&
        activeRecordingId == session &&
        identical(_microphone, input);
    if (draft?._current == false ||
        intent != _micIntent ||
        !_phoneEnabled ||
        _omiCallActive ||
        uid != _capture.stagedReadModel.state.active?.accountId) {
      throw StateError('Capture unavailable');
    }
    await _sessionOwner?.setForegroundRequired(true, microphone: true);
    if (draft?._current == false ||
        _captureControllerDisposed ||
        intent != _micIntent ||
        uid != _preferences.uid ||
        _omiCallActive) {
      await _setCaptureForegroundRequired(false);
      throw StateError('Capture superseded');
    }
    _microphone = input;
    _micLastBytes = _now();
    final policyRevision = _preferences.capturePolicy.revision;
    await input.start((frame) {
      if (!owned() || _deletingCaptureOwner == uid) return;
      _micLastBytes = _now();
      // Capture the destination once. A late callback can never spill a draft
      // into live routing, even if its page or account has already gone away.
      if (draft != null) {
        draft.accept(frame);
        return;
      }
      if (frame.payload.isNotEmpty) _socket?.observeSourceAudio();
      _recordingTelemetry.observeAudio(frame.payload.length);
      _consumeCaptureFrames(
          deviceId: 'phone-mic',
          codec: BleAudioCodec.opus,
          frames: [frame],
          payload: frame.payload,
          journalEligible: true,
          microphone: true);
    }, () {
      if (owned()) _queueMicrophoneStop('interrupted');
    }, admits: () => owned() && !_omiCallActive && intent == _micIntent && _admitsCapture(policyRevision));
    if (!owned() || intent != _micIntent || _omiCallActive || !_phoneEnabled) throw StateError('Capture superseded');
    _micHealth?.cancel();
    _micHealth = lifetime.periodic(const Duration(seconds: 2), (timer) {
      if (!owned() || !_phoneEnabled || _now().difference(_micLastBytes!) > const Duration(seconds: 5)) {
        timer.cancel();
        if (identical(_microphone, input)) {
          _queueMicrophoneStop('capture_interrupted');
        }
      }
    });
    updateRecordingState(RecordingState.record);
    _markCaptureStarted();
  }

  Future<void> _drainMicrophone() async {
    _micHealth?.cancel();
    final input = _microphone;
    if (input == null) return;
    try {
      await input.stop();
    } finally {
      if (identical(_microphone, input)) _microphone = null;
      await _setCaptureForegroundRequired(false);
    }
  }

  Future<void> _finishMicrophoneInput(String reason, {String? owner, String? recording}) async {
    final draft = _phoneDraft;
    if (draft != null) {
      _micStopReason = reason;
      try {
        await _drainMicrophone();
      } finally {
        _phoneDraft = null;
        draft.stopped();
        updateRecordingState(RecordingState.stop);
      }
      return;
    }
    final retiringOwner = owner ?? _capture.state.active?.accountId;
    final retiringRecording = recording ?? activeRecordingId;
    try {
      _micStopReason = reason;
      await _sealMicrophoneInput(
        owner: retiringOwner,
        recording: retiringRecording,
        retiring: reason == 'account_changed' || reason == 'start_interrupted',
      );
      if (reason == 'account_changed') _recordingTelemetry.complete(reason: reason);
    } catch (error, stack) {
      final sync = _wal.getSyncs().phone;
      if (sync is LocalWalSyncImpl && retiringOwner != null && retiringRecording != null) {
        sync.parkMicrophoneTailForRetry(owner: retiringOwner, recording: retiringRecording);
      }
      _recordingTelemetry.captureGap(reason: 'final_audio_custody_unconfirmed', phase: 'stop');
      _recordingTelemetry.complete(reason: 'custody_unconfirmed');
      updateRecordingState(RecordingState.error);
      Error.throwWithStackTrace(MicrophoneCustodyUnconfirmed(error), stack);
    }
  }

  Future<void> _sealMicrophoneInput(
      {required String? owner, required String? recording, required bool retiring}) async {
    try {
      await _drainMicrophone();
    } finally {
      try {
        if (_micUsedBatch) {
          final batch = _mobileStandardBatch;
          if (batch == null) throw StateError('Missing capture journal');
          await batch.finishRecording();
        }
      } finally {
        final sync = _wal.getSyncs().phone;
        if (sync is! LocalWalSyncImpl || recording == null || owner == null) {
          throw StateError('Cannot verify recording custody');
        }
        await sync.finishRecording(recording, owner, retiring: retiring);
      }
    }
    updateRecordingState(RecordingState.stop);
  }
}
