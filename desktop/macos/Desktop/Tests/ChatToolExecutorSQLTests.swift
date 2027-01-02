import GRDB
import XCTest

@testable import Omi_Computer

private final class OwnerAuthorizationSequence: @unchecked Sendable {
  private let lock = NSLock()
  private var remainingAllowedChecks: Int

  init(allowedChecks: Int) {
    remainingAllowedChecks = allowedChecks
  }

  func isCurrent() -> Bool {
    lock.lock()
    defer { lock.unlock() }
    guard remainingAllowedChecks > 0 else { return false }
    remainingAllowedChecks -= 1
    return true
  }
}

private struct OwnerFenceDefaultsReference: @unchecked Sendable {
  let value: UserDefaults
}

private final class SQLTransactionObserver: TransactionObserver, @unchecked Sendable {
  private let blocksCommit: Bool
  private let commitRelease = DispatchSemaphore(value: 0)
  private let lock = NSLock()
  private var reachedWillCommit = false
  private var willCommitWaiters: [CheckedContinuation<Void, Never>] = []
  private var observedDML = false
  private var committed = false
  private var rolledBack = false

  init(blocksCommit: Bool = false) {
    self.blocksCommit = blocksCommit
  }

  func observes(eventsOfKind eventKind: DatabaseEventKind) -> Bool { true }

  func databaseDidChange(with event: DatabaseEvent) {
    lock.withLock { observedDML = true }
  }

  func databaseWillCommit() throws {
    let waiters = lock.withLock { () -> [CheckedContinuation<Void, Never>] in
      reachedWillCommit = true
      let waiters = willCommitWaiters
      willCommitWaiters.removeAll()
      return waiters
    }
    waiters.forEach { $0.resume() }
    if blocksCommit { commitRelease.wait() }
  }

  func databaseDidCommit(_ db: Database) {
    lock.withLock { committed = true }
  }

  func databaseDidRollback(_ db: Database) {
    lock.withLock { rolledBack = true }
  }

  func waitUntilWillCommit() async {
    if lock.withLock({ reachedWillCommit }) { return }
    await withCheckedContinuation { continuation in
      let resumeImmediately = lock.withLock { () -> Bool in
        if reachedWillCommit { return true }
        willCommitWaiters.append(continuation)
        return false
      }
      if resumeImmediately { continuation.resume() }
    }
  }

  func allowCommit() {
    commitRelease.signal()
  }

  func snapshot() -> (observedDML: Bool, committed: Bool, rolledBack: Bool) {
    lock.withLock { (observedDML, committed, rolledBack) }
  }
}

final class ChatToolExecutorSQLTests: XCTestCase {
  private var originalAuthOwner: String?
  private var originalOwnerOverride: String?
  private var originalOwnerBackup: String?

  override func setUp() async throws {
    try await super.setUp()
    originalAuthOwner = UserDefaults.standard.string(forKey: .authUserId)
    originalOwnerOverride = UserDefaults.standard.string(forKey: .automationOwnerOverride)
    originalOwnerBackup = UserDefaults.standard.string(forKey: .automationOwnerABackup)
    await restoreOriginalOwnerDefaults()
  }

  override func tearDown() async throws {
    await restoreOriginalOwnerDefaults()
    try await super.tearDown()
  }

  func testExecuteSQLRendersUTCTimestampInPinnedLocalTimeZone() async throws {
    let directory = FileManager.default.temporaryDirectory
      .appendingPathComponent("execute-sql-tz-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: directory) }

    let pool = try DatabasePool(path: directory.appendingPathComponent("test.sqlite").path)
    try await pool.write { db in
      try db.execute(sql: "CREATE TABLE screenshots (timestamp TEXT, appName TEXT)")
      try db.execute(
        sql: "INSERT INTO screenshots VALUES (?, ?)",
        arguments: ["2026-08-27 19:59:51", "Claude"]
      )
    }

    let timeZone = try XCTUnwrap(TimeZone(identifier: "America/New_York"))
    let result = await ChatToolExecutor.executeSQL(
      ["query": "SELECT timestamp, appName FROM screenshots"],
      dbQueue: pool,
      expectedOwnerID: nil,
      timeZone: timeZone
    )

    XCTAssertTrue(
      result.contains("3:59:51 PM") || result.contains("15:59:51"),
      "expected local 3:59:51, got \(result)")
    XCTAssertTrue(
      result.contains("America/New_York") || result.contains("EDT"),
      "expected a zone token, got \(result)")
    XCTAssertFalse(result.contains("7:59:51 PM"), "must not present UTC-as-local \(result)")
    XCTAssertTrue(result.contains("Claude"))
  }

  func testReadOnlySQLAllowsSelectAndReadOnlyCTE() {
    XCTAssertTrue(ChatToolExecutor.isReadOnlySQLStatement("SELECT * FROM screenshots LIMIT 1"))
    XCTAssertTrue(
      ChatToolExecutor.isReadOnlySQLStatement(
        "WITH recent AS (SELECT * FROM screenshots LIMIT 5) SELECT * FROM recent"
      )
    )
  }

  func testReadOnlySQLBlocksDataModifyingCTEs() {
    XCTAssertFalse(
      ChatToolExecutor.isReadOnlySQLStatement(
        "WITH target AS (SELECT id FROM screenshots LIMIT 1) DELETE FROM screenshots WHERE id IN (SELECT id FROM target) RETURNING id"
      )
    )
    XCTAssertFalse(
      ChatToolExecutor.isReadOnlySQLStatement(
        "WITH target AS (SELECT id FROM action_items LIMIT 1) UPDATE action_items SET completed = 1 WHERE id IN (SELECT id FROM target) RETURNING id"
      )
    )
    XCTAssertFalse(
      ChatToolExecutor.isReadOnlySQLStatement(
        "WITH new_row AS (SELECT 'x' AS value) INSERT INTO action_items (description) SELECT value FROM new_row RETURNING id"
      )
    )
  }

  func testReadOnlySQLIgnoresMutatingWordsInsideLiteralsAndComments() {
    XCTAssertTrue(
      ChatToolExecutor.isReadOnlySQLStatement(
        "SELECT * FROM screenshots WHERE ocrText LIKE '%DELETE%' -- UPDATE later"
      )
    )
    XCTAssertTrue(
      ChatToolExecutor.isReadOnlySQLStatement(
        "WITH words AS (SELECT 'INSERT UPDATE DELETE' AS text) SELECT text FROM words"
      )
    )
  }

  func testExecuteSQLRefusesRawOCRProjectionAndPointsToWorkContext() async throws {
    let directory = FileManager.default.temporaryDirectory
      .appendingPathComponent("execute-sql-raw-ocr-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: directory) }

    let pool = try DatabasePool(path: directory.appendingPathComponent("test.sqlite").path)
    try await pool.write { db in
      try db.execute(
        sql: "CREATE TABLE screenshots (timestamp TEXT, appName TEXT, windowTitle TEXT, ocrText TEXT)"
      )
      for index in 0..<20 {
        try db.execute(
          sql: "INSERT INTO screenshots VALUES (?, ?, ?, ?)",
          arguments: [
            "2026-08-19T14:\(index):00Z",
            "Claude",
            "Session \(index)",
            "raw-ocr-\(index)-\(String(repeating: "x", count: 600))",
          ]
        )
      }
    }

    let result = await ChatToolExecutor.executeSQL(
      ["query": "SELECT timestamp, windowTitle, ocrText FROM screenshots ORDER BY timestamp DESC LIMIT 20"],
      dbQueue: pool,
      expectedOwnerID: nil
    )

    XCTAssertFalse(result.contains("raw-ocr-"))
    XCTAssertTrue(result.contains("Raw ocrText columns are not returned"))
    XCTAssertTrue(result.contains("call get_work_context"))
    XCTAssertTrue(result.contains("substr(ocrText, 1, 200)"))
  }

  func testExecuteSQLRefusesAliasedRawOCRProjection() async throws {
    let directory = FileManager.default.temporaryDirectory
      .appendingPathComponent("execute-sql-aliased-ocr-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: directory) }

    let pool = try DatabasePool(path: directory.appendingPathComponent("test.sqlite").path)
    try await pool.write { db in
      try db.execute(sql: "CREATE TABLE screenshots (ocrText TEXT)")
      try db.execute(sql: "INSERT INTO screenshots VALUES (?)", arguments: ["aliased-raw-ocr"])
    }

    let result = await ChatToolExecutor.executeSQL(
      ["query": "SELECT ocrText AS body FROM screenshots"],
      dbQueue: pool,
      expectedOwnerID: nil
    )

    XCTAssertFalse(result.contains("aliased-raw-ocr"))
    XCTAssertTrue(result.contains("Raw ocrText columns are not returned"))
  }

  func testExecuteSQLAllowsBoundedOCRPreviewAndExactOCRPredicate() async throws {
    let directory = FileManager.default.temporaryDirectory
      .appendingPathComponent("execute-sql-ocr-preview-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: directory) }

    let pool = try DatabasePool(path: directory.appendingPathComponent("test.sqlite").path)
    try await pool.write { db in
      try db.execute(sql: "CREATE TABLE screenshots (appName TEXT, ocrText TEXT)")
      try db.execute(
        sql: "INSERT INTO screenshots VALUES (?, ?)",
        arguments: ["Claude", "needle-bounded-preview-with-more-text"]
      )
    }

    let result = await ChatToolExecutor.executeSQL(
      [
        "query":
          "SELECT appName, substr(ocrText, 1, 14) AS preview FROM screenshots WHERE ocrText LIKE '%needle%'"
      ],
      dbQueue: pool,
      expectedOwnerID: nil
    )

    XCTAssertTrue(result.contains("needle-bounded"))
    XCTAssertFalse(result.contains("Raw ocrText columns are not returned"))
  }

  func testExecuteSQLCapsTotalRenderedResultSize() async throws {
    let directory = FileManager.default.temporaryDirectory
      .appendingPathComponent("execute-sql-output-budget-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: directory) }

    let pool = try DatabasePool(path: directory.appendingPathComponent("test.sqlite").path)
    try await pool.write { db in
      try db.execute(sql: "CREATE TABLE probe (value TEXT)")
      for index in 0..<100 {
        try db.execute(
          sql: "INSERT INTO probe VALUES (?)",
          arguments: ["row-\(index)-\(String(repeating: "z", count: 500))"]
        )
      }
    }

    let result = await ChatToolExecutor.executeSQL(
      ["query": "SELECT value FROM probe"],
      dbQueue: pool,
      expectedOwnerID: nil
    )

    XCTAssertLessThan(result.count, 12_500)
    XCTAssertTrue(result.contains("Result truncated"))
    XCTAssertTrue(result.contains("100 row(s)"))
  }

  func testEmptyScreenshotSQLPointsRecentWorkToWorkContext() async throws {
    let directory = FileManager.default.temporaryDirectory
      .appendingPathComponent("execute-sql-empty-screenshots-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: directory) }

    let pool = try DatabasePool(path: directory.appendingPathComponent("test.sqlite").path)
    try await pool.write { db in
      try db.execute(sql: "CREATE TABLE screenshots (appName TEXT)")
    }

    let result = await ChatToolExecutor.executeSQL(
      ["query": "SELECT appName FROM screenshots"],
      dbQueue: pool,
      expectedOwnerID: nil
    )

    XCTAssertTrue(result.contains("No results"))
    XCTAssertTrue(result.contains("call get_work_context"))
  }

  func testExecuteSQLQueryFailureReturnsErrorPrefixedResult() async throws {
    let directory = FileManager.default.temporaryDirectory
      .appendingPathComponent("execute-sql-query-failure-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: directory) }

    let pool = try DatabasePool(path: directory.appendingPathComponent("test.sqlite").path)
    try await pool.write { db in
      try db.execute(sql: "CREATE TABLE screenshots (appName TEXT)")
    }

    // The local agent API calls execute_sql with read_only; SQLite rejects the unknown column.
    let result = await ChatToolExecutor.executeSQL(
      ["query": "SELECT windowTitle FROM screenshots", "read_only": true],
      dbQueue: pool,
      expectedOwnerID: nil
    )

    // The local agent API reports a tool failure only for an "Error:" result; any other text is
    // returned to its clients as a successful (HTTP 200, ok: true) result.
    XCTAssertTrue(result.hasPrefix("Error: "), result)
  }

  func testExecuteSQLRendersStoredGRDBDateInPinnedLocalTimeWithZoneLabel() async throws {
    let directory = FileManager.default.temporaryDirectory
      .appendingPathComponent("execute-sql-datetime-localization-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: directory) }

    let pool = try DatabasePool(path: directory.appendingPathComponent("test.sqlite").path)
    // 2026-08-27T19:59:51Z — the exact UTC instant from #12321's repro.
    let utcInstant = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-08-27T19:59:51Z"))
    try await pool.write { db in
      try db.execute(sql: "CREATE TABLE screenshots (appName TEXT, timestamp DATETIME NOT NULL)")
      try db.execute(
        sql: "INSERT INTO screenshots (appName, timestamp) VALUES (?, ?)",
        arguments: ["Claude", utcInstant]
      )
    }

    let timeZone = try XCTUnwrap(TimeZone(identifier: "America/New_York"))
    let result = await ChatToolExecutor.executeSQL(
      ["query": "SELECT appName, timestamp FROM screenshots"],
      dbQueue: pool,
      expectedOwnerID: nil,
      timeZone: timeZone
    )

    XCTAssertTrue(
      result.contains("2026-08-27 3:59:51 PM"),
      "expected pinned local+zone rendering in result:\n\(result)"
    )
    XCTAssertTrue(result.contains("(America/New_York)"))
    XCTAssertFalse(result.contains("2026-08-27 19:59:51"))
  }

  func testExecuteSQLRejectsProjectedLocaltimeButAllowsUTCBoundaryConversion() async throws {
    let directory = FileManager.default.temporaryDirectory
      .appendingPathComponent("execute-sql-localtime-projection-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: directory) }

    let pool = try DatabasePool(path: directory.appendingPathComponent("test.sqlite").path)
    try await pool.write { db in
      try db.execute(sql: "CREATE TABLE screenshots (timestamp DATETIME NOT NULL)")
      try db.execute(sql: "INSERT INTO screenshots VALUES (datetime('now'))")
    }

    let utc = try XCTUnwrap(TimeZone(secondsFromGMT: 0))
    let boundaryResult = await ChatToolExecutor.executeSQL(
      [
        "query": """
        SELECT timestamp FROM screenshots
        WHERE timestamp >= datetime('now', 'localtime', 'start of day', 'utc')
        """
      ],
      dbQueue: pool,
      expectedOwnerID: nil,
      timeZone: utc
    )
    XCTAssertFalse(boundaryResult.contains("keep timestamp result expressions in UTC"))
    XCTAssertTrue(boundaryResult.contains("timestamp"))

    let projectedResult = await ChatToolExecutor.executeSQL(
      ["query": "SELECT datetime(timestamp, 'localtime') AS timestamp FROM screenshots"],
      dbQueue: pool,
      expectedOwnerID: nil,
      timeZone: utc
    )
    XCTAssertTrue(projectedResult.contains("keep timestamp result expressions in UTC"))
  }

  /// "Screen Sharing in Chat" off: SQL may not read what was on the screen, however the statement
  /// is written, and everything else keeps working.
  func testExecuteSQLKeepsScreenTablesOutWhenSharingIsOff() async throws {
    let directory = FileManager.default.temporaryDirectory
      .appendingPathComponent("execute-sql-screen-sharing-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: directory) }

    let pool = try DatabasePool(path: directory.appendingPathComponent("test.sqlite").path)
    try await pool.write { db in
      try db.execute(
        sql: """
          CREATE TABLE screenshots (id INTEGER PRIMARY KEY, ocrText TEXT);
          INSERT INTO screenshots VALUES (1, 'made-up secret');
          CREATE VIRTUAL TABLE screenshots_fts USING fts5(ocrText);
          INSERT INTO screenshots_fts VALUES ('made-up secret');
          CREATE TABLE observations (id INTEGER PRIMARY KEY, contextSummary TEXT);
          INSERT INTO observations VALUES (1, 'made-up secret');
          CREATE VIEW recent AS SELECT ocrText FROM screenshots;
          CREATE TABLE action_items (id INTEGER PRIMARY KEY, description TEXT);
          INSERT INTO action_items VALUES (1, 'buy milk');
          """)
    }
    func run(_ query: String, allowed: Bool = false) async -> String {
      await ChatToolExecutor.executeSQL(
        ["query": query], dbQueue: pool, expectedOwnerID: nil, screenHistoryAllowed: allowed)
    }

    let screenQueries = [
      "SELECT ocrText FROM screenshots",
      "SELECT COUNT(*) FROM screenshots",
      "SELECT \"ocrText\" FROM \"SCREENSHOTS\"",
      "SELECT * FROM recent",
      "SELECT ocrText FROM screenshots_fts WHERE screenshots_fts MATCH 'secret'",
      "SELECT contextSummary FROM observations",
      "WITH s AS (SELECT ocrText FROM screenshots) SELECT * FROM s",
      "SELECT description, (SELECT ocrText FROM screenshots) FROM action_items",
      "INSERT INTO action_items (description) SELECT ocrText FROM screenshots",
    ]
    for query in screenQueries {
      let blocked = await run(query)
      XCTAssertTrue(blocked.contains("screenshot_sharing_disabled"), "\(query) returned: \(blocked)")
      XCTAssertFalse(blocked.contains("made-up secret"), query)
    }
    let tasks = await run("SELECT description FROM action_items")
    XCTAssertTrue(tasks.contains("buy milk"), tasks)
    let taskCount = await run("SELECT COUNT(*) AS n FROM action_items")
    XCTAssertTrue(taskCount.contains("1"), "the refused copy must not have been written: \(taskCount)")
    XCTAssertFalse(taskCount.contains("screenshot_sharing_disabled"))
    let update = await run("UPDATE action_items SET description = 'buy bread' WHERE id = 1")
    XCTAssertEqual(update, "OK: 1 row(s) affected")
    let allowed = await run("SELECT substr(ocrText, 1, 200) AS preview FROM screenshots", allowed: true)
    XCTAssertTrue(allowed.contains("made-up secret"), allowed)
  }

  func testSQLAuthorizationIsOutsideSwiftPhysicalPreconditions() {
    XCTAssertEqual(
      ChatToolExecutor.physicalExecutionPrecondition(toolName: "execute_sql"),
      .satisfied
    )
  }

  func testExecuteSQLBindsDMLParametersAndPersistsMutations() async throws {
    let directory = FileManager.default.temporaryDirectory
      .appendingPathComponent("execute-sql-parameters-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: directory) }

    let pool = try DatabasePool(path: directory.appendingPathComponent("test.sqlite").path)
    try await pool.write { db in
      try db.execute(sql: "CREATE TABLE probe (person TEXT PRIMARY KEY, note TEXT NOT NULL)")
    }

    let insertResult = await ChatToolExecutor.executeSQL(
      ["query": "INSERT INTO probe (person, note) VALUES (?, ?)", "parameters": ["O'Connor", "created"]],
      dbQueue: pool,
      expectedOwnerID: nil
    )
    XCTAssertEqual(insertResult, "OK: 1 row(s) affected")
    let noteAfterInsert = try await pool.read { db in
      try String.fetchOne(db, sql: "SELECT note FROM probe WHERE person = ?", arguments: ["O'Connor"])
    }
    XCTAssertEqual(noteAfterInsert, "created")

    let updateResult = await ChatToolExecutor.executeSQL(
      ["query": "UPDATE probe SET note = ? WHERE person = ?", "parameters": ["updated", "O'Connor"]],
      dbQueue: pool,
      expectedOwnerID: nil
    )
    XCTAssertEqual(updateResult, "OK: 1 row(s) affected")
    let noteAfterUpdate = try await pool.read { db in
      try String.fetchOne(db, sql: "SELECT note FROM probe WHERE person = ?", arguments: ["O'Connor"])
    }
    XCTAssertEqual(noteAfterUpdate, "updated")

    let unsafeUpdateResult = await ChatToolExecutor.executeSQL(
      ["query": "UPDATE probe SET note = ?", "parameters": ["unsafe"]],
      dbQueue: pool,
      expectedOwnerID: nil
    )
    XCTAssertEqual(unsafeUpdateResult, "Error: UPDATE without WHERE clause is not allowed")
    let noteAfterRejectedUpdate = try await pool.read { db in
      try String.fetchOne(db, sql: "SELECT note FROM probe WHERE person = ?", arguments: ["O'Connor"])
    }
    XCTAssertEqual(noteAfterRejectedUpdate, "updated")

    let deleteResult = await ChatToolExecutor.executeSQL(
      ["query": "DELETE FROM probe WHERE person = ?", "parameters": ["O'Connor"]],
      dbQueue: pool,
      expectedOwnerID: nil
    )
    XCTAssertEqual(deleteResult, "OK: 1 row(s) affected")
    let remainingRows = try await pool.read { db in
      try Int.fetchOne(db, sql: "SELECT COUNT(*) FROM probe")
    }
    XCTAssertEqual(remainingRows, 0)
  }

  func testPostDMLOwnerRevocationRollsBackPrimarySQLWrite() async throws {
    let directory = FileManager.default.temporaryDirectory
      .appendingPathComponent("owner-bound-sql-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: directory) }

    let pool = try DatabasePool(path: directory.appendingPathComponent("test.sqlite").path)
    try await pool.write { db in
      try db.execute(sql: "CREATE TABLE probe (value TEXT NOT NULL)")
    }
    let observer = SQLTransactionObserver()
    pool.add(transactionObserver: observer, extent: .nextTransaction)
    // Initial guard, lease admission, and in-transaction preflight pass. The
    // fourth check runs after INSERT and deliberately revokes authorization.
    let authorization = OwnerAuthorizationSequence(allowedChecks: 3)

    let result = try await ChatToolExecutor.executeWriteQuery(
      "INSERT INTO probe(value) VALUES ('must-roll-back')",
      dbQueue: pool,
      expectedOwnerID: "owner-a",
      ownerIsCurrent: { _ in authorization.isCurrent() }
    )

    XCTAssertEqual(result, ChatToolExecutor.authorizedOwnerChangedResult())
    let count = try await pool.read { db in
      try Int.fetchOne(db, sql: "SELECT COUNT(*) FROM probe") ?? -1
    }
    XCTAssertEqual(count, 0)
    let transaction = observer.snapshot()
    XCTAssertTrue(transaction.observedDML, "the production SQL DML must execute before revocation")
    XCTAssertFalse(transaction.committed)
    XCTAssertTrue(transaction.rolledBack, "the post-DML authorization check must roll back")
  }

  @MainActor
  func testEffectiveOwnerTransitionWaitsThroughPhysicalSQLCommit() async throws {
    let directory = FileManager.default.temporaryDirectory
      .appendingPathComponent("owner-commit-fence-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: directory) }

    let pool = try DatabasePool(path: directory.appendingPathComponent("test.sqlite").path)
    try await pool.write { db in
      try db.execute(sql: "CREATE TABLE probe (value TEXT NOT NULL)")
    }
    let observer = SQLTransactionObserver(blocksCommit: true)
    pool.add(transactionObserver: observer, extent: .nextTransaction)

    let suiteName = "OwnerCommitFence.\(UUID().uuidString)"
    let defaults = try XCTUnwrap(UserDefaults(suiteName: suiteName))
    defer { defaults.removePersistentDomain(forName: suiteName) }
    defaults.set("owner-a", forKey: .authUserId)
    let defaultsReference = OwnerFenceDefaultsReference(value: defaults)

    let writeTask = Task.detached {
      try await ChatToolExecutor.executeWriteQuery(
        "INSERT INTO probe(value) VALUES ('committed-for-owner-a')",
        dbQueue: pool,
        expectedOwnerID: "owner-a",
        ownerIsCurrent: { expectedOwnerID in
          RuntimeOwnerIdentity.currentOwnerId(
            defaults: defaultsReference.value,
            allowAutomationOverride: true
          ) == expectedOwnerID
        }
      )
    }

    await observer.waitUntilWillCommit()
    let transitionTask = Task { @MainActor in
      await RuntimeOwnerIdentity.applyAutomationOwnerOverride(
        "owner-b",
        defaults: defaultsReference.value
      )
    }
    await EffectiveOwnerTransitionFence.shared.waitUntilTransitionIsPending()

    XCTAssertNil(defaults.string(forKey: .automationOwnerOverride))
    XCTAssertEqual(defaults.string(forKey: .authUserId), "owner-a")

    observer.allowCommit()
    _ = try await writeTask.value
    _ = await transitionTask.value

    let count = try await pool.read { db in
      try Int.fetchOne(db, sql: "SELECT COUNT(*) FROM probe") ?? -1
    }
    XCTAssertEqual(count, 1)
    XCTAssertEqual(defaults.string(forKey: .automationOwnerOverride), "owner-b")
    let transaction = observer.snapshot()
    XCTAssertTrue(transaction.observedDML)
    XCTAssertTrue(transaction.committed)
    XCTAssertFalse(transaction.rolledBack)
  }

  @MainActor
  func testKernelStampedReadOnlySQLRejectsPhysicalMutationInput() async {
    await Self.establishStandardOwner("sql-owner")
    let result = await ChatToolExecutor.execute(
      ToolCall(
        name: "execute_sql",
        arguments: [
          "query": "UPDATE action_items SET completed = 1 WHERE id = 42",
          "read_only": true,
        ],
        thoughtSignature: nil
      ),
      expectedOwnerID: "sql-owner"
    )

    XCTAssertEqual(
      result,
      "Error: this SQL surface is read-only. Use SELECT or read-only WITH queries."
    )
  }

  private static func establishStandardOwner(_ ownerID: String?) async {
    let bootstrapOwner = "chat-tool-sql-owner-bootstrap"
    await Self.transitionStandardOwner(to: ownerID == bootstrapOwner ? nil : bootstrapOwner)
    await Self.transitionStandardOwner(to: ownerID)
  }

  private static func transitionStandardOwner(to ownerID: String?) async {
    do {
      try await RuntimeOwnerIdentity.performEffectiveOwnerTransition(
        defaults: .standard,
        allowAutomationOverride: false,
        plannedNextOwner: { _, _ in ownerID },
        quiesceVoice: { _, _ in },
        revokeKernelOwner: { _, _ in },
        retargetLocalStorage: { _, _ in },
        ownerDidChange: {}
      ) { defaults in
        defaults.removeObject(forKey: .automationOwnerOverride)
        defaults.removeObject(forKey: .automationOwnerABackup)
        if let ownerID {
          defaults.set(ownerID, forKey: .authUserId)
        } else {
          defaults.removeObject(forKey: .authUserId)
        }
      }
    } catch {
      XCTFail("owner transition failed: \(error)")
    }
  }

  private func restoreOriginalOwnerDefaults() async {
    let authOwner = originalAuthOwner
    let ownerOverride = originalOwnerOverride
    let ownerBackup = originalOwnerBackup
    let effectiveOwner =
      ownerOverride?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty == false
      ? ownerOverride
      : authOwner
    await Self.transitionStandardOwner(to: "chat-tool-sql-owner-restore")
    do {
      try await RuntimeOwnerIdentity.performEffectiveOwnerTransition(
        defaults: .standard,
        allowAutomationOverride: true,
        plannedNextOwner: { _, _ in effectiveOwner },
        quiesceVoice: { _, _ in },
        revokeKernelOwner: { _, _ in },
        retargetLocalStorage: { _, _ in },
        ownerDidChange: {}
      ) { defaults in
        for (key, value) in [
          (DefaultsKey.authUserId, authOwner),
          (DefaultsKey.automationOwnerOverride, ownerOverride),
          (DefaultsKey.automationOwnerABackup, ownerBackup),
        ] {
          if let value {
            defaults.set(value, forKey: key.rawValue)
          } else {
            defaults.removeObject(forKey: key.rawValue)
          }
        }
      }
    } catch {
      XCTFail("owner restoration failed: \(error)")
    }
  }
}
