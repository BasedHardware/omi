// Transcription control on AppState: toggle semantics, audio recording mode,
// and the microphone/system-audio permission flows behind them.
//
// The toggle writes AssistantSettings.audioRecordingMode rather than directly
// starting or stopping capture -- the persisted mode is the intent that capture
// reconciliation restores across launches and settings syncs.
@preconcurrency import AVFoundation
import Combine
import SwiftUI
@preconcurrency import UserNotifications

@MainActor
extension AppState {
  func toggleTranscription() {
    if isTranscribing {
      AssistantSettings.shared.audioRecordingMode = .off
    } else {
      let requested = AssistantSettings.shared.audioRecordingModeWhenEnabled
      if !AudioCaptureService.checkPermission() {
        requestMicrophonePermission()
      }
      AssistantSettings.shared.audioRecordingMode = requested
    }
  }

  /// Starts transcription. `userInitiated` is false on automatic paths (launch,
  /// reactivation, key load, sync, wake, rotations, post-onboarding), which must
  /// never raise the mic TCC sheet — see `MicrophoneCaptureAuthorizationPolicy`.
  func startTranscription(
    source: AudioSource? = nil,
    conversationRole: MeetingConversationBoundaryPolicy.Role = .ambient,
    userInitiated: Bool = true,
    armedRetry: Bool = false,
    launchContext: CaptureLaunchContext.Kind? = nil,
    replayPCM: Data = Data(),
    account continuedAccount: RuntimeOwnerAuthorizationSnapshot? = nil
  ) {
    guard !isTranscribing else { return }
    if ArmedCaptureRecoveryPolicy.shouldDeferStart(
      transitionInFlight: armedMicrophoneTransitionInFlight, userInitiated: userInitiated)
    {
      return
    }
    if userInitiated {
      // A manual start ends any remembered automatic flap episode, including
      // the recovered-but-still-continuable interval.
      armedMicrophoneRecovery.cancel()
    } else if armedMicrophoneRecovery.isWaitingOrProbing && !armedRetry {
      return
    }
    guard AssistantSettings.shared.audioRecordingMode != .off else {
      log("Transcription: start ignored because Audio Recording is Off")
      return
    }
    if deferMeetingRelaunchStart(
      source: source, conversationRole: conversationRole, userInitiated: userInitiated,
      armedRetry: armedRetry, launchContext: launchContext)
    {
      return
    }
    sttSession.prepareForStart()
    resetCaptureRecoveryBudgets()
    isMicrophoneSignalMissing = false
    currentConversationRole = conversationRole
    meetingBoundaryInProgress = false
    pendingMeetingState = nil
    pendingMeetingEndedAt = nil
    conversationRotationInFlight = false
    pendingPreferredMicReapplyDeviceID = nil
    pendingPreferredMicReapplyDeviceName = nil
    lastPreferredMicSwapAt = nil
    // A new session re-evaluates the route from scratch: the user may have unplugged the
    // dead device, and pinning last session's heal would ignore a working default.
    silentMicHealedDeviceID = nil
    meetingEndFinalizationInProgress = false

    // Paywall hard-stop: every code path that enables the mic + WS streaming
    // funnels through here, including auto-restart from sleep and toggle
    // shortcuts. Refuse to start and surface the upgrade popup.
    if blockIfPaywalled() { return }

    // Use provided source or fall back to current setting
    let effectiveSource = source ?? audioSource
    var recordingConversationSource = currentConversationSource

    // For BLE device, check if device is connected
    if effectiveSource == .bleDevice {
      guard DeviceProvider.shared.isConnected else {
        showAlert(title: "Device Not Connected", message: "Please connect a wearable device first.")
        return
      }
    } else {
      // For microphone: user-initiated starts may raise the sheet (or the denied
      // alert); automatic starts abandon and let the intent wait for an explicit
      // Listen/Grant action instead of re-prompting after a skip.
      let action = MicrophoneCaptureAuthorizationPolicy.action(
        for: microphoneAuthorizationForTesting ?? AudioCaptureService.authorizationStatus(),
        userInitiated: userInitiated)
      guard action == .proceed else {
        if action == .abandonAutomaticStart {
          log(
            "Transcription: automatic start abandoned — microphone permission not granted; automatic paths never prompt"
          )
          if armedRetry {
            recordSilentMicDiagnostic(detection: nil, phase: "armed_retry", result: "permission_abandoned")
            armedMicrophoneRecovery.cancel()
          }
        } else {
          requestMicrophonePermission()
        }
        return
      }
    }

    if effectiveSource == .microphone && !userInitiated && !armedRetry {
      let presence = CapturePresence.current()
      if ArmedCaptureRecoveryPolicy.shouldWaitForUpdateRelaunch(
        isUpdateRelaunch: CaptureLaunchContext.kindForStart() == .updateRelaunch,
        consoleActive: presence.consoleSessionActive,
        screenLocked: presence.screenLocked,
        displaysAsleep: presence.displaysAsleep)
      {
        armedMicrophoneRecovery.enter(appState: self)
        return
      }
    }

    // Still the previous recording's account here; what it could not send stays with it.
    let account = continuedAccount ?? OwnerBoundWork.accountToBind()
    let replayPCM = Self.carriedAudio(replayPCM, from: captureAccount, to: account)

    do {
      // Get effective language from settings (handles auto-detect vs single language)
      let languageSelection = AssistantSettings.shared.transcriptionLanguageSelection
      log(
        "Transcription: Using language=\(languageSelection.effective) (autoDetect=\(AssistantSettings.shared.transcriptionAutoDetect), selected=\(languageSelection.primary), onDevice=\(String(describing: languageSelection.onDeviceModel)))"
      )

      // Desktop transcribes on-device with Parakeet by default on Apple Silicon — no Deepgram.
      // Intel Macs and languages no on-device model covers use the cloud path. Force cloud for debugging
      // with OMI_FORCE_CLOUD_STT=1 or `defaults write <bundle> forceCloudSTT -bool true`. Identified basic
      // BLE matches mic (local, unnamed); cache miss / unknown plan fail open to BLE→cloud.
      let debugForceCloud = STTSessionState.debugForceCloudSTT(
        environmentForceCloud: ProcessInfo.processInfo.environment["OMI_FORCE_CLOUD_STT"] == "1",
        userDefaultsForceCloud: UserDefaults.standard.bool(forKey: "forceCloudSTT")
      )
      let preferLocalOnBasic =
        SubscriptionEntitlementService.shared.cachedDecisionForManagedProactivity() == .planGated
      Task { _ = await SubscriptionEntitlementService.shared.snapshot() }
      sttSession.beginRecording(
        audioSource: effectiveSource,
        isAppleSilicon: Self.isAppleSilicon,
        debugForceCloud: debugForceCloud,
        wakeWordNeedsRecognizableName: AssistantSettings.shared.wakeWordNeedsRecognizableName,
        preferLocalOnBasic: preferLocalOnBasic,
        language: languageSelection
      )
      let clientConversationId = UUID().uuidString.lowercased()
      currentClientConversationId = sttSession.useLocalSTT ? nil : clientConversationId

      if sttSession.useLocalSTT {
        log("Transcription: ON-DEVICE Parakeet mode (OMI_LOCAL_STT) — no cloud STT")
        startLocalTranscription(languageSelection, replayPCM: replayPCM)
      } else {
        // Always streaming via Python backend /v4/listen
        transcriptionService = try TranscriptionService(
          language: languageSelection.effective,
          clientConversationId: clientConversationId,
          conversationRole: currentConversationRole,
          account: account
        )
        // PCM the previous session could not send (WS-1) goes out first on open.
        transcriptionService?.enqueueReplayPrefix(replayPCM)
      }

      // Set conversation source based on audio source
      if effectiveSource == .bleDevice, let device = DeviceProvider.shared.connectedDevice {
        currentConversationSource = ConversationSource.from(deviceType: device.type)
        recordingInputDeviceName = device.displayName
      } else {
        currentConversationSource = .desktop
        recordingInputDeviceName = AudioCaptureService.getCurrentMicrophoneName()
      }
      recordingConversationSource = currentConversationSource

      // Initialize audio services based on source
      if effectiveSource == .microphone {
        // Initialize audio capture service. The user's persisted microphone
        // choice is resolved and applied in startMicCaptureIfNeeded(), off the
        // main actor, right before the device actually opens.
        audioCaptureService = AudioCaptureService()

        // Initialize audio mixer for combining mic and system audio
        audioMixer = AudioMixer()

        // VAD gate not used for Python backend streaming (backend handles its own VAD)
        vadGateService = nil

        // Initialize system audio capture if supported (macOS 14.4+). The user's one Audio
        // Recording mode controls intent + meeting gating; a hidden developer override may suppress
        // only the system tap without creating another user-facing policy.
        // Toggle the debug flag with: defaults write <bundle> disableSystemAudioCapture -bool true
        let recordingMode = audioRecordingMode
        if !shouldCaptureSystemAudio {
          log("Transcription: System audio capture disabled by developer override")
        } else if #available(macOS 14.4, *) {
          systemAudioCaptureService = SystemAudioCaptureService()
          log(
            "Transcription: System audio capture initialized (mode=\(recordingMode.rawValue), macOS 14.4+)"
          )
        } else {
          log("Transcription: System audio capture not available (requires macOS 14.4+)")
        }
      }
      // For BLE device, BleAudioService will be used in startAudioCapture

      // Streaming mode: start transcription service first, then audio on connect.
      // Local (Parakeet) mode has no WebSocket — start capture immediately instead.
      if sttSession.useLocalSTT {
        Task { [weak self] in
          await self?.startAudioCapture(source: effectiveSource, userInitiated: userInitiated)
        }
      } else {
        transcriptionService?.start(
          onSegments: { [weak self] segments in
            Task { @MainActor in
              self?.handleBackendSegments(segments)
            }
          },
          onEvent: { [weak self] event in
            Task { @MainActor in
              self?.handleListenEvent(event)
            }
          },
          onError: { [weak self] error in
            Task { @MainActor in
              if self?.stopRecordingIfItsAccountLeft() == true { return }
              logError("Transcription error", error: error)
              AnalyticsManager.shared.recordingError(
                error: error.localizedDescription,
                reason: "cloud_stt_error",
                source: self?.currentConversationSource.rawValue,
                stage: "streaming"
              )
              // Cloud WS gave up (reconnects exhausted) → try to keep recording on-device
              // instead of dropping it. Falls through to stopTranscription if not possible.
              self?.handleCloudSTTReconnectFailure()
            }
          },
          onConnected: { [weak self] in
            Task { @MainActor in
              log("Transcription: Connected to Python backend")
              // Start audio capture once connected
              await self?.startAudioCapture(source: effectiveSource, userInitiated: userInitiated)
            }
          },
          onDisconnected: {
            log("Transcription: Disconnected from Python backend")
          }
        )
      }

      isTranscribing = true
      captureAccount = account
      recordingGeneration &+= 1
      audioSource = effectiveSource
      currentTranscript = ""
      speakerSegments = []
      totalSegmentCount = 0
      totalWordCount = 0
      pendingSegmentsBeforeSession = []
      (liveSpeakerPersonMap, liveManualSpeakerPersonMap) = ([:], [:])
      LiveTranscriptMonitor.shared.clear()
      recordingStartTime = Date()
      currentBackendConversationId = nil
      pendingBackendConversationId = nil
      ignoredRotatedBackendConversationIds = []
      // One attempt identity spans this arming through every conversation
      // rotation to the session's terminalization; sessions created during the
      // attempt persist it so `Memory Created` can join the attempt.
      let captureContext =
        armedRetry
        ? armedMicrophoneRecovery.episodeContext
        : CaptureLaunchContext.kindForStart(override: launchContext)
      captureAttempt = CaptureAttemptOutcomeState(
        mode: AssistantSettings.shared.audioRecordingMode.rawValue,
        intent: userInitiated ? .userStart : .auto,
        launchContext: captureContext.rawValue,
        secondsSinceLaunch: CaptureLaunchContext.timeBucket(
          Date().timeIntervalSince(CaptureLaunchContext.launchedAt)),
        updateAttemptID: captureContext == .updateRelaunch ? CaptureLaunchContext.updateAttemptID : nil,
        armedEpisodeID: armedRetry ? armedMicrophoneRecovery.episodeID : nil)
      CaptureLaunchContext.hasStartedCapture = true
      AudioLevelMonitor.shared.reset()
      RecordingTimer.shared.start()

      log(
        "Transcription: Using source: \(effectiveSource.rawValue), device: \(recordingInputDeviceName ?? "Unknown")"
      )

      // Create crash-safe DB session for persistence
      let sessionGeneration = recordingGeneration
      // Snapshot provenance before any awaited microphone/device resolution;
      // a detector edge may rotate the live role while this task is suspended,
      // and a stop clears the attempt, but neither may rewrite the identity of
      // the session being created.
      let sessionConversationRole = currentConversationRole
      let sessionSource = currentConversationSource.rawValue
      let sessionCaptureAttemptId = captureAttempt?.attemptId
      let sessionUsesLocalSTT = sttSession.useLocalSTT
      let initialInputDeviceName = recordingInputDeviceName
      sessionCreationTask = Task { () -> Int64? in
        var createdSessionId: Int64?
        var resolvedInputDeviceName = initialInputDeviceName
        do {
          // Persist the microphone this session will actually use: an explicit
          // selection resolves asynchronously (off-main HAL read), so wait for
          // it here rather than recording the system-default name and leaving
          // the conversation with wrong input-device provenance. Microphone
          // sessions only — a BLE session's provenance is the BLE device.
          if effectiveSource == .microphone,
            let preferredName = await AudioCaptureService.resolvePreferredMicrophone()?.name
          {
            resolvedInputDeviceName = preferredName
            // Only a still-live recording's displayed provenance is rewritten.
            if recordingGeneration == sessionGeneration {
              recordingInputDeviceName = preferredName
            }
          }
          // The row is written even if this recording stopped (or a newer one
          // started) during the lookup: its stop adopts the row so segments
          // captured before it existed persist. Only the bind is generation-fenced.
          let sessionInputDeviceName =
            recordingGeneration == sessionGeneration ? recordingInputDeviceName : resolvedInputDeviceName
          let sessionId = try await OwnerBoundWork.$account.withValue(account) {
            try await TranscriptionStorage.shared.startSession(
              source: sessionSource,
              language: languageSelection.effective,
              timezone: TimeZone.current.identifier,
              inputDeviceName: sessionInputDeviceName,
              clientConversationId: sessionUsesLocalSTT ? nil : clientConversationId,
              conversationRole: sessionConversationRole,
              finalizationStrategy: sessionUsesLocalSTT ? .localSegments : .cloudReconcile,
              captureAttemptId: sessionCaptureAttemptId
            )
          }
          createdSessionId = sessionId
          // Stale after creation: the stop that ended this recording adopts the
          // row (or the reconciler sweeps it); never point a newer recording at
          // it, and stop here so the backend binding below cannot run either.
          guard self.bindCreatedSession(sessionId, recordingGeneration: sessionGeneration) else {
            return sessionId
          }
          try await self.finishCreatedSessionBinding(sessionId, generation: sessionGeneration)
          log("Transcription: Created DB session \(sessionId)")
        } catch {
          logError("Transcription: Failed to create DB session", error: error)
          // Non-fatal - continue recording even if DB fails
        }
        return createdSessionId
      }

      // Start 4-hour max recording timer
      maxRecordingTimer = Timer.scheduledTimer(
        withTimeInterval: maxRecordingDuration, repeats: false
      ) { [weak self] _ in
        Task { @MainActor in
          guard let self = self, self.isTranscribing else { return }
          log("Transcription: 4-hour limit reached - restarting session")
          let sessionId = self.currentSessionId
          let account = self.captureAccount
          let conversationRole = self.currentConversationRole
          let wasLocalSTT = self.sttSession.useLocalSTT
          let mic = self.localMicService
          let sys = self.localSystemService
          if wasLocalSTT {
            self.localMicService = nil
            self.localSystemService = nil
          }
          // Stop, durably queue finalization, and restart with the unsent PCM.
          let replay = self.stopAudioCapture()
          if wasLocalSTT {
            await mic?.finish()
            await sys?.finish()
            await self.flushTranscriptPersistence()
          }
          self.captureFinishedRecordingForLifecycleIfCloud(wasLocalSTT: wasLocalSTT)
          if let sessionId {
            try? await OwnerBoundWork.$account.withValue(account) {
              try await TranscriptionStorage.shared.finishSession(id: sessionId, reason: .maxDurationRotation)
            }
          }
          self.clearTranscriptionState(
            finalizationReason: .maxDurationRotation,
            runFinalizer: false,
            allowCloudForceProcess: false,
            finishSession: false
          )
          if let sessionId {
            Task {
              await OwnerBoundWork.$account.withValue(account) {
                await ConversationFinalizationService.shared.finalizeSession(
                  id: sessionId,
                  reason: .maxDurationRotation,
                  allowCloudForceProcess: false
                )
              }
            }
          }
          self.startNextPart(of: account, conversationRole: conversationRole, replayPCM: replay)
        }
      }

      // Track transcription started
      AnalyticsManager.shared.transcriptionStarted(
        attemptId: captureAttempt?.attemptId,
        mode: captureAttempt?.mode,
        intent: captureAttempt?.intent.rawValue)

      log("Transcription: Starting...")

    } catch {
      AnalyticsManager.shared.recordingError(
        error: error.localizedDescription,
        reason: "start_transcription_failed",
        source: recordingConversationSource.rawValue,
        stage: "startup"
      )
      showAlert(
        title: "Couldn't Start Transcription",
        message: UserFacingErrorPresentation.message(for: error, while: .transcription)
      )
    }
  }

  /// Start audio capture and pipe to transcription service
  /// - Parameter source: Audio source to capture from
  func startAudioCapture(
    source: AudioSource = .microphone,
    userInitiated: Bool = false
  ) async {
    if source == .bleDevice {
      // Use BLE device audio
      await startBleAudioCapture()
    } else {
      // Use microphone (+ optional system audio)
      await startMicrophoneAudioCapture(userInitiated: userInitiated)
    }
  }

  /// Start microphone capture and wire its chunks/level to the active sink (the mixer in cloud mode,
  /// the mic Parakeet instance in local mode).
  /// - Returns: true if the mic is capturing after the call (already capturing or started OK);
  ///   false on a hard start failure (or if the session was torn down during the async start).
  @discardableResult
  func startMicCaptureIfNeeded() async -> Bool {
    guard var mic = audioCaptureService else { return false }
    guard !mic.capturing else {
      captureAttempt?.noteCaptureEligible()
      return true
    }

    // Honor the user's persisted microphone choice (e.g. Ray-Ban Meta glasses)
    // at the moment the device opens — this also covers the meetings-only gate
    // and recovery rebuilds. Re-resolved every open because device IDs are not
    // stable across reconnects, through the shared single-flight resolver so a
    // wedged HAL strands at most one worker across all callers and retries.
    let preferredUID =
      UserDefaults.standard.string(forKey: AudioCaptureService.preferredInputUIDDefaultsKey) ?? ""
    if !preferredUID.isEmpty, !mic.hasOverrideDevice {
      let resolved = await AudioCaptureService.resolvePreferredMicrophone()
      // The session may have been torn down or the service swapped while the
      // resolution was in flight.
      guard let current = audioCaptureService, current === mic else { return false }
      if let resolved {
        let replacement = AudioCaptureService(overrideDeviceID: resolved.id)
        configureSharedCaptureWatchdog(replacement)
        audioCaptureService = replacement
        mic = replacement
        recordingInputDeviceName = resolved.name ?? recordingInputDeviceName
        log("Transcription: using preferred microphone \(recordingInputDeviceName ?? "?")")
      } else {
        // The user's explicit choice is unavailable — capture continues on the
        // system default. A silent substitution must be visible to release
        // health, so record the degradation on the shared fallback surface.
        log("Transcription: preferred microphone unavailable — using the system default input")
        DesktopDiagnosticsManager.shared.recordFallback(
          area: "transcription_input",
          from: "preferred_microphone",
          to: "system_default_input",
          reason: "device_unavailable",
          outcome: .degraded)
      }
    }

    // A parked PTT warm capture may still hold the very device this session is
    // about to open — release it and wait for its HAL teardown so the two
    // owners' IOProcs can never overlap on one device (Bluetooth A2DP↔HFP
    // profile flap, stream-format reconfiguration races). Deliberately the
    // LAST await before the device opens: a PTT turn finishing during the
    // preferred-mic resolution above can park a fresh capture, which an
    // earlier handshake would miss.
    if let parked = PushToTalkManager.shared.releaseParkedMicCapture() {
      await parked.waitForPhysicalStop()
      guard let current = audioCaptureService, current === mic else { return false }
    }
    // A warm PTT capture whose CoreAudio start has not resolved holds the same
    // device and cannot be stopped from here — waiting for its own completion is
    // the boundary. See `PushToTalkManager.releaseInFlightWarmCapture`.
    await PushToTalkManager.shared.drainInFlightWarmCapture()
    guard let current = audioCaptureService, current === mic else { return false }

    do {
      let useLocalSTT = sttSession.useLocalSTT
      let localService = localMicService
      let mixer = audioMixer
      let probeAudioGate = armedMicrophoneRecovery.outboundAudioGate
      // A dictation app holding the mic replaces the chunk with silence (`DictationMicSuppression`).
      let dictationGate = ensureDictationMicSuppressionMonitor().gate
      let firstAudioFrame = CaptureAttemptFirstAudioFrameLatch()
      let firstLiveMicFrame = CaptureAttemptFirstAudioFrameLatch()
      let captureGeneration = recordingGeneration
      let captureIdentity = ObjectIdentifier(mic)
      try await mic.startCapture(
        onAudioChunk: { [weak self] rawAudioData in
          firstAudioFrame.noteFirstAudioFrame { [weak self] in
            guard let self, self.recordingGeneration == captureGeneration,
              let current = self.audioCaptureService, ObjectIdentifier(current) == captureIdentity
            else { return }
            self.captureAttempt?.noteFirstAudioFrame()
          }
          let audioData = dictationGate.gated(rawAudioData)
          if AudioCaptureService.containsLivePCM(audioData) {
            firstLiveMicFrame.noteFirstAudioFrame { [weak self] in
              guard let self, self.recordingGeneration == captureGeneration,
                let current = self.audioCaptureService, ObjectIdentifier(current) == captureIdentity
              else { return }
              if self.silentMicRecoveryAttempts > 0 {
                self.recordSilentMicDiagnostic(
                  detection: nil, phase: "rebuild", result: "live_signal")
              }
              self.handleSharedMicrophoneSignalRecovered(from: current)
              self.armedMicrophoneRecovery.recovered()
            }
          }
          if useLocalSTT {
            probeAudioGate.forward(audioData) { chunk in
              localService?.appendAudio(chunk)
            }
          } else {
            probeAudioGate.forward(audioData) { chunk in
              mixer?.setMicAudio(chunk)
            }
          }
        },
        onAudioLevel: { level in
          // Use dedicated monitor to avoid triggering AppState re-renders
          Task { @MainActor in
            AudioLevelMonitor.shared.updateMicrophoneLevel(level)
          }
        }
      )
      // The HAL setup above is async and can be slow. If recording stopped — or the service was
      // swapped (silent-mic fallback) — while we were awaiting it, undo the just-started capture.
      guard isTranscribing, audioCaptureService === mic else {
        mic.stopCapture()
        return false
      }
      log("Transcription: Microphone capture started")
      // This path released the parked push-to-talk capture above so the two
      // IOProcs could not overlap, and until now nothing put one back: every
      // press after an ambient capture start paid a cold CoreAudio start inside
      // the hold. Re-arm now that this session's device is open — PTT routes
      // around a contended input, so the warm capture it opens is not the one
      // this session holds.
      PushToTalkManager.shared.schedulePTTCaptureWarmup(trigger: .ambientCaptureStarted)
      captureAttempt?.noteCaptureEligible()
      return true
    } catch {
      logError("Transcription: Failed to start microphone capture", error: error)
      return false
    }
  }

  // MARK: - Capture Gating (meeting-aware)

  /// Start the system-audio tap and wire its chunks/levels to the active sink (the mixer in cloud
  /// mode, the system Parakeet instance in local mode). No-op if already capturing. System audio is
  /// optional — a failure is logged and mic-only capture continues.
  @available(macOS 14.4, *)
  func startSystemAudioCaptureIfNeeded() async {
    guard let systemService = systemAudioCaptureService as? SystemAudioCaptureService else { return }
    guard !systemService.capturing else { return }
    wireSystemAudioTapStall(systemService)
    do {
      let useLocalSTT = sttSession.useLocalSTT
      let localSystem = localSystemService
      let mixer = audioMixer
      let probeAudioGate = armedMicrophoneRecovery.outboundAudioGate
      let firstAudioFrame = CaptureAttemptFirstAudioFrameLatch()
      try await systemService.startCapture(
        onAudioChunk: { [weak self] audioData in
          firstAudioFrame.noteFirstAudioFrame { [weak self] in
            self?.captureAttempt?.noteFirstAudioFrame()
          }
          if useLocalSTT {
            probeAudioGate.forward(audioData) { chunk in
              localSystem?.appendAudio(chunk)
            }
          } else {
            probeAudioGate.forward(audioData) { chunk in
              mixer?.setSystemAudio(chunk)
            }
          }
        },
        onAudioLevel: { level in
          Task { @MainActor in
            AudioLevelMonitor.shared.updateSystemLevel(level)
          }
        }
      )
      // The HAL setup above is async and can be slow. If recording stopped — or the service was
      // torn down / recreated — while we were awaiting it, immediately stop the just-started tap
      // so we don't leave an orphaned capture running.
      guard isTranscribing,
        (systemAudioCaptureService as? SystemAudioCaptureService) === systemService
      else {
        systemService.stopCapture()
        log("Transcription: System audio capture aborted (recording stopped during start)")
        return
      }
      recordSystemAudioCaptureOutcome(.granted)
      log("Transcription: System audio capture started (mode=\(audioRecordingMode.rawValue))")
    } catch {
      // Mirror the success path's staleness guards: if recording stopped or the
      // service was replaced while startCapture was suspended, the failure says
      // nothing about permission for the CURRENT session — don't record it.
      guard isTranscribing,
        (systemAudioCaptureService as? SystemAudioCaptureService) === systemService
      else {
        log("Transcription: System audio capture failed after session ended — outcome not recorded")
        return
      }
      recordSystemAudioCaptureOutcome(SystemAudioPermissionStatus.classify(captureError: error))
      logError(
        "Transcription: System audio capture failed (continuing with mic only)", error: error)
    }
  }

  /// Bring microphone + system-audio capture into line with the current System Audio mode and
  /// meeting state. Idempotent and safe to call repeatedly — invoked on capture start, when the
  /// System Audio mode setting changes, and when the meeting detector flips.
  ///
  /// In "Only during meetings" mode the *entire* recording is gated: with no active call neither the
  /// microphone nor system audio is captured (the mic indicator stays dark). When a call is
  /// detected, both start; when it ends, both pause. In Always/Never the microphone runs for the
  /// whole session and system audio follows the mode. Overlapping async start/stop is serialized
  /// via `captureGateInFlight` / `captureReconcilePending`.
  func reconcileCapture() async {
    guard isTranscribing else {
      meetingDetector?.stop()
      meetingDetector = nil
      meetingDetectorMode = nil
      stopDictationMicSuppressionMonitor()
      isAwaitingMeeting = false
      return
    }

    // Coalesce: if an async start/stop is in flight, request another pass when it finishes.
    if captureGateInFlight {
      captureReconcilePending = true
      return
    }

    let mode = audioRecordingMode
    guard mode != .off else {
      stopTranscription(finalizationReason: .recordingDisabled)
      return
    }

    // The detector supplies meeting boundaries in every active microphone mode. Only Meetings
    // uses the signal to gate capture; Always uses it to label/rotate conversations.
    ensureMeetingDetector(for: mode)

    let meetingStateReady = mode != .onlyMeetings || meetingDetector?.hasObservedState == true
    let meetingActive = meetingDetector?.isMeetingActive ?? false
    // Only Meetings captures mic + system only while a call is active. Always captures both
    // continuously, subject to OS capability and the hidden developer system-tap override.
    let shouldCapture = mode == .always || meetingActive
    isAwaitingMeeting = mode == .onlyMeetings && !meetingActive
    if isAwaitingMeeting {
      captureAttempt?.noteIdleMeetingWait()
      // Only Meetings intentionally has no microphone to prove until a call.
      // Return to its ordinary gated state instead of leaving an armed retry
      // stuck in "probing" with no first mic frame to complete it.
      if armedMicrophoneRecovery.isProbing {
        recordSilentMicDiagnostic(detection: nil, phase: "armed_retry", result: "idle_meeting")
        armedMicrophoneRecovery.cancel()
      }
    }

    guard meetingStateReady else {
      // Fail closed while the gate has not answered — see `pauseCaptureWhileMeetingGateUnknown`.
      pauseCaptureIfMeetingGateUnknown(mode: mode, meetingStateReady: meetingStateReady)
      log("Transcription: waiting for meeting detector before changing capture state")
      return
    }

    captureGateInFlight = true

    // A retained local session keeps its wall-clock timestamps across a closed meeting gate.
    if sttSession.useLocalSTT {
      let transitionAt = Date()
      localMicService?.setCapturePaused(!shouldCapture, at: transitionAt)
      localSystemService?.setCapturePaused(!shouldCapture, at: transitionAt)
    }

    // Microphone
    if let mic = audioCaptureService {
      if shouldCapture, !mic.capturing {
        let started = await startMicCaptureIfNeeded()
        if !started, isTranscribing, !continueOnLiveSystemAudioAfterMicrophoneLoss() {
          // Hard mic failure on a required start — stop the session rather than leave it silently
          // "recording" with no audio (the silent-mic watchdog handles zero-sample mics separately).
          log("Transcription: stopping — microphone could not start")
          captureAttempt?.noteErrorTerminal()
          captureGateInFlight = false
          stopTranscription(finalizationReason: .microphoneUnavailable)
          return
        }
      } else if !shouldCapture, mic.capturing {
        mic.stopCapture()
        AudioLevelMonitor.shared.updateMicrophoneLevel(0)
        log("Transcription: Microphone capture paused (no active call)")
      }
    }

    // System audio (macOS 14.4+). Captured whenever the chosen policy is actively recording.
    if #available(macOS 14.4, *) {
      let systemShouldCapture = shouldCapture && shouldCaptureSystemAudio
      if systemShouldCapture, systemAudioCaptureService == nil {
        systemAudioCaptureService = SystemAudioCaptureService()
        log("Transcription: System audio capture service created on demand (mode=\(mode.rawValue))")
      }
      if let systemService = systemAudioCaptureService as? SystemAudioCaptureService {
        if systemShouldCapture, !systemService.capturing {
          await startSystemAudioCaptureIfNeeded()
        } else if !systemShouldCapture, systemService.capturing {
          systemService.stopCapture()
          AudioLevelMonitor.shared.updateSystemLevel(0)
          log("Transcription: System audio capture paused")
        }
      }
    }

    finalizeEndedMeetingIfNeeded(mode: mode, meetingStateReady: meetingStateReady, shouldCapture: shouldCapture)

    captureGateInFlight = false
    if let recovery = pendingCoreAudioCaptureRecovery {
      pendingCoreAudioCaptureRecovery = nil
      await rebuildCoreAudioCaptureStack(reason: recovery.reason, scope: recovery.scope)
      return
    }
    if let pendingDeviceID = pendingPreferredMicReapplyDeviceID {
      let pendingDeviceName = pendingPreferredMicReapplyDeviceName
      pendingPreferredMicReapplyDeviceID = nil
      pendingPreferredMicReapplyDeviceName = nil
      await reapplyPreferredMicrophone(deviceID: pendingDeviceID, deviceName: pendingDeviceName)
      return
    }
    if captureReconcilePending {
      captureReconcilePending = false
      await reconcileCapture()
    }
  }

  /// Tell the user the actual problem when capture is blocked by permission, and take
  /// them to the exact pane that fixes it.
  @MainActor
  func surfaceMicrophonePermissionAlert() {
    log("Transcription: microphone permission not granted — surfacing permission alert")
    DesktopDiagnosticsManager.shared.recordFallback(
      area: "mic_permission",
      from: "capture_start",
      to: "permission_alert",
      reason: "not_authorized",
      outcome: .degraded,
      extra: ["status": String(describing: AudioCaptureService.authorizationStatus())])
    showAlert(
      title: "Omi Needs Microphone Access",
      message:
        "macOS is not letting Omi hear the microphone. Enable Omi under "
        + "System Settings → Privacy & Security → Microphone, then start recording again."
    ) {
      // Pause before the hand-off. NSWorkspace.open can return while Omi is
      // still the active app, and a queued alert must not attach a sheet that
      // System Settings then covers. didBecomeActive resumes the queue.
      self.alertPresenter.pauseQueueUntilAppActive()
      if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone") {
        NSWorkspace.shared.open(url)
      }
    }
  }

  /// Start BLE device audio capture
  func startBleAudioCapture() async {
    guard let connection = DeviceProvider.shared.activeConnection,
      let transcriptionService = transcriptionService
    else {
      logError("Transcription: No device connection or transcription service", error: nil)
      captureAttempt?.noteErrorTerminal()
      stopTranscription(finalizationReason: .deviceUnavailable)
      return
    }

    // Start BLE audio processing and pipe directly to transcription
    await BleAudioService.shared.startProcessing(
      from: connection,
      transcriptionService: transcriptionService,
      audioDataHandler: { _ in
        // Audio level is updated by BleAudioService
        Task { @MainActor in
          AudioLevelMonitor.shared.updateMicrophoneLevel(BleAudioService.shared.audioLevel)
        }
      }
    )

    // Start listening for button events
    startButtonEventListener()

    log("Transcription: BLE audio capture started (device: \(connection.device.displayName))")
  }

  /// Start listening for button events from BLE device
  func startButtonEventListener() {
    guard let buttonStream = DeviceProvider.shared.getButtonStream() else {
      log("Transcription: Device does not support button events")
      return
    }

    buttonStreamTask?.cancel()
    buttonStreamTask = Task { [weak self] in
      do {
        for try await buttonState in buttonStream {
          self?.handleButtonEvent(buttonState)
        }
      } catch {
        log("Transcription: Button stream ended: \(error.localizedDescription)")
      }
    }
  }

  /// Handle button events from BLE device
  func handleButtonEvent(_ buttonState: [UInt8]) {
    guard !buttonState.isEmpty else { return }

    let state = buttonState[0]
    log("Transcription: Device button event: \(state)")

    switch state {
    case 1:
      // Single tap - could be used for voice command mode (future feature)
      log("Transcription: Single tap - no action configured")

    case 2:
      // Double tap - finish conversation and continue recording
      log("Transcription: Double tap - finishing conversation")
      Task {
        _ = await finishConversation()
      }

    case 3:
      // Long press - stop transcription completely
      log("Transcription: Long press - stopping transcription")
      stopTranscription()

    default:
      log("Transcription: Unknown button state: \(state)")
    }
  }

  /// Stop button event listener
  func stopButtonEventListener() {
    buttonStreamTask?.cancel()
    buttonStreamTask = nil
  }

  /// Stop a recording whose account signed out or was replaced: what it hears next is not that
  /// account's, and what it heard so far is not the next one's. Returns whether the account left.
  @discardableResult
  func stopRecordingIfItsAccountLeft() -> Bool {
    guard let captureAccount, !RuntimeOwnerIdentity.isAuthorizationCurrent(captureAccount) else { return false }
    if isTranscribing {
      log("Transcription: stopping, the recording's account left")
      stopTranscription()
    }
    return true
  }

  /// Start the next part of a recording that was cut: at the 4-hour limit, or to change speech
  /// engine. It stays with the account the recording began in. Once that account has left, there is
  /// no next part, even while the account change is still under way and nobody is signed in.
  func startNextPart(
    of account: RuntimeOwnerAuthorizationSnapshot?, source: AudioSource? = nil,
    conversationRole: MeetingConversationBoundaryPolicy.Role, replayPCM: Data = Data()
  ) {
    if let account, !RuntimeOwnerIdentity.isAuthorizationCurrent(account) {
      log("Transcription: not continuing, the recording's account left bytes=\(replayPCM.count)")
      return
    }
    startTranscription(
      source: source, conversationRole: conversationRole, userInitiated: false, replayPCM: replayPCM,
      account: account)
  }

  /// Audio a stopped recording could not send, for the recording that replaces it; empty when the
  /// next one belongs to another account.
  static func carriedAudio(
    _ audio: Data, from previous: RuntimeOwnerAuthorizationSnapshot?, to next: RuntimeOwnerAuthorizationSnapshot?
  ) -> Data {
    guard previous != next, !audio.isEmpty else { return audio }
    log("Transcription: audio_dropped_on_account_change bytes=\(audio.count)")
    return Data()
  }

  /// Stop real-time transcription.
  /// The Python backend handles conversation lifecycle automatically when the WebSocket closes.
  /// When `/v4/listen` has announced the backend conversation id, finalize that exact conversation
  /// instead of relying on the user's current in-progress pointer.
  /// Sign-out sets `waitForModel`: words heard while the speech model loads have no later chance.
  @discardableResult
  func stopTranscription(
    finalizationReason: TranscriptionFinalizationReason = .userStop,
    waitForModel: Bool = false,
    handoffUnsentPCM: ((Data) -> Void)? = nil
  ) -> Task<Void, Never>? {
    // WS-1: PCM the cloud socket never sent goes to a restarting caller, or is logged.
    let settleUnsent: (Data) -> Void = { unsent in
      if let handoffUnsentPCM {
        handoffUnsentPCM(unsent)
      } else if !unsent.isEmpty {
        log("Transcription: audio_unsent_on_terminal_stop bytes=\(unsent.count)")
      }
    }
    if finalizationReason == .userStop || finalizationReason == .recordingDisabled
      || finalizationReason == .settingsChange
    {
      armedMicrophoneRecovery.cancel()
    }
    // Even a redundant stop must invalidate in-flight rotations and the
    // settings restart — both abort on a `recordingGeneration` change.
    recordingGeneration &+= 1
    // A second terminalization must not re-emit `Desktop Recording Stopped` —
    // the session that already owns the event cleared `isTranscribing`. The
    // user-facing error surface still clears: a "stop" on a session that
    // already ended in failure must dismiss its banner.
    guard isTranscribing else {
      transcriptionServiceError = nil
      return runningStop?.task
    }
    preferredMicrophoneReconnectMonitor.stop()
    let meetingCaptureEnd = audioRecordingMode == .onlyMeetings ? meetingDetector?.resumeOffAt : nil
    // Signing out stops the recording after its account is gone. The row then stays with that
    // account, and `TranscriptionRetryService` queues it when the person signs in again.
    let account = captureAccount
    // A short take can stop while its DB row is still being written; the stop
    // adopts that row rather than abandoning the segments buffered for it.
    // On-device path: await both Parakeet tail flushes before clearing state so the last words persist to the current conversation.
    if sttSession.useLocalSTT {
      // Leave ownership intact until teardown runs. Sleep may take over
      // before this task gets a turn on the main actor.
      let attempt = captureAttempt?.attemptId
      if let runningStop, let attempt, runningStop.attempt == attempt { return runningStop.task }
      let stop = Task { @MainActor in
        guard self.isTranscribing, self.captureAttempt?.attemptId == attempt else { return }
        let drain = self.drainCapture(
          reason: finalizationReason, stoppedAt: meetingCaptureEnd ?? Date(), waitForModel: waitForModel
        ) { sessionId in
          // Same stop contract as cloud: hold the Live card's slot with the
          // Saving card until the finalized conversation is loaded as a row.
          self.isFinalizingCapture = sessionId != nil
          self.clearTranscriptionState(
            finalizationReason: finalizationReason,
            runFinalizer: false,
            allowCloudForceProcess: false,
            finishSession: false,
            finishedAt: meetingCaptureEnd)
          self.silentMicFallbackInProgress = false
          // Teardown ends here; callers (settings restart, Siri) await only that.
          // Finalization and the list reload follow without holding them up.
          Task { @MainActor in
            if let sessionId {
              await OwnerBoundWork.$account.withValue(account) {
                guard
                  await Self.finishStoppedSession(
                    id: sessionId, reason: finalizationReason, finishedAt: meetingCaptureEnd)
                else { return }
                await ConversationFinalizationService.shared.finalizeSession(
                  id: sessionId,
                  reason: finalizationReason,
                  allowCloudForceProcess: false
                )
              }
            }
            await self.loadConversations()
          }
        }
        settleUnsent(self.stopAudioCapture())
        await drain.value
      }
      runningStop = (attempt, stop)
      return stop
    }
    // Capture session metadata BEFORE clearing state (clearTranscriptionState sets sessionId to nil).
    let sessionCreation = sessionCreationTask
    sessionCreationTask = nil
    let capturedSessionId = currentSessionId
    let capturedBackendId = currentBackendConversationId ?? pendingBackendConversationId
    let bufferedSegments = takeSegmentsBufferedBeforeSession()
    captureCurrentFinishedRecordingForLifecycle()
    settleUnsent(stopAudioCapture())
    clearTranscriptionState(
      finalizationReason: finalizationReason,
      runFinalizer: false,
      allowCloudForceProcess: false,
      finishSession: false
    )
    silentMicFallbackInProgress = false

    Task {
      await OwnerBoundWork.$account.withValue(account) {
        guard
          let sessionId = await adoptStoppedRecordingSession(
            sessionAtStop: capturedSessionId,
            bufferedSegments: bufferedSegments,
            creation: sessionCreation)
        else { return }
        await flushTranscriptPersistence()
        var persistedBackendId: String?
        if let backendId = capturedBackendId, !backendId.isEmpty {
          do {
            try await TranscriptionStorage.shared.bindBackendConversation(id: sessionId, backendId: backendId)
            persistedBackendId = try await TranscriptionStorage.shared.getSession(id: sessionId)?.backendId
          } catch {
            logError(
              "Transcription: Failed to persist backend conversation \(backendId) for stopped session \(sessionId)",
              error: error
            )
          }
        }
        guard
          await Self.finishStoppedSession(id: sessionId, reason: finalizationReason, finishedAt: meetingCaptureEnd)
        else { return }

        await ConversationFinalizationService.shared.finalizeSession(
          id: sessionId,
          reason: finalizationReason,
          allowCloudForceProcess: DesktopConversationMatchPolicy.canForceProcessBoundCloudSession(
            capturedBackendId: capturedBackendId,
            persistedBackendId: persistedBackendId
          )
        )
      }

      await loadConversations()
    }
    return nil
  }

  var matchingBackendConversationId: String? {
    guard let candidate = pendingBackendConversationId ?? currentBackendConversationId,
      DesktopConversationMatchPolicy.shouldBindConversationSession(
        incomingBackendId: candidate, expectedBackendId: currentClientConversationId,
        activeBackendId: currentBackendConversationId, ignoredRotatedBackendIds: ignoredRotatedBackendConversationIds)
    else { return nil }
    return candidate
  }

  private func finishCreatedSessionBinding(_ id: Int64, generation: UInt64) async throws {
    func stillCurrent() -> Bool {
      isTranscribing && recordingGeneration == generation && currentSessionId == id
    }
    guard stillCurrent() else { return }
    if let pending = pendingMeetingState {
      pendingMeetingState = nil
      await handleMeetingObservation(active: pending)
    }
    guard stillCurrent(), let backendId = matchingBackendConversationId else { return }
    try await OwnerBoundWork.$account.withValue(captureAccount) {
      try await TranscriptionStorage.shared.bindBackendConversation(id: id, backendId: backendId)
    }
    guard stillCurrent() else { return }
    currentBackendConversationId = backendId
    pendingBackendConversationId = nil
    ignoredRotatedBackendConversationIds = []
  }

  /// Move a stopped recording's row out of `recording` with a short bounded
  /// retry: one transient DB error here used to strand the row (and its
  /// conversation) until the next launch. Rows that still fail are swept by
  /// `TranscriptionRetryService`. Returns whether the row is ready to finalize.
  static func finishStoppedSession(
    id: Int64,
    reason: TranscriptionFinalizationReason,
    finishedAt: Date?,
    attempts: Int = 3,
    finish: ((Int64, TranscriptionFinalizationReason, Date?) async throws -> Void)? = nil,
    pause: ((Int) async -> Void)? = nil
  ) async -> Bool {
    for attempt in 1...max(attempts, 1) {
      do {
        if let finish {
          try await finish(id, reason, finishedAt)
        } else {
          try await TranscriptionStorage.shared.finishSession(id: id, reason: reason, finishedAt: finishedAt)
        }
        return true
      } catch TranscriptionStorageError.sessionNotFound {
        logError("Transcription: DB session \(id) vanished before it could be finished")
        return false
      } catch is CancellationError {
        log("Transcription: DB session \(id) left for its account's next sign-in")
        return false
      } catch {
        logError("Transcription: Failed to finish DB session \(id) (attempt \(attempt)/\(attempts))", error: error)
        guard attempt < attempts else { break }
        if let pause {
          await pause(attempt)
        } else {
          try? await Task.sleep(nanoseconds: UInt64(attempt) * 250_000_000)
        }
      }
    }
    return false
  }

  private func startLocalTranscription(_ language: STTLanguageCapability.Selection, replayPCM: Data = Data()) {
    var reportedGap = false
    let onGap: @MainActor (Range<Double>) -> Void = { _ in
      guard !reportedGap else { return }
      reportedGap = true
      OmiToastCenter.shared.notice(
        "Part of this recording couldn't be transcribed on this Mac.", systemImage: "exclamationmark.triangle")
    }
    func start(isUser: Bool) -> LocalTranscriptionService {
      let service = LocalTranscriptionService(language: language, isUser: isUser, onWindowGap: onGap)
      service.start(
        onSegments: { [weak self] in self?.handleBackendSegments($0) },
        onModelLoadFailed: { [weak self] in self?.handleLocalSTTModelLoadFailure() }
      )
      return service
    }
    let mic = start(isUser: true)
    localMicService = mic
    // PCM the previous session could not send (WS-1): mic lane only.
    if !replayPCM.isEmpty { mic.appendAudio(replayPCM) }
    localSystemService = start(isUser: false)
  }

  /// On-device Parakeet failed to load — fall back to cloud STT instead of silently recording a
  /// blank transcript. Cleanly stops the dead on-device session and restarts the SAME recording in
  /// cloud mode (no fragile mid-stream audio rerouting). Sticky for the app run so we don't retry a
  /// broken model on every recording.
  @MainActor
  func handleLocalSTTModelLoadFailure() {
    guard sttSession.canBeginLocalToCloudFallback(isTranscribing: isTranscribing) else { return }
    sttSession.beginLocalToCloudFallback()
    log("Transcription: Parakeet model load failed — falling back to cloud STT")
    AnalyticsManager.shared.recordingError(
      error: "parakeet_model_load_failed_fallback_cloud",
      reason: "local_stt_model_load_failed",
      source: currentConversationSource.rawValue,
      stage: "fallback"
    )
    let source = audioSource
    let account = captureAccount
    let conversationRole = currentConversationRole
    captureAttempt?.noteErrorTerminal()
    stopTranscription(finalizationReason: .sttFallback)
    // Restart in cloud mode once stop has settled (isTranscribing flips false inside the stop's
    // async teardown). Bounded wait avoids racing the `!isTranscribing` guard in startTranscription.
    Task { @MainActor [weak self] in
      guard let self else { return }
      for _ in 0..<20 {
        if !self.isTranscribing { break }
        try? await Task.sleep(nanoseconds: 100_000_000)
      }
      self.startNextPart(of: account, source: source, conversationRole: conversationRole)
      self.sttSession.completeFallback()
    }
  }

  /// Cloud STT websocket gave up (reconnects exhausted). On Apple Silicon, keep the recording
  /// alive by switching to on-device Parakeet (which works offline) instead of stopping. Skipped
  /// — and falls back to a normal stop — if we're only on cloud because Parakeet already failed,
  /// or we've already tried this once this session.
  @MainActor
  func handleCloudSTTReconnectFailure() {
    guard
      sttSession.canBeginCloudToLocalFallback(
        isTranscribing: isTranscribing,
        audioSource: audioSource,
        isAppleSilicon: Self.isAppleSilicon
      )
    else {
      // Could not fail open (no local STT): record the exhausted cloud→stopped rotation.
      DesktopDiagnosticsManager.shared.recordFallback(
        area: "cloud_stt",
        from: "cloud",
        to: "stopped",
        reason: "cloud_stt_reconnect_failed",
        outcome: .exhausted,
        extra: ["source": currentConversationSource.rawValue])
      captureAttempt?.noteErrorTerminal()
      let wasRecording = isTranscribing
      stopTranscription(finalizationReason: .sttFallback)
      if wasRecording, let ownerID = RuntimeOwnerIdentity.currentOwnerId() {
        NotificationService.shared.sendNotification(
          ownerID: ownerID,
          title: "Recording stopped",
          message: "Omi lost its connection for too long. Open Omi to start recording again.",
          deliverSystemBanner: true,
          respectFrequency: false)
      }
      return
    }
    sttSession.beginCloudToLocalFallback()
    log("Transcription: cloud STT unreachable (reconnects exhausted) — falling back to on-device Parakeet")
    // Fail-open cloud → on-device Parakeet switch: shared fallback telemetry (AGENTS.md).
    DesktopDiagnosticsManager.shared.recordFallback(
      area: "cloud_stt",
      from: "cloud",
      to: "local",
      reason: "cloud_stt_reconnect_failed",
      outcome: .recovered,
      extra: ["source": currentConversationSource.rawValue])
    AnalyticsManager.shared.recordingError(
      error: "cloud_stt_reconnect_failed_fallback_local",
      reason: "cloud_stt_reconnect_failed",
      source: currentConversationSource.rawValue,
      stage: "fallback"
    )
    let source = audioSource
    let account = captureAccount
    let conversationRole = currentConversationRole
    captureAttempt?.noteErrorTerminal()
    // The cloud replay buffer holds the audio of the outage; hand it to Parakeet.
    var replay = Data()
    stopTranscription(finalizationReason: .sttFallback, handoffUnsentPCM: { replay = $0 })
    Task { @MainActor [weak self] in
      guard let self else { return }
      for _ in 0..<20 {
        if !self.isTranscribing { break }
        try? await Task.sleep(nanoseconds: 100_000_000)
      }
      self.startNextPart(of: account, source: source, conversationRole: conversationRole, replayPCM: replay)
      self.sttSession.completeFallback()
    }
  }

  /// Finish the current conversation and keep recording for a new one.
  /// Disconnects the WebSocket (triggers backend conversation processing) then reconnects.
  func finishConversation(
    finalizationReason: TranscriptionFinalizationReason = .finishAndContinue,
    allowEmptyRotation: Bool = false,
    nextConversationRole: MeetingConversationBoundaryPolicy.Role? = nil,
    finishedAt: Date? = nil
  ) async -> FinishConversationResult {
    guard isTranscribing else { return .error("transcription is no longer active") }
    // One rotation at a time, across every caller. `meetingBoundaryInProgress`
    // serializes detector edges only; the deferred `.meetingEnded` finalizer, the
    // BLE double-tap, and the Rewind finish action all reach this method through
    // other flags. Two overlapping rotations collide on `recordingGeneration` —
    // the loser used to surface as `.error` and get the session hard-stopped by
    // `handleMeetingObservation` (SCA-526). The in-flight rotation already covers
    // the loser's finalize intent, so `.busy` is a safe no-op for callers.
    guard !conversationRotationInFlight else {
      log("Transcription: finish requested while a rotation is in flight — coalescing")
      return .busy
    }
    guard allowEmptyRotation || totalSegmentCount > 0 || !speakerSegments.isEmpty else {
      log("Transcription: No segments to finish")
      return .discarded
    }
    conversationRotationInFlight = true
    let rotationAttempt = captureAttempt?.attemptId
    defer {
      if captureAttempt?.attemptId == rotationAttempt { conversationRotationInFlight = false }
    }
    log("Transcription: Finishing conversation — reason=\(finalizationReason.rawValue)")
    recordingGeneration &+= 1
    let rotationGeneration = recordingGeneration
    let account = captureAccount

    // Capture state before rotation; memory_created may arrive on the new WebSocket.
    let finishedUsesLocalSTT = sttSession.useLocalSTT
    var sessionToFinalize = currentSessionId
    // WS-1: cloud PCM the old socket could not send, replayed first on the new one.
    var cloudReplay = Data()
    if sessionToFinalize != nil {
      // The bound row's creation task is spent; a stop during this rotation
      // must not adopt it and finish the retired conversation a second time.
      sessionCreationTask = nil
    }
    captureFinishedRecordingForLifecycleIfCloud(wasLocalSTT: finishedUsesLocalSTT)
    // Local mode: flush both Parakeet instances' final tails to the CURRENT session BEFORE we
    // rotate currentSessionId, so the last sub-window words attach to THIS conversation rather
    // than racing into the next one. `finish()` delivers its segments on the main actor and
    // returns only once they're persisted. Fresh instances are armed in the reconnect block below.
    if sttSession.useLocalSTT {
      let mic = localMicService
      let system = localSystemService
      await mic?.finish()
      guard isTranscribing, recordingGeneration == rotationGeneration else {
        return .error("transcription session changed during rotation")
      }
      await system?.finish()
      await flushTranscriptPersistence()
    } else {
      // Close the cloud stream before marking the old local session finished, so no late
      // WebSocket segments can be persisted after the finalization snapshot starts.
      transcriptionService?.markFinalizationReason(finalizationReason.rawValue)
      cloudReplay = transcriptionService?.stop() ?? Data()
      transcriptionService = nil
    }
    guard isTranscribing, recordingGeneration == rotationGeneration else {
      return .error("transcription session changed during rotation")
    }
    // The finished conversation's row may still be in creation. Adopt it so its
    // buffered opening persists there rather than leaking into the next one.
    if sessionToFinalize == nil {
      let creation = sessionCreationTask
      sessionCreationTask = nil
      let buffered = takeSegmentsBufferedBeforeSession()
      // Bound like a stop: the wait can outlast this recording, and the live one may be another's.
      let adopted = await OwnerBoundWork.$account.withValue(account) {
        await adoptStoppedRecordingSession(sessionAtStop: nil, bufferedSegments: buffered, creation: creation)
      }
      sessionToFinalize = adopted
      await flushTranscriptPersistence()
      guard isTranscribing, recordingGeneration == rotationGeneration else {
        // A stop landed while this rotation held the row; it cannot see it,
        // so finish what this rotation adopted instead of orphaning it.
        if let adopted {
          Task {
            await OwnerBoundWork.$account.withValue(account) {
              guard await Self.finishStoppedSession(id: adopted, reason: finalizationReason, finishedAt: finishedAt)
              else { return }
              await ConversationFinalizationService.shared.finalizeSession(
                id: adopted, reason: finalizationReason, allowCloudForceProcess: false)
            }
          }
        }
        return .error("transcription session changed during rotation")
      }
    }

    // Mark current DB session as finished before stopping
    // (backend will process it; memory_created event may arrive on the new session's WebSocket)
    if let sessionId = sessionToFinalize {
      do {
        try await OwnerBoundWork.$account.withValue(account) {
          try await TranscriptionStorage.shared.finishSession(
            id: sessionId, reason: finalizationReason, finishedAt: finishedAt)
        }
        log("Transcription: Finished DB session \(sessionId) before reconnect")
      } catch {
        logError("Transcription: Failed to finish DB session \(sessionId)", error: error)
      }
    }
    guard isTranscribing, recordingGeneration == rotationGeneration else {
      return .error("transcription session changed during rotation")
    }
    // The next conversation stays with the recording's account. If that account left, stop here:
    // during an account change nobody is signed in, and going on would leave the recording, and
    // the cloud connection, with no account at all. One begun signed out takes whoever is here now.
    let nextAccount = account ?? OwnerBoundWork.accountToBind()
    guard nextAccount.map(RuntimeOwnerIdentity.isAuthorizationCurrent) ?? finishedUsesLocalSTT else {
      log("Transcription: stopping at the rotation, the recording's account left bytes=\(cloudReplay.count)")
      stopTranscription()
      return .error("the recording's account left")
    }

    // Clear currentSessionId BEFORE reconnecting — any segments arriving on the new WebSocket
    // must not be persisted against the finished session. They'll be buffered in memory until
    // the new session ID is set in the Task below.
    currentSessionId = nil

    // Clear segments for the next conversation but keep recording active
    speakerSegments = []
    totalSegmentCount = 0
    totalWordCount = 0
    (liveSpeakerPersonMap, liveManualSpeakerPersonMap) = ([:], [:])
    LiveTranscriptMonitor.shared.clear()
    LiveNotesMonitor.shared.endSession()
    LiveNotesMonitor.shared.clear()

    // Reset the recording start time and backend binding for the next conversation.
    // If the new WebSocket fast-reconnects before the backend finalizes the prior
    // conversation, it can briefly re-emit the old conversation id; do not bind the
    // fresh local SQLite session to that rotated id.
    recordingStartTime = Date()
    if let currentBackendConversationId {
      if ignoredRotatedBackendConversationIds.count >= Self.maxIgnoredRotatedBackendConversationIds,
        let evicted = ignoredRotatedBackendConversationIds.first
      {
        ignoredRotatedBackendConversationIds.remove(evicted)
      }
      ignoredRotatedBackendConversationIds.insert(currentBackendConversationId)
    }
    currentBackendConversationId = nil
    currentClientConversationId = nil
    pendingBackendConversationId = nil
    RecordingTimer.shared.restart()

    if let sessionId = sessionToFinalize {
      Task {
        await OwnerBoundWork.$account.withValue(account) {
          await ConversationFinalizationService.shared.finalizeSession(
            id: sessionId,
            reason: finalizationReason,
            allowCloudForceProcess: !finishedUsesLocalSTT
          )
        }
      }
    }

    // Restart the 4-hour max recording timer
    maxRecordingTimer?.invalidate()
    maxRecordingTimer = Timer.scheduledTimer(withTimeInterval: maxRecordingDuration, repeats: false) { [weak self] _ in
      Task { @MainActor in
        guard let self = self, self.isTranscribing else { return }
        log("Transcription: 4-hour limit reached — stopping and restarting")
        let sessionId = self.currentSessionId
        let account = self.captureAccount
        let conversationRole = self.currentConversationRole
        let wasLocalSTT = self.sttSession.useLocalSTT
        let mic = self.localMicService
        let sys = self.localSystemService
        if wasLocalSTT {
          self.localMicService = nil
          self.localSystemService = nil
        }
        self.transcriptionService?.markFinalizationReason(
          TranscriptionFinalizationReason.maxDurationRotation.rawValue)
        let replay = self.stopAudioCapture()
        if wasLocalSTT {
          await mic?.finish()
          await sys?.finish()
          await self.flushTranscriptPersistence()
        }
        self.captureFinishedRecordingForLifecycleIfCloud(wasLocalSTT: wasLocalSTT)
        if let sessionId {
          try? await OwnerBoundWork.$account.withValue(account) {
            try await TranscriptionStorage.shared.finishSession(id: sessionId, reason: .maxDurationRotation)
          }
        }
        self.clearTranscriptionState(
          finalizationReason: .maxDurationRotation,
          runFinalizer: false,
          allowCloudForceProcess: false,
          finishSession: false
        )
        if let sessionId {
          Task {
            await OwnerBoundWork.$account.withValue(account) {
              await ConversationFinalizationService.shared.finalizeSession(
                id: sessionId,
                reason: .maxDurationRotation,
                allowCloudForceProcess: false
              )
            }
          }
        }
        self.startNextPart(of: account, conversationRole: conversationRole, replayPCM: replay)
      }
    }

    // Reconnect transcription service for the next conversation. A stop can
    // arrive while an awaited local tail flush/rebuild is suspended; it bumps
    // recordingGeneration and tears down the capture stack. Re-check before
    // reconnecting so a stale boundary cannot resurrect a stopped session.
    guard isTranscribing, recordingGeneration == rotationGeneration else {
      return .error("transcription session changed before reconnect")
    }
    let nextClientConversationId = sttSession.useLocalSTT ? nil : UUID().uuidString.lowercased()
    currentClientConversationId = nextClientConversationId

    // Start the next conversation's DB session before any reconnect await. The
    // local re-arm suspends in `rebuildCoreAudioCaptureStack` with
    // `currentSessionId` already nil; a stop landing there must find this task
    // to adopt, or the segments buffered meanwhile have no row to persist to.
    let lang = AssistantSettings.shared.effectiveTranscriptionLanguage
    let sessionConversationRole = nextConversationRole ?? currentConversationRole
    let sessionGeneration = recordingGeneration
    let sessionUsesLocalSTT = sttSession.useLocalSTT
    let sessionCaptureAttemptId = captureAttempt?.attemptId
    captureAccount = nextAccount
    sessionCreationTask = Task { () -> Int64? in
      var createdSessionId: Int64?
      do {
        let sessionId = try await OwnerBoundWork.$account.withValue(nextAccount) {
          try await TranscriptionStorage.shared.startSession(
            source: currentConversationSource.rawValue,
            language: lang,
            timezone: TimeZone.current.identifier,
            inputDeviceName: recordingInputDeviceName,
            clientConversationId: nextClientConversationId,
            conversationRole: sessionConversationRole,
            finalizationStrategy: sessionUsesLocalSTT ? .localSegments : .cloudReconcile,
            captureAttemptId: sessionCaptureAttemptId
          )
        }
        createdSessionId = sessionId
        guard self.isTranscribing,
          self.bindCreatedSession(sessionId, recordingGeneration: sessionGeneration)
        else { return sessionId }
        try await self.finishCreatedSessionBinding(sessionId, generation: sessionGeneration)
        log("Transcription: Created new DB session \(sessionId) for next conversation")
      } catch {
        logError("Transcription: Failed to create DB session for next conversation", error: error)
      }
      return createdSessionId
    }

    do {
      let languageSelection = AssistantSettings.shared.transcriptionLanguageSelection
      if sttSession.useLocalSTT {
        // On-device mode: re-arm fresh local Parakeet instances (mic + system) for the next
        // conversation — do NOT reconnect the cloud WebSocket. Stopping the old ones flushes
        // their final tails; the source-routed capture callbacks feed the new instances.
        if let rearm = localRotationRearmOverrideForTesting {
          await rearm()
        } else {
          startLocalTranscription(languageSelection)
          // CoreAudio callbacks capture their local transcription sinks when the
          // tap starts. Rebuild them so audio reaches these fresh services rather
          // than the retired instances whose tails were just flushed.
          await rebuildCoreAudioCaptureStack(reason: "local_conversation_rotation")
        }
        guard isTranscribing, recordingGeneration == rotationGeneration else {
          return .error("transcription session changed during reconnect")
        }
        log("Transcription: Re-armed on-device Parakeet (mic + system) for next conversation")
      } else {
        transcriptionService = try TranscriptionService(
          language: languageSelection.effective,
          clientConversationId: nextClientConversationId,
          conversationRole: nextConversationRole ?? currentConversationRole,
          account: nextAccount
        )
        transcriptionService?.enqueueReplayPrefix(Self.carriedAudio(cloudReplay, from: account, to: nextAccount))
        transcriptionService?.start(
          onSegments: { [weak self] segments in
            Task { @MainActor in
              self?.handleBackendSegments(segments)
            }
          },
          onEvent: { [weak self] event in
            Task { @MainActor in
              self?.handleListenEvent(event)
            }
          },
          onError: { [weak self] error in
            Task { @MainActor in
              if self?.stopRecordingIfItsAccountLeft() == true { return }
              logError("Transcription error (reconnect)", error: error)
              // Mirror startTranscription: on cloud reconnect exhaustion, fail
              // over to on-device Parakeet (Apple Silicon) instead of hard-
              // stopping capture mid-meeting. Plain stopTranscription() here
              // dropped the cloud->local resilience for every conversation after
              // the first.
              self?.handleCloudSTTReconnectFailure()
            }
          },
          onConnected: {
            log("Transcription: Reconnected to Python backend for next conversation")
          },
          onDisconnected: {
            log("Transcription: Disconnected from Python backend")
          }
        )
      }
    } catch {
      logError("Transcription: Failed to reconnect for next conversation", error: error)
      return .error(error.localizedDescription)
    }

    // Refresh the conversations list to show the new conversation
    await loadConversations()

    log("Transcription: Ready for next conversation")
    return .saved
  }

  /// Stop audio capture services (but keep transcript data for saving). Returns the
  /// cloud PCM the socket could not send (WS-1); empty on the local path.
  @discardableResult
  func stopAudioCapture() -> Data {
    // Cancel timers
    maxRecordingTimer?.invalidate()
    maxRecordingTimer = nil
    RecordingTimer.shared.stop()

    // Reset audio levels
    AudioLevelMonitor.shared.reset()

    // Stop BLE audio if active
    if audioSource == .bleDevice {
      BleAudioService.shared.stopProcessing()
      stopButtonEventListener()
    }

    // Stop the meeting detector (only active in "Only during meetings" mode)
    meetingDetector?.stop()
    meetingDetector = nil
    meetingDetectorMode = nil
    stopDictationMicSuppressionMonitor()
    captureGateInFlight = false
    captureReconcilePending = false
    pendingCoreAudioCaptureRecovery = nil
    pendingPreferredMicReapplyDeviceID = nil
    pendingPreferredMicReapplyDeviceName = nil
    resetCaptureRecoveryBudgets()
    isMicrophoneSignalMissing = false
    silentMicHealedDeviceID = nil
    isAwaitingMeeting = false
    meetingBoundaryInProgress = false
    pendingMeetingState = nil
    pendingMeetingEndedAt = nil
    conversationRotationInFlight = false

    // Stop system audio capture first (if available)
    if #available(macOS 14.4, *) {
      if let systemService = systemAudioCaptureService as? SystemAudioCaptureService {
        systemService.stopCapture()
      }
    }
    systemAudioCaptureService = nil

    // Stop microphone capture
    audioCaptureService?.stopCapture()
    audioCaptureService = nil

    // Stop audio mixer
    audioMixer?.stop()
    audioMixer = nil

    // Clear VAD gate
    vadGateService = nil

    // Stop transcription service
    let unsent = transcriptionService?.stop() ?? Data()
    transcriptionService = nil

    // Stop on-device Parakeet services (if active) — both flush their final tails.
    localMicService?.stop()
    localMicService = nil
    localSystemService?.stop()
    localSystemService = nil
    sttSession.endRecording()

    isTranscribing = false
    return unsent
  }

  /// Clear transcription state after saving
  func clearTranscriptionState(
    finalizationReason: TranscriptionFinalizationReason = .userStop,
    runFinalizer: Bool = true,
    allowCloudForceProcess: Bool = false,
    finishSession: Bool = true,
    finishedAt: Date? = nil
  ) {
    log(
      "Transcription: Final segments count: \(totalSegmentCount) (in-memory: \(speakerSegments.count)), words: \(totalWordCount)"
    )

    // End live notes session
    LiveNotesMonitor.shared.endSession()

    // A terminal STT error belongs to the session that just ended. Leaving it
    // set after an explicit stop/reset makes the idle home header look
    // permanently blocked even though no audio is being handed to STT.
    transcriptionServiceError = nil

    // Mark DB session as finished (pending upload / crash recovery)
    if finishSession, let sessionId = currentSessionId {
      Task {
        do {
          try await TranscriptionStorage.shared.finishSession(
            id: sessionId, reason: finalizationReason, finishedAt: finishedAt)
          log("Transcription: Finished DB session \(sessionId)")
          if runFinalizer {
            await ConversationFinalizationService.shared.finalizeSession(
              id: sessionId,
              reason: finalizationReason,
              allowCloudForceProcess: allowCloudForceProcess
            )
          }
        } catch {
          logError("Transcription: Failed to finish DB session \(sessionId)", error: error)
        }
      }
    }

    // Clear segments after finalization
    runningStop = nil
    speakerSegments = []
    (liveSpeakerPersonMap, liveManualSpeakerPersonMap) = ([:], [:])
    LiveTranscriptMonitor.shared.clear()
    LiveNotesMonitor.shared.clear()
    recordingStartTime = nil
    currentSessionId = nil
    currentClientConversationId = nil
    meetingBoundaryInProgress = false
    pendingMeetingState = nil
    pendingMeetingEndedAt = nil
    // Terminal outcome of the armed capture attempt (one per arming; the
    // guard keeps double clears and the hermetic automation session silent).
    let attemptIdForEvents = captureAttempt?.attemptId
    if var attempt = captureAttempt {
      captureAttempt = nil
      AnalyticsManager.shared.captureAttemptOutcome(&attempt, finalizationReason: finalizationReason)
    }

    // Track transcription stopped — `finalization_reason` self-attributes the
    // stop so a stop/re-arm loop can be told apart from an explicit user stop.
    AnalyticsManager.shared.transcriptionStopped(
      wordCount: totalWordCount, attemptId: attemptIdForEvents,
      reason: finalizationReason.rawValue)
    totalSegmentCount = 0
    totalWordCount = 0
    currentTranscript = ""

    log("Transcription: Stopped")
  }

  /// Aggressively trim transcript state to free memory (called by ResourceMonitor during critical memory pressure).
  /// Segments are already persisted in SQLite, so trimming in-memory state is safe.
  func trimTranscriptStateForMemoryPressure() {
    let beforeCount = speakerSegments.count
    if speakerSegments.count > 50 {
      speakerSegments = Array(speakerSegments.suffix(50))
    }
    currentTranscript = ""
    LiveTranscriptMonitor.shared.updateSegments(speakerSegments)
    log(
      "ResourceMonitor: Trimmed transcript state \(beforeCount) -> \(speakerSegments.count) segments"
    )
  }

  // MARK: - Automation capture test seam (non-prod hermetic E2E)

  /// Start a headless capture session without mic/audio — T2 hermetic only.
  func automationStartCaptureTestSession() async -> [String: String] {
    guard AppBuild.isNonProduction else {
      return ["error": "capture test session disabled on production bundles"]
    }
    if isTranscribing {
      if automationCaptureTestSessionActive {
        return [
          "already_recording": "true",
          "session_id": currentSessionId.map { "\($0)" } ?? "",
          "segment_count": "\(totalSegmentCount)",
        ]
      }
      return ["error": "real capture session already active"]
    }
    do {
      let sessionId = try await TranscriptionStorage.shared.startSession(
        source: currentConversationSource.rawValue,
        language: AssistantSettings.shared.effectiveTranscriptionLanguage,
        timezone: TimeZone.current.identifier,
        inputDeviceName: "harness-capture",
        clientConversationId: UUID().uuidString.lowercased(),
        finalizationStrategy: .localSegments
      )
      currentSessionId = sessionId
      recordingStartTime = Date()
      isTranscribing = true
      captureAccount = OwnerBoundWork.accountToBind()
      sttSession.activeMode = .local
      speakerSegments = []
      totalSegmentCount = 0
      totalWordCount = 0
      currentTranscript = ""
      LiveNotesMonitor.shared.startSession(sessionId: sessionId)
      automationCaptureTestSessionActive = true
      return [
        "started": "true",
        "session_id": "\(sessionId)",
        "is_transcribing": "true",
      ]
    } catch {
      return ["error": "failed to start capture session: \(error.localizedDescription)"]
    }
  }

  func automationInjectCaptureTestTranscript(text: String) async -> [String: String] {
    guard AppBuild.isNonProduction else {
      return ["error": "capture test transcript disabled on production bundles"]
    }
    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return ["error": "missing transcript text"] }
    guard automationCaptureTestSessionActive else {
      if isTranscribing {
        return ["error": "cannot inject into non-automation capture session"]
      }
      return ["error": "no active capture session"]
    }
    guard isTranscribing else { return ["error": "no active capture session"] }
    let start = recordingStartTime.map { Date().timeIntervalSince($0) } ?? 0
    let segment = TranscriptionService.BackendSegment(
      id: UUID().uuidString.lowercased(),
      text: trimmed,
      speaker: "SPEAKER_00",
      speaker_id: 0,
      is_user: true,
      person_id: nil,
      start: max(0, start),
      end: max(0.1, start + 0.5),
      translations: nil
    )
    handleBackendSegments([segment])
    await flushTranscriptPersistence()
    return [
      "injected": trimmed,
      "session_id": currentSessionId.map { "\($0)" } ?? "",
      "segment_count": "\(totalSegmentCount)",
      "conversation_count": "\(totalConversationsCount ?? conversations.count)",
    ]
  }

  /// Hermetic multi-speaker inject: accepts a JSON array of segment objects
  /// `[{"text":"...","speaker":"SPEAKER_00","speaker_id":0,"is_user":true}, ...]`.
  func automationInjectCaptureTestTranscriptMulti(segmentsJSON: String) async -> [String: String] {
    guard AppBuild.isNonProduction else {
      return ["error": "capture test transcript disabled on production bundles"]
    }
    let trimmed = segmentsJSON.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return ["error": "missing segments JSON"] }
    guard automationCaptureTestSessionActive else {
      if isTranscribing {
        return ["error": "cannot inject into non-automation capture session"]
      }
      return ["error": "no active capture session"]
    }
    guard isTranscribing else { return ["error": "no active capture session"] }
    guard let data = trimmed.data(using: .utf8),
      let rawSegments = try? JSONSerialization.jsonObject(with: data) as? [[String: Any]],
      !rawSegments.isEmpty
    else {
      return ["error": "segments must be a non-empty JSON array"]
    }

    let start = recordingStartTime.map { Date().timeIntervalSince($0) } ?? 0
    var backendSegments: [TranscriptionService.BackendSegment] = []
    var offset = max(0, start)
    var speakerLabels: [String] = []
    for (index, raw) in rawSegments.enumerated() {
      guard let text = raw["text"] as? String,
        !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
      else {
        return ["error": "segment \(index) missing text"]
      }
      let speaker = (raw["speaker"] as? String) ?? "SPEAKER_00"
      var speakerId = raw["speaker_id"] as? Int ?? 0
      // Derive speaker_id from the label (e.g. SPEAKER_02 → 2) when omitted,
      // preventing silent collapse to SPEAKER_00 for multi-speaker fixtures.
      if raw["speaker_id"] == nil, let labelNum = speaker.split(separator: "_").last,
        let parsed = Int(labelNum)
      {
        speakerId = parsed
      }
      let isUser = raw["is_user"] as? Bool ?? (speakerId == 0)
      let segmentStart = raw["start"] as? Double ?? offset
      let segmentEnd = raw["end"] as? Double ?? (segmentStart + 0.5)
      backendSegments.append(
        TranscriptionService.BackendSegment(
          id: UUID().uuidString.lowercased(),
          text: text,
          speaker: speaker,
          speaker_id: speakerId,
          is_user: isUser,
          person_id: nil,
          start: segmentStart,
          end: max(segmentEnd, segmentStart + 0.1),
          translations: nil
        )
      )
      speakerLabels.append(speaker)
      offset = max(segmentEnd, segmentStart + 0.5) + 0.1
    }

    handleBackendSegments(backendSegments)
    await flushTranscriptPersistence()
    let uniqueSpeakers = Set(speakerLabels).sorted().joined(separator: ",")
    return [
      "injected_count": "\(backendSegments.count)",
      "session_id": currentSessionId.map { "\($0)" } ?? "",
      "segment_count": "\(totalSegmentCount)",
      "unique_speakers": uniqueSpeakers,
      "conversation_count": "\(totalConversationsCount ?? conversations.count)",
    ]
  }

  /// Hermetic capture teardown: mirrors the session-finalization portion of
  /// `stopTranscription()` (finish session, finalize conversation, clear live
  /// transcript state, reload conversations) without stopping the audio engine
  /// or cloud STT WebSocket. Keep this in sync when `stopTranscription()` changes.
  func automationStopCaptureTestSession() async -> [String: String] {
    guard AppBuild.isNonProduction else {
      return ["error": "capture test session disabled on production bundles"]
    }
    guard automationCaptureTestSessionActive else {
      if isTranscribing {
        return ["error": "cannot stop non-automation capture session"]
      }
      return [
        "already_stopped": "true",
        "conversation_count": "\(totalConversationsCount ?? conversations.count)",
      ]
    }
    guard isTranscribing else {
      automationCaptureTestSessionActive = false
      return [
        "already_stopped": "true",
        "conversation_count": "\(totalConversationsCount ?? conversations.count)",
      ]
    }
    let beforeCount = totalConversationsCount ?? conversations.count
    let sessionId = currentSessionId
    let segmentCount = totalSegmentCount

    isTranscribing = false
    LiveNotesMonitor.shared.endSession()

    var finalizeError: String?
    await flushTranscriptPersistence()
    if let sessionId {
      do {
        try await TranscriptionStorage.shared.finishSession(id: sessionId, reason: .userStop)
        await ConversationFinalizationService.shared.finalizeSession(
          id: sessionId,
          reason: .userStop,
          allowCloudForceProcess: false
        )
      } catch {
        finalizeError = "failed to finalize capture session: \(error.localizedDescription)"
      }
    }

    // Reset cleanup state regardless of finalize outcome so a failed finalize
    // can't leave `automationCaptureTestSessionActive` stuck true (which made a
    // retried stop silently report "already_stopped" without ever finalizing).
    speakerSegments = []
    (liveSpeakerPersonMap, liveManualSpeakerPersonMap) = ([:], [:])
    LiveTranscriptMonitor.shared.clear()
    LiveNotesMonitor.shared.clear()
    recordingStartTime = nil
    currentSessionId = nil
    sttSession.endRecording()
    totalSegmentCount = 0
    totalWordCount = 0
    currentTranscript = ""
    automationCaptureTestSessionActive = false

    if let finalizeError {
      return ["error": finalizeError]
    }

    await loadConversations()
    let afterCount = totalConversationsCount ?? conversations.count
    let latestConversationId = conversations.first?.id ?? ""
    return [
      "stopped": "true",
      "conversation_count_before": "\(beforeCount)",
      "conversation_count_after": "\(afterCount)",
      "conversation_count_increased": afterCount > beforeCount ? "true" : "false",
      "segment_count": "\(segmentCount)",
      "latest_conversation_id": latestConversationId,
    ]
  }
  // MARK: - Conversations
}
