import GRDB
import XCTest

@testable import Omi_Computer

/// `/v1/conversations/from-segments` that can hold its answer until the test lets it go. Every
/// other path is a 404, so hydration fails open.
private final class AccountChangeUploadStub: URLProtocol, @unchecked Sendable {
  private static let lock = NSLock()
  private nonisolated(unsafe) static var _clientIDs: [String] = []
  private nonisolated(unsafe) static var _beforeAnswer: (@Sendable () async -> Void)?

  static var uploadedClientIDs: [String] { lock.withLock { _clientIDs } }

  static func reset(beforeAnswer: (@Sendable () async -> Void)? = nil) {
    lock.withLock {
      _clientIDs = []
      _beforeAnswer = beforeAnswer
    }
  }

  static func answerAtOnce() { lock.withLock { _beforeAnswer = nil } }

  override class func canInit(with request: URLRequest) -> Bool { true }
  override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

  override func startLoading() {
    guard let url = request.url else { return }
    guard url.path == "/v1/conversations/from-segments", let body = Self.body(of: request),
      let json = try? JSONSerialization.jsonObject(with: body) as? [String: Any],
      let clientID = json["client_conversation_id"] as? String
    else {
      answer(url: url, status: 404, body: Data(#"{"detail":"not found"}"#.utf8))
      return
    }
    let gate = Self.lock.withLock { () -> (@Sendable () async -> Void)? in
      Self._clientIDs.append(clientID)
      return Self._beforeAnswer
    }
    let reply = Data(#"{"id":"server-\#(clientID)","status":"completed","discarded":false}"#.utf8)
    Task { @Sendable in
      await gate?()
      self.answer(url: url, status: 200, body: reply)
    }
  }

  override func stopLoading() {}

  private func answer(url: URL, status: Int, body: Data) {
    guard let response = HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: nil)
    else { return }
    client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
    client?.urlProtocol(self, didLoad: body)
    client?.urlProtocolDidFinishLoading(self)
  }

  private static func body(of request: URLRequest) -> Data? {
    if let body = request.httpBody { return body }
    guard let stream = request.httpBodyStream else { return nil }
    stream.open()
    defer { stream.close() }
    var data = Data()
    var buffer = [UInt8](repeating: 0, count: 4096)
    while case let count = stream.read(&buffer, maxLength: buffer.count), count > 0 {
      data.append(buffer, count: count)
    }
    return data
  }
}

private struct SwitchingSummarizer: ConversationSummarizing {
  struct NoSummary: Error {}
  let duringSummary: @Sendable () async -> Void

  func summarize(
    sessionId: Int64, segments: [TranscriptHash.Segment], startedAt: Date
  ) async throws -> StoredClientProjection {
    await duringSummary()
    throw NoSummary()
  }

  func peekStored(sessionId: Int64) async throws -> StoredClientProjection? { nil }
}

/// A recording belongs to the account it was made in, however long its recovery waits.
@MainActor
final class FinalizationAccountChangeTests: XCTestCase {
  private let alice = "finalization-alice-\(UUID().uuidString)"
  private let bob = "finalization-bob-\(UUID().uuidString)"
  private var owners: RuntimeOwnerAuthorityTestFixture?

  override func setUp() async throws {
    let owners = RuntimeOwnerAuthorityTestFixture()
    self.owners = owners
    await owners.establish(authOwnerID: alice)
    await Self.signIn(alice)

    AccountChangeUploadStub.reset()
    setenv("OMI_PYTHON_API_URL", "https://finalization-account-change.test/", 1)
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [AccountChangeUploadStub.self]
    let client = APIClient(session: URLSession(configuration: config))
    await client.setTestAuthHeader("Bearer test-token")
    let service = ConversationFinalizationService.shared
    await service.setAPIClientForTesting(client)
    await service.setNetworkReachabilityForTesting { true }
    await service.setMeetingContextSyncForTesting { _ in }
    await service.setScreenEvidencePassForTesting(
      MeetingScreenEvidencePass(
        screenshotsEnabled: { false }, flushScreenActivity: { _ in }, adjudicate: { _, _ in .ready },
        sleep: { _ in await Task.yield() }))
    await setSummaryStep {}
    // The retry timer works only for a signed-in user whose account may upload.
    AuthState.shared.update(isSignedIn: true)
    AccountCutoverControlManager.shared.resetForTesting()
    AccountCutoverControlManager.shared.apply(.legacyDefault)
  }

  override func tearDown() async throws {
    AuthState.shared.update(isSignedIn: false)
    AccountCutoverControlManager.shared.resetForTesting()
    let service = ConversationFinalizationService.shared
    await service.setAPIClientForTesting(nil)
    await service.setNetworkReachabilityForTesting(nil)
    await service.setMeetingContextSyncForTesting(nil)
    await service.setScreenEvidencePassForTesting(nil)
    await service.setLocalProjectionHooksForTesting(nil)
    await service.setClockForTesting(nil)
    unsetenv("OMI_PYTHON_API_URL")
    AccountChangeUploadStub.reset()
    await RewindDatabase.shared.close()
    await TranscriptionStorage.shared.invalidateCache()
    await owners?.restore()
    await RewindDatabase.shared.configure(userId: nil)
    RewindDatabase.currentUserId = nil
    for owner in [alice, bob] { try? FileManager.default.removeItem(at: directory(of: owner)) }
  }

  func testAccountChangeBeforeTheUploadKeepsTheWordsForTheirOwner() async throws {
    let aliceSession = try await makeExhaustedCloudMeeting(clientID: "alice-meeting", backendID: "alice-server-copy")
    let bob = self.bob
    await setSummaryStep { await Self.signIn(bob) }

    await ConversationFinalizationService.shared.recoverPendingFinalizations()

    XCTAssertEqual(AccountChangeUploadStub.uploadedClientIDs, [], "Alice's words must not leave as Bob")
    try await assertAliceCanStillRecover(aliceSession, uploads: ["alice-meeting"])
  }

  func testAnswerAfterAnAccountChangeLeavesTheNextAccountsRecordingAlone() async throws {
    // Bob has an unsent recording with the same row number and server binding as Alice's.
    await Self.signIn(bob)
    let bobSession = try await makeExhaustedCloudMeeting(clientID: "bob-meeting", backendID: "bob-server-copy")
    await Self.signIn(alice)
    let aliceSession = try await makeExhaustedCloudMeeting(clientID: "alice-meeting", backendID: "alice-server-copy")
    XCTAssertEqual(aliceSession, bobSession, "the case needs two rows with one number")
    let bob = self.bob
    AccountChangeUploadStub.reset { await Self.signIn(bob) }

    await ConversationFinalizationService.shared.recoverPendingFinalizations()

    XCTAssertEqual(AccountChangeUploadStub.uploadedClientIDs, ["alice-meeting"])
    let bobRow = try await session(bobSession)
    XCTAssertEqual(bobRow.clientConversationId, "bob-meeting")
    XCTAssertFalse(bobRow.backendSynced, "Bob's words were never sent, so his row is not done")
    XCTAssertEqual(bobRow.backendId, "bob-server-copy")
    XCTAssertEqual(bobRow.retryCount, 5, "a stopped recovery spends nobody's retry budget")

    // The repeat carries the same id, which is how the server recognizes it.
    AccountChangeUploadStub.answerAtOnce()
    try await assertAliceCanStillRecover(aliceSession, uploads: ["alice-meeting", "alice-meeting"])
  }

  func testSignOutStopsRecoveryAndKeepsTheRecording() async throws {
    let aliceSession = try await makeExhaustedCloudMeeting(clientID: "alice-meeting", backendID: "alice-server-copy")
    await setSummaryStep { await Self.signIn(nil) }

    await ConversationFinalizationService.shared.recoverPendingFinalizations()

    XCTAssertEqual(AccountChangeUploadStub.uploadedClientIDs, [])
    try await assertAliceCanStillRecover(aliceSession, uploads: ["alice-meeting"])
  }

  /// Recovery needs a live session. One asked about in the moment it starts used to stay revoked.
  func testASessionSurvivesBeingAskedAboutWhileItStarts() async {
    let done = Date().addingTimeInterval(2)
    for _ in 0..<8 {
      Thread.detachNewThread { while Date() < done { _ = RuntimeOwnerIdentity.captureAuthorizationSnapshot() } }
    }
    var lost = 0
    var n = 0
    while Date() < done {
      n += 1
      await Self.signIn(nil)
      await Self.signIn(alice)
      if RuntimeOwnerIdentity.captureAuthorizationSnapshot() == nil { lost += 1 }
    }
    XCTAssertEqual(lost, 0, "of \(n)")
  }

  // MARK: - Recordings an earlier run of the app left unfinished

  func testAnUnfinishedRecordingIsQueuedWhenItsOwnerComesBackInTheSameLaunch() async throws {
    let id = try await makeUnfinishedRecording(clientID: "alice-crashed")
    await Self.signIn(nil)
    await TranscriptionRetryService.shared.recoverPendingTranscriptions()
    await TranscriptionRetryService.shared.processRetryQueue()
    XCTAssertEqual(AccountChangeUploadStub.uploadedClientIDs, [])

    await Self.signIn(alice)
    await TranscriptionRetryService.shared.processRetryQueue()

    XCTAssertEqual(AccountChangeUploadStub.uploadedClientIDs, ["alice-crashed"])
    let done = try await session(id)
    XCTAssertTrue(done.backendSynced)
    XCTAssertEqual(done.finalizationReason, .crashRecovery)
  }

  func testTheTimerLeavesTheLiveRecordingAlone() async throws {
    // A clock set back since launch makes the live row look like one from an earlier run.
    let id = try await makeUnfinishedRecording(clientID: "alice-live")
    let state = makeState()
    state.currentSessionId = id
    await TranscriptionRetryService.shared.processRetryQueue()
    let live = try await session(id)
    XCTAssertEqual(live.status, .recording)

    state.currentSessionId = nil
    await TranscriptionRetryService.shared.processRetryQueue()
    let ended = try await session(id)
    XCTAssertTrue(ended.backendSynced, "a pass that skipped a row runs again")
  }

  /// The clock moved back after the crash, so the words seem to end in the future.
  func testAnUnfinishedRecordingThatCannotBeQueuedYetIsTriedAgain() async throws {
    let id = try await makeUnfinishedRecording(clientID: "alice-crashed")
    try await setWordsEnd(Date().timeIntervalSince(CaptureLaunchContext.launchedAt) + 2 * 60 * 60, of: id)
    await TranscriptionRetryService.shared.processRetryQueue()
    let waiting = try await session(id)
    XCTAssertEqual(waiting.status, .recording)

    // Time catches up with the words.
    try await setWordsEnd(1, of: id)
    await TranscriptionRetryService.shared.processRetryQueue()

    XCTAssertEqual(AccountChangeUploadStub.uploadedClientIDs, ["alice-crashed"])
    let done = try await session(id)
    XCTAssertTrue(done.backendSynced)
  }

  func testOneFailedCrashDoesNotBlockTheNextCrash() async throws {
    let first = try await makeUnfinishedRecording(clientID: "first")
    _ = try await makeUnfinishedRecording(clientID: "second")
    let db = try await TranscriptionStorage.shared.ensureInitialized()
    try await db.write { database in
      try database.execute(
        sql: """
          CREATE TRIGGER fail_first BEFORE UPDATE ON transcription_sessions WHEN NEW.id = \(first)
          BEGIN SELECT RAISE(ABORT, 'test'); END
          """)
    }

    try await TranscriptionRetryService.shared.recoverOpenAccount()
    XCTAssertEqual(AccountChangeUploadStub.uploadedClientIDs, ["second"])
    try await db.write { try $0.execute(sql: "DROP TRIGGER fail_first") }
    try await TranscriptionRetryService.shared.recoverOpenAccount()
    XCTAssertEqual(AccountChangeUploadStub.uploadedClientIDs, ["second", "first"])
  }

  func testAccountLeavingDuringAnUploadDoesNotFailTheDatabase() async throws {
    _ = try await makeUnfinishedRecording(clientID: "interrupted")
    let bob = self.bob
    AccountChangeUploadStub.reset { await Self.signIn(bob) }
    let service = TranscriptionRetryService.shared
    await service.processRetryQueue()
    XCTAssertEqual(AccountChangeUploadStub.uploadedClientIDs, ["interrupted"])
    XCTAssertEqual(RuntimeOwnerIdentity.currentOwnerId(), bob)
    XCTAssertNotEqual(service.uploadQueueProperties()["upload_queue"], "database_failing")
  }

  func testAnAccountLeavingIsNotCountedAsADatabaseFailure() async throws {
    let service = TranscriptionRetryService.shared
    let ended = try XCTUnwrap(RecordingOwnerScope.session)
    await Self.signIn(bob)
    service.resumeAfterDatabaseRecovery()
    defer { service.stop() }

    for _ in 0..<3 {
      await RecordingOwnerScope.$authorization.withValue(ended) { await service.processRetryQueue() }
    }

    XCTAssertNotNil(service.retryTimer, "three sign-outs in a row must not stop the timer")
    XCTAssertTrue(AuthState.shared.isSignedIn, "signed out, the queue does not run and reports nothing")
    XCTAssertNotEqual(service.uploadQueueProperties()["upload_queue"], "database_failing")
  }

  // MARK: - Screen text

  func testScreenTextWorkForAnEndedSessionLeavesTheNextAccountsRowsAlone() async throws {
    let ended = try XCTUnwrap(RecordingOwnerScope.session)
    await Self.signIn(bob)
    let start = Date(timeIntervalSince1970: 1_700_000_100)
    let meeting = DateInterval(start: start, duration: 200)
    try await RewindDatabase.shared.initialize()
    // One bucket and window: compaction marks the shorter row.
    for (offset, text) in [(10.0, "short"), (20.0, "the longer row")] {
      _ = try await RewindDatabase.shared.insertScreenshot(
        Screenshot(
          timestamp: start.addingTimeInterval(offset), appName: "App", windowTitle: "Window", ocrText: text,
          isIndexed: true))
    }
    let deadline = Date().addingTimeInterval(5)

    await RecordingOwnerScope.$authorization.withValue(ended) {
      await ScreenActivitySyncService.shared.flushMeetingWindow(
        meeting, deadline: deadline, isEnabled: { true })
    }
    let afterEnded = try await pendingScreenRows()
    XCTAssertEqual(afterEnded, 2, "Alice's meeting must not mark Bob's screen rows")

    let current = try XCTUnwrap(RecordingOwnerScope.session)
    await RecordingOwnerScope.$authorization.withValue(current) {
      await ScreenActivitySyncService.shared.flushMeetingWindow(
        meeting, deadline: deadline, isEnabled: { true })
    }
    let afterCurrent = try await pendingScreenRows()
    XCTAssertEqual(afterCurrent, 1, "Bob's own recovery still does")
  }

  // MARK: - Meeting-ready wake

  func testEachAccountIsWokenForItsOwnMeetingsOnly() async throws {
    let service = ConversationFinalizationService.shared
    let woken = WokenMeetings()
    defer { woken.stop() }
    let aliceSession = try XCTUnwrap(RecordingOwnerScope.session)
    await RecordingOwnerScope.$authorization.withValue(aliceSession) {
      await service.scheduleMeetingCompletionNotification(conversationID: "alice-waiting")
    }
    await owners?.establish(authOwnerID: bob)
    let bobSession = try XCTUnwrap(RecordingOwnerScope.session)
    await RecordingOwnerScope.$authorization.withValue(bobSession) {
      await service.scheduleMeetingCompletionNotification(conversationID: "bob-meeting")
    }
    await RecordingOwnerScope.$authorization.withValue(aliceSession) {
      await service.scheduleMeetingCompletionNotification(conversationID: "alice-late")
    }

    await fulfillment(of: [woken.first], timeout: 5)
    XCTAssertEqual(woken.conversationIDs, ["bob-meeting"])
    XCTAssertEqual(woken.accounts, [bobSession])
  }

  func testAWakeIsCheckedAgainWhenItIsPosted() async throws {
    let woken = WokenMeetings()
    defer { woken.stop() }
    let ended = try XCTUnwrap(RecordingOwnerScope.session)
    await owners?.establish(authOwnerID: bob)
    ConversationFinalizationService.postMeetingCompletion(conversationIDs: ["alice-meeting"], for: ended)
    XCTAssertEqual(woken.conversationIDs, [])
  }

  // MARK: - Stopping a recording

  func testACloudStopThatWaitsForItsWordsLeavesTheNextAccountsRowAlone() async throws {
    let (aliceRow, bobRow) = try await makeLiveRowsWithOneNumber(strategy: .cloudReconcile)
    let state = makeState()
    state.sttSession.activeMode = .cloud
    state.isTranscribing = true
    state.currentSessionId = aliceRow
    state.currentBackendConversationId = "alice-server-copy"
    let (gate, release) = AsyncStream<Void>.makeStream()
    state.transcriptPersistenceTail = Task { for await _ in gate {} }
    state.handleBackendSegments([segment("alice's last words")])

    state.stopTranscription()
    let writes = try XCTUnwrap(state.stopWrites)
    await Self.signIn(bob, deadline: 0.01)
    release.finish()
    await writes.value

    try await assertUntouched(bobRow)
    await Self.signIn(alice)
    let waiting = try await session(aliceRow)
    XCTAssertEqual(waiting.status, .recording, "her row waits for the retry service")
  }

  func testStoppingAfterTheAccountLeftKeepsTheRecordingForItsOwner() async throws {
    let (aliceRow, bobRow) = try await makeLiveRowsWithOneNumber(strategy: .localSegments)
    let state = makeState()
    state.sttSession.activeMode = .local
    state.isTranscribing = true
    state.currentSessionId = aliceRow
    state.handleBackendSegments([segment("alice's words")])
    await state.flushTranscriptPersistence()

    let recording = RecordingOwnerScope.binding
    await Self.signIn(bob)
    RecordingOwnerScope.resume(recording) {
      state.handleBackendSegments([segment("alice's last words")])
    }
    await state.stopTranscription()?.value

    XCTAssertFalse(state.isTranscribing)
    XCTAssertNil(state.currentSessionId)
    try await assertUntouched(bobRow)

    await Self.signIn(alice)
    let account = try XCTUnwrap(RecordingOwnerScope.session)
    try await RecordingOwnerScope.$authorization.withValue(account) {
      try await TranscriptionRetryService.shared.recoverAbandonedRecordingSessions(
        createdOnOrAfter: .distantPast, now: Date().addingTimeInterval(601))
      await ConversationFinalizationService.shared.recoverPendingFinalizations()
    }
    XCTAssertEqual(AccountChangeUploadStub.uploadedClientIDs, ["alice-live"])
  }

  func testAnAccountChangeStopsTheRecording() async throws {
    let state = makeState()
    state.sttSession.activeMode = .cloud
    state.isTranscribing = true
    await Self.signIn(bob)
    XCTAssertFalse(state.isTranscribing)
  }

  func testAudioIsCarriedOnlyIntoTheSameAccountsNextRecording() async throws {
    let audio = Data([1, 2, 3])
    let owner = RecordingOwnerScope.binding
    var replay = Data()
    RecordingOwnerScope.resume(owner) { replay = audio }
    XCTAssertEqual(replay, audio)
    await Self.signIn(bob)
    replay = Data()
    RecordingOwnerScope.resume(owner) { replay = audio }
    XCTAssertTrue(replay.isEmpty)
  }

  func testAFinishIsNotRetriedOnceItsAccountLeft() async throws {
    var attempts = 0
    let finished = await AppState.finishStoppedSession(
      id: 1, reason: .userStop, finishedAt: nil,
      finish: { _, _, _ in
        attempts += 1
        throw CancellationError()
      }, pause: { _ in })
    XCTAssertFalse(finished)
    XCTAssertEqual(attempts, 1)
  }

  // MARK: - Helpers

  /// What the meeting-ready notification carried, and the account its observers ran for.
  private final class WokenMeetings: @unchecked Sendable {
    let first = XCTestExpectation(description: "a meeting wake")
    private(set) var conversationIDs: [String] = []
    private(set) var accounts: [RuntimeOwnerAuthorizationSnapshot?] = []
    private var observer: NSObjectProtocol?

    init() {
      first.assertForOverFulfill = false
      observer = NotificationCenter.default.addObserver(
        forName: .desktopMeetingConversationDidComplete, object: nil, queue: .main
      ) { [weak self] note in
        guard let self, let completion = note.object as? MeetingCompletionNotification else { return }
        self.conversationIDs += completion.conversationIDs
        self.accounts.append(RecordingOwnerScope.authorization)
        self.first.fulfill()
      }
    }

    func stop() {
      if let observer { NotificationCenter.default.removeObserver(observer) }
    }
  }

  private func makeState() -> AppState {
    let state = AppState()
    state.servicesCoordinator.removeLifecycleObservers()
    state.notificationHealthTimer?.invalidate()
    return state
  }

  private func segment(_ text: String) -> TranscriptionService.BackendSegment {
    TranscriptionService.BackendSegment(
      id: text, text: text, speaker: "SPEAKER_00", speaker_id: 0, is_user: true, person_id: nil, start: 0, end: 1,
      translations: nil)
  }

  private func pendingScreenRows() async throws -> Int {
    let pool = await RewindDatabase.shared.getDatabaseQueue()
    return try await XCTUnwrap(pool).read { database in
      try Int.fetchOne(database, sql: "SELECT COUNT(*) FROM screenshots WHERE screenActivitySyncState = 0") ?? -1
    }
  }

  /// A row still in `recording`, dated before this process started.
  private func makeUnfinishedRecording(clientID: String) async throws -> Int64 {
    let storage = TranscriptionStorage.shared
    let id = try await storage.startSession(
      source: "desktop", clientConversationId: clientID, finalizationStrategy: .localSegments)
    try await storage.appendSegment(sessionId: id, speaker: 0, text: "words", startTime: 0, endTime: 1)
    let earlier = CaptureLaunchContext.launchedAt.addingTimeInterval(-60 * 60)
    try await storage.ensureInitialized().write { database in
      try database.execute(
        sql: "UPDATE transcription_sessions SET startedAt = ?, createdAt = ?, updatedAt = ? WHERE id = ?",
        arguments: [earlier, earlier, earlier, id])
    }
    return id
  }

  private func setWordsEnd(_ end: TimeInterval, of id: Int64) async throws {
    try await TranscriptionStorage.shared.ensureInitialized().write { database in
      try database.execute(
        sql: "UPDATE transcription_segments SET endTime = ? WHERE sessionId = ?", arguments: [end, id])
    }
  }

  /// Bob and then Alice each have a live row with the same number. Ends signed in as Alice.
  private func makeLiveRowsWithOneNumber(
    strategy: TranscriptionFinalizationStrategy
  ) async throws -> (alice: Int64, bob: Int64) {
    await Self.signIn(bob)
    let bobRow = try await TranscriptionStorage.shared.startSession(
      source: "desktop", clientConversationId: "bob-live", finalizationStrategy: strategy)
    await Self.signIn(alice)
    let aliceRow = try await TranscriptionStorage.shared.startSession(
      source: "desktop", clientConversationId: "alice-live", finalizationStrategy: strategy)
    XCTAssertEqual(aliceRow, bobRow, "the case needs two rows with one number")
    // Recovery rejects an end in the future, so the one-second segment needs an earlier start.
    try await TranscriptionStorage.shared.ensureInitialized().write { database in
      try database.execute(
        sql: "UPDATE transcription_sessions SET startedAt = ? WHERE id = ?",
        arguments: [Date().addingTimeInterval(-5), aliceRow])
    }
    return (aliceRow, bobRow)
  }

  private func assertUntouched(_ id: Int64) async throws {
    let row = try await session(id)
    XCTAssertEqual(row.clientConversationId, "bob-live")
    XCTAssertEqual(row.status, .recording)
    XCTAssertNil(row.backendId)
    let words = try await TranscriptionStorage.shared.getSegmentCount(sessionId: id)
    XCTAssertEqual(words, 0)
  }

  private func assertAliceCanStillRecover(_ id: Int64, uploads: [String]) async throws {
    await setSummaryStep {}
    await Self.signIn(alice)
    let waiting = try await session(id)
    XCTAssertFalse(waiting.backendSynced)
    let segments = try await TranscriptionStorage.shared.getSegmentCount(sessionId: id)
    XCTAssertEqual(segments, 1)

    // The interrupted attempt left its claim on the row; recovery takes a stale claim over.
    let pool = await RewindDatabase.shared.getDatabaseQueue()
    try await XCTUnwrap(pool).write { database in
      try database.execute(
        sql: "UPDATE transcription_sessions SET updatedAt = ? WHERE id = ?",
        arguments: [Date().addingTimeInterval(-2 * 60 * 60), id])
    }
    // Two passes of the timer: the first may only find that the cloud has no copy.
    for _ in 0..<2 { await ConversationFinalizationService.shared.recoverPendingFinalizations() }

    XCTAssertEqual(AccountChangeUploadStub.uploadedClientIDs, uploads)
    let done = try await session(id)
    XCTAssertTrue(done.backendSynced)
    XCTAssertEqual(done.backendId, "server-alice-meeting")
  }

  private func setSummaryStep(_ step: @escaping @Sendable () async -> Void) async {
    await ConversationFinalizationService.shared.setLocalProjectionHooksForTesting(
      LocalProjectionTestHooks(
        flagEnabled: true, entitlement: .planGated, thermalState: .nominal,
        summarizer: SwitchingSummarizer(duringSummary: step)))
  }

  private func makeExhaustedCloudMeeting(clientID: String, backendID: String) async throws -> Int64 {
    let storage = TranscriptionStorage.shared
    let id = try await storage.startSession(
      source: "desktop", clientConversationId: clientID, conversationRole: .meeting,
      finalizationStrategy: .cloudReconcile)
    try await storage.bindBackendConversation(id: id, backendId: backendID)
    try await storage.appendSegment(sessionId: id, speaker: 0, text: "words of \(clientID)", startTime: 0, endTime: 1)
    try await storage.finishSession(id: id, reason: .userStop)
    try await storage.markSessionFailed(id: id, error: "session_reconciliation_failed")
    for _ in 0..<5 { try await storage.incrementRetryCount(id: id) }
    return id
  }

  private func session(_ id: Int64) async throws -> TranscriptionSessionRecord {
    let session = try await TranscriptionStorage.shared.getSession(id: id)
    return try XCTUnwrap(session)
  }

  private func directory(of owner: String) -> URL {
    FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
      .appendingPathComponent("Omi/\(owner)", isDirectory: true)
  }

  /// The real account boundary, including the local database; only voice and the agent are left out.
  nonisolated private static func signIn(_ owner: String?, deadline: TimeInterval = 10) async {
    do {
      try await RuntimeOwnerIdentity.performEffectiveOwnerTransition(
        allowAutomationOverride: true,
        plannedNextOwner: { _, _ in owner },
        quiesceCapture: { await AppState.current?.quiesceCaptureForOwnerTransition(deadline: deadline) },
        quiesceVoice: { _, _ in },
        revokeKernelOwner: { _, _ in },
        ownerDidChange: {},
        { defaults in
          // omi-test-quality: shared-defaults -- integration: the account boundary reads the shared domain
          if let owner { defaults.set(owner, forKey: .authUserId) } else { defaults.removeObject(forKey: .authUserId) }
          defaults.removeObject(forKey: .automationOwnerOverride)
        })
    } catch {
      XCTFail("account change failed: \(error)")
    }
  }
}
