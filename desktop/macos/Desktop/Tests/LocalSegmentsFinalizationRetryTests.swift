import GRDB
import XCTest

@testable import Omi_Computer

private enum LocalUploadStubMode: Sendable {
  case offline
  case httpStatus(Int)
  case success
  case deleted
}

/// Scripted `/v1/conversations/from-segments`: success returns `backend-<client_conversation_id>`.
/// Conversation reads answer what a test scripted; every other path is a 404 so hydration fails open.
private final class LocalUploadRetryURLStub: URLProtocol, @unchecked Sendable {
  private static let lock = NSLock()
  private nonisolated(unsafe) static var _mode: LocalUploadStubMode = .success
  private nonisolated(unsafe) static var _uploadBodies: [Data] = []
  private nonisolated(unsafe) static var _reads: [String: (statusCode: Int, body: Data)] = [:]
  private nonisolated(unsafe) static var _requests: [URLRequest] = []

  static var requests: [URLRequest] {
    lock.lock()
    defer { lock.unlock() }
    return _requests
  }

  static func setRead(path: String, statusCode: Int, body: Data = Data("{}".utf8)) {
    lock.lock()
    _reads[path] = (statusCode, body)
    lock.unlock()
  }

  private static func recordRequest(_ request: URLRequest) -> (statusCode: Int, body: Data)? {
    lock.lock()
    defer { lock.unlock() }
    _requests.append(request)
    return request.url.flatMap { _reads[$0.path] }
  }

  static var uploadBodies: [Data] {
    lock.lock()
    defer { lock.unlock() }
    return _uploadBodies
  }

  static var isDeleted: Bool {
    lock.lock()
    defer { lock.unlock() }
    if case .deleted = _mode { return true }
    return false
  }

  static func setMode(_ mode: LocalUploadStubMode) {
    lock.lock()
    _mode = mode
    lock.unlock()
  }

  static func reset() {
    lock.lock()
    _mode = .success
    _uploadBodies.removeAll()
    _reads.removeAll()
    _requests.removeAll()
    lock.unlock()
  }

  private static func recordUpload(_ body: Data?) -> LocalUploadStubMode {
    lock.lock()
    defer { lock.unlock() }
    _uploadBodies.append(body ?? Data())
    return _mode
  }

  private static func bodyData(from request: URLRequest) -> Data? {
    if let body = request.httpBody {
      return body
    }
    guard let stream = request.httpBodyStream else {
      return nil
    }

    stream.open()
    defer { stream.close() }

    var data = Data()
    let bufferSize = 4096
    let buffer = UnsafeMutablePointer<UInt8>.allocate(capacity: bufferSize)
    defer { buffer.deallocate() }

    while stream.hasBytesAvailable {
      let readCount = stream.read(buffer, maxLength: bufferSize)
      if readCount > 0 {
        data.append(buffer, count: readCount)
      } else {
        break
      }
    }

    return data.isEmpty ? nil : data
  }

  override class func canInit(with request: URLRequest) -> Bool { true }
  override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

  override func startLoading() {
    guard let url = request.url else { return }
    let read = Self.recordRequest(request)
    guard url.path == "/v1/conversations/from-segments" else {
      respond(
        url: url, statusCode: read?.statusCode ?? 404, body: read?.body ?? Data(#"{"detail":"not found"}"#.utf8))
      return
    }
    let body = Self.bodyData(from: request)
    switch Self.recordUpload(body) {
    case .offline:
      client?.urlProtocol(self, didFailWithError: URLError(.notConnectedToInternet))
    case .httpStatus(let statusCode):
      respond(url: url, statusCode: statusCode, body: Data(#"{"detail":"stubbed upload failure"}"#.utf8))
    case .success, .deleted:
      let json = body.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
      let clientConversationId = json?["client_conversation_id"] as? String ?? "unknown"
      let response: [String: Any] = [
        "id": "backend-\(clientConversationId)",
        "status": Self.isDeleted ? "deleted" : "processing",
        "discarded": false,
      ]
      let responseBody = (try? JSONSerialization.data(withJSONObject: response)) ?? Data()
      respond(url: url, statusCode: 200, body: responseBody)
    }
  }

  private func respond(url: URL, statusCode: Int, body: Data) {
    guard let response = HTTPURLResponse(url: url, statusCode: statusCode, httpVersion: nil, headerFields: nil)
    else { return }
    client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
    client?.urlProtocol(self, didLoad: body)
    client?.urlProtocolDidFinishLoading(self)
  }

  override func stopLoading() {}
}

/// Storage stamps `updatedAt` with the real time, so the injected clock is "real now + elapsed".
private final class ElapsedTimeClock: @unchecked Sendable {
  private let lock = NSLock()
  private var elapsed: TimeInterval = 0

  var now: Date {
    lock.lock()
    defer { lock.unlock() }
    return Date().addingTimeInterval(elapsed)
  }

  func setElapsed(_ seconds: TimeInterval) {
    lock.lock()
    elapsed = seconds
    lock.unlock()
  }
}

private actor NetworkPathFlag {
  private(set) var isOnline = true

  func set(_ online: Bool) {
    isOnline = online
  }
}

final class LocalSegmentsFinalizationRetryTests: XCTestCase {
  private var ownerFixture: RuntimeOwnerAuthorityTestFixture?
  private var userDir: URL?
  private let clock = ElapsedTimeClock()
  private let network = NetworkPathFlag()

  override func setUp() async throws {
    try await super.setUp()
    let testUserId = "local-segments-retry-test-\(UUID().uuidString)"
    await RewindDatabase.shared.close()
    await TranscriptionStorage.shared.invalidateCache()
    RewindDatabase.currentUserId = testUserId
    await RewindDatabase.shared.configure(userId: testUserId)
    try await RewindDatabase.shared.initialize()
    // Finalization runs only for the signed-in account whose database is open.
    ownerFixture = await RuntimeOwnerAuthorityTestFixture()
    await ownerFixture?.establish(authOwnerID: testUserId)

    let appSupport = try XCTUnwrap(
      FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
    )
    userDir =
      appSupport
      .appendingPathComponent("Omi", isDirectory: true)
      .appendingPathComponent(testUserId, isDirectory: true)

    LocalUploadRetryURLStub.reset()
    setenv("OMI_PYTHON_API_URL", "https://local-segments-retry.test/", 1)
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [LocalUploadRetryURLStub.self]
    let client = APIClient(session: URLSession(configuration: config))
    await client.setTestAuthHeader("Bearer test-token")
    let service = ConversationFinalizationService.shared
    await service.setAPIClientForTesting(client)
    let clock = self.clock
    await service.setClockForTesting { clock.now }
    let network = self.network
    await service.setNetworkReachabilityForTesting { await network.isOnline }
  }

  override func tearDown() async throws {
    await ownerFixture?.restore()
    let service = ConversationFinalizationService.shared
    await service.setAPIClientForTesting(nil)
    await service.setClockForTesting(nil)
    await service.setNetworkReachabilityForTesting(nil)
    unsetenv("OMI_PYTHON_API_URL")
    LocalUploadRetryURLStub.reset()
    await RewindDatabase.shared.close()
    await TranscriptionStorage.shared.invalidateCache()
    RewindDatabase.currentUserId = nil
    if let userDir {
      try? FileManager.default.removeItem(at: userDir)
    }
    try await super.tearDown()
  }

  func testTombstoneAcknowledgementPurgesSessionAndStopsRetrying() async throws {
    let id = try await makeFinishedLocalSession(clientConversationId: "deleted-session")
    LocalUploadRetryURLStub.setMode(.deleted)
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    let session = try await TranscriptionStorage.shared.getSession(id: id)
    XCTAssertNil(session)
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 1)
  }

  // MARK: - State machine

  func testLocalUploadPreservesSameSpeakerUtteranceWindows() async throws {
    let sessionId = try await TranscriptionStorage.shared.startSession(
      source: "desktop",
      clientConversationId: "same-speaker-windows",
      finalizationStrategy: .localSegments
    )
    let windows: [(Double, Double)] = [(0, 2), (3, 5), (300, 302), (6_560, 6_565)]
    for (index, window) in windows.enumerated() {
      try await TranscriptionStorage.shared.appendSegment(
        sessionId: sessionId, speaker: 0, text: "utterance-\(index)",
        startTime: window.0, endTime: window.1
      )
    }
    try await TranscriptionStorage.shared.finishSession(id: sessionId, reason: .userStop)

    await ConversationFinalizationService.shared.recoverPendingFinalizations()

    let body = try XCTUnwrap(LocalUploadRetryURLStub.uploadBodies.first)
    let json = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
    let uploaded = try XCTUnwrap(json["transcript_segments"] as? [[String: Any]])
    XCTAssertEqual(uploaded.count, windows.count)
    XCTAssertEqual(uploaded.compactMap { $0["start"] as? Double }, windows.map { $0.0 })
    XCTAssertEqual(uploaded.compactMap { $0["end"] as? Double }, windows.map { $0.1 })
    XCTAssertEqual(uploaded.compactMap { $0["text"] as? String }, (0..<windows.count).map { "utterance-\($0)" })
    XCTAssertEqual(uploaded.compactMap { $0["speaker_id"] as? Int }, Array(repeating: 0, count: windows.count))
  }

  func testLegacyUploadRetainsBackendSegmentLimitWithoutCollapsingRecording() async throws {
    let sessionId = try await TranscriptionStorage.shared.startSession(
      source: "desktop",
      clientConversationId: "same-speaker-over-limit",
      finalizationStrategy: .localSegments
    )
    for index in 0..<501 {
      try await TranscriptionStorage.shared.appendSegment(
        sessionId: sessionId, speaker: 0, text: "utterance-\(index)",
        startTime: Double(index * 2), endTime: Double(index * 2 + 1)
      )
    }
    try await TranscriptionStorage.shared.finishSession(id: sessionId, reason: .userStop)

    await ConversationFinalizationService.shared.recoverPendingFinalizations()

    let body = try XCTUnwrap(LocalUploadRetryURLStub.uploadBodies.first)
    let json = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
    let uploaded = try XCTUnwrap(json["transcript_segments"] as? [[String: Any]])
    XCTAssertEqual(uploaded.count, 500)
    let text = uploaded.compactMap { $0["text"] as? String }.joined(separator: " ")
    XCTAssertEqual(text.split(separator: " ").count, 501)
    XCTAssertEqual(uploaded.first?["start"] as? Double, 0)
    XCTAssertEqual(uploaded.last?["end"] as? Double, 1_001)
    XCTAssertTrue(uploaded.allSatisfy { ($0["speaker_id"] as? Int) == 0 })
  }

  func testLocalSegmentsSessionOutlivesFiveFailuresAndOfflineThenUploads() async throws {
    let service = ConversationFinalizationService.shared
    let sessionId = try await makeFinishedLocalSession(clientConversationId: "local-retry-recording")

    // Backend brownout: five counted failures, each after its backoff has elapsed.
    LocalUploadRetryURLStub.setMode(.httpStatus(503))
    for attempt in 1...5 {
      clock.setElapsed(2 * 60 * 60)
      await service.recoverPendingFinalizations()
      let session = try await requireSession(sessionId)
      XCTAssertEqual(session.status, .failed, "attempt \(attempt)")
      XCTAssertEqual(session.retryCount, attempt, "attempt \(attempt)")
      XCTAssertFalse(session.backendSynced, "attempt \(attempt)")
    }
    XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 5)

    let queued = try await TranscriptionStorage.shared.getSessionsNeedingFinalization()
    XCTAssertTrue(
      queued.contains { $0.id == sessionId },
      "exhausting the cloud retry budget must not strand the only copy of a local transcript"
    )

    // Backoff still applies after the old budget: no time has passed since the last failure.
    clock.setElapsed(0)
    await service.recoverPendingFinalizations()
    XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 5)

    // Offline: the reachability gate prevents the attempt entirely.
    await network.set(false)
    LocalUploadRetryURLStub.setMode(.offline)
    clock.setElapsed(2 * 60 * 60)
    await service.recoverPendingFinalizations()
    XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 5, "no attempt while the path monitor is offline")
    var session = try await requireSession(sessionId)
    XCTAssertEqual(session.retryCount, 5)

    // The path monitor reports a network but requests still cannot leave the machine.
    await network.set(true)
    await service.recoverPendingFinalizations()
    XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 6)
    session = try await requireSession(sessionId)
    XCTAssertEqual(session.status, .failed)
    XCTAssertEqual(session.retryCount, 5, "offline failures do not spend retry budget")

    // Network recovery: the next due attempt uploads and completes the session.
    LocalUploadRetryURLStub.setMode(.success)
    clock.setElapsed(2 * 60 * 60)
    await service.recoverPendingFinalizations()

    session = try await requireSession(sessionId)
    XCTAssertEqual(session.status, .completed)
    XCTAssertTrue(session.backendSynced)
    XCTAssertEqual(session.backendId, "backend-local-retry-recording")
    XCTAssertEqual(session.retryCount, 0)
    XCTAssertNil(session.lastError)

    let bodies = LocalUploadRetryURLStub.uploadBodies
    XCTAssertEqual(bodies.count, 7)
    for body in bodies {
      let json = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
      XCTAssertEqual(
        json["client_conversation_id"] as? String,
        "local-retry-recording",
        "every retry must carry the same idempotency key"
      )
    }
  }

  func testPermanentRejectionStaysQueuedAndRetriesHourly() async throws {
    let service = ConversationFinalizationService.shared
    let sessionId = try await makeFinishedLocalSession(clientConversationId: "local-rejected-recording")

    LocalUploadRetryURLStub.setMode(.httpStatus(422))
    await service.recoverPendingFinalizations()

    var session = try await requireSession(sessionId)
    XCTAssertEqual(session.status, .failed)
    XCTAssertEqual(session.retryCount, 1)
    XCTAssertTrue(session.hasPermanentFinalizationFailure)
    XCTAssertEqual(session.retryBackoffSeconds, FinalizationRetryPolicy.maxBackoffSeconds)
    let queued = try await TranscriptionStorage.shared.getSessionsNeedingFinalization()
    XCTAssertTrue(queued.contains { $0.id == sessionId }, "rejected uploads stay visible to recovery")

    // A transient failure at retryCount 1 would be due after two minutes; a rejection waits the hour.
    clock.setElapsed(30 * 60)
    await service.recoverPendingFinalizations()
    XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 1)

    LocalUploadRetryURLStub.setMode(.success)
    clock.setElapsed(FinalizationRetryPolicy.maxBackoffSeconds + 60)
    await service.recoverPendingFinalizations()

    session = try await requireSession(sessionId)
    XCTAssertEqual(session.status, .completed)
    XCTAssertTrue(session.backendSynced)
    XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 2)
  }

  func testRecoveryQueryPicksUpLocalSessionsStrandedByTheOldBudget() async throws {
    let strandedLocalId = try await makeFinishedLocalSession(clientConversationId: "stranded-local")
    try await failSession(strandedLocalId, times: 9)

    let legacyNullStrategyId = try await makeFinishedLocalSession(clientConversationId: "stranded-legacy")
    try await failSession(legacyNullStrategyId, times: 5)
    let dbQueue = await RewindDatabase.shared.getDatabaseQueue()
    let db = try XCTUnwrap(dbQueue)
    try await db.write { database in
      try database.execute(
        sql: "UPDATE transcription_sessions SET finalizationStrategy = NULL WHERE id = ?",
        arguments: [legacyNullStrategyId]
      )
    }

    let exhaustedCloudId = try await TranscriptionStorage.shared.startSession(
      source: "desktop",
      finalizationStrategy: .cloudReconcile
    )
    try await TranscriptionStorage.shared.finishSession(id: exhaustedCloudId, reason: .userStop)
    try await failSession(exhaustedCloudId, times: 5)

    let pending = try await TranscriptionStorage.shared.getSessionsNeedingFinalization()
    let ids = Set(pending.compactMap(\.id))
    XCTAssertTrue(ids.contains(strandedLocalId))
    XCTAssertTrue(ids.contains(legacyNullStrategyId))
    XCTAssertFalse(ids.contains(exhaustedCloudId), "a cloud session without saved text keeps its bounded budget")

    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    // Nothing has elapsed since the stranding writes, so every stranded row waits out its backoff.
    XCTAssertTrue(LocalUploadRetryURLStub.uploadBodies.isEmpty)

    clock.setElapsed(2 * 60 * 60)
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    let strandedLocal = try await requireSession(strandedLocalId)
    let legacy = try await requireSession(legacyNullStrategyId)
    XCTAssertEqual(strandedLocal.status, .completed)
    XCTAssertEqual(strandedLocal.backendId, "backend-stranded-local")
    XCTAssertEqual(legacy.status, .completed)
    XCTAssertEqual(legacy.backendId, "backend-stranded-legacy")
    XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 2)
  }

  // MARK: - Cloud-transcribed recordings with saved text

  func testCloudSessionWithSavedTextIsNeverGivenUp() async throws {
    let service = ConversationFinalizationService.shared
    let sessionId = try await makeFinishedCloudSession(clientConversationId: "cloud-recording")
    try await failSession(sessionId, times: 8)

    // The quick attempts are used up, so the next one waits for the capped backoff.
    clock.setElapsed(30 * 60)
    await service.recoverPendingFinalizations()
    XCTAssertTrue(LocalUploadRetryURLStub.uploadBodies.isEmpty)

    LocalUploadRetryURLStub.setMode(.httpStatus(503))
    clock.setElapsed(FinalizationRetryPolicy.maxBackoffSeconds + 60)
    await service.recoverPendingFinalizations()
    var session = try await requireSession(sessionId)
    XCTAssertEqual(session.status, .failed)
    XCTAssertEqual(session.retryCount, 9)
    XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 1, "one attempt sends the recording once")

    LocalUploadRetryURLStub.setMode(.success)
    clock.setElapsed(2 * (FinalizationRetryPolicy.maxBackoffSeconds + 60))
    await service.recoverPendingFinalizations()
    session = try await requireSession(sessionId)
    XCTAssertEqual(session.status, .completed)
    XCTAssertTrue(session.backendSynced)
    XCTAssertEqual(session.backendId, "backend-cloud-recording")
    XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 2)
  }

  func testFirstFallbackAttemptsSendTheRecordingOnceEach() async throws {
    let sessionId = try await makeFinishedCloudSession(clientConversationId: "cloud-recording")
    try await failSession(sessionId, times: 5)
    LocalUploadRetryURLStub.setMode(.httpStatus(503))

    for attempt in 1...3 {
      await ConversationFinalizationService.shared.recoverPendingFinalizations()
      let session = try await requireSession(sessionId)
      XCTAssertEqual(session.retryCount, 5 + attempt)
      XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, attempt)
    }
  }

  func testCloudSessionTheBackendAlreadyHasIsNotSentAgain() async throws {
    let stored: [(status: String, answeredId: String)] = [
      ("completed", "cloud-recording"), ("processing", "cloud-recording"), ("completed", "merged-conversation"),
    ]
    // The first fallback attempt and one long after it.
    for (failures, (status, answeredId)) in [5, 8].flatMap({ failures in stored.map { (failures, $0) } }) {
      LocalUploadRetryURLStub.reset()
      await resetFallbackPacing()
      LocalUploadRetryURLStub.setRead(
        path: "/v1/conversations/cloud-recording", statusCode: 200,
        body: conversationBody(id: answeredId, status: status))
      let sessionId = try await makeFinishedCloudSession(clientConversationId: "cloud-recording")
      try await failSession(sessionId, times: failures)

      clock.setElapsed(FinalizationRetryPolicy.maxBackoffSeconds + 60)
      await ConversationFinalizationService.shared.recoverPendingFinalizations()

      let session = try await requireSession(sessionId)
      XCTAssertEqual(session.status, .completed, status)
      XCTAssertEqual(session.backendId, answeredId, status)
      XCTAssertTrue(LocalUploadRetryURLStub.uploadBodies.isEmpty, status)
      let read = try XCTUnwrap(LocalUploadRetryURLStub.requests.first?.url?.query)
      XCTAssertTrue(read.contains("status_poll=1"), "the check must not count as opening the conversation")
      XCTAssertFalse(LocalUploadRetryURLStub.requests.contains { $0.httpMethod == "POST" }, status)
      try await TranscriptionStorage.shared.deleteSession(id: sessionId)
    }
  }

  func testCloudSessionWaitsWhileTheBackendCannotSayWhetherItHasTheRecording() async throws {
    let sessionId = try await makeFinishedCloudSession(clientConversationId: "cloud-recording")
    try await failSession(sessionId, times: 8)
    LocalUploadRetryURLStub.setRead(path: "/v1/conversations/cloud-recording", statusCode: 500)

    clock.setElapsed(FinalizationRetryPolicy.maxBackoffSeconds + 60)
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    var session = try await requireSession(sessionId)
    XCTAssertEqual(session.status, .failed)
    XCTAssertEqual(session.retryCount, 9)
    XCTAssertTrue(LocalUploadRetryURLStub.uploadBodies.isEmpty)

    LocalUploadRetryURLStub.setRead(path: "/v1/conversations/cloud-recording", statusCode: 404)
    clock.setElapsed(2 * (FinalizationRetryPolicy.maxBackoffSeconds + 60))
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    session = try await requireSession(sessionId)
    XCTAssertEqual(session.status, .completed)
    XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 1)
  }

  func testAnEmptyBackendCopyDoesNotCountAsSaved() async throws {
    for status in ["completed", "processing", "in_progress"] {
      LocalUploadRetryURLStub.reset()
      LocalUploadRetryURLStub.setRead(
        path: "/v1/conversations/cloud-recording", statusCode: 200,
        body: conversationBody(id: "cloud-recording", status: status, text: nil))
      let sessionId = try await makeFinishedCloudSession(clientConversationId: "cloud-recording")
      try await failSession(sessionId, times: 5)

      await ConversationFinalizationService.shared.recoverPendingFinalizations()

      let session = try await requireSession(sessionId)
      XCTAssertEqual(session.backendId, "backend-cloud-recording", status)
      XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 1, status)
      try await TranscriptionStorage.shared.deleteSession(id: sessionId)
    }
  }

  func testUnfinishedBackendCopyIsFinishedInsteadOfSentAgain() async throws {
    let path = "/v1/conversations/cloud-recording"
    LocalUploadRetryURLStub.setRead(
      path: path, statusCode: 200, body: conversationBody(id: "cloud-recording", status: "in_progress"))
    LocalUploadRetryURLStub.setRead(path: path + "/finalize", statusCode: 429)
    let sessionId = try await makeFinishedCloudSession(clientConversationId: "cloud-recording")
    try await failSession(sessionId, times: 5)
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    var session = try await requireSession(sessionId)
    XCTAssertEqual(session.status, .failed)
    XCTAssertTrue(LocalUploadRetryURLStub.uploadBodies.isEmpty, "the backend has the words, so this waits")

    LocalUploadRetryURLStub.setRead(
      path: path + "/finalize", statusCode: 200,
      body: finalizeBody(conversationBody(id: "cloud-recording", status: "processing")))
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    session = try await requireSession(sessionId)
    XCTAssertEqual(session.status, .completed)
    XCTAssertEqual(session.backendId, "cloud-recording")
    XCTAssertTrue(LocalUploadRetryURLStub.uploadBodies.isEmpty)
  }

  /// `/finalize` refuses a person with their own AI keys, so waiting for it would hide the recording.
  func testUnfinishedBackendCopyTheBackendRefusesToFinishIsSentAsText() async throws {
    let path = "/v1/conversations/cloud-recording"
    LocalUploadRetryURLStub.setRead(
      path: path, statusCode: 200, body: conversationBody(id: "cloud-recording", status: "in_progress"))
    LocalUploadRetryURLStub.setRead(path: path + "/finalize", statusCode: 409)
    let sessionId = try await makeFinishedCloudSession(clientConversationId: "cloud-recording")
    try await failSession(sessionId, times: 5)
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    let session = try await requireSession(sessionId)
    XCTAssertEqual(session.backendId, "backend-cloud-recording")
    XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 1)
  }

  func testLockedBackendCopyCountsAsSaved() async throws {
    LocalUploadRetryURLStub.setRead(path: "/v1/conversations/cloud-recording", statusCode: 402)
    let sessionId = try await makeFinishedCloudSession(clientConversationId: "cloud-recording")
    try await failSession(sessionId, times: 5)
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    let session = try await requireSession(sessionId)
    XCTAssertEqual(session.status, .completed)
    XCTAssertEqual(session.backendId, "cloud-recording")
    XCTAssertTrue(LocalUploadRetryURLStub.uploadBodies.isEmpty)
  }

  func testRecordingKnownOnlyByItsBackendIdIsLookedUpBeforeSending() async throws {
    LocalUploadRetryURLStub.setRead(
      path: "/v1/conversations/bound-id", statusCode: 200, body: conversationBody(id: "bound-id", status: "completed"))
    let sessionId = try await makeFinishedCloudSession(clientConversationId: "")
    try await TranscriptionStorage.shared.bindBackendConversation(id: sessionId, backendId: "bound-id")
    try await failSession(sessionId, times: 8)
    clock.setElapsed(FinalizationRetryPolicy.maxBackoffSeconds + 60)
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    let session = try await requireSession(sessionId)
    XCTAssertEqual(session.status, .completed)
    XCTAssertEqual(session.backendId, "bound-id")
    XCTAssertTrue(LocalUploadRetryURLStub.uploadBodies.isEmpty)
  }

  /// Reads answer 404 for the stored recording of an Omi device; only `/finalize` finds it.
  func testDeviceRecordingHiddenFromReadsIsNotSentAgain() async throws {
    LocalUploadRetryURLStub.setRead(
      path: "/v1/conversations/device-recording/finalize", statusCode: 200,
      body: finalizeBody(conversationBody(id: "device-recording", status: "processing", source: "omi")))
    let sessionId = try await makeFinishedSession(
      clientConversationId: "device-recording", strategy: .cloudReconcile, source: "omi")
    try await failSession(sessionId, times: 5)
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    let session = try await requireSession(sessionId)
    XCTAssertEqual(session.status, .completed)
    XCTAssertEqual(session.backendId, "device-recording")
    XCTAssertTrue(LocalUploadRetryURLStub.uploadBodies.isEmpty)
  }

  func testDeletedCloudRecordingIsDroppedOnceTheBackendSaysSo() async throws {
    let sessionId = try await makeFinishedCloudSession(clientConversationId: "cloud-recording")
    try await failSession(sessionId, times: 8)
    LocalUploadRetryURLStub.setMode(.deleted)
    for pass in 1...2 {
      clock.setElapsed(Double(pass) * (FinalizationRetryPolicy.maxBackoffSeconds + 60))
      await ConversationFinalizationService.shared.recoverPendingFinalizations()
    }
    let session = try await TranscriptionStorage.shared.getSession(id: sessionId)
    XCTAssertNil(session)
    XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 1)
  }

  func testRecordingWithOnlyBlankTextIsNotSentForever() async throws {
    let sessionId = try await makeFinishedSession(
      clientConversationId: "blank", strategy: .cloudReconcile, text: " \n\t ")
    try await failSession(sessionId, times: 5)
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    XCTAssertTrue(LocalUploadRetryURLStub.requests.isEmpty)
  }

  func testLargeBacklogIsSentInSmallGroups() async throws {
    let service = ConversationFinalizationService.shared
    for index in 0..<7 {
      let sessionId = try await makeFinishedCloudSession(clientConversationId: "backlog-\(index)")
      try await failSession(sessionId, times: 8)
    }
    let firstPass = FinalizationRetryPolicy.maxBackoffSeconds + 60
    clock.setElapsed(firstPass)
    await service.recoverPendingFinalizations()
    XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 5)
    let sent = try LocalUploadRetryURLStub.uploadBodies.map { body in
      try XCTUnwrap((JSONSerialization.jsonObject(with: body) as? [String: Any])?["client_conversation_id"] as? String)
    }
    XCTAssertEqual(sent, (0..<5).map { "backlog-\($0)" }, "the longest wait goes first")

    clock.setElapsed(firstPass + 60)
    await service.recoverPendingFinalizations()
    XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 5)

    clock.setElapsed(firstPass + ConversationFinalizationService.LocalFallbackBudget.backlogInterval + 1)
    await service.recoverPendingFinalizations()
    XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 7)
  }

  func testThrottledUploadEndsTheFallbackPass() async throws {
    for index in 0..<3 {
      let sessionId = try await makeFinishedCloudSession(clientConversationId: "waiting-\(index)")
      try await failSession(sessionId, times: 5)
    }
    LocalUploadRetryURLStub.setMode(.httpStatus(429))
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 1)
  }

  // MARK: - Policy

  func testFailureClassification() {
    XCTAssertEqual(FinalizationFailureClass.classify(URLError(.notConnectedToInternet)), .offline)
    XCTAssertEqual(FinalizationFailureClass.classify(URLError(.networkConnectionLost)), .offline)
    XCTAssertEqual(FinalizationFailureClass.classify(URLError(.cannotFindHost)), .offline)
    XCTAssertEqual(FinalizationFailureClass.classify(URLError(.timedOut)), .transient)
    XCTAssertEqual(FinalizationFailureClass.classify(APIError.httpError(statusCode: 503)), .transient)
    XCTAssertEqual(FinalizationFailureClass.classify(APIError.httpError(statusCode: 429)), .transient)
    XCTAssertEqual(FinalizationFailureClass.classify(APIError.httpError(statusCode: 401)), .transient)
    XCTAssertEqual(FinalizationFailureClass.classify(APIError.unauthorized), .transient)
    XCTAssertEqual(FinalizationFailureClass.classify(APIError.httpError(statusCode: 400)), .permanent)
    XCTAssertEqual(FinalizationFailureClass.classify(APIError.httpError(statusCode: 422)), .permanent)
    XCTAssertEqual(
      FinalizationFailureClass.classify(TranscriptionStorageError.invalidState("local write rejected")),
      .transient
    )
  }

  func testBackoffIsCappedAtOneHour() {
    let schedule = [0, 1, 2, 3, 4, 5, 6, 7, 50, Int.max].map {
      FinalizationRetryPolicy.backoffSeconds(retryCount: $0, permanentFailure: false)
    }
    XCTAssertEqual(schedule, [60, 120, 240, 480, 960, 1920, 3600, 3600, 3600, 3600])
    XCTAssertEqual(FinalizationRetryPolicy.backoffSeconds(retryCount: 0, permanentFailure: true), 3600)
  }

  func testExhaustedCloudSessionsSkipBackoffButLocalSessionsDoNot() {
    let now = Date()
    let local = TranscriptionSessionRecord(
      source: "desktop",
      status: .failed,
      retryCount: 7,
      updatedAt: now,
      finalizationStrategy: .localSegments
    )
    XCTAssertTrue(local.canRetry)
    XCTAssertFalse(ConversationFinalizationService.isDueForRecovery(local, now: now, maxRetries: 5))
    XCTAssertTrue(
      ConversationFinalizationService.isDueForRecovery(local, now: now.addingTimeInterval(3600), maxRetries: 5)
    )

    let cloud = TranscriptionSessionRecord(
      source: "desktop",
      status: .failed,
      retryCount: 5,
      updatedAt: now,
      finalizationStrategy: .cloudReconcile
    )
    XCTAssertFalse(cloud.canRetry)
    XCTAssertTrue(ConversationFinalizationService.isDueForRecovery(cloud, now: now, maxRetries: 5))

    var laterCloud = cloud
    laterCloud.retryCount = 8
    XCTAssertFalse(ConversationFinalizationService.isDueForRecovery(laterCloud, now: now, maxRetries: 5))
    XCTAssertTrue(
      ConversationFinalizationService.isDueForRecovery(laterCloud, now: now.addingTimeInterval(3600), maxRetries: 5)
    )
    // The clock was ahead at the last attempt.
    for session in [local, laterCloud] {
      XCTAssertTrue(
        ConversationFinalizationService.isDueForRecovery(session, now: now.addingTimeInterval(-86400), maxRetries: 5))
    }
  }

  // MARK: - Helpers

  private func makeFinishedLocalSession(clientConversationId: String) async throws -> Int64 {
    try await makeFinishedSession(clientConversationId: clientConversationId, strategy: .localSegments)
  }

  private func makeFinishedCloudSession(clientConversationId: String) async throws -> Int64 {
    try await makeFinishedSession(clientConversationId: clientConversationId, strategy: .cloudReconcile)
  }

  private func resetFallbackPacing() async {
    let clock = self.clock
    await ConversationFinalizationService.shared.setClockForTesting { clock.now }
  }

  private func finalizeBody(_ conversation: Data) -> Data {
    Data(#"{"conversation":"#.utf8) + conversation + Data(#","messages":[]}"#.utf8)
  }

  private func conversationBody(
    id: String, status: String, source: String = "desktop", text: String? = "stored words"
  ) -> Data {
    let segment = #"{"text":"\#(text ?? "")","speaker":"SPEAKER_00","speaker_id":0,"is_user":false,"start":0,"end":1}"#
    return Data(
      """
      {
        "id": "\(id)",
        "created_at": "2026-07-07T10:00:00Z",
        "started_at": "2026-07-07T10:00:00Z",
        "finished_at": "2026-07-07T10:01:00Z",
        "structured": {
          "title": "Stored recording", "overview": "", "emoji": "", "category": "other",
          "action_items": [], "events": []
        },
        "status": "\(status)",
        "source": "\(source)",
        "transcript_segments": [\(text == nil ? "" : segment)],
        "discarded": false,
        "deleted": false,
        "starred": false,
        "deferred": false
      }
      """.utf8)
  }

  private func makeFinishedSession(
    clientConversationId: String,
    strategy: TranscriptionFinalizationStrategy,
    source: String = "desktop",
    text: String? = nil
  ) async throws -> Int64 {
    let sessionId = try await TranscriptionStorage.shared.startSession(
      source: source,
      clientConversationId: clientConversationId,
      finalizationStrategy: strategy
    )
    try await TranscriptionStorage.shared.appendSegment(
      sessionId: sessionId,
      speaker: 0,
      text: text ?? "saved transcript for \(clientConversationId)",
      startTime: 0,
      endTime: 1
    )
    try await TranscriptionStorage.shared.finishSession(id: sessionId, reason: .userStop)
    return sessionId
  }

  private func failSession(_ sessionId: Int64, times: Int) async throws {
    try await TranscriptionStorage.shared.markSessionFailed(id: sessionId, error: "from-segments failed")
    for _ in 0..<times {
      try await TranscriptionStorage.shared.incrementRetryCount(id: sessionId)
    }
  }

  private func requireSession(_ sessionId: Int64) async throws -> TranscriptionSessionRecord {
    let session = try await TranscriptionStorage.shared.getSession(id: sessionId)
    return try XCTUnwrap(session)
  }
}
