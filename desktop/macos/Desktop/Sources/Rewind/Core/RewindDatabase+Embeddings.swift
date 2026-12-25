import Foundation
@preconcurrency import GRDB

/// Screenshot embedding storage: the blobs Rewind's semantic search pass reads, and the backfill
/// bookkeeping that fills them in for frames captured before embedding existed.
///
/// Split out of `RewindDatabase.swift` so the embedding surface can be read on its own; these are
/// the same actor-isolated methods, reaching the pool through `getDatabaseQueue()` because the
/// stored property is file-private to the main declaration.
extension RewindDatabase {

  /// Shared completed-bucket winner grain for cloud and local vector projections.
  static let compactedScreenshotRankingSQL = """
            SELECT id, ocrText, appName, windowTitle, embedding,
                   ROW_NUMBER() OVER (
                     PARTITION BY appName, COALESCE(windowTitle, ''),
                                  CAST(strftime('%s', timestamp) AS INTEGER) / 300
                     ORDER BY LENGTH(ocrText) DESC, id DESC
                   ) AS bucketRank
            FROM screenshots
            WHERE ocrText IS NOT NULL
              AND LENGTH(ocrText) >= 20
              AND (CAST(strftime('%s', timestamp) AS INTEGER) / 300 + 1) * 300 <= ?
    """

  /// Completed-bucket winners that still have no vector, as a `FROM`/`WHERE` over alias `c`.
  /// Binds the closed-bucket cutoff epoch.
  ///
  /// Ranking the whole history to find these read every retained OCR row, several seconds on a
  /// long history. The delivery sweep already marks bucket losers `compacted` (3), so only rows it
  /// kept can be winners, and each of those is compared with the rows of its own five minutes.
  /// The unary `+` keeps SQLite on the timestamp index; without it, it walks every row of the app.
  static let compactedScreenshotVectorGapSQL = """
        FROM screenshots c
        WHERE c.embedding IS NULL
          AND c.ocrText IS NOT NULL
          AND c.screenActivitySyncState <> 3
          AND LENGTH(c.ocrText) >= 20
          AND (CAST(strftime('%s', c.timestamp) AS INTEGER) / 300 + 1) * 300 <= ?
          AND NOT EXISTS (
            SELECT 1 FROM screenshots b
            WHERE b.timestamp >= strftime(
                '%Y-%m-%d %H:%M:%S', CAST(strftime('%s', c.timestamp) AS INTEGER) / 300 * 300, 'unixepoch')
              AND b.timestamp < strftime(
                '%Y-%m-%d %H:%M:%S', (CAST(strftime('%s', c.timestamp) AS INTEGER) / 300 + 1) * 300, 'unixepoch')
              AND +b.appName = c.appName
              AND COALESCE(b.windowTitle, '') = COALESCE(c.windowTitle, '')
              AND b.ocrText IS NOT NULL
              AND (LENGTH(b.ocrText), b.id) > (LENGTH(c.ocrText), c.id)
          )
    """

  /// Store embedding BLOB for a screenshot
  func updateScreenshotEmbedding(id: Int64, embedding: Data) throws {
    guard let dbQueue = getDatabaseQueue() else {
      throw RewindError.databaseNotInitialized
    }

    try dbQueue.write { db in
      try db.execute(
        sql: "UPDATE screenshots SET embedding = ? WHERE id = ?",
        arguments: [embedding, id]
      )
    }
  }

  /// Final bounded admission check while the caller holds its per-row reservation.
  func screenshotIDsMissingEmbeddings(_ ids: Set<Int64>) throws -> Set<Int64> {
    guard !ids.isEmpty else { return [] }
    guard let dbQueue = getDatabaseQueue() else { throw RewindError.databaseNotInitialized }
    return try dbQueue.read { db in
      Set(
        try Int64.fetchAll(
          db,
          sql:
            "SELECT id FROM screenshots WHERE embedding IS NULL AND id IN (\(ids.map(String.init).joined(separator: ",")))"
        ))
    }
  }

  /// Get screenshots missing embeddings (for backfill)
  func getScreenshotsMissingEmbeddings(limit: Int = 100, olderThan cutoff: Date? = nil, excludingIDs: Set<Int64> = [])
    throws -> [(
      id: Int64, ocrText: String, appName: String, windowTitle: String?
    )]
  {
    guard let dbQueue = getDatabaseQueue() else {
      throw RewindError.databaseNotInitialized
    }

    return try dbQueue.read { db in
      try Row.fetchAll(
        db,
        sql: """
              SELECT id, ocrText, appName, windowTitle FROM screenshots
              WHERE embedding IS NULL AND ocrText IS NOT NULL AND LENGTH(ocrText) >= 20
              AND (? IS NULL OR (CAST(strftime('%s', timestamp) AS INTEGER) / 300 + 1) * 300 <= ?)
                AND id NOT IN (\(excludingIDs.map(String.init).joined(separator: ",")))
              ORDER BY id LIMIT ?
          """,
        arguments: [
          cutoff.map { Int64($0.timeIntervalSince1970.rounded(.down)) },
          cutoff.map { Int64($0.timeIntervalSince1970.rounded(.down)) }, limit,
        ]
      ).compactMap { row in
        guard let id: Int64 = row["id"],
          let ocrText: String = row["ocrText"],
          let appName: String = row["appName"]
        else { return nil }
        let windowTitle: String? = row["windowTitle"]
        return (id: id, ocrText: ocrText, appName: appName, windowTitle: windowTitle)
      }
    }
  }

  /// Return only the longest OCR row in each completed five-minute (app, window) bucket.
  /// The query is repeatable and idempotent, so a failed batch can be retried without a cursor.
  /// `cutoff` admits a bucket only once the whole bucket has closed — ranking a partially
  /// visible bucket would embed one winner now and a different winner once the rest ages in.
  /// See `ScreenActivitySyncService.bucketEligibilityCutoffEpoch`.
  func getCompactedScreenshotsMissingEmbeddings(limit: Int = 100, olderThan cutoff: Date, excludingIDs: Set<Int64> = [])
    throws -> [(
      id: Int64, ocrText: String, appName: String, windowTitle: String?
    )]
  {
    guard let dbQueue = getDatabaseQueue() else {
      throw RewindError.databaseNotInitialized
    }

    return try dbQueue.read { db in
      try Row.fetchAll(
        db,
        sql: """
          SELECT c.id, c.ocrText, c.appName, c.windowTitle
          \(Self.compactedScreenshotVectorGapSQL)
            AND c.id NOT IN (\(excludingIDs.map(String.init).joined(separator: ",")))
          ORDER BY c.id
          LIMIT ?
          """,
        arguments: [Int64(cutoff.timeIntervalSince1970.rounded(.down)), limit]
      ).compactMap { row in
        guard let id: Int64 = row["id"],
          let ocrText: String = row["ocrText"],
          let appName: String = row["appName"]
        else { return nil }
        let windowTitle: String? = row["windowTitle"]
        return (id: id, ocrText: ocrText, appName: appName, windowTitle: windowTitle)
      }
    }
  }

  /// Read screenshot embedding BLOBs in batches for disk-based vector search
  /// Reads embeddings newest-first, over an optionally unbounded range.
  ///
  /// **Newest-first, and the dates are optional, for the same reason.** The semantic pass over
  /// these blobs is a linear scan the caller has to be able to stop early; ordering ascending meant
  /// a bounded scan of an all-time range would spend its whole budget on the *oldest* frames in the
  /// database and never reach anything the user might plausibly be looking for. Descending `id` is
  /// capture order reversed — the same order the timeline reads in — so a caller that stops after N
  /// batches has scanned the most recent N frames.
  func readEmbeddingBatch(
    startDate: Date? = nil, endDate: Date? = nil, appFilter: String? = nil, limit: Int = 5000, offset: Int = 0
  )
    throws -> [(screenshotId: Int64, embedding: Data)]
  {
    guard let dbQueue = getDatabaseQueue() else {
      throw RewindError.databaseNotInitialized
    }

    return try dbQueue.read { db in
      var sql = """
            SELECT id, embedding FROM screenshots
            WHERE embedding IS NOT NULL
        """
      var arguments: [DatabaseValueConvertible] = []

      if let startDate {
        sql += " AND timestamp >= ?"
        arguments.append(startDate)
      }
      if let endDate {
        sql += " AND timestamp <= ?"
        arguments.append(endDate)
      }

      if let app = appFilter {
        sql += " AND appName = ?"
        arguments.append(app)
      }

      sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
      arguments.append(limit)
      arguments.append(offset)

      return try Row.fetchAll(db, sql: sql, arguments: StatementArguments(arguments)).compactMap { row in
        guard let id: Int64 = row["id"],
          let embedding: Data = row["embedding"]
        else { return nil }
        return (screenshotId: id, embedding: embedding)
      }
    }
  }

  /// Check screenshot embedding backfill status
  func getScreenshotEmbeddingBackfillStatus() throws -> (completed: Bool, processedCount: Int) {
    guard let dbQueue = getDatabaseQueue() else {
      throw RewindError.databaseNotInitialized
    }

    return try dbQueue.read { db in
      let completed =
        try Int64.fetchOne(
          db,
          sql: """
                SELECT completed FROM migration_status WHERE name = 'screenshot_embedding_backfill'
            """) ?? 1
      let processedCount =
        try Int64.fetchOne(
          db,
          sql: """
                SELECT COALESCE(processedCount, 0) FROM migration_status WHERE name = 'screenshot_embedding_backfill'
            """) ?? 0
      return (
        completed: completed == 1,
        processedCount: Int(processedCount)
      )
    }
  }

  /// Re-open a previously completed backfill when compacted, OCR-bearing rows still lack vectors.
  /// This repairs the historical completed=1/processedCount=0 state without scanning or enqueueing
  /// more than one bounded launch will consume.
  func rearmScreenshotEmbeddingBackfillIfNeeded(olderThan cutoff: Date, compacted: Bool = true) throws -> Bool {
    guard let dbQueue = getDatabaseQueue() else {
      throw RewindError.databaseNotInitialized
    }

    // Checked on a reader: this runs every few minutes and usually finds nothing, so it must not
    // hold the writer that capture needs.
    let cutoffEpoch = Int64(cutoff.timeIntervalSince1970.rounded(.down))
    let missingWinner = try dbQueue.read { db in
      if compacted {
        return try Bool.fetchOne(
          db, sql: "SELECT EXISTS(SELECT 1 \(Self.compactedScreenshotVectorGapSQL))", arguments: [cutoffEpoch])
          ?? false
      }
      // Uses idx_screenshots_missing_embedding; do not rank/scan the whole history
      // to reopen the Stable legacy path after a brief unknown grant.
      return try Bool.fetchOne(
        db,
        sql: """
          SELECT EXISTS(SELECT 1 FROM screenshots
            WHERE embedding IS NULL AND ocrText IS NOT NULL AND LENGTH(ocrText) >= 20
              AND (CAST(strftime('%s', timestamp) AS INTEGER) / 300 + 1) * 300 <= ? LIMIT 1)
          """, arguments: [cutoffEpoch]) ?? false
    }
    guard missingWinner else { return false }

    return try dbQueue.write { db in
      try db.execute(
        sql: """
          UPDATE migration_status
          SET completed = 0, processedCount = 0, startedAt = datetime('now'), completedAt = NULL
          WHERE name = 'screenshot_embedding_backfill' AND completed = 1
          """)
      return db.changesCount > 0
    }
  }

  /// Update screenshot embedding backfill progress
  func updateScreenshotEmbeddingBackfillStatus(completed: Bool, processedCount: Int) throws {
    guard let dbQueue = getDatabaseQueue() else {
      throw RewindError.databaseNotInitialized
    }

    try dbQueue.write { db in
      try db.execute(
        sql: """
              UPDATE migration_status
              SET completed = ?, processedCount = ?, completedAt = CASE WHEN ? = 1 THEN datetime('now') ELSE NULL END
              WHERE name = 'screenshot_embedding_backfill'
          """, arguments: [completed ? 1 : 0, processedCount, completed ? 1 : 0])
    }
  }
}
