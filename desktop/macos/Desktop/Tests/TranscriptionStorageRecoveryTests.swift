import GRDB
import XCTest

@testable import Omi_Computer

final class TranscriptionStorageRecoveryTests: XCTestCase {
  private var testUserId: String!
  private var userDir: URL?

  override func setUp() async throws {
    try await super.setUp()
    testUserId = "transcription-storage-recovery-test-\(UUID().uuidString)"
    await RewindDatabase.shared.close()
    await TranscriptionStorage.shared.invalidateCache()
    RewindDatabase.currentUserId = testUserId
    await RewindDatabase.shared.configure(userId: testUserId)
    try await RewindDatabase.shared.initialize()

    let appSupport = FileManager.default
      .urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
    userDir =
      appSupport
      .appendingPathComponent("Omi", isDirectory: true)
      .appendingPathComponent(testUserId, isDirectory: true)
  }

  override func tearDown() async throws {
    await RewindDatabase.shared.close()
    await TranscriptionStorage.shared.invalidateCache()
    RewindDatabase.currentUserId = nil
    if let userDir {
      try? FileManager.default.removeItem(at: userDir)
    }
    try await super.tearDown()
  }

  func testResumeExpiryPersistsOriginalOffEdgeInsteadOfExpiryTime() async throws {
    let id = try await TranscriptionStorage.shared.startSession(source: "desktop", conversationRole: .meeting)
    let start = try await ageSession(id)
    try await appendEvidence(id, start: 0, end: 10)
    let offEdge = start.addingTimeInterval(18)
    try await TranscriptionStorage.shared.finishSession(id: id, reason: .meetingEnded, finishedAt: offEdge)
    let session = try await TranscriptionStorage.shared.getSession(id: id)
    XCTAssertEqual(session?.finishedAt, offEdge)
    XCTAssertEqual(session?.finalizationReason, .meetingEnded)
    XCTAssertEqual(session?.status, .pendingUpload)
  }

  @MainActor
  func testCrashRelaunchStartsMeetingSessionWithoutAnAmbientConfirmationFragment() async throws {
    let old = try await TranscriptionStorage.shared.startSession(source: "desktop", conversationRole: .meeting)
    let now = Date()
    let started = now.addingTimeInterval(-600)
    let pool = try await TranscriptionStorage.shared.ensureInitialized()
    try await pool.write { database in
      try database.execute(
        sql: "UPDATE transcription_sessions SET startedAt = ?, createdAt = ? WHERE id = ?",
        arguments: [started, started, old])
    }
    try await TranscriptionStorage.shared.appendSegment(
      sessionId: old, speaker: 0, text: "Before crash", startTime: 0, endTime: 580)
    let beforeRecovery = try await TranscriptionStorage.shared.interruptedMeetingEnd(before: now, now: now)
    XCTAssertEqual(
      beforeRecovery?.timeIntervalSince1970 ?? 0, started.addingTimeInterval(580).timeIntervalSince1970,
      accuracy: 0.001)
    try await TranscriptionStorage.shared.finishSession(id: old, reason: .crashRecovery)
    let end = try await TranscriptionStorage.shared.interruptedMeetingEnd(before: now, now: now)
    XCTAssertEqual(end, beforeRecovery, "startup must work before and after crash finalization wins the race")
    let role = MeetingSessionResumePolicy.relaunchRole(
      hasInterruptedMeeting: end != nil, activeCalendarEventIDs: ["ongoing-event"], callDetected: true)
    XCTAssertEqual(role, .meeting)
    let fresh = try await TranscriptionStorage.shared.startSession(source: "desktop", conversationRole: role)
    var rotations: [MeetingConversationBoundaryPolicy.Transition] = []
    var clock = now
    let detector = MeetingDetector(
      now: { clock }, onChange: { _ in },
      onConfirmedChange: { active in
        if let transition = MeetingConversationBoundaryPolicy.transition(previousRole: role, meetingActive: active) {
          rotations.append(transition)
        }
      }, onConfirmedEvidence: { _ in })
    detector.applyDetected(true, callIDs: ["app:com.hnc.discord"])
    clock += 10
    detector.applyDetected(true, callIDs: ["app:com.hnc.discord"])
    try await TranscriptionStorage.shared.appendSegment(
      sessionId: fresh, speaker: 0, text: "Resumed call", startTime: 0, endTime: 10)
    let newSession = try await TranscriptionStorage.shared.getSessionWithSegments(id: fresh)
    XCTAssertEqual(newSession?.session.conversationRole, .meeting)
    XCTAssertEqual(newSession?.segments.count, 1)
    XCTAssertTrue(rotations.isEmpty, "confirmation continues the meeting session instead of finalizing an ambient row")
    XCTAssertEqual(
      MeetingSessionResumePolicy.relaunchRole(
        hasInterruptedMeeting: true, activeCalendarEventIDs: [], callDetected: true), .ambient)
    XCTAssertEqual(
      MeetingSessionResumePolicy.relaunchRole(
        hasInterruptedMeeting: true, activeCalendarEventIDs: ["ongoing-event"], callDetected: false), .ambient)
    let laterRelaunch = try await TranscriptionStorage.shared.interruptedMeetingEnd(
      before: now, now: now.addingTimeInterval(300))
    XCTAssertEqual(
      laterRelaunch, end, "an active calendar event, rather than an arbitrary relaunch delay, gates recovery")
  }

  func testRelaunchDoesNotAdoptAnExplicitlyStoppedOrAmbientSession() async throws {
    let old = try await TranscriptionStorage.shared.startSession(source: "desktop", conversationRole: .meeting)
    let now = Date()
    let start = now.addingTimeInterval(-60)
    let pool = try await TranscriptionStorage.shared.ensureInitialized()
    try await pool.write { database in
      try database.execute(
        sql: "UPDATE transcription_sessions SET startedAt = ?, createdAt = ? WHERE id = ?",
        arguments: [start, start, old])
    }
    try await appendEvidence(old, start: 0, end: 50)
    try await TranscriptionStorage.shared.finishSession(id: old, reason: .recordingDisabled)
    let stopped = try await TranscriptionStorage.shared.interruptedMeetingEnd(before: Date(), now: Date())
    XCTAssertNil(stopped)
    let ambient = try await TranscriptionStorage.shared.startSession(source: "desktop")
    try await appendEvidence(ambient, start: 0, end: 1)
    let unrelated = try await TranscriptionStorage.shared.interruptedMeetingEnd(before: Date(), now: Date())
    XCTAssertNil(unrelated)
  }

  func testDeleteMatchesExactDerivedUnsyncedIdentityAndLeavesOtherSessions() async throws {
    let target = try await TranscriptionStorage.shared.startSession(source: "desktop")
    let other = try await TranscriptionStorage.shared.startSession(source: "desktop")
    try await appendEvidence(target, start: 0, end: 10)
    try await TranscriptionStorage.shared.finishSession(id: target, reason: .userStop)
    let stored = try await TranscriptionStorage.shared.getSession(id: target)
    let session = try XCTUnwrap(stored)
    let clientID = ConversationFinalizationService.localClientConversationId(session: session, sessionId: target)
    let backendID = ConversationDeletionIdentity.fromSegmentsID(uid: testUserId, clientSessionID: clientID)
    let cached = try await createCompletedShell(backendId: backendID, strategy: .localSegments, segmentText: "cached")
    try await TranscriptionStorage.shared.deleteByBackendId(backendID)
    let deleted = try await TranscriptionStorage.shared.getSession(id: target)
    let untouched = try await TranscriptionStorage.shared.getSession(id: other)
    XCTAssertEqual(deleted?.deleted, true)
    XCTAssertEqual(deleted?.backendSynced, true)
    XCTAssertEqual(untouched?.deleted, false)
    let cachedRow = try await TranscriptionStorage.shared.getSession(id: cached)
    XCTAssertEqual(cachedRow?.deleted, true)
    let pending = try await TranscriptionStorage.shared.getSessionsNeedingFinalization()
    XCTAssertFalse(pending.contains { $0.id == target })
    let bundle = try await TranscriptionStorage.shared.getSessionWithSegments(id: target)
    XCTAssertEqual(bundle?.segments.count, 0)
  }

  func testStaleServerHydrationCannotUndoConfirmedDelete() async throws {
    let id = try await TranscriptionStorage.shared.startSession(source: "desktop", clientConversationId: "chosen-id")
    try await appendEvidence(id, start: 0, end: 10)
    try await TranscriptionStorage.shared.deleteByBackendId("chosen-id")
    let stale = makeServerConversation(
      id: "chosen-id", createdAt: Date(), startedAt: Date(), finishedAt: Date(),
      title: "Stale title", overview: "Stale overview", starred: false, folderId: nil,
      transcriptSegments: [
        TranscriptSegment(
          id: "stale-segment", backendId: "stale-segment", text: "Deleted transcript",
          speaker: "SPEAKER_00", isUser: true, personId: nil, start: 0, end: 10)
      ],
      transcriptSegmentsIncluded: true)
    let directHydration = try await TranscriptionStorage.shared.upsertFromServerConversation(stale)
    XCTAssertEqual(directHydration.sessionId, id)
    XCTAssertFalse(directHydration.changed, "Direct hydration must preserve the confirmed deletion")
    _ = try await TranscriptionStorage.shared.syncServerConversation(stale)
    let session = try await TranscriptionStorage.shared.getSession(id: id)
    XCTAssertEqual(session?.deleted, true)
    let bundle = try await TranscriptionStorage.shared.getSessionWithSegments(id: id)
    XCTAssertEqual(bundle?.segments.count, 0)
    let visible = try await TranscriptionStorage.shared.getSyncedSessions()
    XCTAssertFalse(visible.contains { $0.backendId == "chosen-id" })
  }

  func testDeletionAckCannotPurgeAnotherDatabaseGeneration() async throws {
    let generation = await RewindDatabase.shared.poolGeneration()
    await RewindDatabase.shared.close()
    await TranscriptionStorage.shared.invalidateCache()
    try await RewindDatabase.shared.initialize()
    let other = try await TranscriptionStorage.shared.startSession(source: "desktop")
    do {
      try await TranscriptionStorage.shared.deleteSession(id: other, expectedGeneration: generation)
      XCTFail("Stale upload acknowledgement must be rejected")
    } catch is CancellationError {}
    let survivor = try await TranscriptionStorage.shared.getSession(id: other)
    XCTAssertNotNil(survivor)
  }

  func testUUIDMatchesBackendVector() {
    XCTAssertEqual(
      ConversationDeletionIdentity.fromSegmentsID(uid: "uid1", clientSessionID: "deleted-session"),
      "05aa0151-43a3-5428-a379-ca5f2573bacd")
  }

  private func ageSession(_ id: Int64, finishedAt: Date? = nil) async throws -> Date {
    let startedAt = Date(timeIntervalSince1970: floor(Date().timeIntervalSince1970) - 4 * 86_400)
    let pool = await RewindDatabase.shared.getDatabaseQueue()
    let db = try XCTUnwrap(pool)
    try await db.write { database in
      try database.execute(
        sql: "UPDATE transcription_sessions SET startedAt = ?, createdAt = ?, finishedAt = ? WHERE id = ?",
        arguments: [startedAt, startedAt, finishedAt, id]
      )
    }
    return startedAt
  }

  private func appendEvidence(_ id: Int64, start: Double, end: Double) async throws {
    try await TranscriptionStorage.shared.appendSegment(
      sessionId: id, speaker: 0, text: "Capture evidence", startTime: start, endTime: end
    )
  }

  func testCrashRecoveryUsesMaximumValidSegmentEndAndSurvivesRepeatedRecovery() async throws {
    let id = try await TranscriptionStorage.shared.startSession(source: "desktop")
    let start = try await ageSession(id)
    for (begin, end) in [(0.0, 12.0), (20, 45), (12, 18), (-1, 100), (100, 99), (0, Double.infinity)] {
      try await appendEvidence(id, start: begin, end: end)
    }
    try await TranscriptionStorage.shared.finishSession(id: id, reason: .crashRecovery)
    await RewindDatabase.shared.close()
    await TranscriptionStorage.shared.invalidateCache()
    try await RewindDatabase.shared.initialize()
    try await TranscriptionStorage.shared.finishSession(id: id, reason: .crashRecovery)

    let stored = try await TranscriptionStorage.shared.getSession(id: id)
    let session = try XCTUnwrap(stored)
    XCTAssertEqual(session.finishedAt, start.addingTimeInterval(45))
    XCTAssertEqual(session.status, .pendingUpload)
    XCTAssertEqual(session.finalizationReason, .crashRecovery)
    XCTAssertEqual(session.finalizationStrategy, .cloudReconcile)
  }

  func testCrashRecoveryPreservesPersistedCaptureEnd() async throws {
    let id = try await TranscriptionStorage.shared.startSession(source: "desktop")
    let end = Date(timeIntervalSince1970: floor(Date().timeIntervalSince1970) - 3 * 86_400)
    _ = try await ageSession(id, finishedAt: end)
    try await appendEvidence(id, start: 0, end: 10)
    try await TranscriptionStorage.shared.finishSession(id: id, reason: .crashRecovery)
    let session = try await TranscriptionStorage.shared.getSession(id: id)
    XCTAssertEqual(session?.finishedAt, end, "A persisted stop includes legitimate trailing silence")
  }

  func testCrashRecoveryReplacesInvalidPersistedEndWithEvidenceWithoutDurationCap() async throws {
    let id = try await TranscriptionStorage.shared.startSession(source: "desktop")
    let start = try await ageSession(id, finishedAt: Date(timeIntervalSince1970: 0))
    try await appendEvidence(id, start: 0, end: 2 * 86_400)
    try await TranscriptionStorage.shared.finishSession(id: id, reason: .crashRecovery)
    let session = try await TranscriptionStorage.shared.getSession(id: id)
    XCTAssertEqual(session?.finishedAt, start.addingTimeInterval(2 * 86_400))
  }

  func testCrashRecoveryWithoutValidEvidenceRetainsRowOutsideUploadQueue() async throws {
    for invalidSegments in [false, true] {
      let id = try await TranscriptionStorage.shared.startSession(source: "desktop")
      _ = try await ageSession(id)
      if invalidSegments {
        for (start, end) in [(-1.0, 10.0), (10, 9), (0, 0), (0, Double.infinity), (0, 5 * 86_400)] {
          try await appendEvidence(id, start: start, end: end)
        }
      }
      try await TranscriptionStorage.shared.finishSession(id: id, reason: .crashRecovery)
      let session = try await TranscriptionStorage.shared.getSession(id: id)
      XCTAssertEqual(session?.status, .recording)
      XCTAssertNil(session?.finishedAt)
      let pending = try await TranscriptionStorage.shared.getSessionsNeedingFinalization()
      XCTAssertFalse(pending.contains { $0.id == id })
    }
  }

  func testSubsecondCrashEvidenceRetainsMinimumUploadInterval() async throws {
    let id = try await TranscriptionStorage.shared.startSession(source: "desktop")
    let start = try await ageSession(id)
    try await appendEvidence(id, start: 0, end: 0.25)
    try await TranscriptionStorage.shared.finishSession(id: id, reason: .crashRecovery)
    let stored = try await TranscriptionStorage.shared.getSession(id: id)
    XCTAssertEqual(stored?.finishedAt, start.addingTimeInterval(1))
  }

  func testExplicitStopStillUsesStopTimeInsteadOfLastSegment() async throws {
    let id = try await TranscriptionStorage.shared.startSession(source: "desktop")
    _ = try await ageSession(id)
    try await appendEvidence(id, start: 0, end: 10)
    let before = Date()
    try await TranscriptionStorage.shared.finishSession(id: id, reason: .userStop)
    let after = Date()
    let stored = try await TranscriptionStorage.shared.getSession(id: id)
    let end = try XCTUnwrap(stored?.finishedAt)
    XCTAssertGreaterThanOrEqual(end.timeIntervalSince1970, before.timeIntervalSince1970 - 0.001)
    XCTAssertLessThanOrEqual(end.timeIntervalSince1970, after.timeIntervalSince1970 + 0.001)
    XCTAssertEqual(stored?.finalizationReason, .userStop)
  }

  func testBoundRecordingSessionIsStillCrashRecoverable() async throws {
    let sessionId = try await TranscriptionStorage.shared.startSession(source: "desktop")
    try await TranscriptionStorage.shared.bindBackendConversation(
      id: sessionId,
      backendId: "backend-conversation-recording"
    )

    let crashed = try await TranscriptionStorage.shared.getCrashedSessions()

    XCTAssertTrue(
      crashed.contains { $0.id == sessionId },
      "Unsynced sessions bound to a backend conversation id must remain crash-recoverable"
    )
  }

  func testBoundPendingUploadSessionIsStillRecoverable() async throws {
    let sessionId = try await TranscriptionStorage.shared.startSession(source: "desktop")
    try await TranscriptionStorage.shared.bindBackendConversation(
      id: sessionId,
      backendId: "backend-conversation-pending"
    )
    _ = try await ageSession(sessionId)
    try await appendEvidence(sessionId, start: 0, end: 10)
    try await TranscriptionStorage.shared.finishSession(id: sessionId, reason: .crashRecovery)

    let pending = try await TranscriptionStorage.shared.getPendingUploadSessions()

    XCTAssertTrue(
      pending.contains { $0.id == sessionId },
      "Unsynced pending sessions with a backend conversation id must still be retried"
    )
  }

  func testBoundFailedSessionIsStillRetryable() async throws {
    let sessionId = try await TranscriptionStorage.shared.startSession(source: "desktop")
    try await TranscriptionStorage.shared.bindBackendConversation(
      id: sessionId,
      backendId: "backend-conversation-failed"
    )
    try await TranscriptionStorage.shared.markSessionFailed(id: sessionId, error: "transient test failure")

    let failed = try await TranscriptionStorage.shared.getFailedSessions()

    XCTAssertTrue(
      failed.contains { $0.id == sessionId },
      "Unsynced failed sessions with a backend conversation id must still be retried"
    )
  }

  func testCompletedBackendSyncedSessionIsNotRecovered() async throws {
    let sessionId = try await TranscriptionStorage.shared.startSession(source: "desktop")
    try await TranscriptionStorage.shared.markSessionCompleted(
      id: sessionId,
      backendId: "backend-conversation-completed"
    )

    let needingRecovery = try await TranscriptionStorage.shared.getSessionsNeedingRecovery()

    XCTAssertFalse(
      needingRecovery.contains { $0.id == sessionId },
      "Completed backend-synced sessions should not re-enter recovery queues"
    )
  }

  func testBackendHydratesCompletedLocalSegmentUploadShellEvenWhenLocalTimestampIsNewer() async throws {
    let backendId = "backend-conversation-local-segments"
    let sessionId = try await createCompletedShell(
      backendId: backendId,
      strategy: .localSegments,
      segmentText: "local transcript segment"
    )
    try await TranscriptionStorage.shared.updateStarred(id: sessionId, starred: true)
    try await TranscriptionStorage.shared.updateFolderByBackendId(backendId, folderId: "local-folder")

    let storedLocalShell = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let localShell = try XCTUnwrap(storedLocalShell)
    XCTAssertTrue(localShell.backendSynced)
    XCTAssertEqual(localShell.finalizationStrategy, .localSegments)
    XCTAssertEqual(localShell.title ?? "", "")
    XCTAssertEqual(localShell.overview ?? "", "")

    let serverConversation = makeServerConversation(
      id: backendId,
      createdAt: localShell.startedAt.addingTimeInterval(-60),
      startedAt: localShell.startedAt,
      finishedAt: localShell.updatedAt.addingTimeInterval(-60),
      title: "Processed backend title",
      overview: "Processed backend overview",
      starred: false,
      folderId: "server-folder"
    )

    let result = try await TranscriptionStorage.shared.upsertFromServerConversation(serverConversation)

    XCTAssertEqual(result.sessionId, sessionId)
    XCTAssertTrue(result.changed)

    let storedHydrated = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let hydrated = try XCTUnwrap(storedHydrated)
    XCTAssertEqual(hydrated.title, "Processed backend title")
    XCTAssertEqual(hydrated.overview, "Processed backend overview")
    XCTAssertTrue(hydrated.starred, "Hydration must not erase newer local star mutations")
    XCTAssertEqual(hydrated.folderId, "local-folder", "Hydration must not erase newer local folder mutations")
    XCTAssertFalse(hydrated.deleted, "Hydration must keep an active conversation visible")
  }

  func testBackendHydratesCompletedCloudReconcileShellEvenWhenLocalTimestampIsNewer() async throws {
    let backendId = "backend-conversation-cloud-reconcile"
    let sessionId = try await createCompletedShell(
      backendId: backendId,
      strategy: .cloudReconcile,
      segmentText: "cloud transcript segment"
    )
    let storedLocalShell = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let localShell = try XCTUnwrap(storedLocalShell)

    let serverConversation = makeServerConversation(
      id: backendId,
      createdAt: localShell.startedAt.addingTimeInterval(-60),
      startedAt: localShell.startedAt,
      finishedAt: localShell.updatedAt.addingTimeInterval(-60),
      title: "Processed cloud title",
      overview: "Processed cloud overview",
      starred: false,
      folderId: nil
    )

    let result = try await TranscriptionStorage.shared.upsertFromServerConversation(serverConversation)

    XCTAssertTrue(result.changed)
    let storedHydrated = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let hydrated = try XCTUnwrap(storedHydrated)
    XCTAssertEqual(hydrated.title, "Processed cloud title")
    XCTAssertEqual(hydrated.overview, "Processed cloud overview")
  }

  func testEmptyBackendStructuredDataDoesNotChurnNewerLocalShell() async throws {
    let backendId = "backend-conversation-empty-structured"
    let sessionId = try await createCompletedShell(
      backendId: backendId,
      strategy: .localSegments,
      segmentText: "local transcript segment"
    )
    let storedLocalShell = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let localShell = try XCTUnwrap(storedLocalShell)

    let serverConversation = makeServerConversation(
      id: backendId,
      createdAt: localShell.startedAt.addingTimeInterval(-60),
      startedAt: localShell.startedAt,
      finishedAt: localShell.updatedAt.addingTimeInterval(-60),
      title: "",
      overview: "",
      starred: false,
      folderId: nil
    )

    let result = try await TranscriptionStorage.shared.upsertFromServerConversation(serverConversation)

    XCTAssertFalse(result.changed)
    let storedStillShell = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let stillShell = try XCTUnwrap(storedStillShell)
    XCTAssertEqual(stillShell.title ?? "", "")
    XCTAssertEqual(stillShell.overview ?? "", "")
  }

  func testLocallyEditedTitleStillAllowsMissingBackendFieldsToHydrate() async throws {
    let backendId = "backend-conversation-local-title"
    let sessionId = try await createCompletedShell(
      backendId: backendId,
      strategy: .localSegments,
      segmentText: "local transcript segment"
    )
    try await TranscriptionStorage.shared.updateTitleByBackendId(backendId, title: "Local title edit")
    let storedLocalShell = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let localShell = try XCTUnwrap(storedLocalShell)

    let serverConversation = makeServerConversation(
      id: backendId,
      createdAt: localShell.startedAt.addingTimeInterval(-60),
      startedAt: localShell.startedAt,
      finishedAt: localShell.updatedAt.addingTimeInterval(-60),
      title: "Backend title",
      overview: "Backend overview",
      starred: false,
      folderId: nil
    )

    let result = try await TranscriptionStorage.shared.upsertFromServerConversation(serverConversation)

    XCTAssertTrue(result.changed)
    let storedPreserved = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let preserved = try XCTUnwrap(storedPreserved)
    XCTAssertEqual(preserved.title, "Local title edit")
    XCTAssertEqual(preserved.overview, "Backend overview")
  }

  func testUnknownRevisionEmptyProjectionDoesNotBlockLaterStructuredHydration() async throws {
    let backendId = "backend-conversation-json-array-hydration"
    let sessionId = try await createCompletedShell(
      backendId: backendId,
      strategy: .localSegments,
      segmentText: "local transcript segment"
    )
    let storedShell = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let shell = try XCTUnwrap(storedShell)

    let emptyStructured = makeServerConversation(
      id: backendId,
      createdAt: shell.startedAt.addingTimeInterval(-60),
      startedAt: shell.startedAt,
      finishedAt: shell.updatedAt.addingTimeInterval(60),
      title: "",
      overview: "",
      starred: false,
      folderId: nil
    )
    let emptyResult = try await TranscriptionStorage.shared.upsertFromServerConversation(emptyStructured)
    XCTAssertFalse(emptyResult.changed)
    let storedEmpty = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let empty = try XCTUnwrap(storedEmpty)
    XCTAssertNil(empty.actionItemsJson)

    try await TranscriptionStorage.shared.updateTitleByBackendId(backendId, title: "Local title edit")
    let storedLocalMutation = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let localMutation = try XCTUnwrap(storedLocalMutation)

    let hydratedStructured = makeServerConversation(
      id: backendId,
      createdAt: shell.startedAt.addingTimeInterval(-60),
      startedAt: shell.startedAt,
      finishedAt: localMutation.updatedAt.addingTimeInterval(-60),
      title: "Backend title",
      overview: "Backend overview",
      starred: false,
      folderId: nil,
      actionItems: [
        ActionItem(description: "Follow up", completed: false, deleted: false)
      ]
    )

    let hydratedResult = try await TranscriptionStorage.shared.upsertFromServerConversation(hydratedStructured)

    XCTAssertTrue(hydratedResult.changed)
    let storedHydrated = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let hydrated = try XCTUnwrap(storedHydrated)
    XCTAssertEqual(hydrated.title, "Local title edit")
    XCTAssertEqual(hydrated.overview, "Backend overview")
    XCTAssertNotEqual(hydrated.actionItemsJson, "[]")
    XCTAssertTrue(hydrated.actionItemsJson?.contains("Follow up") ?? false)
  }

  func testDetailSegmentsHydrateEvenWhenSessionRowIsSkippedAsLocallyNewer() async throws {
    let backendId = "backend-conversation-detail-segments"
    let sessionId = try await createCompletedShell(
      backendId: backendId,
      strategy: .localSegments,
      segmentText: "local transcript segment"
    )
    try await TranscriptionStorage.shared.updateTitleByBackendId(backendId, title: "Local title edit")
    let storedLocalShell = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let localShell = try XCTUnwrap(storedLocalShell)

    let serverConversation = makeServerConversation(
      id: backendId,
      createdAt: localShell.startedAt.addingTimeInterval(-60),
      startedAt: localShell.startedAt,
      finishedAt: localShell.updatedAt.addingTimeInterval(-60),
      title: "",
      overview: "",
      starred: false,
      folderId: nil,
      transcriptSegments: [
        TranscriptSegment(
          id: "backend-segment-1",
          backendId: "backend-segment-1",
          text: "backend enriched segment",
          speaker: "SPEAKER_01",
          isUser: true,
          personId: "person-1",
          start: 0,
          end: 1
        )
      ],
      transcriptSegmentsIncluded: true
    )

    let syncedId = try await TranscriptionStorage.shared.syncServerConversation(serverConversation)

    XCTAssertEqual(syncedId, sessionId)
    let storedPreserved = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let preserved = try XCTUnwrap(storedPreserved)
    XCTAssertEqual(preserved.title, "Local title edit")
    let storedBundle = try await TranscriptionStorage.shared.getSessionWithSegments(id: sessionId)
    let bundle = try XCTUnwrap(storedBundle)
    XCTAssertEqual(bundle.segments.count, 1)
    XCTAssertEqual(bundle.segments[0].segmentId, "backend-segment-1")
    XCTAssertEqual(bundle.segments[0].speakerLabel, "SPEAKER_01")
    XCTAssertTrue(bundle.segments[0].isUser)
    XCTAssertEqual(bundle.segments[0].personId, "person-1")
  }

  func testDetailSegmentHydrationPreservesExistingSpeakerAssignment() async throws {
    let backendId = "backend-conversation-preserve-speaker-assignment"
    let sessionId = try await createCompletedShell(
      backendId: backendId,
      strategy: .localSegments,
      segmentText: "local transcript segment"
    )
    let storedLocalShell = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let localShell = try XCTUnwrap(storedLocalShell)

    let initialDetail = makeServerConversation(
      id: backendId,
      createdAt: localShell.startedAt.addingTimeInterval(-60),
      startedAt: localShell.startedAt,
      finishedAt: localShell.updatedAt.addingTimeInterval(-60),
      title: "",
      overview: "",
      starred: false,
      folderId: nil,
      transcriptSegments: [
        TranscriptSegment(
          id: "backend-segment-1",
          backendId: "backend-segment-1",
          text: "backend enriched segment",
          speaker: "SPEAKER_01",
          isUser: true,
          personId: "person-backend",
          start: 0,
          end: 1
        )
      ],
      transcriptSegmentsIncluded: true
    )
    _ = try await TranscriptionStorage.shared.syncServerConversation(initialDetail)
    try await TranscriptionStorage.shared.updateSegmentSpeakerAssignment(
      backendConversationId: backendId,
      segmentIds: ["backend-segment-1"],
      personId: "person-local",
      isUser: false
    )

    let staleDetail = makeServerConversation(
      id: backendId,
      createdAt: localShell.startedAt.addingTimeInterval(-60),
      startedAt: localShell.startedAt,
      finishedAt: localShell.updatedAt.addingTimeInterval(-60),
      title: "",
      overview: "",
      starred: false,
      folderId: nil,
      transcriptSegments: [
        TranscriptSegment(
          id: "backend-segment-1",
          backendId: "backend-segment-1",
          text: "backend refreshed text",
          speaker: "SPEAKER_02",
          isUser: false,
          personId: nil,
          start: 0,
          end: 1
        )
      ],
      transcriptSegmentsIncluded: true
    )

    _ = try await TranscriptionStorage.shared.syncServerConversation(staleDetail)

    let storedBundle = try await TranscriptionStorage.shared.getSessionWithSegments(id: sessionId)
    let bundle = try XCTUnwrap(storedBundle)
    XCTAssertEqual(bundle.segments.count, 1)
    XCTAssertEqual(bundle.segments[0].text, "backend refreshed text")
    XCTAssertEqual(bundle.segments[0].speakerLabel, "SPEAKER_02")
    XCTAssertFalse(bundle.segments[0].isUser)
    XCTAssertEqual(bundle.segments[0].personId, "person-local")
  }

  func testServerRevisionReplacesStaleMetadataWithoutDowngradingCachedDetail() async throws {
    let backendId = "backend-versioned-cache"
    let sessionId = try await createCompletedShell(
      backendId: backendId,
      strategy: .localSegments,
      segmentText: "local segment"
    )
    let created = Date(timeIntervalSince1970: 100)
    let revision1 = Date(timeIntervalSince1970: 1_000)
    let revision2 = Date(timeIntervalSince1970: 2_000)

    let detail = makeServerConversation(
      id: backendId,
      createdAt: created,
      updatedAt: revision1,
      startedAt: created,
      finishedAt: created.addingTimeInterval(60),
      title: "First server title",
      overview: "First summary",
      starred: false,
      folderId: nil,
      transcriptSegments: [
        TranscriptSegment(
          id: "segment-1",
          backendId: "segment-1",
          text: "canonical transcript",
          speaker: "SPEAKER_00",
          isUser: true,
          personId: nil,
          start: 0,
          end: 1
        )
      ],
      transcriptSegmentsIncluded: true
    )
    _ = try await TranscriptionStorage.shared.syncServerConversation(detail)

    let newerListProjection = makeServerConversation(
      id: backendId,
      createdAt: created,
      updatedAt: revision2,
      startedAt: created,
      finishedAt: created.addingTimeInterval(60),
      title: "Newer server title",
      overview: "Processing finished",
      starred: true,
      folderId: "work"
    )
    _ = try await TranscriptionStorage.shared.syncServerConversation(newerListProjection)

    let storedRecord = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let record = try XCTUnwrap(storedRecord)
    XCTAssertEqual(record.serverUpdatedAt, revision2)
    XCTAssertEqual(record.cacheCompleteness, .detail)
    XCTAssertEqual(record.title, "Newer server title")
    XCTAssertEqual(record.overview, "Processing finished")
    XCTAssertTrue(record.starred)
    XCTAssertEqual(record.folderId, "work")
    let storedDetail = try await TranscriptionStorage.shared.getCachedConversation(id: backendId)
    let cachedDetail = try XCTUnwrap(storedDetail)
    XCTAssertEqual(cachedDetail.transcriptSegments.map(\.text), ["canonical transcript"])
    XCTAssertTrue(cachedDetail.transcriptSegmentsIncluded)
  }

  func testOlderServerRevisionCannotRegressCachedConversation() async throws {
    let backendId = "backend-version-ordering"
    let sessionId = try await createCompletedShell(
      backendId: backendId,
      strategy: .localSegments,
      segmentText: "local segment"
    )
    let created = Date(timeIntervalSince1970: 100)
    let newest = makeServerConversation(
      id: backendId,
      createdAt: created,
      updatedAt: Date(timeIntervalSince1970: 3_000),
      startedAt: created,
      finishedAt: created.addingTimeInterval(60),
      title: "Newest",
      overview: "Newest summary",
      starred: true,
      folderId: "new-folder"
    )
    _ = try await TranscriptionStorage.shared.syncServerConversation(newest)
    let stale = makeServerConversation(
      id: backendId,
      createdAt: created,
      updatedAt: Date(timeIntervalSince1970: 2_000),
      startedAt: created,
      finishedAt: created.addingTimeInterval(60),
      title: "Stale",
      overview: "Stale summary",
      starred: false,
      folderId: nil
    )

    _ = try await TranscriptionStorage.shared.syncServerConversation(stale)

    let storedRecord = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let record = try XCTUnwrap(storedRecord)
    XCTAssertEqual(record.title, "Newest")
    XCTAssertEqual(record.overview, "Newest summary")
    XCTAssertTrue(record.starred)
    XCTAssertEqual(record.folderId, "new-folder")
  }

  func testOlderDetailProjectionAddsTranscriptWithoutRegressingNewerListMetadata() async throws {
    let backendId = "backend-older-detail"
    let sessionId = try await createCompletedShell(
      backendId: backendId,
      strategy: .localSegments,
      segmentText: "local segment"
    )
    let created = Date(timeIntervalSince1970: 100)
    let newestRevision = Date(timeIntervalSince1970: 3_000)
    let newestList = makeServerConversation(
      id: backendId,
      createdAt: created,
      updatedAt: newestRevision,
      startedAt: created,
      finishedAt: created.addingTimeInterval(60),
      title: "Newest title",
      overview: "Newest summary",
      starred: true,
      folderId: "new-folder"
    )
    _ = try await TranscriptionStorage.shared.syncServerConversation(newestList)
    let olderDetail = makeServerConversation(
      id: backendId,
      createdAt: created,
      updatedAt: Date(timeIntervalSince1970: 2_000),
      startedAt: created,
      finishedAt: created.addingTimeInterval(60),
      title: "Stale title",
      overview: "Stale summary",
      starred: false,
      folderId: nil,
      transcriptSegments: [
        TranscriptSegment(
          id: "segment-1",
          backendId: "segment-1",
          text: "detail transcript",
          speaker: "SPEAKER_00",
          isUser: true,
          personId: nil,
          start: 0,
          end: 1
        )
      ],
      transcriptSegmentsIncluded: true
    )

    _ = try await TranscriptionStorage.shared.syncServerConversation(olderDetail)

    let storedRecord = try await TranscriptionStorage.shared.getSession(id: sessionId)
    let record = try XCTUnwrap(storedRecord)
    XCTAssertEqual(record.serverUpdatedAt, newestRevision)
    XCTAssertEqual(record.title, "Newest title")
    XCTAssertEqual(record.overview, "Newest summary")
    XCTAssertTrue(record.starred)
    XCTAssertEqual(record.folderId, "new-folder")
    XCTAssertEqual(record.cacheCompleteness, .detail)
    let storedDetail = try await TranscriptionStorage.shared.getCachedConversation(id: backendId)
    let detail = try XCTUnwrap(storedDetail)
    XCTAssertEqual(detail.transcriptSegments.map(\.text), ["detail transcript"])
  }

  func testDetailRevisionsReplaceMetadataAndSegmentsIndependently() async throws {
    let backendId = "backend-boundary-and-deletion"
    let created = Date(timeIntervalSince1970: 100)

    func sync(_ revision: TimeInterval, title: String, lines: [String]) async throws -> ServerConversation {
      let detail = makeServerConversation(
        id: backendId,
        createdAt: created,
        updatedAt: Date(timeIntervalSince1970: revision),
        startedAt: created,
        finishedAt: created.addingTimeInterval(60),
        title: title,
        overview: "",
        starred: true,
        folderId: "work",
        transcriptSegments: lines.enumerated().map { index, line in
          TranscriptSegment(
            id: line, backendId: line, text: line, speaker: "SPEAKER_00", isUser: true,
            personId: nil, start: Double(index), end: Double(index + 1)
          )
        },
        transcriptSegmentsIncluded: true
      )
      _ = try await TranscriptionStorage.shared.syncServerConversation(detail, notifySiri: false)
      let cached = try await TranscriptionStorage.shared.getCachedConversation(id: backendId)
      return try XCTUnwrap(cached)
    }

    _ = try await sync(50, title: "", lines: ["b", "c"])
    let full = try await sync(50, title: "Full", lines: ["a", "b", "c"])
    XCTAssertEqual(full.structured.title, "Full")
    XCTAssertEqual(full.transcriptSegments.map(\.text), ["a", "b", "c"])

    // Known Mac bug: a late, older detail can restore deleted lines despite the metadata
    // check. This records current behavior until the client rejects stale segments too.
    let stale = try await sync(40, title: "Older", lines: ["new line"])
    XCTAssertEqual(stale.structured.title, "Full")
    XCTAssertEqual(stale.transcriptSegments.map(\.text), ["new line"])

    let cut = try await sync(80, title: "", lines: ["a", "c"])
    XCTAssertEqual(cut.structured.title, "")
    XCTAssertEqual(cut.transcriptSegments.map(\.text), ["a", "c"])
    let both = try await sync(90, title: "", lines: ["c"])
    XCTAssertEqual(both.transcriptSegments.map(\.text), ["c"])
    XCTAssertTrue(both.starred)
    XCTAssertEqual(both.folderId, "work")
  }

  private func createCompletedShell(
    backendId: String,
    strategy: TranscriptionFinalizationStrategy,
    segmentText: String
  ) async throws -> Int64 {
    let sessionId = try await TranscriptionStorage.shared.startSession(
      source: ConversationSource.desktop.rawValue,
      finalizationStrategy: strategy
    )
    try await TranscriptionStorage.shared.appendSegment(
      sessionId: sessionId,
      speaker: 0,
      text: segmentText,
      startTime: 0,
      endTime: 1
    )
    try await TranscriptionStorage.shared.finishSession(id: sessionId, reason: .userStop)
    try await TranscriptionStorage.shared.markSessionCompleted(
      id: sessionId,
      backendId: backendId,
      conversationStatus: .completed
    )
    return sessionId
  }

  private func makeServerConversation(
    id: String,
    createdAt: Date,
    updatedAt: Date? = nil,
    startedAt: Date,
    finishedAt: Date,
    title: String,
    overview: String,
    starred: Bool,
    folderId: String?,
    actionItems: [ActionItem] = [],
    events: [Event] = [],
    transcriptSegments: [TranscriptSegment] = [],
    transcriptSegmentsIncluded: Bool = false
  ) -> ServerConversation {
    ServerConversation(
      id: id,
      createdAt: createdAt,
      updatedAt: updatedAt,
      startedAt: startedAt,
      finishedAt: finishedAt,
      structured: Structured(
        title: title,
        overview: overview,
        emoji: "",
        category: "other",
        actionItems: actionItems,
        events: events
      ),
      transcriptSegments: transcriptSegments,
      transcriptSegmentsIncluded: transcriptSegmentsIncluded,
      geolocation: nil,
      photos: [],
      appsResults: [],
      source: .desktop,
      language: "en",
      status: .completed,
      discarded: false,
      deleted: false,
      isLocked: false,
      starred: starred,
      folderId: folderId,
      inputDeviceName: nil,
      deferred: false
    )
  }
}
