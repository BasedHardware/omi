// Decides which saved memories may be given to an AI model.
//
// A memory made from an app the person has excluded stays on this Mac and in the list of memories, but its text
// goes to no model. Every place that hands memories to a model asks here, so they can't disagree.

import Foundation
@preconcurrency import GRDB

/// The apps kept out of Omi right now.
struct AppExclusions: Sendable {
  private static let defaults = Set(RewindSettings.defaultExcludedApps.map(key))
  private let names: Set<String>
  /// The person excluded at least one app. The list Omi comes with doesn't count.
  let addedByPerson: Bool

  init(apps: Set<String>) {
    names = Set(apps.map(Self.key))
    addedByPerson = !names.isSubset(of: Self.defaults)
  }

  static var current: AppExclusions { AppExclusions(apps: RewindSettings.shared.allExcludedApps) }

  func contains(_ app: String) -> Bool { names.contains(Self.key(app)) }

  static func key(_ app: String) -> String {
    app.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
  }
}

enum MemorySharing {
  /// 2026-07-01 UTC. Versions before 0.11.428 (May 28) also made memories from apps on Omi's own exclusion list. A
  /// memory from before this day that doesn't name its app could be one of those.
  static let unnamedAppsAllowedSince = Date(timeIntervalSince1970: 1_782_864_000)

  /// Where the server says a memory came from when that wasn't a screen: said, typed, or connected by the person.
  private static let knownSources: Set<String> = [
    "agent_chat", "agent_chat_correction", "apple_notes", "conversation", "explicit_user_correction",
    "explicit_user_reopen", "explicit_user_revert", "explicit_user_statement", "files", "gmail", "google_calendar",
    "limitless", "local_files", "manual", "manual_edit", "mcp", "voice_transcript",
  ]
  private static let screenSources: Set<String> = ["screen", "screenshot_ocr"]

  /// `frameApp` is the app of the picture the memory was made from, while that picture is still kept.
  static func allows(_ memory: MemoryRecord, frameApp: String?, exclusions: AppExclusions) -> Bool {
    let apps = appNames(of: memory) + [frameApp].compactMap { $0 }
    if apps.contains(where: exclusions.contains) { return false }

    let sources = MemoryLedgerEvidence.decode(memory.ledgerEvidenceJson)
    if MemoryLedgerEvidence.state(memory.ledgerEvidenceJson) != .invalid {
      let unnamed = sources.filter { !isKnown($0.sourceType) }
      // One name can stand for one source, not for several joined into one memory.
      if !apps.isEmpty, unnamed.count <= 1 { return true }
      if wasSaidOrTyped(memory, sources: sources, unnamed: unnamed) { return true }
    }
    return !exclusions.addedByPerson && firstSeen(memory, sources: sources) >= unnamedAppsAllowedSince
  }

  private static func wasSaidOrTyped(
    _ memory: MemoryRecord, sources: [ServerMemoryEvidence], unnamed: [ServerMemoryEvidence]
  ) -> Bool {
    guard memory.screenshotId == nil, !sources.contains(where: { screenSources.contains($0.sourceType ?? "") })
    else { return false }
    if memory.manuallyAdded { return true }
    return sources.isEmpty ? !(memory.conversationId ?? "").isEmpty : unnamed.isEmpty
  }

  private static func isKnown(_ source: String?) -> Bool {
    guard let source else { return false }
    return knownSources.contains(source) || source.hasPrefix("integration:")
  }

  /// The app as the extractor wrote it, and as a tag on focus entries.
  private static func appNames(of memory: MemoryRecord) -> [String] {
    let tagged = memory.tags.filter { $0.hasPrefix(MemoryProvenance.appTagPrefix) }
      .map { String($0.dropFirst(MemoryProvenance.appTagPrefix.count)) }
    return ([memory.sourceApp].compactMap { $0 } + tagged)
      .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
      .filter { !$0.isEmpty && !$0.lowercased().hasPrefix("unknown") }
  }

  /// A memory joined from older ones is as old as the oldest of them.
  private static func firstSeen(_ memory: MemoryRecord, sources: [ServerMemoryEvidence]) -> Date {
    var oldest = memory.createdAt
    for source in sources {
      guard let createdAt = source.createdAt.flatMap(date) else { return .distantPast }
      oldest = min(oldest, createdAt)
    }
    return oldest
  }

  static func date(_ value: String) -> Date? {
    let formatter = ISO8601DateFormatter()
    formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    return formatter.date(from: value) ?? ISO8601DateFormatter().date(from: value)
  }
}

// MARK: - Stored memories

extension MemorySharing {
  static func allows(_ memory: MemoryRecord, in db: Database, exclusions: AppExclusions) throws -> Bool {
    let frameApp = try memory.screenshotId.flatMap {
      try String.fetchOne(db, sql: "SELECT appName FROM screenshots WHERE id = ?", arguments: [$0])
    }
    return allows(memory, frameApp: frameApp, exclusions: exclusions)
  }

  /// The local ids of the memories no model may see.
  static func withheldIDs(_ db: Database, exclusions: AppExclusions = .current) throws -> Set<Int64> {
    var withheld = Set<Int64>()
    let memories = try MemoryRecord.fetchCursor(db)
    while let memory = try memories.next() {
      if let id = memory.id, try !allows(memory, in: db, exclusions: exclusions) { withheld.insert(id) }
    }
    return withheld
  }
}

extension MemoryStorage {
  /// The newest memories a model may see, optionally only those with `text` in them.
  func memoriesForModel(
    containing text: String = "", limit: Int, exclusions: AppExclusions = .current
  ) async throws -> [ServerMemory] {
    let db = try await ensureInitialized()
    return try await db.read { database in
      var query = MemoryRecord.filter(Column("deleted") == false).filter(Column("isDismissed") == false)
      if !text.isEmpty { query = query.filter(Column("content").like("%\(text)%")) }
      query = Self.applyTierFilter(query, tiers: [.shortTerm, .longTerm]).order(Column("createdAt").desc)

      var allowed: [ServerMemory] = []
      let memories = try query.fetchCursor(database)
      while allowed.count < limit, let memory = try memories.next() {
        guard try MemorySharing.allows(memory, in: database, exclusions: exclusions),
          let shown = memory.toServerMemory()
        else { continue }
        allowed.append(shown)
      }
      return allowed
    }
  }

  /// Memories read from the server, without those no model may see. What only this Mac knows about one, its app and
  /// its picture, counts too.
  func onlyForModel(
    _ memories: [ServerMemory], exclusions: AppExclusions = .current
  ) async throws -> [ServerMemory] {
    guard !memories.isEmpty else { return [] }
    let db = try await ensureInitialized()
    return try await db.read { database in
      try memories.filter { memory in
        var record = MemoryRecord.from(memory)
        if let stored = try Self.stored(memory.id, in: database) {
          guard try MemorySharing.allows(stored, in: database, exclusions: exclusions) else { return false }
          record.screenshotId = stored.screenshotId
          record.sourceApp = record.sourceApp ?? stored.sourceApp
        }
        return try MemorySharing.allows(record, in: database, exclusions: exclusions)
      }
    }
  }

  /// An exclusion from either the tool result or the local record is enough to withhold a memory.
  func withheldFromModel(
    _ memories: [(id: String, createdAt: String?, appName: String?)], exclusions: AppExclusions = .current
  ) async throws -> Set<String> {
    let db = try await ensureInitialized()
    return try await db.read { database in
      var withheld = Set<String>()
      for memory in memories {
        if let app = memory.appName, exclusions.contains(app) {
          withheld.insert(memory.id)
          continue
        }
        let record =
          try Self.stored(memory.id, in: database)
          ?? MemoryRecord(
            content: "", category: "", sourceApp: memory.appName,
            createdAt: memory.createdAt.flatMap(MemorySharing.date) ?? .distantPast)
        if try !MemorySharing.allows(record, in: database, exclusions: exclusions) { withheld.insert(memory.id) }
      }
      return withheld
    }
  }

  private static func stored(_ backendID: String, in db: Database) throws -> MemoryRecord? {
    try MemoryRecord.filter(Column("backendId") == backendID).fetchOne(db)
  }
}
