import Foundation

/// A login that ended by itself (expired or revoked) while Omi records.
///
/// Nobody knows who speaks from here on. A recording this Mac transcribes itself goes on in a new
/// row that is marked with `SignInHistory`. One that needs the server still sends under the ended
/// account, so its connection is cut: it goes on on this Mac where possible, and otherwise stops.
/// A sign-out the person chose stops every recording in `quiesceCaptureForOwnerTransition`.
@MainActor
extension AppState {
  static var loginHasEnded: Bool { AuthState.shared.sessionPhase == .needsReauth }

  /// `.sessionDidInvalidate` is posted only for a login that is confirmed to be over. A lost
  /// connection or a token refresh that is still being retried does not get here.
  func observeLoginEnd() -> NSObjectProtocol {
    NotificationCenter.default.addObserver(forName: .sessionDidInvalidate, object: nil, queue: nil) { [weak self] _ in
      MainActor.assumeIsolated {
        _ = RecordingOwnerScope.task { await self?.splitRecordingAtLoginEnd() }
      }
    }
  }

  func splitRecordingAtLoginEnd() async {
    guard isTranscribing else { return }
    guard sttSession.useLocalSTT else {
      log("Transcription: the login ended — closing the server connection")
      if !continueCloudRecordingOnDevice(finalizationReason: .sessionEnded, fallbackReason: "login_ended") {
        stopTranscription(finalizationReason: .sessionEnded)
        SignedOutRecordingNotice.shared.check()
      }
      return
    }
    // A rotation that is already running may have opened the next row while still signed in.
    for _ in 0..<50 {
      guard isTranscribing, Self.loginHasEnded else { return }
      guard case .busy = await finishConversation(finalizationReason: .sessionEnded, allowEmptyRotation: true)
      else { break }
      try? await Task.sleep(for: .milliseconds(100))
    }
    guard isTranscribing, Self.loginHasEnded, let currentSessionId else { return }
    do {
      try await TranscriptionStorage.shared.markRecordedSignedOut(id: currentSessionId)
    } catch {
      logError("Transcription: Could not mark session \(currentSessionId) as recorded while signed out", error: error)
    }
  }
}
