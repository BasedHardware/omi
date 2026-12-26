import XCTest

@testable import Omi_Computer

/// Deleting a conversation takes the memories along that came only from it.
@MainActor
final class DeletedConversationMemoriesTests: XCTestCase {
  private var testUserId = ""
  private var userDir: URL?
  private var authSnapshot: RewindStorageTestIsolation.AuthSnapshot?
  private var viewModels: [() -> MemoriesViewModel?] = []

  override func setUp() async throws {
    authSnapshot = RewindStorageTestIsolation.captureAuthSnapshot()
    let fixture = try await RewindStorageTestIsolation.setUp(userIdPrefix: "deleted-conversation-memories")
    testUserId = fixture.testUserId
    userDir = fixture.userDir
    RewindStorageTestIsolation.signInForTests(userId: testUserId)
    RuntimeOwnerAuthorizationAuthority.shared.beginTransition()
    RuntimeOwnerAuthorizationAuthority.shared.endTransition(ownerID: testUserId)
  }

  override func tearDown() async throws {
    // A view model that still loads would change the next test's memories.
    let deadline = Date().addingTimeInterval(10)
    while viewModels.contains(where: { $0() != nil }), Date() < deadline {
      try await Task.sleep(for: .milliseconds(10))
    }
    XCTAssertFalse(viewModels.contains { $0() != nil }, "a view model is still at work")
    if let authSnapshot {
      RewindStorageTestIsolation.restoreAuthSnapshot(authSnapshot)
      RuntimeOwnerAuthorizationAuthority.shared.beginTransition()
      RuntimeOwnerAuthorizationAuthority.shared.endTransition(ownerID: authSnapshot.userId)
    }
    await RewindStorageTestIsolation.tearDown(userDir: userDir)
  }

  func testMemoriesGoWithTheirConversationWhenThePageWasNeverOpened() async throws {
    let only = memory("only", conversation: "deleted")
    let shared = memory("shared", conversation: "deleted", evidence: ["deleted", "kept"])
    let other = memory("other", conversation: "kept")
    try await MemoryStorage.shared.syncServerMemories([only, shared, other])
    try await deleteConversation("deleted")

    // The server accepted the delete, but still lists every memory.
    let viewModel = makeViewModel(server: [only, shared, other])
    await viewModel.handleConversationDeleted("deleted")

    XCTAssertEqual(Set(viewModel.filteredMemories.map(\.id)), ["shared", "other"])
    let suggested = try await MemoryStorage.shared.searchLocalMemories(query: "synthetic")
    XCTAssertEqual(Set(suggested.map(\.id)), ["shared", "other"])

    let afterRelaunch = makeViewModel(server: [only, shared, other])
    await afterRelaunch.loadMemories()
    XCTAssertEqual(Set(afterRelaunch.filteredMemories.map(\.id)), ["shared", "other"])
  }

  func testAMemoryWithAnotherSourceComesBackFromTheServer() async throws {
    // The local copies don't name the second source yet.
    try await MemoryStorage.shared.syncServerMemories([
      memory("shared", conversation: "deleted"), memory("rejected", conversation: "kept"),
    ])
    try await MemoryStorage.shared.updateVisibilityByBackendId("shared", visibility: "public")
    try await MemoryStorage.shared.deleteMemory(surfacedId: "rejected")
    try await deleteConversation("deleted")
    let hidden = try await MemoryStorage.shared.hideMemories(ofDeletedConversation: "deleted")
    XCTAssertEqual(hidden, 1)

    try await MemoryStorage.shared.syncServerMemories([
      memory("shared", conversation: "deleted", evidence: ["deleted", "kept"]),
      memory("rejected", conversation: "kept"),
      memory("new", conversation: "deleted"),
    ])
    let shown = try await MemoryStorage.shared.getLocalMemories()
    XCTAssertEqual(shown.map(\.id), ["shared"], "a memory the person deleted stays deleted")
  }

  func testAMemorySavedWhileTheListLoadsStays() async throws {
    try await MemoryStorage.shared.syncServerMemories([
      memory("only", conversation: "deleted"), memory("gone", conversation: nil),
    ])
    let viewModel = makeViewModel(server: [])
    viewModel.reconcilePageFetch = { [self] _, _, _ in
      try await MemoryStorage.shared.syncServerMemories([memory("new", conversation: "kept", createdAt: Date())])
      return page([])
    }
    await viewModel.handleConversationDeleted("deleted")

    let shown = try await MemoryStorage.shared.getLocalMemories()
    XCTAssertEqual(shown.map(\.id), ["new"])
  }

  func testAMemoryRemovedByTheComparisonComesBackWhenTheServerListsIt() async throws {
    let moved = memory("moved", conversation: "kept")
    try await MemoryStorage.shared.syncServerMemories([moved, memory("rejected", conversation: "kept")])
    try await MemoryStorage.shared.deleteMemory(surfacedId: "rejected")
    // Changed while the list was loading, it moved to a page that was already read.
    try await MemoryStorage.shared.softDeleteSyncedOrphans(keepingBackendIds: [], within: .allIncludingArchive)
    var shown = try await MemoryStorage.shared.getLocalMemories()
    XCTAssertEqual(shown.map(\.id), [])

    try await MemoryStorage.shared.syncServerMemories([moved, memory("rejected", conversation: "kept")])
    shown = try await MemoryStorage.shared.getLocalMemories()
    XCTAssertEqual(shown.map(\.id), ["moved"], "a memory the person deleted stays deleted")
  }

  func testAMemoryThatNoLongerNamesItsConversationGoesWhenTheServerDropsIt() async throws {
    let kept = memory("kept", conversation: "kept")
    try await MemoryStorage.shared.syncServerMemories([memory("promoted", conversation: nil), kept])
    try await deleteConversation("deleted")
    await makeViewModel(server: [kept]).handleConversationDeleted("deleted")

    let shown = try await MemoryStorage.shared.getLocalMemories()
    XCTAssertEqual(shown.map(\.id), ["kept"])
  }

  func testAConversationThisMacNeverStoredStaysDeleted() async throws {
    let only = memory("only", conversation: "deleted")
    try await MemoryStorage.shared.syncServerMemories([only])
    // The server lists the memory for a while longer.
    let viewModel = makeViewModel(server: [only])
    await viewModel.handleConversationDeleted("deleted")
    let suggested = try await MemoryStorage.shared.searchLocalMemories(query: "synthetic")
    XCTAssertEqual(suggested.map(\.id), [])
    let conversations = try await TranscriptionStorage.shared.getLocalConversations(limit: 10)
    XCTAssertEqual(conversations.map(\.id), [], "the note about the deletion is no conversation")
  }

  func testAMemoryThePersonRewordedStaysWhileTheServerKeepsIt() async throws {
    var edited = memory("edited", conversation: "deleted")
    edited.edited = true
    try await MemoryStorage.shared.syncServerMemories([edited, memory("only", conversation: "deleted")])
    try await deleteConversation("deleted")
    let viewModel = makeViewModel(server: [edited])
    await viewModel.handleConversationDeleted("deleted")

    XCTAssertEqual(viewModel.filteredMemories.map(\.id), ["edited"])
    let shown = try await MemoryStorage.shared.getLocalMemories()
    XCTAssertEqual(shown.map(\.id), ["edited"])
  }

  func testAMemoryStaysWhenItNamesNoSourceOrARedactedOne() {
    XCTAssertFalse(memory("manual", conversation: nil).comesOnly(from: ["deleted"]))
    XCTAssertFalse(memory("unreadable", conversation: "deleted", state: .invalid).comesOnly(from: ["deleted"]))
    XCTAssertFalse(memory("other", conversation: "kept", evidence: ["deleted"]).comesOnly(from: ["deleted"]))
    XCTAssertTrue(memory("both", conversation: "a", evidence: ["b"]).comesOnly(from: ["a", "b"]))
    XCTAssertTrue(
      memory("redacted", conversation: "deleted", evidence: ["kept"], status: "tombstoned").comesOnly(from: ["deleted"])
    )
  }

  func testAConversationDeletedDuringAReconcileStartsAnother() async throws {
    try await MemoryStorage.shared.syncServerMemories([
      memory("a", conversation: "first"), memory("b", conversation: "second"),
    ])
    let viewModel = makeViewModel(server: [])
    let second = expectation(description: "the cache is compared with the server again")
    var pulls = 0
    viewModel.reconcilePageFetch = { [self, weak viewModel] _, _, _ in
      pulls += 1
      if pulls == 1 { await viewModel?.handleConversationDeleted("second") }
      if pulls == 2 { second.fulfill() }
      return page([])
    }
    await viewModel.handleConversationDeleted("first")
    await fulfillment(of: [second], timeout: 10)
  }

  /// What the conversation list leaves behind after a delete.
  private func deleteConversation(_ id: String) async throws {
    let queue = await RewindDatabase.shared.getDatabaseQueue()
    try await XCTUnwrap(queue).write { database in
      try TranscriptionSessionRecord(startedAt: Date(), source: "desktop", backendId: id, backendSynced: true)
        .insert(database)
    }
    try await TranscriptionStorage.shared.deleteByBackendId(id)
  }

  private func makeViewModel(server memories: [ServerMemory]) -> MemoriesViewModel {
    let viewModel = MemoriesViewModel()
    viewModels.append { [weak viewModel] in viewModel }
    let page = page(memories)
    viewModel.reconcilePageFetch = { _, _, _ in page }
    viewModel.memoriesPageFetch = { _, _, _, _, _, _ in page }
    return viewModel
  }

  private func page(_ memories: [ServerMemory]) -> APIClient.MemoryListPage {
    APIClient.MemoryListPage(
      memories: memories, nextCursor: nil, canonicalLifecycleExposed: false, deviceScopeSupported: true,
      defaultMemoryDeleteSupported: true, truncated: false)
  }

  private func memory(
    _ id: String, conversation: String?, evidence sources: [String] = [], status: String = "active",
    state: ServerMemoryEvidenceState? = nil, createdAt: Date = Date(timeIntervalSince1970: 1)
  ) -> ServerMemory {
    let evidence = sources.map {
      ServerMemoryEvidence(
        artifactRef: nil, captureConfidence: nil, clientDeviceId: nil, createdAt: nil, evidenceId: "evidence-\($0)",
        extractorId: nil, extractorVersion: nil, independenceGroup: $0, redactionStatus: status, sourceId: $0,
        sourceSignal: nil, sourceType: "conversation")
    }
    return ServerMemory(
      id: id, content: "A synthetic memory \(id)", category: .system, createdAt: createdAt,
      updatedAt: Date(timeIntervalSince1970: 2), conversationId: conversation, reviewed: false, userReview: nil,
      visibility: "private", manuallyAdded: false, scoring: nil, source: "desktop", confidence: nil, sourceApp: nil,
      contextSummary: nil, isRead: false, isDismissed: false, tags: [], reasoning: nil, currentActivity: nil,
      inputDeviceName: nil, windowTitle: nil, headline: nil,
      evidenceState: state ?? (evidence.isEmpty ? .absent : .valid(evidence)))
  }
}
