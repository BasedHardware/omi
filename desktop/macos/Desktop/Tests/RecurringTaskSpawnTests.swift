import XCTest

@testable import Omi_Computer

/// A finished repeating task must always leave its next occurrence behind, exactly once.
final class RecurringTaskSpawnTests: XCTestCase {
  private struct Offline: Error {}
  private let ownerID = "recurring-spawn-\(UUID().uuidString)"
  private let due = Date(timeIntervalSince1970: 1_800_000_000)

  private var next: ActionItemRecord {
    ActionItemRecord(
      description: "Water the plants", source: "recurring", dueAt: due, recurrenceRule: "weekly",
      recurrenceParentId: "series-1")
  }

  @MainActor
  private func prepare() async throws -> RuntimeOwnerAuthorizationSnapshot {
    let owner = TaskSyncOwnerTestFixture()
    try await owner.establish(ownerID: ownerID)
    try await RewindDatabase.shared.switchUser(to: ownerID)
    await ActionItemStorage.shared.invalidateCache()
    let ownerID = ownerID
    addTeardownBlock {
      await ActionItemStorage.shared.invalidateCache()
      await RewindDatabase.shared.close()
      RewindDatabase.currentUserId = nil
      if let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first {
        try? FileManager.default.removeItem(at: support.appendingPathComponent("Omi/users/\(ownerID)"))
      }
      try await owner.restore()
    }
    return try XCTUnwrap(RuntimeOwnerIdentity.captureAuthorizationSnapshot())
  }

  @MainActor
  func testAFailedSendKeepsOneOccurrenceAndTheRetryUsesTheSameKey() async throws {
    let snapshot = try await prepare()
    var firstKey: String?
    await TasksStore.shared.addNextOccurrence(next, authorizationSnapshot: snapshot) { projection, _ in
      firstKey = projection.creationKey
      throw Offline()
    }

    let waiting = try await ActionItemStorage.shared.getUnsyncedActionItems(includeRecent: true)
    XCTAssertEqual(waiting.map(\.description), ["Water the plants"])
    XCTAssertEqual(waiting.first?.recurrenceParentId, "series-1")
    XCTAssertNotNil(firstKey)
    XCTAssertEqual(waiting.first?.creationKey, firstKey)
  }

  @MainActor
  func testASentOccurrenceIsStoredOnceUnderItsServerID() async throws {
    let snapshot = try await prepare()
    let due = due
    await TasksStore.shared.addNextOccurrence(next, authorizationSnapshot: snapshot) { projection, _ in
      XCTAssertEqual(projection.recurrenceParentId, "series-1")
      return TaskActionItem(
        id: "next-1", description: projection.description, completed: false, createdAt: Date(), dueAt: due,
        recurrenceRule: "weekly")
    }

    let waiting = try await ActionItemStorage.shared.getUnsyncedActionItems(includeRecent: true)
    XCTAssertTrue(waiting.isEmpty)
    let stored = try await ActionItemStorage.shared.getLocalActionItems(limit: 10, offset: 0, completed: false)
    XCTAssertEqual(stored.map(\.id), ["next-1"])
    XCTAssertEqual(
      TasksStore.shared.incompleteTasks.filter { $0.description == "Water the plants" }.map(\.id), ["next-1"])
  }

  @MainActor
  func testFinishingARepeatingTaskTheServerHasNotSeenKeepsItRepeating() async throws {
    _ = try await prepare()
    let first = try await ActionItemStorage.shared.insertLocalActionItem(
      ActionItemRecord(description: "Made offline", source: "manual", dueAt: due, recurrenceRule: "daily"),
      authorization: .unrestricted)

    let done = await TasksStore.shared.toggleTask(first.toTaskActionItem())
    XCTAssertTrue(done)

    let open = try await ActionItemStorage.shared.getLocalActionItems(limit: 10, offset: 0, completed: false)
    XCTAssertEqual(open.map(\.description), ["Made offline"])
    XCTAssertNotEqual(open.first?.id, first.toTaskActionItem().id)
  }
}
