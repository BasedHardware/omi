// Keeps memories no model may see out of what the chat's tools answer.
//
// Two ways lead there: the server's list and search of memories, whose answer carries only ids and text, and SQL the
// model writes itself on this Mac's copy. `MemorySharing` decides which memories those are.

import Foundation
@preconcurrency import GRDB

extension ChatToolExecutor {
  static func answersWithMemories(_ toolName: String) -> Bool {
    toolName == "get_memories" || toolName == "search_memories"
  }

  /// The part of a memory answer the model may see. If this Mac can't check its memories, that is none of it.
  static func shareableMemories(
    toolName: String, resultText: String, sources: [APIClient.ToolSource]
  ) async -> (resultText: String, sources: [APIClient.ToolSource]) {
    let withheld: Set<String>
    do {
      withheld = try await MemoryStorage.shared.withheldFromModel(
        sources.map { ($0.sourceID, $0.createdAt, $0.appName) })
    } catch {
      logError("Tool \(toolName): this Mac's memories could not be checked", error: error)
      withheld = Set(sources.map(\.sourceID))
    }
    return shareableMemories(toolName: toolName, resultText: resultText, sources: sources, withheld: withheld)
  }

  nonisolated static func shareableMemories(
    toolName: String, resultText: String, sources: [APIClient.ToolSource], withheld: Set<String>
  ) -> (resultText: String, sources: [APIClient.ToolSource]) {
    guard !sources.isEmpty else { return ("No memories found.", []) }
    let allowed = sources.filter { !withheld.contains($0.sourceID) }
    if let records = renderedRecordSegments(resultText, toolName: toolName, expectedCount: sources.count) {
      guard allowed.count < sources.count else { return (resultText, sources) }
      let kept = zip(sources, records).filter { !withheld.contains($0.0.sourceID) }.map(\.1)
      return (kept.isEmpty ? leftOut : kept.joined(separator: "\n"), allowed)
    }
    // The text can't be split by memory, so only what each source says about itself is safe.
    return (allowed.isEmpty ? leftOut : "", allowed)
  }

  private nonisolated static let leftOut =
    "No memories can be shown here. They come from apps the user excluded, or don't say which app they are from."

  /// Quoted text comes first, as in SQLite: a comment sign inside it starts no comment.
  private nonisolated static let commentOutsideQuotes =
    #"('[^']*+(?:''[^']*+)*+'|"[^"]*+(?:""[^"]*+)*+"|`[^`]*+(?:``[^`]*+)*+`|\[[^\]]*+\])"#
    + #"|/\*[\s\S]*?(?:\*/|\z)|--[^\n]*+"#

  /// Match table names, including quoted identifiers, without treating a phrase in task text as a table.
  nonisolated static func referencesMemoryTable(_ query: String) -> Bool {
    guard query.range(of: "memories", options: .caseInsensitive) != nil else { return false }
    // FTS5 also stores the index in shadow tables with the same prefix.
    let pattern = commentOutsideQuotes + #"|(\bmemories(?:\b|_fts))"#
    guard let scanner = try? NSRegularExpression(pattern: pattern, options: .caseInsensitive) else { return true }
    return scanner.matches(in: query, range: NSRange(query.startIndex..., in: query)).contains { match in
      if match.range(at: 2).location != NSNotFound { return true }
      guard let quoted = Range(match.range(at: 1), in: query) else { return false }
      let identifier = query[quoted].dropFirst().dropLast().lowercased()
      return identifier == "memories" || identifier.hasPrefix("memories_fts")
    }
  }

  /// A query in which `memories` means only the memories a model may see. Nil if the query goes around that name.
  nonisolated static func limitedToShareableMemories(_ query: String, withheld: Set<Int64>) -> String? {
    guard !withheld.isEmpty, query.range(of: "memories", options: .caseInsensitive) != nil else { return query }
    let names =
      query
      .replacingOccurrences(of: commentOutsideQuotes, with: "$1", options: .regularExpression)
      .replacingOccurrences(of: #"["'`\[\]\s\uFEFF]"#, with: "", options: .regularExpression)
      .lowercased()
    guard !names.contains("main.memories"), !names.contains("memories_fts") else { return nil }

    let ids = withheld.sorted().map(String.init).joined(separator: ",")
    let shareable = "memories AS (SELECT * FROM main.memories WHERE id NOT IN (\(ids)))"
    guard query.range(of: #"^\s*WITH\b"#, options: [.regularExpression, .caseInsensitive]) != nil else {
      return "WITH \(shareable) \(query)"
    }
    guard
      let with = query.range(
        of: #"^\s*WITH\s+(RECURSIVE\s+)?"#, options: [.regularExpression, .caseInsensitive])
    else { return nil }
    return "\(query[with])\(shareable), \(query[with.upperBound...])"
  }
}
