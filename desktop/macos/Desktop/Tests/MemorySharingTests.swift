import GRDB
import XCTest
import os

@testable import Omi_Computer

/// The account's memories as the server has them. Everything else it is asked for is missing.
private final class MemoryServer: URLProtocol, @unchecked Sendable {
  private static let lock = NSLock()
  private nonisolated(unsafe) static var _answers: [String: String] = [:]

  static var answers: [String: String] {
    get { lock.withLock { _answers } }
    set { lock.withLock { _answers = newValue } }
  }

  override class func canInit(with request: URLRequest) -> Bool { true }
  override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
  override func stopLoading() {}

  override func startLoading() {
    guard let url = request.url else { return }
    let answer = Self.answers[url.path]
    guard
      let response = HTTPURLResponse(
        url: url, statusCode: answer == nil ? 404 : 200, httpVersion: nil, headerFields: nil)
    else { return }
    client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
    client?.urlProtocol(self, didLoad: Data((answer ?? #"{"detail":"no"}"#).utf8))
    client?.urlProtocolDidFinishLoading(self)
  }
}

/// A memory from an app the person keeps out of Omi stays in the list of memories and reaches no model.
/// `secret` marks what must never leave, `fine` what must still arrive.
@MainActor
final class MemorySharingTests: XCTestCase {
  private static let privateApp = "Private App"
  private static let june = Date(timeIntervalSince1970: 1_781_000_000)

  private let owner = RuntimeOwnerAuthorityTestFixture()
  private var api = APIClient(session: .shared)
  private var userDir: URL?
  private var visibleList: Set<String> = []
  private var hiddenList: Set<String> = []

  override func setUp() async throws {
    let fixture = try await RewindStorageTestIsolation.setUp(userIdPrefix: "memory-sharing")
    userDir = fixture.userDir
    await owner.establish(authOwnerID: fixture.testUserId)
    visibleList = RewindSettings.shared.excludedApps
    hiddenList = MemoryAssistantSettings.shared.excludedApps
    RewindSettings.shared.excludedApps = RewindSettings.defaultExcludedApps
    MemoryAssistantSettings.shared.excludedApps = []
    setenv("OMI_PYTHON_API_URL", "http://memory-sharing-test:9001", 1)
    MemoryServer.answers = [:]
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [MemoryServer.self]
    api = APIClient(session: URLSession(configuration: config))
    await api.setTestAuthHeader("Bearer test-token")
  }

  override func tearDown() async throws {
    RewindSettings.shared.excludedApps = visibleList
    MemoryAssistantSettings.shared.excludedApps = hiddenList
    unsetenv("OMI_PYTHON_API_URL")
    await owner.restore()
    await RewindStorageTestIsolation.tearDown(userDir: userDir)
  }

  // MARK: - The rule

  func testWhichMemoriesAModelMaySee() throws {
    let own = AppExclusions(apps: RewindSettings.defaultExcludedApps.union([Self.privateApp]))
    let none = AppExclusions(apps: RewindSettings.defaultExcludedApps)
    let removed = AppExclusions(apps: RewindSettings.defaultExcludedApps.subtracting(["Passwords"]))
    XCTAssertTrue(own.addedByPerson)
    XCTAssertFalse(none.addedByPerson)
    XCTAssertFalse(removed.addedByPerson, "taking an app off Omi's list excludes nothing")

    // What it is, the picture's app, and whether a model may see it with an exclusion of one's own and without.
    let cases: [(String, MemoryRecord, String?, own: Bool, none: Bool)] = [
      ("another app", memory(app: "Safari"), nil, true, true),
      ("the excluded app", memory(app: Self.privateApp), nil, false, true),
      ("the same name written differently", memory(app: " private APP "), nil, false, true),
      ("an app on Omi's own list", memory(app: "1Password"), nil, false, false),
      ("a picture of the excluded app", memory(app: "Safari", picture: 1), Self.privateApp, false, true),
      ("a picture of another app", memory(picture: 1), "Safari", true, true),
      ("a tag with the excluded app", memory(tags: ["app:\(Self.privateApp)"]), nil, false, true),
      ("no app", memory(), nil, false, true),
      ("no app, only the word for it", memory(app: "Unknown App"), nil, false, true),
      ("no app, from before July", memory(created: Self.june), nil, false, false),
      ("the last moment before July", memory(created: Self.day("2026-06-30T23:59:59Z")), nil, false, false),
      ("the first of July", memory(created: Self.day("2026-07-01T00:00:00Z")), nil, false, true),
      ("another app, from before July", memory(app: "Safari", created: Self.june), nil, true, true),
      (
        "no app, joined with one from June", memory(from: ["api"], evidenceDay: "2026-06-10T00:00:00Z"), nil, false,
        false
      ),
      ("joined without dates", memory(from: ["api", "screen"], evidenceDay: nil), nil, false, false),
      ("joined with invalid dates", memory(from: ["api", "screen"], evidenceDay: "invalid"), nil, false, false),
      ("one name for two joined memories", memory(app: "Safari", from: ["api", "api"]), nil, false, true),
      ("one name for one of two sources", memory(app: "Safari", from: ["api", "conversation"]), nil, true, true),
      ("said", memory(conversation: "c"), nil, true, true),
      ("said, from before July", memory(from: ["conversation"], created: Self.june), nil, true, true),
      ("said and seen", memory(from: ["conversation", "screen"]), nil, false, true),
      ("typed", memory(manual: true), nil, true, true),
      ("typed next to a picture", memory(picture: 1, manual: true), nil, false, true),
      ("from a connected app", memory(from: ["integration:notes"]), nil, true, true),
      ("from something new", memory(from: ["brand_new"]), nil, false, true),
      ("sources that can't be read", memory(app: "Safari", evidence: "unreadable"), nil, false, true),
      ("excluded, sources that can't be read", memory(app: Self.privateApp, evidence: "unreadable"), nil, false, true),
    ]
    for (name, memory, frameApp, withOwn, withNone) in cases {
      XCTAssertEqual(MemorySharing.allows(memory, frameApp: frameApp, exclusions: own), withOwn, name)
      XCTAssertEqual(MemorySharing.allows(memory, frameApp: frameApp, exclusions: none), withNone, "\(name), none")
    }
  }

  // MARK: - Each way to a model

  func testTheChatStartsWithoutThem() async throws {
    try await store()
    let chat = ChatProvider()
    for turn in 1...2 {
      await chat.warmupPromptContext()
      check(chat.labBuildSystemPrompt(floatingPrefix: "", mainTemplate: "{memories_section}"), "turn \(turn)")
    }
    // Excluded while the chat is open: gone on the next turn.
    RewindSettings.shared.excludedApps.insert("Safari")
    await chat.warmupPromptContext()
    let later = chat.labBuildSystemPrompt(floatingPrefix: "", mainTemplate: "{memories_section}")
    XCTAssertFalse(later.contains("fine-named"), later)
    XCTAssertTrue(later.contains("fine-said"), later)
  }

  func testTheVoiceCardLeavesThemOut() async throws {
    try await store()
    check(await AboutUserCard.build(), "voice card")
  }

  func testTheListAndTheSearchLeaveThemOut() async throws {
    try await store()
    let ids = try await storedIDs() + ["secret-not-on-this-mac"]
    for (tool, path) in [
      ("get_memories", "/v1/tools/memories"), ("search_memories", "/v1/tools/memories/search"),
    ] {
      MemoryServer.answers[path] = Self.toolAnswer(tool, ids: ids)
      check(await answer(tool, ["query": "topic"]), tool)
      check(await answer(tool, ["query": "topic"]), "\(tool), asked again")

      // The text doesn't show where one memory ends and the next begins.
      MemoryServer.answers[path] = Self.toolAnswer(tool, ids: ids, separator: " ")
      check(await answer(tool, ["query": "topic"]), "\(tool), one block")

      MemoryServer.answers[path] = Self.toolAnswer(tool, ids: ids.filter { $0.hasPrefix("secret") })
      let nothing = await answer(tool, ["query": "topic"])
      XCTAssertFalse(nothing.contains("secret-"), nothing)
      XCTAssertTrue(nothing.contains("No memories can be shown here."), nothing)

      MemoryServer.answers[path] = Self.toolAnswer(tool, ids: [])
      let empty = await answer(tool, ["query": "topic"])
      XCTAssertFalse(empty.contains("No memories can be shown here."), "there is nothing it leaves out: \(empty)")
    }
  }

  func testTheToolAndLocalAppAreBothChecked() async throws {
    try await store()
    RewindSettings.shared.excludedApps = RewindSettings.defaultExcludedApps
    let ids = ["secret-remote", "fine-typed", "fine-said"]
    for (tool, path) in [("get_memories", "/v1/tools/memories"), ("search_memories", "/v1/tools/memories/search")] {
      MemoryServer.answers[path] = Self.toolAnswer(
        tool, ids: ids, apps: ["secret-remote": " 1PASSWORD ", "fine-typed": "Passwords"])
      let text = await answer(tool, ["query": "topic"])
      XCTAssertFalse(text.contains("secret-remote"))
      XCTAssertFalse(text.contains("fine-typed"))
      XCTAssertTrue(text.contains("fine-said"))
    }
  }

  func testNoSourceCannotForwardUnverifiedText() async {
    let result = await ChatToolExecutor.shareableMemories(
      toolName: "search_memories", resultText: "secret-unverified", sources: [])
    XCTAssertFalse(result.resultText.contains("secret-unverified"))
    XCTAssertTrue(result.sources.isEmpty)
  }

  func testKindCitationsOnlyBindAllowedMemories() async throws {
    try await store()
    let references = await ChatProvider().kindCitationLookupReferences()
    XCTAssertEqual(
      Set(references.filter { $0.kind == .memory }.map(\.sourceID)), ["fine-named", "fine-said", "fine-typed"])
  }

  func testTheDailyRecapLeavesThemOut() async throws {
    try await store()
    check(await answer("get_daily_recap", ["days_ago": 0]), "recap")
  }

  func testAQueryTheModelWritesLeavesThemOut() async throws {
    try await store()
    for query in [
      "SELECT content FROM memories",
      "select m.content from Memories m where m.deleted = 0 order by m.createdAt desc",
      "WITH recent AS (SELECT content FROM memories) SELECT * FROM recent",
      "WITH RECURSIVE n(i) AS (SELECT 1 UNION SELECT i + 1 FROM n WHERE i < 2) SELECT content, i FROM memories, n",
      "SELECT 'x' AS content UNION ALL SELECT content FROM \"memories\"",
    ] {
      check(await answer("execute_sql", ["query": query]), query)
    }
    for query in [
      "SELECT content FROM main.memories", "SELECT content FROM \"main\" . [memories]",
      "SELECT content FROM main./* */memories", "SELECT content FROM main.--x\nmemories",
      "SELECT content FROM main.\u{FEFF}memories", "SELECT content FROM memories_fts",
      "SELECT '/*', content FROM main.memories --*/", "SELECT 'it''s --', content FROM main.memories",
      "SELECT content AS [a'b] FROM main.memories --'",
      "UPDATE memories SET category = category WHERE backendId = 'secret-app'",
      "DELETE FROM [MeMoRiEs] WHERE backendId = 'secret-unnamed'",
      "UPDATE memories SET content = 'fine, from Paris' WHERE backendId = 'fine-typed'",
      "DELETE FROM memories WHERE backendId = 'fine-typed'",
      "INSERT INTO action_items (description) SELECT content FROM memories",
      "UPDATE action_items SET description = (SELECT content FROM memories LIMIT 1) WHERE id = 1",
      "UPDATE action_items SET description = m.content FROM memories m WHERE action_items.id = 1",
    ] {
      let refused = await answer("execute_sql", ["query": query])
      XCTAssertTrue(refused.hasPrefix("Error"), "\(query): \(refused)")
      XCTAssertFalse(refused.contains("secret-"), "\(query): \(refused)")
    }
    for query in [
      "SELECT COUNT(*) AS n FROM memories", "SELECT COUNT(*) AS n FROM action_items",
      "UPDATE action_items SET description = 'Sort my memories' WHERE id = 1",
    ] {
      let answered = await answer("execute_sql", ["query": query])
      XCTAssertFalse(answered.hasPrefix("Error"), "\(query): \(answered)")
    }
  }

  func testWritesReferencingTheMemoryIndexAreRefused() async throws {
    try await store()
    for table in [
      "memories_fts", "memories_fts_data", "main./* index */[Memories_FTS_Idx]",
      "\"memories_fts_docsize\"", "`memories_fts_config`", "'memories_fts_content'",
    ] {
      let query = "INSERT INTO action_items (description) SELECT 'test' FROM \(table)"
      let result = await answer("execute_sql", ["query": query])
      XCTAssertEqual(result, "Error: SQL changes to memories are unavailable while some memories are excluded.", table)
    }
  }

  func testMemoryChangesWithoutExclusionsStillWork() async throws {
    let database = await RewindDatabase.shared.getDatabaseQueue()
    try await XCTUnwrap(database).write { db in
      let record = MemoryRecord(backendId: "allowed", content: "test", manuallyAdded: true)
      try record.insert(db)
    }
    let result = await answer(
      "execute_sql", ["query": "UPDATE memories SET category = 'manual' WHERE backendId = 'allowed'"])
    XCTAssertEqual(result, "OK: 1 row(s) affected")
  }

  func testSuggestionsLeaveThemOutAndStillFillTheirNumber() async throws {
    try await store()
    let found = try await MemoryStorage.shared.memoriesForModel(containing: "topic", limit: 3)
    XCTAssertEqual(Set(found.map(\.id)), ["fine-named", "fine-said", "fine-typed"], "those left out don't count")
    let one = try await MemoryStorage.shared.memoriesForModel(containing: "fine-said", limit: 15)
    XCTAssertEqual(one.map(\.id), ["fine-said"])
  }

  func testAGoalIsDrawnOnlyFromTheOthers() async throws {
    try await store()
    let asked = OSAllocatedUnfairLock(initialState: 0)
    let goals = GoalsAIService(api: api) {
      asked.withLock { $0 += 1 }
      throw CancellationError()
    }
    MemoryServer.answers["/v3/memories"] = Self.serverList(["secret-app", "secret-unnamed", "secret-not-on-this-mac"])
    _ = try? await goals.generateGoal()
    XCTAssertEqual(asked.withLock { $0 }, 0, "there was nothing left to ask about")
    MemoryServer.answers["/v3/memories"] = Self.serverList(["secret-app", "fine-named"])
    _ = try? await goals.generateGoal()
    XCTAssertEqual(asked.withLock { $0 }, 1)
  }

  /// The questions on Home and the advice on a goal start from this.
  func testAListFromTheServerIsCheckedAgainstWhatThisMacKnows() async throws {
    try await store()
    let ids = try await storedIDs() + ["secret-not-on-this-mac"]
    MemoryServer.answers["/v3/memories"] = Self.serverList(ids)
    let read = try await api.getMemories(limit: 200)
    XCTAssertEqual(read.count, ids.count)
    let left = try await MemoryStorage.shared.onlyForModel(read)
    XCTAssertEqual(Set(left.map(\.id)), ["fine-named", "fine-said", "fine-typed"])
  }

  func testNothingIsDeletedAndTheListStillShowsThem() async throws {
    try await store()
    await ChatProvider().warmupPromptContext()
    _ = await answer("execute_sql", ["query": "SELECT content FROM memories"])
    let shown = try await MemoryStorage.shared.getLocalMemories(limit: 100)
    XCTAssertEqual(
      Set(shown.map(\.id)),
      ["secret-app", "secret-picture", "secret-unnamed", "secret-old", "fine-named", "fine-said", "fine-typed"])
  }

  func testWithoutAnExclusionOfOnesOwnOnlyTheOldOnesAreLeftOut() async throws {
    try await store()
    RewindSettings.shared.excludedApps = RewindSettings.defaultExcludedApps
    let seen = try await MemoryStorage.shared.memoriesForModel(limit: 50)
    XCTAssertEqual(
      Set(seen.map(\.id)),
      ["secret-app", "secret-picture", "secret-unnamed", "fine-named", "fine-said", "fine-typed"])
  }

  // MARK: - Two lists

  func testAnAppInEitherListIsKeptOutAtEveryStep() async throws {
    let settings = RewindSettings.shared
    try await store()
    settings.excludedApps = RewindSettings.defaultExcludedApps
    MemoryAssistantSettings.shared.excludedApps = [Self.privateApp]

    XCTAssertTrue(settings.isAppExcluded(Self.privateApp), "no picture")
    XCTAssertTrue(settings.isAppExcluded(" private APP "))
    XCTAssertNil(RewindCaptureExclusionGeneration.snapshot(appName: " PRIVATE app "))
    XCTAssertNil(RewindCaptureExclusionGeneration.snapshot(appName: Self.privateApp))
    XCTAssertTrue(MemoryAssistantSettings.shared.isAppExcluded(Self.privateApp), "no memory made from it")
    XCTAssertTrue(settings.allExcludedApps.contains(Self.privateApp), "it is in the list the person sees")
    let seen = try await MemoryStorage.shared.memoriesForModel(limit: 50)
    XCTAssertEqual(Set(seen.map(\.id)), ["fine-named", "fine-said", "fine-typed"])
  }

  func testTakingAnAppOffTheListTakesItOffBoth() {
    let settings = RewindSettings.shared
    let hidden = MemoryAssistantSettings.shared
    settings.excludedApps.insert(Self.privateApp)
    hidden.excludedApps = [Self.privateApp, "Another"]
    settings.stopExcluding(Self.privateApp)
    XCTAssertFalse(settings.isAppExcluded(Self.privateApp))
    XCTAssertNotNil(RewindCaptureExclusionGeneration.snapshot(appName: Self.privateApp))
    XCTAssertTrue(settings.isAppExcluded("Another"))

    settings.excludedApps.insert("Third")
    settings.resetExclusions()
    XCTAssertEqual(settings.allExcludedApps, RewindSettings.defaultExcludedApps)
    XCTAssertEqual(hidden.excludedApps, [])
  }

  func testAnAppStaysOutWhileOneOfTheListsHasIt() {
    let settings = RewindSettings.shared
    settings.excludedApps.insert(Self.privateApp)
    MemoryAssistantSettings.shared.excludedApps = [Self.privateApp]
    settings.excludedApps.remove(Self.privateApp)
    XCTAssertNil(RewindCaptureExclusionGeneration.snapshot(appName: Self.privateApp))
    MemoryAssistantSettings.shared.excludedApps = []
    XCTAssertNotNil(RewindCaptureExclusionGeneration.snapshot(appName: Self.privateApp))
  }

  // MARK: - Helpers

  private func memory(
    _ id: String? = nil, app: String? = nil, picture: Int64? = nil, tags: [String]? = nil,
    conversation: String? = nil, from sources: [String]? = nil, evidenceDay: String? = "2026-08-01T00:00:00Z",
    evidence: String? = nil,
    manual: Bool = false, created: Date = Date()
  ) -> MemoryRecord {
    let list = sources?.enumerated().map { index, source in
      ServerMemoryEvidence(
        artifactRef: nil, captureConfidence: nil, clientDeviceId: nil, createdAt: evidenceDay,
        evidenceId: "evidence-\(index)", extractorId: nil, extractorVersion: nil, independenceGroup: "group-\(index)",
        redactionStatus: "active", sourceId: "source-\(index)", sourceSignal: nil, sourceType: source)
    }
    return MemoryRecord(
      backendId: id, backendSynced: id != nil, content: "\(id ?? "synthetic") topic",
      tagsJson: tags.flatMap { try? String(decoding: JSONEncoder().encode($0), as: UTF8.self) },
      manuallyAdded: manual, source: "desktop", conversationId: conversation, screenshotId: picture, sourceApp: app,
      ledgerEvidenceJson: evidence ?? list.flatMap(MemoryLedgerEvidence.canonicalJSONString), createdAt: created,
      updatedAt: created)
  }

  private static func day(_ value: String) -> Date { MemorySharing.date(value) ?? .distantFuture }

  /// The person excluded one app. These are the memories on this Mac.
  private func store() async throws {
    RewindSettings.shared.excludedApps.insert(Self.privateApp)
    let picture = try await RewindDatabase.shared.insertScreenshot(
      Screenshot(timestamp: Date(), appName: Self.privateApp, windowTitle: "Window", ocrText: "", isIndexed: true))
    // The ones left out are the newest, so a limit would reach them first.
    let earlier = Date(timeIntervalSinceNow: -1)
    let memories = [
      memory("secret-app", app: Self.privateApp), memory("secret-picture", app: "Notes", picture: picture.id),
      memory("secret-unnamed", from: ["api"]), memory("secret-old", from: ["api"], created: Self.june),
      memory("fine-named", app: "Safari", from: ["api"], created: earlier),
      memory("fine-said", from: ["conversation"], created: earlier),
      memory("fine-typed", manual: true, created: earlier),
    ]
    let database = await RewindDatabase.shared.getDatabaseQueue()
    try await XCTUnwrap(database).write { db in
      for memory in memories { try memory.insert(db) }
    }
  }

  private func storedIDs() async throws -> [String] {
    let database = await RewindDatabase.shared.getDatabaseQueue()
    return try await XCTUnwrap(database).read {
      try String.fetchAll($0, sql: "SELECT backendId FROM memories ORDER BY id")
    }
  }

  private func answer(_ tool: String, _ arguments: [String: Any]) async -> String {
    await ChatToolExecutor.execute(
      ToolCall(name: tool, arguments: arguments, thoughtSignature: nil), backendAPIClient: api)
  }

  private func check(_ text: String, _ place: String, file: StaticString = #filePath, line: UInt = #line) {
    XCTAssertFalse(text.contains("secret-"), "\(place): \(text)", file: file, line: line)
    for allowed in ["fine-named", "fine-said", "fine-typed"] {
      XCTAssertTrue(text.contains(allowed), "\(place) lost \(allowed): \(text)", file: file, line: line)
    }
  }

  private static func json(_ value: Any) -> String {
    (try? JSONSerialization.data(withJSONObject: value)).map { String(decoding: $0, as: UTF8.self) } ?? ""
  }

  /// What the server knows: ids and text, not the app.
  private static func serverList(_ ids: [String]) -> String {
    json(
      ids.map { id in
        [
          "id": id, "uid": "synthetic", "content": "\(id) topic", "category": "system", "layer": "long_term",
          "created_at": "2026-12-01T12:00:00Z", "updated_at": "2026-12-01T12:00:00Z", "visibility": "private",
          "manually_added": id == "fine-typed",
          "evidence": [
            [
              "evidence_id": "e", "independence_group": "g", "redaction_status": "active", "source_id": "s",
              "source_type": id == "fine-said" ? "conversation" : "api",
            ]
          ],
        ] as [String: Any]
      })
  }

  private static func toolAnswer(_ tool: String, ids: [String], separator: String = "\n", apps: [String: String] = [:])
    -> String
  {
    let text =
      ids.isEmpty
      ? "No memories found." : "User Memories:\(separator)" + ids.map { "- \($0) topic" }.joined(separator: separator)
    return json(
      [
        "tool_name": tool, "result_text": text, "is_error": false,
        "sources": ids.map {
          [
            "kind": "memory", "source_id": $0, "title": "Memory", "preview": "\($0) topic",
            "created_at": "2026-12-01T12:00:00Z", "app_name": apps[$0] ?? "",
          ]
        },
      ] as [String: Any])
  }
}
