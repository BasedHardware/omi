import Foundation
import GRDB
import XCTest

@testable import Omi_Computer

/// Answers the finalization upload like the backend and 404s everything else,
/// so finalization and list reloads in these tests never reach a real backend.
private final class StubBackendURLProtocol: URLProtocol {
  override class func canInit(with request: URLRequest) -> Bool { true }
  override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

  override func startLoading() {
    guard let url = request.url else { return }
    let created = url.path == "/v1/conversations/from-segments"
    let body =
      created
      ? #"{"id":"\#(UUID().uuidString)","status":"processing","discarded":false}"#
      : #"{"detail":"not found"}"#
    guard
      let response = HTTPURLResponse(
        url: url, statusCode: created ? 200 : 404, httpVersion: nil, headerFields: nil)
    else { return }
    client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
    client?.urlProtocol(self, didLoad: Data(body.utf8))
    client?.urlProtocolDidFinishLoading(self)
  }

  override func stopLoading() {}
}

private actor FinishAttempts {
  private(set) var count = 0
  func record() -> Int {
    count += 1
    return count
  }
}

private struct TransientDBError: Error {}

/// Transcript persistence across the session-row lifecycle: segments captured
/// before the row exists, stops that race its creation, failed finishes, and
/// rows a stop left in `recording`.
@MainActor
final class TranscriptSessionPersistenceTests: XCTestCase {
  private var ownerFixture: RuntimeOwnerAuthorityTestFixture?
  private var testUserId = ""
  private var userDir: URL?

  override func setUp() async throws {
    testUserId = "transcript-session-persistence-\(UUID().uuidString)"
    await RewindDatabase.shared.close()
    await TranscriptionStorage.shared.invalidateCache()
    RewindDatabase.currentUserId = testUserId
    await RewindDatabase.shared.configure(userId: testUserId)
    try await RewindDatabase.shared.initialize()
    // Finalization runs only for the signed-in account whose database is open.
    ownerFixture = RuntimeOwnerAuthorityTestFixture()
    await ownerFixture?.establish(authOwnerID: testUserId)
    // Any reload or finalization these tests trigger resolves to a local,
    // unroutable host; finalization uses a stubbed client.
    setenv("OMI_PYTHON_API_URL", "https://transcript-session.test/", 1)
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [StubBackendURLProtocol.self]
    let client = APIClient(session: URLSession(configuration: config))
    await client.setTestAuthHeader("Bearer test-token")
    await ConversationFinalizationService.shared.setAPIClientForTesting(client)
    await ConversationFinalizationService.shared.setLocalProjectionHooksForTesting(
      LocalProjectionTestHooks(
        flagEnabled: false, entitlement: .planGated, thermalState: .nominal, summarizer: nil))

    let appSupport = try XCTUnwrap(
      FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first)
    userDir =
      appSupport
      .appendingPathComponent("Omi", isDirectory: true)
      .appendingPathComponent(testUserId, isDirectory: true)
  }

  override func tearDown() async throws {
    await ownerFixture?.restore()
    LiveNotesMonitor.shared.endSession()
    await ConversationFinalizationService.shared.setLocalProjectionHooksForTesting(nil)
    await ConversationFinalizationService.shared.setAPIClientForTesting(nil)
    unsetenv("OMI_PYTHON_API_URL")
    await RewindDatabase.shared.close()
    await TranscriptionStorage.shared.invalidateCache()
    RewindDatabase.currentUserId = nil
    if let userDir {
      try? FileManager.default.removeItem(at: userDir)
    }
  }

  // MARK: - Segments before the session row exists

  func testSegmentsBeforeSessionAreBufferedAndFlushedWhenTheRowBinds() async throws {
    let state = AppState()
    state.sttSession.activeMode = .local
    state.isTranscribing = true

    state.handleBackendSegments([segment("opening", text: "first words of the take")])

    XCTAssertNil(state.currentSessionId)
    XCTAssertEqual(state.pendingSegmentsBeforeSession.map(\.id), ["opening"])

    let sessionId = try await TranscriptionStorage.shared.startSession(
      source: "desktop", finalizationStrategy: .localSegments)
    XCTAssertFalse(
      state.bindCreatedSession(sessionId, recordingGeneration: state.recordingGeneration &+ 1),
      "a row created for a superseded recording must not bind")
    XCTAssertNil(state.currentSessionId)
    XCTAssertEqual(state.pendingSegmentsBeforeSession.count, 1)

    XCTAssertTrue(state.bindCreatedSession(sessionId, recordingGeneration: state.recordingGeneration))
    XCTAssertEqual(state.currentSessionId, sessionId)
    XCTAssertTrue(state.pendingSegmentsBeforeSession.isEmpty)

    state.handleBackendSegments([segment("later", text: "words after the row exists")])
    await state.flushTranscriptPersistence()

    let stored = try await TranscriptionStorage.shared.getSegments(sessionId: sessionId)
    XCTAssertEqual(stored.map(\.segmentId), ["opening", "later"], "opening words persist first, in order")
  }

  // MARK: - On-device stop

  func testOnDeviceStopAdoptsInFlightSessionShowsSavingAndReloadsConversations() async throws {
    let state = AppState()
    state.sttSession.activeMode = .local
    state.isTranscribing = true
    state.recordingStartTime = Date()
    let sessionId = try await TranscriptionStorage.shared.startSession(
      source: "desktop", finalizationStrategy: .localSegments)
    // The row exists but its creation task has not bound it yet: a short take
    // stopped while `startSession` was still in flight.
    state.sessionCreationTask = Task { sessionId }
    state.handleBackendSegments([segment("short-take", text: "a short take")])
    XCTAssertNil(state.currentSessionId)

    let reloaded = expectation(forNotification: .conversationsPageDidLoad, object: nil)
    let teardown = try XCTUnwrap(state.stopTranscription())
    await teardown.value

    XCTAssertFalse(state.isTranscribing)
    XCTAssertNil(state.currentSessionId)
    XCTAssertTrue(state.isFinalizingCapture, "the Saving card holds the slot until the list reloads")
    let stored = try await TranscriptionStorage.shared.getSegments(sessionId: sessionId)
    XCTAssertEqual(stored.map(\.segmentId), ["short-take"], "the stop adopts the row and persists its segments")

    await fulfillment(of: [reloaded], timeout: 30)
    XCTAssertFalse(state.isFinalizingCapture)
    let session = try await TranscriptionStorage.shared.getSession(id: sessionId)
    XCTAssertNotEqual(session?.status, .recording, "the stop finishes the adopted row")
    XCTAssertEqual(session?.finalizationReason, .userStop)
  }

  // MARK: - Stop during an on-device rotation

  func testStopDuringOnDeviceRotationRebuildAdoptsTheNextConversationsRow() async throws {
    let state = AppState()
    state.sttSession.activeMode = .local
    state.isTranscribing = true
    state.recordingStartTime = Date()
    let finishedId = try await TranscriptionStorage.shared.startSession(
      source: "desktop", finalizationStrategy: .localSegments)
    XCTAssertTrue(state.bindCreatedSession(finishedId, recordingGeneration: state.recordingGeneration))
    state.handleBackendSegments([segment("before-rotation", text: "the finished conversation")])
    await state.flushTranscriptPersistence()

    // The stop lands while the rotation is suspended re-arming capture, after it
    // cleared `currentSessionId`; a segment arriving there is buffered.
    let duringRebuild = segment("during-rebuild", text: "words during the rebuild")
    var teardown: Task<Void, Never>?
    var nextCreation: Task<Int64?, Never>?
    state.localRotationRearmOverrideForTesting = { [weak state] in
      guard let state else { return }
      XCTAssertNil(state.currentSessionId)
      nextCreation = state.sessionCreationTask
      XCTAssertNotNil(nextCreation, "the next row's creation is registered before the rebuild await")
      state.handleBackendSegments([duringRebuild])
      teardown = state.stopTranscription()
    }

    let reloaded = expectation(forNotification: .conversationsPageDidLoad, object: nil)
    let result = await state.finishConversation(finalizationReason: .finishAndContinue)
    guard case .error = result else { return XCTFail("a stop mid-rotation aborts the rotation, got \(result)") }
    let stop = try XCTUnwrap(teardown)
    await stop.value

    // Teardown returns before the stop reload and the independent rotation
    // upload. Keep the stub and the test database alive for both.
    let uploaded = expectation(description: "rotation upload committed")
    let pool = try await TranscriptionStorage.shared.ensureInitialized()
    let observation = ValueObservation.tracking { @Sendable db in
      try TranscriptionSessionRecord.fetchOne(db, key: finishedId)?.status == .completed
    }.removeDuplicates().start(
      in: pool, onError: { XCTFail("rotation observation failed: \($0)") },
      onChange: { if $0 { uploaded.fulfill() } })
    defer { observation.cancel() }
    await fulfillment(of: [reloaded, uploaded], timeout: 30)

    XCTAssertFalse(state.isTranscribing)
    XCTAssertTrue(state.pendingSegmentsBeforeSession.isEmpty)
    let finishedSegments = try await TranscriptionStorage.shared.getSegments(sessionId: finishedId)
    XCTAssertEqual(finishedSegments.map(\.segmentId), ["before-rotation"], "the retired row gets nothing new")
    let nextRow = await nextCreation?.value
    let nextId = try XCTUnwrap(nextRow)
    XCTAssertNotEqual(nextId, finishedId)
    let adopted = try await TranscriptionStorage.shared.getSegments(sessionId: nextId)
    XCTAssertEqual(adopted.map(\.segmentId), ["during-rebuild"], "the stop adopts the next conversation's row")
  }

  func testSleepKeepsDelayedLocalSpeechInTheOriginalRecordingAcrossWake() async throws {
    let state = AppState()
    state.servicesCoordinator.removeLifecycleObservers()
    state.notificationHealthTimer?.invalidate()
    state.sttSession.activeMode = .local
    state.isTranscribing = true
    state.recordingStartTime = Date()
    state.captureAttempt = CaptureAttemptOutcomeState(mode: "always", intent: .auto)
    let storage = TranscriptionStorage.shared
    let old = try await storage.startSession(
      source: "desktop", finalizationStrategy: .localSegments, captureAttemptId: state.captureAttempt?.attemptId)
    state.currentSessionId = old
    let (gate, release) = AsyncStream<Void>.makeStream()
    defer { release.finish() }
    let decoder = LocalTranscriptionService(
      transcribeWindow: { _ in
        for await _ in gate { break }
        return .init(text: "before sleep", confidence: 1, rtfx: 1)
      },
      onSegments: { [weak state] segments in state?.handleBackendSegments(segments) })
    state.localMicService = decoder
    decoder.appendAudio([Int16](repeating: 1600, count: 16000).withUnsafeBufferPointer { Data(buffer: $0) })

    let generation = state.recordingGeneration
    let sleep = await state.stopCaptureForSleep()
    XCTAssertNotEqual(generation, state.recordingGeneration)
    XCTAssertFalse(state.isTranscribing)
    XCTAssertNil(state.currentSessionId)

    // Simulate a quick wake without opening the microphone or the network.
    let next = try await storage.startSession(source: "desktop", finalizationStrategy: .localSegments)
    state.recordingGeneration &+= 1
    state.sttSession.activeMode = .local
    state.currentSessionId = next
    state.isTranscribing = true
    state.handleBackendSegments([segment("next", text: "after wake")])
    release.yield(())
    await sleep?.value
    await state.flushTranscriptPersistence()
    let before = try await storage.getSegments(sessionId: old)
    let after = try await storage.getSegments(sessionId: next)
    XCTAssertEqual(before.map(\.text), ["before sleep"])
    XCTAssertEqual(after.map(\.text), ["after wake"])
    XCTAssertEqual(state.currentSessionId, next)
    XCTAssertTrue(state.isTranscribing)
    let queued = try await storage.getSession(id: old)
    XCTAssertEqual(queued?.status, .pendingUpload)
    XCTAssertEqual(queued?.finalizationReason, .systemSleep)
  }

  func testSleepDuringActiveDecodeSurvivesAnotherStopBeforeItReturns() async throws {
    let state = AppState()
    state.servicesCoordinator.removeLifecycleObservers()
    state.notificationHealthTimer?.invalidate()
    state.sttSession.activeMode = .local
    state.isTranscribing = true
    state.captureAttempt = CaptureAttemptOutcomeState(mode: "always", intent: .auto)
    let storage = TranscriptionStorage.shared
    let old = try await storage.startSession(
      source: "desktop", finalizationStrategy: .localSegments, captureAttemptId: state.captureAttempt?.attemptId)
    state.currentSessionId = old
    let started = expectation(description: "normal decoder pump started")
    let (gate, release) = AsyncStream<Void>.makeStream()
    defer { release.finish() }
    let decoder = LocalTranscriptionService(transcribeWindow: { _ in
      started.fulfill()
      for await _ in gate { break }
      try Task.checkCancellation()
      return .init(text: "in flight", confidence: 1, rtfx: 1)
    })
    decoder.start(onSegments: { _ in XCTFail("stale live callback") })
    state.localMicService = decoder
    decoder.appendAudio([Int16](repeating: 1600, count: 160000).withUnsafeBufferPointer { Data(buffer: $0) })
    await fulfillment(of: [started], timeout: 5)
    let first = await state.stopCaptureForSleep()

    state.recordingGeneration &+= 1
    state.sttSession.activeMode = .local
    state.isTranscribing = true
    state.captureAttempt = CaptureAttemptOutcomeState(mode: "always", intent: .auto)
    let next = try await storage.startSession(
      source: "desktop", finalizationStrategy: .localSegments, captureAttemptId: state.captureAttempt?.attemptId)
    state.currentSessionId = next
    state.handleBackendSegments([segment("new", text: "second recording")])
    let second = await state.stopCaptureForSleep()
    await second?.value
    release.finish()
    await first?.value
    let firstRows = try await storage.getSegments(sessionId: old)
    let secondRows = try await storage.getSegments(sessionId: next)
    XCTAssertEqual(firstRows.map(\.text), ["in flight"])
    XCTAssertEqual(secondRows.map(\.text), ["second recording"])
    XCTAssertNil(state.currentSessionId)
    XCTAssertFalse(state.isTranscribing)
  }

  func testSleepAdoptsUnboundSessionAndKeepsOneCopyOfPlayback() async throws {
    let state = AppState()
    state.servicesCoordinator.removeLifecycleObservers()
    state.notificationHealthTimer?.invalidate()
    state.sttSession.activeMode = .local
    state.isTranscribing = true
    state.captureAttempt = CaptureAttemptOutcomeState(mode: "always", intent: .auto)
    let storage = TranscriptionStorage.shared
    let old = try await storage.startSession(
      source: "desktop", finalizationStrategy: .localSegments, captureAttemptId: state.captureAttempt?.attemptId)
    state.sessionCreationTask = Task { old }
    state.handleBackendSegments([segment("early", text: "already buffered")])
    let words = "only keep one copy of this long synthetic sentence when both channels hear it"
    for isUser in [true, false] {
      let decoder = LocalTranscriptionService(
        isUser: isUser, transcribeWindow: { _ in .init(text: words, confidence: 1, rtfx: 1) },
        onSegments: { _ in XCTFail("retired decoder wrote to live state") })
      if isUser { state.localMicService = decoder } else { state.localSystemService = decoder }
      decoder.appendAudio([Int16](repeating: 1600, count: 16000).withUnsafeBufferPointer { Data(buffer: $0) })
    }
    let finalWrite = await state.stopCaptureForSleep()
    await finalWrite?.value
    let saved = try await storage.getSegments(sessionId: old)
    XCTAssertEqual(saved.map(\.text), ["already buffered", words])
    XCTAssertEqual(saved.last?.speaker, 1)
    XCTAssertNil(state.currentSessionId)
    XCTAssertNil(state.sessionCreationTask)
    let queued = try await storage.getSession(id: old)
    XCTAssertEqual(queued?.status, .pendingUpload)
  }

  func testSleepRefusesDifferentAccountOrAttemptAndNeverReopensFinishedRow() async throws {
    let storage = TranscriptionStorage.shared
    let id = try await storage.startSession(
      source: "desktop", finalizationStrategy: .localSegments, captureAttemptId: "first")
    let word = segment("tail", text: "old words")
    for (owner, attempt) in [(testUserId, "other"), ("another-account", "first")] {
      try await storage.finishSession(
        id: id, reason: .systemSleep, stopTail: .init(owner: owner, attempt: attempt, segments: [word]))
    }
    let untouched = try await storage.getSession(id: id)
    XCTAssertEqual(untouched?.status, .recording)
    try await storage.finishSession(id: id, reason: .userStop)
    try await storage.finishSession(
      id: id, reason: .systemSleep, stopTail: .init(owner: testUserId, attempt: "first", segments: [word]))
    let rows = try await storage.getSegments(sessionId: id)
    let finished = try await storage.getSession(id: id)
    XCTAssertTrue(rows.isEmpty)
    XCTAssertEqual(finished?.finalizationReason, .userStop)
  }

  func testSleepAdoptsDelayedCloudRowWithoutRebindingItAfterWake() async throws {
    let state = AppState()
    state.servicesCoordinator.removeLifecycleObservers()
    state.notificationHealthTimer?.invalidate()
    state.sttSession.activeMode = .cloud
    state.isTranscribing = true
    state.captureAttempt = CaptureAttemptOutcomeState(mode: "always", intent: .auto)
    let generation = state.recordingGeneration
    let storage = TranscriptionStorage.shared
    let old = try await storage.startSession(
      source: "desktop", clientConversationId: "old", finalizationStrategy: .cloudReconcile,
      captureAttemptId: state.captureAttempt?.attemptId)
    state.currentClientConversationId = "old"
    state.bindActiveSessionToBackendConversation("old")
    let (gate, release) = AsyncStream<Void>.makeStream()
    defer { release.finish() }
    let creating = Task<Int64?, Never> {
      for await _ in gate {}
      XCTAssertFalse(state.bindCreatedSession(old, recordingGeneration: generation))
      return old
    }
    state.sessionCreationTask = creating
    state.handleBackendSegments([
      .init(
        id: "early", text: "before sleep", speaker: "SPEAKER_00", speaker_id: 0,
        is_user: true, person_id: nil, start: 0, end: 1,
        translations: [.init(lang: "fr", text: "avant")])
    ])
    let write = await state.stopCaptureForSleep()
    XCTAssertFalse(state.isTranscribing)
    XCTAssertNotEqual(state.recordingGeneration, generation)
    XCTAssertNil(state.sessionCreationTask)
    XCTAssertTrue(state.pendingSegmentsBeforeSession.isEmpty)

    let next = try await sleepRecording(state)
    let nextAttempt = state.captureAttempt?.attemptId
    state.handleBackendSegments([segment("wake", text: "after wake")])
    release.finish()
    _ = await creating.value
    await write?.value
    await state.flushTranscriptPersistence()
    let saved = try await storage.getSegments(sessionId: old)
    XCTAssertEqual(saved.map(\.text), ["before sleep"])
    XCTAssertTrue(saved.first?.translationsJson?.contains("avant") == true)
    let queued = try await storage.getSession(id: old)
    XCTAssertEqual(queued?.status, .pendingUpload)
    XCTAssertEqual(queued?.finalizationReason, .systemSleep)
    XCTAssertEqual(queued?.finalizationStrategy, .cloudReconcile)
    XCTAssertEqual(queued?.backendId, "old")
    XCTAssertNil(queued?.finalizationStartedAt)
    let after = try await storage.getSegments(sessionId: next)
    XCTAssertEqual(after.map(\.text), ["after wake"])
    XCTAssertEqual(state.currentSessionId, next)
    XCTAssertEqual(state.captureAttempt?.attemptId, nextAttempt)
    XCTAssertEqual(state.speakerSegments.map(\.text), ["after wake"])
  }

  func testSleepCloudStopWaitsForItsOwnWritesBeforeQueuingReconciliation() async throws {
    let state = AppState()
    state.servicesCoordinator.removeLifecycleObservers()
    state.notificationHealthTimer?.invalidate()
    state.sttSession.activeMode = .cloud
    state.isTranscribing = true
    state.captureAttempt = CaptureAttemptOutcomeState(mode: "always", intent: .auto)
    let storage = TranscriptionStorage.shared
    let id = try await storage.startSession(
      source: "desktop", finalizationStrategy: .cloudReconcile, captureAttemptId: state.captureAttempt?.attemptId)
    state.currentSessionId = id
    let (gate, release) = AsyncStream<Void>.makeStream()
    defer { release.finish() }
    state.transcriptPersistenceTail = Task { for await _ in gate {} }
    state.handleBackendSegments([segment("last", text: "last words")])
    let write = await state.stopCaptureForSleep()
    try await TranscriptionRetryService.shared.recoverAbandonedRecordingSessions(
      activeSessionId: nil, createdOnOrAfter: Date().addingTimeInterval(-60), now: Date().addingTimeInterval(601))
    let waiting = try await storage.getSession(id: id)
    XCTAssertEqual(waiting?.status, .recording)
    XCTAssertNil(state.currentSessionId)
    let next = try await sleepRecording(state)
    release.finish()
    await write?.value
    await state.flushTranscriptPersistence()
    let queued = try await storage.getSession(id: id)
    let words = try await storage.getSegments(sessionId: id)
    XCTAssertEqual(words.map(\.text), ["last words"])
    XCTAssertEqual(queued?.status, .pendingUpload)
    XCTAssertEqual(queued?.finalizationReason, .systemSleep)
    XCTAssertEqual(state.currentSessionId, next)
    XCTAssertTrue(state.isTranscribing)
  }

  func testOfflineStartSavesHeldWordsOnlyToTheStoppedAttempt() async throws {
    let storage = TranscriptionStorage.shared
    let id = try await storage.startSession(
      source: "desktop", clientConversationId: "first", finalizationStrategy: .cloudReconcile,
      captureAttemptId: "attempt")
    let decoder = LocalTranscriptionService(
      transcribeWindow: { _ in .init(text: "opening words", confidence: 1, rtfx: 1) })
    decoder.start(onSegments: { _ in XCTFail("must not update the live transcript") })
    decoder.appendAudio([Int16](repeating: 1600, count: 16000).withUnsafeBufferPointer { Data(buffer: $0) })
    let words = await decoder.retireForStop(waitForModel: true).value
    for (owner, attempt, client) in [
      ("other", "attempt", "first"), (testUserId, "new", "first"), (testUserId, "attempt", "second"),
    ] {
      try await storage.finishSession(
        id: id, reason: .userStop,
        stopTail: .init(owner: owner, attempt: attempt, segments: words, source: .offlineStart(clientId: client)))
    }
    let untouched = try await storage.getSession(id: id)
    XCTAssertEqual(untouched?.status, .recording)
    try await storage.finishSession(
      id: id, reason: .userStop,
      stopTail: .init(
        owner: testUserId, attempt: "attempt", segments: words, source: .offlineStart(clientId: "first")))
    let saved = try await storage.getSession(id: id)
    let segments = try await storage.getSegments(sessionId: id)
    XCTAssertEqual(saved?.status, .pendingUpload)
    XCTAssertEqual(saved?.finalizationStrategy, .localSegments)
    XCTAssertEqual(segments.map(\.text), ["opening words"])
  }

  func testSleepCannotWriteCloudWordsToDifferentConversationOrAttempt() async throws {
    let storage = TranscriptionStorage.shared
    let id = try await storage.startSession(
      source: "desktop", clientConversationId: "first", finalizationStrategy: .cloudReconcile,
      captureAttemptId: "attempt")
    let word = segment("a", text: "old words")
    for (owner, attempt, client, backend) in [
      ("other", "attempt", "first", "first"),
      (testUserId, "new", "first", "first"),
      (testUserId, "attempt", "second", "second"),
      (testUserId, "attempt", "first", "another"),
    ] {
      try await storage.finishSession(
        id: id, reason: .systemSleep,
        stopTail: .init(
          owner: owner, attempt: attempt, segments: [word],
          source: .cloud(clientId: client, backendId: backend)))
    }
    try await storage.finishSession(
      id: id, reason: .systemSleep, stopTail: .init(owner: testUserId, attempt: "attempt", segments: [word]))
    let row = try await storage.getSession(id: id)
    let words = try await storage.getSegments(sessionId: id)
    XCTAssertEqual(row?.status, .recording)
    XCTAssertNil(row?.backendId)
    XCTAssertTrue(words.isEmpty)
  }

  func testSleepUpdatesBufferedCloudSegmentWithoutLosingItsTranslation() async throws {
    let storage = TranscriptionStorage.shared
    let id = try await storage.startSession(
      source: "desktop", clientConversationId: "first", finalizationStrategy: .cloudReconcile,
      captureAttemptId: "attempt")
    let translations = #"[{"lang":"fr","text":"avant"}]"#
    _ = try await storage.upsertSegment(
      sessionId: id, backendSegmentId: "same", speaker: 0, text: "partial", startTime: 0, endTime: 1,
      speakerLabel: "original", translationsJson: translations)
    let update = TranscriptionService.BackendSegment(
      id: "same", text: "final", speaker: nil, speaker_id: 0, is_user: true, person_id: nil, start: 0, end: 2,
      translations: nil)
    try await storage.finishSession(
      id: id, reason: .systemSleep,
      stopTail: .init(
        owner: testUserId, attempt: "attempt", segments: [update],
        source: .cloud(clientId: "first", backendId: "first")))
    let saved = try await storage.getSegments(sessionId: id)
    XCTAssertEqual(saved.map(\.text), ["final"])
    XCTAssertEqual(saved.first?.speakerLabel, "original")
    XCTAssertEqual(saved.first?.translationsJson, translations)
  }

  func testSleepLeavesCloudConversationForReconciliation() async throws {
    let state = AppState()
    state.servicesCoordinator.removeLifecycleObservers()
    state.notificationHealthTimer?.invalidate()
    state.sttSession.activeMode = .cloud
    state.isTranscribing = true
    let storage = TranscriptionStorage.shared
    state.captureAttempt = CaptureAttemptOutcomeState(mode: "always", intent: .auto)
    let id = try await storage.startSession(
      source: "desktop", finalizationStrategy: .cloudReconcile, captureAttemptId: state.captureAttempt?.attemptId)
    state.currentSessionId = id
    let write = await state.stopCaptureForSleep()
    await write?.value
    let queued = try await storage.getSession(id: id)
    XCTAssertEqual(queued?.status, .pendingUpload)
    XCTAssertEqual(queued?.finalizationStrategy, .cloudReconcile)
    XCTAssertEqual(queued?.finalizationReason, .systemSleep)
    XCTAssertNil(queued?.finalizationStartedAt)
    XCTAssertFalse(state.isTranscribing)
  }

  private func sleepRecording(_ state: AppState) async throws -> Int64 {
    state.recordingGeneration &+= 1
    state.sttSession.activeMode = .local
    state.isTranscribing = true
    state.recordingStartTime = Date()
    state.captureAttempt = CaptureAttemptOutcomeState(mode: "always", intent: .auto)
    let id = try await TranscriptionStorage.shared.startSession(
      source: "desktop", finalizationStrategy: .localSegments, captureAttemptId: state.captureAttempt?.attemptId)
    state.currentSessionId = id
    return id
  }

  private func holdSleepDecoder(_ state: AppState, started: XCTestExpectation? = nil) -> AsyncStream<Void>.Continuation
  {
    let (gate, release) = AsyncStream<Void>.makeStream()
    let service = LocalTranscriptionService(
      transcribeWindow: { _ in
        started?.fulfill()
        for await _ in gate { break }
        return .init(text: "last words", confidence: 1, rtfx: 1)
      }, onSegments: { [weak state] segments in state?.handleBackendSegments(segments) })
    state.localMicService = service
    service.appendAudio([Int16](repeating: 1600, count: 16000).withUnsafeBufferPointer { Data(buffer: $0) })
    return release
  }

  // MARK: - Signing out while recording on the device

  func testSignOutSavesTheLastWordsBeforeTheAccountChanges() async throws {
    let state = AppState()
    state.servicesCoordinator.removeLifecycleObservers()
    state.notificationHealthTimer?.invalidate()
    let id = try await sleepRecording(state)
    holdSleepDecoder(state).finish()
    let saved = SavedWords()

    let signedOut = try await signOut { await saved.read(session: id) }

    XCTAssertTrue(signedOut)
    XCTAssertFalse(state.isTranscribing)
    let words = await saved.words
    XCTAssertEqual(words, ["last words"], "saved while the account's own database is still open")
  }

  func testSignOutWaitsForAStopThatIsAlreadyRunning() async throws {
    let state = AppState()
    state.servicesCoordinator.removeLifecycleObservers()
    state.notificationHealthTimer?.invalidate()
    let id = try await sleepRecording(state)
    let started = expectation(description: "the first stop is recognizing the last words")
    let release = holdSleepDecoder(state, started: started)
    _ = try XCTUnwrap(state.stopTranscription())
    _ = state.stopTranscription()
    await fulfillment(of: [started], timeout: 4)
    let saved = SavedWords()
    Task {
      // omi-test-quality: wall-clock-wait -- the recognizer finishes while sign-out is waiting
      try? await Task.sleep(for: .seconds(1))
      release.finish()
    }

    let signedOut = try await signOut { await saved.read(session: id) }

    XCTAssertTrue(signedOut)
    let words = await saved.words
    XCTAssertEqual(words, ["last words"])
  }

  #if DEBUG
    func testSignOutWaitsForTheSpeechModelToLoad() async throws {
      let state = AppState()
      state.servicesCoordinator.removeLifecycleObservers()
      state.notificationHealthTimer?.invalidate()
      let id = try await sleepRecording(state)
      let service = LocalTranscriptionService(onSegments: { _ in })
      state.localMicService = service
      service.appendAudio([Int16](repeating: 1600, count: 16000).withUnsafeBufferPointer { Data(buffer: $0) })
      service.loadModelForTesting {
        // omi-test-quality: wall-clock-wait -- the model becomes ready while sign-out is waiting
        try? await Task.sleep(for: .seconds(1))
        return { _ in .init(text: "last words", confidence: 1, rtfx: 1) }
      }
      let saved = SavedWords()

      let signedOut = try await signOut { await saved.read(session: id) }

      XCTAssertTrue(signedOut)
      let words = await saved.words
      XCTAssertEqual(words, ["last words"])
    }
  #endif

  func testAStuckRecognizerDoesNotBlockSignOut() async throws {
    let state = AppState()
    state.servicesCoordinator.removeLifecycleObservers()
    state.notificationHealthTimer?.invalidate()
    _ = try await sleepRecording(state)
    let release = holdSleepDecoder(state)
    defer { release.finish() }

    let signedOut = try await signOut {}

    XCTAssertTrue(signedOut)
    XCTAssertNil(state.captureAttempt, "nothing of the recording is left for the next account")
  }

  private actor SavedWords {
    private(set) var words: [String]?
    func read(session: Int64) async {
      words = try? await TranscriptionStorage.shared.getSegments(sessionId: session).map(\.text)
    }
  }

  private func signOut(asTheAccountChanges: @escaping @Sendable () async -> Void) async throws -> Bool {
    let auth = AuthService()
    auth.tokenStorageHooks = AuthService.TokenStorageHooks(
      usesKeychainTokenStorage: { false },
      allowsUserDefaultsFallback: { true },
      readKeychainString: { _, _ in nil },
      writeKeychainString: { _, _, _ in true },
      deleteKeychainString: { _, _ in },
      recordsFallbackTelemetry: false)
    return try await auth.commitSignedOutSession(
      attempt: auth.beginSessionAttempt(), phase: .signedOut,
      prepareLocalStorageTransition: { _, _ in await asTheAccountChanges() })
  }

  func testSleepProtectsEmptyAndPartialSessionsFromAbandonedSweep() async throws {
    let state = AppState()
    state.servicesCoordinator.removeLifecycleObservers()
    state.notificationHealthTimer?.invalidate()
    let storage = TranscriptionStorage.shared
    let launch = Date().addingTimeInterval(-1)
    let empty = try await sleepRecording(state)
    let firstID = try XCTUnwrap(state.captureAttempt?.attemptId)
    let releaseEmpty = holdSleepDecoder(state)
    defer { releaseEmpty.finish() }
    let first = await state.stopCaptureForSleep()
    let partial = try await sleepRecording(state)
    let secondID = try XCTUnwrap(state.captureAttempt?.attemptId)
    state.handleBackendSegments([segment("early", text: "first words")])
    await state.flushTranscriptPersistence()
    // Make the persisted one-second segment valid before the real recovery clock.
    let pool = try await storage.ensureInitialized()
    try await pool.write { database in
      try database.execute(
        sql: "UPDATE transcription_sessions SET startedAt = ? WHERE id = ?",
        arguments: [Date().addingTimeInterval(-5), partial])
    }
    let releasePartial = holdSleepDecoder(state)
    defer { releasePartial.finish() }
    let second = await state.stopCaptureForSleep()
    XCTAssertTrue(AppState.pendingCaptureStops.isSuperset(of: [firstID, secondID]))
    try await TranscriptionRetryService.shared.recoverAbandonedRecordingSessions(
      activeSessionId: nil, createdOnOrAfter: launch, now: Date().addingTimeInterval(601))
    let emptyBefore = try await storage.getSession(id: empty)
    let partialBefore = try await storage.getSession(id: partial)
    XCTAssertEqual(emptyBefore?.status, .recording)
    XCTAssertEqual(partialBefore?.status, .recording)
    releaseEmpty.finish()
    await first?.value
    XCTAssertFalse(AppState.pendingCaptureStops.contains(firstID))
    XCTAssertTrue(AppState.pendingCaptureStops.contains(secondID))
    try await TranscriptionRetryService.shared.recoverAbandonedRecordingSessions(
      activeSessionId: nil, createdOnOrAfter: launch, now: Date().addingTimeInterval(602))
    releasePartial.finish()
    await second?.value
    XCTAssertFalse(AppState.pendingCaptureStops.contains(secondID))
    let emptyRows = try await storage.getSegments(sessionId: empty)
    let partialRows = try await storage.getSegments(sessionId: partial)
    XCTAssertEqual(emptyRows.map(\.text), ["last words"])
    XCTAssertEqual(partialRows.map(\.text), ["first words", "last words"])
    for id in [empty, partial] {
      let row = try await storage.getSession(id: id)
      XCTAssertEqual(row?.finalizationReason, .systemSleep)
    }
  }

  func testSleepDuringMeetingRotationNeverFinishesTheNewSystemDecoder() async throws {
    let state = AppState()
    state.servicesCoordinator.removeLifecycleObservers()
    state.notificationHealthTimer?.invalidate()
    let old = try await sleepRecording(state)
    state.currentConversationRole = .meeting
    let started = expectation(description: "rotation started to drain the mic")
    let release = holdSleepDecoder(state, started: started)
    defer { release.finish() }
    let rotation = Task { await state.handleMeetingObservation(active: false) }
    await fulfillment(of: [started], timeout: 4)
    let sleep = await state.stopCaptureForSleep()
    let next = try await sleepRecording(state)
    state.conversationRotationInFlight = true
    state.meetingBoundaryInProgress = true
    let system = LocalTranscriptionService(
      isUser: false, transcribeWindow: { _ in .init(text: "new sound", confidence: 1, rtfx: 1) },
      onSegments: { [weak state] segments in state?.handleBackendSegments(segments) })
    state.localSystemService = system
    // omi-test-quality: wall-clock-wait -- hold the real decoder beyond the former five-second drain timeout
    try await Task.sleep(for: .milliseconds(5300))
    let waiting = try await TranscriptionStorage.shared.getSession(id: old)
    XCTAssertEqual(waiting?.status, .recording)
    release.finish()
    await rotation.value
    await sleep?.value
    system.appendAudio([Int16](repeating: 1600, count: 16000).withUnsafeBufferPointer { Data(buffer: $0) })
    await system.finish()
    await state.flushTranscriptPersistence()
    XCTAssertTrue(state.conversationRotationInFlight)
    XCTAssertTrue(state.meetingBoundaryInProgress)
    XCTAssertTrue(state.isTranscribing)
    XCTAssertEqual(state.currentSessionId, next)
    let before = try await TranscriptionStorage.shared.getSegments(sessionId: old)
    let after = try await TranscriptionStorage.shared.getSegments(sessionId: next)
    XCTAssertEqual(before.map(\.text), ["last words"])
    XCTAssertEqual(after.map(\.text), ["new sound"])
  }

  func testSleepWinsBeforeQueuedLocalStopRuns() async throws {
    let state = AppState()
    state.servicesCoordinator.removeLifecycleObservers()
    state.notificationHealthTimer?.invalidate()
    let old = try await sleepRecording(state)
    let release = holdSleepDecoder(state)
    defer { release.finish() }
    let stop = state.stopTranscription()
    let sleep = await state.stopCaptureForSleep()
    let next = try await sleepRecording(state)
    release.finish()
    await stop?.value
    await sleep?.value
    XCTAssertTrue(state.isTranscribing)
    XCTAssertEqual(state.currentSessionId, next)
    let rows = try await TranscriptionStorage.shared.getSegments(sessionId: old)
    XCTAssertEqual(rows.map(\.text), ["last words"])
    let newRow = try await TranscriptionStorage.shared.getSession(id: next)
    XCTAssertEqual(newRow?.status, .recording)
  }

  // MARK: - An ordinary local stop followed by an immediate restart

  func testFastRestartKeepsOldDecoderTailWithTheStoppedSession() async throws {
    try await verifyFastRestart(reason: .userStop, unbound: false)
  }

  func testFastRestartAdoptsTheOldUnboundSessionWhenRecordingIsToggled() async throws {
    try await verifyFastRestart(reason: .recordingDisabled, unbound: true)
  }

  private func verifyFastRestart(reason: TranscriptionFinalizationReason, unbound: Bool) async throws {
    let state = AppState()
    state.servicesCoordinator.removeLifecycleObservers()
    state.notificationHealthTimer?.invalidate()
    let storage = TranscriptionStorage.shared
    let old = try await sleepRecording(state)
    if unbound {
      state.currentSessionId = nil
      state.sessionCreationTask = Task { old }
    }
    state.handleBackendSegments([segment("opening", text: "old opening")])
    let started = expectation(description: "local stop reached decoder")
    let release = holdSleepDecoder(state, started: started)
    defer { release.finish() }
    let stopped = try XCTUnwrap(state.stopTranscription(finalizationReason: reason))
    await fulfillment(of: [started], timeout: 4)
    XCTAssertFalse(state.isTranscribing, "a second start is now allowed")

    // Model startTranscription's reset and async bind without opening an audio device.
    state.speakerSegments = []
    state.pendingSegmentsBeforeSession = []
    state.totalWordCount = 0
    state.totalSegmentCount = 0
    XCTAssertNil(state.currentSessionId, "new audio must not bind to the old row before its own session is ready")
    let next = try await sleepRecording(state)
    let nextAttempt = state.captureAttempt?.attemptId
    if unbound { state.currentSessionId = nil }
    state.handleBackendSegments([segment("restart", text: "new opening")])
    release.finish()
    await stopped.value
    if unbound {
      XCTAssertNil(state.currentSessionId)
      XCTAssertEqual(state.pendingSegmentsBeforeSession.map(\.text), ["new opening"])
      XCTAssertTrue(state.bindCreatedSession(next, recordingGeneration: state.recordingGeneration))
    }
    await state.flushTranscriptPersistence()

    let before = try await storage.getSegments(sessionId: old)
    let after = try await storage.getSegments(sessionId: next)
    XCTAssertEqual(before.map(\.text), ["old opening", "last words"])
    XCTAssertEqual(after.map(\.text), ["new opening"])
    XCTAssertEqual(state.speakerSegments.map(\.text), ["new opening"])
    XCTAssertEqual(state.currentSessionId, next)
    XCTAssertEqual(state.captureAttempt?.attemptId, nextAttempt)
    XCTAssertTrue(state.isTranscribing)
    let stoppedRow = try await storage.getSession(id: old)
    XCTAssertEqual(stoppedRow?.status, .pendingUpload)
    XCTAssertEqual(stoppedRow?.finalizationReason, reason)
    let restarted = try await storage.getSession(id: next)
    XCTAssertEqual(restarted?.status, .recording)
  }

  #if DEBUG
    func testStopSystemModelReadyDuringMicDrain() async throws {
      try await verifySystemModelAtStop(restart: false, readyAtStop: false)
    }

    func testFastRestartSystemModelReadyDuringMicDrain() async throws {
      try await verifySystemModelAtStop(restart: true, readyAtStop: false)
    }

    func testStopSystemModelReadyAtStopEmitsOnce() async throws {
      try await verifySystemModelAtStop(restart: false, readyAtStop: true)
    }

    private func verifySystemModelAtStop(restart: Bool, readyAtStop: Bool) async throws {
      let state = AppState()
      state.servicesCoordinator.removeLifecycleObservers()
      state.notificationHealthTimer?.invalidate()
      let storage = TranscriptionStorage.shared
      let old = try await sleepRecording(state)
      let started = expectation(description: "mic drain started")
      let release = holdSleepDecoder(state, started: started)
      defer { release.finish() }
      let decode: LocalTranscriptionService.WindowTranscriber = { _ in
        .init(text: "system sound", confidence: 1, rtfx: 1)
      }
      let system = LocalTranscriptionService(
        isUser: false, transcribeWindow: readyAtStop ? decode : nil,
        onSegments: { _ in XCTFail("retired system decoder reached the live transcript") })
      state.localSystemService = system
      system.appendAudio([Int16](repeating: 1600, count: 16000).withUnsafeBufferPointer { Data(buffer: $0) })
      let reloaded = restart ? nil : expectation(forNotification: .conversationsPageDidLoad, object: nil)
      let stopped = try XCTUnwrap(state.stopTranscription())
      await fulfillment(of: [started], timeout: 4)
      // Join the initial system drain before allowing its model to become ready.
      await system.finish()
      var next: Int64?
      if restart {
        next = try await sleepRecording(state)
        state.handleBackendSegments([segment("restart", text: "new opening")])
      }
      if !readyAtStop { system.installTranscriberForTesting(decode) }
      release.finish()
      await stopped.value
      await state.flushTranscriptPersistence()
      let saved = try await storage.getSegments(sessionId: old)
      XCTAssertEqual(saved.map(\.text), ["last words", "system sound"])
      XCTAssertEqual(saved.map(\.speaker), [0, 1])
      if let next {
        let after = try await storage.getSegments(sessionId: next)
        XCTAssertEqual(after.map(\.text), ["new opening"])
        XCTAssertEqual(state.currentSessionId, next)
        XCTAssertTrue(state.isTranscribing)
      } else if let reloaded {
        await fulfillment(of: [reloaded], timeout: 30)
        XCTAssertFalse(state.isTranscribing)
      }
    }
  #endif

  // MARK: - Failed finish on stop

  func testFinishStoppedSessionRetriesTransientFailures() async {
    let attempts = FinishAttempts()
    var pauses: [Int] = []

    let finished = await AppState.finishStoppedSession(
      id: 7, reason: .userStop, finishedAt: nil,
      finish: { _, _, _ in
        if await attempts.record() < 3 { throw TransientDBError() }
      },
      pause: { pauses.append($0) })

    XCTAssertTrue(finished)
    let count = await attempts.count
    XCTAssertEqual(count, 3)
    XCTAssertEqual(pauses, [1, 2])
  }

  func testFinishStoppedSessionGivesUpAfterBoundedAttemptsAndOnMissingRow() async {
    let attempts = FinishAttempts()
    let exhausted = await AppState.finishStoppedSession(
      id: 7, reason: .userStop, finishedAt: nil,
      finish: { _, _, _ in
        _ = await attempts.record()
        throw TransientDBError()
      },
      pause: { _ in })
    XCTAssertFalse(exhausted)
    let exhaustedCount = await attempts.count
    XCTAssertEqual(exhaustedCount, 3)

    let missing = FinishAttempts()
    let vanished = await AppState.finishStoppedSession(
      id: 7, reason: .userStop, finishedAt: nil,
      finish: { _, _, _ in
        _ = await missing.record()
        throw TranscriptionStorageError.sessionNotFound
      },
      pause: { _ in })
    XCTAssertFalse(vanished)
    let missingCount = await missing.count
    XCTAssertEqual(missingCount, 1, "a deleted row is not retried")
  }

  // MARK: - Abandoned `recording` rows

  func testAbandonedRecordingSweepRecoversStaleRowsButNeverTheActiveSession() async throws {
    // Whole seconds: the store round-trips dates at millisecond precision.
    let now = Date(timeIntervalSince1970: floor(Date().timeIntervalSince1970))
    let launch = now.addingTimeInterval(-3_600)
    let stale = now.addingTimeInterval(-20 * 60)

    let stuck = try await TranscriptionStorage.shared.startSession(
      source: "desktop", finalizationStrategy: .localSegments)
    let active = try await TranscriptionStorage.shared.startSession(
      source: "desktop", finalizationStrategy: .localSegments)
    let empty = try await TranscriptionStorage.shared.startSession(
      source: "desktop", finalizationStrategy: .localSegments)
    let previousLaunch = try await TranscriptionStorage.shared.startSession(
      source: "desktop", finalizationStrategy: .localSegments)
    let fresh = try await TranscriptionStorage.shared.startSession(
      source: "desktop", finalizationStrategy: .localSegments)
    for id in [stuck, active, previousLaunch, fresh] {
      try await TranscriptionStorage.shared.appendSegment(
        sessionId: id, speaker: 0, text: "captured", startTime: 0, endTime: 45)
    }
    let pool = try await TranscriptionStorage.shared.ensureInitialized()
    try await pool.write { database in
      try database.execute(
        sql: """
          UPDATE transcription_sessions SET startedAt = ?, createdAt = ?, updatedAt = ?
          WHERE id IN (?, ?, ?)
          """,
        arguments: [stale, stale, stale, stuck, active, empty])
      try database.execute(
        sql: "UPDATE transcription_segments SET createdAt = ? WHERE sessionId IN (?, ?)",
        arguments: [stale, stuck, active])
      let beforeLaunch = launch.addingTimeInterval(-60)
      try database.execute(
        sql: "UPDATE transcription_sessions SET startedAt = ?, createdAt = ?, updatedAt = ? WHERE id = ?",
        arguments: [beforeLaunch, beforeLaunch, beforeLaunch, previousLaunch])
      try database.execute(
        sql: "UPDATE transcription_segments SET createdAt = ? WHERE sessionId = ?",
        arguments: [beforeLaunch, previousLaunch])
    }

    try await TranscriptionRetryService.shared.recoverAbandonedRecordingSessions(
      activeSessionId: active, createdOnOrAfter: launch)

    let recovered = try await TranscriptionStorage.shared.getSession(id: stuck)
    XCTAssertEqual(recovered?.status, .pendingUpload)
    XCTAssertEqual(recovered?.finalizationReason, .crashRecovery)
    XCTAssertEqual(recovered?.finishedAt, stale.addingTimeInterval(45), "the end comes from captured evidence")
    let emptyRow = try await TranscriptionStorage.shared.getSession(id: empty)
    XCTAssertNil(emptyRow, "an empty abandoned row is deleted like an empty crashed one")
    let activeRow = try await TranscriptionStorage.shared.getSession(id: active)
    XCTAssertEqual(activeRow?.status, .recording, "the live session is never finalized")
    let previousLaunchRow = try await TranscriptionStorage.shared.getSession(id: previousLaunch)
    XCTAssertEqual(previousLaunchRow?.status, .recording, "earlier launches' rows belong to launch recovery")
    let freshRow = try await TranscriptionStorage.shared.getSession(id: fresh)
    XCTAssertEqual(freshRow?.status, .recording, "a row active inside the window may still be finishing")
  }

  private func segment(_ id: String, text: String) -> TranscriptionService.BackendSegment {
    TranscriptionService.BackendSegment(
      id: id, text: text, speaker: "SPEAKER_00", speaker_id: 0,
      is_user: true, person_id: nil, start: 0, end: 1, translations: nil)
  }
}
