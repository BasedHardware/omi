import Foundation
@preconcurrency import GRDB
import XCTest

@testable import Omi_Computer

/// Queries that run on a timer or per frame must not walk the retained history. Each test runs the
/// product query on the fully migrated schema and reads back how SQLite executed it.
final class RewindHotPathSchemaTests: XCTestCase {
  private static let now = Date(timeIntervalSince1970: 1_700_010_000)

  private func makeMigratedQueue() throws -> DatabaseQueue {
    let queue = try DatabaseQueue()
    try RewindDatabase.makeMigrator(contextBucketOwnerID: "test-owner", legacyOwnerFallback: nil).migrate(queue)
    try queue.write { db in
      for index in RewindHotPathSchema.frameIndexes { try RewindHotPathSchema.createFrameIndex(index, in: db) }
    }
    return queue
  }

  /// The plan lines for every statement `body` runs.
  private func queryPlans(_ db: Database, _ body: () throws -> Void) throws -> [String] {
    var statements: [String] = []
    db.trace { event in
      if case .statement(let statement) = event { statements.append(statement.expandedSQL) }
    }
    try body()
    db.trace(nil)
    XCTAssertFalse(statements.isEmpty, "the query under test must run")
    return try statements.flatMap { sql in
      try Row.fetchAll(db, sql: "EXPLAIN QUERY PLAN \(sql)").compactMap { $0["detail"] as String? }
    }
    // GRDB reads the schema the first time it meets a table.
    .filter { !$0.contains("sqlite_") }
  }

  @discardableResult
  private func insertFrame(
    _ db: Database, secondsAgo: Double, title: String = "Window", ocr: String?, embedded: Bool = false, state: Int = 0
  ) throws -> Int64 {
    try db.execute(
      sql: """
        INSERT INTO screenshots
          (timestamp, appName, windowTitle, imagePath, ocrText, embedding, screenActivitySyncState)
        VALUES (?, 'SyntheticApp', ?, '', ?, ?, ?)
        """,
      arguments: [
        Self.now.addingTimeInterval(-secondsAgo), title, ocr, embedded ? Data(repeating: 1, count: 8) : nil, state,
      ])
    return db.lastInsertedRowID
  }

  // MARK: - Background build

  func testFrameIndexesAreBuiltAfterMigrationAndOnlyOnce() async throws {
    let queue = try DatabaseQueue()
    try RewindDatabase.makeMigrator(contextBucketOwnerID: "test-owner", legacyOwnerFallback: nil).migrate(queue)
    let names = RewindHotPathSchema.frameIndexes.map(\.name)
    func indexes() async throws -> Set<String> {
      try await queue.read { db in
        Set(try String.fetchAll(db, sql: "SELECT name FROM sqlite_master WHERE type = 'index'"))
      }
    }
    let migrated = try await indexes()
    XCTAssertTrue(migrated.isDisjoint(with: names), "launch must not wait for a read of the whole frame table")

    try await RewindHotPathSchema.buildFrameIndexes(in: queue)
    let built = try await indexes()
    XCTAssertTrue(built.isSuperset(of: names))
    XCTAssertFalse(built.contains("idx_screenshots_screen_activity_sync"), "replaced by the delivery indexes")

    let before = try await queue.read { try Int.fetchOne($0, sql: "PRAGMA schema_version") }
    try await RewindHotPathSchema.buildFrameIndexes(in: queue)
    let after = try await queue.read { try Int.fetchOne($0, sql: "PRAGMA schema_version") }
    XCTAssertEqual(after, before, "later launches must not touch the schema")
  }

  // MARK: - Screen activity delivery sweep

  func testMinuteSweepReadsOnlyDeliverableRows() throws {
    try makeMigratedQueue().write { db in
      let plans = try queryPlans(db) {
        try ScreenActivitySyncService.compactClosedBuckets(db: db, now: Self.now, slack: 300)
        _ = try ScreenActivitySyncService.fetchSyncCandidates(
          db: db, limit: 100, now: Self.now, slack: 300, embeddingGrace: 900)
      }
      let scans = plans.filter { $0.hasPrefix("SCAN screenshots") }
      XCTAssertEqual(
        Set(scans),
        [
          "SCAN screenshots USING INDEX idx_screenshots_text_delivery",
          "SCAN screenshots USING INDEX idx_screenshots_vector_delivery",
        ])
    }
  }

  func testSweepDeliversPendingTextBeforeLateVectorsWithinOneLimit() throws {
    try makeMigratedQueue().write { db in
      let lateVector = try insertFrame(
        db, secondsAgo: 9_000, title: "A", ocr: "shipped text", embedded: true, state: 1)
      try insertFrame(db, secondsAgo: 8_900, title: "B", ocr: nil)
      try insertFrame(db, secondsAgo: 8_800, title: "C", ocr: "shipped, no vector yet", state: 1)
      let first = try insertFrame(db, secondsAgo: 8_000, title: "D", ocr: "pending text")
      let second = try insertFrame(db, secondsAgo: 7_000, title: "E", ocr: "pending text", embedded: true)

      func ids(limit: Int, cloudAllowed: Bool = true) throws -> [Int64] {
        try ScreenActivitySyncService.fetchSyncCandidates(
          db: db, limit: limit, now: Self.now, slack: 300, embeddingGrace: 900, cloudAllowed: cloudAllowed
        ).map(\.id)
      }
      XCTAssertEqual(try ids(limit: 100), [first, second, lateVector])
      XCTAssertEqual(try ids(limit: 2), [first, second])
      XCTAssertEqual(try ids(limit: 100, cloudAllowed: false), [first, second])
    }
  }

  // MARK: - Full-text index writes

  /// Rows written by `sql`, counting the text index. Each write commits first, because FTS5 holds an
  /// index write back until the next statement of the same transaction.
  private func rowsWritten(_ queue: DatabaseQueue, _ sql: String) throws -> Int {
    let before = try queue.write { $0.totalChangesCount }
    try queue.write { try $0.execute(sql: sql) }
    return try queue.write { $0.totalChangesCount } - before
  }

  private func hits(_ queue: DatabaseQueue, _ index: String, _ word: String) throws -> Int {
    try queue.read { db in
      try Int.fetchOne(db, sql: "SELECT COUNT(*) FROM \(index) WHERE \(index) MATCH ?", arguments: [word]) ?? 0
    }
  }

  func testFrameTextIndexIsRewrittenOnlyWhenIndexedTextChanges() throws {
    let queue = try makeMigratedQueue()
    try queue.write { _ = try insertFrame($0, secondsAgo: 60, ocr: "alpha words") }

    XCTAssertEqual(try rowsWritten(queue, "UPDATE screenshots SET screenActivitySyncState = 2"), 1)
    XCTAssertEqual(try rowsWritten(queue, "UPDATE screenshots SET embedding = x'00', isIndexed = 1"), 1)
    XCTAssertEqual(try hits(queue, "screenshots_fts", "alpha"), 1)

    XCTAssertGreaterThan(try rowsWritten(queue, "UPDATE screenshots SET ocrText = 'beta words'"), 1)
    XCTAssertEqual(try hits(queue, "screenshots_fts", "alpha"), 0)
    XCTAssertEqual(try hits(queue, "screenshots_fts", "beta"), 1)
    XCTAssertGreaterThan(try rowsWritten(queue, "UPDATE screenshots SET windowTitle = 'gamma'"), 1)
    XCTAssertEqual(try hits(queue, "screenshots_fts", "gamma"), 1)
    try queue.write {
      try $0.execute(sql: "INSERT INTO screenshots_fts(screenshots_fts, rank) VALUES ('integrity-check', 1)")
    }
  }

  func testTaskTextIndexIsRewrittenOnlyWhenTheDescriptionChanges() throws {
    let queue = try makeMigratedQueue()
    try queue.write { db in
      try db.execute(
        sql: "INSERT INTO action_items (description, createdAt, updatedAt) VALUES ('alpha task', ?, ?)",
        arguments: [Self.now, Self.now])
    }
    XCTAssertEqual(try rowsWritten(queue, "UPDATE action_items SET completed = 1, relevanceScore = 4"), 1)

    XCTAssertGreaterThan(try rowsWritten(queue, "UPDATE action_items SET description = 'beta task'"), 1)
    XCTAssertEqual(try hits(queue, "action_items_fts", "alpha"), 0)
    XCTAssertEqual(try hits(queue, "action_items_fts", "beta"), 1)
    try queue.write {
      try $0.execute(sql: "INSERT INTO action_items_fts(action_items_fts, rank) VALUES ('integrity-check', 1)")
    }
  }

  // MARK: - History reads

  func testBatteryAndConversationPagesReadTheirIndexInOrder() throws {
    try makeMigratedQueue().write { db in
      let battery = try queryPlans(db) { _ = try RewindDatabase.batterySkippedRequest(limit: 10).fetchAll(db) }
      XCTAssertEqual(battery, ["SCAN screenshots USING INDEX idx_screenshots_battery_skipped"])
      let page = try queryPlans(db) {
        _ =
          try TranscriptionSessionRecord
          .filter(Column("backendSynced") == true)
          .filter(Column("deleted") == false)
          .filter(Column("discarded") == false)
          .order(Column("startedAt").desc)
          .limit(50)
          .fetchAll(db)
      }
      XCTAssertEqual(
        page, ["SEARCH transcription_sessions USING INDEX idx_sessions_newest (backendSynced=? AND deleted=?)"])
    }
  }

  func testEveryTableThatReferencesAFrameHasAnIndexForItsDeletion() throws {
    try makeMigratedQueue().write { db in
      let unindexed = try String.fetchAll(
        db,
        sql: """
          SELECT child.name || '.' || reference."from"
          FROM sqlite_master child, pragma_foreign_key_list(child.name) reference
          WHERE child.type = 'table' AND reference."table" = 'screenshots'
            AND NOT EXISTS (
              SELECT 1 FROM pragma_index_list(child.name) candidate
              WHERE (SELECT name FROM pragma_index_info(candidate.name) WHERE seqno = 0) = reference."from")
          """)
      XCTAssertEqual(unindexed, [], "each deleted frame would scan these tables")

      let frame = try insertFrame(db, secondsAgo: 60, ocr: "text")
      try db.execute(
        sql: "INSERT INTO action_items (description, screenshotId, createdAt, updatedAt) VALUES ('task', ?, ?, ?)",
        arguments: [frame, Self.now, Self.now])
      try db.execute(sql: "DELETE FROM screenshots WHERE id = ?", arguments: [frame])
      XCTAssertEqual(try Int.fetchOne(db, sql: "SELECT COUNT(*) FROM action_items WHERE screenshotId IS NULL"), 1)
    }
  }

  // MARK: - Vector gaps

  /// The gap query looks only at rows the sweep kept, so it must agree with ranking every row.
  func testVectorGapQueryAgreesWithRankingTheWholeHistory() throws {
    try makeMigratedQueue().write { db in
      let texts = [
        "short", "exactly twenty chars", "a longer piece of made-up screen text", String(repeating: "word ", count: 20),
      ]
      for index in 0..<600 {
        try insertFrame(
          db, secondsAgo: Double(1_000 + index * 17), title: "Window \(index % 3)",
          ocr: index % 4 == 0 ? nil : texts[index * 7 % texts.count], embedded: index % 5 == 0)
      }
      let cutoff = Int64(Self.now.timeIntervalSince1970) - 300
      let ranked = """
        WITH ranked AS (\(RewindDatabase.compactedScreenshotRankingSQL))
        SELECT id FROM ranked WHERE bucketRank = 1 AND embedding IS NULL ORDER BY id
        """
      let gap = "SELECT c.id \(RewindDatabase.compactedScreenshotVectorGapSQL) ORDER BY c.id"

      let expected = try Int64.fetchAll(db, sql: ranked, arguments: [cutoff])
      XCTAssertGreaterThan(expected.count, 10)
      XCTAssertEqual(try Int64.fetchAll(db, sql: gap, arguments: [cutoff]), expected, "before the sweep")
      try ScreenActivitySyncService.compactClosedBuckets(db: db, now: Self.now, slack: 300)
      XCTAssertEqual(try Int64.fetchAll(db, sql: gap, arguments: [cutoff]), expected, "after the sweep")

      let plans = try queryPlans(db) { _ = try Int64.fetchAll(db, sql: gap, arguments: [cutoff]) }
      XCTAssertEqual(
        plans.filter { $0.contains("screenshots") || $0.hasPrefix("SCAN c") || $0.hasPrefix("SEARCH b") },
        [
          "SCAN c USING INDEX idx_screenshots_missing_winner_vector",
          "SEARCH b USING INDEX idx_screenshots_timestamp (timestamp>? AND timestamp<?)",
        ])
    }
  }
}
