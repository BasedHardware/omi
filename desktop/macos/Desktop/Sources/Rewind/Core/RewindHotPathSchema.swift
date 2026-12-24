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
}
