import Foundation

extension ChatToolExecutor {
  struct ScreenTextFallback {
    var lines: [String] = []
    var sources: [APIClient.ToolSource] = []
    var count = 0
  }

  /// Frames captured since document embeddings stopped have no stored vector, so words matched on
  /// this Mac come first and stored vectors only add what the words missed.
  nonisolated static func mergedHistoryHits(
    words: [Screenshot], vectors: [(screenshotId: Int64, similarity: Float)]
  ) -> [ScreenHistorySearchResult] {
    let found = words.compactMap(\.id)
    return found.map {
      ScreenHistorySearchResult(screenshotId: $0, score: 1, relevance: "match: text", isLocal: true)
    }
      + vectors.filter { !found.contains($0.screenshotId) }.map {
        ScreenHistorySearchResult(
          screenshotId: $0.screenshotId, score: Double($0.similarity),
          relevance: "similarity: \(String(format: "%.2f", $0.similarity))", isLocal: false)
      }
  }

  /// Asking for stored vectors needs the network. When that fails, words already found on this Mac
  /// are still the answer; with no words either, the failure is reported.
  static func historyHits(
    words: [Screenshot], vectors: @Sendable () async throws -> [(screenshotId: Int64, similarity: Float)]
  ) async throws -> [ScreenHistorySearchResult] {
    do {
      return mergedHistoryHits(words: words, vectors: try await vectors())
    } catch {
      guard !words.isEmpty, !(error is CancellationError) else { throw error }
      DesktopDiagnosticsManager.shared.recordFallback(
        area: "other", from: "stored_vectors", to: "keyword", reason: "other", outcome: .degraded)
      return mergedHistoryHits(words: words, vectors: [])
    }
  }

  /// Vector search only sees frames that have a vector. A question about something read a moment
  /// ago ("the riddle on the first page") can miss the frame that has it. This searches the
  /// exact-text FTS index, which is written with the frame, newest first, so "seen seconds ago"
  /// is answerable.
  static func screenTextFallback(
    query: String, appFilter: String?, startDate: Date, endDate: Date, limit: Int
  ) async -> ScreenTextFallback {
    var result = ScreenTextFallback()
    let hits =
      ((try? await RewindDatabase.shared.search(
        query: query, appFilter: appFilter, startDate: startDate, endDate: endDate, limit: limit,
        excludedApps: ScreenSharingGate.excludedApps)) ?? [])
      .sorted { $0.timestamp > $1.timestamp }
    log("Tool semantic_search: text fallback returned \(hits.count) results")
    let displayTimeZone = TimeZone.current
    for screenshot in hits {
      guard let screenshotId = screenshot.id else { continue }
      result.count += 1
      let dateStr = DesktopChatTimestampFormat.userFacing(screenshot.timestamp, timeZone: displayTimeZone)
      let windowTitle = screenshot.windowTitle ?? ""
      let titlePart = windowTitle.isEmpty ? "" : " - \(windowTitle)"
      result.lines.append(
        "\n\(result.count). [\(dateStr)] \(screenshot.appName)\(titlePart) (screenshot_id: \(screenshotId), match: text)"
      )
      if let ocrText = screenshot.ocrText, !ocrText.isEmpty {
        let preview = String(ocrText.prefix(300))
          .replacingOccurrences(of: "\n", with: " ")
          .trimmingCharacters(in: .whitespacesAndNewlines)
        result.lines.append("   Content: \(preview)")
      }
      result.sources.append(
        APIClient.ToolSource(
          kind: ChatCitationReference.Kind.screenshot.rawValue,
          sourceID: String(screenshotId),
          title: windowTitle.isEmpty ? screenshot.appName : windowTitle,
          preview: screenshot.ocrText ?? "",
          createdAt: ISO8601DateFormatter().string(from: screenshot.timestamp),
          momentTimestampMs: nil,
          appName: screenshot.appName,
          url: nil))
      if result.count >= limit { break }
    }
    return result
  }
}
