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
  }

  @discardableResult
  private func insertFrame(
    _ db: Database, secondsAgo: Double, title: String = "Window", ocr: String?, embedded: Bool = false, state: Int = 0
  ) throws -> Int64 {
    try db.execute(
      sql: """
        INSERT INTO screenshots (timestamp, appName, windowTitle, ocrText, embedding, screenActivitySyncState)
        VALUES (?, 'SyntheticApp', ?, ?, ?, ?)
        """,
      arguments: [
        Self.now.addingTimeInterval(-secondsAgo), title, ocr, embedded ? Data(repeating: 1, count: 8) : nil, state,
      ])
    return db.lastInsertedRowID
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
}
