import Foundation

/// The four-hour recording ceiling, shared by the timer a new recording arms and
/// the one a conversation rotation re-arms. The stopped recording's writes stay
/// bound to its account, and an account change waits for them.
@MainActor
extension AppState {
  /// Four-hour ceiling: stop, durably queue finalization, and restart with the unsent PCM.
  func rotateAtMaxDuration() {
    guard isTranscribing else { return }
    log("Transcription: 4-hour limit reached - restarting session")
    let sessionId = currentSessionId
    let conversationRole = currentConversationRole
    let wasLocalSTT = sttSession.useLocalSTT
    let mic = localMicService
    let sys = localSystemService
    let attempt = captureAttempt?.attemptId
    Self.beginStopWrite(attempt)
    let generation = recordingGeneration
    if wasLocalSTT {
      localMicService = nil
      localSystemService = nil
    }
    let replay = stopAudioCapture()
    trackStopWrites(
      RecordingOwnerScope.task {
        defer { Self.endStopWrite(attempt) }
        if wasLocalSTT {
          await mic?.finish()
          await sys?.finish()
          await self.flushTranscriptPersistence()
        }
        self.captureFinishedRecordingForLifecycleIfCloud(wasLocalSTT: wasLocalSTT)
        if let sessionId {
          try? await TranscriptionStorage.shared.finishSession(id: sessionId, reason: .maxDurationRotation)
        }
        // Whatever replaced this recording meanwhile owns the live state now.
        guard self.captureAttempt?.attemptId == attempt else { return }
        self.clearTranscriptionState(
          finalizationReason: .maxDurationRotation,
          runFinalizer: false,
          allowCloudForceProcess: false,
          finishSession: false
        )
        if let sessionId {
          Task {
            await ConversationFinalizationService.shared.finalizeSession(
              id: sessionId,
              reason: .maxDurationRotation,
              allowCloudForceProcess: false
            )
          }
        }
        // A stop or an account change during the rotation is not undone by it.
        guard self.recordingGeneration == generation else { return }
        self.startTranscription(conversationRole: conversationRole, userInitiated: false, replayPCM: replay)
      })
  }
}
