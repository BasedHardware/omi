import Foundation

/// A login that ended by itself (expired or revoked) while Omi records.
///
/// Nobody knows who speaks from here on. A recording this Mac transcribes itself goes on in a new
/// row with a mark from `SignInHistory`. One that needs the server still sends under the ended
/// account, so its connection is cut: it goes on on this Mac where possible, and otherwise stops.
/// A sign-out the person chose stops every recording in `quiesceCaptureForOwnerTransition`.
@MainActor
extension AppState {
  static var loginHasEnded: Bool { AuthState.shared.sessionPhase == .needsReauth }

  /// The capture attempts whose rows still get words: the running one, and those being stopped.
  static var unfinishedCaptures: Set<String> {
    pendingCaptureStops.union([current?.captureAttempt?.attemptId].compactMap { $0 })
  }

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
    SignInHistory().markForRecording(listening: isLiveCapturing)
    // A rotation that is already running may have opened the next row while still signed in. What
    // stays in one row is not lost: `SignedOutRecordings.waiting` sees that it goes on for longer.
    for _ in 0..<50 {
      guard isTranscribing, Self.loginHasEnded else { return }
      guard
        case .busy = await finishConversation(
          finalizationReason: .sessionEnded, allowEmptyRotation: true, finishedAt: Date())
      else { return }
      await waitBeforeNextCut()
    }
  }
}
