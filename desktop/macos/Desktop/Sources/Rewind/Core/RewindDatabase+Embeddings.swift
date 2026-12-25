import Foundation
@preconcurrency import GRDB

/// Screenshot embedding storage: the blobs Rewind's semantic search pass reads. Omi no longer
/// creates new cloud vectors for screen text; stored ones stay searchable.
///
/// Split out of `RewindDatabase.swift` so the embedding surface can be read on its own; these are
/// the same actor-isolated methods, reaching the pool through `getDatabaseQueue()` because the
/// stored property is file-private to the main declaration.
extension RewindDatabase {

  /// Shared completed-bucket winner grain for local vector projections.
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
}
