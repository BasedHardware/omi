import XCTest

@testable import Omi_Computer

@MainActor
final class ConnectorImportOperationsTests: XCTestCase {
  private func outcome(
    hasReadableUserFileTarget: Bool = true,
    didCompleteSuccessfully: Bool = true,
    indexedFileCount: Int = 0,
    deniedUserFolders: [String] = []
  ) -> ChatToolExecutor.LocalFileScanOutcome {
    ChatToolExecutor.LocalFileScanOutcome(
      hasReadableUserFileTarget: hasReadableUserFileTarget,
      didCompleteSuccessfully: didCompleteSuccessfully,
      indexedFileCount: indexedFileCount,
      deniedUserFolders: deniedUserFolders,
      summaryText: "# File Scan Results — agent-facing markdown that must never surface in the UI"
    )
  }

  func testStatusLineWithoutNewItems() {
    let line = ConnectorImportOperations.localFilesStatusLine(
      indexedCount: 12, newItems: 0, deniedFolders: [])
    XCTAssertEqual(line, "Indexed 12 files.")
  }

  func testStatusLineWithNewItemsAndGroupedFormatting() {
    let line = ConnectorImportOperations.localFilesStatusLine(
      indexedCount: 1849, newItems: 37, deniedFolders: [])
    XCTAssertEqual(line, "Indexed \(1849.formatted()) files (+37 new).")
  }

  func testStatusLineMentionsDeniedFoldersWithoutTildePrefix() {
    let line = ConnectorImportOperations.localFilesStatusLine(
      indexedCount: 12, newItems: 3, deniedFolders: ["~/Downloads", "~/Documents"])
    XCTAssertEqual(
      line,
      "Indexed 12 files (+3 new). Some folders weren't scanned (Downloads, Documents) — grant access and reindex."
    )
  }

  func testFailureLineForIncompleteScan() {
    let line = ConnectorImportOperations.localFilesFailureLine(
      for: outcome(didCompleteSuccessfully: false))
    XCTAssertEqual(line, "Indexing couldn't complete. Try again.")
  }

  func testFailureLineForNoAccessListsDeniedFolders() {
    let line = ConnectorImportOperations.localFilesFailureLine(
      for: outcome(
        hasReadableUserFileTarget: false, deniedUserFolders: ["~/Downloads", "~/Desktop"]))
    XCTAssertEqual(
      line,
      "Omi couldn't access your folders (Downloads, Desktop). Click Allow on the macOS permission dialogs, then reindex."
    )
  }

  func testFailureLineForNoAccessWithoutFolderList() {
    let line = ConnectorImportOperations.localFilesFailureLine(
      for: outcome(hasReadableUserFileTarget: false))
    XCTAssertEqual(
      line,
      "Omi couldn't access your folders. Click Allow on the macOS permission dialogs, then reindex."
    )
  }

  func testMemoryLogImportedMapsToSuccessWithCounts() {
    let outcome = ConnectorImportOperations.memoryLogOutcome(
      .imported(memories: 14, failed: 0, profileSummary: "profile"), source: .claude)
    guard case .success(let result, let message) = outcome else {
      return XCTFail("expected success, got \(outcome)")
    }
    XCTAssertEqual(result.memoryCount, 14)
    XCTAssertEqual(result.newItems, 14)
    XCTAssertEqual(message, "Imported 14 memories from Claude.")
  }

  func testMemoryLogPartialSaveReportsRetryableCount() {
    let outcome = ConnectorImportOperations.memoryLogOutcome(
      .imported(memories: 7, failed: 3, profileSummary: "profile"), source: .chatgpt)
    guard case .success(let result, let message) = outcome else {
      return XCTFail("expected success, got \(outcome)")
    }
    XCTAssertEqual(result.memoryCount, 7)
    XCTAssertEqual(message, "Imported 7 memories from ChatGPT; 3 couldn't be saved. Import again to retry them.")
  }

  func testMemoryLogNoDurableMemoriesGuidesPasteFix() {
    let outcome = ConnectorImportOperations.memoryLogOutcome(.noDurableMemories, source: .chatgpt)
    guard case .failure(let message, failureClass: _) = outcome else {
      return XCTFail("expected failure, got \(outcome)")
    }
    XCTAssertEqual(
      message,
      "No durable memories found in that text. Make sure you pasted ChatGPT's full response, then import again."
    )
  }

  func testMemoryLogFailedGuidesRetry() {
    let outcome = ConnectorImportOperations.memoryLogOutcome(.failed(.network), source: .claude)
    guard case .failure(let message, failureClass: let failureClass) = outcome else {
      return XCTFail("expected failure, got \(outcome)")
    }
    XCTAssertEqual(message, "Omi couldn't reach the memory service. Check your connection, then try again.")
    XCTAssertEqual(failureClass, .network)
  }

  func testMemoryLogServerFailureKeepsDistinctTelemetryClass() {
    let outcome = ConnectorImportOperations.memoryLogOutcome(.failed(.server), source: .chatgpt)
    guard case .failure(_, failureClass: let failureClass) = outcome else {
      return XCTFail("expected failure, got \(outcome)")
    }
    XCTAssertEqual(failureClass, .server)
  }

  func testSourceImportWhereEveryMemorySaveFailedIsAFailure() {
    let result = ConnectorImportOperations.sourceImportOutcome(
      sourceCount: 42, rawImport: (saved: 0, failed: 42), synthesizedMemories: 0,
      readVerb: "Imported", sourceNoun: "emails")
    guard case .failure(let message, let failureClass) = result else {
      return XCTFail("all saves failing must not report success: \(result)")
    }
    XCTAssertEqual(
      message, "Read 42 emails, but Omi couldn't save any memories. Check your connection, then try again.")
    XCTAssertEqual(failureClass, .unknown)
  }

  func testSourceImportKeepsSuccessForPartialSavesEmptySourcesAndSynthesisOnly() {
    let cases: [(Int, (saved: Int, failed: Int), Int, Int)] = [
      (10, (saved: 3, failed: 7), 0, 3),  // partial raw save
      (10, (saved: 0, failed: 10), 2, 2),  // synthesis still saved memories
      (0, (saved: 0, failed: 0), 0, 0),  // nothing to import
      (5, (saved: 0, failed: 0), 0, 0),  // nothing attempted, nothing failed
    ]
    for (sourceCount, rawImport, synthesized, expectedMemories) in cases {
      let result = ConnectorImportOperations.sourceImportOutcome(
        sourceCount: sourceCount, rawImport: rawImport, synthesizedMemories: synthesized,
        readVerb: "Read", sourceNoun: "calendar events")
      guard case .success(let sync, let message) = result else {
        XCTFail("expected success for \(sourceCount)/\(rawImport)/\(synthesized): \(result)")
        continue
      }
      XCTAssertEqual(sync.memoryCount, expectedMemories)
      XCTAssertEqual(sync.sourceCount, sourceCount)
      XCTAssertEqual(
        message,
        "Read \(sourceCount.formatted()) calendar events and saved \(expectedMemories.formatted()) memories.")
    }
  }

  func testCalendarDisconnectSuccessExplainsThatImportedMemoriesRemain() async {
    let outcome = await ConnectorImportOperations.disconnectCalendar {}

    guard case .success(let result, let message) = outcome else {
      return XCTFail("expected success, got \(outcome)")
    }
    XCTAssertNil(result.sourceCount)
    XCTAssertNil(result.memoryCount)
    XCTAssertEqual(message, "Google Calendar disconnected. Imported memories remain in Omi.")
  }

  func testCalendarDisconnectTreatsMissingGrantAsAlreadyDisconnected() async {
    let outcome = await ConnectorImportOperations.disconnectCalendar {
      throw APIError.httpError(statusCode: 404, detail: "Integration not found")
    }

    guard case .success(_, let message) = outcome else {
      return XCTFail("expected idempotent success, got \(outcome)")
    }
    XCTAssertEqual(message, "Google Calendar disconnected. Imported memories remain in Omi.")
  }

  func testCalendarDisconnectFailureProvidesRetryableCopy() async {
    let outcome = await ConnectorImportOperations.disconnectCalendar {
      throw APIError.httpError(statusCode: 503, detail: "sensitive backend detail")
    }

    guard case .failure(let message, failureClass: let failureClass) = outcome else {
      return XCTFail("expected failure, got \(outcome)")
    }
    XCTAssertEqual(message, "Couldn't disconnect Google Calendar. Check your connection and try again.")
    XCTAssertEqual(failureClass, .server)
    XCTAssertFalse(message.contains("sensitive"))
  }

  func testCompletedXImportWithZeroPostsDoesNotSayStillRunning() {
    let message = ConnectorImportOperations.xImportCompletionMessage(
      handle: "omi",
      posts: 0,
      memories: 0,
      importCompleted: true
    )

    XCTAssertEqual(message, "Connected to X as @omi. No posts or bookmarks were ready to import.")
  }

  func testIncompleteXImportWithZeroPostsStillShowsRunningFallback() {
    let message = ConnectorImportOperations.xImportCompletionMessage(
      handle: "omi",
      posts: 0,
      memories: 0,
      importCompleted: false
    )

    XCTAssertEqual(message, "Connected to X as @omi. Import is still running; check back shortly.")
  }

  func testCompletedXImportWithPostsIncludesHandleAndMemoryClause() {
    XCTAssertEqual(
      ConnectorImportOperations.xImportCompletionMessage(
        handle: "omi",
        posts: 12,
        memories: 3,
        importCompleted: true
      ),
      "Imported 12 posts from @omi — 3 memories added. View them in Memories."
    )
    XCTAssertEqual(
      ConnectorImportOperations.xImportCompletionMessage(
        handle: "omi",
        posts: 12,
        memories: 0,
        importCompleted: true
      ),
      "Imported 12 posts from @omi. Extracted memories appear in Memories."
    )
  }

  func testALocalFilesSyncDuringAnAccountChangeReportsThatItCouldNotComplete() async {
    let owner = RuntimeOwnerAuthorityTestFixture()
    await owner.establish(authOwnerID: "file-sync-owner")
    addTeardownBlock { await owner.restore() }
    let outcome = await RuntimeOwnerIdentity.withEffectiveOwnerTransitionForTests {
      await ConnectorImportOperations.rescanLocalFiles()
    }
    guard case .failure(let message, _) = outcome else { return XCTFail("expected a failure") }
    XCTAssertEqual(message, "Indexing couldn't complete. Try again.")
  }

  func testUserFacingLinesNeverContainAgentSummary() {
    let scan = outcome(hasReadableUserFileTarget: false, deniedUserFolders: ["~/Downloads"])
    let failure = ConnectorImportOperations.localFilesFailureLine(for: scan)
    XCTAssertFalse(failure.contains("File Scan Results"))
    XCTAssertFalse(failure.contains("#"))
  }
}
