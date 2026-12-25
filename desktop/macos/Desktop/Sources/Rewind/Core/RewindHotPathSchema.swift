@preconcurrency import GRDB

/// Indexes and trigger scopes for queries that run on a timer or on every captured frame.
///
/// A frame row is about 20 KB once it has OCR layout and a vector, so any of these queries that
/// falls back to a table scan reads the whole retained history off disk each time.
enum RewindHotPathSchema {
  /// Registered after every other migration; append new steps at the end.
  static func registerMigrations(on migrator: inout DatabaseMigrator) {
    migrator.registerMigration("narrowScreenActivitySyncIndex") { db in
      try installScreenActivityDeliveryIndexes(db)
    }
    migrator.registerMigration("scopeFTSUpdateTriggers") { db in
      try scopeScreenshotFTSUpdateTrigger(db)
      try RewindFTSDefinition.actionItems.installUpdateTrigger(in: db)
    }
    migrator.registerMigration("indexHistoryReads") { db in
      try installHistoryReadIndexes(db)
    }
    migrator.registerMigration("indexMissingWinnerVectors") { db in
      try installMissingVectorIndex(db)
    }
    migrator.registerMigration("indexFrameReferences") { db in
      try installFrameReferenceIndexes(db)
    }
  }

  /// The delivery sweep runs once a minute. Two of every three frames never get OCR and so stay
  /// `pending` for as long as they are retained, which made the previous `(state, id)` index hold
  /// most of the history. These hold only rows the sweep can act on.
  ///
  /// SQLite uses a partial index only when the query repeats its `WHERE` terms as literals, so
  /// `ScreenActivitySyncService` spells out these states instead of binding them.
  static func installScreenActivityDeliveryIndexes(_ db: Database) throws {
    try db.execute(
      sql: """
        CREATE INDEX idx_screenshots_text_delivery ON screenshots(id)
        WHERE screenActivitySyncState = 0 AND ocrText IS NOT NULL;
        CREATE INDEX idx_screenshots_vector_delivery ON screenshots(id)
        WHERE screenActivitySyncState = 1 AND embedding IS NOT NULL;
        DROP INDEX IF EXISTS idx_screenshots_screen_activity_sync;
        """)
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

  /// Battery catch-up looks for a handful of flagged frames, and the flag is stored after each
  /// row's OCR layout and vector. The conversation list reads the newest page of a table whose rows
  /// carry the full summary; `discarded` lets the list's count stay inside the index.
  static func installHistoryReadIndexes(_ db: Database) throws {
    try db.execute(
      sql: """
        CREATE INDEX idx_screenshots_battery_skipped ON screenshots(timestamp)
        WHERE skippedForBattery = 1;
        CREATE INDEX idx_sessions_newest ON transcription_sessions(backendSynced, deleted, startedAt, discarded);
        """)
  }

  /// Frames the sweep kept that still lack a vector, for the five-minute recovery check.
  /// See `RewindDatabase.compactedScreenshotVectorGapSQL`.
  static func installMissingVectorIndex(_ db: Database) throws {
    try db.execute(
      sql: """
        CREATE INDEX idx_screenshots_missing_winner_vector ON screenshots(id)
        WHERE embedding IS NULL AND ocrText IS NOT NULL AND screenActivitySyncState <> 3;
        """)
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
}
