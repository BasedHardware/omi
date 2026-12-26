import Foundation

/// Tasks that earlier imports from one connector already added, so syncing again does not
/// add them a second time.
struct ConnectorImportHistory: Sendable {
  /// Sent with the synthesis request, whose prompt leaves out what is listed here even when
  /// it is worded differently.
  let knownFacts: [String]
  private let taskKeys: Set<String>

  init(tasks: [String]) {
    knownFacts = tasks.map { "Task already suggested: \($0)" }
    taskKeys = Set(tasks.map(Self.key))
  }

  /// `tag` is the first tag the connector puts on its tasks. Completed and deleted tasks count:
  /// the person has already dealt with those. The route accepts at most 200.
  static func load(tag: String) async -> ConnectorImportHistory {
    let tasks = try? await ActionItemStorage.shared.getLocalActionItems(
      limit: 200, includeDeleted: true, category: tag)
    return ConnectorImportHistory(tasks: (tasks ?? []).map(\.description))
  }

  func hasTask(_ description: String) -> Bool { taskKeys.contains(Self.key(description)) }

  private static func key(_ text: String) -> String {
    text.lowercased().split { !$0.isLetter && !$0.isNumber }.joined(separator: " ")
  }
}
