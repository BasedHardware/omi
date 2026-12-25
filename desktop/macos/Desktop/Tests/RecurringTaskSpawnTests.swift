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
  func testAnEarlierFinishedOccurrenceIsNotTakenForTheUnsentNextOne() async throws {
    _ = try await prepare()
    let storage = ActionItemStorage.shared
    let waiting = try await storage.insertLocalActionItem(next, authorization: .unrestricted)
    func onServer(_ id: String, due: Date, completed: Bool) -> TaskActionItem {
      TaskActionItem(
        id: id, description: "Water the plants", completed: completed, createdAt: due.addingTimeInterval(-86_400),
        updatedAt: Date(timeIntervalSinceNow: 300), dueAt: due, recurrenceRule: "weekly")
    }

    try await storage.syncTaskActionItems(
      [onServer("last-week", due: due.addingTimeInterval(-7 * 86_400), completed: true)],
      authorization: .unrestricted)
    let untouched = try await storage.getActionItem(id: XCTUnwrap(waiting.id))
    XCTAssertNil(untouched?.backendId)
    XCTAssertEqual(untouched?.completed, false)

    // The same occurrence, created by a send whose reply was lost, is still recognised.
    try await storage.syncTaskActionItems(
      [onServer("this-week", due: due, completed: false)], authorization: .unrestricted)
    let adopted = try await storage.getActionItem(id: XCTUnwrap(waiting.id))
    XCTAssertEqual(adopted?.backendId, "this-week")
  }

  @MainActor
  func testARefusedCompletionLeavesNothingToSendLater() async throws {
    _ = try await prepare()
    let storage = ActionItemStorage.shared
    let task = TaskActionItem(id: "open-task", description: "Call home", completed: false, createdAt: Date())
    try await storage.syncTaskActionItems([task], authorization: .unrestricted)
    try await storage.updateCompletionStatus(
      backendId: task.id, completed: true, keepsPendingUntilSent: true, authorization: .unrestricted)
    let sending = try await storage.getPendingEdits()
    XCTAssertEqual(sending.map(\.completed), [true])

    await TasksStore.shared.rollbackToggleAfterBackendFailure(
      task: task, attemptedCompleted: true, backendError: Offline(), expectedOwnerID: ownerID)

    let left = try await storage.getPendingEdits()
    XCTAssertTrue(left.isEmpty)
    let stored = try await storage.getActionItemByBackendId(task.id)
    XCTAssertEqual(stored?.completed, false)
  }

  @MainActor
  func testSettlingAFinishStoresTheNextOccurrenceOnceWithAKeyOfItsOwn() async throws {
    _ = try await prepare()
    let storage = ActionItemStorage.shared
    func onServer(completed: Bool) -> TaskActionItem {
      TaskActionItem(
        id: "plants", description: "Water the plants", completed: completed, createdAt: due, updatedAt: due,
        dueAt: due, priority: "high", category: "home", recurrenceRule: "weekly")
    }
    try await storage.syncTaskActionItems([onServer(completed: false)], authorization: .unrestricted)
    try await storage.updateCompletionStatus(
      backendId: "plants", completed: true, keepsPendingUntilSent: true, authorization: .unrestricted)
    let stored = try await storage.getActionItemByBackendId("plants")
    let sent = try XCTUnwrap(stored)

    for _ in 0..<2 {
      try await storage.settle(
        sent, fields: [.completed], answer: onServer(completed: true), authorization: .unrestricted)
    }

    let waiting = try await storage.getUnsyncedActionItems(includeRecent: true)
    XCTAssertEqual(waiting.count, 1)
    let next = try XCTUnwrap(waiting.first)
    XCTAssertEqual(next.creationKey, "mac-repeat-plants-1800000000000")
    XCTAssertEqual(next.recurrenceParentId, "plants")
    XCTAssertEqual(
      next.dueAt, TaskRecurrenceDatePolicy.nextDueDate(from: due, rule: "weekly", now: Date(), calendar: .current))

    let projection = try UnsyncedTaskCreateProjection(record: next)
    XCTAssertEqual(projection.description, "Water the plants")
    XCTAssertFalse(projection.completed)
    XCTAssertEqual(projection.source, "recurring")
    XCTAssertEqual(projection.priority?.rawValue, "high")
    XCTAssertEqual(projection.category, "home")
    XCTAssertEqual(projection.recurrenceRule, "weekly")
  }
}
