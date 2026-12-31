part of 'capture_controller.dart';

typedef _NativeParkRetryKey = ({
  String uid,
  String recording,
  String device,
  CaptureSessionToken? token,
  String stage,
  DateTime after,
});

/// Pendant uplink effects share the existing admission and session owners.
extension _CaptureUplinkPolicy on CaptureController {
  /// Reconcile both the staged BLE activation and its committed ownership.
  /// Socket setup/close may have tried to arm before deviceRecord existed.
  void _reconcileTranscriptionKeepAlive() {
    if (_captureControllerDisposed ||
        (_capture.stagedReadModel.phase != CapturePhase.pendantLive && _microphone == null) ||
        !_shouldReconnectTranscriptionSocket ||
        _transcriptServiceReady ||
        (_keepAliveTimer?.isActive ?? false)) {
      return;
    }
    _socketReconnectPending = true;
    _startKeepAliveServices();
    _kickLiveRecovery('capture_started_without_socket');
  }

  /// A BLE codec request must not hold the serialized KeepAliveTick forever.
  /// Timing out this read (rather than dispatch) leaves no late socket effects.
  Future<BleAudioCodec?> _getReconnectAudioCodec(String deviceId) async {
    final expired = Completer<BleAudioCodec?>();
    final deadline = _scheduling.once(const Duration(seconds: 10), () => expired.complete(null));
    try {
      return await Future.any<BleAudioCodec?>([_getAudioCodec(deviceId), expired.future]);
    } finally {
      deadline.cancel();
    }
  }

  Future<void> _reconnectDeviceCaptureBody({bool testingProbe = false}) async {
    final token = _sessionOwner?.token;
    final device = _recordingDevice;
    if (device == null || recordingState != RecordingState.deviceRecord || isPaused) return;
    final stagedPhase = _capture.stagedReadModel.phase;
    final attestedIdle = testingProbe &&
        stagedPhase == CapturePhase.idle &&
        !_capture.stagedReadModel.callActive &&
        _pendantSuspension == null;
    if (stagedPhase != CapturePhase.pendantLive && !attestedIdle) return;
    final deviceRevision = _deviceIdentityRevision;
    final codec = await _getReconnectAudioCodec(device.id);
    if (codec == null) return;
    if (!_captureSessionIsCurrent(token) || _deviceIdentityStale(deviceRevision)) return;
    if (_capture.stagedReadModel.phase != stagedPhase || _recordingDevice?.id != device.id) return;
    if (!_shouldReconnectTranscriptionSocket) return;
    await _initiateWebsocket(audioCodec: codec, source: _getConversationSourceFromDevice());
  }

  Future<void> _recoverCaptureRestoreMarkers() async {
    // Upgrade from #20837: an automatic power pause is not user mute intent.
    // The serialized reducer rechecks the marker so a newer manual mute wins.
    if (silencePaused) {
      final outcome = await _dispatchWithResumeFence(const ResumeSilencePaused());
      outcome.throwIfFailed();
    }
    final uid = _preferences.uid;
    final previous = _preferences.getString(_microphoneRestoreKey(uid));
    if (uid.isNotEmpty && (previous == 'open' || previous == 'muted')) {
      final outcome =
          await _capture.dispatch(LaunchRecovery(markerPending: true, mutedBefore: previous == 'muted', owner: uid));
      outcome.throwIfFailed();
      return;
    }
    final pending = _preferences.getBool(CaptureController._phoneRestorePendingKey);
    if (!pending) return;
    final mutedBefore = _preferences.getBool(CaptureController._phoneRestoreMutedKey);
    final outcome = await _capture.dispatch(LaunchRecovery(markerPending: pending, mutedBefore: mutedBefore));
    outcome.throwIfFailed();
  }

  Future<void> _resumeSilenceLogged() async {
    await _dispatchLogged(const ResumeSilencePaused());
  }

  /// Avoid committing mid-drain when possible. Transport reconciliation below
  /// owns correctness: another scope can rise after this check, even between
  /// coalesced passes of one wake.
  Future<CaptureDispatchOutcome> _dispatchWithResumeFence(CaptureEvent event) async {
    final resume = event is ResumeCaptureRequested || event is DeviceResumeRequested || event is ResumeSilencePaused;
    if (resume) {
      while (SyncWakeScope.syncOnly) {
        await SyncWakeScope.whenIdle;
      }
    }
    if (_captureControllerDisposed) {
      return CaptureDispatchOutcome.denied(_captureInstance?.state ?? CaptureCoordinatorState.idle());
    }
    final outcome = await _capture.dispatch(event);
    if (resume &&
        outcome.admitted &&
        !outcome.failed &&
        !_captureControllerDisposed &&
        _capture.readModel.pendantOwns &&
        !isPaused &&
        _socket?.state == SocketServiceState.connected) {
      _startKeepAliveServices();
    }
    return outcome;
  }

  /// Every skipped transport attempt leaves demand, including attempts in a
  /// staged resume. Reconciliation waits for that transition to commit before
  /// inspecting CURRENT ownership; it never replays a policy write or mint.
  bool _fenceUplinkForSync() {
    if (_captureControllerDisposed) return true;
    if (!SyncWakeScope.syncOnly) return false;
    if (_capture.stagedReadModel.phase == CapturePhase.pendantLive && !isPaused) {
      _uplinkReconcileNeeded = true;
      if (!_uplinkReconcileRunning) {
        _uplinkReconcileRunning = true;
        unawaited(_reconcileFencedUplink());
      }
    }
    return true;
  }

  /// Names the step a pendant audio start stopped at; `Recording Start Failed` reports it.
  /// [stepsOf] is the recording the attempt began under: null for a check-only entry, and a
  /// recording that has since ended takes no step from an attempt that outlived it.
  void _noteStartStep(RecordingStartStep step, String? stepsOf) =>
      _recordingTelemetry.noteStartStep(step, recordingId: stepsOf);

  bool _audioStartStopped(RecordingStartStep step, String? stepsOf) {
    _noteStartStep(step, stepsOf);
    return false;
  }

  /// The ownership or call state that keeps the pendant from streaming, if any.
  RecordingStartStep? _pendantStartBlock({bool owner = true, bool omiCall = true}) {
    final staged = _capture.stagedReadModel;
    if (_pendantSuspension != null) return RecordingStartStep.pendantSuspended;
    if (owner && !staged.pendantOwns) return RecordingStartStep.pendantNotOwner;
    if (staged.callActive || (omiCall && _omiCallActive)) return RecordingStartStep.callActive;
    return null;
  }

  /// Why the capture policy, a call or a changed pendant refuses audio now, if anything does.
  RecordingStartStep? _audioStartBlock(int revision, int? deviceRevision) {
    if (!_admitsCapture(revision)) {
      final muted = _preferences.capturePolicy.muted;
      return muted ? RecordingStartStep.captureMuted : RecordingStartStep.capturePolicyChanged;
    }
    if (_omiCallActive) return RecordingStartStep.callActive;
    if (_deviceIdentityStale(deviceRevision)) return RecordingStartStep.deviceChanged;
    return null;
  }

  bool get _committedUplinkAdmitted =>
      !_captureControllerDisposed &&
      _capture.readModel.phase == CapturePhase.pendantLive &&
      _capture.stagedReadModel.phase == CapturePhase.pendantLive &&
      !isPaused &&
      _recordingDevice != null;

  Future<void> _reconcileFencedUplink() async {
    try {
      while (_uplinkReconcileNeeded && !_captureControllerDisposed) {
        while (SyncWakeScope.syncOnly) {
          await SyncWakeScope.whenIdle;
          if (_captureControllerDisposed) return;
        }
        await _captureInstance?.pendingDrain;
        if (_captureControllerDisposed) return;
        // Awaiting the capture commit can cross another scope rise. Record a
        // fresh demand and await its drop, rather than relying on a safe gap.
        if (_fenceUplinkForSync()) continue;
        // Consume all blocked attempts accumulated during this scope/commit,
        // not just the first one. Only a NEW fenced attempt may re-drive again.
        _uplinkReconcileNeeded = false;
        if (!_committedUplinkAdmitted) continue;
        await _ensureDeviceSocketConnection();
        if (!_committedUplinkAdmitted) continue;
        if (_bleBytesStream == null) await _initiateDeviceAudioStreaming(activeRecordingId);
        if (_committedUplinkAdmitted &&
            recordingState == RecordingState.deviceRecord &&
            (!_usesNativeIngress || _ingressPort?.supportsIngressHealth == false)) {
          _markCaptureStarted();
        }
        _fenceUplinkForSync();
      }
    } catch (error, stack) {
      Logger.error('[CaptureProvider] scope-drop uplink reconciliation failed: $error\n$stack');
    } finally {
      _uplinkReconcileRunning = false;
      // A new scope re-registers even after an I/O failure. Outside a scope,
      // preserve normal failure recovery using the existing keepalive timer.
      if (_committedUplinkAdmitted && !_fenceUplinkForSync()) _startKeepAliveServices();
    }
  }

  Future<void> _cancelUplinkAudio() async {
    _stopLimitlessCustomLiveWatch();
    final previous = _bleBytesStream;
    _bleBytesStream = null;
    if (_appSuspended) _syncContinuityWatch();
    CaptureIntervals.active?.listen(_preferences.uid, false);
    await previous?.cancel();
  }

  void _armUplinkSilence() {
    // Disabled until firmware advertises a verified retain-and-drain protocol.
    // Keep manual pause/resume and legacy marker recovery available.
    _uplinkSilence.cancel();
  }

  Future<void> _pauseDeviceTailBody() async {
    var revision = _preferences.capturePolicy.revision;
    await _cancelUplinkAudio().timeout(const Duration(milliseconds: 500), onTimeout: () => null);
    await _showMuteOnWidget();
    if (_preferences.capturePolicy.revision != revision) {
      updateRecordingState(RecordingState.pause);
      _publishCaptureChange();
      return;
    }
    await _preferences.saveBool('nativeBleForegroundReady', false);
    await _preferences.saveBool('nativeBleStreamingEnabled', false);
    _keepAliveTimer?.cancel();
    _keepAliveTimer = null;
    await _abandonTranscriptionSocket(reason: silencePaused ? 'automatic capture pause' : 'device capture paused')
        .timeout(
      const Duration(milliseconds: 500),
      onTimeout: () => null,
    );
    updateRecordingState(RecordingState.pause);
    _publishCaptureChange();
  }

  Future<void> _resumeDeviceTailBody() async {
    if (_recordingDevice == null) return;
    final connection = await _ensureDeviceConnection(_recordingDevice!.id, force: true);
    if (connection == null) throw StateError('Capture connection unavailable');
    final revision = _preferences.capturePolicy.revision;
    if (!_admitsCapture(revision)) return;
    await BatteryWidgetService().updateMuteState(false);
    if (!_admitsCapture(revision)) return;
    await _ensureDeviceSocketConnection();
    if (!_admitsCapture(revision)) return;
    await _initiateDeviceAudioStreaming(activeRecordingId);
    if (!_admitsCapture(revision) || (_bleBytesStream == null && !SyncWakeScope.syncOnly)) return;
    updateRecordingState(RecordingState.deviceRecord);
    _publishCaptureChange();
  }

  Future<void> _abandonTranscriptionSocket({required String reason, bool userStop = false}) async {
    _liveRecovery.listenWatch?.cancel();
    liveWordsRoute.begin();
    final previousSocket = _socket;
    _releaseEndBarrier();
    _socket = null;
    _transcriptServiceReady = false;
    if (previousSocket != null) _completeWedgeSession(previousSocket, intentional: true);
    try {
      await previousSocket?.stop(reason: reason, userStop: userStop);
    } catch (e, stack) {
      Logger.error('[SttMode] Failed to stop the previous socket after $reason: $e\n$stack');
    }
  }

  bool get _shouldReconnectTranscriptionSocket {
    // locked_uplink_park: no keepalive or recovery reconnects.
    if (_lockedPark.parked || _lockedPark.defersUplink) return false;
    // The server closes a socket that hears nothing after 90 s and files an empty conversation for
    // each one opened, so a silent Bee's socket waits for its next sound (_noteBeeSound).
    final activeDeviceCapture =
        _recordingDevice != null && recordingState == RecordingState.deviceRecord && !isPaused && !_beeSilent;
    return _microphone != null || activeDeviceCapture || recordingState == RecordingState.systemAudioRecord;
  }

  // ---- locked_uplink_park (locked_uplink_park.dart) ---------------------------------------------------

  LockedUplinkPark _newLockedUplinkPark() {
    final custody = PendantRingCustody.shared;
    final onProgress = _queueRingCustodyCheck;
    void onLiveChanged(String deviceId) {
      // A silent reconnect can restore custody without a mark. Only proof progress can retry native handoff.
      if (!_lockedPark.parked && LockedParkV2.enabled) onProgress(deviceId);
    }

    custody.addProgressListener(onProgress);
    custody.addLiveListener(onLiveChanged);
    _removeRingCustodyListeners = () {
      custody.removeProgressListener(onProgress);
      custody.removeLiveListener(onLiveChanged);
    };
    return LockedUplinkPark(
      scheduling: _scheduling,
      now: _now,
      inputs: _lockedUplinkParkInputs,
      nativeDisabled: () =>
          !(Platform.isAndroid || Platform.isIOS || CaptureController.nativeParkForTesting) ||
          NativeLockedBgPark.disabled,
      enterNative: _enterNativePark,
      exitNative: _exitNativePark,
      nativeRetryReady: _nativeParkRetryReady,
      onUplinkOwed: _resumeUnparkedUplink,
      heldDispatches: () => RecordingTransferCoordinator.instance.heldDispatches,
      onPark: _parkLockedUplink,
      onUnpark: _unparkLockedUplink,
      sealAndFlush: () async => await _wal.getSyncs().phone.finalizeCurrentSession(),
      wake: () => RecordingTransferCoordinator.instance.wake(WakeTrigger.mobileBatchReady),
      burstWake: () {
        _markLockedUplinkPark('burst');
        // No native writer took over. Keep the handoff tail on the live
        // recording, then let later safety WALs bind by capture time.
        final phone = _wal.getSyncs().phone;
        if (phone is LocalWalSyncImpl && _parkedRecording != null && _parkedRecording?.id == activeRecordingId) {
          phone.changeParkRecordingSession(null);
        }
        return RecordingTransferCoordinator.instance.wake(WakeTrigger.parkedUplinkBurst);
      },
    );
  }

  /// Coalesce live persistence changes, marks and durable writes into one park check per microtask burst.
  void _queueRingCustodyCheck(String deviceId) {
    if (_captureControllerDisposed || _ringCustodyCheckQueued || !_lockedPark.awaitsCustody) return;
    if (deviceId != _recordingDevice?.id) return;
    _ringCustodyCheckQueued = true;
    scheduleMicrotask(() {
      _ringCustodyCheckQueued = false;
      if (!_captureControllerDisposed && deviceId == _recordingDevice?.id) _lockedPark.custodyChanged();
    });
  }

  static const _parkChannel = MethodChannel('com.omi/capture_policy');

  /// A retry needs the refusal's owner, recording, device and capture session, and a live run native may
  /// take over. The entry itself seals the audio that proof needs, so waiting here for a complete proof
  /// could wait forever; a refusal that marks cannot clear is spaced out instead.
  bool _nativeParkRetryReady() {
    final key = _nativeParkRetryKey;
    final device = _recordingDevice;
    if (key == null || device == null || NativeLockedBgPark.disabled) return false;
    if (key.uid != _preferences.uid || key.recording != activeRecordingId || key.device != device.id) return false;
    if (!_captureSessionIsCurrent(key.token)) return false;
    final custody = PendantRingCustody.shared;
    if (!custody.canHandLiveToNativePark(device.id, requireProvedToWriteHead: false)) return false;
    return !_now().isBefore(key.after) || (key.stage == 'proof' && custody.canHandLiveToNativePark(device.id));
  }

  bool _nativeParkRefused(String stage, [_NativeParkRetryKey? retry]) {
    _nativeParkRetryKey = retry;
    _markLockedUplinkPark('native_refused', stage);
    return false;
  }

  Future<bool> _enterNativePark() async {
    _nativeParkRetryKey = null;
    final device = _recordingDevice;
    final recording = activeRecordingId;
    final uid = _preferences.uid;
    final token = _sessionOwner?.token;
    final phone = _wal.getSyncs().phone;
    if (device == null ||
        recording == null ||
        uid.isEmpty ||
        phone is! LocalWalSyncImpl ||
        PhoneFirst.knownOutOfMinutes(_now())) {
      return _nativeParkRefused('unavailable');
    }
    final interval = _lockedPark.interval;
    bool eligible() =>
        _preferences.uid == uid &&
        activeRecordingId == recording &&
        _lockedPark.blocker == null &&
        !NativeLockedBgPark.disabled;
    bool current() =>
        _captureSessionIsCurrent(token) &&
        _lockedPark.parked &&
        (!LockedParkV2.enabled ||
            (_lockedPark.interval == interval &&
                _recordingDevice?.id == device.id &&
                eligible() &&
                !PhoneFirst.knownOutOfMinutes(_now())));
    bool refusedForNow(String stage, {Duration spacing = LockedUplinkPark.nativeRetrySpacing}) => _nativeParkRefused(
        stage,
        (uid: uid, recording: recording, device: device.id, token: token, stage: stage, after: _now().add(spacing)));
    final custody = PendantRingCustody.shared;
    if (!custody.canHandLiveToNativePark(device.id, requireProvedToWriteHead: false)) {
      return refusedForNow('custody', spacing: Duration.zero);
    }
    String stage;
    try {
      final dir = await getApplicationDocumentsDirectory();
      if (!current()) return _nativeParkRefused('session');
      // The park's intentional socket stop skipped the close that revokes the connection-scoped Standard
      // batch grant. Revoke it here: the open batch file ends before native owns the audio, and no later
      // Dart frame can extend it past the native interval. A new socket grants a new batch. Its frames
      // are in no other file, so nothing recorded since it opened is proven until it is published.
      final batch = _mobileStandardBatch;
      batch?.authorize(false);
      await batch?.buffer.pending;
      if (!current()) return _nativeParkRefused('session');
      // Journal publication may have yielded to a ring record without a mark.
      final cut = custody.nativeParkCut(device.id);
      if (cut == null) return refusedForNow('proof');
      await phone.sealForRouteChange();
      if (!current()) return _nativeParkRefused('session');
      await custody.flush();
      if (!current() || (!LockedParkV2.enabled && !eligible())) {
        return _nativeParkRefused('session');
      }
      if (!custody.canHandLiveToNativePark(device.id, provedThrough: cut)) return refusedForNow('proof');
      final codec = _localPreview.pendantCodec;
      final config = buildNativeBleStreamConfig(
        uid: uid,
        deviceId: device.id,
        codec: codec.toString(),
        sampleRate: mapCodecToSampleRate(codec),
        source: _getConversationSourceFromDevice(),
        apiBaseUrl: Env.apiBaseUrl ?? '',
        serviceUuid: omiServiceUuid,
        characteristicUuid: audioDataStreamCharacteristicUuid,
        deviceType: device.type.name,
        geolocation: _sessionGeolocation,
      );
      final ringId = custody.currentRingId(device.id);
      final ringEpoch = custody.latestEpoch(device.id);
      final accepted = await _parkChannel.invokeMethod<bool>('enterLockedPark', {
        ...config,
        if (ringId != null) 'ringId': ringId,
        if (ringEpoch != null) 'ringEpoch': ringEpoch,
        'dir': dir.path,
        'uid': uid,
        'recordingSessionId': recording,
        'deviceIdHash': _preferences.deviceIdHash,
        'phoneFirst': PhoneFirst.capable,
        if (Platform.isIOS && idTokenMatchesOwner(_preferences.authToken, uid)) 'token': _preferences.authToken,
      });
      if (accepted == true) {
        // Seal any live Dart frames that arrived during the first seal/flush/IPC await.
        // Native already owns new BLE audio, so the Dart tail is bounded and cannot chase a moving head.
        try {
          await phone.sealForRouteChange();
          await custody.flush();
        } catch (error) {
          Logger.debug('[Capture] post-accept native park seal failed: ${error.runtimeType}');
          try {
            await _exitNativePark();
          } catch (_) {}
          recordFallback(
              const ApiFallbackEvent(reason: ApiFallbackReason.error, outcome: ApiFallbackOutcome.recovered));
          return refusedForNow('error');
        }
        if (!current() || (!LockedParkV2.enabled && !eligible())) {
          try {
            await _exitNativePark();
          } catch (_) {}
          return _nativeParkRefused('session');
        }
        custody.beginNativeLive(device.id);
        _markLockedUplinkPark('native_accepted');
        return true;
      }
      stage = 'native_refused';
    } catch (error) {
      Logger.debug('[Capture] native park unavailable: ${error.runtimeType}');
      stage = 'error';
    }
    recordFallback(const ApiFallbackEvent(reason: ApiFallbackReason.error, outcome: ApiFallbackOutcome.recovered));
    return refusedForNow(stage);
  }

  Future<void> _exitNativePark() async {
    try {
      await _parkChannel.invokeListMethod<dynamic>('exitLockedPark');
      // Scan also finds files sealed before an engine restart. Intake verifies
      // owner and receipt against the bytes before publishing to the shared poller.
      final phone = _wal.getSyncs().phone;
      if (phone is LocalWalSyncImpl) await phone.intakeNativeRecordings();
    } finally {
      // Only now may the pendant's ring be read: the parked files prove most of it is already here.
      PendantRingCustody.shared.endNativeLive();
    }
  }

  /// Power Profiler / DevTools receipt for a park transition. Park, unpark and burst each happen at
  /// most once per [LockedUplinkPark.burstInterval] or lifecycle change, never per frame.
  void _markLockedUplinkPark(String transition, [String? reason]) {
    PowerSignpost.event('locked_uplink_park.$transition', reason);
  }

  /// The coordinator holds background historical uploads only while this park holds the uplink and
  /// no retention risk needs the disk freed (locked_uplink_park.dart unparks on that too). The count
  /// cap refuses no audio, so it keeps the hold: the backlog uploads in the park bursts.
  bool _parkHoldsHistoricalUploads() {
    if (_captureControllerDisposed || !_lockedPark.parked) return false;
    final phone = _wal.getSyncs().phone;
    return phone is LocalWalSyncImpl && phone.retentionRisk?.refusesAudio != true;
  }

  bool _pendantDurableRingCustodyActive() {
    final deviceId = _recordingDevice?.id;
    return deviceId != null && deviceId.isNotEmpty && PendantRingCustody.shared.livePersistActive(deviceId);
  }

  LockedUplinkParkInputs _lockedUplinkParkInputs() {
    final experiment = ReliabilityExperiments.enabled(LockedUplinkPark.experiment);
    LocalWalSyncImpl? phone;
    if (experiment) {
      final sync = _wal.getSyncs().phone;
      if (sync is LocalWalSyncImpl) phone = sync;
    }
    return LockedUplinkParkInputs(
      experimentEnabled: experiment,
      transcriptVisible: ListenClientState.instance.value.transcriptVisible,
      pendantLive: _committedUplinkAdmitted && recordingState == RecordingState.deviceRecord,
      omiDevice: _recordingDevice?.type == DeviceType.omi,
      opusCodec: _localPreview.pendantCodec.isOpusSupported(),
      walSupported: _isWalSupported,
      pendantRingCustody: experiment && _pendantDurableRingCustodyActive(),
      lastFrameAccepted: phone?.lastFrameAccepted ?? false,
      // Only a risk that can refuse audio blocks the park; the count cap is a warning (SCA-7309).
      retentionRisk: phone?.retentionRisk?.refusesAudio == true,
      storageBackpressure: phone?.pendantStorageBackpressureActive ?? false,
      voiceCommand: _voiceCommandSession != null,
      onboarding: deviceOnboardingProvider?.isOnboardingActive == true,
      customStt: _preferences.useCustomStt || _socket?.customSttMode == true,
      callActive: _capture.stagedReadModel.callActive || _omiCallActive,
      batchMode: _preferences.batchModeEnabled,
      keepAudioLocal: OnDeviceTranscriptionController.instance.shouldKeepAudioLocal,
      endPending: _pendingEnd != null,
      autoSyncOn: _preferences.autoSyncOfflineRecordings,
    );
  }

  /// Closes the live socket as an intentional stop (its late close event is fenced by the socket
  /// generation, so no outage or recovery follows) and stops every reconnect. INV-CAP-1: the BLE
  /// subscription remains live through native handoff and on Dart fallback.
  void _parkLockedUplink() {
    _markLockedUplinkPark('parked');
    final recording = activeRecordingId;
    if (recording != null && _parkedRecording?.id != recording) {
      _parkedRecording = (id: recording, at: _now());
    }
    final coordinator = RecordingTransferCoordinator.instance;
    // A request already sent finishes; the upload gate holds the pass's next one (SCA-9445).
    coordinator.holdsBacklogForParkedUplink = _parkedUplinkBacklogHold;
    _liveRecovery.kickTimer?.cancel();
    _liveRecovery.kickTimer = null;
    _keepAliveTimer?.cancel();
    _keepAliveTimer = null;
    final handle = _wedgeSession?.handle;
    if (handle != null && handle >= 0) _wedgeMonitor.setTranscriptExpected(handle, false);
    unawaited(_abandonTranscriptionSocket(reason: LockedUplinkPark.experiment));
    _publishCaptureChange();
  }

  void _unparkLockedUplink(String reason) {
    _markLockedUplinkPark('unparked', reason);
    final coordinator = RecordingTransferCoordinator.instance;
    if (identical(coordinator.holdsBacklogForParkedUplink, _parkedUplinkBacklogHold)) {
      coordinator.holdsBacklogForParkedUplink = null;
    }
    if (_captureControllerDisposed) return;
    _publishCaptureChange();
    if (_lockedPark.defersUplink) return; // Re-parks within seconds, or calls [_resumeUnparkedUplink].
    _resumeUnparkedUplink();
    if (shouldResumeParkedUplinkBacklog(reason)) {
      unawaited(coordinator.wake(WakeTrigger.parkedUplinkUnparked));
    }
  }

  Future<void> _bindUnparkedRecording(String previousId) async {
    final phone = _wal.getSyncs().phone;
    if (phone is LocalWalSyncImpl) phone.changeParkRecordingSession(activeRecordingId);
    _captureEvidenceIdentity.reset();
    if (!_usesNativeIngress || _ingressPort?.supportsIngressHealth == false) _markCaptureStarted();
    onMobileBatchCaptureEnded?.call(previousId);
    // Refresh just the saved identity. Reconfiguring BLE would briefly
    // give native streaming ownership while Dart still has the subscription.
    if (!Platform.isAndroid) return;
    final raw = _preferences.getString('nativeBleStreamConfig');
    if (raw.isEmpty) return;
    try {
      final config = jsonDecode(raw) as Map<String, dynamic>;
      if (config['uid'] != _preferences.uid ||
          config['deviceId'] != _recordingDevice?.id ||
          config['recordingSessionId'] != previousId) {
        return;
      }
      config['recordingSessionId'] = activeRecordingId;
      await _preferences.saveString('nativeBleStreamConfig', jsonEncode(config));
    } catch (error) {
      Logger.debug('[Capture] native park identity update failed: ${error.runtimeType}');
    }
  }

  void _resumeUnparkedUplink() {
    if (_captureControllerDisposed) return;
    final parked = _parkedRecording;
    _parkedRecording = null;
    if (parked != null && parked.id == activeRecordingId && _committedUplinkAdmitted) {
      final timeout = UplinkSilenceTimer.fromPreference(_preferences.conversationSilenceDuration);
      if (_now().difference(parked.at) >= timeout) {
        // FIFO with KeepAliveTick. Roll correlation and WAL ownership together
        // without replacing the physical session or its BLE subscription.
        unawaited(_dispatchLogged(ParkedRecordingExpired(parked.id)));
      } else {
        final phone = _wal.getSyncs().phone;
        if (phone is LocalWalSyncImpl) phone.changeParkRecordingSession(parked.id);
      }
    }
    _startKeepAliveServices();
    _kickLiveRecovery('locked_uplink_unpark');
  }

  /// While parked the uplink returns the moment durable custody stops holding every frame.
  void _checkParkedCustody(bool walAccepted, List<int> payload) {
    final phone = _wal.getSyncs().phone;
    if (!walAccepted) _lockedPark.holdRefusedFrame(payload);
    final reason = !walAccepted || phone is! LocalWalSyncImpl
        ? 'wal_refused'
        : !_pendantDurableRingCustodyActive()
            ? 'no_durable_custody'
            : phone.retentionRisk?.refusesAudio == true
                ? 'retention_risk'
                : phone.pendantStorageBackpressureActive
                    ? 'storage_backpressure'
                    : null;
    if (reason != null) _lockedPark.unpark(reason);
  }
}
