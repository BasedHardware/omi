import Foundation
@preconcurrency import GRDB
import XCTest

@testable import Omi_Computer

/// Opens the database that Omi 0.12.598 leaves on a Mac, the way the app opens it.
///
/// `fixtures/released-database-0.12.598.sql` is that version's own schema and list of migrations.
final class ReleasedDatabaseUpgradeTests: XCTestCase {
  private let userID = "released-database-\(UUID().uuidString)"

  override func tearDown() async throws {
    await ActionItemStorage.shared.invalidateCache()
    await RewindDatabase.shared.close()
    RewindDatabase.currentUserId = nil
    try? FileManager.default.removeItem(at: try userDirectory())
  }

  func testTasksFromTheReleasedVersionOpenAndTakeNewChanges() async throws {
    let path = try userDirectory().appendingPathComponent("omi.db").path
    try FileManager.default.createDirectory(at: try userDirectory(), withIntermediateDirectories: true)
    let schema = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
      .appendingPathComponent("fixtures/released-database-0.12.598.sql")
    let released = try DatabaseQueue(path: path)
    let sql = String(decoding: try Data(contentsOf: schema), as: UTF8.self)
    let due = Date(timeIntervalSince1970: 1_700_000_000)
    try await released.write { database in
      try database.execute(sql: sql)
      try database.execute(
        sql: """
          INSERT INTO action_items
            (backendId, backendSynced, description, completed, dueAt, recurrenceRule, createdAt, updatedAt)
          VALUES ('plants', 1, 'Water the plants', 0, ?, 'weekly', ?, ?),
                 (NULL, 0, 'Made offline', 1, NULL, NULL, ?, ?)
          """,
        arguments: [due, due, due, due, due])
      try database.execute(
        sql:
          "INSERT INTO memories (backendId, content, category, createdAt, updatedAt) VALUES ('m1', 'Likes tea', 'manual', ?, ?)",
        arguments: [due, due])
    }
    try released.close()

    try await RewindDatabase.shared.switchUser(to: userID)
    let storage = ActionItemStorage.shared
    await storage.invalidateCache()

    let unsent = try await storage.getUnsyncedActionItems()
    XCTAssertEqual(unsent.map(\.description), ["Made offline"])
    XCTAssertEqual(unsent.first?.completed, true)
    let pool = await RewindDatabase.shared.getDatabaseQueue()
    let memories = try await XCTUnwrap(pool).read { try String.fetchAll($0, sql: "SELECT content FROM memories") }
    XCTAssertEqual(memories, ["Likes tea"])

    try await storage.updateCompletionStatus(
      backendId: "plants", completed: true, keepsPendingUntilSent: true, authorization: .unrestricted)
    let waiting = try await storage.getPendingEdits()
    let finished = try XCTUnwrap(waiting.first)
    try await storage.settle(
      finished, fields: [.completed],
      answer: TaskActionItem(
        id: "plants", description: "Water the plants", completed: true, createdAt: due, updatedAt: due, dueAt: due,
        recurrenceRule: "weekly"),
      authorization: .unrestricted)
    let open = try await storage.getLocalActionItems(limit: 10, offset: 0, completed: false)
    XCTAssertEqual(open.map(\.recurrenceParentId), ["plants"])
  }

  private func userDirectory() throws -> URL {
    let support = try XCTUnwrap(
      FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first)
    return support.appendingPathComponent("Omi/users/\(userID)", isDirectory: true)
  }
}
