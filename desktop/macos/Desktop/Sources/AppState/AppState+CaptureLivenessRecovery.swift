import Foundation

/// How many times a session restarts a capture driver that died (microphone give-up) or
/// stalled (system-audio tap with no PCM) before it stops trying. Counts consecutive
/// restarts: a live frame from the rebuilt driver resets the count, so a long session that
/// sleeps and wakes many times is not starved by unrelated earlier recoveries (SCA-8953).
enum CaptureLivenessRecoveryPolicy {
  static let maximumConsecutiveRestarts = 3

  static func shouldRestart(afterConsecutiveRestarts restarts: Int) -> Bool {
    restarts < maximumConsecutiveRestarts
  }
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
    microphoneCaptureDeathRestarts = 0
    systemAudioTapStallRestarts = 0
  }

  /// The current microphone delivered PCM: the device is back, so a later death starts a
  /// fresh restart budget. Callers have already checked the frame is the current driver's.
  func noteMicrophoneFirstFrame() {
    microphoneCaptureDeathRestarts = 0
    captureAttempt?.noteFirstAudioFrame()
  }

  /// A frame from the current tap proves the last rebuild worked; a retired tap's frame
  /// proves nothing about its replacement.
  @available(macOS 14.4, *)
  func noteSystemAudioTapFirstFrame(from service: SystemAudioCaptureService?) {
    if let service, (systemAudioCaptureService as? SystemAudioCaptureService) === service {
      systemAudioTapStallRestarts = 0
    }
    captureAttempt?.noteFirstAudioFrame()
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

  /// Restart microphone capture after its driver conceded the device, within the session
  /// budget. Past the budget the session stops instead of recording nothing.
  /// - Returns: true when a replacement microphone was armed and the session is still live.
  @discardableResult
  func handleMicrophoneCaptureDied(
    from service: AudioCaptureService,
    effects: CoreAudioCaptureRecoveryEffects = .live
  ) async -> Bool {
    // A replaced driver's late death, or one the owner already stopped, is not this
    // session's microphone dying.
    guard isTranscribing, audioCaptureService === service, !service.capturing else { return false }

    guard
      CaptureLivenessRecoveryPolicy.shouldRestart(
        afterConsecutiveRestarts: microphoneCaptureDeathRestarts)
    else {
      log(
        "Transcription: microphone capture died after \(microphoneCaptureDeathRestarts) restarts — stopping")
      recordSilentMicDiagnostic(detection: nil, phase: "capture_died", result: "exhausted")
      DesktopDiagnosticsManager.shared.recordFallback(
        area: "silent_mic", from: "lost_device", to: "none", reason: "policy",
        outcome: .exhausted,
        extra: ["restart_attempts": microphoneCaptureDeathRestarts, "user_visible": true])
      captureAttempt?.noteErrorTerminal()
      stopTranscription(finalizationReason: .microphoneUnavailable)
      return false
    }

    microphoneCaptureDeathRestarts += 1
    log(
      "Transcription: microphone capture died — restarting (attempt \(microphoneCaptureDeathRestarts)/\(CaptureLivenessRecoveryPolicy.maximumConsecutiveRestarts))"
    )
    DesktopDiagnosticsManager.shared.recordFallback(
      area: "silent_mic", from: "lost_device", to: "rebuilt_microphone", reason: "local_heal",
      outcome: .degraded,
      extra: ["restart_attempts": microphoneCaptureDeathRestarts, "user_visible": false])
    // The rebuild re-arms through the capture gate; a replacement that cannot start ends
    // the session there (`reconcileCapture` stops on a required mic that fails to open).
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

  /// Rebuild a stalled system-audio tap within the session budget. The microphone and the
  /// mixer are independent owners and are left alone.
  /// - Returns: true when the stale tap was torn down for a rebuild.
  @available(macOS 14.4, *)
  @discardableResult
  func handleSystemAudioTapStalled(
    from service: SystemAudioCaptureService,
    effects: SystemAudioTapRecoveryEffects = .live
  ) async -> Bool {
    // Frames resumed between the stall report and now: the tap is live, keep it.
    guard isTranscribing, (systemAudioCaptureService as? SystemAudioCaptureService) === service,
      service.capturing, !service.hasRecentAudioFrames
    else { return false }

    guard
      CaptureLivenessRecoveryPolicy.shouldRestart(
        afterConsecutiveRestarts: systemAudioTapStallRestarts)
    else {
      // Leave the stale tap in place: the microphone keeps recording, and a tap that comes
      // back on its own still feeds the mixer.
      log(
        "Transcription: system audio tap stalled after \(systemAudioTapStallRestarts) rebuilds — continuing microphone only"
      )
      DesktopDiagnosticsManager.shared.recordFallback(
        area: "silent_mic", from: "stalled_system_tap", to: "microphone_only", reason: "policy",
        outcome: .degraded,
        extra: ["restart_attempts": systemAudioTapStallRestarts, "user_visible": false])
      return false
    }

    systemAudioTapStallRestarts += 1
    log(
      "Transcription: system audio tap stalled — rebuilding (attempt \(systemAudioTapStallRestarts)/\(CaptureLivenessRecoveryPolicy.maximumConsecutiveRestarts))"
    )
    DesktopDiagnosticsManager.shared.recordFallback(
      area: "silent_mic", from: "stalled_system_tap", to: "rebuilt_system_tap",
      reason: "local_heal", outcome: .degraded,
      extra: ["restart_attempts": systemAudioTapStallRestarts, "user_visible": false])
    service.stopCapture()
    systemAudioCaptureService = nil
    AudioLevelMonitor.shared.updateSystemLevel(0)
    await effects.reconcile(self)
    return true
  }
}
