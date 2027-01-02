import Foundation
@preconcurrency import GRDB

extension TranscriptionStorage {
  @discardableResult
  func updateLiveSpeakerAssignment(
    sessionId: Int64,
    speakerId: Int,
    personId: String
  ) async throws -> Int {
    let db = try await ensureInitialized()
    return try await db.write { database -> Int in
      try database.execute(
        sql: """
          UPDATE transcription_segments
          SET isUser = ?, personId = ?, speakerLabelSource = 'manual'
          WHERE sessionId = ? AND speaker = ?
          """,
        arguments: [false, personId, sessionId, speakerId]
      )
      return database.changesCount
    }
  }

  /// Replaces backend-owned transcript fields while preserving existing local speaker assignments.
  /// Skips when incoming segments are empty to avoid wiping locally-cached data
  /// (list endpoints often return conversations without transcript segments).
  func upsertSegmentsFromServerConversation(
    _ conversation: ServerConversation,
    sessionId: Int64,
    cacheScope: ConversationCacheWriteScope? = nil,
    cacheGeneration: Int? = nil
  ) async throws {
    guard conversation.transcriptSegmentsIncluded || conversation.isLocked else { return }

    let db = try await ensureInitialized()

    try await db.write { database in
      try withConversationCacheScope(cacheScope, generation: cacheGeneration) {
        guard var session = try TranscriptionSessionRecord.fetchOne(database, key: sessionId), !session.deleted else {
          return
        }
        if session.localUploadGuard == .recovered {
          guard session.backendId == conversation.id, !conversation.isFromCache else { return }
          if let cached = session.serverUpdatedAt, let incoming = conversation.updatedAt, incoming < cached { return }
          // A verified copy follows later server corrections. Its guard only silences meeting alerts.
          if conversation.isLocked || conversation.transcriptSegments.isEmpty {
            try database.execute(sql: "DELETE FROM transcription_segments WHERE sessionId = ?", arguments: [sessionId])
            return
          }
        }
        guard !conversation.transcriptSegments.isEmpty else { return }
        let existingSegments =
          try TranscriptionSegmentRecord
          .filter(Column("sessionId") == sessionId)
          .order(Column("segmentOrder").asc)
          .fetchAll(database)
        if session.protectsLocalWords {
          guard session.backendSynced, session.backendId == conversation.id,
            LocalUploadReceipt.covers(existingSegments, with: conversation)
          else { return }
          // Release protection only in the transaction that installs a complete server copy.
          if session.localUploadGuard == .awaitingWords {
            session.localUploadGuard = nil
            try session.update(database)
          }
        }
        var existingBySegmentId: [String: TranscriptionSegmentRecord] = [:]
        var existingByOrder: [Int: TranscriptionSegmentRecord] = [:]
        for segment in existingSegments {
          if let segmentId = segment.segmentId {
            existingBySegmentId[segmentId] = segment
          }
          existingByOrder[segment.segmentOrder] = segment
        }

        // Delete existing segments for this session
        try database.execute(
          sql: "DELETE FROM transcription_segments WHERE sessionId = ?",
          arguments: [sessionId]
        )

        // Insert new segments
        for (index, segment) in conversation.transcriptSegments.enumerated() {
          var record = TranscriptionSegmentRecord.from(segment, sessionId: sessionId, segmentOrder: index)
          let exact = segment.backendId.flatMap { existingBySegmentId[$0] }
          if let existing = exact ?? existingByOrder[index], existing.hasSpeakerAssignment {
            record.isUser = existing.isUser
            record.personId = existing.personId
            record.speakerLabelSource = existing.speakerLabelSource
          }
          _ = try record.inserted(database)
        }

        log("TranscriptionStorage: Upserted \(conversation.transcriptSegments.count) segments for session \(sessionId)")
      }
    }
    if let session = try await getSession(id: sessionId), session.status == .completed {
      LocalEmbeddingIndexer.scheduleFinalizedSessionIndex(sessionId: sessionId)
    }
  }

}
