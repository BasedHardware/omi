import Foundation
import GRDB
import XCTest

@testable import Omi_Computer

private final class ProjectionDeliveryState: @unchecked Sendable {
  private let lock = NSLock()
  private var current = true
  var owner: Bool { lock.withLock { current } }
  func revoke() { lock.withLock { current = false } }
}

final class ScreenActivityProjectionDeliveryTests: XCTestCase {
  private func fixture() throws -> DatabaseQueue {
    let queue = try DatabaseQueue()
    try queue.write { db in
      try db.execute(
        sql: """
          CREATE TABLE screenshots (id INTEGER PRIMARY KEY, timestamp DATETIME, appName TEXT, windowTitle TEXT,
            ocrText TEXT, embedding BLOB, deviceName TEXT, clientDeviceId TEXT, screenActivitySyncState INTEGER DEFAULT 0);
          INSERT INTO screenshots (id, timestamp, appName, ocrText) VALUES (1, '1970-01-01 00:20:00.000', 'Fixture', 'synthetic OCR');
          """)
    }
    return queue
  }

  private func deliver(
    _ db: DatabaseQueue, cursor: Int64?, state: ProjectionDeliveryState,
    push: ([[String: Any]]) async -> Bool
  ) async throws -> Int64? {
    try await ScreenActivitySyncService.deliverPeriodicBatch(
      database: db, afterId: cursor, limit: 100,
      now: Date(timeIntervalSince1970: 4000), authorizationIsCurrent: { state.owner },
      mutation: LocalMutationAuthorization { state.owner }, push: push)
  }

  private func writeVector(_ db: DatabaseQueue) throws {
    let vector = [Float(0.5), Float(-0.25)].withUnsafeBytes { Data($0) }
    try db.write { try $0.execute(sql: "UPDATE screenshots SET embedding = ? WHERE id = 1", arguments: [vector]) }
  }

  /// Vectors of screen text stay on this Mac: a row that has one, or gets one later, ships its
  /// text once and is never sent again for the vector.
  func testStoredVectorsAreNeverUploadedAndTextShipsOnceOnBothPaths() async throws {
    for lossless in [false, true] {
      for vectorBeforeDelivery in [false, true] {
        let db = try fixture()
        if vectorBeforeDelivery { try writeVector(db) }
        let state = ProjectionDeliveryState()
        let cursor = try await deliver(db, cursor: lossless ? nil : 0, state: state) { rows in
          XCTAssertEqual(rows.count, 1)
          XCTAssertEqual(rows[0]["ocrText"] as? String, "synthetic OCR")
          XCTAssertNil(rows[0]["embedding"])
          return true
        }
        XCTAssertEqual(cursor, 1)
        if !vectorBeforeDelivery { try writeVector(db) }
        let again = try await deliver(db, cursor: lossless ? nil : cursor, state: state) { _ in
          XCTFail("a stored vector sent the row again")
          return false
        }
        XCTAssertNil(again)
        let receipt = try await syncState(db)
        XCTAssertEqual(receipt, ScreenActivitySyncState.textSynced.rawValue)
      }
    }
  }

  func testFailedOrOwnerRevokedPushNeverAcknowledges() async throws {
    for revoke in [false, true] {
      let db = try fixture()
      let state = ProjectionDeliveryState()
      do {
        _ = try await deliver(db, cursor: 0, state: state) { _ in
          if revoke {
            state.revoke()
            return true
          }
          return false
        }
        XCTFail("failed/revoked push acknowledged")
      } catch {}
      let pending = try await syncState(db)
      XCTAssertEqual(pending, ScreenActivitySyncState.pending.rawValue)
      _ = try await deliver(db, cursor: 0, state: ProjectionDeliveryState()) { _ in true }
      let delivered = try await syncState(db)
      XCTAssertEqual(delivered, ScreenActivitySyncState.textSynced.rawValue)
    }
  }

  private func syncState(_ db: DatabaseQueue) async throws -> Int? {
    try await db.read { try Int.fetchOne($0, sql: "SELECT screenActivitySyncState FROM screenshots") }
  }
}
