import GRDB
import XCTest

@testable import Omi_Computer

private struct FinalizationRecoveryRequest {
  let url: URL
  let method: String
  let body: Data?
}

private final class FinalizationRecoveryURLStub: URLProtocol {
  private static let lock = NSLock()
  private nonisolated(unsafe) static var _requests: [FinalizationRecoveryRequest] = []
  private nonisolated(unsafe) static var _finalizationStatusBodies: [Data] = []

  static var requests: [FinalizationRecoveryRequest] {
    lock.lock()
    defer { lock.unlock() }
    return _requests
  }

  static func reset() {
    lock.lock()
    _requests.removeAll()
    _finalizationStatusBodies.removeAll()
    lock.unlock()
  }

  static func setFinalizationStatusBodies(_ bodies: [Data]) {
    lock.lock()
    _finalizationStatusBodies = bodies
    lock.unlock()
  }

  private static func nextFinalizationStatusBody() -> Data? {
    lock.lock()
    defer { lock.unlock() }
    guard !_finalizationStatusBodies.isEmpty else { return nil }
    return _finalizationStatusBodies.removeFirst()
  }

  private static func record(_ request: FinalizationRecoveryRequest) {
    lock.lock()
    _requests.append(request)
    lock.unlock()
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
    Self.record(
      FinalizationRecoveryRequest(
        url: url,
        method: request.httpMethod ?? "GET",
        body: Self.bodyData(from: request)
      ))

    let path = url.path
    let fallbackID = ConversationDeletionIdentity.fromSegmentsID(
      uid: RewindDatabase.currentUserId ?? "", clientSessionID: "client-fallback-id")
    if path == "/v1/conversations/from-segments" {
      guard let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil) else {
        return
      }
      client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
      client?.urlProtocol(
        self,
        didLoad: Data(#"{"id":"\#(fallbackID)","status":"processing","discarded":false}"#.utf8)
      )
    } else if path == "/v1/conversations/\(fallbackID)" {
      guard let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil) else {
        return
      }
      client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
      client?.urlProtocol(
        self,
        didLoad: Data(
          """
          {
            "id": "\(fallbackID)",
            "transcript_segments": [{"text":"saved transcript for recovery","is_user":false,"speaker":"SPEAKER_00","start":0,"end":1}],
            "created_at": "2026-07-07T10:00:00Z",
            "started_at": "2026-07-07T10:00:00Z",
            "finished_at": "2026-07-07T10:01:00Z",
            "structured": {
              "title": "Hydrated local fallback",
              "overview": "Hydrated overview",
              "emoji": "",
              "category": "other",
              "action_items": [],
              "events": []
            },
            "status": "completed",
            "source": "desktop",
            "discarded": false,
            "deleted": false,
            "starred": false,
            "deferred": false
          }
          """.utf8
        )
      )
    } else if path == "/v1/conversations/client-recording-id/finalize" {
      guard let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil) else {
        return
      }
      client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
      client?.urlProtocol(
        self,
        didLoad: Data(
          """
          {
            "conversation": {
              "id": "client-recording-id",
              "created_at": "2026-07-07T10:00:00Z",
              "started_at": "2026-07-07T10:00:00Z",
              "finished_at": "2026-07-07T10:01:00Z",
              "structured": {
                "title": "Exact recording recovery",
                "overview": "Recovered by client recording identity",
                "emoji": "",
                "category": "other",
                "action_items": [],
                "events": []
              },
              "status": "completed",
              "source": "desktop",
              "discarded": false,
              "deleted": false,
              "starred": false,
              "deferred": false
            }
          }
          """.utf8
        )
      )
    } else if path == "/v1/conversations/evidence-recording-id/screenshots" {
      guard let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil) else {
        return
      }
      client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
      client?.urlProtocol(
        self,
        didLoad: Data(
          // A late STT tail: once finalized, the server's trusted window ends 3 s later.
          (Self.requests.contains { $0.method == "POST" && $0.url.path.hasSuffix("/finalize") }
            ? #"{"revision":0,"banner":null,"strip":[],"adjudicated_at":null,"selection_fingerprint":null,"trusted_selection_fingerprint":"meeting-content-v1:1783418401623:1783418461373"}"#
            : #"{"revision":0,"banner":null,"strip":[],"adjudicated_at":null,"selection_fingerprint":null,"trusted_selection_fingerprint":"meeting-content-v1:1783418401623:1783418458373"}"#)
            .utf8))
    } else if path == "/v1/conversations/evidence-recording-id"
      || path == "/v1/conversations/evidence-recording-id/finalize"
    {
      guard let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil) else {
        return
      }
      let finalized = path.hasSuffix("/finalize")
      let conversation = """
        {
          "id": "evidence-recording-id",
          "created_at": "2026-07-07T10:00:00.123456Z",
          "started_at": "2026-07-07T10:00:00.123456Z",
          "finished_at": "2026-07-07T10:01:00Z",
          "structured": {
            "title": "", "overview": "", "emoji": "", "category": "other", "action_items": [], "events": []
          },
          "transcript_segments": [
            {"id": "s0", "text": "hello", "speaker": "SPEAKER_00", "is_user": false, "start": 1.5, "end": 58.25}
          ],
          "audio_timeline": {"version": 2},
          "status": "\(finalized ? "completed" : "in_progress")",
          "source": "desktop",
          "discarded": false,
          "deleted": false,
          "starred": false,
          "deferred": false
        }
        """
      client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
      client?.urlProtocol(
        self, didLoad: Data((finalized ? "{\"conversation\": \(conversation)}" : conversation).utf8))
    } else if path.hasSuffix("/finalization"), let body = Self.nextFinalizationStatusBody() {
      guard let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil) else {
        return
      }
      client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
      client?.urlProtocol(self, didLoad: body)
    } else {
      guard let response = HTTPURLResponse(url: url, statusCode: 404, httpVersion: nil, headerFields: nil) else {
        return
      }
      client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
      client?.urlProtocol(self, didLoad: Data(#"{"detail":"not found"}"#.utf8))
    }
    client?.urlProtocolDidFinishLoading(self)
  }

  override func stopLoading() {}
}

final class TranscriptionFinalizationStateMachineTests: XCTestCase {
  private var ownerFixture: RuntimeOwnerAuthorityTestFixture?
  private var testUserId: String!
  private var userDir: URL?

  override func setUp() async throws {
    try await super.setUp()
    testUserId = "transcription-finalization-test-\(UUID().uuidString)"
    await RewindDatabase.shared.close()
    await TranscriptionStorage.shared.invalidateCache()
    RewindDatabase.currentUserId = testUserId
    await RewindDatabase.shared.configure(userId: testUserId)
    try await RewindDatabase.shared.initialize()
    // Finalization runs only for the signed-in account whose database is open.
    ownerFixture = await RuntimeOwnerAuthorityTestFixture()
    await ownerFixture?.establish(authOwnerID: testUserId)

    let appSupport = FileManager.default
      .urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
    userDir =
      appSupport
      .appendingPathComponent("Omi", isDirectory: true)
      .appendingPathComponent(testUserId, isDirectory: true)
  }

  override func tearDown() async throws {
    await ownerFixture?.restore()
    await RewindDatabase.shared.close()
    await TranscriptionStorage.shared.invalidateCache()
    RewindDatabase.currentUserId = nil
    if let userDir {
      try? FileManager.default.removeItem(at: userDir)
    }
    try await super.tearDown()
  }

  func testFinalizationStrategyReasonAndTimestampsPersistAcrossStorageReopen() async throws {
    let clientConversationId = UUID().uuidString.lowercased()
    let sessionId = try await TranscriptionStorage.shared.startSession(
      source: "desktop",
      clientConversationId: clientConversationId,
      finalizationStrategy: .localSegments
    )

    try await TranscriptionStorage.shared.finishSession(
      id: sessionId,
      reason: .finishAndContinue
    )
    try await TranscriptionStorage.shared.markSessionUploading(id: sessionId)

    let uploadingSession = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let uploading = try XCTUnwrap(uploadingSession)
    XCTAssertEqual(uploading.status, .uploading)
    XCTAssertEqual(uploading.finalizationStrategy, .localSegments)
    XCTAssertEqual(uploading.finalizationReason, .finishAndContinue)
    XCTAssertEqual(uploading.clientConversationId, clientConversationId)
    XCTAssertNotNil(uploading.finishedAt)
    XCTAssertNotNil(uploading.finalizationStartedAt)
    XCTAssertNil(uploading.finalizationCompletedAt)

    let firstCompletion = try await TranscriptionStorage.shared.markSessionCompleted(
      id: sessionId,
      backendId: "backend-finalized"
    )
    let duplicateCompletion = try await TranscriptionStorage.shared.markSessionCompleted(
      id: sessionId,
      backendId: "backend-finalized"
    )
    XCTAssertTrue(firstCompletion)
    XCTAssertFalse(duplicateCompletion, "A duplicate backend callback must not emit activation twice")

    await RewindDatabase.shared.close()
    await TranscriptionStorage.shared.invalidateCache()
    try await RewindDatabase.shared.initialize()

    let completedSession = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let completed = try XCTUnwrap(completedSession)
    XCTAssertEqual(completed.status, .completed)
    XCTAssertEqual(completed.backendId, "backend-finalized")
    XCTAssertEqual(completed.clientConversationId, clientConversationId)
    XCTAssertTrue(completed.backendSynced)
    XCTAssertEqual(completed.finalizationStrategy, .localSegments)
    XCTAssertEqual(completed.finalizationReason, .finishAndContinue)
    XCTAssertNotNil(completed.finalizationStartedAt)
    XCTAssertNotNil(completed.finalizationCompletedAt)
  }

  func testLocalUploadFallbackReusesPersistedClientConversationId() {
    let clientConversationId = UUID().uuidString.lowercased()
    let session = TranscriptionSessionRecord(
      startedAt: Date(timeIntervalSince1970: 1_700_000_000),
      source: "desktop",
      clientConversationId: clientConversationId
    )

    XCTAssertEqual(
      ConversationFinalizationService.localClientConversationId(session: session, sessionId: 42),
      clientConversationId
    )
  }

  func testLocalUploadFallbackUsesStableLegacyKeyWhenClientConversationIdIsMissing() {
    let session = TranscriptionSessionRecord(
      startedAt: Date(timeIntervalSince1970: 1_700_000_000.123),
      source: "desktop"
    )

    XCTAssertEqual(
      ConversationFinalizationService.localClientConversationId(session: session, sessionId: 42),
      "macos-local-42-1700000000123"
    )
  }

  func testFinishSessionDefaultsStrategyAndStoresReason() async throws {
    let sessionId = try await TranscriptionStorage.shared.startSession(source: "desktop")

    try await TranscriptionStorage.shared.finishSession(
      id: sessionId,
      reason: .userStop
    )

    let storedSession = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let session = try XCTUnwrap(storedSession)
    XCTAssertEqual(session.status, .pendingUpload)
    XCTAssertEqual(session.finalizationStrategy, .cloudReconcile)
    XCTAssertEqual(session.finalizationReason, .userStop)
    XCTAssertNil(session.finalizationStartedAt)
    XCTAssertNil(session.finalizationCompletedAt)
  }

  func testMeetingEndedFinalizationReasonPersists() async throws {
    let sessionId = try await TranscriptionStorage.shared.startSession(
      source: "desktop",
      finalizationStrategy: .localSegments
    )

    try await TranscriptionStorage.shared.finishSession(
      id: sessionId,
      reason: .meetingEnded
    )

    let storedSession = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let session = try XCTUnwrap(storedSession)
    XCTAssertEqual(session.status, .pendingUpload)
    XCTAssertEqual(session.finalizationStrategy, .localSegments)
    XCTAssertEqual(session.finalizationReason, .meetingEnded)
  }

  func testMeetingCompletionNotificationUsesPersistedReasonAndIgnoresRotationFragments() {
    let stoppedMeeting = TranscriptionSessionRecord(
      source: "desktop",
      conversationRole: .meeting,
      finalizationReason: .userStop
    )
    XCTAssertTrue(
      ConversationFinalizationService.shouldNotifyMeetingCompletion(
        session: stoppedMeeting,
        reason: .retry
      ))

    let endedMeeting = TranscriptionSessionRecord(
      source: "desktop",
      conversationRole: .meeting,
      finalizationReason: .meetingEnded
    )
    XCTAssertTrue(
      ConversationFinalizationService.shouldNotifyMeetingCompletion(
        session: endedMeeting,
        reason: .retry
      ))

    let recoveredMeeting = TranscriptionSessionRecord(
      source: "desktop",
      conversationRole: .meeting,
      finalizationReason: .crashRecovery
    )
    XCTAssertTrue(
      ConversationFinalizationService.shouldNotifyMeetingCompletion(
        session: recoveredMeeting,
        reason: .retry
      ))

    let maxDurationMeeting = TranscriptionSessionRecord(
      source: "desktop",
      conversationRole: .meeting,
      finalizationReason: .maxDurationRotation
    )
    XCTAssertFalse(
      ConversationFinalizationService.shouldNotifyMeetingCompletion(
        session: maxDurationMeeting,
        reason: .retry
      ))

    let continuedMeeting = TranscriptionSessionRecord(
      source: "desktop",
      conversationRole: .meeting,
      finalizationReason: .finishAndContinue
    )
    XCTAssertFalse(
      ConversationFinalizationService.shouldNotifyMeetingCompletion(
        session: continuedMeeting,
        reason: .finishAndContinue
      ))

    XCTAssertTrue(
      ConversationFinalizationService.shouldWakeMeetingCompletion(
        finalizationStatus: ConversationFinalizationStatusResponse(
          jobID: "job-eligible",
          status: "completed",
          terminal: true,
          retryable: false,
          attemptCount: 1,
          taskRetryCount: 0,
          meetingTreatmentEligible: true
        )
      ))
    XCTAssertFalse(
      ConversationFinalizationService.shouldWakeMeetingCompletion(
        finalizationStatus: ConversationFinalizationStatusResponse(
          jobID: "job-short-call",
          status: "completed",
          terminal: true,
          retryable: false,
          attemptCount: 1,
          taskRetryCount: 0,
          meetingTreatmentEligible: false
        )
      ))
  }

  func testSessionsNeedingFinalizationIncludesRetryableWorkOnly() async throws {
    let recordingId = try await TranscriptionStorage.shared.startSession(source: "desktop")

    let pendingId = try await TranscriptionStorage.shared.startSession(source: "desktop")
    try await TranscriptionStorage.shared.finishSession(
      id: pendingId,
      reason: .userStop
    )

    let failedRetryableId = try await TranscriptionStorage.shared.startSession(source: "desktop")
    try await TranscriptionStorage.shared.finishSession(
      id: failedRetryableId,
      reason: .retry
    )
    try await TranscriptionStorage.shared.markSessionFailed(
      id: failedRetryableId,
      error: "transient finalization failure"
    )

    let failedExhaustedId = try await TranscriptionStorage.shared.startSession(source: "desktop")
    try await TranscriptionStorage.shared.finishSession(
      id: failedExhaustedId,
      reason: .retry
    )
    try await TranscriptionStorage.shared.markSessionFailed(
      id: failedExhaustedId,
      error: "exhausted finalization failure"
    )
    for _ in 0..<5 {
      try await TranscriptionStorage.shared.incrementRetryCount(id: failedExhaustedId)
    }

    let completedId = try await TranscriptionStorage.shared.startSession(source: "desktop")
    try await TranscriptionStorage.shared.finishSession(
      id: completedId,
      reason: .userStop
    )
    try await TranscriptionStorage.shared.markSessionCompleted(
      id: completedId,
      backendId: "backend-completed"
    )

    let needingFinalization = try await TranscriptionStorage.shared.getSessionsNeedingFinalization()
    let ids = Set(needingFinalization.compactMap(\.id))

    XCTAssertTrue(ids.contains(pendingId))
    XCTAssertTrue(ids.contains(failedRetryableId))
    XCTAssertFalse(ids.contains(recordingId))
    XCTAssertFalse(ids.contains(failedExhaustedId))
    XCTAssertFalse(ids.contains(completedId))
  }

  func testExhaustedCloudSessionsWithLocalSegmentsAreRecoverable() async throws {
    let recoverableId = try await TranscriptionStorage.shared.startSession(
      source: "desktop",
      finalizationStrategy: .cloudReconcile
    )
    try await TranscriptionStorage.shared.finishSession(id: recoverableId, reason: .userStop)
    try await TranscriptionStorage.shared.appendSegment(
      sessionId: recoverableId,
      speaker: 0,
      text: "saved transcript",
      startTime: 0,
      endTime: 1
    )
    try await TranscriptionStorage.shared.markSessionFailed(id: recoverableId, error: "session_reconciliation_failed")
    for _ in 0..<5 {
      try await TranscriptionStorage.shared.incrementRetryCount(id: recoverableId)
    }

    let legacyBackendBoundId = try await TranscriptionStorage.shared.startSession(
      source: "desktop",
      finalizationStrategy: .cloudReconcile
    )
    try await TranscriptionStorage.shared.bindBackendConversation(
      id: legacyBackendBoundId,
      backendId: "legacy-backend-id"
    )
    try await TranscriptionStorage.shared.finishSession(id: legacyBackendBoundId, reason: .userStop)
    try await TranscriptionStorage.shared.appendSegment(
      sessionId: legacyBackendBoundId,
      speaker: 0,
      text: "legacy saved transcript",
      startTime: 0,
      endTime: 1
    )
    try await TranscriptionStorage.shared.markSessionFailed(
      id: legacyBackendBoundId,
      error: "session_reconciliation_failed"
    )
    for _ in 0..<5 {
      try await TranscriptionStorage.shared.incrementRetryCount(id: legacyBackendBoundId)
    }
    let dbQueue = await RewindDatabase.shared.getDatabaseQueue()
    let db = try XCTUnwrap(dbQueue)
    try await db.write { database in
      try database.execute(
        sql: "UPDATE transcription_sessions SET finalizationStrategy = NULL WHERE id = ?",
        arguments: [legacyBackendBoundId]
      )
    }

    let emptyExhaustedId = try await TranscriptionStorage.shared.startSession(
      source: "desktop",
      finalizationStrategy: .cloudReconcile
    )
    try await TranscriptionStorage.shared.finishSession(id: emptyExhaustedId, reason: .userStop)
    try await TranscriptionStorage.shared.markSessionFailed(
      id: emptyExhaustedId, error: "session_reconciliation_failed")
    for _ in 0..<5 {
      try await TranscriptionStorage.shared.incrementRetryCount(id: emptyExhaustedId)
    }

    let tooManyFallbackFailuresId = try await TranscriptionStorage.shared.startSession(
      source: "desktop",
      finalizationStrategy: .cloudReconcile
    )
    try await TranscriptionStorage.shared.finishSession(id: tooManyFallbackFailuresId, reason: .userStop)
    try await TranscriptionStorage.shared.appendSegment(
      sessionId: tooManyFallbackFailuresId,
      speaker: 0,
      text: "already retried fallback",
      startTime: 0,
      endTime: 1
    )
    try await TranscriptionStorage.shared.markSessionFailed(
      id: tooManyFallbackFailuresId,
      error: "local fallback upload failed"
    )
    for _ in 0..<8 {
      try await TranscriptionStorage.shared.incrementRetryCount(id: tooManyFallbackFailuresId)
    }

    let recoverable = try await TranscriptionStorage.shared.getExhaustedCloudSessionsWithLocalSegments()
    let ids = Set(recoverable.compactMap(\.id))

    XCTAssertTrue(ids.contains(recoverableId))
    XCTAssertTrue(ids.contains(legacyBackendBoundId))
    XCTAssertFalse(ids.contains(emptyExhaustedId))
    XCTAssertTrue(ids.contains(tooManyFallbackFailuresId), "saved text may be the only copy, so it is never given up")
  }

  func testRecoverPendingFinalizationsProcessesExhaustedBackendBoundLocalFallback() async throws {
    FinalizationRecoveryURLStub.reset()
    setenv("OMI_PYTHON_API_URL", "https://finalization-recovery.test/", 1)
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [FinalizationRecoveryURLStub.self]
    let client = APIClient(session: URLSession(configuration: config))
    await client.setTestAuthHeader("Bearer test-token")
    await ConversationFinalizationService.shared.setAPIClientForTesting(client)
    let events = EvidenceEventRecorder()
    await ConversationFinalizationService.shared.setScreenEvidencePassForTesting(
      MeetingScreenEvidencePass(
        screenshotsEnabled: { false },
        flushScreenActivity: { _ in
          let posts = FinalizationRecoveryURLStub.requests.filter { $0.method == "POST" }.count
          await events.record("flush posts=\(posts)")
        },
        adjudicate: { _, _ in .ready },
        sleep: boundThatNeverFires))
    await ConversationFinalizationService.shared.setMeetingContextSyncForTesting { _ in
      await events.record("identity")
    }
    addTeardownBlock {
      await ConversationFinalizationService.shared.setAPIClientForTesting(nil)
      await ConversationFinalizationService.shared.setScreenEvidencePassForTesting(nil)
      await ConversationFinalizationService.shared.setMeetingContextSyncForTesting(nil)
    }
    defer {
      unsetenv("OMI_PYTHON_API_URL")
      FinalizationRecoveryURLStub.reset()
    }

    let sessionId = try await TranscriptionStorage.shared.startSession(
      source: "desktop",
      clientConversationId: "client-fallback-id",
      conversationRole: .meeting,
      finalizationStrategy: .cloudReconcile
    )
    try await TranscriptionStorage.shared.bindBackendConversation(id: sessionId, backendId: "stale-backend-id")
    try await TranscriptionStorage.shared.finishSession(id: sessionId, reason: .userStop)
    try await TranscriptionStorage.shared.appendSegment(
      sessionId: sessionId,
      speaker: 0,
      text: "saved transcript for recovery",
      startTime: 0,
      endTime: 1
    )
    try await TranscriptionStorage.shared.markSessionFailed(id: sessionId, error: "session_reconciliation_failed")
    for _ in 0..<5 {
      try await TranscriptionStorage.shared.incrementRetryCount(id: sessionId)
    }

    await ConversationFinalizationService.shared.recoverPendingFinalizations()

    let flushes = await events.events
    XCTAssertEqual(
      flushes, ["identity", "flush posts=0"],
      "the exhausted-reconciliation upload writes notes too, so the meeting OCR flush must precede it")
    let storedSession = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let session = try XCTUnwrap(storedSession)
    XCTAssertEqual(session.status, .completed)
    let fallbackID = ConversationDeletionIdentity.fromSegmentsID(
      uid: RewindDatabase.currentUserId ?? "", clientSessionID: "client-fallback-id")
    XCTAssertEqual(session.backendId, fallbackID)
    XCTAssertTrue(session.backendSynced)
    XCTAssertEqual(session.title, "Hydrated local fallback")
    XCTAssertEqual(session.overview, "Hydrated overview")

    let requests = FinalizationRecoveryURLStub.requests
    let postRequests = requests.filter { $0.method == "POST" }
    let getRequests = requests.filter { $0.method == "GET" }
    XCTAssertEqual(postRequests.count, 1)
    XCTAssertEqual(postRequests.first?.url.path, "/v1/conversations/from-segments")
    XCTAssertEqual(
      getRequests.filter { !$0.url.path.hasSuffix("/finalization") }.map(\.url.path),
      ["/v1/conversations/client-fallback-id", "/v1/conversations/\(fallbackID)"],
      "the server is asked for its own copy before the saved text goes up"
    )
    XCTAssertEqual(
      getRequests.filter { $0.url.path.hasSuffix("/finalization") }.map(\.url.path),
      ["/v1/conversations/\(fallbackID)/finalization"]
    )

    let body = try XCTUnwrap(postRequests.first?.body)
    let json = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
    XCTAssertEqual(json["client_conversation_id"] as? String, "client-fallback-id")
    XCTAssertEqual(json["conversation_role"] as? String, "meeting")
    let segments = try XCTUnwrap(json["transcript_segments"] as? [[String: Any]])
    XCTAssertEqual(segments.first?["text"] as? String, "saved transcript for recovery")
  }

  func testLocalMeetingMaxDurationUploadPreservesMeetingRole() async throws {
    FinalizationRecoveryURLStub.reset()
    setenv("OMI_PYTHON_API_URL", "https://finalization-recovery.test/", 1)
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [FinalizationRecoveryURLStub.self]
    let client = APIClient(session: URLSession(configuration: config))
    await client.setTestAuthHeader("Bearer test-token")
    await ConversationFinalizationService.shared.setAPIClientForTesting(client)
    addTeardownBlock {
      await ConversationFinalizationService.shared.setAPIClientForTesting(nil)
    }
    defer {
      unsetenv("OMI_PYTHON_API_URL")
      FinalizationRecoveryURLStub.reset()
    }

    let sessionId = try await TranscriptionStorage.shared.startSession(
      source: "desktop",
      clientConversationId: "meeting-max-duration",
      conversationRole: .meeting,
      finalizationStrategy: .localSegments
    )
    try await TranscriptionStorage.shared.appendSegment(
      sessionId: sessionId,
      speaker: 0,
      text: "meeting fragment",
      startTime: 0,
      endTime: 1
    )
    try await TranscriptionStorage.shared.finishSession(id: sessionId, reason: .maxDurationRotation)

    await ConversationFinalizationService.shared.finalizeSession(
      id: sessionId,
      reason: .maxDurationRotation
    )

    let postRequests = FinalizationRecoveryURLStub.requests.filter { $0.method == "POST" }
    let body = try XCTUnwrap(postRequests.first?.body)
    let json = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
    XCTAssertEqual(json["conversation_role"] as? String, "meeting")
    XCTAssertEqual(json["conversation_finalization_reason"] as? String, "max_duration_rotation")
    XCTAssertNil(json["client_processing"], "flag off must keep today's segments-only upload")
  }

  func testRetryingMeetingFinalizationRecoversExactIdAndWakesChat() async throws {
    FinalizationRecoveryURLStub.reset()
    FinalizationRecoveryURLStub.setFinalizationStatusBodies([
      Data(
        #"{"job_id":"job-1","status":"queued","terminal":false,"retryable":true,"attempt_count":1,"task_retry_count":0}"#
          .utf8
      ),
      Data(
        #"{"job_id":"job-1","status":"completed","terminal":true,"retryable":false,"attempt_count":1,"task_retry_count":0,"meeting_treatment_eligible":true}"#
          .utf8
      ),
    ])
    setenv("OMI_PYTHON_API_URL", "https://finalization-recovery.test/", 1)
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [FinalizationRecoveryURLStub.self]
    let client = APIClient(session: URLSession(configuration: config))
    await client.setTestAuthHeader("Bearer test-token")
    await ConversationFinalizationService.shared.setAPIClientForTesting(client)
    addTeardownBlock {
      await ConversationFinalizationService.shared.setAPIClientForTesting(nil)
    }
    defer {
      unsetenv("OMI_PYTHON_API_URL")
      FinalizationRecoveryURLStub.reset()
    }

    await ConversationFinalizationService.shared.setScreenEvidencePassForTesting(
      MeetingScreenEvidencePass(
        screenshotsEnabled: { false }, flushScreenActivity: { _ in }, adjudicate: { _, _ in .idle },
        sleep: { _ in }))
    addTeardownBlock {
      await ConversationFinalizationService.shared.setScreenEvidencePassForTesting(nil)
    }

    let sessionId = try await TranscriptionStorage.shared.startSession(
      source: "desktop",
      clientConversationId: "client-recording-id",
      conversationRole: .meeting,
      finalizationStrategy: .cloudReconcile
    )
    try await TranscriptionStorage.shared.bindBackendConversation(id: sessionId, backendId: "stale-backend-id")
    try await TranscriptionStorage.shared.finishSession(id: sessionId, reason: .meetingEnded)
    let wake = expectation(description: "meeting completion wakes Chat")
    let observer = NotificationCenter.default.addObserver(
      forName: .desktopMeetingConversationDidComplete, object: nil, queue: .main
    ) { _ in
      wake.fulfill()
    }
    defer { NotificationCenter.default.removeObserver(observer) }

    await ConversationFinalizationService.shared.finalizeSession(
      id: sessionId,
      reason: .retry,
      allowCloudForceProcess: true
    )
    await fulfillment(of: [wake], timeout: 1)

    let storedSession = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let session = try XCTUnwrap(storedSession)
    XCTAssertEqual(session.status, .completed)
    XCTAssertEqual(session.backendId, "client-recording-id")
    XCTAssertTrue(session.backendSynced)
    XCTAssertEqual(
      FinalizationRecoveryURLStub.requests.filter { $0.method == "POST" }.map(\.url.path),
      ["/v1/conversations/client-recording-id/finalize"]
    )
    XCTAssertEqual(
      FinalizationRecoveryURLStub.requests.filter { $0.method == "GET" }.map(\.url.path),
      [
        "/v1/conversations/client-recording-id/finalization",
        "/v1/conversations/client-recording-id/finalization",
      ]
    )
  }

  func testMeetingScreenEvidenceIsGatheredBeforeTheBackendWritesNotes() async throws {
    FinalizationRecoveryURLStub.reset()
    setenv("OMI_PYTHON_API_URL", "https://finalization-recovery.test/", 1)
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [FinalizationRecoveryURLStub.self]
    let client = APIClient(session: URLSession(configuration: config))
    await client.setTestAuthHeader("Bearer test-token")
    await ConversationFinalizationService.shared.setAPIClientForTesting(client)
    let events = EvidenceEventRecorder()
    await ConversationFinalizationService.shared.setScreenEvidencePassForTesting(
      MeetingScreenEvidencePass(
        screenshotsEnabled: { true },
        flushScreenActivity: { _ in await events.record("flush") },
        adjudicate: { conversationID, window in
          let posts = FinalizationRecoveryURLStub.requests.filter { $0.method == "POST" }.count
          await events.record("adjudicate \(conversationID) \(window.fingerprint) posts=\(posts)")
          return .ready
        },
        sleep: boundThatNeverFires))
    await ConversationFinalizationService.shared.setMeetingContextSyncForTesting { _ in
      await events.record("identity")
    }
    addTeardownBlock {
      await ConversationFinalizationService.shared.setAPIClientForTesting(nil)
      await ConversationFinalizationService.shared.setScreenEvidencePassForTesting(nil)
      await ConversationFinalizationService.shared.setMeetingContextSyncForTesting(nil)
    }
    defer {
      unsetenv("OMI_PYTHON_API_URL")
      FinalizationRecoveryURLStub.reset()
    }

    let sessionId = try await TranscriptionStorage.shared.startSession(
      source: "desktop",
      clientConversationId: "evidence-recording-id",
      conversationRole: .meeting,
      finalizationStrategy: .cloudReconcile
    )
    try await TranscriptionStorage.shared.finishSession(id: sessionId, reason: .meetingEnded)

    await ConversationFinalizationService.shared.finalizeSession(
      id: sessionId, reason: .meetingEnded, allowCloudForceProcess: true)

    let recorded = await events.events
    // The backend admission contract: identity upload, then OCR flush, then the adjudication call
    // whose marker says both have landed — all before the backend is asked to write notes.
    // 10:00:00.123456 + 1.5s and + 58.25s, in the server's arithmetic.
    XCTAssertEqual(
      Array(recorded.prefix(3)),
      [
        "identity", "flush",
        "adjudicate evidence-recording-id meeting-content-v1:1783418401623:1783418458373 posts=0",
      ])
    let requests = FinalizationRecoveryURLStub.requests.map { "\($0.method) \($0.url.path)" }
    XCTAssertFalse(
      requests.contains("GET /v1/conversations/evidence-recording-id"),
      "background evidence must not open the conversation: the detail route runs first-open work")
    let read = try XCTUnwrap(requests.firstIndex(of: "GET /v1/conversations/evidence-recording-id/screenshots"))
    let finalize = try XCTUnwrap(requests.firstIndex(of: "POST /v1/conversations/evidence-recording-id/finalize"))
    XCTAssertLessThan(read, finalize, "screen evidence must be gathered before the backend is asked to write notes")
    let storedSession = try await TranscriptionStorage.shared.getSession(id: sessionId)
    XCTAssertEqual(storedSession?.backendId, "evidence-recording-id")
  }

  func testASettledPrePassIsRejudgedWhenTheTerminalWindowGrew() async throws {
    FinalizationRecoveryURLStub.reset()
    setenv("OMI_PYTHON_API_URL", "https://finalization-recovery.test/", 1)
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [FinalizationRecoveryURLStub.self]
    let client = APIClient(session: URLSession(configuration: config))
    await client.setTestAuthHeader("Bearer test-token")
    await ConversationFinalizationService.shared.setAPIClientForTesting(client)
    let events = EvidenceEventRecorder()
    let terminal = expectation(description: "the terminal window is judged once finalization is terminal")
    await ConversationFinalizationService.shared.setScreenEvidencePassForTesting(
      MeetingScreenEvidencePass(
        screenshotsEnabled: { true },
        flushScreenActivity: { _ in },
        adjudicate: { _, window in
          let posts = FinalizationRecoveryURLStub.requests.filter { $0.method == "POST" }.count
          await events.record("adjudicate \(window.fingerprint) posts=\(posts)")
          if posts > 0 { terminal.fulfill() }
          return .ready  // the pre-pass settled successfully
        },
        sleep: boundThatNeverFires))
    await ConversationFinalizationService.shared.setMeetingContextSyncForTesting { _ in }
    addTeardownBlock {
      await ConversationFinalizationService.shared.setAPIClientForTesting(nil)
      await ConversationFinalizationService.shared.setScreenEvidencePassForTesting(nil)
      await ConversationFinalizationService.shared.setMeetingContextSyncForTesting(nil)
    }
    defer {
      unsetenv("OMI_PYTHON_API_URL")
      FinalizationRecoveryURLStub.reset()
    }

    let sessionId = try await TranscriptionStorage.shared.startSession(
      source: "desktop",
      clientConversationId: "evidence-recording-id",
      conversationRole: .meeting,
      finalizationStrategy: .cloudReconcile
    )
    try await TranscriptionStorage.shared.finishSession(id: sessionId, reason: .maxDurationRotation)

    await ConversationFinalizationService.shared.finalizeSession(
      id: sessionId, reason: .maxDurationRotation, allowCloudForceProcess: true)
    await fulfillment(of: [terminal], timeout: 5)

    let recorded = await events.events
    XCTAssertEqual(
      recorded,
      [
        "adjudicate meeting-content-v1:1783418401623:1783418458373 posts=0",
        "adjudicate meeting-content-v1:1783418401623:1783418461373 posts=1",
      ],
      "a settled pre-pass must still be re-judged on the widened terminal window")
  }

  /// A 4-hour rotation reads its bound conversation without force-process permission; the socket
  /// close already admitted it to processing, which waits on this pass's marker. Evidence must run.
  func testMaxDurationRotationGathersEvidenceWithoutForceProcess() async throws {
    FinalizationRecoveryURLStub.reset()
    setenv("OMI_PYTHON_API_URL", "https://finalization-recovery.test/", 1)
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [FinalizationRecoveryURLStub.self]
    let client = APIClient(session: URLSession(configuration: config))
    await client.setTestAuthHeader("Bearer test-token")
    await ConversationFinalizationService.shared.setAPIClientForTesting(client)
    let events = EvidenceEventRecorder()
    await ConversationFinalizationService.shared.setScreenEvidencePassForTesting(
      MeetingScreenEvidencePass(
        screenshotsEnabled: { true },
        flushScreenActivity: { _ in await events.record("flush") },
        adjudicate: { conversationID, _ in
          let posts = FinalizationRecoveryURLStub.requests.filter { $0.method == "POST" }.count
          await events.record("adjudicate \(conversationID) posts=\(posts)")
          return .ready
        },
        sleep: boundThatNeverFires))
    await ConversationFinalizationService.shared.setMeetingContextSyncForTesting { _ in
      await events.record("identity")
    }
    addTeardownBlock {
      await ConversationFinalizationService.shared.setAPIClientForTesting(nil)
      await ConversationFinalizationService.shared.setScreenEvidencePassForTesting(nil)
      await ConversationFinalizationService.shared.setMeetingContextSyncForTesting(nil)
    }
    defer {
      unsetenv("OMI_PYTHON_API_URL")
      FinalizationRecoveryURLStub.reset()
    }

    let sessionId = try await TranscriptionStorage.shared.startSession(
      source: "desktop",
      clientConversationId: "evidence-recording-id",
      conversationRole: .meeting,
      finalizationStrategy: .cloudReconcile
    )
    try await TranscriptionStorage.shared.bindBackendConversation(id: sessionId, backendId: "evidence-recording-id")
    try await TranscriptionStorage.shared.finishSession(id: sessionId, reason: .maxDurationRotation)

    await ConversationFinalizationService.shared.finalizeSession(
      id: sessionId, reason: .maxDurationRotation, allowCloudForceProcess: false)

    let recorded = await events.events
    XCTAssertEqual(
      Array(recorded.prefix(3)), ["identity", "flush", "adjudicate evidence-recording-id posts=0"],
      "rotation must gather evidence even without force-process permission")
    let requests = FinalizationRecoveryURLStub.requests.map { "\($0.method) \($0.url.path)" }
    XCTAssertFalse(requests.contains("POST /v1/conversations/evidence-recording-id/finalize"))
    XCTAssertTrue(requests.contains("GET /v1/conversations/evidence-recording-id"))
  }

  func testFailedPreNotesEvidenceIsRetriedRightAfterFinalize() async throws {
    FinalizationRecoveryURLStub.reset()
    setenv("OMI_PYTHON_API_URL", "https://finalization-recovery.test/", 1)
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [FinalizationRecoveryURLStub.self]
    let client = APIClient(session: URLSession(configuration: config))
    await client.setTestAuthHeader("Bearer test-token")
    await ConversationFinalizationService.shared.setAPIClientForTesting(client)
    let events = EvidenceEventRecorder()
    let retried = expectation(description: "screen evidence is retried after finalize")
    await ConversationFinalizationService.shared.setScreenEvidencePassForTesting(
      MeetingScreenEvidencePass(
        screenshotsEnabled: { true },
        flushScreenActivity: { _ in },
        adjudicate: { conversationID, _ in
          let posts = FinalizationRecoveryURLStub.requests.filter { $0.method == "POST" }.count
          await events.record("adjudicate \(conversationID) posts=\(posts)")
          if posts == 0 {
            return .failed("409 conversation_not_completed")
          }
          retried.fulfill()
          return .ready
        },
        sleep: boundThatNeverFires))
    addTeardownBlock {
      await ConversationFinalizationService.shared.setAPIClientForTesting(nil)
      await ConversationFinalizationService.shared.setScreenEvidencePassForTesting(nil)
    }
    defer {
      unsetenv("OMI_PYTHON_API_URL")
      FinalizationRecoveryURLStub.reset()
    }

    let sessionId = try await TranscriptionStorage.shared.startSession(
      source: "desktop",
      clientConversationId: "evidence-recording-id",
      conversationRole: .meeting,
      finalizationStrategy: .cloudReconcile
    )
    try await TranscriptionStorage.shared.finishSession(id: sessionId, reason: .meetingEnded)

    await ConversationFinalizationService.shared.finalizeSession(
      id: sessionId, reason: .meetingEnded, allowCloudForceProcess: true)
    await fulfillment(of: [retried], timeout: 5)

    let recorded = await events.events
    XCTAssertEqual(
      recorded,
      ["adjudicate evidence-recording-id posts=0", "adjudicate evidence-recording-id posts=1"],
      "a failed pre-notes pass must be retried once the backend has finalized")
  }

  func testScreenEvidenceRetryWaitsForTheTerminalFinalizationStatus() async throws {
    FinalizationRecoveryURLStub.reset()
    // `/finalize` answered, but the Cloud Tasks worker is still processing on the first probe.
    FinalizationRecoveryURLStub.setFinalizationStatusBodies([
      Data(
        #"{"job_id":"job-1","status":"queued","terminal":false,"retryable":true,"attempt_count":1,"task_retry_count":0}"#
          .utf8),
      Data(
        #"{"job_id":"job-1","status":"completed","terminal":true,"retryable":false,"attempt_count":1,"task_retry_count":0}"#
          .utf8),
    ])
    setenv("OMI_PYTHON_API_URL", "https://finalization-recovery.test/", 1)
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [FinalizationRecoveryURLStub.self]
    let client = APIClient(session: URLSession(configuration: config))
    await client.setTestAuthHeader("Bearer test-token")
    await ConversationFinalizationService.shared.setAPIClientForTesting(client)
    let events = EvidenceEventRecorder()
    let retried = expectation(description: "screen evidence is retried once finalization is terminal")
    await ConversationFinalizationService.shared.setScreenEvidencePassForTesting(
      MeetingScreenEvidencePass(
        screenshotsEnabled: { true },
        flushScreenActivity: { _ in },
        adjudicate: { _, _ in
          let probes = FinalizationRecoveryURLStub.requests.filter { $0.url.path.hasSuffix("/finalization") }.count
          await events.record("adjudicate probes=\(probes)")
          if probes == 0 {
            return .failed("409 conversation_not_completed")
          }
          retried.fulfill()
          return .ready
        },
        sleep: boundThatNeverFires))
    addTeardownBlock {
      await ConversationFinalizationService.shared.setAPIClientForTesting(nil)
      await ConversationFinalizationService.shared.setScreenEvidencePassForTesting(nil)
    }
    defer {
      unsetenv("OMI_PYTHON_API_URL")
      FinalizationRecoveryURLStub.reset()
    }

    // A rotation fragment: no meeting-completion wake competes for the finalization probes.
    let sessionId = try await TranscriptionStorage.shared.startSession(
      source: "desktop",
      clientConversationId: "evidence-recording-id",
      conversationRole: .meeting,
      finalizationStrategy: .cloudReconcile
    )
    try await TranscriptionStorage.shared.finishSession(id: sessionId, reason: .maxDurationRotation)

    await ConversationFinalizationService.shared.finalizeSession(
      id: sessionId, reason: .maxDurationRotation, allowCloudForceProcess: true)
    await fulfillment(of: [retried], timeout: 5)

    let recorded = await events.events
    XCTAssertEqual(
      recorded, ["adjudicate probes=0", "adjudicate probes=2"],
      "the retry must follow the terminal projection, not the /finalize response or a queued probe")
  }

  func testFreshUploadingSessionWaitsForStaleRecoveryWindow() async throws {
    let sessionId = try await TranscriptionStorage.shared.startSession(source: "desktop")
    try await TranscriptionStorage.shared.finishSession(
      id: sessionId,
      reason: .userStop
    )
    try await TranscriptionStorage.shared.markSessionUploading(id: sessionId)

    let needingFinalization = try await TranscriptionStorage.shared.getSessionsNeedingFinalization(
      uploadingStaleAfter: 300
    )

    XCTAssertFalse(
      needingFinalization.contains { $0.id == sessionId },
      "Fresh uploading sessions should not be retried until the stale recovery window expires"
    )
  }

  func testFreshUploadingSessionCannotBeReclaimedImmediately() async throws {
    let sessionId = try await TranscriptionStorage.shared.startSession(source: "desktop")
    try await TranscriptionStorage.shared.finishSession(
      id: sessionId,
      reason: .userStop
    )

    let firstClaim = try await TranscriptionStorage.shared.markSessionUploading(id: sessionId)
    let secondClaim = try await TranscriptionStorage.shared.markSessionUploading(id: sessionId)

    XCTAssertTrue(firstClaim)
    XCTAssertFalse(secondClaim)
  }

  func testRestartRecoveryDoesNotForceProcessWhenCapturedBackendIdWasNotPersisted() async throws {
    let capturedBackendId = "backend-conversation-123"
    let sessionId = try await TranscriptionStorage.shared.startSession(
      source: "desktop",
      finalizationStrategy: .cloudReconcile
    )
    try await TranscriptionStorage.shared.finishSession(
      id: sessionId,
      reason: .userStop
    )

    await RewindDatabase.shared.close()
    await TranscriptionStorage.shared.invalidateCache()
    try await RewindDatabase.shared.initialize()

    let storedSession = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let recoveredSession = try XCTUnwrap(storedSession)
    XCTAssertNil(recoveredSession.backendId)
    XCTAssertFalse(
      DesktopConversationMatchPolicy.canForceProcessBoundCloudSession(
        capturedBackendId: capturedBackendId,
        persistedBackendId: recoveredSession.backendId
      ),
      "After restart, a captured-but-unpersisted id must not enable current-pointer force-process"
    )
  }

  func testProcessingServerConversationDoesNotStampFinalizationCompletedAt() async throws {
    let conversation = makeServerConversation(status: .processing)

    let sessionId = try await TranscriptionStorage.shared.syncServerConversation(conversation)
    let session = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let unwrappedSession = try XCTUnwrap(session)

    XCTAssertEqual(unwrappedSession.conversationStatus, .processing)
    XCTAssertNil(unwrappedSession.finalizationCompletedAt)
  }

  func testEmptyLocalSegmentsSessionIsDiscardedInsteadOfRetriedForever() async throws {
    let sessionId = try await TranscriptionStorage.shared.startSession(
      source: "desktop",
      finalizationStrategy: .localSegments
    )
    try await TranscriptionStorage.shared.finishSession(
      id: sessionId,
      reason: .userStop
    )

    await ConversationFinalizationService.shared.finalizeSession(
      id: sessionId,
      reason: .userStop
    )

    let session = try await TranscriptionStorage.shared.getSession(id: sessionId)
    XCTAssertNil(session)
  }

  func testFromSegmentsSuccessWithUnverifiedAlternateIDStopsWithoutReadingIt() async throws {
    FinalizationRecoveryURLStub.reset()
    setenv("OMI_PYTHON_API_URL", "https://finalization-recovery.test/", 1)
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [FinalizationRecoveryURLStub.self]
    let client = APIClient(session: URLSession(configuration: config))
    await client.setTestAuthHeader("Bearer test-token")
    await ConversationFinalizationService.shared.setAPIClientForTesting(client)
    addTeardownBlock {
      await ConversationFinalizationService.shared.setAPIClientForTesting(nil)
    }
    defer {
      unsetenv("OMI_PYTHON_API_URL")
      FinalizationRecoveryURLStub.reset()
    }

    let sessionId = try await TranscriptionStorage.shared.startSession(
      source: "desktop",
      finalizationStrategy: .localSegments
    )
    try await TranscriptionStorage.shared.bindBackendConversation(id: sessionId, backendId: "existing-backend-id")
    try await TranscriptionStorage.shared.finishSession(id: sessionId, reason: .userStop)
    try await TranscriptionStorage.shared.appendSegment(
      sessionId: sessionId,
      speaker: 0,
      text: "saved transcript for conflicting completion",
      startTime: 0,
      endTime: 1
    )

    await ConversationFinalizationService.shared.finalizeSession(
      id: sessionId,
      reason: .userStop
    )

    let storedSession = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let session = try XCTUnwrap(storedSession)
    XCTAssertEqual(session.status, .failed)
    XCTAssertEqual(session.retryCount, 0)
    XCTAssertEqual(session.localUploadGuard, .held)
    XCTAssertFalse(session.canRetry)
    XCTAssertEqual(session.backendId, "existing-backend-id")
    XCTAssertFalse(session.backendSynced)
    let segmentCount = try await TranscriptionStorage.shared.getSegmentCount(sessionId: sessionId)
    XCTAssertEqual(segmentCount, 1)

    let requests = FinalizationRecoveryURLStub.requests
    XCTAssertEqual(requests.filter { $0.method == "POST" }.map(\.url.path), ["/v1/conversations/from-segments"])
    XCTAssertTrue(requests.filter { $0.method == "GET" }.isEmpty)
  }

  func testCloudReconciliationExhaustionKeepsRetryingBeforeMaxAttempts() {
    let session = TranscriptionSessionRecord(
      startedAt: Date(timeIntervalSince1970: 1_700_000_000),
      source: ConversationSource.desktop.rawValue,
      retryCount: 3,
      finalizationStrategy: .cloudReconcile
    )

    XCTAssertEqual(
      ConversationFinalizationService.cloudReconciliationExhaustionAction(
        session: session,
        segmentCount: 0
      ),
      .keepRetrying
    )
  }

  func testCloudReconciliationExhaustionFallsBackToLocalSegmentsWhenAvailable() {
    let session = TranscriptionSessionRecord(
      startedAt: Date(timeIntervalSince1970: 1_700_000_000),
      source: ConversationSource.desktop.rawValue,
      retryCount: 4,
      finalizationStrategy: .cloudReconcile
    )

    XCTAssertEqual(
      ConversationFinalizationService.cloudReconciliationExhaustionAction(
        session: session,
        segmentCount: 2
      ),
      .uploadLocalSegments
    )
  }

  func testCloudReconciliationExhaustionDiscardsEmptyDesktopSessions() {
    let session = TranscriptionSessionRecord(
      startedAt: Date(timeIntervalSince1970: 1_700_000_000),
      source: ConversationSource.desktop.rawValue,
      retryCount: 4,
      finalizationStrategy: .cloudReconcile
    )

    XCTAssertEqual(
      ConversationFinalizationService.cloudReconciliationExhaustionAction(
        session: session,
        segmentCount: 0
      ),
      .discardEmptyDesktopSession
    )
  }

  func testExhaustedEmptyDesktopCloudSessionIsDeletedInsteadOfFailed() async throws {
    let sessionId = try await TranscriptionStorage.shared.startSession(
      source: ConversationSource.desktop.rawValue,
      finalizationStrategy: .cloudReconcile
    )
    try await TranscriptionStorage.shared.finishSession(id: sessionId, reason: .userStop)
    for _ in 0..<4 {
      try await TranscriptionStorage.shared.incrementRetryCount(id: sessionId)
    }

    let storedSession = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let session = try XCTUnwrap(storedSession)

    let outcome = try await ConversationFinalizationService.shared.resolveExhaustedCloudReconciliation(
      session: session,
      sessionId: sessionId
    )

    XCTAssertTrue(outcome.handled)
    let deletedSession = try await TranscriptionStorage.shared.getSession(id: sessionId)
    XCTAssertNil(deletedSession)
  }

  func testCloudReconciliationExhaustionReportsEmptyNonDesktopSessions() {
    let session = TranscriptionSessionRecord(
      startedAt: Date(timeIntervalSince1970: 1_700_000_000),
      source: ConversationSource.omi.rawValue,
      retryCount: 4,
      finalizationStrategy: .cloudReconcile
    )

    XCTAssertEqual(
      ConversationFinalizationService.cloudReconciliationExhaustionAction(
        session: session,
        segmentCount: 0
      ),
      .reportFailure
    )
  }

  func testReconciliationFailureDiagnosticsExposeRecoveryInputs() {
    let now = Date(timeIntervalSince1970: 1_700_000_000)
    let session = TranscriptionSessionRecord(
      startedAt: now.addingTimeInterval(-120),
      finishedAt: now.addingTimeInterval(-60),
      source: ConversationSource.desktop.rawValue,
      inputDeviceName: "Built-in Microphone",
      status: .failed,
      retryCount: 5,
      finalizationStrategy: .cloudReconcile,
      finalizationReason: .userStop,
      finalizationStartedAt: now.addingTimeInterval(-30)
    )

    let diagnostics = ReconciliationFailureDiagnostics(
      session: session,
      segmentCount: 2,
      retryCount: 5,
      maxRetries: 5,
      maxLocalFallbackRetries: 3
    )

    XCTAssertEqual(diagnostics.sessionStatus, "failed")
    XCTAssertEqual(diagnostics.finalizationReason, "user_stop")
    XCTAssertTrue(diagnostics.hasFinishedAt)
    XCTAssertTrue(diagnostics.hasInputDeviceName)
    XCTAssertEqual(diagnostics.hasLocalSegments, true)
    XCTAssertEqual(diagnostics.sessionDurationSeconds, 60)
    XCTAssertTrue(diagnostics.localFallbackAvailable)
    XCTAssertEqual(diagnostics.localFallbackRetriesRemaining, 3)
  }

  func testLocalClientConversationIdNeverUploadsABlankStoredId() {
    let started = Date(timeIntervalSince1970: 1_774_646_400)
    func session(_ clientConversationId: String?) -> TranscriptionSessionRecord {
      TranscriptionSessionRecord(
        startedAt: started,
        source: "desktop",
        clientConversationId: clientConversationId)
    }

    // A blank persisted id must fall back to the derived id instead of reaching
    // the wire: from-segments rejects a blank session id, and the chunked upload
    // requires one outright (BasedHardware/omi#15500).
    XCTAssertEqual(
      ConversationFinalizationService.localClientConversationId(session: session(nil), sessionId: 42),
      "macos-local-42-1774646400000")
    XCTAssertEqual(
      ConversationFinalizationService.localClientConversationId(session: session(""), sessionId: 42),
      "macos-local-42-1774646400000")
    XCTAssertEqual(
      ConversationFinalizationService.localClientConversationId(session: session("  \t "), sessionId: 42),
      "macos-local-42-1774646400000")
    XCTAssertEqual(
      ConversationFinalizationService.localClientConversationId(session: session(" stored-id "), sessionId: 42),
      "stored-id")
  }

  func testCompactsOversizedLocalUploadWithoutDroppingText() {
    let segments = (0..<750).map { index in
      APIClient.UploadSegment(
        text: "segment-\(index)",
        speaker: index.isMultiple(of: 2) ? "SPEAKER_00" : "SPEAKER_01",
        speaker_id: index.isMultiple(of: 2) ? 0 : 1,
        is_user: index.isMultiple(of: 2),
        person_id: nil,
        start: Double(index),
        end: Double(index) + 0.5
      )
    }

    let compacted = ConversationFinalizationService.compactSegmentsForBackendLimit(segments)

    XCTAssertEqual(compacted.count, 500)
    XCTAssertEqual(compacted.first?.start, 0)
    XCTAssertEqual(compacted.last?.end, 749.5)
    let compactedText = compacted.map(\.text).joined(separator: " ")
    for index in 0..<750 {
      XCTAssertTrue(compactedText.contains("segment-\(index)"))
    }
    XCTAssertTrue(compacted.contains { $0.speaker == "MIXED" })
  }

  func testS1LineageWireIsOptionalAndRetainsOriginalUnits() throws {
    func request(_ lineage: APIClient.CaptureEvidenceLineage?) -> APIClient.CreateConversationFromSegmentsRequest {
      .init(
        transcript_segments: [
          .init(
            text: "merged", speaker: "SPEAKER_00", speaker_id: 0,
            is_user: true, person_id: nil, start: 0, end: 2)
        ],
        source: "desktop", started_at: nil, finished_at: nil, language: "en",
        client_conversation_id: "root-1", conversation_role: "ambient",
        conversation_finalization_reason: nil, client_processing: nil,
        captureEvidence: lineage)
    }
    let off = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(request(nil))) as? [String: Any])
    XCTAssertNil(off["capture_evidence"])

    let lineage = APIClient.CaptureEvidenceLineage(
      version: 1, capability: "stable_artifact", captureRoot: "root-1",
      clockDomain: "desktop_session_ms", lineage: "complete",
      units: [.init(id: "7", startMs: 0, endMs: 900), .init(id: "8", startMs: 900, endMs: 2000)])
    let on = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(request(lineage))) as? [String: Any])
    let evidence = try XCTUnwrap(on["capture_evidence"] as? [String: Any])
    XCTAssertEqual(evidence["capture_root"] as? String, "root-1")
    let units = try XCTUnwrap(evidence["units"] as? [[String: Any]])
    XCTAssertEqual(units.compactMap { $0["id"] as? String }, ["7", "8"])
    XCTAssertEqual(units.compactMap { $0["end_ms"] as? Int }, [900, 2000])
  }

  func testCompactionLeavesBackendSizedUploadsUnchanged() {
    let segments = (0..<3).map { index in
      APIClient.UploadSegment(
        text: "segment-\(index)",
        speaker: "SPEAKER_00",
        speaker_id: 0,
        is_user: true,
        person_id: "person-1",
        start: Double(index),
        end: Double(index) + 0.5
      )
    }

    let compacted = ConversationFinalizationService.compactSegmentsForBackendLimit(segments)

    XCTAssertEqual(compacted.count, segments.count)
    XCTAssertEqual(compacted.map(\.text), segments.map(\.text))
    XCTAssertEqual(compacted.map(\.speaker), segments.map(\.speaker))
    XCTAssertEqual(compacted.map(\.person_id), segments.map(\.person_id))
  }

  private func makeServerConversation(status: ConversationStatus) -> ServerConversation {
    let createdAt = Date(timeIntervalSince1970: 1_000)
    return ServerConversation(
      id: "server-\(status.rawValue)",
      createdAt: createdAt,
      startedAt: createdAt,
      finishedAt: createdAt.addingTimeInterval(60),
      structured: Structured(
        title: "Title",
        overview: "Overview",
        emoji: "chat",
        category: "other",
        actionItems: [],
        events: []
      ),
      transcriptSegments: [],
      transcriptSegmentsIncluded: true,
      geolocation: nil,
      photos: [],
      appsResults: [],
      source: .desktop,
      language: "en",
      status: status,
      discarded: false,
      deleted: false,
      isLocked: false,
      starred: false,
      folderId: nil,
      inputDeviceName: nil,
      deferred: false
    )
  }
}

private actor EvidenceEventRecorder {
  private(set) var events: [String] = []

  func record(_ event: String) {
    events.append(event)
  }
}

/// A pass bound that never fires on its own: it ends only when the work finishes first and the pass
/// cancels it, so these tests never wait on wall-clock time.
private let boundThatNeverFires: @Sendable (Duration) async -> Void = { _ in
  let (stream, continuation) = AsyncStream<Void>.makeStream()
  for await _ in stream {}
  continuation.finish()
}
