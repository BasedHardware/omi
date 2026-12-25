import XCTest

@testable import Omi_Computer

private actor SiriBulkDeletionRecorder {
  var ids: [String] = []
  func record(_ values: [String]) { ids = values }
}

/// Regression coverage for mutating unsynced tasks surfaced with a
/// "local_<rowid>" id.
///
/// A task created offline (or whose create POST failed) has no `backendId`
/// yet, so `toTaskActionItem()` surfaces it as "local_<rowid>". The store's
/// mutation paths used to address SQLite purely by the `backendId` column:
/// delete matched zero rows and silently no-opped (the "deleted" task
/// resurrected on next launch), and toggle/update threw `recordNotFound`.
final class ActionItemLocalIdentityMutationTests: XCTestCase {
  private let testUserId = "local-identity-test-\(UUID().uuidString)"
  private lazy var userDir: URL? = {
    guard
      let appSupport = FileManager.default
        .urls(for: .applicationSupportDirectory, in: .userDomainMask).first
    else { return nil }
    return
      appSupport
      .appendingPathComponent("Omi", isDirectory: true)
      .appendingPathComponent("users", isDirectory: true)
      .appendingPathComponent(testUserId, isDirectory: true)
  }()

  override func setUp() async throws {
    try await super.setUp()
    try await RewindDatabase.shared.switchUser(to: testUserId)
    await ActionItemStorage.shared.invalidateCache()
  }

  override func tearDown() async throws {
    await ActionItemStorage.shared.invalidateCache()
    await RewindDatabase.shared.close()
    if let userDir { try? FileManager.default.removeItem(at: userDir) }
    RewindDatabase.currentUserId = nil
    try await super.tearDown()
  }

  func testSurfacedIdParsing() {
    XCTAssertEqual(ActionItemTaskIdentity(surfacedId: "local_42"), .localRow(42))
    XCTAssertTrue(ActionItemTaskIdentity(surfacedId: "local_42").isLocalOnly)
    XCTAssertEqual(ActionItemTaskIdentity(surfacedId: "abc123"), .backend("abc123"))
    XCTAssertFalse(ActionItemTaskIdentity(surfacedId: "abc123").isLocalOnly)
    // A malformed "local_" id that is not a rowid falls back to backend-id
    // matching, preserving the pre-fix lookup behavior for odd backend ids.
    XCTAssertEqual(ActionItemTaskIdentity(surfacedId: "local_x"), .backend("local_x"))
  }

  func testDeleteResolvesLocalSurfacedId() async throws {
    // This isolated storage fixture deliberately has no runtime owner.
    let inserted = try await ActionItemStorage.shared.insertLocalActionItem(
      ActionItemRecord(description: "unsynced task to delete", source: "test"),
      authorization: .unrestricted)
    let surfacedId = inserted.toTaskActionItem().id
    XCTAssertTrue(surfacedId.hasPrefix("local_"), "unsynced row must surface a local_ id")

    try await ActionItemStorage.shared.deleteActionItemByBackendId(
      surfacedId, authorization: .unrestricted)

    let after = try await ActionItemStorage.shared.getLocalActionItem(byBackendId: surfacedId)
    XCTAssertNil(after, "delete by surfaced local_ id must remove the SQLite row, not no-op")
  }

  func testBatchDeleteRemovesEverySurfacedLocalIdInOneOperation() async throws {
    let siriDeletion = SiriBulkDeletionRecorder()
    let first = try await ActionItemStorage.shared.insertLocalActionItem(
      ActionItemRecord(description: "first selected task", source: "test"),
      authorization: .unrestricted)
    let second = try await ActionItemStorage.shared.insertLocalActionItem(
      ActionItemRecord(description: "second selected task", source: "test"),
      authorization: .unrestricted)
    let selectedIDs = [first.toTaskActionItem().id, second.toTaskActionItem().id]

    try await ActionItemStorage.shared.deleteActionItemsByBackendIds(
      selectedIDs,
      authorization: .unrestricted,
      indexDeletion: { await siriDeletion.record($0) })

    for selectedID in selectedIDs {
      let remaining = try await ActionItemStorage.shared.getLocalActionItem(byBackendId: selectedID)
      XCTAssertNil(remaining, "batch delete must remove every selected local task")
    }
    let indexedDeletions = await siriDeletion.ids
    XCTAssertEqual(indexedDeletions, selectedIDs, "confirmed batch removal must also remove Siri index IDs")
  }

  func testToggleCompletionResolvesLocalSurfacedId() async throws {
    let inserted = try await ActionItemStorage.shared.insertLocalActionItem(
      ActionItemRecord(description: "unsynced task to toggle", source: "test"),
      authorization: .unrestricted)
    let surfacedId = inserted.toTaskActionItem().id
    XCTAssertTrue(surfacedId.hasPrefix("local_"))

    try await ActionItemStorage.shared.updateCompletionStatus(
      backendId: surfacedId, completed: true, authorization: .unrestricted)

    let after = try await ActionItemStorage.shared.getLocalActionItem(byBackendId: surfacedId)
    XCTAssertEqual(after?.completed, true, "toggle by surfaced local_ id must persist")
  }

  func testUpdateFieldsResolvesLocalSurfacedId() async throws {
    let inserted = try await ActionItemStorage.shared.insertLocalActionItem(
      ActionItemRecord(description: "unsynced task to edit", source: "test"),
      authorization: .unrestricted)
    let surfacedId = inserted.toTaskActionItem().id
    XCTAssertTrue(surfacedId.hasPrefix("local_"))

    try await ActionItemStorage.shared.updateActionItemFields(
      backendId: surfacedId, description: "edited description", authorization: .unrestricted)

    let after = try await ActionItemStorage.shared.getLocalActionItem(byBackendId: surfacedId)
    XCTAssertEqual(after?.description, "edited description", "edit by surfaced local_ id must persist")
  }

  /// Undoing the delete of a local-only task must re-insert exactly one UNSYNCED
  /// row — not fabricate a synced backend id from the "local_<rowid>" placeholder
  /// and not create a duplicate. The pending create-sync remains the single
  /// writer that gives it a real backend id.
  func testRestoreLocalOnlyTaskReinsertsSingleUnsyncedRow() async throws {
    let inserted = try await ActionItemStorage.shared.insertLocalActionItem(
      ActionItemRecord(description: "offline completed task", source: "test"),
      authorization: .unrestricted)
    let surfacedId = inserted.toTaskActionItem().id
    XCTAssertTrue(surfacedId.hasPrefix("local_"))

    // Completed offline, before any sync.
    try await ActionItemStorage.shared.updateCompletionStatus(
      backendId: surfacedId, completed: true, authorization: .unrestricted)
    guard let taskToRestore = try await ActionItemStorage.shared.getLocalActionItem(byBackendId: surfacedId)
    else { return XCTFail("expected the completed local-only task") }
    XCTAssertTrue(taskToRestore.completed)

    // Delete removes the local row (deleteTask hard-deletes for a local_ id).
    try await ActionItemStorage.shared.deleteActionItemByBackendId(
      surfacedId, authorization: .unrestricted)

    // Restore via the store's local-only restore record. localOnlyRestoreRecord
    // is a @MainActor static, so the call hops to the main actor (await).
    let record = await TasksStore.localOnlyRestoreRecord(from: taskToRestore)
    XCTAssertNil(record.backendId, "must not carry the local_ placeholder as a backend id")
    XCTAssertFalse(record.backendSynced, "restored local-only task stays unsynced")
    XCTAssertEqual(record.completed, true, "completion state is preserved across restore")
    try await ActionItemStorage.shared.insertLocalActionItem(record, authorization: .unrestricted)

    let restored = try await ActionItemStorage.shared.getLocalActionItems(
      limit: 100, offset: 0, completed: true)
    let matches = restored.filter { $0.description == "offline completed task" }
    XCTAssertEqual(matches.count, 1, "restore must produce exactly one row, never a duplicate")
    XCTAssertTrue(
      matches[0].id.hasPrefix("local_"),
      "restored task stays an unsynced local_ task, not a fabricated backend id")
  }

  /// Undoing the delete of a previously backend-synced task must stage exactly
  /// one unsynced local row with no stale backend identity, then bind that same
  /// row to whatever new backend id the recreate mints -- never insert a second
  /// row keyed by the new id while the old-id row is still sitting in SQLite.
  /// Regression for #13259: restoreTask used to re-insert the task under its
  /// old, now hard-deleted backend id before the recreate bound a second row
  /// under the new one, leaving two local copies of one task.
  func testRestoreBackendSyncedTaskStagesSingleRowBoundToNewBackendId() async throws {
    let syncedRecord = ActionItemRecord(
      backendId: "old-backend-id", description: "synced task to restore", completed: true, source: "test")
    let inserted = try await ActionItemStorage.shared.insertLocalActionItem(
      syncedRecord, authorization: .unrestricted)
    guard let insertedId = inserted.id else { return XCTFail("expected an assigned local id") }
    // insertLocalActionItem always forces backendSynced = false; mark it synced
    // explicitly to match a task that arrived from the backend.
    try await ActionItemStorage.shared.markSynced(
      id: insertedId, created: created("old-backend-id", completed: true), authorization: .unrestricted)
    guard let taskToRestore = try await ActionItemStorage.shared.getLocalActionItem(byBackendId: "old-backend-id")
    else { return XCTFail("expected the synced task") }
    XCTAssertTrue(taskToRestore.completed)

    // Delete hard-removes the row, same as the tombstone purge restoreTask
    // performs before staging.
    try await ActionItemStorage.shared.deleteActionItemByBackendId(
      "old-backend-id", authorization: .unrestricted)

    // Stage for undo, exactly as restoreTask's staging step does.
    let stagedRecord = await TasksStore.localOnlyRestoreRecord(from: taskToRestore)
    XCTAssertNil(stagedRecord.backendId, "must not carry the stale old backend id forward")
    XCTAssertFalse(stagedRecord.backendSynced)
    XCTAssertEqual(stagedRecord.completed, true, "completion state is preserved across restore")
    let staged = try await ActionItemStorage.shared.insertLocalActionItem(
      stagedRecord, authorization: .unrestricted)
    guard let stagedId = staged.id else { return XCTFail("expected an assigned local id") }

    // Simulate the backend recreate binding a brand-new id to the SAME row.
    try await ActionItemStorage.shared.markSynced(
      id: stagedId, created: created("new-backend-id", completed: true), authorization: .unrestricted)

    let matchesOldId = try await ActionItemStorage.shared.getLocalActionItem(byBackendId: "old-backend-id")
    XCTAssertNil(matchesOldId, "the old backend id must not resolve to a resurrected row")
    let restored = try await ActionItemStorage.shared.getLocalActionItems(
      limit: 100, offset: 0, completed: true)
    let matches = restored.filter { $0.description == "synced task to restore" }
    XCTAssertEqual(matches.count, 1, "restore must produce exactly one row, never a duplicate")
    XCTAssertEqual(matches[0].id, "new-backend-id")
  }

  // MARK: - Changes the server has not seen

  func testEditMadeWhileTheCreateIsInFlightStaysPendingWithItsLocalValue() async throws {
    let storage = ActionItemStorage.shared
    let inserted = try await storage.insertLocalActionItem(
      ActionItemRecord(description: "first text", source: "manual"), authorization: .unrestricted)
    let localId = inserted.toTaskActionItem().id
    try await storage.updateActionItemFields(
      backendId: localId, description: "second text", keepsPendingUntilSent: true, authorization: .unrestricted)
    try await storage.updateCompletionStatus(backendId: localId, completed: true, authorization: .unrestricted)

    let bound = try await storage.markSynced(
      id: XCTUnwrap(inserted.id), created: created("new-task", description: "first text"),
      authorization: .unrestricted)

    XCTAssertEqual(bound?.description, "second text")
    XCTAssertEqual(bound?.completed, true)
    XCTAssertEqual(bound?.pendingEdits, [.description, .completed])
  }

  func testTaskDeletedWhileTheCreateIsInFlightIsDeletedOnTheServerToo() async throws {
    let storage = ActionItemStorage.shared
    let inserted = try await storage.insertLocalActionItem(
      ActionItemRecord(description: "gone before it was saved", source: "manual"), authorization: .unrestricted)
    let stillToDelete = try await storage.deleteLocalOnlyActionItem(
      inserted.toTaskActionItem().id, authorization: .unrestricted)
    XCTAssertNil(stillToDelete)

    let bound = try await storage.markSynced(
      id: XCTUnwrap(inserted.id), created: created("orphan-on-server"), authorization: .unrestricted)

    XCTAssertNil(bound)
    let pending = try await storage.getPendingBackendDeletionIds()
    XCTAssertEqual(pending, ["orphan-on-server"])
  }

  func testDeleteUnderAStaleLocalIdStillReachesTheServer() async throws {
    let storage = ActionItemStorage.shared
    let inserted = try await storage.insertLocalActionItem(
      ActionItemRecord(description: "saved meanwhile", source: "manual"), authorization: .unrestricted)
    _ = try await storage.markSynced(
      id: XCTUnwrap(inserted.id), created: created("saved-task", description: "saved meanwhile"),
      authorization: .unrestricted)

    let stillToDelete = try await storage.deleteLocalOnlyActionItem(
      inserted.toTaskActionItem().id, authorization: .unrestricted)
    XCTAssertEqual(stillToDelete, "saved-task")
    let pending = try await storage.getPendingBackendDeletionIds()
    XCTAssertEqual(pending, ["saved-task"])
  }

  func testOfflineEditSurvivesALaterServerCopyUntilItIsSent() async throws {
    let storage = ActionItemStorage.shared
    let start = Date(timeIntervalSinceNow: -3600)
    func serverCopy(_ description: String, priority: String, minutesFromNow: Double) -> TaskActionItem {
      TaskActionItem(
        id: "edited-offline", description: description, completed: false, createdAt: start,
        updatedAt: Date(timeIntervalSinceNow: minutesFromNow * 60), priority: priority)
    }
    try await storage.syncTaskActionItems(
      [serverCopy("old text", priority: "low", minutesFromNow: -60)], authorization: .unrestricted)
    try await storage.updateActionItemFields(
      backendId: "edited-offline", description: "new text", keepsPendingUntilSent: true,
      authorization: .unrestricted)

    // Another device changed another field; the Mac's own edit has not been sent yet.
    try await storage.syncTaskActionItems(
      [serverCopy("old text", priority: "high", minutesFromNow: 5)], authorization: .unrestricted)

    let pending = try await storage.getPendingEdits()
    XCTAssertEqual(pending.map(\.description), ["new text"])
    XCTAssertEqual(pending.map(\.priority), ["high"])
    XCTAssertEqual(pending.first?.pendingEdits, [.description])

    try await storage.settlePendingEdits(XCTUnwrap(pending.first), authorization: .unrestricted)
    let settled = try await storage.getPendingEdits()
    XCTAssertTrue(settled.isEmpty)
  }

  func testACompletionThatCouldNotBeSentStaysDoneAndPending() async throws {
    let storage = ActionItemStorage.shared
    try await storage.syncTaskActionItems([created("reminder-task")], authorization: .unrestricted)
    try await storage.updateCompletionStatus(
      backendId: "reminder-task", completed: true, keepsPendingUntilSent: true, authorization: .unrestricted)

    let stale = TaskActionItem(
      id: "reminder-task", description: "synced task to restore", completed: false, createdAt: Date(),
      updatedAt: Date(timeIntervalSinceNow: 300))
    try await storage.syncTaskActionItems([stale], authorization: .unrestricted)

    let pending = try await storage.getPendingEdits()
    XCTAssertEqual(pending.map(\.completed), [true])
    XCTAssertEqual(pending.first?.pendingEdits, [.completed])
  }

  func testAnEditMadeAfterTheSentOneStaysPending() async throws {
    let storage = ActionItemStorage.shared
    try await storage.syncTaskActionItems([created("edited-twice")], authorization: .unrestricted)
    try await storage.updateActionItemFields(
      backendId: "edited-twice", description: "first edit", keepsPendingUntilSent: true,
      authorization: .unrestricted)
    let firstPending = try await storage.getPendingEdits()
    var sent = try XCTUnwrap(firstPending.first)
    sent.updatedAt = sent.updatedAt.addingTimeInterval(-1)

    try await storage.settlePendingEdits(sent, authorization: .unrestricted)

    let stillPending = try await storage.getPendingEdits()
    XCTAssertEqual(stillPending.map(\.description), ["first edit"])
  }

  func testEveryAttemptToCreateATaskSendsTheSameKey() async throws {
    let storage = ActionItemStorage.shared
    let inserted = try await storage.insertLocalActionItem(
      ActionItemRecord(description: "same task", source: "manual"), authorization: .unrestricted)
    let id = try XCTUnwrap(inserted.id)
    let first = try await storage.getActionItem(id: id)
    try await storage.updateActionItemFields(
      backendId: inserted.toTaskActionItem().id, description: "edited before the retry", authorization: .unrestricted)
    let retried = try await storage.getActionItem(id: id)
    XCTAssertNotNil(first?.creationKey)
    XCTAssertEqual(first?.creationKey, retried?.creationKey)
  }

  private func created(
    _ id: String, description: String = "synced task to restore", completed: Bool = false
  ) -> TaskActionItem {
    TaskActionItem(id: id, description: description, completed: completed, createdAt: Date())
  }
}
