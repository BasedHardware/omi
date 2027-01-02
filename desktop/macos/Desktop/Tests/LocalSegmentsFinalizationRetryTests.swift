import GRDB
import XCTest

@testable import Omi_Computer

private enum LocalUploadStubMode: Sendable {
  case offline
  case httpStatus(Int)
  case success
  case deleted
  case textNotStored
}

/// Scripted `/v1/conversations/from-segments`: success returns `backend-<client_conversation_id>`, and
/// every other path is a 404 so hydration fails open, unless `setServerCopy` scripted that conversation.
private final class LocalUploadRetryURLStub: URLProtocol, @unchecked Sendable {
  private static let lock = NSLock()
  private nonisolated(unsafe) static var _mode: LocalUploadStubMode = .success
  private nonisolated(unsafe) static var _uploadBodies: [Data] = []
  private nonisolated(unsafe) static var _readIds: [String] = []
  private nonisolated(unsafe) static var _serverCopies: [String: (code: Int, status: String, words: String?)] = [:]

  static var uploadBodies: [Data] {
    lock.lock()
    defer { lock.unlock() }
    return _uploadBodies
  }

  /// The conversations that were asked for, in order.
  static var readIds: [String] {
    lock.lock()
    defer { lock.unlock() }
    return _readIds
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
    _readIds.removeAll()
    _serverCopies.removeAll()
    lock.unlock()
  }

  static var uploadedClientIds: [String] {
    uploadBodies.compactMap {
      (try? JSONSerialization.jsonObject(with: $0) as? [String: Any])?["client_conversation_id"] as? String
    }
  }

  /// `id` is the last part of the path, so `finalize` scripts that call.
  static func setServerCopy(
    id: String, statusCode: Int, status: String = "completed", text: String? = "hello", namesWords: Bool = true
  ) {
    let words = text.map { #"{"id":"s","text":"\#($0)","speaker":"SPEAKER_00","is_user":true,"start":0,"end":1}"# }
    lock.lock()
    _serverCopies[id] = (statusCode, status, namesWords ? words ?? "" : nil)
    lock.unlock()
  }

  private static func serverCopy(path: String) -> (code: Int, status: String, words: String?)? {
    lock.lock()
    defer { lock.unlock() }
    return _serverCopies[(path as NSString).lastPathComponent]
  }

  private static func recordRead(_ id: String) {
    lock.lock()
    _readIds.append(id)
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
    if request.httpMethod == "GET" { Self.recordRead(url.lastPathComponent) }
    if let copy = Self.serverCopy(path: url.path) {
      let finishes = url.lastPathComponent == "finalize"
      let id = (finishes ? url.deletingLastPathComponent() : url).lastPathComponent
      let body =
        #"{"id":"\#(id)","created_at":"2026-07-07T10:00:00Z","started_at":"2026-07-07T10:00:00Z","#
        + #""finished_at":"2026-07-07T10:01:00Z","structured":{"title":"","overview":"","emoji":"","#
        + #""category":"other","action_items":[],"events":[]},"status":"\#(copy.status)","source":"desktop","#
        + (copy.words.map { #""transcript_segments":[\#($0)],"# } ?? "")
        + #""discarded":false,"deleted":false,"starred":false,"deferred":false}"#
      respond(
        url: url, statusCode: copy.code, body: Data((finishes ? #"{"conversation":\#(body)}"# : body).utf8))
      return
    }
    guard url.path == "/v1/conversations/from-segments" else {
      respond(url: url, statusCode: 404, body: Data(#"{"detail":"not found"}"#.utf8))
      return
    }
    let body = Self.bodyData(from: request)
    switch Self.recordUpload(body) {
    case .offline:
      client?.urlProtocol(self, didFailWithError: URLError(.notConnectedToInternet))
    case .httpStatus(let statusCode):
      respond(url: url, statusCode: statusCode, body: Data(#"{"detail":"stubbed upload failure"}"#.utf8))
    case .textNotStored:
      let body = #"{"detail":{"code":"recording_text_not_stored","message":"Words of this recording were deleted."}}"#
      respond(url: url, statusCode: 422, body: Data(body.utf8))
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
    XCTAssertFalse(ids.contains(exhaustedCloudId), "cloud sessions keep their bounded budget")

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

  func testCloudRecordingWithSavedTextIsNeverGivenUp() async throws {
    let service = ConversationFinalizationService.shared
    let sessionId = try await makeExhaustedCloudSession(clientConversationId: "given-up-cloud", failures: 12)

    LocalUploadRetryURLStub.setMode(.httpStatus(503))
    clock.setElapsed(2 * 60 * 60)
    await service.recoverPendingFinalizations()
    XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 1, "one attempt sends the text once")
    var session = try await requireSession(sessionId)
    XCTAssertEqual(session.retryCount, 13)

    clock.setElapsed(0)
    await service.recoverPendingFinalizations()
    XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 1, "the hourly backoff applies")

    LocalUploadRetryURLStub.setMode(.success)
    clock.setElapsed(2 * 60 * 60)
    await service.recoverPendingFinalizations()
    session = try await requireSession(sessionId)
    XCTAssertEqual(session.status, .completed)
    XCTAssertEqual(session.backendId, "backend-given-up-cloud")
  }

  func testCloudRecordingAlreadyOnTheServerIsNotUploadedAgain() async throws {
    let service = ConversationFinalizationService.shared
    let sessionId = try await makeExhaustedCloudSession(clientConversationId: "already-there", failures: 12)

    LocalUploadRetryURLStub.setServerCopy(id: "already-there", statusCode: 503)
    clock.setElapsed(2 * 60 * 60)
    await service.recoverPendingFinalizations()
    XCTAssertTrue(LocalUploadRetryURLStub.uploadBodies.isEmpty, "an outage is not proof that the server lacks it")

    LocalUploadRetryURLStub.setServerCopy(id: "already-there", statusCode: 200)
    await service.recoverPendingFinalizations()
    let session = try await requireSession(sessionId)
    XCTAssertEqual(session.status, .completed)
    XCTAssertEqual(session.backendId, "already-there")
    XCTAssertTrue(LocalUploadRetryURLStub.uploadBodies.isEmpty)
  }

  func testAServerCopyWithoutWordsDoesNotCountAsSaved() async throws {
    for status in ["completed", "in_progress"] {
      LocalUploadRetryURLStub.reset()
      LocalUploadRetryURLStub.setServerCopy(id: "wordless", statusCode: 200, status: status, text: nil)
      let sessionId = try await makeExhaustedCloudSession(clientConversationId: "wordless", failures: 5)
      await ConversationFinalizationService.shared.recoverPendingFinalizations()
      let session = try await requireSession(sessionId)
      XCTAssertEqual(session.backendId, "backend-wordless", status)
      XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 1, status)
      try await TranscriptionStorage.shared.deleteSession(id: sessionId)
    }
  }

  func testAServerCopyThatDoesNotSayWhetherItHasWordsCountsAsSaved() async throws {
    LocalUploadRetryURLStub.setServerCopy(id: "unnamed", statusCode: 200, namesWords: false)
    let sessionId = try await makeExhaustedCloudSession(clientConversationId: "unnamed", failures: 5)
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    let session = try await requireSession(sessionId)
    XCTAssertEqual(session.backendId, "unnamed")
    XCTAssertTrue(LocalUploadRetryURLStub.uploadBodies.isEmpty)
  }

  /// The server recognises a deleted recording only by an id it knows.
  func testAnOlderRecordingIsSentUnderTheIdItHasOnTheServer() async throws {
    let sessionId = try await makeExhaustedCloudSession(
      clientConversationId: nil, failures: 5, backendId: "deleted-elsewhere")
    LocalUploadRetryURLStub.setMode(.deleted)
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    XCTAssertEqual(LocalUploadRetryURLStub.uploadedClientIds, ["deleted-elsewhere"])
    let session = try await TranscriptionStorage.shared.getSession(id: sessionId)
    XCTAssertNil(session)
  }

  func testAServerCopyWithoutWordsDoesNotCountAsSavedOnTheFirstAttemptsEither() async throws {
    let service = ConversationFinalizationService.shared
    LocalUploadRetryURLStub.setServerCopy(id: "wordless", statusCode: 200, text: nil)
    LocalUploadRetryURLStub.setServerCopy(id: "finalize", statusCode: 200, text: nil)
    let sessionId = try await makeExhaustedCloudSession(clientConversationId: "wordless", failures: 3)

    clock.setElapsed(2 * 60 * 60)
    await service.recoverPendingFinalizations()
    var session = try await requireSession(sessionId)
    XCTAssertEqual(session.status, .failed)
    XCTAssertEqual(session.retryCount, 4)
    XCTAssertTrue(LocalUploadRetryURLStub.uploadBodies.isEmpty)

    await service.recoverPendingFinalizations()
    session = try await requireSession(sessionId)
    XCTAssertEqual(session.backendId, "backend-wordless", "the last attempt sends the text")
    XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 1)
  }

  func testTheMacWaitsWhileTheServerCopyCanStillGetItsWords() async throws {
    let service = ConversationFinalizationService.shared
    for (status, source) in [("processing", "desktop"), ("in_progress", "omi")] {
      LocalUploadRetryURLStub.reset()
      LocalUploadRetryURLStub.setServerCopy(id: "waiting", statusCode: 200, status: status, text: nil)
      LocalUploadRetryURLStub.setServerCopy(id: "finalize", statusCode: 200, status: status, text: nil)
      let sessionId = try await makeExhaustedCloudSession(
        clientConversationId: "waiting", failures: 5, source: source)
      await service.recoverPendingFinalizations()
      var session = try await requireSession(sessionId)
      XCTAssertEqual(session.status, .failed, status)

      LocalUploadRetryURLStub.setServerCopy(id: "waiting", statusCode: 200)
      clock.setElapsed(2 * 60 * 60)
      await service.recoverPendingFinalizations()
      clock.setElapsed(0)
      session = try await requireSession(sessionId)
      XCTAssertEqual(session.backendId, "waiting", status)
      XCTAssertTrue(LocalUploadRetryURLStub.uploadBodies.isEmpty, status)
      try await TranscriptionStorage.shared.deleteSession(id: sessionId)
    }
  }

  func testAnUnfinishedServerCopyTheServerRefusesToFinishIsSentAsText() async throws {
    LocalUploadRetryURLStub.setServerCopy(id: "own-key", statusCode: 200, status: "in_progress")
    LocalUploadRetryURLStub.setServerCopy(id: "finalize", statusCode: 409)
    let sessionId = try await makeExhaustedCloudSession(clientConversationId: "own-key", failures: 5)
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    let session = try await requireSession(sessionId)
    XCTAssertEqual(session.backendId, "backend-own-key")
    XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 1)
  }

  func testAnUnfinishedServerCopyThatTheServerFinishesCountsAsSaved() async throws {
    LocalUploadRetryURLStub.setServerCopy(id: "unfinished", statusCode: 200, status: "in_progress")
    LocalUploadRetryURLStub.setServerCopy(id: "finalize", statusCode: 200)
    clock.setElapsed(2 * 60 * 60)
    for failures in [1, 5] {
      let sessionId = try await makeExhaustedCloudSession(clientConversationId: "unfinished", failures: failures)
      await ConversationFinalizationService.shared.recoverPendingFinalizations()
      let session = try await requireSession(sessionId)
      XCTAssertEqual(session.backendId, "unfinished", "\(failures) failures")
      XCTAssertEqual(session.status, .completed, "\(failures) failures")
      try await TranscriptionStorage.shared.deleteSession(id: sessionId)
    }
    XCTAssertTrue(LocalUploadRetryURLStub.uploadBodies.isEmpty)
  }

  func testWordsUnderTheIdTheServerGaveCountAsSaved() async throws {
    for code in [200, 404] {
      LocalUploadRetryURLStub.reset()
      LocalUploadRetryURLStub.setServerCopy(id: "client", statusCode: code, text: nil)
      LocalUploadRetryURLStub.setServerCopy(id: "server", statusCode: 200)
      let sessionId = try await makeExhaustedCloudSession(
        clientConversationId: "client", failures: 5, backendId: "server")
      await ConversationFinalizationService.shared.recoverPendingFinalizations()
      let session = try await requireSession(sessionId)
      XCTAssertEqual(session.backendId, "server", "\(code)")
      XCTAssertTrue(LocalUploadRetryURLStub.uploadBodies.isEmpty, "\(code)")
      try await TranscriptionStorage.shared.deleteSession(id: sessionId)
    }
  }

  func testTheServerIsAskedOnceForEachIdItMayKnow() async throws {
    let cases: [(client: String?, backend: String?, asked: [String])] = [
      (nil, "only", ["only"]), ("only", nil, ["only"]), ("only", "only", ["only"]), ("one", "two", ["one", "two"]),
    ]
    LocalUploadRetryURLStub.setMode(.httpStatus(503))
    for (client, backend, asked) in cases {
      let before = LocalUploadRetryURLStub.readIds.count
      let sessionId = try await makeExhaustedCloudSession(clientConversationId: client, failures: 5, backendId: backend)
      await ConversationFinalizationService.shared.recoverPendingFinalizations()
      XCTAssertEqual(Array(LocalUploadRetryURLStub.readIds.dropFirst(before)), asked)
      try await TranscriptionStorage.shared.deleteSession(id: sessionId)
    }
  }

  func testOnlyAnAnswerThatTheServerLacksTheRecordingAllowsTheUpload() async throws {
    for code in [400, 403, 410, 500] {
      LocalUploadRetryURLStub.setServerCopy(id: "refused", statusCode: code)
      let sessionId = try await makeExhaustedCloudSession(clientConversationId: "refused", failures: 5)
      await recoverFourTimes()
      let session = try await requireSession(sessionId)
      XCTAssertEqual(session.status, .failed, "\(code)")
      XCTAssertTrue(LocalUploadRetryURLStub.uploadBodies.isEmpty, "\(code)")
      try await TranscriptionStorage.shared.deleteSession(id: sessionId)
    }
  }

  // MARK: - Text that the server won't store

  /// The server's copy is gone, has no words, or may not be finished. The Mac can't tell why, so the server decides.
  func testTextTheServerWontStoreIsSentOnceAndStaysOnThisMac() async throws {
    LocalUploadRetryURLStub.setMode(.textNotStored)
    for failures in [3, 4, 5, 12] {
      for code in [404, 200, 409] {
        LocalUploadRetryURLStub.setServerCopy(
          id: "cut", statusCode: code == 409 ? 200 : code, status: code == 409 ? "in_progress" : "completed",
          text: code == 409 ? "hello" : nil)
        LocalUploadRetryURLStub.setServerCopy(id: "finalize", statusCode: code, text: nil)
        let label = "\(code) after \(failures) failures"
        let sent = LocalUploadRetryURLStub.uploadBodies.count
        let sessionId = try await makeExhaustedCloudSession(
          clientConversationId: "cut", failures: failures, backendId: "cut")
        await recoverFourTimes()
        XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, sent + 1, label)
        try await requireRefusedText(sessionId, ["saved text for cut"], label)
        try await TranscriptionStorage.shared.deleteSession(id: sessionId)
      }
    }
  }

  func testOnDeviceTextTheServerWontStoreIsSentOnceAndStaysOnThisMac() async throws {
    LocalUploadRetryURLStub.setMode(.textNotStored)
    let sessionId = try await makeFinishedLocalSession(clientConversationId: "on-device")
    await recoverFourTimes()
    XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 1)
    try await requireRefusedText(sessionId, ["on-device transcript for on-device"], "on-device")

    // The answer outlives the app.
    await RewindDatabase.shared.close()
    await TranscriptionStorage.shared.invalidateCache()
    try await RewindDatabase.shared.initialize()
    await recoverFourTimes()
    XCTAssertEqual(LocalUploadRetryURLStub.uploadBodies.count, 1)
    try await requireRefusedText(sessionId, ["on-device transcript for on-device"], "after a restart")
  }

  func testRefusedTextIsNotShownAsTheServersConversationAndGoesWithIt() async throws {
    LocalUploadRetryURLStub.setMode(.textNotStored)
    let sessionId = try await makeExhaustedCloudSession(
      clientConversationId: "cut", failures: 5, backendId: "cut")
    var cached = try await TranscriptionStorage.shared.getCachedConversation(id: "cut")
    XCTAssertEqual(cached?.transcriptSegments.count, 1, "a waiting recording opens with its text")
    await recoverFourTimes()

    try await TranscriptionStorage.shared.syncServerConversation(serverConversation(id: "cut", words: ["kept"]))
    try await requireRefusedText(sessionId, ["saved text for cut"], "after a sync")
    cached = try await TranscriptionStorage.shared.getCachedConversation(id: "cut")
    XCTAssertNil(cached)

    try await TranscriptionStorage.shared.deleteByBackendId("cut")
    let session = try await requireSession(sessionId)
    XCTAssertTrue(session.deleted)
    let left = try await TranscriptionStorage.shared.getSegmentCount(sessionId: sessionId)
    XCTAssertEqual(left, 0)
  }

  func testAConversationFromTheServerNeitherReplacesUnsavedTextNorEndsTheRetries() async throws {
    let sessionId = try await makeExhaustedCloudSession(
      clientConversationId: "waiting", failures: 5, backendId: "waiting")
    for words in [[], ["saved"]] {
      try await TranscriptionStorage.shared.syncServerConversation(serverConversation(id: "waiting", words: words))
      let session = try await requireSession(sessionId)
      XCTAssertEqual(session.status, .failed)
      XCTAssertFalse(session.backendSynced)
      let kept = try await TranscriptionStorage.shared.getSegments(sessionId: sessionId)
      XCTAssertEqual(kept.map(\.text), ["saved text for waiting"])
    }

    LocalUploadRetryURLStub.setServerCopy(id: "waiting", statusCode: 200)
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    let saved = try await requireSession(sessionId)
    XCTAssertEqual(saved.status, .completed)
    try await TranscriptionStorage.shared.syncServerConversation(serverConversation(id: "waiting", words: ["saved"]))
    let shown = try await TranscriptionStorage.shared.getCachedConversation(id: "waiting")
    XCTAssertEqual(shown?.structured.title, "From the server")
    XCTAssertEqual(shown?.transcriptSegments.map(\.text), ["saved"])
  }

  func testAServerCopyBehindAPlanLimitCountsAsSaved() async throws {
    LocalUploadRetryURLStub.setServerCopy(id: "locked", statusCode: 402)
    LocalUploadRetryURLStub.setServerCopy(id: "finalize", statusCode: 402)
    clock.setElapsed(2 * 60 * 60)
    for failures in [4, 5] {
      let sessionId = try await makeExhaustedCloudSession(clientConversationId: "locked", failures: failures)
      await ConversationFinalizationService.shared.recoverPendingFinalizations()
      let session = try await requireSession(sessionId)
      XCTAssertEqual(session.status, .completed, "\(failures) failures")
      XCTAssertEqual(session.backendId, "locked", "\(failures) failures")
      XCTAssertTrue(LocalUploadRetryURLStub.uploadBodies.isEmpty, "\(failures) failures")
      try await TranscriptionStorage.shared.deleteSession(id: sessionId)
    }
  }

  func testAnEmptyRecordingIsStillClearedWhenTheServerIsUnavailable() async throws {
    LocalUploadRetryURLStub.setServerCopy(id: "empty", statusCode: 503)
    LocalUploadRetryURLStub.setServerCopy(id: "finalize", statusCode: 503)
    clock.setElapsed(2 * 60 * 60)
    let sessionId = try await makeExhaustedCloudSession(clientConversationId: "empty", failures: 4, hasText: false)
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    let session = try await TranscriptionStorage.shared.getSession(id: sessionId)
    XCTAssertNil(session)
  }

  func testABacklogDrainsUnderTheHourlyAllowanceWithoutStarvingUntriedRecordings() async throws {
    let service = ConversationFinalizationService.shared
    let allowance = FinalizationRetryPolicy.maxRecoveryUploadsPerHour
    let ids = (0..<(allowance + 6)).map { "backlog-\($0)" }
    for id in ids { _ = try await makeFinishedLocalSession(clientConversationId: id) }

    LocalUploadRetryURLStub.setMode(.httpStatus(503))
    await service.recoverPendingFinalizations()
    await service.recoverPendingFinalizations()
    XCTAssertEqual(LocalUploadRetryURLStub.uploadedClientIds, Array(ids.prefix(allowance)))

    LocalUploadRetryURLStub.setMode(.success)
    clock.setElapsed(2 * 60 * 60)
    await service.recoverPendingFinalizations()
    let secondHour = LocalUploadRetryURLStub.uploadedClientIds.dropFirst(allowance)
    XCTAssertEqual(secondHour.count, allowance)
    XCTAssertEqual(Array(secondHour.prefix(6)), Array(ids.suffix(6)), "recordings never tried go first")

    clock.setElapsed(4 * 60 * 60)
    await service.recoverPendingFinalizations()
    let accepted = LocalUploadRetryURLStub.uploadedClientIds.dropFirst(allowance)
    XCTAssertEqual(Set(accepted), Set(ids))
    XCTAssertEqual(accepted.count, ids.count, "nothing is sent again once it is accepted")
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

    var longFailing = cloud
    longFailing.retryCount = 8
    XCTAssertFalse(ConversationFinalizationService.isDueForRecovery(longFailing, now: now, maxRetries: 5))
    XCTAssertTrue(
      ConversationFinalizationService.isDueForRecovery(longFailing, now: now.addingTimeInterval(3600), maxRetries: 5)
    )
  }

  // MARK: - Helpers

  private func makeFinishedLocalSession(clientConversationId: String) async throws -> Int64 {
    let sessionId = try await TranscriptionStorage.shared.startSession(
      source: "desktop",
      clientConversationId: clientConversationId,
      finalizationStrategy: .localSegments
    )
    try await TranscriptionStorage.shared.appendSegment(
      sessionId: sessionId,
      speaker: 0,
      text: "on-device transcript for \(clientConversationId)",
      startTime: 0,
      endTime: 1
    )
    try await TranscriptionStorage.shared.finishSession(id: sessionId, reason: .userStop)
    return sessionId
  }

  private func makeExhaustedCloudSession(
    clientConversationId: String?, failures: Int, source: String = "desktop", hasText: Bool = true,
    backendId: String? = nil
  ) async throws -> Int64 {
    let sessionId = try await TranscriptionStorage.shared.startSession(
      source: source,
      clientConversationId: clientConversationId,
      finalizationStrategy: .cloudReconcile
    )
    if hasText {
      try await TranscriptionStorage.shared.appendSegment(
        sessionId: sessionId, speaker: 0, text: "saved text for \(clientConversationId ?? "an older recording")",
        startTime: 0, endTime: 1)
    }
    if let backendId {
      try await TranscriptionStorage.shared.bindBackendConversation(id: sessionId, backendId: backendId)
    }
    try await TranscriptionStorage.shared.finishSession(id: sessionId, reason: .userStop)
    try await failSession(sessionId, times: failures)
    return sessionId
  }

  private func recoverFourTimes() async {
    for hours in 1...4 {
      clock.setElapsed(Double(hours) * 2 * 60 * 60)
      await ConversationFinalizationService.shared.recoverPendingFinalizations()
    }
    clock.setElapsed(0)
  }

  private func requireRefusedText(_ sessionId: Int64, _ text: [String], _ label: String) async throws {
    let session = try await requireSession(sessionId)
    XCTAssertTrue(session.isTextRefusedByServer, label)
    XCTAssertFalse(session.deleted, label)
    let kept = try await TranscriptionStorage.shared.getSegments(sessionId: sessionId)
    XCTAssertEqual(kept.map(\.text), text, label)
    let failed = try await TranscriptionStorage.shared.getStats().failedCount
    XCTAssertEqual(failed, 0, label)
  }

  private func serverConversation(id: String, words: [String]) -> ServerConversation {
    let start = Date(timeIntervalSince1970: 100)
    return ServerConversation(
      id: id, createdAt: start, updatedAt: Date(), startedAt: start, finishedAt: start.addingTimeInterval(60),
      structured: Structured(
        title: "From the server", overview: "", emoji: "", category: "other", actionItems: [], events: []),
      transcriptSegments: words.enumerated().map { index, word in
        TranscriptSegment(
          id: word, backendId: word, text: word, speaker: "SPEAKER_00", isUser: true, personId: nil,
          start: Double(index), end: Double(index + 1))
      },
      transcriptSegmentsIncluded: true, geolocation: nil, photos: [], appsResults: [], source: .desktop,
      language: "en", status: .completed, discarded: false, deleted: false, isLocked: false, starred: false,
      folderId: nil, inputDeviceName: nil, deferred: false)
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
