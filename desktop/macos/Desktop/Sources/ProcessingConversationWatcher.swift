import Foundation

/// Keeps every visible processing row honest until it reaches a terminal
/// state. The list itself never polls — the only completion signal is the
/// live-listen `memory_created` event, which cloud finalization does not
/// always deliver — so without this a row could sit on "Processing" forever
/// with the UI none the wiser (the 2026-08-30 finalization outage ran six
/// hours that way).
///
/// Polling never gives up while the row is visible; it backs off to the last
/// delay and stays there. The watcher also owns the two telemetry facts the
/// row cannot: how long processing actually took, and when it crossed the
/// stalled threshold.
@MainActor
final class ProcessingConversationWatcher: ObservableObject {
  typealias Fetch = @Sendable (String) async throws -> ServerConversation
  typealias Sleeper = @Sendable (UInt64) async throws -> Void

  /// Backoff in seconds; the final entry repeats indefinitely.
  static let pollDelaysSeconds: [Double] = [3, 5, 10, 15, 30, 60]

  static func pollDelay(attempt: Int) -> Double {
    pollDelaysSeconds[min(max(attempt, 0), pollDelaysSeconds.count - 1)]
  }

  /// The first detail request may claim deferred enrichment. Follow processing
  /// responses with read-only polls until the server settles or the view closes.
  static func followDetail(
    fetch: @MainActor (_ polling: Bool) async -> ServerConversation?,
    onResponse: @MainActor (ServerConversation, _ isProcessing: Bool) -> Void,
    sleeper: Sleeper = { try await Task.sleep(nanoseconds: $0) }
  ) async {
    var attempt = 0
    while !Task.isCancelled {
      guard let response = await fetch(attempt > 0), !Task.isCancelled else { return }
      let isProcessing =
        (response.status == .processing || response.tileState == "writing") && response.homeStep != "failed"
      onResponse(response, isProcessing)
      guard isProcessing else { return }
      let delay = pollDelay(attempt: attempt)
      attempt += 1
      guard (try? await sleeper(UInt64(delay * 1_000_000_000))) != nil else { return }
    }
  }

  /// Rows that just reached `completed` and whose memories/action items are
  /// still landing server-side. The row shows a quiet hint until the grace
  /// refetch clears it.
  @Published private(set) var settlingDerivedIDs: Set<String> = []

  private let fetch: Fetch
  private let sleeper: Sleeper
  private let now: () -> Date
  private let onResolved: @MainActor (ServerConversation) -> Void
  private let onCompleted: @MainActor (_ conversationID: String, _ elapsedSeconds: Int, _ outcome: String) -> Void
  private let onStalled: @MainActor (_ conversationID: String, _ elapsedSeconds: Int) -> Void

  private var tasks: [String: Task<Void, Never>] = [:]
  private var stalledReported: Set<String> = []
  /// Rows last seen in a state other than processing, and when one of them was processed again.
  /// The server sends no such time: `arrival_at` keeps the first arrival.
  private var settledIDs: Set<String> = []
  private var restarts: [String: Date] = [:]
  /// How often each row of an unknown status was asked about. One pass over the backoff is the
  /// limit: nothing says such a row will ever settle.
  private var unknownAsks: [String: Int] = [:]

  init(
    fetch: @escaping Fetch,
    sleeper: @escaping Sleeper = { try await Task.sleep(nanoseconds: $0) },
    now: @escaping () -> Date = Date.init,
    onResolved: @escaping @MainActor (ServerConversation) -> Void,
    onCompleted: @escaping @MainActor (String, Int, String) -> Void,
    onStalled: @escaping @MainActor (String, Int) -> Void
  ) {
    self.fetch = fetch
    self.sleeper = sleeper
    self.now = now
    self.onResolved = onResolved
    self.onCompleted = onCompleted
    self.onStalled = onStalled
  }

  /// Detail fetch used by production wiring. Kept as a named function so the
  /// call site can reference it without an actor hop in a default-argument
  /// position.
  static func fetchDetail(id: String) async throws -> ServerConversation {
    try await APIClient.shared.getConversation(id: id, polling: true)
  }

  /// Production wiring: real clock, real sleeper, PostHog telemetry.
  static func live(
    fetch: @escaping Fetch,
    onResolved: @escaping @MainActor (ServerConversation) -> Void
  ) -> ProcessingConversationWatcher {
    ProcessingConversationWatcher(
      fetch: fetch,
      onResolved: onResolved,
      onCompleted: { id, elapsed, outcome in
        AnalyticsManager.shared.conversationProcessingCompleted(
          conversationId: id, elapsedSeconds: elapsed, outcome: outcome)
      },
      onStalled: { id, elapsed in
        AnalyticsManager.shared.conversationProcessingStalled(conversationId: id, elapsedSeconds: elapsed)
      }
    )
  }

  /// Which rows the watcher should be following.
  static func shouldWatch(_ conversation: ServerConversation) -> Bool {
    conversation.displayState == .processing || conversation.displayState == .unknown || isTranscribing(conversation)
  }

  /// Followed to its transcript, but never timed: the stall clock is the summary's.
  private static func isTranscribing(_ conversation: ServerConversation) -> Bool {
    conversation.status == .processing && conversation.transcriptionWait == .transcribing
  }

  var watchedIDs: Set<String> { Set(tasks.keys) }

  func isSettlingDerived(_ conversationID: String) -> Bool {
    settlingDerivedIDs.contains(conversationID)
  }

  /// When this Mac last saw the conversation go back to processing, if it did.
  func restartedAt(_ conversationID: String) -> Date? {
    restarts[conversationID]
  }

  /// Opening a conversation that waited for it starts its wait. The cache does not know which ones
  /// waited, so one opened before the server's first list starts its wait as well.
  func opened(_ conversation: ServerConversation) {
    guard conversation.deferred || (conversation.isFromCache && Self.shouldWatch(conversation)) else { return }
    reprocessStarted(conversation.id)
  }

  /// Reprocess was tapped, or a waiting conversation was opened: its wait starts now, also when the row already looked stuck.
  func reprocessStarted(_ conversationID: String) {
    restarts[conversationID] = now()
    stalledReported.remove(conversationID)
  }

  /// The request failed, so the row offers Reprocess again. After a timeout the server may still
  /// be working, and the new wait stands.
  func reprocessFailed(_ conversationID: String, error: Error) {
    guard (error as? URLError)?.code != .timedOut else { return }
    restarts[conversationID] = nil
  }

  /// Reconcile with the currently visible list: start following new
  /// processing rows, stop following rows that left the list or resolved
  /// through another path (a `memory_created` refresh, a reprocess).
  func sync(with conversations: [ServerConversation]) {
    for conversation in conversations where conversation.displayState != .unknown {
      unknownAsks[conversation.id] = nil
    }
    let wanted = conversations.filter { Self.shouldWatch($0) && !hasAskedEnough(about: $0) }
    let wantedIDs = Set(wanted.map(\.id))
    // The cache shows a row that waits to be opened as processing.
    for row in wanted where !row.isFromCache && settledIDs.remove(row.id) != nil {
      reprocessStarted(row.id)
    }
    settledIDs.formUnion(conversations.map(\.id).filter { !wantedIDs.contains($0) })
    for (id, task) in tasks where !wantedIDs.contains(id) {
      task.cancel()
      tasks.removeValue(forKey: id)
    }
    for conversation in wanted where tasks[conversation.id] == nil {
      tasks[conversation.id] = Task { [weak self] in
        await self?.follow(conversation)
      }
    }
  }

  func stopAll() {
    for task in tasks.values { task.cancel() }
    tasks.removeAll()
    settlingDerivedIDs.removeAll()
  }

  private func hasAskedEnough(about conversation: ServerConversation) -> Bool {
    conversation.displayState == .unknown
      && unknownAsks[conversation.id, default: 0] >= Self.pollDelaysSeconds.count
  }

  private func follow(_ initial: ServerConversation) async {
    let id = initial.id
    var latest = initial
    var attempt = 0
    reportStalledIfNeeded(initial)
    while !Task.isCancelled {
      guard !hasAskedEnough(about: latest) else {
        tasks.removeValue(forKey: id)
        return
      }
      if latest.displayState == .unknown { unknownAsks[id, default: 0] += 1 }
      let delay = Self.pollDelay(attempt: attempt)
      attempt += 1
      guard (try? await sleeper(UInt64(delay * 1_000_000_000))) != nil, !Task.isCancelled else { return }
      guard let fetched = try? await fetch(id), !Task.isCancelled else {
        reportStalledIfNeeded(latest)
        continue
      }
      latest = fetched
      if Self.shouldWatch(fetched) {
        // Still processing. Detail responses carry transcript segments the
        // list omitted, so publishing keeps the provisional title current.
        onResolved(fetched)
        reportStalledIfNeeded(fetched)
        continue
      }
      resolve(fetched)
      return
    }
  }

  private func resolve(_ fetched: ServerConversation) {
    let id = fetched.id
    let elapsed = Int(ConversationProcessingProgress.elapsed(for: fetched, restartedAt: restarts[id], now: now()))
    let outcome = fetched.status == .failed ? "failed" : "completed"
    tasks.removeValue(forKey: id)
    if fetched.status == .completed {
      settlingDerivedIDs.insert(id)
    }
    onResolved(fetched)
    onCompleted(id, elapsed, outcome)
    guard fetched.status == .completed else { return }
    Task { [weak self] in
      guard let self else { return }
      let grace = UInt64(ConversationProcessingProgress.derivedSettleGrace * 1_000_000_000)
      if (try? await self.sleeper(grace)) != nil, let settled = try? await self.fetch(id) {
        self.onResolved(settled)
      }
      self.settlingDerivedIDs.remove(id)
    }
  }

  private func reportStalledIfNeeded(_ conversation: ServerConversation) {
    guard conversation.displayState == .processing else { return }
    let (restartedAt, now) = (restarts[conversation.id], now())
    guard
      ConversationProcessingProgress.phase(for: conversation, restartedAt: restartedAt, now: now) == .stalled,
      stalledReported.insert(conversation.id).inserted
    else { return }
    let elapsed = ConversationProcessingProgress.elapsed(for: conversation, restartedAt: restartedAt, now: now)
    onStalled(conversation.id, Int(elapsed))
  }
}
