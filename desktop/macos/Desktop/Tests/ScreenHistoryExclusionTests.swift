import XCTest

@testable import Omi_Computer

/// Excluded Apps and "Screen Sharing in Chat" against stored history: pictures and words from
/// before an app was put on the list, read back through the tools chat and voice use.
///
/// Real rows in a throwaway database, all made up. No network and no model.
@MainActor
final class ScreenHistoryExclusionTests: XCTestCase {
  private let vault = "Made Up Vault"
  private let notes = "Made Up Notes"
  private var fixture: RewindStorageTestIsolation.Fixture?
  private var savedExclusions: Set<String> = []

  override func setUp() async throws {
    try await super.setUp()
    fixture = try await RewindStorageTestIsolation.setUp(userIdPrefix: "screen-history-exclusion")
    savedExclusions = RewindSettings.shared.excludedApps
  }

  override func tearDown() async throws {
    RewindSettings.shared.excludedApps = savedExclusions
    await RewindStorageTestIsolation.tearDown(userDir: fixture?.userDir)
    fixture = nil
    try await super.tearDown()
  }

  private func exclude(_ app: String) { RewindSettings.shared.excludedApps.insert(app) }

  // MARK: - Search

  func testSearchFindsAnExcludedAppsOldTextNeitherByWordsNorByVector() async throws {
    let secret = try await insertFrame(app: vault, text: "orchid passphrase")
    _ = try await insertFrame(app: notes, text: "orchid watering plan")

    let before = await search("orchid", vectorHit: secret)
    XCTAssertTrue(before.contains("orchid passphrase"), before)

    exclude(vault)
    let after = await search("orchid", vectorHit: secret)
    XCTAssertFalse(after.contains("passphrase"), after)
    XCTAssertFalse(after.contains(vault), after)
    XCTAssertTrue(after.contains("orchid watering plan"), after)
  }

  func testAStoredVectorOfAnExcludedAppIsNotAnAnswer() async throws {
    let secret = try await insertFrame(app: vault, text: "orchid passphrase")
    exclude(vault)
    let result = await search("unrelated", vectorHit: secret)
    XCTAssertFalse(result.contains("passphrase"), result)
    XCTAssertFalse(result.contains(vault), result)
  }

  func testTheExactTextFallbackLeavesAnExcludedAppOut() async throws {
    _ = try await insertFrame(app: vault, text: "orchid passphrase")
    func fallback() async -> Int {
      await ChatToolExecutor.screenTextFallback(
        query: "orchid", appFilter: nil, startDate: Date().addingTimeInterval(-3_600),
        endDate: Date().addingTimeInterval(60), limit: 5
      ).count
    }
    let before = await fallback()
    XCTAssertEqual(before, 1)
    exclude(vault)
    let after = await fallback()
    XCTAssertEqual(after, 0)
  }

  // MARK: - Work context and stored pictures

  func testWorkContextReadsNoFrameOfAnExcludedApp() async throws {
    _ = try await insertFrame(app: notes, text: "watering plan")
    _ = try await insertFrame(app: vault, text: "orchid passphrase")
    func apps() async throws -> (recent: Set<String>, timeline: Set<String>) {
      let recent = try await ScreenContextWorkContextBuilder.recentShareableScreenshots()
      let timeline = try await ScreenContextWorkContextBuilder.timelineShareableScreenshots(
        from: Date().addingTimeInterval(-3_600), to: Date().addingTimeInterval(60))
      return (Set(recent.map(\.appName)), Set(timeline.map(\.appName)))
    }
    let before = try await apps()
    XCTAssertEqual(before.recent, [vault, notes])
    XCTAssertEqual(before.timeline, [vault, notes])

    exclude(vault)
    let after = try await apps()
    XCTAssertEqual(after.recent, [notes])
    XCTAssertEqual(after.timeline, [notes])
  }

  func testAStoredPictureOfAnExcludedAppIsRefused() {
    let picture = Screenshot(id: 1, appName: vault, ocrText: "orchid passphrase")
    XCTAssertNil(ChatToolExecutor.storedScreenshotRefusal(picture))
    exclude(vault)
    let refusal = ChatToolExecutor.storedScreenshotRefusal(picture)
    XCTAssertTrue(refusal?.hasPrefix("app_excluded") == true)
    XCTAssertFalse(refusal?.contains("passphrase") == true)
  }

  // MARK: - Daily recap

  func testDailyRecapLeavesOutAnExcludedAppAndKeepsTheRest() async throws {
    try await seedDay()
    let before = await recap()
    for word in [vault, notes, "orchid ledger", "vault focus", "water the ferns"] {
      XCTAssertTrue(before.contains(word), "\(word) missing from: \(before)")
    }

    exclude(vault)
    let after = await recap()
    for word in [vault, "orchid ledger", "vault focus"] {
      XCTAssertFalse(after.contains(word), "\(word) still in: \(after)")
    }
    XCTAssertTrue(after.contains(notes), after)
    XCTAssertTrue(after.contains("water the ferns"), after)
  }

  func testDailyRecapKeepsTasksAndDropsTheScreenWhenSharingIsOff() async throws {
    try await seedDay()
    let off = await recap(screenHistoryAllowed: false)
    XCTAssertTrue(off.contains("water the ferns"), off)
    for word in [vault, notes, "orchid ledger", "vault focus"] {
      XCTAssertFalse(off.contains(word), "\(word) still in: \(off)")
    }
  }

  // MARK: - SQL

  func testSQLReadsNoScreenTableWhileItHoldsAnExcludedAppsRows() async throws {
    try await seedDay()
    let queries = [
      "SELECT substr(ocrText, 1, 80) AS preview FROM screenshots",
      "SELECT substr(ocrText, 1, 80) AS preview FROM screenshots_fts WHERE screenshots_fts MATCH 'orchid'",
      "SELECT contextSummary FROM observations",
      "SELECT description FROM focus_sessions",
      "SELECT description FROM staged_tasks",
    ]
    for query in queries {
      let open = await sql(query)
      XCTAssertTrue(open.contains("orchid"), "\(query) returned: \(open)")
    }

    exclude(vault)
    for query in queries {
      let refused = await sql(query)
      XCTAssertTrue(refused.contains("app_excluded"), "\(query) returned: \(refused)")
      XCTAssertFalse(refused.contains("orchid"), query)
    }
    let tasks = await sql("SELECT description FROM action_items")
    XCTAssertTrue(tasks.contains("water the ferns"), tasks)

    RewindSettings.shared.excludedApps.remove(vault)
    let again = await sql(queries[0])
    XCTAssertTrue(again.contains("orchid"), "nothing was deleted: \(again)")
  }

  func testAnExcludedAppWithNoStoredRowsDoesNotBlockSQL() async throws {
    _ = try await insertFrame(app: notes, text: "watering plan")
    exclude(vault)
    let result = await sql("SELECT substr(ocrText, 1, 80) AS preview FROM screenshots")
    XCTAssertTrue(result.contains("watering plan"), result)
  }

  func testTasksFoundOnTheScreenButNotAcceptedAreScreenHistory() async throws {
    try await seedDay()
    let off = await sql("SELECT description FROM staged_tasks", screenHistoryAllowed: false)
    XCTAssertTrue(off.contains("screenshot_sharing_disabled"), off)
    XCTAssertFalse(off.contains("orchid"), off)
    let accepted = await sql("SELECT description FROM action_items", screenHistoryAllowed: false)
    XCTAssertTrue(accepted.contains("water the ferns"), accepted)
  }

  // MARK: - Fixtures

  private func insertFrame(app: String, text: String, at time: Date = Date()) async throws -> Int64 {
    let inserted = try await RewindDatabase.shared.insertScreenshot(
      Screenshot(
        timestamp: time, appName: app, videoChunkPath: "exclusion/\(UUID().uuidString).mp4", frameOffset: 0,
        ocrText: text, isIndexed: true))
    return try XCTUnwrap(inserted.id)
  }

  /// One frame, focus session, activity note and unaccepted task from the vault, one frame from
  /// Notes, and one accepted task. All at noon yesterday, so no run is close to midnight.
  private func seedDay() async throws {
    let noon = Calendar.current.startOfDay(for: Date()).addingTimeInterval(-12 * 3_600)
    let frame = try await insertFrame(app: vault, text: "orchid passphrase", at: noon)
    _ = try await insertFrame(app: notes, text: "watering plan", at: noon)
    let vault = vault
    let database = await RewindDatabase.shared.getDatabaseQueue()
    try await XCTUnwrap(database).write { db in
      try db.execute(
        sql: """
          INSERT INTO observations (screenshotId, appName, contextSummary, currentActivity, createdAt)
          VALUES (?, ?, 'orchid ledger', 'orchid ledger', ?)
          """, arguments: [frame, vault, noon])
      try db.execute(
        sql: """
          INSERT INTO focus_sessions (screenshotId, status, appOrSite, description, durationSeconds, createdAt)
          VALUES (?, 'focused', ?, 'vault focus orchid', 600, ?)
          """, arguments: [frame, vault, noon])
      try db.execute(
        sql: """
          INSERT INTO staged_tasks (description, sourceApp, createdAt, updatedAt) VALUES ('move the orchid', ?, ?, ?)
          """, arguments: [vault, noon, noon])
      try db.execute(
        sql: "INSERT INTO action_items (description, createdAt, updatedAt) VALUES ('water the ferns', ?, ?)",
        arguments: [noon, noon])
    }
  }

  /// The search tool on its cloud route, with one stored vector hit in place of the network.
  private func search(_ query: String, vectorHit: Int64) async -> String {
    let hits: [(screenshotId: Int64, similarity: Float)] = [(vectorHit, 0.9)]
    let runtime = LocalEmbeddingRuntime(
      engines: [], killSwitches: LocalEmbeddingKillSwitches(isDisabled: true, forcedEngineRaw: nil),
      record: { _, _ in })
    return await ChatToolExecutor.executeSemanticSearch(
      ["query": query], runID: nil, attemptID: nil, expectedOwnerID: nil,
      dependencies: ChatToolExecutor.SemanticSearchDependencies(
        runtime: runtime,
        policy: ScreenEmbeddingPolicy(
          plan: .operator, status: .active, localRoute: .disabled, killSwitches: runtime.killSwitches),
        legacySearch: { _, _, _, _, _ in hits }))
  }

  private func recap(screenHistoryAllowed: Bool = true) async -> String {
    await ChatToolExecutor.executeDailyRecap(
      ["days_ago": 1], runID: nil, attemptID: nil, expectedOwnerID: nil, screenHistoryAllowed: screenHistoryAllowed)
  }

  private func sql(_ query: String, screenHistoryAllowed: Bool = true) async -> String {
    await ChatToolExecutor.executeSQL(
      ["query": query], dbQueue: await RewindDatabase.shared.getDatabaseQueue(), expectedOwnerID: nil,
      screenHistoryAllowed: screenHistoryAllowed)
  }
}
