import GRDB
import XCTest

@testable import Omi_Computer

final class ScreenActivityLosslessSyncTests: XCTestCase {
  func testFrameRequestPayloadCarriesLocalExclusionAttestationAndBoundedRetention() throws {
    let payload = ScreenActivitySyncService.frameRequestSyncPayload(
      rows: [["id": 42]], accountGeneration: 7, retentionDays: 1)
    XCTAssertEqual(payload["deviceRetentionSeconds"] as? Int, 86_400)
    let rows = try XCTUnwrap(payload["rows"] as? [[String: Any]])
    XCTAssertEqual(rows.first?["captureEligible"] as? Bool, true)
    XCTAssertEqual(ScreenActivitySyncService.boundedDeviceRetentionSeconds(retentionDays: 30), 518_400)
    XCTAssertNil(ScreenActivitySyncService.boundedDeviceRetentionSeconds(retentionDays: 0))
  }

  func testFrameRequestRecoveryRetriesClaimedUploadsButNotUploadedPixels() {
    XCTAssertTrue(ScreenActivitySyncService.shouldClaimFrameRequest(state: "requested"))
    XCTAssertFalse(ScreenActivitySyncService.shouldClaimFrameRequest(state: "claimed"))
    XCTAssertTrue(ScreenActivitySyncService.shouldUploadFrameRequest(state: "requested"))
    XCTAssertTrue(ScreenActivitySyncService.shouldUploadFrameRequest(state: "claimed"))
    XCTAssertFalse(ScreenActivitySyncService.shouldUploadFrameRequest(state: "uploaded"))
  }

  func testTerminalAuthAndAccountDeletionResponsesStopScreenSyncRetries() {
    XCTAssertEqual(
      ScreenActivitySyncService.terminalStopReason(statusCode: 401, responseBody: "{}"),
      "unauthorized_after_refresh")
    XCTAssertEqual(
      ScreenActivitySyncService.terminalStopReason(
        statusCode: 403, responseBody: #"{"detail":{"code":"account_deletion_in_progress"}}"#),
      "account_deletion_in_progress")
    XCTAssertNil(ScreenActivitySyncService.terminalStopReason(statusCode: 403, responseBody: "{}"))
    XCTAssertNil(ScreenActivitySyncService.terminalStopReason(statusCode: 503, responseBody: "{}"))
  }

  func testMigrationPreservesPopulatedLegacyRowsAndStartsThemPending() throws {
    let queue = try makeLegacyQueue()
    try queue.write { db in
      try db.execute(
        sql: """
          INSERT INTO screenshots (timestamp, appName, windowTitle, ocrText, embedding, deviceName, clientDeviceId)
          VALUES (?, ?, ?, ?, NULL, ?, ?)
          """,
        arguments: [
          Date(timeIntervalSince1970: 1_700_000_000), "SyntheticApp", "SyntheticWindow", "legacy text", "Test Mac",
          "test-device",
        ])

      try RewindDatabase.installScreenActivitySyncStateSchema(db)

      let row = try XCTUnwrap(Row.fetchOne(db, sql: "SELECT * FROM screenshots"))
      XCTAssertEqual(row["appName"] as? String, "SyntheticApp")
      XCTAssertEqual(row["ocrText"] as? String, "legacy text")
      XCTAssertEqual(row["screenActivitySyncState"] as? Int64, Int64(ScreenActivitySyncState.pending.rawValue))
      XCTAssertEqual(
        try String.fetchOne(
          db,
          sql: "SELECT name FROM sqlite_master WHERE type = 'index' AND name = 'idx_screenshots_screen_activity_sync'"),
        "idx_screenshots_screen_activity_sync")
    }
  }

  func testRowUnreadyAtFirstSweepIsDeliveredAfterOCRAndEmbeddingCanFollowLater() throws {
    let queue = try makeLegacyQueue()
    let cutoff = Date(timeIntervalSince1970: 1_700_001_000)
    try queue.write { db in
      try RewindDatabase.installScreenActivitySyncStateSchema(db)
      try db.execute(
        sql: """
          INSERT INTO screenshots (timestamp, appName, windowTitle, ocrText)
          VALUES (?, ?, ?, NULL)
          """,
        arguments: [Date(timeIntervalSince1970: 1_700_000_000), "SyntheticApp", "SyntheticWindow"])

      try ScreenActivitySyncService.compactClosedBuckets(db: db, now: cutoff, slack: 0)
      XCTAssertTrue(
        try ScreenActivitySyncService.fetchSyncCandidates(db: db, limit: 100, now: cutoff, slack: 0, embeddingGrace: 0)
          .isEmpty)

      try db.execute(sql: "UPDATE screenshots SET ocrText = ? WHERE id = 1", arguments: ["OCR arrived later"])
      let textCandidates = try ScreenActivitySyncService.fetchSyncCandidates(
        db: db, limit: 100, now: cutoff, slack: 0, embeddingGrace: 0)
      XCTAssertEqual(textCandidates.map(\.id), [1])
      XCTAssertFalse(textCandidates[0].hasEmbedding)
      try ScreenActivitySyncService.markCandidatesSynced(db: db, candidates: textCandidates)
      XCTAssertEqual(
        try Int.fetchOne(db, sql: "SELECT screenActivitySyncState FROM screenshots WHERE id = 1"),
        ScreenActivitySyncState.textSynced.rawValue)

      let embedding = [Float(0.25), Float(-0.5)].withUnsafeBytes { Data($0) }
      try db.execute(sql: "UPDATE screenshots SET embedding = ? WHERE id = 1", arguments: [embedding])
      let vectorCandidates = try ScreenActivitySyncService.fetchSyncCandidates(
        db: db, limit: 100, now: cutoff, slack: 0, embeddingGrace: 0)
      XCTAssertEqual(vectorCandidates.map(\.id), [1])
      XCTAssertTrue(vectorCandidates[0].hasEmbedding)
      try ScreenActivitySyncService.markCandidatesSynced(db: db, candidates: vectorCandidates)
      XCTAssertEqual(
        try Int.fetchOne(db, sql: "SELECT screenActivitySyncState FROM screenshots WHERE id = 1"),
        ScreenActivitySyncState.fullySynced.rawValue)
    }
  }

  /// The defect this pins: eligibility must be per *bucket*, not per row.
  ///
  /// With a per-row `timestamp <= now - slack` test, the early rows of a bucket become eligible
  /// while its later rows do not, so the bucket is ranked twice and ships two winners. Replayed
  /// over 7,346 real OCR-bearing rows that shipped 5,517 rows where bucket-aligned ranking ships
  /// 3,842 — 44% more than intended, which is most of the compaction saving.
  func testAPartiallyAgedBucketIsNotRankedUntilTheWholeBucketHasClosed() throws {
    let queue = try makeLegacyQueue()
    // 1_700_000_100 is bucket-aligned (divisible by 300), so both rows land in the bucket
    // [1_700_000_100, 1_700_000_400): an early row and a late row.
    let bucketStart = Date(timeIntervalSince1970: 1_700_000_100)
    try queue.write { db in
      try RewindDatabase.installScreenActivitySyncStateSchema(db)
      for (offset, text) in [(10.0, "early row"), (290.0, "the late row has the longest text")] {
        try db.execute(
          sql: "INSERT INTO screenshots (timestamp, appName, windowTitle, ocrText) VALUES (?, ?, ?, ?)",
          arguments: [bucketStart.addingTimeInterval(offset), "SyntheticApp", "SyntheticWindow", text])
      }

      // A sliding per-row cutoff would call the early row ready here and ship it alone.
      let midway = bucketStart.addingTimeInterval(60)
      try ScreenActivitySyncService.compactClosedBuckets(db: db, now: midway, slack: 0)
      XCTAssertTrue(
        try ScreenActivitySyncService.fetchSyncCandidates(
          db: db, limit: 100, now: midway, slack: 0, embeddingGrace: 0
        ).isEmpty,
        "an open bucket must ship nothing")

      // Once the bucket has closed, it is ranked exactly once and the longest row wins.
      let afterClose = bucketStart.addingTimeInterval(301)
      try ScreenActivitySyncService.compactClosedBuckets(db: db, now: afterClose, slack: 0)
      let candidates = try ScreenActivitySyncService.fetchSyncCandidates(
        db: db, limit: 100, now: afterClose, slack: 0, embeddingGrace: 0)
      XCTAssertEqual(candidates.map(\.id), [2], "the longest row wins, and it wins alone")
      try ScreenActivitySyncService.markCandidatesSynced(db: db, candidates: candidates)

      // And the bucket does not produce a second winner on any later sweep.
      let later = bucketStart.addingTimeInterval(3_600)
      try ScreenActivitySyncService.compactClosedBuckets(db: db, now: later, slack: 0)
      XCTAssertTrue(
        try ScreenActivitySyncService.fetchSyncCandidates(
          db: db, limit: 100, now: later, slack: 0, embeddingGrace: 0
        ).isEmpty,
        "a closed bucket must not ship again")
    }
  }

  /// A meeting's own rows must reach the backend before its notes are written, even though their
  /// bucket is still open — one winner per bucket inside the meeting, nothing outside it.
  func testMeetingFlushShipsTheOpenBucketsWinnerInsideTheMeetingOnly() throws {
    let queue = try makeLegacyQueue()
    let bucketStart = Date(timeIntervalSince1970: 1_700_000_100)
    let meeting = DateInterval(start: bucketStart, end: bucketStart.addingTimeInterval(200))
    try queue.write { db in
      try RewindDatabase.installScreenActivitySyncStateSchema(db)
      let rows: [(Double, String, String)] = [
        (-60, "SyntheticApp", "before the meeting"),
        (10, "SyntheticApp", "short"),
        (120, "SyntheticApp", "the longest text in the open bucket"),
        (150, "OtherApp", "other window"),
        (250, "SyntheticApp", "after the meeting ended"),
      ]
      for (offset, app, text) in rows {
        try db.execute(
          sql: "INSERT INTO screenshots (timestamp, appName, windowTitle, ocrText) VALUES (?, ?, ?, ?)",
          arguments: [bucketStart.addingTimeInterval(offset), app, "SyntheticWindow", text])
      }

      // The periodic path ships nothing yet: the bucket is still open.
      let now = bucketStart.addingTimeInterval(210)
      try ScreenActivitySyncService.compactClosedBuckets(db: db, now: now, slack: 300)
      XCTAssertTrue(
        try ScreenActivitySyncService.fetchSyncCandidates(
          db: db, limit: 100, now: now, slack: 300, embeddingGrace: 900
        ).isEmpty)

      try ScreenActivitySyncService.compactMeetingWindow(db: db, interval: meeting)
      let candidates = try ScreenActivitySyncService.fetchMeetingWindowCandidates(
        db: db, interval: meeting, limit: 100)
      XCTAssertEqual(candidates.map(\.id), [3, 4], "one winner per (app, window, bucket) inside the meeting")
      try ScreenActivitySyncService.markCandidatesSynced(db: db, candidates: candidates)

      let states = try Row.fetchAll(db, sql: "SELECT id, screenActivitySyncState FROM screenshots ORDER BY id")
        .map { ($0["id"] as Int64, $0["screenActivitySyncState"] as Int) }
      XCTAssertEqual(
        states.map(\.1),
        [
          ScreenActivitySyncState.pending.rawValue,
          ScreenActivitySyncState.compacted.rawValue,
          ScreenActivitySyncState.textSynced.rawValue,
          ScreenActivitySyncState.textSynced.rawValue,
          ScreenActivitySyncState.pending.rawValue,
        ])
    }
  }

  /// A failed meeting flush is a fail-open path: notes go ahead without the end of the call's
  /// screen text, so it must record degraded telemetry and leave the rows for the periodic path.
  func testMeetingFlushFailuresRecordDegradedFallbackAndLeaveRowsPending() async throws {
    let queue = try makeLegacyQueue()
    let start = Date(timeIntervalSince1970: 1_700_000_100)
    let meeting = DateInterval(start: start, duration: 200)
    try await queue.write { db in
      try RewindDatabase.installScreenActivitySyncStateSchema(db)
      try db.execute(
        sql: "INSERT INTO screenshots (timestamp, appName, windowTitle, ocrText) VALUES (?, ?, ?, ?)",
        arguments: [start.addingTimeInterval(30), "SyntheticApp", "SyntheticWindow", "decision slide"])
    }
    var reasons: [String] = []

    let captureOff = await ScreenActivitySyncService.flushMeetingWindow(
      meeting, database: queue,
      push: { _ in
        XCTFail("sent while screen capture is off")
        return true
      },
      uploadAllowed: { false }, shouldContinue: { true }, recordFallback: { reasons.append($0) })
    XCTAssertEqual(captureOff, .nothingPending)

    let pushFailed = await ScreenActivitySyncService.flushMeetingWindow(
      meeting, database: queue, push: { _ in false }, shouldContinue: { true },
      recordFallback: { reasons.append($0) })
    XCTAssertEqual(pushFailed, .pushFailed(synced: 0))
    let state = try await queue.read { db in
      try Int.fetchOne(db, sql: "SELECT screenActivitySyncState FROM screenshots WHERE id = 1")
    }
    XCTAssertEqual(state, ScreenActivitySyncState.pending.rawValue)

    let brokenDatabase = try DatabaseQueue()  // no screenshots table
    let databaseFailed = await ScreenActivitySyncService.flushMeetingWindow(
      meeting, database: brokenDatabase, push: { _ in true }, shouldContinue: { true },
      recordFallback: { reasons.append($0) })
    XCTAssertEqual(databaseFailed, .databaseFailed(synced: 0))

    let synced = await ScreenActivitySyncService.flushMeetingWindow(
      meeting, database: queue, push: { _ in true }, shouldContinue: { true },
      recordFallback: { reasons.append($0) })
    XCTAssertEqual(synced, .synced(1))
    XCTAssertEqual(reasons, ["upload_failed", "other"], "a successful flush records nothing")
  }

  /// The sync route rejects more than 100 rows with a 400, so a long meeting ships in batches, and
  /// the pass deadline stops the drain with degraded telemetry rather than holding the notes.
  func testMeetingFlushShipsBatchesTheSyncRouteAcceptsAndStopsAtTheDeadline() async throws {
    let queue = try makeLegacyQueue()
    let start = Date(timeIntervalSince1970: 1_700_000_100)
    let meeting = DateInterval(start: start, duration: 3_600)
    try await queue.write { db in
      try RewindDatabase.installScreenActivitySyncStateSchema(db)
      // 250 distinct windows, so compaction keeps every row.
      for index in 0..<250 {
        try db.execute(
          sql: "INSERT INTO screenshots (timestamp, appName, windowTitle, ocrText) VALUES (?, ?, ?, ?)",
          arguments: [start.addingTimeInterval(Double(index)), "SyntheticApp", "Window \(index)", "text \(index)"])
      }
    }
    var batches: [Int] = []
    var reasons: [String] = []

    let drained = await ScreenActivitySyncService.flushMeetingWindow(
      meeting, database: queue,
      push: { rows in
        batches.append(rows.count)
        return true
      },
      shouldContinue: { true }, recordFallback: { reasons.append($0) })
    XCTAssertEqual(drained, .synced(250))
    XCTAssertEqual(batches, [100, 100, 50])

    try await queue.write { db in
      try db.execute(sql: "UPDATE screenshots SET screenActivitySyncState = 0")
    }
    batches = []
    var allowed = 1
    let stopped = await ScreenActivitySyncService.flushMeetingWindow(
      meeting, database: queue,
      push: { rows in
        batches.append(rows.count)
        return true
      },
      shouldContinue: {
        allowed -= 1
        return allowed >= 0
      },
      recordFallback: { reasons.append($0) })
    XCTAssertEqual(stopped, .deadlineReached(synced: 100))
    XCTAssertEqual(batches, [100])
    XCTAssertEqual(reasons, ["timeout"])
  }

  /// Owner-bound background sync: a batch read for owner A is never sent, nor marked, once the
  /// signed-in account has changed.
  func testMeetingFlushStopsWhenTheSignedInAccountChanges() async throws {
    let queue = try makeLegacyQueue()
    let start = Date(timeIntervalSince1970: 1_700_000_100)
    let meeting = DateInterval(start: start, duration: 3_600)
    try await queue.write { db in
      try RewindDatabase.installScreenActivitySyncStateSchema(db)
      for index in 0..<150 {
        try db.execute(
          sql: "INSERT INTO screenshots (timestamp, appName, windowTitle, ocrText) VALUES (?, ?, ?, ?)",
          arguments: [start.addingTimeInterval(Double(index)), "SyntheticApp", "Window \(index)", "text \(index)"])
      }
    }
    var batches: [Int] = []
    var reasons: [String] = []
    var ownerIsCurrent = true

    let result = await ScreenActivitySyncService.flushMeetingWindow(
      meeting, database: queue,
      push: { rows in
        batches.append(rows.count)
        ownerIsCurrent = false  // the account switches while the first batch is in flight
        return true
      },
      authorizationIsCurrent: { ownerIsCurrent },
      shouldContinue: { true },
      recordFallback: { reasons.append($0) })

    XCTAssertEqual(result, .ownerChanged(synced: 0))
    XCTAssertEqual(batches, [100], "no further batch goes out under the new session")
    XCTAssertEqual(reasons, ["auth"])
    let pending = try await queue.read { db in
      try Int.fetchOne(db, sql: "SELECT COUNT(*) FROM screenshots WHERE screenActivitySyncState = 0")
    }
    XCTAssertEqual(pending, 150, "nothing is marked synced for a replaced owner")

    batches = []
    reasons = []
    let refused = await ScreenActivitySyncService.flushMeetingWindow(
      meeting, database: queue,
      push: { rows in
        batches.append(rows.count)
        return true
      },
      authorizationIsCurrent: { false }, shouldContinue: { true }, recordFallback: { reasons.append($0) })
    XCTAssertEqual(refused, .ownerChanged(synced: 0))
    XCTAssertEqual(batches, [], "a batch read for a replaced owner is never pushed")
  }

  /// INV-AUTH-1: the flush's sync-state writes are commit-bound to the owner it captured, so a
  /// replacement owner's rows are never compacted or marked, even by a pool opened before the switch.
  func testMeetingFlushNeverMutatesRowsOnceTheOwnerLeaseIsRevoked() async throws {
    let queue = try makeLegacyQueue()
    let start = Date(timeIntervalSince1970: 1_700_000_100)
    let meeting = DateInterval(start: start, duration: 200)
    try await queue.write { db in
      try RewindDatabase.installScreenActivitySyncStateSchema(db)
      // Two rows in one bucket and window: compaction would mark the shorter one `compacted`.
      for (offset, text) in [(10.0, "short"), (20.0, "the longer row")] {
        try db.execute(
          sql: "INSERT INTO screenshots (timestamp, appName, windowTitle, ocrText) VALUES (?, ?, ?, ?)",
          arguments: [start.addingTimeInterval(offset), "SyntheticApp", "SyntheticWindow", text])
      }
    }
    var reasons: [String] = []
    var pushes = 0

    let result = await ScreenActivitySyncService.flushMeetingWindow(
      meeting, database: queue,
      push: { _ in
        pushes += 1
        return true
      },
      mutation: LocalMutationAuthorization { false },
      shouldContinue: { true },
      recordFallback: { reasons.append($0) })

    XCTAssertEqual(result, .ownerChanged(synced: 0))
    XCTAssertEqual(reasons, ["auth"])
    XCTAssertEqual(pushes, 0)
    let states = try await queue.read { db in
      try Int.fetchAll(db, sql: "SELECT screenActivitySyncState FROM screenshots ORDER BY id")
    }
    XCTAssertEqual(states, [ScreenActivitySyncState.pending.rawValue, ScreenActivitySyncState.pending.rawValue])
  }

  /// An account switch during frame-request delivery could read the replacement owner's pixels
  /// under the previous owner's headers, so the owner-bound meeting flush never delivers them.
  func testOnlyThePeriodicSyncDeliversFrameRequests() {
    XCTAssertFalse(ScreenActivitySyncService.deliversFrameRequests(ownerBoundPush: true))
    XCTAssertTrue(ScreenActivitySyncService.deliversFrameRequests(ownerBoundPush: false))
  }

  /// A row whose vector is still pending must not ship text-only and then ship again unchanged:
  /// the second push is a byte-identical Firestore document write plus a full index rewrite.
  func testARowWaitsForItsEmbeddingRatherThanShippingTwice() throws {
    let queue = try makeLegacyQueue()
    let bucketStart = Date(timeIntervalSince1970: 1_700_000_000)
    try queue.write { db in
      try RewindDatabase.installScreenActivitySyncStateSchema(db)
      try db.execute(
        sql: "INSERT INTO screenshots (timestamp, appName, windowTitle, ocrText) VALUES (?, ?, ?, ?)",
        arguments: [bucketStart, "SyntheticApp", "SyntheticWindow", "awaiting its vector"])

      // Bucket closed, but the grace period for the embedding has not expired.
      let justClosed = bucketStart.addingTimeInterval(301)
      XCTAssertTrue(
        try ScreenActivitySyncService.fetchSyncCandidates(
          db: db, limit: 100, now: justClosed, slack: 0, embeddingGrace: 900
        ).isEmpty,
        "must wait for the vector rather than shipping text-only")

      // The vector lands: one push, straight to fullySynced.
      let embedding = [Float(0.25), Float(-0.5)].withUnsafeBytes { Data($0) }
      try db.execute(sql: "UPDATE screenshots SET embedding = ? WHERE id = 1", arguments: [embedding])
      let candidates = try ScreenActivitySyncService.fetchSyncCandidates(
        db: db, limit: 100, now: justClosed, slack: 0, embeddingGrace: 900)
      XCTAssertEqual(candidates.map(\.id), [1])
      XCTAssertTrue(candidates[0].hasEmbedding)
      try ScreenActivitySyncService.markCandidatesSynced(db: db, candidates: candidates)
      XCTAssertEqual(
        try Int.fetchOne(db, sql: "SELECT screenActivitySyncState FROM screenshots WHERE id = 1"),
        ScreenActivitySyncState.fullySynced.rawValue,
        "one push, not two")
    }
  }

  /// Losslessness still wins if the vector never arrives: the grace period is a delay, not a gate.
  func testARowWithoutAnEmbeddingStillShipsOnceTheGraceExpires() throws {
    let queue = try makeLegacyQueue()
    let bucketStart = Date(timeIntervalSince1970: 1_700_000_000)
    try queue.write { db in
      try RewindDatabase.installScreenActivitySyncStateSchema(db)
      try db.execute(
        sql: "INSERT INTO screenshots (timestamp, appName, windowTitle, ocrText) VALUES (?, ?, ?, ?)",
        arguments: [bucketStart, "SyntheticApp", "SyntheticWindow", "never embedded"])

      let afterGrace = bucketStart.addingTimeInterval(1_500)
      let candidates = try ScreenActivitySyncService.fetchSyncCandidates(
        db: db, limit: 100, now: afterGrace, slack: 0, embeddingGrace: 900)
      XCTAssertEqual(candidates.map(\.id), [1])
      XCTAssertFalse(candidates[0].hasEmbedding)
    }
  }

  func testCompactionKeepsLongestOCRTextPerAppWindowAndFiveMinuteBucket() throws {
    let queue = try makeLegacyQueue()
    let base = Date(timeIntervalSince1970: 1_700_000_000)
    let cutoff = base.addingTimeInterval(1_000)
    try queue.write { db in
      try RewindDatabase.installScreenActivitySyncStateSchema(db)
      for (offset, text) in [(0.0, "short"), (30.0, "the longest synthetic OCR text"), (60.0, "medium text")] {
        try db.execute(
          sql: "INSERT INTO screenshots (timestamp, appName, windowTitle, ocrText) VALUES (?, ?, ?, ?)",
          arguments: [base.addingTimeInterval(offset), "SyntheticApp", "SyntheticWindow", text])
      }
      try db.execute(
        sql: "INSERT INTO screenshots (timestamp, appName, windowTitle, ocrText) VALUES (?, ?, ?, ?)",
        arguments: [base.addingTimeInterval(330), "SyntheticApp", "SyntheticWindow", "next bucket"])

      try ScreenActivitySyncService.compactClosedBuckets(db: db, now: cutoff, slack: 0)
      let candidates = try ScreenActivitySyncService.fetchSyncCandidates(
        db: db, limit: 100, now: cutoff, slack: 0, embeddingGrace: 0)

      XCTAssertEqual(candidates.map(\.id), [2, 4])
      XCTAssertEqual(
        try Int.fetchAll(
          db,
          sql: "SELECT id FROM screenshots WHERE screenActivitySyncState = ? ORDER BY id",
          arguments: [ScreenActivitySyncState.compacted.rawValue]),
        [1, 3])
    }
  }

  func testPayloadCanonicalizesISOFallbackTimestamp() throws {
    let queue = try makeLegacyQueue()
    try queue.write { db in
      try db.execute(
        sql: """
          INSERT INTO screenshots (timestamp, appName, windowTitle, ocrText)
          VALUES (?, ?, ?, ?)
          """,
        arguments: ["2026-08-18T19:00:00.123Z", "SyntheticApp", "SyntheticWindow", "synthetic OCR"])
      let row = try XCTUnwrap(Row.fetchOne(db, sql: "SELECT * FROM screenshots"))
      let payload = try XCTUnwrap(ScreenActivitySyncService.payloadRow(from: row))
      XCTAssertEqual(payload["timestamp"] as? String, "2026-08-18 19:00:00.123")
    }
  }

  private func makeLegacyQueue() throws -> DatabaseQueue {
    let queue = try DatabaseQueue()
    try queue.write { db in
      try db.create(table: "screenshots") { table in
        table.autoIncrementedPrimaryKey("id")
        table.column("timestamp", .datetime).notNull()
        table.column("appName", .text).notNull()
        table.column("windowTitle", .text)
        table.column("ocrText", .text)
        table.column("embedding", .blob)
        table.column("deviceName", .text)
        table.column("clientDeviceId", .text)
      }
    }
    return queue
  }
}

final class ScreenshotEmbeddingBackfillRecoveryTests: XCTestCase {
  private var testUserID = ""
  private var userDirectory: URL?

  override func setUp() async throws {
    try await super.setUp()
    testUserID = "screen-backfill-recovery-\(UUID().uuidString)"
    await RewindDatabase.shared.close()
    await RewindDatabase.shared.configure(userId: testUserID)
    try await RewindDatabase.shared.initialize()

    let appSupport = try XCTUnwrap(
      FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first)
    userDirectory =
      appSupport.appendingPathComponent("Omi", isDirectory: true)
      .appendingPathComponent("users", isDirectory: true)
      .appendingPathComponent(testUserID, isDirectory: true)
  }

  override func tearDown() async throws {
    await RewindDatabase.shared.close()
    RewindDatabase.currentUserId = nil
    if let userDirectory { try? FileManager.default.removeItem(at: userDirectory) }
    try await super.tearDown()
  }

  func testCompletedZeroProgressBackfillRearmsWhenCompactedWinnerIsMissing() async throws {
    _ = try await RewindDatabase.shared.insertScreenshot(
      Screenshot(
        timestamp: Date(timeIntervalSince1970: 1_700_000_000),
        appName: "SyntheticApp",
        windowTitle: "SyntheticWindow",
        ocrText: "synthetic OCR text long enough to require an embedding",
        isIndexed: true))
    let databasePool = await RewindDatabase.shared.getDatabaseQueue()
    let pool = try XCTUnwrap(databasePool)
    try await pool.write { db in
      try db.execute(
        sql: """
          UPDATE migration_status
          SET completed = 1, processedCount = 0, completedAt = datetime('now')
          WHERE name = 'screenshot_embedding_backfill'
          """)
    }

    let rearmed = try await RewindDatabase.shared.rearmScreenshotEmbeddingBackfillIfNeeded(
      olderThan: Date(timeIntervalSince1970: 1_700_001_000))
    let status = try await RewindDatabase.shared.getScreenshotEmbeddingBackfillStatus()
    let winners = try await RewindDatabase.shared.getCompactedScreenshotsMissingEmbeddings(
      limit: 100, olderThan: Date(timeIntervalSince1970: 1_700_001_000))

    XCTAssertTrue(rearmed)
    XCTAssertFalse(status.completed)
    XCTAssertEqual(status.processedCount, 0)
    XCTAssertEqual(winners.count, 1)
  }
}
