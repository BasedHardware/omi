import Foundation

/// Capture's side of an account change. `RuntimeOwnerIdentity` calls this before
/// the previous account's database is released, for sign-out and for a direct
/// switch alike, so no view has to be mounted for a recording to end with the
/// session it belongs to.
@MainActor
extension AppState {
  /// How long an account change waits for a stopped recording's last writes.
  /// Past it the row stays unfinished in its own account's database, where
  /// `TranscriptionRetryService` recovers it; only undecoded audio is lost.
  static let captureQuiesceDeadline: TimeInterval = 10

  /// Stop recording and the listen connection, forget every pending restart, and
  /// wait until the stopped recording is written.
  func quiesceCaptureForOwnerTransition(deadline: TimeInterval = captureQuiesceDeadline) async {
    armedMicrophoneRecovery.cancel()
    preferredMicrophoneReconnectMonitor.stop()
    cancelDarkWakeCaptureRearm()
    wasTranscribingBeforeSleep = false
    meetingRelaunchCheckGeneration = nil
    meetingRelaunchCheckMode = nil
    silentMicFallbackInProgress = false
    // Aborts rotations and restarts that are suspended right now.
    recordingGeneration &+= 1
    if isTranscribing {
      log("Transcription: stopping — the signed-in account is changing")
      stopCaptureWithoutFinalizing(reason: .sessionEnded)
    }
    let pending = stopWrites
    do {
      try await DeadlinedOperation.run(seconds: deadline) { await self.waitForStopWrites() }
    } catch {
      // The drain keeps protecting its row. Don't wait for it again on the next sign-in.
      if case DeadlinedOperation.Failure.timedOut = error, stopWrites == pending { stopWrites = nil }
      log("Transcription: account change continued before the last recording was fully written")
    }
    // A stop that is still draining would clear the live transcript only once it
    // is done.
    if captureAttempt != nil || currentSessionId != nil {
      clearTranscriptionState(finalizationReason: .sessionEnded, runFinalizer: false, finishSession: false)
    }
  }

  /// Register the row writes of a stopped recording.
  @discardableResult
  func trackStopWrites<Value: Sendable>(_ writes: Task<Value, Never>) -> Task<Value, Never> {
    let previous = stopWrites
    stopWrites = Task {
      await previous?.value
      _ = await writes.value
    }
    return writes
  }

  /// Finish the current conversation and keep recording for a new one.
  /// Disconnects the WebSocket (triggers backend conversation processing) then reconnects.
  func finishConversation(
    finalizationReason: TranscriptionFinalizationReason = .finishAndContinue,
    allowEmptyRotation: Bool = false,
    nextConversationRole: MeetingConversationBoundaryPolicy.Role? = nil,
    finishedAt: Date? = nil
  ) async -> FinishConversationResult {
    // Tracked as a whole: a rotation registers its last write only after it has
    // resumed, and an account change must not get ahead of that.
    await RecordingOwnerScope.$ownerID.withValue(RecordingOwnerScope.binding) {
      await trackStopWrites(
        Task {
          await rotateConversation(
            finalizationReason: finalizationReason, allowEmptyRotation: allowEmptyRotation,
            nextConversationRole: nextConversationRole, finishedAt: finishedAt)
        }
      ).value
    }
  }

  /// A stop may register its follow-up write while it is being waited for.
  func waitForStopWrites() async {
    await flushTranscriptPersistence()
    while let pending = stopWrites {
      await pending.value
      if stopWrites == pending { stopWrites = nil }
    }
  }
}
