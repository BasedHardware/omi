import Foundation
import GRDB

extension ServerMemory {
  /// Whether every source this memory still names is one of `conversations`.
  /// A memory that names no source at all, or any other one, is not.
  func comesOnly(from conversations: Set<String>) -> Bool {
    var sources = evidence.filter { ($0.redactionStatus ?? "active") == "active" }.map(\.sourceId)
    if let conversationId { sources.append(conversationId) }
    return !sources.isEmpty && sources.allSatisfy { $0.map(conversations.contains) ?? false }
  }
}

/// The server can list a memory for a while after its conversation was deleted,
/// and keeps one that also has another source. Both follow from the sources it names.
extension MemoryStorage {
  static func deletedConversationIDs(in database: Database) throws -> Set<String> {
    try String.fetchSet(
      database, sql: "SELECT backendId FROM transcription_sessions WHERE deleted = 1 AND backendId IS NOT NULL")
  }

  /// Hides the memories whose only source is a deleted conversation. `updatedAt`
  /// stays as it is, so the server's copy still counts as the newer one and can
  /// bring a memory back when it names another source.
  @discardableResult
  func hideMemories(ofDeletedConversation conversationId: String) async throws -> Int {
    let db = try await ensureInitialized()
    let hidden = try await db.write { database -> [MemoryRecord] in
      let deleted = try Self.deletedConversationIDs(in: database).union([conversationId])
      let hidden =
        try MemoryRecord
        .filter(Column("deleted") == false)
        .filter(Column("conversationId") == conversationId || Column("ledgerEvidenceJson").like("%\(conversationId)%"))
        .fetchAll(database)
        .filter { $0.toServerMemory()?.comesOnly(from: deleted) ?? true }
      try MemoryRecord.filter(keys: hidden.compactMap(\.id)).updateAll(database, Column("deleted").set(to: true))
      return hidden
    }
    if !hidden.isEmpty {
      await SiriIndexHooks.memoriesDeleted(hidden.compactMap(\.backendId))
      HomeKnowledgeCountInvalidation.post()
    }
    return hidden.count
  }
}
