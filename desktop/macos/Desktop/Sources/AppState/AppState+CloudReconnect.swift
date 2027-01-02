// Keep unsent speech with the current recording owner across a cloud outage.
// Rotate expired ambient sessions before replay and fall back locally when retries end.
import Foundation

@MainActor
extension AppState {
  func installAmbientReconnectHandler() {
    transcriptionService?.onExpiredAmbientConnection = { [weak self] service, disconnectedAt in
      guard let self, self.transcriptionService === service, self.isTranscribing,
        let account = service.account, account == RecordingOwnerScope.session,
        account.ownerID == RecordingOwnerScope.binding
      else { return }
      // Use the normal mixer handoff. It stops the old reconnect, transfers the
      // held PCM in order, and binds the next local row before opening its socket.
      _ = await self.finishConversation(allowEmptyRotation: true, finishedAt: disconnectedAt)
    }
  }

  /// Cloud STT websocket gave up (reconnects exhausted). On Apple Silicon, keep the recording
  /// alive by switching to on-device Parakeet (which works offline) instead of stopping. Skipped
  /// — and falls back to a normal stop — if we're only on cloud because Parakeet already failed,
  /// or we've already tried this once this session.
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
    let conversationRole = currentConversationRole
    captureAttempt?.noteErrorTerminal()
    // The cloud replay buffer holds the audio of the outage; hand it to Parakeet.
    var replay = Data()
    stopTranscription(finalizationReason: .sttFallback, handoffUnsentPCM: { replay = $0 })
    RecordingOwnerScope.task { [weak self] in
      guard let self else { return }
      for _ in 0..<20 {
        if !self.isTranscribing { break }
        try? await Task.sleep(nanoseconds: 100_000_000)
      }
      self.startTranscription(
        source: source, conversationRole: conversationRole, userInitiated: false, replayPCM: replay)
      self.sttSession.completeFallback()
    }
  }
}
