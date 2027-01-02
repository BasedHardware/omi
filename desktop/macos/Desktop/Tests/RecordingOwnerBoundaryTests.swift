import Foundation
import GRDB
import XCTest

@testable import Omi_Computer

/// A one-way gate: `wait()` suspends until `open()`.
private actor Gate {
  private var isOpen = false
  private var waiters: [CheckedContinuation<Void, Never>] = []

  func wait() async {
    if isOpen { return }
    await withCheckedContinuation { waiters.append($0) }
  }

  func open() {
    isOpen = true
    for waiter in waiters { waiter.resume() }
    waiters = []
  }
}

/// Requests a live note the way a backed-off retry does: once held open by the
/// test, it asks the real client again in the scope the request started in.
private final class HeldNoteGenerator: LiveNoteGenerating {
  struct Retry: @unchecked Sendable {
    let scopeOwner: String?
    let error: (any Error)?
  }

  let gate = Gate()
  let retry: Task<Retry, Never>
  private let started: @Sendable () -> Void
  private let finish: AsyncStream<Retry>.Continuation

  init(started: @escaping @Sendable () -> Void) {
    let (results, finish) = AsyncStream<Retry>.makeStream()
    self.started = started
    self.finish = finish
    retry = Task {
      for await result in results { return result }
      return Retry(scopeOwner: nil, error: nil)
    }
  }

  func generateNote(prompt: String, systemPrompt: String) async throws -> String {
    started()
    await gate.wait()
    let owner = RecordingOwnerScope.authorization?.ownerID
    do {
      let text = try await GeminiClient(model: "gemini-2.5-flash", lane: .liveNotes, workload: .extraction)
        .sendTextRequest(prompt: prompt, systemPrompt: systemPrompt)
      finish.yield(Retry(scopeOwner: owner, error: nil))
      return text
    } catch {
      finish.yield(Retry(scopeOwner: owner, error: error))
      throw error
    }
  }
}

/// Scripted `/v1/conversations/from-segments`. Uploads can be held so a test can
/// change the account while one is in flight; every other path is a 404.
private final class UploadStub: URLProtocol {
  private static let lock = NSLock()
  private nonisolated(unsafe) static var uploads = 0
  private nonisolated(unsafe) static var bodies: [String] = []
  private nonisolated(unsafe) static var isHolding = false
  private nonisolated(unsafe) static var held: [() -> Void] = []
  private nonisolated(unsafe) static var onUpload: (@Sendable () -> Void)?

  static var uploadCount: Int { lock.withLock { uploads } }
  static var uploadedBodies: [String] { lock.withLock { bodies } }

  static func reset() {
    lock.withLock {
      uploads = 0
      bodies = []
      isHolding = false
      held = []
      onUpload = nil
    }
  }

  static func hold(onUpload: @escaping @Sendable () -> Void) {
    lock.withLock {
      isHolding = true
      self.onUpload = onUpload
    }
  }

  static func release() {
    let pending = lock.withLock { () -> [() -> Void] in
      isHolding = false
      defer { held = [] }
      return held
    }
    for accept in pending { accept() }
  }

  override class func canInit(with request: URLRequest) -> Bool { true }
  override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

  override func startLoading() {
    guard request.url?.path == "/v1/conversations/from-segments" else {
      respond(statusCode: 404, body: #"{"detail":"not found"}"#)
      return
    }
    let body = request.httpBodyStream.map(Self.text(of:)) ?? ""
    let (isHeld, notify) = Self.lock.withLock { () -> (Bool, (@Sendable () -> Void)?) in
      Self.uploads += 1
      Self.bodies.append(body)
      if Self.isHolding { Self.held.append { self.accept() } }
      return (Self.isHolding, Self.onUpload)
    }
    notify?()
    if !isHeld { accept() }
  }

  override func stopLoading() {}

  private static func text(of stream: InputStream) -> String {
    stream.open()
    defer { stream.close() }
    var data = Data()
    var buffer = [UInt8](repeating: 0, count: 4096)
    while case let count = stream.read(&buffer, maxLength: buffer.count), count > 0 {
      data.append(buffer, count: count)
    }
    return String(decoding: data, as: UTF8.self)
  }

  private func accept() {
    respond(statusCode: 200, body: #"{"id":"backend-row","status":"processing","discarded":false}"#)
  }

  private func respond(statusCode: Int, body: String) {
    guard let url = request.url,
      let response = HTTPURLResponse(url: url, statusCode: statusCode, httpVersion: nil, headerFields: nil)
    else { return }
    client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
    client?.urlProtocol(self, didLoad: Data(body.utf8))
    client?.urlProtocolDidFinishLoading(self)
  }
}

/// A recording belongs to the account it was started for: an account change ends
/// it in that account's own database, and whatever still runs for it ends too.
@MainActor
final class RecordingOwnerBoundaryTests: XCTestCase {
  private let fixture = RuntimeOwnerAuthorityTestFixture()
  private var ownerA = ""
  private var ownerB = ""
  private lazy var state = AppState()
  private var client = APIClient()

  override func setUp() async throws {
    // Rows of this test belong to this launch, also when it runs alone.
    _ = CaptureLaunchContext.launchedAt
    ownerA = "recording-owner-a-\(UUID().uuidString)"
    ownerB = "recording-owner-b-\(UUID().uuidString)"
    UploadStub.reset()
    setenv("OMI_PYTHON_API_URL", "https://recording-owner.test/", 1)
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [UploadStub.self]
    client = APIClient(session: URLSession(configuration: config))
    await client.setTestAuthHeader("Bearer test-token")
    await ConversationFinalizationService.shared.setAPIClientForTesting(client)
    await ConversationFinalizationService.shared.setLocalProjectionHooksForTesting(
      LocalProjectionTestHooks(
        flagEnabled: false, entitlement: .planGated, thermalState: .nominal, summarizer: nil))
    state.servicesCoordinator.removeLifecycleObservers()
    state.notificationHealthTimer?.invalidate()
    try await changeOwner(to: ownerA)
  }

  override func tearDown() async throws {
    UploadStub.release()
    await state.waitForStopWrites()
    LiveNotesMonitor.shared.endSession()
    await ConversationFinalizationService.shared.setLocalProjectionHooksForTesting(nil)
    await ConversationFinalizationService.shared.setAPIClientForTesting(nil)
    unsetenv("OMI_PYTHON_API_URL")
    await RewindDatabase.shared.close()
    await fixture.restore()
    RuntimeOwnerAuthorityTestFixture.clearAccountSettings()
    RewindDatabase.currentUserId = nil
    for owner in [ownerA, ownerB] {
      try? FileManager.default.removeItem(at: RewindStorageTestIsolation.userDirectory(for: owner))
    }
  }

  // MARK: - Settings change with the account

  func testLoadedSettingsFollowTheAccount() async throws {
    // omi-test-quality: shared-defaults -- integration: these settings are kept in standard defaults
    let defaults = UserDefaults.standard
    let key = "taskAgentWorkingDirectory"
    let settings = TaskAgentSettings.shared
    let original = settings.workingDirectory
    addTeardownBlock { @MainActor in settings.workingDirectory = original }
    settings.workingDirectory = "/tmp/a"

    try await changeOwner(to: ownerB)
    XCTAssertEqual(settings.workingDirectory, "")
    XCTAssertNil(defaults.object(forKey: key), "a default that was only read is not stored")
    settings.workingDirectory = "/tmp/b"

    // The app stopped after the account was changed and before its settings were in place.
    defaults.set([key: "/tmp/b"], forKey: AccountSettings.savedKey(for: ownerB))
    defaults.set("", forKey: AccountSettings.holderKey)
    settings.workingDirectory = "/tmp/a"
    try await changeOwner(to: ownerB)
    XCTAssertEqual(settings.workingDirectory, "/tmp/b", "restoring the same account completes the exchange")

    try await changeOwner(to: ownerA)
    XCTAssertEqual(settings.workingDirectory, "/tmp/a")
  }

  // MARK: - The recording ends with its account

  func testKeysOutsideTheSettingsEndWithTheirSession() async throws {
    let variable = "GEMINI_API_KEY"
    let original = getenv(variable).map { String(cString: $0) }
    defer { if let original { setenv(variable, original, 1) } else { unsetenv(variable) } }
    let session = try XCTUnwrap(RuntimeOwnerIdentity.captureAuthorizationSnapshot())
    setenv(variable, "made-up", 1)

    try await changeOwner(to: nil)
    XCTAssertNil(getenv(variable))
    let enrolled = APIKeyService.enrolledFingerprints()
    APIKeyService.persistEnrolledFingerprints(["openai": "late"], in: session)
    XCTAssertEqual(APIKeyService.enrolledFingerprints(), enrolled)

    let lab = ChatLabViewModel(chatProvider: ChatProvider())
    await lab.runAllQuestions()
    XCTAssertFalse(lab.isRunningAll)
    XCTAssertEqual(lab.versions.first?.evaluations.count, 0, "a run needs a session")
  }

  func testAccountChangeFinishesTheRecordingInItsOwnDatabase() async throws {
    let row = try await beginRecording()
    state.handleBackendSegments([segment("opening", text: "first words")])
    let decoding = expectation(description: "the last audio reached the decoder")
    let decoder = holdDecoder(started: decoding)

    let change = Task { try await changeOwner(to: ownerB) }
    await fulfillment(of: [decoding], timeout: 10)
    XCTAssertFalse(state.isTranscribing, "capture stops before the last words are decoded")
    XCTAssertNil(RuntimeOwnerIdentity.currentOwnerId(), "nobody is current while the recording is being written")
    await decoder.open()
    try await change.value

    XCTAssertEqual(RuntimeOwnerIdentity.currentOwnerId(), ownerB)
    XCTAssertNil(state.currentSessionId)
    XCTAssertTrue(state.speakerSegments.isEmpty)
    let inB = try await TranscriptionStorage.shared.getSession(id: row)
    XCTAssertNil(inB, "the next account starts with no recordings")

    try await changeOwner(to: ownerA)
    let stored = try await TranscriptionStorage.shared.getSession(id: row)
    XCTAssertEqual(stored?.status, .pendingUpload)
    XCTAssertEqual(stored?.finalizationReason, .sessionEnded)
    let segments = try await TranscriptionStorage.shared.getSegments(sessionId: row)
    XCTAssertEqual(segments.map(\.text), ["first words", "last words"])
    XCTAssertEqual(UploadStub.uploadCount, 0)
  }

  func testAccountChangeWaitsForARecordingTheUserJustStopped() async throws {
    let row = try await beginRecording()
    let decoding = expectation(description: "the last audio reached the decoder")
    let decoder = holdDecoder(started: decoding)
    let stop = try XCTUnwrap(state.stopTranscription())
    await fulfillment(of: [decoding], timeout: 10)

    let change = Task { try await changeOwner(to: ownerB) }
    try await waitUntil { RuntimeOwnerIdentity.currentOwnerId() == nil }
    await decoder.open()
    try await change.value
    await stop.value

    try await changeOwner(to: ownerA)
    let stored = try await TranscriptionStorage.shared.getSession(id: row)
    XCTAssertEqual(stored?.status, .pendingUpload)
    XCTAssertEqual(stored?.finalizationReason, .userStop)
    let segments = try await TranscriptionStorage.shared.getSegments(sessionId: row)
    XCTAssertEqual(segments.map(\.text), ["last words"])
  }

  #if DEBUG
    func testAccountChangeStopsTheListenConnection() async throws {
      let row = try await beginRecording(mode: .cloud)
      let service = try TranscriptionService(language: "en")
      service.connectHookForTesting = {}
      service.start(onSegments: { _ in }, onEvent: { _ in })
      state.transcriptionService = service

      try await changeOwner(to: nil)

      XCTAssertNil(state.transcriptionService)
      XCTAssertFalse(state.isTranscribing)
      service.cleanupAndReconnect()
      XCTAssertNil(service.reconnectTaskForTesting, "a stopped connection never comes back")

      try await changeOwner(to: ownerA)
      let stored = try await TranscriptionStorage.shared.getSession(id: row)
      XCTAssertEqual(stored?.status, .pendingUpload)
      XCTAssertEqual(stored?.finalizationReason, .sessionEnded)
    }
  #endif

  func testAccountChangeFinishesARecordingThatIsBeingSplit() async throws {
    let row = try await beginRecording()
    let created = Gate()
    state.currentSessionId = nil
    state.sessionCreationTask = Task {
      await created.wait()
      return row
    }
    state.handleBackendSegments([segment("opening", text: "first words")])
    let split = Task { await state.finishConversation() }
    try await waitUntil { state.sessionCreationTask == nil }

    let change = Task { try await changeOwner(to: ownerB) }
    try await waitUntil { RuntimeOwnerIdentity.currentOwnerId() == nil }
    await created.open()
    try await change.value
    _ = await split.value
    XCTAssertFalse(state.isTranscribing)

    try await changeOwner(to: ownerA)
    let stored = try await TranscriptionStorage.shared.getSession(id: row)
    XCTAssertEqual(stored?.status, .pendingUpload)
    let segments = try await TranscriptionStorage.shared.getSegments(sessionId: row)
    XCTAssertEqual(segments.map(\.text), ["first words"])
  }

  func testAccountChangeWaitsForASplitThatIsStillReconnecting() async throws {
    _ = try await beginRecording()
    state.handleBackendSegments([segment("opening", text: "first words")])
    let reconnecting = expectation(description: "the split is preparing the next recording")
    let reconnect = Gate()
    var openAccount: String?
    state.localRotationRearmOverrideForTesting = {
      reconnecting.fulfill()
      await reconnect.wait()
      openAccount = RewindDatabase.currentUserId
    }
    let split = Task { await state.finishConversation() }
    await fulfillment(of: [reconnecting], timeout: 10)

    let change = Task { try await changeOwner(to: ownerB) }
    try await waitUntil { !state.isTranscribing }
    // omi-test-quality: wall-clock-wait -- gives a change that does not wait the time to get ahead of the split
    try await Task.sleep(for: .milliseconds(300))
    await reconnect.open()
    try await change.value
    _ = await split.value
    XCTAssertEqual(openAccount, ownerA)
  }

  func testARecordingLeftUnfinishedIsUploadedWhenItsAccountReturns() async throws {
    let row = try await beginRecording()
    state.handleBackendSegments([segment("opening", text: "first words"), segment("closing", text: "last words")])
    await state.flushTranscriptPersistence()
    try await startAMinuteAgo(row: row)
    // The recording ends, and the account changes before its row is marked finished.
    state.clearTranscriptionState(finalizationReason: .sessionEnded, runFinalizer: false, finishSession: false)
    state.isTranscribing = false
    let elevenMinutesLater = Date().addingTimeInterval(11 * 60)

    try await changeOwner(to: ownerB)
    try await TranscriptionRetryService.shared.recoverAbandonedRecordingSessions(now: elevenMinutesLater)
    try await TranscriptionRetryService.shared.recoverOpenAccount()
    XCTAssertEqual(UploadStub.uploadCount, 0)

    try await changeOwner(to: ownerA)
    let left = try await TranscriptionStorage.shared.getSession(id: row)
    XCTAssertEqual(left?.status, .recording)
    try await TranscriptionRetryService.shared.recoverAbandonedRecordingSessions(now: elevenMinutesLater)
    try await TranscriptionRetryService.shared.recoverOpenAccount()

    let stored = try await TranscriptionStorage.shared.getSession(id: row)
    XCTAssertEqual(stored?.status, .completed)
    XCTAssertEqual(stored?.backendId, "backend-row")
    XCTAssertEqual(UploadStub.uploadedBodies.count, 1)
    let uploaded = try XCTUnwrap(UploadStub.uploadedBodies.first)
    XCTAssertTrue(uploaded.contains("first words"))
    XCTAssertTrue(uploaded.contains("last words"))
  }

  func testAccountChangeEndsAFourHourSplit() async throws {
    let row = try await beginRecording()
    state.handleBackendSegments([segment("opening", text: "first words")])
    let decoding = expectation(description: "the last audio reached the decoder")
    let decoder = holdDecoder(started: decoding)
    state.rotateAtMaxDuration()
    await fulfillment(of: [decoding], timeout: 10)

    let change = Task { try await changeOwner(to: ownerB) }
    try await waitUntil { RuntimeOwnerIdentity.currentOwnerId() == nil }
    await decoder.open()
    try await change.value
    XCTAssertFalse(state.isTranscribing, "the split does not restart the recording")
    XCTAssertNil(state.currentSessionId)
    XCTAssertEqual(UploadStub.uploadCount, 0)

    try await changeOwner(to: ownerA)
    let stored = try await TranscriptionStorage.shared.getSession(id: row)
    XCTAssertEqual(stored?.status, .pendingUpload)
    XCTAssertEqual(stored?.finalizationReason, .maxDurationRotation)
    let segments = try await TranscriptionStorage.shared.getSegments(sessionId: row)
    XCTAssertEqual(segments.map(\.text), ["first words", "last words"])
  }

  func testARecordingContinuesWhenItsAccountSignsInAgain() async throws {
    let row = try await beginRecording()
    try await expireSessionThenSignIn(as: ownerA)

    XCTAssertTrue(state.isTranscribing)
    XCTAssertEqual(state.currentSessionId, row)
    state.handleBackendSegments([segment("later", text: "later words")])
    await state.flushTranscriptPersistence()
    let segments = try await TranscriptionStorage.shared.getSegments(sessionId: row)
    XCTAssertEqual(segments.map(\.text), ["later words"])
  }

  func testARecordingEndsWhenAnotherAccountSignsInAfterItsSessionExpired() async throws {
    let row = try await beginRecording()
    state.handleBackendSegments([segment("opening", text: "first words")])
    try await expireSessionThenSignIn(as: ownerB)

    XCTAssertFalse(state.isTranscribing)
    XCTAssertNil(state.currentSessionId)
    let inB = try await TranscriptionStorage.shared.getSession(id: row)
    XCTAssertNil(inB)
    try await changeOwner(to: ownerA)
    let stored = try await TranscriptionStorage.shared.getSession(id: row)
    XCTAssertEqual(stored?.status, .pendingUpload)
    let segments = try await TranscriptionStorage.shared.getSegments(sessionId: row)
    XCTAssertEqual(segments.map(\.text), ["first words"])
  }

  func testAClockThatStepsBackLeavesTheLiveRecordingAlone() async throws {
    let live = try await beginRecording()
    try await backdate(row: live)

    try await TranscriptionRetryService.shared.recoverOpenAccount()

    let stored = try await TranscriptionStorage.shared.getSession(id: live)
    XCTAssertEqual(stored?.status, .recording)
    XCTAssertTrue(state.isTranscribing)
  }

  func testClockChangeDuringCloudStopDoesNotDeleteTheRow() async throws {
    let row = try await beginRecording(mode: .cloud)
    try await backdate(row: row)
    let gate = Gate()
    defer { Task { await gate.open() } }
    state.transcriptPersistenceTail = Task { await gate.wait() }
    state.handleBackendSegments([segment("tail", text: "last words")])
    state.stopTranscription()
    XCTAssertNil(state.currentSessionId)
    try await TranscriptionRetryService.shared.recoverOpenAccount()
    let pending = try await TranscriptionStorage.shared.getSession(id: row)
    XCTAssertEqual(pending?.status, .recording)
    await gate.open()
    await state.waitForStopWrites()
    let words = try await TranscriptionStorage.shared.getSegments(sessionId: row)
    XCTAssertEqual(words.map(\.text), ["last words"])
  }

  func testAccountChangeForgetsPendingRestarts() async throws {
    state.wasTranscribingBeforeSleep = true
    state.meetingRelaunchCheckGeneration = state.recordingGeneration
    state.meetingRelaunchCheckMode = .onlyMeetings
    state.silentMicFallbackInProgress = true
    let generation = state.recordingGeneration

    try await changeOwner(to: nil)

    XCTAssertFalse(state.wasTranscribingBeforeSleep)
    XCTAssertNil(state.meetingRelaunchCheckGeneration)
    XCTAssertNil(state.meetingRelaunchCheckMode)
    XCTAssertFalse(state.silentMicFallbackInProgress)
    XCTAssertNotEqual(state.recordingGeneration, generation, "suspended rotations and restarts abort")
  }

  func testNoRecordingStartsWithoutItsAccount() async throws {
    let mode = AssistantSettings.shared.audioRecordingMode
    AssistantSettings.shared.audioRecordingMode = .always
    defer { AssistantSettings.shared.audioRecordingMode = mode }

    try await changeOwner(to: ownerB)
    RecordingOwnerScope.$ownerID.withValue(ownerA) {
      state.startTranscription(conversationRole: .meeting, userInitiated: false)
    }
    XCTAssertEqual(state.currentConversationRole, .ambient, "a delayed restart ends with its account")

    RewindDatabase.currentUserId = nil
    state.startTranscription(conversationRole: .meeting)
    XCTAssertEqual(state.currentConversationRole, .ambient, "the account's storage is not open yet")

    try await changeOwner(to: nil)
    state.startTranscription(conversationRole: .meeting)
    XCTAssertEqual(state.currentConversationRole, .ambient, "nobody is signed in")
    XCTAssertFalse(state.isTranscribing)
  }

  // MARK: - Late work ends with its account

  func testLateWritesStayOutOfTheNextAccountsRow() async throws {
    let row = try await beginRecording()
    let queue = Gate()
    state.transcriptPersistenceTail = Task { await queue.wait() }
    state.handleBackendSegments([segment("late", text: "late words")])

    // The change does not wait for this queue longer than its deadline.
    let writes = try await changeOwnerDuringStop(to: ownerB)
    XCTAssertNil(state.currentSessionId)
    XCTAssertTrue(state.speakerSegments.isEmpty)
    let next = try await beginRecording()
    XCTAssertEqual(next, row)

    await queue.open()
    await writes.value
    let segments = try await TranscriptionStorage.shared.getSegments(sessionId: next)
    XCTAssertEqual(segments.map(\.text), [])
    let nextRow = try await TranscriptionStorage.shared.getSession(id: next)
    XCTAssertEqual(nextRow?.status, .recording)
    XCTAssertEqual(state.currentSessionId, next)
    XCTAssertTrue(state.isTranscribing, "the next account's recording keeps running")
  }

  func testAFinishedUploadStaysOutOfTheNextAccountsRow() async throws {
    let row = try await makePendingRecording(text: "words of the first account")
    let sent = expectation(description: "the upload is in flight")
    UploadStub.hold { sent.fulfill() }
    let finalization = Task { await ConversationFinalizationService.shared.finalizeSession(id: row, reason: .userStop) }
    await fulfillment(of: [sent], timeout: 10)

    try await changeOwner(to: ownerB)
    let next = try await beginRecording()
    XCTAssertEqual(next, row)
    UploadStub.release()
    await finalization.value

    let nextRow = try await TranscriptionStorage.shared.getSession(id: next)
    XCTAssertEqual(nextRow?.status, .recording)
    XCTAssertNil(nextRow?.backendId)
    XCTAssertEqual(nextRow?.retryCount, 0)
  }

  func testARecordingIsUploadedOnlyWhileItsAccountIsSignedIn() async throws {
    let row = try await makePendingRecording(text: "words of the first account")

    try await changeOwner(to: nil)
    await ConversationFinalizationService.shared.finalizeSession(id: row, reason: .userStop)
    await TranscriptionRetryService.shared.recoverPendingTranscriptions()
    XCTAssertEqual(UploadStub.uploadCount, 0, "nobody is signed in")

    try await changeOwner(to: ownerB)
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    XCTAssertEqual(UploadStub.uploadCount, 0, "another account is signed in")

    try await changeOwner(to: ownerA)
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    XCTAssertEqual(UploadStub.uploadCount, 1)
    let stored = try await TranscriptionStorage.shared.getSession(id: row)
    XCTAssertEqual(stored?.backendId, "backend-row")
  }

  func testALateSummaryIsNotWrittenForTheNextAccount() async throws {
    let service = ConversationFinalizationService.shared
    let own = await RecordingOwnerScope.$ownerID.withValue(ownerA) { await service.makeProductionSummarizer() }
    XCTAssertNotNil(own)

    try await changeOwner(to: ownerB)
    let late = await RecordingOwnerScope.$ownerID.withValue(ownerA) { await service.makeProductionSummarizer() }
    XCTAssertNil(late, "the open database belongs to the next account")
  }

  func testOneFailingRecordingDoesNotHoldBackTheOthers() async throws {
    let failing = try await beginRecording()
    state.handleBackendSegments([segment("failing", text: "words of an earlier launch")])
    await state.flushTranscriptPersistence()
    try await endLaunch(row: failing)
    let waiting = try await makePendingRecording(text: "words that wait for their upload")
    let pool = await RewindDatabase.shared.getDatabaseQueue()
    let database = try XCTUnwrap(pool)
    try await database.write { database in
      try database.execute(
        sql: """
          CREATE TRIGGER failing_recovery BEFORE UPDATE ON transcription_sessions WHEN NEW.id = \(failing)
          BEGIN SELECT RAISE(ABORT, 'test'); END
          """)
    }

    try await TranscriptionRetryService.shared.recoverOpenAccount()
    let uploaded = try await TranscriptionStorage.shared.getSession(id: waiting)
    XCTAssertEqual(uploaded?.backendId, "backend-row")
    let left = try await TranscriptionStorage.shared.getSession(id: failing)
    XCTAssertEqual(left?.status, .recording)

    try await database.write { try $0.execute(sql: "DROP TRIGGER failing_recovery") }
    try await TranscriptionRetryService.shared.recoverOpenAccount()
    XCTAssertEqual(UploadStub.uploadCount, 2, "the next pass finishes it")
  }

  func testRecordingsOfAnEarlierLaunchWaitForTheirAccount() async throws {
    let row = try await beginRecording()
    state.handleBackendSegments([segment("saved", text: "words of an earlier launch")])
    await state.flushTranscriptPersistence()
    // The app quit here, and the next launch started without this account.
    try await endLaunch(row: row)

    try await changeOwner(to: nil)
    await TranscriptionRetryService.shared.recoverPendingTranscriptions()
    try await changeOwner(to: ownerB)
    try await TranscriptionRetryService.shared.recoverOpenAccount()
    XCTAssertEqual(UploadStub.uploadCount, 0)

    try await changeOwner(to: ownerA)
    let live = try await beginRecording()
    try await TranscriptionRetryService.shared.recoverOpenAccount()
    XCTAssertEqual(UploadStub.uploadCount, 1)
    let stored = try await TranscriptionStorage.shared.getSession(id: row)
    XCTAssertEqual(stored?.backendId, "backend-row")
    let running = try await TranscriptionStorage.shared.getSession(id: live)
    XCTAssertEqual(running?.status, .recording, "a recording of this launch is still running")
  }

  func testALateLiveNoteIsNotRequestedForTheNextAccount() async throws {
    ManagedProactivityDecisionSource.setOverride { .allowManagedProactivity }
    defer { ManagedProactivityDecisionSource.setOverride(nil) }
    let asked = expectation(description: "the note is being requested")
    let generator = HeldNoteGenerator(started: { asked.fulfill() })
    let monitor = LiveNotesMonitor(
      noteGeneratorFactory: { generator }, noteStorage: NoteStorage.shared,
      entitlementDecision: { .allowManagedProactivity })
    let row = try await beginRecording()
    monitor.startSession(sessionId: row)
    let words = Array(repeating: "word", count: 60).joined(separator: " ")
    monitor.handleSegmentsUpdate([SpeakerSegment(speaker: 0, text: words, start: 0, end: 1)])
    await fulfillment(of: [asked], timeout: 10)

    try await changeOwner(to: ownerB)
    await generator.gate.open()
    let retry = await generator.retry.value
    XCTAssertEqual(retry.scopeOwner, ownerA)
    XCTAssertTrue(retry.error is CancellationError, "a retry ends with its session")
  }

  func testALateLiveNoteIsNotSavedForTheNextAccount() async throws {
    let row = try await beginRecording()
    try await changeOwner(to: ownerB)
    let next = try await beginRecording()
    XCTAssertEqual(next, row)

    do {
      _ = try await RecordingOwnerScope.$ownerID.withValue(ownerA) {
        try await NoteStorage.shared.createNote(sessionId: row, text: "late note")
      }
      XCTFail("the note belongs to an account that is no longer open")
    } catch is CancellationError {}

    let notes = try await NoteStorage.shared.getLiveNotes(sessionId: next)
    XCTAssertTrue(notes.isEmpty)
  }

  func testALateRejectionLeavesTheNextSessionAlone() async throws {
    let earlier = try XCTUnwrap(RuntimeOwnerIdentity.captureAuthorizationSnapshot())
    try await changeOwner(to: ownerB)
    let phase = AuthState.shared.sessionPhase
    AuthState.shared.transition(to: .authenticated)
    defer { AuthState.shared.transition(to: phase) }

    let request = URLRequest(url: try XCTUnwrap(URL(string: "https://recording-owner.test/v1/conversations")))
    do {
      _ = try await RecordingOwnerScope.$authorization.withValue(earlier) {
        try await client.authorizedRetryRequest(from: request, retriedAuth: true, authPolicy: .default)
      }
      XCTFail("the rejected credential belongs to an earlier session")
    } catch is CancellationError {}
    XCTAssertEqual(AuthState.shared.sessionPhase, .authenticated)
  }

  func testACompletedMeetingIsAnnouncedOnlyInItsOwnSession() async throws {
    let earlier = try XCTUnwrap(RuntimeOwnerIdentity.captureAuthorizationSnapshot())
    try await changeOwner(to: ownerB)
    let current = try XCTUnwrap(RuntimeOwnerIdentity.captureAuthorizationSnapshot())
    let announced = expectation(forNotification: .desktopMeetingConversationDidComplete, object: nil) {
      ($0.object as? MeetingCompletionNotification)?.conversationIDs == ["current"]
    }
    for (conversationID, session) in [("earlier", earlier), ("current", current)] {
      await RecordingOwnerScope.$authorization.withValue(session) {
        await ConversationFinalizationService.shared.scheduleMeetingCompletionNotification(
          conversationID: conversationID)
      }
    }
    await fulfillment(of: [announced], timeout: 10)
  }

  func testMeetingFollowUpsEndWithTheirSession() async throws {
    let session = try XCTUnwrap(RuntimeOwnerIdentity.captureAuthorizationSnapshot())
    let evidence = RecordingOwnerScope.$authorization.withValue(session) {
      MeetingEvidenceAuthorization.captureCurrentOwner()
    }
    XCTAssertEqual(evidence?.snapshot, session)

    try await changeOwner(to: ownerB)
    let late = RecordingOwnerScope.$authorization.withValue(session) {
      MeetingEvidenceAuthorization.captureCurrentOwner()
    }
    XCTAssertNil(late)
    let started = ContinuousClock.now
    let finished = await RecordingOwnerScope.$authorization.withValue(session) {
      await ConversationFinalizationService.awaitTerminalFinalization(conversationID: "earlier", client: client)
    }
    XCTAssertFalse(finished)
    XCTAssertLessThan(started.duration(to: .now), .seconds(60), "polling ends with the session it was started for")
  }

  func testCaptureCallbacksEndWithTheirAccount() async throws {
    var runs = 0
    RecordingOwnerScope.resume(ownerA) {
      runs += 1
      XCTAssertEqual(RecordingOwnerScope.binding, ownerA)
    }
    XCTAssertEqual(runs, 1)

    try await changeOwner(to: ownerB)
    RecordingOwnerScope.resume(ownerA) { runs += 1 }
    XCTAssertEqual(runs, 1)
  }

  func testFinishedConversationRecoversWhileTheNextOneIsRecording() async throws {
    let row = try await beginRecording()
    state.handleBackendSegments([segment("opening", text: "first words")])
    await state.flushTranscriptPersistence()
    try await startAMinuteAgo(row: row)
    // Fail both the rotation's finish and the immediate finalizer's writes. Wait
    // for its last attempt before making the database writable again.
    let rejectedRetry = expectation(description: "finalizer could not save its retry")
    let db = try await TranscriptionStorage.shared.ensureInitialized()
    try await db.write { database in
      database.add(
        function: DatabaseFunction("rejectedRetry", argumentCount: 0) { _ in
          rejectedRetry.fulfill()
          return nil
        })
      try database.execute(
        sql: """
          CREATE TRIGGER fail_row BEFORE UPDATE ON transcription_sessions WHEN NEW.id = \(row)
          BEGIN
            SELECT rejectedRetry() WHERE NEW.retryCount > OLD.retryCount;
            SELECT RAISE(ABORT, 'test');
          END
          """)
    }

    let rearm = Gate()
    defer { Task { await rearm.open() } }
    state.localRotationRearmOverrideForTesting = { await rearm.wait() }
    let rotation = Task { await state.finishConversation() }
    await fulfillment(of: [rejectedRetry], timeout: 10)
    try await db.write { try $0.execute(sql: "DROP TRIGGER fail_row") }
    _ = await state.sessionCreationTask?.value
    let live = try XCTUnwrap(state.currentSessionId)
    XCTAssertNotEqual(live, row)
    let later = Date().addingTimeInterval(11 * 60)
    try await TranscriptionRetryService.shared.recoverAbandonedRecordingSessions(
      createdOnOrAfter: .distantPast, now: later)
    let pending = try await TranscriptionStorage.shared.getSession(id: row)
    XCTAssertEqual(pending?.status, .recording, "the rotation is still writing")

    await rearm.open()
    _ = await rotation.value
    XCTAssertTrue(state.isTranscribing)
    XCTAssertTrue(AppState.pendingCaptureStops.isEmpty)
    try await TranscriptionRetryService.shared.recoverAbandonedRecordingSessions(
      createdOnOrAfter: .distantPast, now: later)
    let recovered = try await TranscriptionStorage.shared.getSession(id: row)
    XCTAssertEqual(recovered?.status, .pendingUpload)
    let liveRow = try await TranscriptionStorage.shared.getSession(id: live)
    XCTAssertEqual(liveRow?.status, .recording)
  }

  #if DEBUG
    func testNextSignInDoesNotWaitAgainForThePreviousModel() async throws {
      _ = try await beginRecording()
      let model = holdModel()
      let writes = try await changeOwnerDuringStop(to: nil)
      let start = ContinuousClock.now
      await state.quiesceCaptureForOwnerTransition(deadline: 5)
      let elapsed = start.duration(to: .now)
      await model.open()
      await writes.value
      XCTAssertLessThan(elapsed, .seconds(2))
    }
  #endif

  func testTimeoutPreservesAWriteRegisteredDuringTheWait() async throws {
    let gate = Gate()
    defer { Task { await gate.open() } }
    state.trackStopWrites(Task { await gate.wait() })
    let generation = state.recordingGeneration
    let change = Task { await state.quiesceCaptureForOwnerTransition(deadline: 0.5) }
    try await waitUntil { state.recordingGeneration != generation }
    state.trackStopWrites(Task { await gate.wait() })
    let newer = try XCTUnwrap(state.stopWrites)
    await change.value
    XCTAssertEqual(state.stopWrites, newer)
    await gate.open()
    await newer.value
  }

  #if DEBUG
    func testSameAccountReturnsBeforeItsModelLoads() async throws {
      let row = try await beginRecording()
      let model = holdModel()
      let writes = try await changeOwnerDuringStop(to: nil)
      try await changeOwner(to: ownerA, captureDeadline: 0.2)
      try await TranscriptionRetryService.shared.recoverAbandonedRecordingSessions(
        createdOnOrAfter: .distantPast, now: Date().addingTimeInterval(11 * 60))
      let waiting = try await TranscriptionStorage.shared.getSession(id: row)
      XCTAssertEqual(waiting?.status, .recording)
      await model.open()
      await writes.value
      let stored = try await TranscriptionStorage.shared.getSession(id: row)
      XCTAssertEqual(stored?.status, .pendingUpload)
      let words = try await TranscriptionStorage.shared.getSegments(sessionId: row)
      XCTAssertEqual(words.map(\.text), ["last words"])
      XCTAssertTrue(AppState.pendingCaptureStops.isEmpty)
    }

    func testModelLoadingAfterAnAccountChangeLeavesTheNewRecordingAlone() async throws {
      let row = try await beginRecording()
      let model = holdModel()
      let writes = try await changeOwnerDuringStop(to: ownerB)
      let next = try await beginRecording()
      XCTAssertEqual(next, row)
      await model.open()
      await writes.value
      let words = try await TranscriptionStorage.shared.getSegments(sessionId: next)
      XCTAssertTrue(words.isEmpty)
      let live = try await TranscriptionStorage.shared.getSession(id: next)
      XCTAssertEqual(live?.status, .recording)
      XCTAssertEqual(state.currentSessionId, next)
      XCTAssertTrue(AppState.pendingCaptureStops.isEmpty)
    }
  #endif

  // MARK: - Helpers

  /// Keep a handle to the actual write after the transition stops waiting for it.
  private func changeOwnerDuringStop(to ownerID: String?) async throws -> Task<Void, Never> {
    let change = Task { try await changeOwner(to: ownerID, captureDeadline: 0.5) }
    try await waitUntil { !state.isTranscribing }
    let writes = try XCTUnwrap(state.stopWrites)
    try await change.value
    return writes
  }

  #if DEBUG
    private func holdModel() -> Gate {
      let gate = Gate()
      let service = LocalTranscriptionService(onSegments: { _ in })
      state.localMicService = service
      service.appendAudio([Int16](repeating: 1600, count: 16000).withUnsafeBufferPointer { Data(buffer: $0) })
      service.loadModelForTesting {
        await gate.wait()
        return { _ in .init(text: "last words", confidence: 1, rtfx: 1) }
      }
      return gate
    }
  #endif

  /// The production transition, with capture, storage and presentation wired as
  /// they ship; only voice and the agent kernel are left out.
  private func changeOwner(to ownerID: String?, captureDeadline: TimeInterval? = nil) async throws {
    let mutate: @Sendable (UserDefaults) -> Void = { defaults in
      if let ownerID {
        defaults.set(ownerID, forKey: .authUserId)
      } else {
        defaults.removeObject(forKey: .authUserId)
      }
    }
    if let captureDeadline {
      try await RuntimeOwnerIdentity.performEffectiveOwnerTransition(
        plannedNextOwner: { _, _ in ownerID },
        quiesceCapture: { await AppState.current?.quiesceCaptureForOwnerTransition(deadline: captureDeadline) },
        quiesceVoice: { _, _ in }, revokeKernelOwner: { _, _ in }, mutate)
    } else {
      try await RuntimeOwnerIdentity.performEffectiveOwnerTransition(
        plannedNextOwner: { _, _ in ownerID },
        quiesceVoice: { _, _ in }, revokeKernelOwner: { _, _ in }, mutate)
    }
    if ownerID != nil { try await RewindDatabase.shared.initialize() }
  }

  /// Models `startTranscription` without opening an audio device.
  private func beginRecording(mode: STTSessionState.ResolvedMode = .local) async throws -> Int64 {
    state.recordingGeneration &+= 1
    state.sttSession.activeMode = mode
    state.isTranscribing = true
    state.recordingStartTime = Date()
    state.speakerSegments = []
    state.captureAttempt = CaptureAttemptOutcomeState(mode: "always", intent: .auto)
    let row = try await TranscriptionStorage.shared.startSession(
      source: "desktop", finalizationStrategy: mode == .cloud ? .cloudReconcile : .localSegments,
      captureAttemptId: state.captureAttempt?.attemptId)
    state.currentSessionId = row
    return row
  }

  private func waitUntil(_ condition: () -> Bool) async throws {
    // omi-test-quality: wall-clock-wait -- bounded poll: a real owner transition gives no signal when it begins
    for _ in 0..<1000 where !condition() { try await Task.sleep(for: .milliseconds(10)) }
    XCTAssertTrue(condition())
  }

  private func makePendingRecording(text: String) async throws -> Int64 {
    let row = try await beginRecording()
    state.handleBackendSegments([segment("saved", text: text)])
    await state.stopCaptureWithoutFinalizing(reason: .userStop)?.value
    let stored = try await TranscriptionStorage.shared.getSession(id: row)
    XCTAssertEqual(stored?.status, .pendingUpload)
    return row
  }

  /// Leaves `row` the way an app that quit while recording does.
  private func endLaunch(row: Int64) async throws {
    try await backdate(row: row)
    state.clearTranscriptionState(finalizationReason: .sessionEnded, runFinalizer: false, finishSession: false)
    state.isTranscribing = false
  }

  /// Dates `row` before this launch.
  private func backdate(row: Int64) async throws {
    let pool = await RewindDatabase.shared.getDatabaseQueue()
    let database = try XCTUnwrap(pool)
    let earlier = CaptureLaunchContext.launchedAt.addingTimeInterval(-3600)
    try await database.write { database in
      try database.execute(
        sql: "UPDATE transcription_sessions SET startedAt = ?, createdAt = ? WHERE id = ?",
        arguments: [earlier, earlier, row])
    }
  }

  /// Recovery dates a recording's end from words that have already ended.
  private func startAMinuteAgo(row: Int64) async throws {
    let pool = await RewindDatabase.shared.getDatabaseQueue()
    let database = try XCTUnwrap(pool)
    try await database.write { database in
      try database.execute(
        sql: "UPDATE transcription_sessions SET startedAt = ? WHERE id = ?",
        arguments: [Date().addingTimeInterval(-60), row])
    }
  }

  /// The open account's credentials expire; its owner stays until someone signs in.
  private func expireSessionThenSignIn(as owner: String) async throws {
    let auth = AuthService()
    auth.tokenStorageHooks = AuthService.TokenStorageHooks(
      usesKeychainTokenStorage: { false }, allowsUserDefaultsFallback: { true },
      readKeychainString: { _, _ in nil }, writeKeychainString: { _, _, _ in true },
      deleteKeychainString: { _, _ in }, recordsFallbackTelemetry: false)
    let phase = AuthState.shared.sessionPhase
    addTeardownBlock { @MainActor in
      _ = try await auth.commitSignedOutSession(attempt: auth.beginSessionAttempt(), phase: .signedOut)
      auth.tokenStorageHooks = .live
      AuthState.shared.transition(to: phase)
    }
    let expired = try await auth.commitLightInvalidatedSession(attempt: auth.beginSessionAttempt())
    XCTAssertTrue(expired)
    XCTAssertTrue(state.isTranscribing, "an expired session does not stop the recording")
    let tokens = AuthService.FirebaseTokenResult(
      idToken: "id", refreshToken: "refresh", expiresIn: 3600, localId: owner)
    let signedIn = try await auth.commitSignedInSession(
      tokens: tokens, email: "person@example.test", attempt: auth.beginSessionAttempt())
    XCTAssertTrue(signedIn)
  }

  private func holdDecoder(started: XCTestExpectation) -> Gate {
    let gate = Gate()
    let service = LocalTranscriptionService(
      transcribeWindow: { _ in
        started.fulfill()
        await gate.wait()
        return .init(text: "last words", confidence: 1, rtfx: 1)
      }, onSegments: { [weak state] segments in state?.handleBackendSegments(segments) })
    state.localMicService = service
    service.appendAudio([Int16](repeating: 1600, count: 16000).withUnsafeBufferPointer { Data(buffer: $0) })
    return gate
  }

  private func segment(_ id: String, text: String) -> TranscriptionService.BackendSegment {
    TranscriptionService.BackendSegment(
      id: id, text: text, speaker: "SPEAKER_00", speaker_id: 0,
      is_user: true, person_id: nil, start: 0, end: 1, translations: nil)
  }
}

#if DEBUG
  /// Stopping also ends a connection whose token is still being fetched.
  final class TranscriptionServiceStopDuringConnectTests: XCTestCase {
    func testStopWhileTheTokenIsBeingFetchedOpensNoSocket() async throws {
      let stopped = try await connect(stopDuringTokenFetch: true)
      XCTAssertNil(stopped.webSocketTask)

      let running = try await connect(stopDuringTokenFetch: false)
      XCTAssertNotNil(running.webSocketTask, "the same connection opens when nothing stops it")
      await MainActor.run { _ = running.stop(discardBufferedAudio: true) }
    }

    private func connect(stopDuringTokenFetch: Bool) async throws -> TranscriptionService {
      setenv("OMI_PYTHON_API_URL", "http://127.0.0.1:9/", 1)
      defer { unsetenv("OMI_PYTHON_API_URL") }
      let service = try TranscriptionService(language: "en")
      let fetching = expectation(description: "token fetch started")
      let token = Gate()
      service.authHeaderForTesting = {
        fetching.fulfill()
        await token.wait()
        return "Bearer test-token"
      }
      await MainActor.run {
        service.start(
          onSegments: { _ in }, onEvent: { _ in },
          onError: { _ in if stopDuringTokenFetch { XCTFail("a stop is not a connection error") } })
      }
      await fulfillment(of: [fetching], timeout: 10)
      let connection = try XCTUnwrap(service.connectTask)
      if stopDuringTokenFetch { await MainActor.run { _ = service.stop(discardBufferedAudio: true) } }
      await token.open()
      await connection.value
      return service
    }
  }
#endif
