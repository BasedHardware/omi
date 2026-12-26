import Foundation
import XCTest

@testable import Omi_Computer

final class SiriIntentServiceTests: XCTestCase {
  @MainActor
  func testSearchFromColdConversationsPageKeepsQueryUntilPageAppears() {
    SiriPendingConversationSearch.clear()
    SiriNavigator.search("quarterly roadmap")
    XCTAssertEqual(SiriPendingConversationSearch.take(), "quarterly roadmap")
    XCTAssertNil(SiriPendingConversationSearch.take())
  }

  func testFullRebuildAndIncrementalMemoryProjectionHaveMatchingRepresentations() {
    guard #available(macOS 27, *) else { return }
    let now = Date()
    let eligible = MemoryRecord(
      backendId: "active-memory", backendSynced: true,
      content: "An active memory", createdAt: now)
    let archived = MemoryRecord(
      backendId: "archived-memory", backendSynced: true,
      content: "An archived memory", tier: "archive", createdAt: now)
    let projection = SiriIndexer.projectMemoryRepresentations([eligible, archived], now: now)
    XCTAssertEqual(projection.custom.map(\.id), ["active-memory"])
    XCTAssertEqual(projection.notes.map(\.id), projection.custom.map(\.id))
    XCTAssertEqual(projection.notes.first?.folder?.id, OmiFolderEntity.memories.id)
  }

  func testMemoryRemovalDeletesCustomAndNotesRepresentationsInChunks() async throws {
    guard #available(macOS 27, *) else { return }
    actor Calls {
      var values: [(SiriMemoryIndexRepresentation, [String])] = []
      func append(_ kind: SiriMemoryIndexRepresentation, _ ids: [String]) { values.append((kind, ids)) }
    }
    let calls = Calls()
    try await SiriIndexer.deleteMemoryRepresentations(ids: (0..<201).map(String.init)) { kind, ids in
      await calls.append(kind, ids)
    }
    let values = await calls.values
    XCTAssertEqual(values.map(\.0), [.custom, .note, .custom, .note])
    XCTAssertEqual(values.map { $0.1.count }, [200, 200, 1, 1])
  }

  func testStartListeningRejectsPausedMeetingCapture() {
    XCTAssertThrowsError(try SiriListeningState.requireActive(isTranscribing: true, isAwaitingMeeting: true)) {
      XCTAssertEqual($0 as? SiriFailure, .capturePaused)
    }
    XCTAssertEqual(SiriFailure.capturePaused.message(for: "start_listening"), "Omi is paused. Open Omi to resume.")
  }

  func testRebuildPreparationFailurePreservesExistingIndex() async {
    guard #available(macOS 15.4, *) else { return }
    actor Writes {
      var count = 0
      func replace() { count += 1 }
    }
    let writes = Writes()
    do {
      try await SiriIndexer.shared.prepareThenReplace(
        prepare: { () async throws -> Int in throw URLError(.cannotOpenFile) },
        replace: { (_: Int) async throws in await writes.replace() })
      XCTFail("Expected the local read to fail")
    } catch {}
    let count = await writes.count
    XCTAssertEqual(count, 0)
  }

  func testRebuildRetryUsesBoundedBackoff() {
    guard #available(macOS 15.4, *) else { return }
    XCTAssertEqual(SiriIndexer.rebuildRetryDelay(attempt: 0), 5)
    XCTAssertEqual(SiriIndexer.rebuildRetryDelay(attempt: 1), 10)
    XCTAssertEqual(SiriIndexer.rebuildRetryDelay(attempt: 20), 300)
  }

  func testOpenTaskRechecksTheCurrentIndexedScope() {
    let now = Date()
    var task = ActionItemRecord(backendId: "open-task", backendSynced: true, description: "Task")
    XCTAssertTrue(SiriNavigator.taskIsOpenable(task, now: now))
    task.taskStatus = "cancelled"
    XCTAssertFalse(SiriNavigator.taskIsOpenable(task, now: now))
    task.taskStatus = "active"
    task.completed = true
    task.completedAt = now.addingTimeInterval(-SiriIndexScope.completedTaskAge - 1)
    XCTAssertFalse(SiriNavigator.taskIsOpenable(task, now: now))
    task.completed = false
    task.isLocked = true
    XCTAssertFalse(SiriNavigator.taskIsOpenable(task, now: now))
  }
  func testSpotlightIndexingStartsAtMacOS27() {
    guard #available(macOS 15.4, *) else { return }
    XCTAssertFalse(
      SiriIndexer.supportsSpotlightIndexing(
        OperatingSystemVersion(majorVersion: 15, minorVersion: 4, patchVersion: 0)))
    XCTAssertFalse(
      SiriIndexer.supportsSpotlightIndexing(
        OperatingSystemVersion(majorVersion: 26, minorVersion: 6, patchVersion: 0)))
    XCTAssertTrue(
      SiriIndexer.supportsSpotlightIndexing(
        OperatingSystemVersion(majorVersion: 27, minorVersion: 0, patchVersion: 0)))
  }

  func testSpotlightIndexIsIsolatedByBundleAndOwner() {
    guard #available(macOS 15.4, *) else { return }
    let production = SiriIndexer.indexName(bundleID: "com.omi.desktop", owner: "same-user")
    let beta = SiriIndexer.indexName(bundleID: "com.omi.desktop.beta", owner: "same-user")
    let named = SiriIndexer.indexName(bundleID: "com.omi.desktop.dev.siri-probe", owner: "same-user")
    XCTAssertEqual(Set([production, beta, named]).count, 3)
    XCTAssertNotEqual(production, SiriIndexer.indexName(bundleID: "com.omi.desktop", owner: "other-user"))
  }

  func testSyncIndexChangesAreBoundedAndSerializedPerAccount() async {
    actor Calls {
      var sizes: [Int] = []
      var inFlight = 0
      var peak = 0
      func run(_ ids: [String]) async {
        inFlight += 1
        peak = max(peak, inFlight)
        sizes.append(ids.count)
        await Task.yield()
        inFlight -= 1
      }
      func result() -> ([Int], Int) { (sizes, peak) }
    }
    let calls = Calls()
    let batcher = SiriIndexBatcher { _, _, ids in await calls.run(ids) }
    await batcher.enqueue(owner: "owner-a", kind: .memory, ids: (0..<1_000).map(String.init))
    await batcher.waitUntilIdle(owner: "owner-a")
    let (sizes, peak) = await calls.result()
    XCTAssertEqual(sizes.reduce(0, +), 1_000)
    XCTAssertLessThanOrEqual(sizes.count, 5)
    XCTAssertTrue(sizes.allSatisfy { $0 <= 200 })
    XCTAssertEqual(peak, 1)
  }

  private enum BackendStub: CaseIterable, Sendable {
    case auth, network, quota, rateLimited, server

    var failure: SiriFailure {
      switch self {
      case .auth: .auth
      case .network: .network
      case .quota: .quota
      case .rateLimited: .rateLimited
      case .server: .server
      }
    }

    var error: Error {
      switch self {
      case .auth: APIError.unauthorized
      case .network: URLError(.notConnectedToInternet)
      case .quota: APIError.httpError(statusCode: 402)
      case .rateLimited: APIError.httpError(statusCode: 429)
      case .server: APIError.httpError(statusCode: 503)
      }
    }

    func spokenMessage(for action: String) -> String {
      switch self {
      case .auth: "Open Omi and sign in first."
      case .network:
        action == "complete"
          ? "I couldn't reach Omi, so the task wasn't changed."
          : "I couldn't reach Omi, so nothing was saved."
      case .quota:
        action == "complete"
          ? "Your Omi limit has been reached, so the task wasn't changed."
          : "Your Omi limit has been reached, so nothing was saved."
      case .rateLimited: "Omi is receiving too many requests. Try again shortly."
      case .server:
        action == "complete"
          ? "Omi couldn't change the task right now."
          : "Omi couldn't save that right now."
      }
    }
  }

  private actor DeletionProbe {
    var deletedID: String?
    var deletedIDs: [String] = []
    func delete(_ id: String) { deletedID = id }
    func delete(_ ids: [String]) { deletedIDs = ids }
  }

  func testMemoryInputIsTrimmedWithoutRewritingItsWords() {
    XCTAssertEqual(SiriIntentService.normalizedMemory("  that I like fried rice  "), "I like fried rice")
    XCTAssertEqual(SiriIntentService.normalizedMemory("That Sam promised a call"), "Sam promised a call")
    XCTAssertEqual(SiriIntentService.normalizedMemory("that\twe should meet"), "that\twe should meet")
  }

  func testSiriQuestionCarrierIsRemovedWithoutRewritingItsWords() {
    XCTAssertEqual(SiriIntentService.normalizedQuestion("  Ask Omi about what I did today  "), "what I did today")
    XCTAssertEqual(SiriIntentService.normalizedQuestion("Ask Omi what did Sam promise?"), "what did Sam promise?")
    XCTAssertEqual(SiriIntentService.normalizedQuestion("Ask about my tasks"), "my tasks")
    XCTAssertEqual(SiriIntentService.normalizedQuestion("Ask what I did today"), "what I did today")
    XCTAssertEqual(SiriIntentService.normalizedQuestion("What did I do today?"), "What did I do today?")
  }

  func testClassicShortcutsUseTheCorrectExecutionProcess() {
    XCTAssertFalse(RememberIntent.openAppWhenRun)
    XCTAssertFalse(AskOmiIntent.openAppWhenRun)
    XCTAssertEqual(AskOmiIntent.authenticationPolicy, .requiresAuthentication)
    XCTAssertFalse(OpenOmiChatIntent.isDiscoverable)
    XCTAssertTrue(OpenOmiChatActionIntent.isDiscoverable)
    XCTAssertTrue(OpenOmiChatActionIntent.openAppWhenRun)
    XCTAssertTrue(AskOmiIntent.isDiscoverable)
    XCTAssertTrue(StartListeningIntent.openAppWhenRun)
    XCTAssertTrue(StopListeningIntent.openAppWhenRun)
    XCTAssertEqual(OmiAppShortcuts.appShortcuts.count, 5)
  }

  func testAttemptedAskContinuationNeverAutoSendsAgain() {
    if case .pending = SiriIntentService.attemptedAnswerResult(nil) {
      // A lost response must stay pending even when a writer has no answer.
    } else {
      XCTFail("An attempted send must not become an unsent draft")
    }
    let question = "What did I do today?"
    for result in [SiriAskResult.pending, .answered("answer")] {
      let continuation = AskOmiIntent.continuation(after: result, question: question, ownerID: "owner")
      XCTAssertNil(continuation.draft)
      XCTAssertFalse(
        OpenOmiChatIntent.shouldAutoSend(
          draft: continuation.draft, wasAttempted: continuation.draftWasAttempted))
    }
    let unsent = AskOmiIntent.continuation(after: .draft, question: question, ownerID: "owner")
    XCTAssertEqual(unsent.draft, question)
    XCTAssertTrue(OpenOmiChatIntent.shouldAutoSend(draft: unsent.draft, wasAttempted: unsent.draftWasAttempted))
    XCTAssertFalse(OpenOmiChatIntent.shouldAutoSend(draft: question, wasAttempted: true))
  }

  func testAskOmiFailureIsNeverSpokenAsAnAnswer() {
    XCTAssertEqual(SiriFailure.auth.message(for: "ask"), "Open Omi and sign in first.")
    XCTAssertEqual(
      SiriFailure.network.message(for: "ask"),
      "Omi couldn't finish the answer. Open Omi and ask in chat.")
    XCTAssertEqual(SiriFailure.unsupported.message(for: "ask"), "What would you like to ask Omi?")
  }

  /// Ask runs under the weaker companion-device `.requiresAuthentication` policy,
  /// so a remember phrase must never persist a memory from Ask; it is redirected
  /// to the strict local-device-authenticated Remember shortcut instead.
  func testAskOmiRememberPhrasesRedirectInsteadOfSaving() {
    XCTAssertNotNil(AskOmiIntent.rememberRedirectDialog(for: "Remember my passport is in the drawer"))
    XCTAssertNotNil(AskOmiIntent.rememberRedirectDialog(for: "to remember the gate code"))
    XCTAssertNotNil(AskOmiIntent.rememberRedirectDialog(for: "TO REMEMBER the wifi password"))
    XCTAssertNil(AskOmiIntent.rememberRedirectDialog(for: "What did I forget to remember today?"))
    XCTAssertNil(AskOmiIntent.rememberRedirectDialog(for: "remembering things is hard"))
    XCTAssertNil(AskOmiIntent.rememberRedirectDialog(for: "Do you remember our last chat?"))
    XCTAssertNil(AskOmiIntent.rememberRedirectDialog(for: ""))
  }

  func testBackendFailuresHaveTypedSpokenOutcomes() {
    let cases: [(Error, SiriFailure, String)] = [
      (APIError.unauthorized, .auth, "Open Omi and sign in first."),
      (APIError.httpError(statusCode: 402), .quota, "Your Omi limit has been reached, so nothing was saved."),
      (APIError.httpError(statusCode: 429), .rateLimited, "Omi is receiving too many requests. Try again shortly."),
      (APIError.httpError(statusCode: 503), .server, "Omi couldn't save that right now."),
      (APIError.invalidResponse, .server, "Omi couldn't save that right now."),
      (URLError(.notConnectedToInternet), .network, "I couldn't reach Omi, so nothing was saved."),
      (CancellationError(), .cancelled, "The action was cancelled."),
    ]
    for (error, expected, message) in cases {
      let result = SiriFailure.classify(error)
      XCTAssertEqual(result, expected)
      XCTAssertEqual(result.message(for: "remember"), message)
    }
    XCTAssertEqual(SiriFailure.network.message(for: "complete"), "I couldn't reach Omi, so the task wasn't changed.")
  }

  func testEmptyMemoryNeverAttemptsBackendWrite() async {
    do {
      _ = try await SiriIntentService.remember(
        "   ",
        create: { _ in
          throw APIError.invalidResponse
        })
      XCTFail("Empty memory must fail")
    } catch let error as SiriActionFailure {
      XCTAssertEqual(error, SiriActionFailure(action: "remember", failure: .unsupported))
    } catch {
      XCTFail("Unexpected failure: \(error)")
    }
  }

  func testRememberWriterFailureNeverClaimsSuccess() async {
    do {
      _ = try await SiriIntentService.remember(
        "that I like fried rice",
        create: { _ in
          throw APIError.httpError(statusCode: 503)
        })
      XCTFail("Failed write must throw")
    } catch let error as SiriActionFailure {
      XCTAssertEqual(error.action, "remember")
      XCTAssertEqual(error.failure, .server)
      XCTAssertEqual(error.errorDescription, "Omi couldn't save that right now.")
    } catch {
      XCTFail("Unexpected failure: \(error)")
    }
  }

  func testRememberIntentPerformPreservesActionSpecificBackendFailure() async {
    let intent = RememberIntent()
    intent.text = "that a meeting starts at nine"
    do {
      _ = try await SiriIntentService.$memoryWriter.withValue({ _ in
        throw APIError.httpError(statusCode: 503)
      }) {
        try await intent.perform()
      }
      XCTFail("Failed write must not return an intent success")
    } catch let error as SiriActionFailure {
      XCTAssertEqual(error, SiriActionFailure(action: "remember", failure: .server))
      XCTAssertEqual(error.errorDescription, "Omi couldn't save that right now.")
    } catch {
      XCTFail("Unexpected failure: \(error)")
    }
  }

  @available(macOS 15.4, *)
  func testMemoryEntityProjectsPersistedContentAndExpiry() {
    let expiry = Date(timeIntervalSince1970: 2_000_000_000)
    let record = MemoryRecord(
      backendId: "memory-synthetic", content: "A long synthetic memory for indexing",
      expiresAt: expiry)
    XCTAssertEqual(record.toServerMemory()?.expiresAt, expiry)
    let entity = MemoryEntity(record)
    XCTAssertEqual(entity.id, "memory-synthetic")
    XCTAssertEqual(entity.content, record.content)
    XCTAssertEqual(entity.name, record.content)
    XCTAssertEqual(entity.eligibilityCutoff, expiry)
  }

  func testLegacyNullLockStateKeepsExistingAppDisplaySemantics() {
    let memory = MemoryRecord(backendId: "legacy-memory", content: "Visible legacy memory", isLocked: nil)
    XCTAssertEqual(memory.toServerMemory()?.isLocked, false)
    let task = ActionItemRecord(backendId: "legacy-task", description: "Visible legacy task", isLocked: nil)
    XCTAssertEqual(task.toTaskActionItem().isLocked, false)
    let conversation = TranscriptionSessionRecord(
      startedAt: Date(), source: "desktop", backendId: "legacy-conversation",
      backendSynced: true, visibility: nil)
    XCTAssertEqual(conversation.toServerConversation(segments: [])?.visibility, "private")
  }

  @available(macOS 27, *)
  func testConversationAndTaskEntitiesProjectPersistedRows() {
    let started = Date(timeIntervalSince1970: 2_000_000_000)
    let conversation = TranscriptionSessionRecord(
      startedAt: started, source: "desktop", backendId: "conversation-synthetic",
      backendSynced: true, title: "Synthetic conversation", overview: "A synthetic overview",
      conversationStatus: .completed)
    let note = ConversationEntity(conversation)
    XCTAssertEqual(note.id, "conversation-synthetic")
    XCTAssertEqual(String(note.name.characters), "Synthetic conversation")
    XCTAssertEqual(note.content.map { String($0.characters) }, "A synthetic overview")
    XCTAssertEqual(note.creationDate, started)
    XCTAssertEqual(note.folder?.id, OmiFolderEntity.conversations.id)

    let completed = started.addingTimeInterval(3_600)
    let task = ActionItemRecord(
      backendId: "task-synthetic", backendSynced: true, description: "Synthetic task",
      completed: true, dueAt: started, completedAt: completed)
    let reminder = TaskEntity(task)
    XCTAssertEqual(reminder.id, "task-synthetic")
    XCTAssertEqual(reminder.title, "Synthetic task")
    XCTAssertTrue(reminder.isCompleted)
    XCTAssertEqual(reminder.dueDate?.year, Calendar.current.component(.year, from: started))
    XCTAssertEqual(reminder.completionDate, completed)
    XCTAssertEqual(reminder.list.id, OmiListEntity.omi.id)
  }

  func testIndexScopeExpiresMemoriesAndBoundsConversationsAndMemories() {
    let now = Date(timeIntervalSince1970: 2_000_000_000)
    XCTAssertFalse(
      SiriIndexScope.memory(
        backendId: "archived", deleted: false, dismissed: false,
        tier: MemoryLayer.archive.rawValue, expiresAt: nil, now: now))
    XCTAssertTrue(
      SiriIndexScope.memory(
        backendId: "m", deleted: false, dismissed: false, tier: MemoryLayer.longTerm.rawValue,
        expiresAt: now.addingTimeInterval(1), now: now))
    XCTAssertFalse(
      SiriIndexScope.memory(
        backendId: "m", deleted: false, dismissed: false, tier: MemoryLayer.longTerm.rawValue,
        expiresAt: now, now: now))
    XCTAssertFalse(
      SiriIndexScope.memory(
        backendId: nil, deleted: false, dismissed: false, tier: MemoryLayer.longTerm.rawValue,
        expiresAt: nil, now: now))
    XCTAssertFalse(
      SiriIndexScope.memory(
        backendId: "m", deleted: true, dismissed: false, tier: MemoryLayer.longTerm.rawValue,
        expiresAt: nil, now: now))
    XCTAssertEqual(
      SiriIndexScope.capped(
        Array(0...SiriIndexScope.conversationLimit),
        at: SiriIndexScope.conversationLimit
      ).count, 2_000)
    XCTAssertEqual(
      SiriIndexScope.capped(
        Array(0...SiriIndexScope.memoryLimit),
        at: SiriIndexScope.memoryLimit
      ).count, 5_000)
  }

  func testIndexScopeKeepsOpenAndOnlyRecentCompletedTasks() {
    let now = Date(timeIntervalSince1970: 2_000_000_000)
    let cutoff = now.addingTimeInterval(-SiriIndexScope.completedTaskAge)
    XCTAssertTrue(
      SiriIndexScope.task(
        backendId: "t", deleted: false, completed: false,
        completedAt: nil, now: now))
    XCTAssertFalse(
      SiriIndexScope.task(
        backendId: "t", deleted: false, completed: true,
        completedAt: cutoff, now: now))
    XCTAssertTrue(
      SiriIndexScope.task(
        backendId: "t", deleted: false, completed: true,
        completedAt: cutoff.addingTimeInterval(1), now: now))
    XCTAssertFalse(
      SiriIndexScope.task(
        backendId: "t", deleted: false, completed: true,
        completedAt: cutoff.addingTimeInterval(-1), now: now))
    XCTAssertFalse(
      SiriIndexScope.task(
        backendId: "t", deleted: false, completed: true,
        completedAt: nil, now: now))
    XCTAssertFalse(
      SiriIndexScope.task(
        backendId: "t", deleted: false, completed: false,
        completedAt: nil, taskStatus: "cancelled", now: now))
    XCTAssertFalse(
      SiriIndexScope.task(
        backendId: "t", deleted: false, completed: false,
        completedAt: nil, taskStatus: "superseded", now: now))
  }

  func testSiriEligibilityDecisionTable() {
    let now = Date(timeIntervalSince1970: 2_000_000_000)
    let baseConversation = TranscriptionSessionRecord(
      startedAt: now.addingTimeInterval(-100), source: "desktop", backendId: "conversation",
      backendSynced: true, conversationStatus: .completed)
    let conversationCases: [(String, (inout TranscriptionSessionRecord) -> Void, Bool)] = [
      ("eligible", { _ in }, true),
      ("empty id", { $0.backendId = "" }, false),
      ("unsynced", { $0.backendSynced = false }, false),
      ("deleted", { $0.deleted = true }, false),
      ("discarded", { $0.discarded = true }, false),
      ("processing", { $0.conversationStatus = .processing }, false),
      ("locked", { $0.isLocked = true }, false),
      ("hidden", { $0.visibility = "hidden" }, false),
      ("omitted visibility", { $0.visibility = nil }, true),
      ("aged", { $0.startedAt = now.addingTimeInterval(-SiriIndexScope.conversationAge - 1) }, false),
    ]
    for (name, change, expected) in conversationCases {
      var row = baseConversation
      change(&row)
      XCTAssertEqual(SiriIndexScope.conversation(row, now: now), expected, name)
    }

    let baseMemory = MemoryRecord(
      backendId: "memory", backendSynced: true, content: "Visible", tierIsExplicit: true)
    let memoryCases: [(String, (inout MemoryRecord) -> Void, Bool)] = [
      ("eligible", { _ in }, true),
      ("empty id", { $0.backendId = "" }, false),
      ("deleted", { $0.deleted = true }, false),
      ("archived", { $0.tier = MemoryLayer.archive.rawValue }, false),
      ("legacy omitted tier", { $0.tierIsExplicit = false }, true),
      ("short term", { $0.tier = MemoryLayer.shortTerm.rawValue }, true),
      ("long term", { $0.tier = MemoryLayer.longTerm.rawValue }, true),
      ("unknown tier", { $0.tier = "future_tier" }, false),
      ("expired", { $0.expiresAt = now.addingTimeInterval(-1) }, false),
      ("rejected", { $0.userReview = false }, false),
      ("dismissed", { $0.isDismissed = true }, false),
      ("hidden", { $0.visibility = "hidden" }, false),
      ("locked", { $0.isLocked = true }, false),
      ("omitted lock state", { $0.isLocked = nil }, true),
      ("ledger closed", { $0.ledgerMetadataJson = "{\"status\":\"superseded\"}" }, false),
      ("ledger superseded", { $0.ledgerMetadataJson = "{\"superseded_by\":\"new-memory\"}" }, false),
      ("ledger invalidated", { $0.ledgerMetadataJson = "{\"invalid_at\":\"2000-01-01T00:00:00Z\"}" }, false),
    ]
    for (name, change, expected) in memoryCases {
      var row = baseMemory
      change(&row)
      XCTAssertEqual(SiriIndexScope.memory(row, now: now), expected, name)
    }

    let baseTask = ActionItemRecord(backendId: "task", backendSynced: true, description: "Visible")
    let taskCases: [(String, (inout ActionItemRecord) -> Void, Bool)] = [
      ("eligible", { _ in }, true),
      ("empty id", { $0.backendId = "" }, false),
      ("deleted", { $0.deleted = true }, false),
      ("cancelled", { $0.taskStatus = "cancelled" }, false),
      ("unknown status", { $0.taskStatus = "processing" }, false),
      ("superseded", { $0.supersededBy = "replacement" }, false),
      ("locked", { $0.isLocked = true }, false),
      ("omitted lock state", { $0.isLocked = nil }, true),
      (
        "old completion",
        {
          $0.completed = true
          $0.completedAt = now.addingTimeInterval(-SiriIndexScope.completedTaskAge - 1)
        }, false
      ),
    ]
    for (name, change, expected) in taskCases {
      var row = baseTask
      change(&row)
      XCTAssertEqual(SiriIndexScope.task(row, now: now), expected, name)
    }
  }

  func testMemoryInvalidationSchedulesSpotlightRemovalWithoutExpiry() throws {
    guard #available(macOS 15.4, *) else { return }
    let invalidAt = Date(timeIntervalSince1970: 2_000_000_100)
    let formatter = ISO8601DateFormatter()
    formatter.formatOptions = [.withInternetDateTime]
    let record = MemoryRecord(
      backendId: "future-invalidation", backendSynced: true, content: "Current until invalidation",
      tierIsExplicit: true, ledgerMetadataJson: "{\"invalid_at\":\"\(formatter.string(from: invalidAt))\"}")
    XCTAssertNil(record.expiresAt)
    XCTAssertEqual(MemoryEntity(record).eligibilityCutoff, invalidAt)
  }

  func testMemoryEarlierCompatibilityExpiryWinsOverLedgerInvalidation() throws {
    guard #available(macOS 15.4, *) else { return }
    let expiry = Date(timeIntervalSince1970: 2_000_000_050)
    let invalidAt = Date(timeIntervalSince1970: 2_000_000_100)
    let formatter = ISO8601DateFormatter()
    formatter.formatOptions = [.withInternetDateTime]
    let record = MemoryRecord(
      backendId: "compat-expiry", backendSynced: true, content: "Expires first",
      expiresAt: expiry,
      ledgerMetadataJson: "{\"invalid_at\":\"\(formatter.string(from: invalidAt))\"}")
    XCTAssertEqual(MemoryEntity(record).eligibilityCutoff, expiry)
    XCTAssertFalse(SiriIndexScope.memory(record, now: expiry))
  }

  func testConversationCapCountsEligibleRowsOnly() {
    let now = Date(timeIntervalSince1970: 2_000_000_000)
    let hidden = (0..<SiriIndexScope.conversationLimit).map { index in
      TranscriptionSessionRecord(
        startedAt: now.addingTimeInterval(TimeInterval(-index)), source: "desktop",
        backendId: "hidden-\(index)", backendSynced: true,
        conversationStatus: .completed, visibility: "hidden")
    }
    let visible = TranscriptionSessionRecord(
      startedAt: now.addingTimeInterval(-2_001), source: "desktop",
      backendId: "eligible-after-cap", backendSynced: true,
      conversationStatus: .completed, visibility: "private")
    let rows = SiriIndexScope.eligibleConversations(hidden + [visible], now: now)
    XCTAssertEqual(rows.map(\.backendId), ["eligible-after-cap"])
  }

  func testSiriTemporalCutoffDecisionTable() {
    let now = Date(timeIntervalSince1970: 2_000_000_000)
    let cases: [(String, [Date], Date?)] = [
      ("conversation", [now.addingTimeInterval(2)], now.addingTimeInterval(2)),
      ("completed task", [now.addingTimeInterval(3)], now.addingTimeInterval(3)),
      ("memory", [now.addingTimeInterval(4)], now.addingTimeInterval(4)),
      (
        "earliest of all", [now.addingTimeInterval(4), now.addingTimeInterval(2), now.addingTimeInterval(3)],
        now.addingTimeInterval(2)
      ),
    ]
    for (name, dates, expected) in cases {
      XCTAssertEqual(SiriIndexScope.nextCutoff(dates), expected, name)
    }
  }

  func testListeningFailuresUseListeningDialogs() {
    XCTAssertEqual(SiriFailure.server.message(for: "start_listening"), "Omi couldn't start listening right now.")
    XCTAssertEqual(SiriFailure.server.message(for: "stop_listening"), "Omi couldn't stop listening right now.")
    XCTAssertEqual(SiriFailure.recordingOff.message(for: "start_listening"), "Turn on audio recording in Omi first.")
    XCTAssertEqual(SiriFailure.micDenied.message(for: "start_listening"), "Allow microphone access in Omi first.")
    XCTAssertEqual(SiriFailure.nothingToStop.message(for: "stop_listening"), "Omi isn't listening right now.")
  }

  func testOwnerTransitionWipesOldIndexBeforeAdoptingNewOwner() async {
    let probe = DeletionProbe()
    let owner = try? await SiriIndexOwnerFence.transition(from: "previous", to: "current") { id in
      await probe.delete(id)
    }
    XCTAssertEqual(owner, "current")
    let deletedID = await probe.deletedID
    XCTAssertEqual(deletedID, "previous")

    do {
      _ = try await SiriIndexOwnerFence.transition(from: "previous", to: "current") { _ in
        throw URLError(.notConnectedToInternet)
      }
      XCTFail("A failed wipe must prevent owner adoption")
    } catch {
      XCTAssertTrue(error is URLError)
    }
  }

  @MainActor
  func testAnAccountChangeWaitsForTheSystemOnlyBriefly() async {
    let system = AsyncStream.makeStream(of: Void.self)
    let ended = expectation(description: "the work goes on to its end")
    let finished = await SiriIndexLifecycle.wait(atMost: .milliseconds(20)) {
      for await _ in system.stream {}
      ended.fulfill()
    }
    XCTAssertFalse(finished)
    system.continuation.finish()
    await fulfillment(of: [ended], timeout: 10)

    let quick = await SiriIndexLifecycle.wait(atMost: .seconds(60)) {}
    XCTAssertTrue(quick)
  }

  func testFailedSpotlightWipePersistsPendingOwnerAndBlocksReindexUntilRetry() async throws {
    actor DeletedOwners {
      var values: [String] = []
      func append(_ owner: String) { values.append(owner) }
    }
    let suite = "com.omi.siri.wipe-test.\(UUID().uuidString)"
    let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
    defer { defaults.removePersistentDomain(forName: suite) }
    let journal = SiriIndexWipeJournal(defaults: defaults, key: "pending")
    do {
      try await journal.delete(owner: "old-owner") { _ in throw URLError(.notConnectedToInternet) }
      XCTFail("Expected deletion failure")
    } catch { XCTAssertTrue(error is URLError) }
    XCTAssertEqual(journal.pendingOwners, ["old-owner"])
    XCTAssertFalse(journal.canIndex)
    let resumed = SiriIndexWipeJournal(defaults: defaults, key: "pending")
    let deleted = DeletedOwners()
    try await resumed.retry { owner in await deleted.append(owner) }
    let deletedValues = await deleted.values
    XCTAssertEqual(deletedValues, ["old-owner"])
    XCTAssertTrue(resumed.pendingOwners.isEmpty)
    XCTAssertTrue(resumed.canIndex)
  }

  func testCompleteTaskNetworkFailureSaysTaskWasNotChanged() async {
    do {
      _ = try await SiriIntentService.completeTask(
        id: "fake-backend-id",
        update: { _ in
          throw URLError(.notConnectedToInternet)
        })
      XCTFail("Failed write must throw")
    } catch let error as SiriActionFailure {
      XCTAssertEqual(error.action, "complete")
      XCTAssertEqual(error.failure, .network)
      XCTAssertEqual(error.errorDescription, "I couldn't reach Omi, so the task wasn't changed.")
    } catch {
      XCTFail("Unexpected failure: \(error)")
    }
  }

  func testCreateTaskQuotaFailureSaysNothingWasSaved() async {
    do {
      _ = try await SiriIntentService.createTask(
        title: " Dentist ", dueDate: nil,
        create: { _, _ in
          throw APIError.httpError(statusCode: 402)
        })
      XCTFail("Failed write must throw")
    } catch let error as SiriActionFailure {
      XCTAssertEqual(error.action, "create")
      XCTAssertEqual(error.failure, .quota)
      XCTAssertEqual(error.errorDescription, "Your Omi limit has been reached, so nothing was saved.")
    } catch {
      XCTFail("Unexpected failure: \(error)")
    }
  }

  @available(macOS 27, *)
  func testCompleteTaskIntentPerformSpeaksEveryBackendFailure() async {
    for stub in BackendStub.allCases {
      let intent = OmiCompleteTaskIntent()
      intent.target = TaskEntity(donationID: "synthetic-task")
      intent.isCompleted = true
      do {
        _ = try await SiriIntentService.$taskCompletionWriter.withValue({ _ in throw stub.error }) {
          try await intent.perform()
        }
        XCTFail("\(stub) must not complete the task")
      } catch let error as SiriActionFailure {
        XCTAssertEqual(error.failure, stub.failure)
        XCTAssertEqual(error.action, "complete")
        XCTAssertEqual(error.errorDescription, stub.spokenMessage(for: "complete"))
      } catch { XCTFail("Unexpected \(stub) failure: \(error)") }
    }
  }

  @available(macOS 27, *)
  func testCreateTaskIntentPerformSpeaksEveryBackendFailure() async {
    for stub in BackendStub.allCases {
      let intent = OmiCreateTaskIntent()
      intent.title = "Synthetic task"
      do {
        _ = try await SiriIntentService.$taskCreationWriter.withValue({ _, _ in throw stub.error }) {
          try await intent.perform()
        }
        XCTFail("\(stub) must not create a task")
      } catch let error as SiriActionFailure {
        XCTAssertEqual(error.failure, stub.failure)
        XCTAssertEqual(error.action, "create")
        XCTAssertEqual(error.errorDescription, stub.spokenMessage(for: "create"))
      } catch { XCTFail("Unexpected \(stub) failure: \(error)") }
    }
  }

  @available(macOS 27, *)
  func testCreateNoteRejectsOtherFolderBeforeWriting() async {
    let intent = OmiCreateNoteIntent()
    intent.name = "Private text"
    intent.folder = .conversations
    do {
      _ = try await SiriIntentService.$memoryWriter.withValue({ _ in
        XCTFail("A note outside Memories must not be written")
        throw APIError.invalidResponse
      }) { try await intent.perform() }
      XCTFail("The folder must be rejected")
    } catch let error as SiriActionFailure {
      XCTAssertEqual(error.errorDescription, "Omi can only save note text to Memories.")
    } catch { XCTFail("Unexpected error: \(error)") }
  }

  @available(macOS 27, *)
  func testCreateTaskRejectsUnsupportedFieldsBeforeWriting() async {
    let variants: [(inout OmiCreateTaskIntent) -> Void] = [
      { $0.note = AttributedString("Keep this note") },
      { $0.tags = ["urgent"] },
      { $0.isFlagged = true },
      { $0.urls = [URL(string: "https://example.invalid")!] },
    ]
    for mutate in variants {
      var intent = OmiCreateTaskIntent()
      intent.title = "Private task"
      mutate(&intent)
      do {
        _ = try await SiriIntentService.$taskCreationWriter.withValue({ _, _ in
          XCTFail("Unsupported task fields must not be written")
          throw APIError.invalidResponse
        }) { try await intent.perform() }
        XCTFail("Unsupported task field must be rejected")
      } catch let error as SiriActionFailure {
        XCTAssertEqual(error.errorDescription, "Omi can only create tasks with a title, due date, and the Omi list.")
      } catch { XCTFail("Unexpected error: \(error)") }
    }
  }

  func testMemoryDeleteAwaitsSpotlightOperation() async {
    let probe = DeletionProbe()
    let succeeded = await SiriIndexHooks.memoryDeleted(
      "fake-backend-id",
      using: { id in
        await probe.delete(id)
      })
    XCTAssertTrue(succeeded)
    let deletedID = await probe.deletedID
    XCTAssertEqual(deletedID, "fake-backend-id")

    let failed = await SiriIndexHooks.memoryDeleted(
      "fake-backend-id",
      using: { _ in
        throw URLError(.notConnectedToInternet)
      })
    XCTAssertFalse(failed)
  }

  func testMemoryExpirySweepDeletesExactlyDueIdsBeforeReturning() async throws {
    let now = Date(timeIntervalSince1970: 2_000_000_000)
    let indexed = [
      "already-expired": now.addingTimeInterval(-1),
      "expires-now": now,
      "later": now.addingTimeInterval(30),
    ]
    XCTAssertEqual(SiriMemoryExpirySweep.nextExpiry(indexed), now.addingTimeInterval(-1))
    let probe = DeletionProbe()
    let deleted = try await SiriMemoryExpirySweep.deleteDue(indexed, now: now) { ids in
      await probe.delete(ids)
    }
    XCTAssertEqual(deleted, ["already-expired", "expires-now"])
    let observed = await probe.deletedIDs
    XCTAssertEqual(observed, deleted)

    do {
      _ = try await SiriMemoryExpirySweep.deleteDue(indexed, now: now) { _ in
        throw URLError(.notConnectedToInternet)
      }
      XCTFail("Failed Spotlight deletion must remain eligible for retry")
    } catch { XCTAssertTrue(error is URLError) }
  }
}

// MARK: - The index follows the signed-in account, also when the system answers late

/// Stands in for the system: every deletion waits until the test answers it.
private actor IndexDeletions {
  private(set) var requested: [String] = []
  private var isOpen = false
  private var waiters: [CheckedContinuation<Void, Never>] = []
  private var requestWaiters: [CheckedContinuation<Void, Never>] = []

  func delete(_ owner: String) async {
    requested.append(owner)
    for waiter in requestWaiters { waiter.resume() }
    requestWaiters = []
    if !isOpen { await withCheckedContinuation { waiters.append($0) } }
  }

  func waitForRequest() async {
    if requested.isEmpty { await withCheckedContinuation { requestWaiters.append($0) } }
  }

  func confirm() {
    isOpen = true
    for waiter in waiters { waiter.resume() }
    waiters = []
  }
}

/// Two made-up accounts with settings of their own. Both are gone when the test ends.
@MainActor
private final class TwoSiriAccounts {
  let first = "siri-owner-a-\(UUID().uuidString)"
  let second = "siri-owner-b-\(UUID().uuidString)"
  let ownerKey = "siriIndexedOwnerID"
  private let fixture = RuntimeOwnerAuthorityTestFixture()
  private let suite = "com.omi.siri.owner-test.\(UUID().uuidString)"

  init(_ test: XCTestCase) {
    test.addTeardownBlock { @MainActor in await self.remove() }
  }

  var indexedOwner: String? {
    get { UserDefaults(suiteName: suite)?.string(forKey: ownerKey) }
    set { UserDefaults(suiteName: suite)?.set(newValue, forKey: ownerKey) }
  }

  func signIn(_ owner: String?) async { await fixture.establish(authOwnerID: owner) }

  @available(macOS 15.4, *)
  func makeIndexer(_ deletion: @escaping @Sendable (String) async throws -> Void) -> SiriIndexer {
    guard let defaults = UserDefaults(suiteName: suite) else { preconditionFailure("a suite of its own always opens") }
    return SiriIndexer(defaults: defaults, deleteIndex: deletion)
  }

  private func remove() async {
    UserDefaults(suiteName: suite)?.removePersistentDomain(forName: suite)
    await RewindDatabase.shared.close()
    await fixture.restore()
    RuntimeOwnerAuthorityTestFixture.clearAccountSettings()
    RewindDatabase.currentUserId = nil
    for owner in [first, second] {
      try? FileManager.default.removeItem(at: RewindStorageTestIsolation.userDirectory(for: owner))
    }
  }
}

@MainActor
extension SiriIntentServiceTests {
  func testAnUnfinishedDeletionIsRepeatedAtEachLaunchUntilTheSystemConfirmsIt() async throws {
    guard #available(macOS 15.4, *) else { throw XCTSkip("needs the system index") }
    let accounts = TwoSiriAccounts(self)
    accounts.indexedOwner = accounts.first
    await accounts.signIn(nil)

    let unanswered = IndexDeletions()
    let signedOut = accounts.makeIndexer { await unanswered.delete($0) }
    let running = Task { try await signedOut.wipe() }
    await unanswered.waitForRequest()

    let refused = IndexDeletions()
    await refused.confirm()
    let secondLaunch = accounts.makeIndexer {
      await refused.delete($0)
      throw CocoaError(.fileWriteUnknown)
    }
    do {
      try await secondLaunch.preferenceOrOwnerChanged()
      XCTFail("a refused deletion must stay due")
    } catch { XCTAssertTrue(error is CocoaError) }

    let confirmed = IndexDeletions()
    await confirmed.confirm()
    try await accounts.makeIndexer { await confirmed.delete($0) }.preferenceOrOwnerChanged()

    let idle = IndexDeletions()
    await idle.confirm()
    try await accounts.makeIndexer { await idle.delete($0) }.preferenceOrOwnerChanged()

    let requests = await [unanswered.requested, refused.requested, confirmed.requested, idle.requested]
    XCTAssertEqual(requests, [[accounts.first], [accounts.first], [accounts.first], []])
    await unanswered.confirm()
    try await running.value
  }

  func testTheNextAccountWaitsForTheDeletionAndKeepsItsOwnIndex() async throws {
    guard #available(macOS 27, *) else { throw XCTSkip("needs the system index") }
    let accounts = TwoSiriAccounts(self)
    accounts.indexedOwner = accounts.first
    await accounts.signIn(accounts.first)
    let system = IndexDeletions()
    let indexer = accounts.makeIndexer { await system.delete($0) }
    let wipe = Task { try await indexer.wipe() }
    await system.waitForRequest()

    await accounts.signIn(accounts.second)
    // An operation for nobody passes the same entrance and touches nothing.
    let next = Task { try await indexer.reindexTasks(ids: ["none"], expectedOwner: "nobody") }
    await waitForQueue(of: indexer, count: 1)
    XCTAssertNotEqual(accounts.indexedOwner, accounts.second)

    // Asked for by the first account, but only gets its turn after the next one took over.
    let late = Task { try await indexer.wipe() }
    await waitForQueue(of: indexer, count: 2)

    await system.confirm()
    try await wipe.value
    try await next.value
    try await late.value
    let deleted = await system.requested
    XCTAssertEqual(deleted, [accounts.first])
    XCTAssertEqual(accounts.indexedOwner, accounts.second)
  }

  func testADeleteDoesNotWaitForTheIndexOfAnotherAccount() async throws {
    guard #available(macOS 27, *) else { throw XCTSkip("needs the system index") }
    let accounts = TwoSiriAccounts(self)
    accounts.indexedOwner = accounts.first
    await accounts.signIn(accounts.first)
    let system = IndexDeletions()
    let indexer = accounts.makeIndexer { await system.delete($0) }
    let wipe = Task { try await indexer.wipe() }
    await system.waitForRequest()

    await accounts.signIn(accounts.second)
    let owner = accounts.second
    let deleted = expectation(description: "the deletes returned")
    let deletes = Task {
      try await indexer.deleteTask(id: "task", expectedOwner: owner)
      try await indexer.deleteTasks(ids: ["task"], expectedOwner: owner)
      try await indexer.deleteMemory(id: "memory", expectedOwner: owner)
      try await indexer.deleteMemories(ids: ["memory"], expectedOwner: owner)
      try await indexer.deleteConversation(id: "conversation", expectedOwner: owner)
      try await indexer.deleteConversations(ids: ["conversation"], expectedOwner: owner)
      deleted.fulfill()
    }
    await fulfillment(of: [deleted], timeout: 10)
    XCTAssertEqual(accounts.indexedOwner, accounts.first, "the first account's index is still being deleted")

    await system.confirm()
    try await wipe.value
    try await deletes.value
  }

  func testADeleteGivesARefusedDeletionItsNextTry() async throws {
    guard #available(macOS 27, *) else { throw XCTSkip("needs the system index") }
    let accounts = TwoSiriAccounts(self)
    accounts.indexedOwner = accounts.first
    await accounts.signIn(accounts.second)
    let repeated = expectation(description: "the deletion was asked for again")
    let refusals = IndexDeletions()
    await refusals.confirm()
    let indexer = accounts.makeIndexer {
      await refusals.delete($0)
      if await refusals.requested.count == 1 { throw CocoaError(.fileWriteUnknown) }
      repeated.fulfill()
    }
    do {
      try await indexer.reindexTasks(ids: ["none"], expectedOwner: "nobody")
      XCTFail("the first deletion is refused")
    } catch { XCTAssertTrue(error is CocoaError) }

    try await indexer.deleteTask(id: "task", expectedOwner: accounts.second)
    await fulfillment(of: [repeated], timeout: 10)
    // Waits for the repeated try to end.
    try await indexer.reindexTasks(ids: ["none"], expectedOwner: "nobody")
    let requested = await refusals.requested
    XCTAssertEqual(requested, [accounts.first, accounts.first])
  }

  func testNothingIsDonatedUntilTheEarlierDonationsAreGone() async throws {
    guard #available(macOS 27, *) else { throw XCTSkip("needs the system donations") }
    let defaults = UserDefaults.standard
    let original = [SiriDonations.wipeDueKey, SiriIntegrationSettings.key].map { ($0, defaults.object(forKey: $0)) }
    // omi-test-quality: shared-defaults -- integration: donations keep their mark in standard defaults
    addTeardownBlock { @MainActor in for (key, value) in original { UserDefaults.standard.set(value, forKey: key) } }
    defaults.removeObject(forKey: SiriDonations.wipeDueKey)
    defaults.set(true, forKey: SiriIntegrationSettings.key)
    let accounts = TwoSiriAccounts(self)
    await accounts.signIn(accounts.second)
    XCTAssertTrue(SiriDonations.eligible("task"))

    // One donation is on its way and one is waiting behind it when the wipe starts.
    let donations = IndexDeletions()
    SiriDonations.donate { await donations.delete("sent") }
    SiriDonations.donate { await donations.delete("held back") }
    await donations.waitForRequest()
    let system = IndexDeletions()
    let first = Task {
      await SiriDonations.wipe(waitingForDonation: .seconds(3600)) { await system.delete("\($0)") }
    }
    let end = ContinuousClock.now + .seconds(60)
    while SiriDonations.eligible("task"), ContinuousClock.now < end { await Task.yield() }
    let early = await system.requested
    XCTAssertEqual(early, [], "the wipe waits for the donation that was asked for before it")
    await donations.confirm()
    await system.waitForRequest()
    let sent = await donations.requested
    XCTAssertEqual(sent, ["sent"])

    // The first wipe ends while the next one is waiting for its turn: still nothing.
    let refused = Task { await SiriDonations.wipe { _ in throw CocoaError(.fileWriteUnknown) } }
    await system.confirm()
    await first.value
    await refused.value
    let requested = await system.requested
    XCTAssertEqual(requested.count, 3)
    XCTAssertFalse(SiriDonations.eligible("task"), "a refused wipe stays due")

    await SiriDonations.finishWipe { _ in }
    XCTAssertTrue(SiriDonations.eligible("task"))
    await SiriDonations.finishWipe { _ in XCTFail("nothing is due any more") }
  }

  func testADonationWithoutAnAnswerDoesNotHoldUpTheWipe() async throws {
    guard #available(macOS 27, *) else { throw XCTSkip("needs the system donations") }
    let defaults = UserDefaults.standard
    let original = [SiriDonations.wipeDueKey, SiriIntegrationSettings.key].map { ($0, defaults.object(forKey: $0)) }
    // omi-test-quality: shared-defaults -- integration: donations keep their mark in standard defaults
    addTeardownBlock { @MainActor in for (key, value) in original { UserDefaults.standard.set(value, forKey: key) } }
    defaults.removeObject(forKey: SiriDonations.wipeDueKey)
    defaults.set(true, forKey: SiriIntegrationSettings.key)
    let accounts = TwoSiriAccounts(self)
    await accounts.signIn(accounts.second)

    let donations = IndexDeletions()
    SiriDonations.donate { await donations.delete("sent") }
    await donations.waitForRequest()
    var deleted = 0
    await SiriDonations.wipe(waitingForDonation: .milliseconds(20)) { _ in deleted += 1 }
    XCTAssertEqual(deleted, 3)
    XCTAssertFalse(SiriDonations.eligible("task"), "the donation may still arrive")

    await donations.confirm()
    await SiriDonations.finishWipe { _ in deleted += 1 }
    XCTAssertEqual(deleted, 6)
    XCTAssertTrue(SiriDonations.eligible("task"))
  }

  func testAnOperationAddsNothingAfterItsSessionEnded() async throws {
    guard #available(macOS 15.4, *) else { throw XCTSkip("needs the system index") }
    let accounts = TwoSiriAccounts(self)
    await accounts.signIn(accounts.first)
    let session = try XCTUnwrap(RuntimeOwnerIdentity.captureAuthorizationSnapshot())
    let written = AsyncStream.makeStream(of: Int.self)
    do {
      try await SiriIndexer.add(Array(0..<450), for: session) { chunk in
        written.continuation.yield(chunk.count)
        RuntimeOwnerAuthorizationAuthority.shared.beginTransition()
      }
      XCTFail("the operation must end with its session")
    } catch { XCTAssertTrue(error is CancellationError) }
    written.continuation.finish()
    var chunks: [Int] = []
    for await count in written.stream { chunks.append(count) }
    XCTAssertEqual(chunks, [200])
  }

  func testAResultOpensOnlyInItsOwnAccount() async throws {
    guard #available(macOS 27, *) else { throw XCTSkip("needs the system index") }
    let accounts = TwoSiriAccounts(self)
    try await changeOwner(to: accounts.first)
    let queue = await RewindDatabase.shared.getDatabaseQueue()
    try await XCTUnwrap(queue).write { database in
      try TranscriptionSessionRecord(
        startedAt: Date(), source: "desktop", backendId: "conversation-a", backendSynced: true,
        title: "Synthetic conversation", overview: "A synthetic overview", conversationStatus: .completed
      ).insert(database)
      try MemoryRecord(
        backendId: "memory-a", backendSynced: true, content: "A synthetic memory", createdAt: Date()
      ).insert(database)
      try ActionItemRecord(backendId: "task-a", backendSynced: true, description: "Synthetic task").insert(database)
    }
    let own = try await found()
    XCTAssertEqual(own, ["conversation-a", "memory-a", "memory-a", "task-a"])

    for owner in [nil, accounts.second] {
      try await changeOwner(to: owner)
      let other = try await found()
      XCTAssertEqual(other, [], "signed in: \(owner != nil)")
      let conversation = OmiOpenIntent()
      conversation.target = ConversationEntity(donationID: "conversation-a")
      await assertRefused { _ = try await conversation.perform() }
      let memory = OmiOpenMemoryIntent()
      memory.target = MemoryEntity(donationID: "memory-a")
      await assertRefused { _ = try await memory.perform() }
      let task = OmiOpenTaskIntent()
      task.target = TaskEntity(donationID: "task-a")
      await assertRefused { _ = try await task.perform() }
    }

    try await changeOwner(to: accounts.first)
    let again = try await found()
    XCTAssertEqual(again, own)
  }

  /// Until this many operations wait for a running deletion.
  @available(macOS 15.4, *)
  private func waitForQueue(of indexer: SiriIndexer, count: Int) async {
    let end = ContinuousClock.now + .seconds(60)
    while await indexer.transitionWaiters.count < count {
      guard ContinuousClock.now < end else { return XCTFail("an operation never joined the queue") }
      await Task.yield()
    }
  }

  @available(macOS 27, *)
  private func found() async throws -> [String] {
    let ids = ["conversation-a", "memory-a", "task-a"]
    // A memory is listed twice: as itself and as a note.
    let notes = try await ConversationEntityQuery().entities(for: ids).map(\.id)
    let memories = try await MemoryEntityQuery().entities(for: ids).map(\.id)
    let tasks = try await TaskEntityQuery().entities(for: ids).map(\.id)
    return (notes + memories + tasks).sorted()
  }

  private func assertRefused(_ open: () async throws -> Void, line: UInt = #line) async {
    do {
      try await open()
      XCTFail("a result of another account must not open", line: line)
    } catch {
      XCTAssertEqual((error as? SiriActionFailure)?.failure, .unsupported, line: line)
    }
  }

  private func changeOwner(to ownerID: String?) async throws {
    try await RuntimeOwnerIdentity.performEffectiveOwnerTransition(
      plannedNextOwner: { _, _ in ownerID },
      quiesceVoice: { _, _ in }, revokeKernelOwner: { _, _ in }
    ) { defaults in
      if let ownerID {
        defaults.set(ownerID, forKey: .authUserId)
      } else {
        defaults.removeObject(forKey: .authUserId)
      }
    }
    if ownerID != nil { try await RewindDatabase.shared.initialize() }
  }
}
