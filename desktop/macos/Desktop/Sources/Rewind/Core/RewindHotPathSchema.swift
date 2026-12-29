@preconcurrency import GRDB

/// Indexes and trigger scopes for queries that run on a timer or on every captured frame.
///
/// A frame row is about 20 KB once it has OCR layout and a vector, so any of these queries that
/// falls back to a table scan reads the whole retained history off disk each time.
enum RewindHotPathSchema {
  /// Registered after every other migration; append new steps at the end. Only steps that do not
  /// read the frame table belong here, because migrations finish before the app can use its data.
  static func registerMigrations(on migrator: inout DatabaseMigrator) {
    migrator.registerMigration("scopeFTSUpdateTriggers") { db in
      try scopeScreenshotFTSUpdateTrigger(db)
      try RewindFTSDefinition.actionItems.installUpdateTrigger(in: db)
    }
    migrator.registerMigration("indexConversationPageAndFrameReferences") { db in
      try installConversationPageIndex(db)
      try installFrameReferenceIndexes(db)
    }
  }

  /// A frame is written several more times after OCR: its vector, its battery flag and each delivery
  /// state. The old trigger re-tokenized the whole OCR text on every one of those writes.
  static func scopeScreenshotFTSUpdateTrigger(_ db: Database) throws {
    try db.execute(
      sql: """
        DROP TRIGGER IF EXISTS screenshots_au;
        CREATE TRIGGER screenshots_au
        AFTER UPDATE OF ocrText, windowTitle, appName ON screenshots BEGIN
            INSERT INTO screenshots_fts(screenshots_fts, rowid, ocrText, windowTitle, appName)
            VALUES ('delete', old.id, old.ocrText, old.windowTitle, old.appName);
            INSERT INTO screenshots_fts(rowid, ocrText, windowTitle, appName)
            VALUES (new.id, new.ocrText, new.windowTitle, new.appName);
        END;
        """)
  }

  /// The conversation list reads the newest page of a table whose rows carry the full summary.
  /// `discarded` lets the list's count stay inside the index.
  static func installConversationPageIndex(_ db: Database) throws {
    try db.execute(
      sql: "CREATE INDEX idx_sessions_newest ON transcription_sessions(backendSynced, deleted, startedAt, discarded)")
  }

  /// Deleting a frame clears `screenshotId` on the tasks that cite it. Without an index SQLite
  /// scanned every task once per deleted frame, holding the writer for the whole retention cleanup.
  static func installFrameReferenceIndexes(_ db: Database) throws {
    try db.execute(
      sql: """
        CREATE INDEX idx_action_items_screenshot ON action_items(screenshotId) WHERE screenshotId IS NOT NULL;
        CREATE INDEX idx_staged_tasks_screenshot ON staged_tasks(screenshotId) WHERE screenshotId IS NOT NULL;
        """)
  }

  // MARK: - Frame indexes

  /// Indexes over the frame table, built once in the background (`buildFrameIndexes`). The queries
  /// that use them are correct without them, only slower.
  ///
  /// SQLite uses a partial index only when the query repeats its `WHERE` terms as literals, so those
  /// queries spell out the states instead of binding them.
  static let frameIndexes: [(name: String, sql: String)] = [
    // The delivery sweep runs once a minute. Two of every three frames never get OCR and stay
    // pending for as long as they are retained; these two hold only rows the sweep can act on.
    (
      "idx_screenshots_text_delivery",
      "ON screenshots(id) WHERE screenActivitySyncState = 0 AND ocrText IS NOT NULL"
    ),
    (
      "idx_screenshots_vector_delivery",
      "ON screenshots(id) WHERE screenActivitySyncState = 1 AND embedding IS NOT NULL"
    ),
    // Battery catch-up looks for a handful of flagged frames.
    ("idx_screenshots_battery_skipped", "ON screenshots(timestamp) WHERE skippedForBattery = 1"),
    // Frames the sweep kept that lack a vector: `RewindDatabase.compactedScreenshotVectorGapSQL`.
    (
      "idx_screenshots_missing_winner_vector",
      "ON screenshots(id) WHERE embedding IS NULL AND ocrText IS NOT NULL AND screenActivitySyncState <> 3"
    ),
  ]

  /// Held every pending frame, most of the history; the two delivery indexes replace it.
  private static let replacedIndex = "idx_screenshots_screen_activity_sync"

  static func createFrameIndex(_ index: (name: String, sql: String), in db: Database) throws {
    try db.execute(sql: "CREATE INDEX IF NOT EXISTS \(index.name) \(index.sql)")
  }

  /// Every index over the frame table costs a read of the whole table, which took over ten seconds
  /// on a cold 60-day history. The read happens first, on a reader; the builds then run from the
  /// file cache, one short write each, so capture is not held up for the total.
  static func buildFrameIndexes(in database: any DatabaseWriter) async throws {
    let existing = try await database.read { db in
      Set(try String.fetchAll(db, sql: "SELECT name FROM sqlite_master WHERE type = 'index'"))
    }
    let missing = frameIndexes.filter { !existing.contains($0.name) }
    guard !missing.isEmpty || existing.contains(replacedIndex) else { return }
    _ = try await database.read { db in
      try Int.fetchOne(db, sql: "SELECT COUNT(*) FROM screenshots NOT INDEXED WHERE screenActivitySyncState = 0")
    }
    for index in missing {
      try Task.checkCancellation()
      try await database.write { try createFrameIndex(index, in: $0) }
    }
    try await database.write { try $0.execute(sql: "DROP INDEX IF EXISTS \(replacedIndex)") }
  }
}

extension RewindDatabase {
  /// A literal flag, so SQLite can match the partial index idx_screenshots_battery_skipped.
  static func batterySkippedRequest(limit: Int) -> QueryInterfaceRequest<Screenshot> {
    Screenshot.filter(sql: "skippedForBattery = 1").order(Column("timestamp").asc).limit(limit)
  }

  /// Safe to call on every launch; an interrupted build resumes at the next one.
  func buildFrameIndexesIfNeeded() async {
    guard let database = getDatabaseQueue() else { return }
    do {
      try await RewindHotPathSchema.buildFrameIndexes(in: database)
    } catch {
      log("RewindDatabase: Frame index build deferred to the next launch: \(error)")
    }
  }
}
