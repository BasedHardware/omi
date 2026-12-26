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
      await Task.yield()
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
    await viewModel.handleConversationDeleted("deleted", refreshing: false)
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

  func testAMemoryWithUnreadableSourcesStaysInTheDatabase() async throws {
    let kept = memory("unreadable", conversation: "deleted", state: .invalid)
    try await MemoryStorage.shared.syncServerMemories([kept, memory("later", conversation: "deleted")])
    try await MemoryStorage.shared.syncServerMemories([memory("later", conversation: "deleted", state: .invalid)])
    try await deleteConversation("deleted")
    let hidden = try await MemoryStorage.shared.hideMemories(ofDeletedConversation: "deleted")
    XCTAssertEqual(hidden, 0)
  }

  func testAReadableAnswerReplacesUnreadableSourcesAfterAnEditOnThisMac() async throws {
    try await MemoryStorage.shared.syncServerMemories([memory("only", conversation: "deleted", state: .invalid)])
    try await MemoryStorage.shared.updateVisibilityByBackendId("only", visibility: "public")
    try await MemoryStorage.shared.syncServerMemories([memory("only", conversation: "deleted", state: .valid([]))])
    try await deleteConversation("deleted")
    let hidden = try await MemoryStorage.shared.hideMemories(ofDeletedConversation: "deleted")
    XCTAssertEqual(hidden, 1)
  }

  func testDeleteAllAlsoTakesAMemoryThisMacHid() async throws {
    try await MemoryStorage.shared.syncServerMemories([memory("hidden", conversation: "deleted")])
    try await deleteConversation("deleted")
    try await MemoryStorage.shared.hideMemories(ofDeletedConversation: "deleted")
    try await MemoryStorage.shared.deleteAllMemories(scope: .allIncludingArchive)

    // A list from before the delete, which names a second source.
    try await MemoryStorage.shared.syncServerMemories([
      memory("hidden", conversation: "deleted", evidence: ["deleted", "kept"])
    ])
    let shown = try await MemoryStorage.shared.getLocalMemories()
    XCTAssertEqual(shown.map(\.id), [])
  }

  /// The server's clock can be ahead of this Mac's, so the copy looks newer than the delete.
  func testADeletedMemoryStaysDeletedWhenThisMacsClockIsBehind() async throws {
    let ahead = Date().addingTimeInterval(3600)
    let all = [memory("one", conversation: nil, updatedAt: ahead), memory("two", conversation: nil, updatedAt: ahead)]
    try await MemoryStorage.shared.syncServerMemories(all)
    try await MemoryStorage.shared.deleteMemory(surfacedId: "one")
    try await MemoryStorage.shared.settlePendingDelete(backendId: "one")
    try await MemoryStorage.shared.deleteAllMemories(scope: .allIncludingArchive)

    try await MemoryStorage.shared.syncServerMemories(all)
    let afterOldCopies = try await MemoryStorage.shared.getLocalMemories()
    XCTAssertEqual(afterOldCopies.map(\.id), [])

    // Learned again later, the same words get the same id.
    try await MemoryStorage.shared.syncServerMemories([
      memory("two", conversation: nil, updatedAt: ahead.addingTimeInterval(60))
    ])
    let afterNewCopy = try await MemoryStorage.shared.getLocalMemories()
    XCTAssertEqual(afterNewCopy.map(\.id), ["two"])
  }

  func testAHiddenMemoryIsNotIndexedAndNotTakenForOneOfThisMac() async throws {
    let only = memory("only", conversation: "deleted")
    try await MemoryStorage.shared.syncServerMemories([only])
    try await deleteConversation("deleted")
    try await MemoryStorage.shared.hideMemories(ofDeletedConversation: "deleted")
    let sameWords = memory("same words", conversation: "deleted")
    let own = try await MemoryStorage.shared.insertLocalMemory(
      MemoryRecord(content: sameWords.content, category: MemoryCategory.system.rawValue))

    let queue = await RewindDatabase.shared.getDatabaseQueue()
    let result = try await XCTUnwrap(queue).write { database in
      try MemoryStorage.reconcileServerMemories([only, sameWords], in: database)
    }
    XCTAssertEqual(result.index.map(\.1), [])
    XCTAssertEqual(result.adopted, 0)
    let kept = try await MemoryStorage.shared.getMemory(id: XCTUnwrap(own.id))
    XCTAssertEqual(kept?.deleted, false)
    XCTAssertNil(kept?.backendId)
  }

  func testAConversationThisMacNeverStoredStaysDeleted() async throws {
    let only = memory("only", conversation: "deleted")
    try await MemoryStorage.shared.syncServerMemories([only])
    // The server lists the memory for a while longer.
    let viewModel = makeViewModel(server: [only])
    await viewModel.handleConversationDeleted("deleted", refreshing: false)
    let suggested = try await MemoryStorage.shared.searchLocalMemories(query: "synthetic")
    XCTAssertEqual(suggested.map(\.id), [])
    let conversations = try await TranscriptionStorage.shared.getLocalConversations(limit: 10)
    XCTAssertEqual(conversations.map(\.id), [], "the note about the deletion is no conversation")
  }

  func testAMemoryThePersonRewordedStaysWhileTheServerKeepsIt() async throws {
    var edited = memory("edited", conversation: "deleted")
    edited.edited = true
    try await MemoryStorage.shared.syncServerMemories([edited, memory("only", conversation: "deleted")])
    let viewModel = makeViewModel(server: [edited, memory("only", conversation: "deleted")])
    await viewModel.loadMemories()
    try await deleteConversation("deleted")
    await viewModel.handleConversationDeleted("deleted", refreshing: false)

    XCTAssertEqual(viewModel.filteredMemories.map(\.id), ["edited"])
    // The database doesn't store that a memory was reworded; the server's next copy says so.
    try await MemoryStorage.shared.updateVisibilityByBackendId("edited", visibility: "public")
    try await MemoryStorage.shared.syncServerMemories([edited, memory("only", conversation: "deleted")])
    let shown = try await MemoryStorage.shared.getLocalMemories()
    XCTAssertEqual(shown.map(\.id), ["edited"])
  }

  /// The server keeps the person's own words under the same id, with their edit as the source.
  func testAMemoryTheServerKeepsComesBackUnlessThePersonDeletedIt() async throws {
    try await MemoryStorage.shared.syncServerMemories([
      memory("kept", conversation: "deleted"), memory("removed", conversation: "deleted"),
    ])
    try await MemoryStorage.shared.deleteMemory(surfacedId: "removed")
    try await deleteConversation("deleted")
    let hidden = try await MemoryStorage.shared.hideMemories(ofDeletedConversation: "deleted")
    XCTAssertEqual(hidden, 1)

    try await MemoryStorage.shared.syncServerMemories([
      memory("kept", conversation: nil, evidence: ["kept"], updatedAt: .distantFuture, manuallyAdded: true),
      memory("removed", conversation: nil, evidence: ["removed"], updatedAt: .distantFuture, manuallyAdded: true),
    ])
    let shown = try await MemoryStorage.shared.getLocalMemories()
    XCTAssertEqual(shown.map(\.id), ["kept"])
  }

  func testOwnWordsStayUnlessThePersonRejectedThem() {
    XCTAssertFalse(memory("typed", conversation: "deleted", manuallyAdded: true).comesOnly(from: ["deleted"]))
    XCTAssertTrue(
      memory("rejected", conversation: "deleted", manuallyAdded: true, userReview: false).comesOnly(from: ["deleted"]))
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
    state: ServerMemoryEvidenceState? = nil, updatedAt: Date = Date(timeIntervalSince1970: 2),
    manuallyAdded: Bool = false, userReview: Bool? = nil
  ) -> ServerMemory {
    let evidence = sources.map {
      ServerMemoryEvidence(
        artifactRef: nil, captureConfidence: nil, clientDeviceId: nil, createdAt: nil, evidenceId: "evidence-\($0)",
        extractorId: nil, extractorVersion: nil, independenceGroup: $0, redactionStatus: status, sourceId: $0,
        sourceSignal: nil, sourceType: "conversation")
    }
    return ServerMemory(
      id: id, content: "A synthetic memory \(id)", category: .system, createdAt: Date(timeIntervalSince1970: 1),
      updatedAt: updatedAt, conversationId: conversation, reviewed: false, userReview: userReview,
      visibility: "private", manuallyAdded: manuallyAdded, scoring: nil, source: "desktop", confidence: nil,
      sourceApp: nil,
      contextSummary: nil, isRead: false, isDismissed: false, tags: [], reasoning: nil, currentActivity: nil,
      inputDeviceName: nil, windowTitle: nil, headline: nil,
      evidenceState: state ?? (evidence.isEmpty ? .absent : .valid(evidence)))
  }
}
