import Combine
import Foundation

/// Shared Home/Activity admission. Missing fields and failed reads retain the
/// previous list; owner changes fence stale responses without persisting a flag.
@MainActor
final class HomeFailurePlacementStore: ObservableObject {
  static let shared = HomeFailurePlacementStore()
  @Published private(set) var enabled = false
  @Published private var discovered: [String: ServerConversation] = [:]
  /// Rows the server would not retry because it is still working on them, as it refused them.
  /// Nothing is needed from the person, so Home shows them as processing and Activity leaves them
  /// out until a newer answer settles them, or for as long as the phone remembers it.
  @Published private(set) var stillWorking: [String: ServerConversation] = [:]
  private var expiries: [String: Task<Void, Never>] = [:]
  static let refusalLifetimeSeconds: Double = 600
  private var removed = Set<String>()
  private let load: () async throws -> Bool
  private let owner: () -> String?
  private let onReadFailure: () -> Void
  private let sleeper: ProcessingConversationWatcher.Sleeper
  private var generation = 0
  private var previousOwner: String?

  init(
    load: (() async throws -> Bool)? = nil,
    owner: (() -> String?)? = nil,
    onReadFailure: (() -> Void)? = nil,
    sleeper: @escaping ProcessingConversationWatcher.Sleeper = { try await Task.sleep(nanoseconds: $0) }
  ) {
    self.sleeper = sleeper
    self.load = load ?? { try await APIClient.shared.getHomeFailurePlacement() }
    self.owner = owner ?? { AuthState.shared.userId }
    self.onReadFailure =
      onReadFailure ?? {
        DesktopDiagnosticsManager.shared.recordFallback(
          area: "other", from: "none", to: "none", reason: "other", outcome: .degraded)
      }
  }

  func reset() {
    generation += 1
    enabled = false
    previousOwner = nil
    forgetRows()
  }

  private func forgetRows() {
    discovered = [:]
    removed = []
    stillWorking.keys.forEach(settle)
  }

  func forget(_ id: String) {
    removed.insert(id)
    discovered.removeValue(forKey: id)
    settle(id)
  }

  /// The server answered a retry of `conversation` with "still working on it".
  func retryRefused(_ conversation: ServerConversation, refresh: @escaping () async -> Void) async {
    let id = conversation.id
    settle(id)
    stillWorking[id] = conversation
    expiries[id] = Task { [weak self, sleeper] in
      guard (try? await sleeper(UInt64(Self.refusalLifetimeSeconds * 1_000_000_000))) != nil else { return }
      await refresh()
      guard !Task.isCancelled else { return }
      self?.settle(id)
    }
    await refresh()
  }

  private func settle(_ id: String) {
    guard stillWorking.removeValue(forKey: id) != nil else { return }
    expiries.removeValue(forKey: id)?.cancel()
  }

  /// A row the server settled since the refusal can be retried again. The same answer as before
  /// cannot: that is the one the server refused.
  private func observe(_ answer: ServerConversation) {
    guard let refused = stillWorking[answer.id], answer.status == .completed || answer.status == .failed,
      answer.status != refused.status || answer.updatedAt != refused.updatedAt
        || answer.transcriptionWait != refused.transcriptionWait
    else { return }
    settle(answer.id)
  }

  /// Home filters and search can discover failures outside the current page. Preserve their
  /// Activity links without inserting them into the Home repository's list.
  func remember(_ rows: [ServerConversation], for identity: String?) {
    guard identity != nil, identity == owner() else { return }
    for row in rows {
      observe(row)
      if row.needsAttention && !removed.contains(row.id) {
        discovered[row.id] = row
      } else {
        discovered.removeValue(forKey: row.id)
      }
    }
  }

  func activity(_ loaded: [ServerConversation]) -> [ServerConversation] {
    var all = discovered
    for row in loaded where !removed.contains(row.id) { all[row.id] = row }
    return ConversationFailurePlacement.activity(
      all.values.filter { stillWorking[$0.id] == nil }, confirmed: enabled
    )
    .sorted { ($0.startedAt ?? $0.createdAt) > ($1.startedAt ?? $1.createdAt) }
  }

  func refresh() async {
    generation += 1
    let request = generation
    let identity = owner()
    if identity != previousOwner {
      enabled = false
      forgetRows()
    }
    previousOwner = identity
    guard identity != nil else {
      enabled = false
      return
    }
    let confirmed: Bool
    do { confirmed = try await load() } catch {
      confirmed = false
      onReadFailure()
    }
    guard request == generation else { return }
    guard owner() == identity else {
      enabled = false
      return
    }
    enabled = confirmed
  }
}

enum ConversationFailurePlacement {
  static func home(
    _ conversations: [ServerConversation], confirmed: Bool, stillWorking: [String: ServerConversation] = [:]
  ) -> [ServerConversation] {
    guard confirmed else { return conversations }
    return conversations.compactMap { row in
      guard row.needsAttention else { return row.homeStep == "noise" ? nil : row }
      guard stillWorking[row.id] != nil else { return nil }
      var row = row
      (row.status, row.homeStep) = (.processing, nil)
      return row
    }
  }

  static func activity(_ conversations: [ServerConversation], confirmed: Bool) -> [ServerConversation] {
    confirmed ? conversations.filter { !$0.deleted && !$0.discarded && $0.needsAttention } : []
  }
}
