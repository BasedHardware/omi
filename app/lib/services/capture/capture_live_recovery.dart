part of 'capture_controller.dart';

/// Mutable state for [_CaptureLiveRecovery]. Lives in one controller field so
/// the self-healing paths stay out of the controller body.
class _LiveRecoveryState {
  /// Last codec each pendant reported. A codec read that fails or times out
  /// falls back to it instead of wedging the serialized capture queue.
  final Map<String, BleAudioCodec> codecByDevice = {};

  /// Set by an explicit caller stop (e.g. the voice-profile flow taking the
  /// phone mic). Orphan audio is then neither persisted nor used to restart.
  bool deviceStoppedByCaller = false;

  Timer? kickTimer;
  bool kickDueWhileReconnectInFlight = false;
  CaptureSessionToken? kickDueToken;
  final List<DateTime> kicks = [];

  BleDeviceSource? orphanSource;
  int orphanDropped = 0;
  DateTime? lastOrphanAt;
  DateTime? lastOrphanLogAt;
  DateTime? lastOrphanRestartAt;
  int orphanPackets = 0;

  /// A pendant start arrived inside a capture-fencing sync pass.
  bool deferredStart = false;
  bool deferredStartRunning = false;

  /// Transcript stall watchdog: the socket it watches, its server frame and
  /// sent audio byte counts at the last tick, when the frame count last moved,
  /// and pendant audio time with no transcript.
  Timer? stallTimer;
  TranscriptSegmentSocketService? stallSocket;
  int stallFrames = 0;
  int stallAudioBytes = 0;
  DateTime? stallFrameAt;
  DateTime? stallTickAt;
  Duration stallAudioWithoutTranscript = Duration.zero;

  /// Stall reconnects since the last transcript. Survives the reconnect so a
  /// backend that accepts sockets but never answers backs the watchdog off.
  int stallRecoveries = 0;
}

/// Capture-recovery analytics; one registered event, bounded fields.
void _emitCaptureRecovery(CaptureRecoveryObservedKind kind, CaptureRecoveryObservedTrigger trigger) {
  try {
    const TypedEvents().emit(CaptureRecoveryObserved(kind: kind, trigger: trigger));
  } catch (error) {
    Logger.debug('[Capture] recovery analytics failed: $error');
  }
}

/// Live-capture recovery: reconnect the transcription socket after a server
/// close, a network change or an app resume, and never drop pendant audio that
/// arrives while capture holds no BLE listener.
extension _CaptureLiveRecovery on CaptureController {
  /// Spacing of kicked reconnect attempts, indexed by attempts in the last
  /// five minutes. The periodic timer stays idle while a retry is pending.
  static const _kickBackoff = [
    Duration(seconds: 1),
    Duration(seconds: 20),
    Duration(seconds: 40),
    Duration(seconds: 80),
    Duration(seconds: 160),
  ];
  static const _kickWindow = Duration(minutes: 5);
  static const _minimumReconnectInterval = Duration(seconds: 20);
  static const _orphanRestartInterval = Duration(seconds: 30);
  static const _orphanEpisodeGap = Duration(seconds: 5);
  static const _codecReadTimeout = Duration(seconds: 35);

  /// Close codes the server sends for a session that cannot resume by itself.
  static const _terminalCloseCodes = {1008, 4001, 4002, 4004, 4005};

  /// Listen sends a text heartbeat every 10 s on every session, speech or not,
  /// so three missed while audio flows is a stalled server, not a quiet room.
  static const _stallSocketSilence = Duration(seconds: 30);

  /// Pendant audio time with no transcript, counted only for pendants that stop
  /// sending in silence. Half the wedge monitor's 2 minute window, so a
  /// reconnect is tried before `bytes_sent_no_transcript` flags.
  static const _stallTranscriptSilence = Duration(seconds: 60);
  static const _stallTick = Duration(seconds: 10);

  /// Each stall reconnect with no transcript since doubles both limits, up to 8x.
  static const _stallMaxBackoffSteps = 3;

  void _installLiveRecovery() {
    lifetime.listen<void>(_connectivity.networkChanges, (_) => _kickLiveRecovery('network_change'));
    OrphanAudioRoute.sink = _onOrphanAudio;
    lifetime.own(() {
      if (identical(OrphanAudioRoute.sink, _onOrphanAudio)) OrphanAudioRoute.sink = null;
      _liveRecovery.kickTimer?.cancel();
      _clearTranscriptStallWatchdog();
    });
  }

  Future<BleAudioCodec> _rememberingCodec(String deviceId, Future<BleAudioCodec> Function() read) async {
    try {
      final codec = await read().timeout(_codecReadTimeout);
      _liveRecovery.codecByDevice[deviceId] = codec;
      return codec;
    } catch (error) {
      final known = _liveRecovery.codecByDevice[deviceId];
      if (known == null) rethrow;
      Logger.debug('[Capture] codec read failed ($error); using last known $known');
      return known;
    }
  }

  void _kickLiveRecoveryAfterClose(int? closeCode) {
    if (_terminalCloseCodes.contains(closeCode)) return;
    _kickLiveRecovery('socket_closed_${closeCode ?? 'none'}');
  }

  /// Bring capture back whenever it should be on: re-install a missing pendant
  /// audio stream, and reconnect a socket that is not delivering transcripts.
  void _kickLiveRecovery(String reason) {
    if (_captureControllerDisposed || _fenceUplinkForSync()) return;
    if (_committedUplinkAdmitted && _bleBytesStream == null) {
      _uplinkReconcileNeeded = true;
      if (!_uplinkReconcileRunning) {
        _uplinkReconcileRunning = true;
        unawaited(_reconcileFencedUplink());
      }
    }
    if (!_shouldReconnectTranscriptionSocket || _transcriptServiceReady) return;
    final pendingKick = _liveRecovery.kickTimer?.isActive ?? false;
    final expedite = reason == 'network_change' || reason == 'connectivity_restored' || reason == 'app_resumed';
    if (pendingKick && !expedite) {
      return;
    }
    if (recordingState == RecordingState.deviceRecord) _socketReconnectPending = true;
    if (!(_keepAliveTimer?.isActive ?? false)) _startKeepAliveServices();
    final now = _now();
    final kicks = _liveRecovery.kicks..removeWhere((at) => now.difference(at) > _kickWindow);
    final backoff = expedite ? Duration.zero : _kickBackoff[kicks.length.clamp(0, _kickBackoff.length - 1)];
    final lastAttempt = _keepAliveLastExecutedAt;
    final untilRateLimit =
        lastAttempt == null ? Duration.zero : lastAttempt.add(_minimumReconnectInterval).difference(now);
    final delay = backoff > untilRateLimit ? backoff : untilRateLimit;
    Logger.debug('[Capture] live recovery ($reason) in ${delay.inSeconds}s');
    final token = _sessionOwner?.token;
    if (pendingKick) _liveRecovery.kickTimer?.cancel();
    _liveRecovery.kickTimer = _scheduling.once(delay, () => unawaited(_runKickedReconnect(token)));
  }

  /// One immediate keep-alive tick, under the same guards and in-flight
  /// de-duplication as the periodic one.
  Future<void> _runKickedReconnect(CaptureSessionToken? token) async {
    _liveRecovery.kickTimer = null;
    if (_captureControllerDisposed || !_captureSessionIsCurrent(token)) return;
    if (!_shouldReconnectTranscriptionSocket || _transcriptServiceReady || !recordingDeviceServiceReady) return;
    if (!_auth.isSignedIn()) return;
    if (_keepAliveReconnectInFlight) {
      // The timer's backoff has elapsed. Preserve this retry until the active
      // connect settles instead of dropping it at the in-flight guard.
      _liveRecovery.kickDueWhileReconnectInFlight = true;
      _liveRecovery.kickDueToken = token;
      return;
    }
    if (_reconnectCooldownRemaining() > Duration.zero) {
      _kickLiveRecovery('reconnect_rate_limited');
      return;
    }
    _liveRecovery.kicks.add(_now());
    _keepAliveLastExecutedAt = _now();
    _keepAliveReconnectInFlight = true;
    try {
      await _capture.dispatch(const KeepAliveTick());
    } catch (error) {
      Logger.debug('[Capture] kicked reconnect failed: $error');
    } finally {
      _keepAliveReconnectInFlight = false;
    }
    final retryDue = _liveRecovery.kickDueWhileReconnectInFlight;
    final retryToken = _liveRecovery.kickDueToken;
    _liveRecovery.kickDueWhileReconnectInFlight = false;
    _liveRecovery.kickDueToken = null;
    if (retryDue &&
        !_captureControllerDisposed &&
        _captureSessionIsCurrent(retryToken) &&
        !_transcriptServiceReady &&
        _shouldReconnectTranscriptionSocket) {
      await _runKickedReconnect(retryToken);
      return;
    }
    if (!_transcriptServiceReady && _shouldReconnectTranscriptionSocket) {
      _kickLiveRecovery('reconnect_failed');
    }
  }

  Duration _reconnectCooldownRemaining() {
    final lastAttempt = _keepAliveLastExecutedAt;
    if (lastAttempt == null) return Duration.zero;
    final remaining = lastAttempt.add(_minimumReconnectInterval).difference(_now());
    return remaining > Duration.zero ? remaining : Duration.zero;
  }

  void _transcriptionSocketRecovered() {
    _liveRecovery.kickTimer?.cancel();
    _liveRecovery.kickTimer = null;
    _liveRecovery.kicks.clear();
  }

  /// Watch a ready socket for a stalled server. Only transports that count
  /// server frames (the Omi Listen socket) are watched; others never arm.
  void _armTranscriptStallWatchdog() {
    final socket = _socket;
    final counts = socket?.serverFrameCounts;
    if (_captureControllerDisposed || socket == null || counts == null || socket.customSttMode) {
      _clearTranscriptStallWatchdog();
      return;
    }
    final now = _now();
    final state = _liveRecovery
      ..stallSocket = socket
      ..stallFrames = counts.serverFrames
      ..stallAudioBytes = socket.binaryAudioBytesSent
      ..stallFrameAt = now
      ..stallTickAt = now
      ..stallAudioWithoutTranscript = Duration.zero;
    state.stallTimer ??= _scheduling.periodic(_stallTick, (_) => _checkTranscriptStall());
  }

  void _clearTranscriptStallWatchdog() {
    final state = _liveRecovery;
    state.stallTimer?.cancel();
    state.stallTimer = null;
    state.stallSocket = null;
    state.stallFrameAt = null;
    state.stallTickAt = null;
    state.stallAudioWithoutTranscript = Duration.zero;
  }

  void _noteTranscriptProgress() {
    _liveRecovery
      ..stallAudioWithoutTranscript = Duration.zero
      ..stallRecoveries = 0;
  }

  /// Pendant live capture streaming to a ready socket. Paused, muted, batch,
  /// phone mic, call, parked and sync-fenced capture are never judged.
  bool get _transcriptStallWatchable {
    if (_captureControllerDisposed || !_transcriptServiceReady || SyncWakeScope.syncOnly) return false;
    final staged = _capture.stagedReadModel;
    return recordingState == RecordingState.deviceRecord &&
        staged.phase == CapturePhase.pendantLive &&
        !staged.phoneOwnsCapture &&
        !staged.callActive &&
        _microphone == null &&
        !isPaused &&
        !_preferences.capturePolicy.muted &&
        !_preferences.batchModeEnabled &&
        !_mobileBatchOwnsSocketAudio &&
        !_lockedPark.parked;
  }

  void _checkTranscriptStall() {
    final state = _liveRecovery;
    final socket = _socket;
    final counts = socket?.serverFrameCounts;
    if (socket == null || counts == null || !identical(socket, state.stallSocket)) {
      _clearTranscriptStallWatchdog();
      return;
    }
    final now = _now();
    final lastTick = state.stallTickAt ?? now;
    state.stallTickAt = now;
    final watchable = _transcriptStallWatchable;
    if (!watchable) state.stallRecoveries = 0;
    final audioBytes = socket.binaryAudioBytesSent;
    final audioSent = audioBytes != state.stallAudioBytes;
    state.stallAudioBytes = audioBytes;
    // A late tick means the process was suspended and queued frames are not
    // delivered yet; an unwatched interval says nothing about the server.
    if (!watchable || now.difference(lastTick) > _stallTick * 2) {
      state
        ..stallFrames = counts.serverFrames
        ..stallFrameAt = now
        ..stallAudioWithoutTranscript = Duration.zero;
      return;
    }
    if (counts.serverFrames != state.stallFrames) {
      state
        ..stallFrames = counts.serverFrames
        ..stallFrameAt = now;
    }
    if (!audioSent) return;
    // A pendant that streams a quiet room sends audio with nothing to transcribe,
    // so only one that stops sending in silence makes transcript silence a stall.
    final device = _recordingDevice;
    if (device != null && DeviceUtils.pausesAudioInSilence(device)) {
      state.stallAudioWithoutTranscript += now.difference(lastTick);
    }
    final backoff = 1 << state.stallRecoveries.clamp(0, _stallMaxBackoffSteps);
    final frameSilence = now.difference(state.stallFrameAt ?? now);
    // A server that never sent its heartbeat is judged only by transcript silence.
    if (counts.serverHeartbeats > 0 && frameSilence >= _stallSocketSilence * backoff) {
      _recoverStalledTranscriptSocket(socket, 'socket_silent', frameSilence, counts.serverHeartbeats);
    } else if (state.stallAudioWithoutTranscript >= _stallTranscriptSilence * backoff) {
      _recoverStalledTranscriptSocket(
          socket, 'no_transcript', state.stallAudioWithoutTranscript, counts.serverHeartbeats);
    }
  }

  /// Close the stalled socket; the close path reconnects under the kicked
  /// reconnect's backoff, rate limit and session guards.
  void _recoverStalledTranscriptSocket(
      TranscriptSegmentSocketService socket, String trigger, Duration silent, int heartbeats) {
    _clearTranscriptStallWatchdog();
    final attempt = ++_liveRecovery.stallRecoveries;
    Logger.debug('[Capture] transcription socket stalled ($trigger, ${silent.inSeconds}s); reconnecting');
    unawaited(DebugLogManager.logWarning('transcription_socket_stalled', {
      'trigger': trigger,
      'silent_seconds': silent.inSeconds,
      'heartbeats': heartbeats,
      'attempt': attempt,
    }));
    // Before stop() marks the socket intentional: the wedge monitor and the
    // background socket health must count this close as a drop.
    _completeWedgeSession(socket, intentional: false);
    if (_socketHealthRecordingId case final id?) {
      _backgroundSocketHealth.closed(_preferences.uid, id, background: _socketHealthBackground);
    }
    unawaited(() async {
      try {
        await socket.stop(reason: 'transcript stall watchdog');
      } catch (error) {
        Logger.debug('[Capture] stalled socket stop failed: $error');
      }
      // stop() drops the socket's listeners, so the close may never reach
      // capture; every reconnect path skips a socket still marked ready.
      if (!_captureControllerDisposed && identical(_socket, socket) && _transcriptServiceReady) onClosed();
    }());
  }

  bool _orphanAudioAdmitted(String deviceId, {bool ignoreMute = false}) {
    if (_captureControllerDisposed) return false;
    final device = _recordingDevice;
    final suspension = _pendantSuspension;
    final reconnect = suspension?.reason == SuspendReason.reconnect &&
        suspension?.deviceId == deviceId &&
        suspension?.accountId == _preferences.uid &&
        _auth.isSignedIn();
    // The physical link can return before the provider's debounced connect.
    // Retain received frames for the exact account/device even while its
    // recordingDevice mirror is null. Only a later start may restore identity.
    if (device?.id != deviceId && !(device == null && reconnect)) return false;
    final type = device?.type ?? (reconnect ? suspension?.deviceType : null);
    if (type != DeviceType.omi && type != DeviceType.openglass) return false;
    if ((!ignoreMute && (_preferences.capturePolicy.muted || (reconnect && suspension!.wasPaused))) ||
        _preferences.batchModeEnabled) {
      return false;
    }
    if (_liveRecovery.deviceStoppedByCaller || (suspension != null && !reconnect)) return false;
    final staged = _capture.stagedReadModel;
    return !staged.phoneOwnsCapture && !staged.callActive;
  }

  /// Pendant audio the transport received while capture held no listener.
  /// Persist it to the safety WAL (later uploaded like any recording), then
  /// try to bring live capture back.
  ///
  /// The write is synchronous and never moves a WAL session boundary: frames
  /// are stored only while the WAL already tracks this pendant's codec (the
  /// pendant was the last source). Otherwise they are counted and dropped, so
  /// orphan audio can never race a live start or retag a phone session.
  void _onOrphanAudio(String deviceId, List<int> packet) {
    if (!_orphanAudioAdmitted(deviceId) || packet.length <= BleDeviceSource.headerSize) return;
    final state = _liveRecovery;
    final now = _now();
    final last = state.lastOrphanAt;
    state.lastOrphanAt = now;
    if (last == null || now.difference(last) > _orphanEpisodeGap) state.orphanSource = null;
    state.orphanPackets++;
    final codec = state.codecByDevice[deviceId];
    final phone = _wal.getSyncs().phone;
    final persistable = codec != null && codec.isOpusSupported() && phone.currentCodec == codec;
    if (persistable) {
      final source = state.orphanSource ??=
          BleDeviceSource(codec: codec, deviceId: deviceId, deviceModel: _activeSource?.deviceModel ?? 'Omi');
      final owned = BleDeviceSource.ownPacket(packet);
      for (final frame in source.processBytes(owned)) {
        phone.onFrameCaptured(frame, captureRoot: _captureEvidenceRoot);
      }
      CaptureContinuityMonitor.instance.onFrameInCustody();
    } else {
      state.orphanDropped++;
    }
    final lastLog = state.lastOrphanLogAt;
    if (lastLog == null || now.difference(lastLog) > const Duration(minutes: 10)) {
      state.lastOrphanLogAt = now;
      _emitCaptureRecovery(
          CaptureRecoveryObservedKind.pendantAudioOrphaned, CaptureRecoveryObservedTrigger.orphanAudio);
      unawaited(DebugLogManager.logWarning('capture_stopped_with_device_streaming', {
        'phase': _capture.stagedReadModel.phase.name,
        'recording_state': recordingState.name,
        'persisted': persistable,
        'packets': state.orphanPackets,
        'dropped': state.orphanDropped,
      }));
    }
    _restartFromOrphanAudio(now);
  }

  /// A pendant that streams to nobody: re-install the stream if capture still
  /// owns it, or start capture if a connect skipped it (e.g. during a sync).
  void _restartFromOrphanAudio(DateTime now) {
    final last = _liveRecovery.lastOrphanRestartAt;
    if (last != null && now.difference(last) < _orphanRestartInterval) return;
    if (SyncWakeScope.syncOnly || isPaused) return;
    _liveRecovery.lastOrphanRestartAt = now;
    if (_capture.stagedReadModel.phase == CapturePhase.pendantLive) {
      _kickLiveRecovery('orphan_audio');
      return;
    }
    _startIdlePendantCapture(CaptureRecoveryObservedTrigger.orphanAudio);
  }

  /// Foreground: reconnect what is down, and start a connected pendant that
  /// capture left idle (a skipped or failed start).
  void _recoverCaptureOnResume() {
    _kickLiveRecovery('app_resumed');
    if (SyncWakeScope.syncOnly) {
      if (_recordingDevice != null) _deferDeviceStartPastSyncPass(trigger: CaptureRecoveryObservedTrigger.appResumed);
      return;
    }
    // A muted pendant left idle (a failed or skipped start) is started too: a
    // muted device start lands paused with its button listener, so the Paused
    // card and the double-tap unmute come back without an app reinstall.
    _startIdlePendantCapture(CaptureRecoveryObservedTrigger.appResumed, admitMuted: true);
  }

  bool _idlePendantNeedsCapture({bool admitMuted = false}) {
    final device = _recordingDevice;
    if (_captureControllerDisposed || device == null || !_orphanAudioAdmitted(device.id, ignoreMute: admitMuted)) {
      return false;
    }
    return _capture.stagedReadModel.phase == CapturePhase.idle && (admitMuted || !isPaused);
  }

  void _startIdlePendantCapture(CaptureRecoveryObservedTrigger trigger, {bool admitMuted = false}) {
    if (!_idlePendantNeedsCapture(admitMuted: admitMuted)) return;
    Logger.debug('[Capture] pendant connected with capture idle; starting device capture (${trigger.wireName})');
    _emitCaptureRecovery(CaptureRecoveryObservedKind.captureStartRedriven, trigger);
    unawaited(streamDeviceRecording(device: _recordingDevice).catchError((Object error) {
      Logger.debug('[Capture] idle pendant capture start failed: $error');
    }));
  }

  /// A pendant start requested while an upload pass fences live capture. The
  /// pass used to swallow it, leaving a connected pendant uncaptured (and a
  /// legacy pendant discarding audio) until a cold start. Start it the moment
  /// the fence drops; the pass itself has a hard time limit.
  void _deferDeviceStartPastSyncPass({
    CaptureRecoveryObservedTrigger trigger = CaptureRecoveryObservedTrigger.syncPass,
  }) {
    final state = _liveRecovery;
    if (!state.deferredStart) {
      _emitCaptureRecovery(CaptureRecoveryObservedKind.captureStartSkipped, trigger);
      unawaited(
          DebugLogManager.logWarning('capture_start_skipped', {'reason': 'sync_pass', 'trigger': trigger.wireName}));
    }
    state.deferredStart = true;
    if (state.deferredStartRunning) return;
    state.deferredStartRunning = true;
    unawaited(_runDeferredDeviceStart());
  }

  Future<void> _runDeferredDeviceStart() async {
    final state = _liveRecovery;
    try {
      // A coalesced periodic wake can raise the next fence in the same turn
      // this one drops; a start swallowed again re-arms the flag and loops.
      while (state.deferredStart) {
        while (SyncWakeScope.syncOnly) {
          await SyncWakeScope.whenIdle;
          if (_captureControllerDisposed) return;
        }
        state.deferredStart = false;
        // Replays exactly the start the pass swallowed, for any pendant and mode.
        // A phone recording or call that owns capture now is not a reason to drop
        // it: the reducer records the pendant as suspended and resumes it after.
        final device = _recordingDevice;
        final staged = _capture.stagedReadModel;
        if (device == null || state.deviceStoppedByCaller || staged.pendantOwns || _pendantSuspension != null) {
          return;
        }
        _emitCaptureRecovery(
            CaptureRecoveryObservedKind.captureStartRedriven, CaptureRecoveryObservedTrigger.passEnded);
        await streamDeviceRecording(device: device);
      }
    } catch (error) {
      Logger.debug('[Capture] deferred device start failed: $error');
    } finally {
      state.deferredStartRunning = false;
      if (state.deferredStart && !_captureControllerDisposed) {
        state.deferredStartRunning = true;
        unawaited(_runDeferredDeviceStart());
      }
    }
  }

  /// A mute that outlived the app process: the audio start correctly refused
  /// to subscribe, so it never reached its own pause mark. Commit the session
  /// as paused instead of failing it closed to idle, which hid Resume, dropped
  /// the button subscription and left double-press nothing to resume.
  void _commitMutedStartAsPaused() {
    if (!isPaused || _recordingDevice == null) return;
    if (recordingState == RecordingState.deviceRecord || recordingState == RecordingState.pause) return;
    final phase = _capture.stagedReadModel.phase;
    if (phase != CapturePhase.pendantPaused && phase != CapturePhase.pendantBatchPaused) return;
    updateRecordingState(RecordingState.pause);
    unawaited(BatteryWidgetService().updateMuteState(true));
    _publishCaptureChange();
  }

  /// Pause (app, quick action, Siri or pendant double-press).
  Future<void> _pauseReporting(CaptureEvent event, CaptureMuteSource source) async {
    final wasPaused = isPaused;
    final outcome = await _capture.dispatch(event);
    outcome.throwIfFailed();
    _reportMuteToggled(source, wasPaused: wasPaused);
  }

  /// `Recording Mute Toggled`, once per mute or unmute that took effect, whichever path asked.
  /// The pendant's own state is read mid-transition (a phone recording handing back to the
  /// pendant), before the new owner is published: it is always the device, and every other
  /// path reads the staged owner.
  void _reportMuteToggled(CaptureMuteSource source, {required bool wasPaused}) {
    if (isPaused == wasPaused) return;
    // Only a person's mute: system policy writes (suspension, disconnect) leave the start step alone.
    _noteStartStep(isPaused ? RecordingStartStep.captureMuted : RecordingStartStep.awaitingAudio, activeRecordingId);
    final phone = source != CaptureMuteSource.pendantState && _capture.stagedReadModel.liveOwnerName == 'phone';
    PlatformManager.instance.analytics.recordingMuteToggled(
      muted: isPaused,
      recordingType: phone ? 'phone' : 'device',
      source: source.wireName,
    );
  }

  /// Resume (app, quick action or pendant double-press). Muted with no paused
  /// session, Resume only clears the mute, so also start the idle pendant.
  Future<void> _resumeStartingIdlePendant(CaptureEvent event, CaptureMuteSource source) async {
    final wasPaused = isPaused;
    final idleMuted = isPaused && _recordingDevice != null && _capture.readModel.phase == CapturePhase.idle;
    final outcome = await _dispatchWithResumeFence(event);
    outcome.throwIfFailed();
    _reportMuteToggled(source, wasPaused: wasPaused);
    final device = _recordingDevice;
    if (!idleMuted || _captureControllerDisposed || device == null || isPaused) return;
    if (_liveRecovery.deviceStoppedByCaller || _pendantSuspension != null) return;
    final staged = _capture.stagedReadModel;
    if (staged.phase != CapturePhase.idle || staged.phoneOwnsCapture || staged.callActive) return;
    await streamDeviceRecording(device: device, userInitiated: true);
  }
}

extension PendantControlRecovery on CaptureController {
  // A failed mute write drops ownership and button notifications. A retry on
  // that link must never take over from a call, phone session or explicit stop.
  bool canRetryPendantControl(String deviceId) {
    final model = _capture.stagedReadModel;
    return !_captureControllerDisposed &&
        !_liveRecovery.deviceStoppedByCaller &&
        !_omiCallActive &&
        !model.callActive &&
        model.phase == CapturePhase.idle &&
        model.pendantSuspension == null &&
        model.connectedDevice?.id == deviceId &&
        _recordingDevice?.id == deviceId;
  }

  Future<bool> restorePausedPendantButton(String deviceId) async {
    if (!isPaused || !canRetryPendantControl(deviceId)) return false;
    await streamButton(deviceId);
    return _bleButtonStream != null && isPaused && canRetryPendantControl(deviceId);
  }
}
