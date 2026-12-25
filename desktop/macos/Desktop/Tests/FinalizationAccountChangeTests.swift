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
  }

  override func tearDown() async throws {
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

  // MARK: - Helpers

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
  nonisolated private static func signIn(_ owner: String?) async {
    do {
      try await RuntimeOwnerIdentity.performEffectiveOwnerTransition(
        allowAutomationOverride: true,
        plannedNextOwner: { _, _ in owner },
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
