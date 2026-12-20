import Foundation

/// Bounds how often a session restarts a capture driver that died (microphone give-up) or
/// stalled (system-audio tap with no PCM): at most `maximumRestarts` inside any rolling
/// `window` (SCA-8953). A rolling window rather than a session total, so a long session that
/// sleeps and wakes many times is not starved by recoveries from hours ago; and not reset by
/// a first frame, because a flapping driver that delivers one buffer and dies again would
/// then rebuild without bound.
struct CaptureRestartBudget {
  static let maximumRestarts = 3
  /// A microphone give-up already spends a 300 s reconfiguration window per death, so the
  /// window must be long enough that four deaths in a row still exhaust it.
  static let window: TimeInterval = 30 * 60

  private(set) var restarts: [Date] = []

  /// Records a restart and returns true when one is still allowed at `now`.
  mutating func admit(now: Date = Date()) -> Bool {
    restarts.removeAll { now.timeIntervalSince($0) >= Self.window }
    guard restarts.count < Self.maximumRestarts else { return false }
    restarts.append(now)
    return true
  }

  var count: Int { restarts.count }
}

/// Hermetic seam for the system-audio rebuild: production re-runs the capture gate, which
/// creates and starts a fresh tap when the gate still wants system audio.
@MainActor
struct SystemAudioTapRecoveryEffects {
  var reconcile: (AppState) async -> Void

  static var live: Self { Self(reconcile: { await $0.reconcileCapture() }) }
}

@MainActor
extension AppState {
  /// Session start and stop: every recovery budget belongs to one session.
  func resetCaptureRecoveryBudgets() {
    silentMicRecoveryAttempts = 0
    microphoneCaptureDeathBudget = CaptureRestartBudget()
    systemAudioTapStallBudget = CaptureRestartBudget()
  }

  /// A microphone that cannot be (re)opened mid-session must not take a proven-live,
  /// independently owned system tap down with it — the other party's speech is still being
  /// recorded. Mirrors `SharedCaptureSilentMicRecoveryPolicy.action(systemAudioLive:)`.
  /// - Returns: true when the session keeps recording system audio only.
  func continueOnLiveSystemAudioAfterMicrophoneLoss() -> Bool {
    guard isSystemAudioCaptureLive else { return false }
    isMicrophoneSignalMissing = true
    log("Transcription: microphone unavailable — continuing live system audio")
    DesktopDiagnosticsManager.shared.recordFallback(
      area: "silent_mic", from: "lost_device", to: "system_audio_only", reason: "policy",
      outcome: .degraded, extra: ["user_visible": true])
    return true
  }

  /// Before SCA-8953 a microphone that reconfiguration gave up on simply stopped: the
  /// service cleared its own `capturing` flag and nobody heard about it, so the session
  /// kept claiming to record with no audio for the rest of the meeting.
  func wireMicrophoneCaptureDeath(_ service: AudioCaptureService) {
    service.onCaptureDied = { [weak self, weak service] in
      Task { @MainActor in
        guard let self, let service else { return }
        await self.handleMicrophoneCaptureDied(from: service)
      }
    }
  }

  /// Restart microphone capture after its driver conceded the device, within the budget.
  /// Past the budget the session stops instead of recording nothing — unless system audio
  /// is still live, in which case it keeps recording that.
  /// - Returns: true when a replacement microphone was armed and the session is still live.
  @discardableResult
  func handleMicrophoneCaptureDied(
    from service: AudioCaptureService,
    effects: CoreAudioCaptureRecoveryEffects = .live,
    now: Date = Date()
  ) async -> Bool {
    // A replaced driver's late death, or one the owner already stopped, is not this
    // session's microphone dying.
    guard isTranscribing, audioCaptureService === service, !service.capturing else { return false }

    guard microphoneCaptureDeathBudget.admit(now: now) else {
      log("Transcription: microphone capture died again after \(CaptureRestartBudget.maximumRestarts) restarts")
      recordSilentMicDiagnostic(detection: nil, phase: "capture_died", result: "exhausted")
      if continueOnLiveSystemAudioAfterMicrophoneLoss() { return false }
      DesktopDiagnosticsManager.shared.recordFallback(
        area: "silent_mic", from: "lost_device", to: "none", reason: "policy",
        outcome: .exhausted,
        extra: ["restart_attempts": CaptureRestartBudget.maximumRestarts, "user_visible": true])
      captureAttempt?.noteErrorTerminal()
      stopTranscription(finalizationReason: .microphoneUnavailable)
      return false
    }

    let attempt = microphoneCaptureDeathBudget.count
    log(
      "Transcription: microphone capture died — restarting (attempt \(attempt)/\(CaptureRestartBudget.maximumRestarts))"
    )
    DesktopDiagnosticsManager.shared.recordFallback(
      area: "silent_mic", from: "lost_device", to: "rebuilt_microphone", reason: "local_heal",
      outcome: .degraded, extra: ["restart_attempts": attempt, "user_visible": false])
    // The rebuild re-arms through the capture gate. A replacement that cannot open ends the
    // session there, or keeps it on system audio when the tap is live.
    return await rebuildCoreAudioCaptureStack(
      reason: "capture_died", scope: .microphone, effects: effects)
  }

  /// A process tap delivers silence as PCM, so a tap with no frames is dead even though
  /// `capturing` is still true — and `startSystemAudioCaptureIfNeeded` returns early on
  /// `capturing`, so nothing rebuilt it after a route change or sleep (SCA-8953).
  @available(macOS 14.4, *)
  func wireSystemAudioTapStall(_ service: SystemAudioCaptureService) {
    service.onStreamStalled = { [weak self, weak service] in
      Task { @MainActor in
        guard let self, let service else { return }
        await self.handleSystemAudioTapStalled(from: service)
      }
    }
  }

  /// Rebuild a stalled system-audio tap within the budget. The microphone and the mixer are
  /// independent owners and are left alone.
  /// - Returns: true when the stale tap was torn down for a rebuild.
  @available(macOS 14.4, *)
  @discardableResult
  func handleSystemAudioTapStalled(
    from service: SystemAudioCaptureService,
    effects: SystemAudioTapRecoveryEffects = .live,
    now: Date = Date()
  ) async -> Bool {
    // Frames resumed between the stall report and now: the tap is live, keep it.
    guard isTranscribing, (systemAudioCaptureService as? SystemAudioCaptureService) === service,
      service.capturing, !service.hasRecentAudioFrames
    else { return false }

    guard systemAudioTapStallBudget.admit(now: now) else {
      // Leave the stale tap in place: the microphone keeps recording, and a tap that comes
      // back on its own still feeds the mixer.
      log(
        "Transcription: system audio tap stalled after \(CaptureRestartBudget.maximumRestarts) rebuilds — microphone only"
      )
      DesktopDiagnosticsManager.shared.recordFallback(
        area: "silent_mic", from: "stalled_system_tap", to: "microphone_only", reason: "policy",
        outcome: .degraded,
        extra: ["restart_attempts": CaptureRestartBudget.maximumRestarts, "user_visible": false])
      return false
    }

    let attempt = systemAudioTapStallBudget.count
    log(
      "Transcription: system audio tap stalled — rebuilding (attempt \(attempt)/\(CaptureRestartBudget.maximumRestarts))"
    )
    DesktopDiagnosticsManager.shared.recordFallback(
      area: "silent_mic", from: "stalled_system_tap", to: "rebuilt_system_tap",
      reason: "local_heal", outcome: .degraded,
      extra: ["restart_attempts": attempt, "user_visible": false])
    service.stopCapture()
    systemAudioCaptureService = nil
    AudioLevelMonitor.shared.updateSystemLevel(0)
    await effects.reconcile(self)
    return true
  }
}
