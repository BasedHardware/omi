import XCTest

@testable import Omi_Computer

/// Behavioral contract for the ambient capture-attempt outcome funnel
/// (`Desktop Capture Attempt Outcome`): stable event name, bounded
/// content-free payload, Meetings-idle disposition, and the cancel /
/// completed / error / pending mapping. The privacy boundary (no transcript,
/// audio, device, path, or error-string fields) is asserted as an exact
/// key-set contract on every payload builder.
@MainActor
final class CaptureAttemptOutcomeTelemetryTests: XCTestCase {
  override func tearDown() {
    super.tearDown()
    MainActor.assumeIsolated {
      AnalyticsManager.shared.setCaptureAttemptTelemetryCaptureForTests(nil)
      CaptureAttemptAcceptanceRegistry.resetForTests()
    }
  }

  // MARK: - Event name

  func testEventNameIsStable() {
    XCTAssertEqual(PostHogManager.captureAttemptOutcomeEventName, "Desktop Capture Attempt Outcome")
  }

  func testUpdateRelaunchContextComesFromConsumedMarker() {
    let previousKind = CaptureLaunchContext.kind
    let previousID = CaptureLaunchContext.updateAttemptID
    let previousStarted = CaptureLaunchContext.hasStartedCapture
    defer {
      CaptureLaunchContext.kind = previousKind
      CaptureLaunchContext.updateAttemptID = previousID
      CaptureLaunchContext.hasStartedCapture = previousStarted
    }
    CaptureLaunchContext.hasStartedCapture = false
    let attempt = UpdateInstallAttempt(
      id: "opaque-update", sourceVersion: "1", sourceBuild: "1",
      targetVersion: "2", targetBuild: "2", channel: "beta", startedAt: Date())
    CaptureLaunchContext.setPendingRelaunch(
      PendingUpdateRelaunch(restoreMainWindow: false, attempt: attempt))
    XCTAssertEqual(CaptureLaunchContext.kindForStart(), .updateRelaunch)
    CaptureLaunchContext.hasStartedCapture = true
    XCTAssertEqual(CaptureLaunchContext.kindForStart(), .other)
    XCTAssertEqual(CaptureLaunchContext.kindForStart(override: .wake), .wake)
    let capture = CaptureAttemptOutcomeState(
      mode: "always", intent: .auto,
      launchContext: CaptureLaunchContext.kind.rawValue,
      secondsSinceLaunch: "0_10s", updateAttemptID: CaptureLaunchContext.updateAttemptID)
    let properties = PostHogManager.captureAttemptOutcomeProperties(capture, finalizationReason: .userStop)
    XCTAssertEqual(properties["launch_context"] as? String, "update_relaunch")
    XCTAssertEqual(properties["update_attempt_id"] as? String, "opaque-update")
    XCTAssertEqual(properties["seconds_since_launch"] as? String, "0_10s")
  }

  // MARK: - Payload contract (privacy boundary)

  func testOutcomePayloadCarriesExactlyTheBoundedDimensionSet() throws {
    var attempt = CaptureAttemptOutcomeState(mode: "always", intent: .userStart)
    attempt.noteCaptureEligible()
    attempt.noteFirstAudioFrame()
    attempt.noteSpeech()

    let properties = PostHogManager.captureAttemptOutcomeProperties(attempt, finalizationReason: .userStop)

    XCTAssertEqual(
      Set(properties.keys),
      [
        "platform", "attempt_id", "mode", "intent", "capture_eligible", "first_audio_frame",
        "speech_observed", "terminal_reason", "conversation_accepted",
        "finalization_reason", "launch_context", "seconds_since_launch", "update_attempt_id",
      ])
    XCTAssertEqual(properties["platform"] as? String, "macos")
    XCTAssertEqual(properties["mode"] as? String, "always")
    XCTAssertEqual(properties["intent"] as? String, "user_start")
    XCTAssertEqual(properties["capture_eligible"] as? Bool, true)
    XCTAssertEqual(properties["first_audio_frame"] as? Bool, true)
    XCTAssertEqual(properties["speech_observed"] as? Bool, true)
    XCTAssertEqual(properties["terminal_reason"] as? String, "completed")
    XCTAssertEqual(properties["finalization_reason"] as? String, "user_stop")
    XCTAssertEqual(properties["conversation_accepted"] as? Bool, false)
    let attemptId = try XCTUnwrap(properties["attempt_id"] as? String)
    XCTAssertEqual(attemptId.count, 36, "attempt_id is an opaque UUID string")
  }

  func testArmedRetryOutcomeCarriesEpisodeAndDistinctFailureReason() {
    var probe = CaptureAttemptOutcomeState(
      attemptId: "probe-attempt", mode: "always", intent: .auto,
      armedEpisodeID: "opaque-episode")
    probe.noteErrorTerminal()
    let failed = PostHogManager.captureAttemptOutcomeProperties(probe, finalizationReason: .silentMicExhausted)
    XCTAssertEqual(failed["armed_retry"] as? Bool, true)
    XCTAssertEqual(failed["armed_episode_id"] as? String, "opaque-episode")
    XCTAssertEqual(failed["terminal_reason"] as? String, "armed_retry_silent")
    XCTAssertEqual(failed["attempt_id"] as? String, "probe-attempt")

    let otherFailure = PostHogManager.captureAttemptOutcomeProperties(probe, finalizationReason: .microphoneUnavailable)
    XCTAssertEqual(otherFailure["terminal_reason"] as? String, "armed_retry_failed")
    let recovered = PostHogManager.captureAttemptOutcomeProperties(
      CaptureAttemptOutcomeState(mode: "always", intent: .auto, armedEpisodeID: "opaque-episode"),
      finalizationReason: .userStop)
    XCTAssertEqual(recovered["armed_retry"] as? Bool, true)
    XCTAssertEqual(recovered["armed_episode_id"] as? String, "opaque-episode")
    XCTAssertEqual(recovered["terminal_reason"] as? String, "cancelled")
  }

  func testPendingPayloadCarriesOnlyTheSurvivingJoinKey() {
    let properties = PostHogManager.captureAttemptPendingProperties(attemptId: "fixed-attempt-id")

    XCTAssertEqual(Set(properties.keys), ["platform", "attempt_id", "terminal_reason"])
    XCTAssertEqual(properties["attempt_id"] as? String, "fixed-attempt-id")
    XCTAssertEqual(properties["terminal_reason"] as? String, "pending")
  }

  // MARK: - Disposition mapping

  func testMeetingsIdleWaitMapsToIdleWaitingMeetingNeverError() {
    for reason in [TranscriptionFinalizationReason.userStop, .meetingEnded, .maxDurationRotation] {
      let disposition = CaptureAttemptOutcomeState.terminalReason(
        finalizationReason: reason,
        mode: AssistantSettings.AudioRecordingMode.onlyMeetings.rawValue,
        firstAudioFrame: false,
        errorTerminal: false)
      XCTAssertEqual(disposition, .idleWaitingMeeting, "for \(reason.rawValue)")
    }
  }

  func testMeetingsAttemptWithAudioIsNotIdleWaiting() {
    let disposition = CaptureAttemptOutcomeState.terminalReason(
      finalizationReason: .userStop,
      mode: AssistantSettings.AudioRecordingMode.onlyMeetings.rawValue,
      firstAudioFrame: true,
      errorTerminal: false)
    XCTAssertEqual(disposition, .completed)
  }

  func testArmedWithoutAudioEndsAsCancelled() {
    let disposition = CaptureAttemptOutcomeState.terminalReason(
      finalizationReason: .userStop,
      mode: AssistantSettings.AudioRecordingMode.always.rawValue,
      firstAudioFrame: false,
      errorTerminal: false)
    XCTAssertEqual(disposition, .cancelled)
  }

  func testErrorTerminalReasonsAreErrors() {
    for mode in AssistantSettings.AudioRecordingMode.allCases where mode != .off {
      let disposition = CaptureAttemptOutcomeState.terminalReason(
        finalizationReason: .userStop,
        mode: mode.rawValue,
        firstAudioFrame: false,
        errorTerminal: true)
      XCTAssertEqual(disposition, .error, "for mode \(mode.rawValue)")
    }
  }

  // MARK: - SCA-526: forced terminations must not hide behind the idle bucket

  func testForcedTerminationReasonsClassifyErrorEvenOnIdleMeetingsWait() {
    // The heaviest stop/restart loop in the field terminated as
    // `idle_waiting_meeting` because the stop reason never reached the funnel.
    // A reason that names a forced termination must classify `error` even when
    // the call site forgot `noteErrorTerminal()` and no audio ever flowed.
    for reason in TranscriptionFinalizationReason.allCases where reason.isForcedTermination {
      let disposition = CaptureAttemptOutcomeState.terminalReason(
        finalizationReason: reason,
        mode: AssistantSettings.AudioRecordingMode.onlyMeetings.rawValue,
        firstAudioFrame: false,
        errorTerminal: false)
      XCTAssertEqual(disposition, .error, "for \(reason.rawValue)")
    }
  }

  func testNonForcedReasonsNeverClassifyErrorWithoutErrorTerminal() {
    for reason in TranscriptionFinalizationReason.allCases where !reason.isForcedTermination {
      let disposition = CaptureAttemptOutcomeState.terminalReason(
        finalizationReason: reason,
        mode: AssistantSettings.AudioRecordingMode.always.rawValue,
        firstAudioFrame: true,
        errorTerminal: false)
      XCTAssertNotEqual(disposition, .error, "for \(reason.rawValue)")
    }
  }

  func testRecordingStoppedPropertiesCarryFinalizationReason() {
    let properties = PostHogManager.transcriptionStoppedProperties(
      wordCount: 7, attemptId: "a1", reason: "rotation_failed")
    XCTAssertEqual(
      Set(properties.keys),
      ["platform", "word_count", "attempt_id", "finalization_reason"])
    XCTAssertEqual(properties["finalization_reason"] as? String, "rotation_failed")

    // Absent reason must not add the key — bounded payload stays bounded.
    XCTAssertEqual(
      Set(PostHogManager.transcriptionStoppedProperties(wordCount: 0, attemptId: nil).keys),
      ["platform", "word_count"])
  }

  func testRecordingStoppedCarriesTheUploadQueueState() {
    let properties = PostHogManager.transcriptionStoppedProperties(
      wordCount: 7, uploadQueue: ["upload_queue": "signed_out", "uploads_waiting": "10_99"])
    XCTAssertEqual(properties["upload_queue"] as? String, "signed_out")
    XCTAssertEqual(properties["uploads_waiting"] as? String, "10_99")
  }

  func testRotationOfCapturingAttemptIsCompleted() {
    let disposition = CaptureAttemptOutcomeState.terminalReason(
      finalizationReason: .maxDurationRotation,
      mode: AssistantSettings.AudioRecordingMode.always.rawValue,
      firstAudioFrame: true,
      errorTerminal: false)
    XCTAssertEqual(disposition, .completed)
  }

  func testCrashRecoveryAndRetryArePending() {
    for reason in [TranscriptionFinalizationReason.crashRecovery, .retry] {
      let disposition = CaptureAttemptOutcomeState.terminalReason(
        finalizationReason: reason,
        mode: AssistantSettings.AudioRecordingMode.always.rawValue,
        firstAudioFrame: true,
        errorTerminal: false)
      XCTAssertEqual(disposition, .pending, "for \(reason.rawValue)")
    }
  }

  // MARK: - Acceptance registry

  func testAcceptanceRegistryNotesAndConsumesExactlyOnce() {
    CaptureAttemptAcceptanceRegistry.noteAccepted("attempt-a")

    XCTAssertTrue(CaptureAttemptAcceptanceRegistry.consumeAccepted("attempt-a"))
    XCTAssertFalse(CaptureAttemptAcceptanceRegistry.consumeAccepted("attempt-a"))
    XCTAssertFalse(CaptureAttemptAcceptanceRegistry.consumeAccepted("attempt-b"))
  }

  // MARK: - Emission boundary

  func testOutcomeEmitConsumesAcceptanceAndObservesAtAnalyticsBoundary() {
    var attempt = CaptureAttemptOutcomeState(attemptId: "accepted-attempt", mode: "always", intent: .auto)
    attempt.noteFirstAudioFrame()
    CaptureAttemptAcceptanceRegistry.noteAccepted("accepted-attempt")

    var observed: [(String, [String: Any])] = []
    AnalyticsManager.shared.setCaptureAttemptTelemetryCaptureForTests { event, properties in
      observed.append((event, properties))
    }

    AnalyticsManager.shared.captureAttemptOutcome(&attempt, finalizationReason: .userStop)

    XCTAssertEqual(observed.count, 1)
    XCTAssertEqual(observed.first?.0, "Desktop Capture Attempt Outcome")
    XCTAssertEqual(observed.first?.1["conversation_accepted"] as? Bool, true)
    XCTAssertEqual(observed.first?.1["terminal_reason"] as? String, "completed")
    XCTAssertEqual(observed.first?.1["intent"] as? String, "auto")
  }

  func testPendingOutcomeObservesAtAnalyticsBoundary() {
    var observed: [(String, [String: Any])] = []
    AnalyticsManager.shared.setCaptureAttemptTelemetryCaptureForTests { event, properties in
      observed.append((event, properties))
    }

    AnalyticsManager.shared.captureAttemptPendingOutcome(attemptId: "crashed-attempt")

    XCTAssertEqual(observed.count, 1)
    XCTAssertEqual(observed.first?.0, "Desktop Capture Attempt Outcome")
    XCTAssertEqual(observed.first?.1["terminal_reason"] as? String, "pending")
    XCTAssertEqual(observed.first?.1["attempt_id"] as? String, "crashed-attempt")
  }

  // MARK: - Attempt identity joins

  func testConversationCreatedTelemetryCarriesPersistedAttemptId() {
    let record = TranscriptionSessionRecord(source: "desktop", captureAttemptId: "persisted-attempt")
    let telemetry = ConversationCreatedTelemetry(session: record, conversationId: "conversation-1")
    XCTAssertEqual(telemetry.attemptId, "persisted-attempt")

    let legacy = TranscriptionSessionRecord(source: "desktop")
    XCTAssertNil(ConversationCreatedTelemetry(session: legacy, conversationId: "conversation-2").attemptId)
  }

  func testConversationCreatedPropertiesAttachAttemptIdOnlyWhenPresent() {
    XCTAssertEqual(
      Set(PostHogManager.conversationCreatedProperties(source: "desktop", durationSeconds: 12, attemptId: "a1").keys),
      ["conversation_source", "duration_seconds", "attempt_id"])
    XCTAssertEqual(
      Set(PostHogManager.conversationCreatedProperties(source: "desktop", durationSeconds: nil, attemptId: nil).keys),
      ["conversation_source"])
  }

  func testRecordingStartedAndStoppedPropertiesCarryAttemptIdentity() {
    XCTAssertEqual(
      Set(
        PostHogManager.transcriptionStartedProperties(
          attemptId: "a1", mode: "onlyMeetings", intent: "auto"
        ).keys
      ),
      ["platform", "attempt_id", "recording_mode", "intent"])
    XCTAssertEqual(
      Set(PostHogManager.transcriptionStoppedProperties(wordCount: 7, attemptId: "a1").keys),
      ["platform", "word_count", "attempt_id"])
    XCTAssertEqual(
      Set(PostHogManager.transcriptionStoppedProperties(wordCount: 0, attemptId: nil).keys),
      ["platform", "word_count"])
  }
}
