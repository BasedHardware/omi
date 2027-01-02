import Foundation
@preconcurrency import ObjectiveC

/// Synchronous session fence for conversation cache transaction admission.
///
/// A reset advances the generation immediately, so no later write from the
/// previous account can enter SQLite. A write already admitted keeps using the
/// per-user database pool it captured before reset; the lock is never held over
/// database work, so sign-out cannot stall the main actor behind a large write.
final class ConversationCacheWriteScope: @unchecked Sendable {
  private let lock = NSLock()
  private var generation = 0

  func capture() -> Int {
    lock.lock()
    defer { lock.unlock() }
    return generation
  }

  func advance() {
    lock.lock()
    generation += 1
    lock.unlock()
  }

  func ensureCurrent(_ expected: Int) throws {
    guard isCurrent(expected) else { throw CancellationError() }
  }

  func isCurrent(_ expected: Int) -> Bool {
    lock.lock()
    defer { lock.unlock() }
    return generation == expected
  }

  func withCurrent<T>(_ expected: Int, _ operation: () throws -> T) throws -> T {
    try ensureCurrent(expected)
    return try operation()
  }
}

struct ConversationListQuery: Equatable {
  let starredOnly: Bool
  let date: Date?
  let folderId: String?
  var includeDiscarded: Bool = false

  var hasFilters: Bool { starredOnly || date != nil || folderId != nil || includeDiscarded }

  var dateRange: (start: Date?, end: Date?) {
    guard let date else { return (nil, nil) }
    let calendar = Calendar.current
    let start = calendar.startOfDay(for: date)
    return (start, calendar.date(byAdding: .day, value: 1, to: start))
  }
}

enum ConversationSnapshotSource: Equatable {
  case cache
  case server
  case optimistic
  case rollback
}

enum ConversationRestoreError: LocalizedError {
  case stillDiscarded

  var errorDescription: String? { "This conversation couldn't be restored. Try again." }
}

/// The server no longer finds a conversation it sent before. The copy on this Mac stays on disk: a 404
/// doesn't say whether somebody deleted it.
struct ConversationUnavailableError: Error {}

struct ConversationRepositorySnapshot: Equatable {
  let conversations: [ServerConversation]
  let count: Int?
  let isLoading: Bool
  let error: String?
  let source: ConversationSnapshotSource
}

protocol ConversationRemoteDataSource: Sendable {
  func list(query: ConversationListQuery, offset: Int, limit: Int) async throws -> [ServerConversation]
  func count(query: ConversationListQuery) async throws -> Int
  func detail(id: String, polling: Bool, userOpen: Bool) async throws -> ServerConversation
  func search(text: String, includeDiscarded: Bool) async throws -> [ServerConversation]
  func restore(id: String) async throws -> ServerConversation
  func setStarred(id: String, starred: Bool) async throws -> ServerConversation
  func updateTitle(id: String, title: String) async throws -> ServerConversation
  func moveToFolder(id: String, folderId: String?) async throws -> ServerConversation
  func delete(id: String) async throws -> ConversationDeleteOutcome
}

protocol ConversationLocalDataSource: Sendable {
  func list(query: ConversationListQuery) async throws -> [ServerConversation]
  func count(query: ConversationListQuery) async throws -> Int
  func detail(id: String) async throws -> ServerConversation?
  func store(
    _ conversation: ServerConversation,
    scope: ConversationCacheWriteScope,
    generation: Int
  ) async throws
  func storeMany(
    _ conversations: [ServerConversation],
    scope: ConversationCacheWriteScope,
    generation: Int
  ) async throws
  func delete(
    id: String,
    scope: ConversationCacheWriteScope,
    generation: Int
  ) async throws
}

extension ConversationLocalDataSource {
  func storeMany(
    _ conversations: [ServerConversation], scope: ConversationCacheWriteScope, generation: Int
  ) async throws {
    for conversation in conversations { try? await store(conversation, scope: scope, generation: generation) }
  }
}

struct LiveConversationRemoteDataSource: ConversationRemoteDataSource {
  func list(query: ConversationListQuery, offset: Int, limit: Int) async throws -> [ServerConversation] {
    let range = query.dateRange
    return try await APIClient.shared.getConversations(
      limit: limit,
      offset: offset,
      statuses: [.completed, .processing],
      includeDiscarded: query.includeDiscarded,
      startDate: range.start,
      endDate: range.end,
      folderId: query.folderId,
      starred: query.starredOnly ? true : nil
    )
  }

  func count(query: ConversationListQuery) async throws -> Int {
    let range = query.dateRange
    return try await APIClient.shared.getConversationsCount(
      includeDiscarded: query.includeDiscarded,
      statuses: [.completed, .processing],
      startDate: range.start,
      endDate: range.end,
      folderId: query.folderId,
      starred: query.starredOnly ? true : nil
    )
  }

  func detail(id: String, polling: Bool, userOpen: Bool) async throws -> ServerConversation {
    try await APIClient.shared.getConversation(id: id, includeDiscarded: true, polling: polling, userOpen: userOpen)
  }

  func search(text: String, includeDiscarded: Bool) async throws -> [ServerConversation] {
    try await APIClient.shared.searchConversations(
      query: text,
      page: 1,
      perPage: 50,
      includeDiscarded: includeDiscarded
    ).items
  }

  func restore(id: String) async throws -> ServerConversation {
    try await APIClient.shared.restoreConversation(conversationId: id)
  }

  func setStarred(id: String, starred: Bool) async throws -> ServerConversation {
    try await APIClient.shared.setConversationStarred(id: id, starred: starred)
  }

  func updateTitle(id: String, title: String) async throws -> ServerConversation {
    try await APIClient.shared.updateConversationTitle(id: id, title: title)
  }

  func moveToFolder(id: String, folderId: String?) async throws -> ServerConversation {
    try await APIClient.shared.moveConversationToFolder(conversationId: id, folderId: folderId)
  }

  func delete(id: String) async throws -> ConversationDeleteOutcome {
    try await APIClient.shared.deleteConversation(id: id)
  }
}

struct LiveConversationLocalDataSource: ConversationLocalDataSource {
  func list(query: ConversationListQuery) async throws -> [ServerConversation] {
    guard query.date == nil else { return [] }
    return try await TranscriptionStorage.shared.getLocalConversations(
      limit: 50,
      starredOnly: query.starredOnly,
      folderId: query.folderId,
      includeDiscarded: query.includeDiscarded
    )
  }

  func count(query: ConversationListQuery) async throws -> Int {
    guard query.date == nil else { return 0 }
    return try await TranscriptionStorage.shared.getLocalConversationsCount(
      starredOnly: query.starredOnly,
      folderId: query.folderId,
      includeDiscarded: query.includeDiscarded
    )
  }

  func detail(id: String) async throws -> ServerConversation? {
    try await TranscriptionStorage.shared.getCachedConversation(id: id)
  }

  func store(
    _ conversation: ServerConversation,
    scope: ConversationCacheWriteScope,
    generation: Int
  ) async throws {
    _ = try await TranscriptionStorage.shared.syncServerConversation(
      conversation,
      cacheScope: scope,
      cacheGeneration: generation
    )
  }

  func storeMany(
    _ conversations: [ServerConversation], scope: ConversationCacheWriteScope, generation: Int
  ) async throws {
    var committed: [String] = []
    for conversation in conversations {
      do {
        _ = try await TranscriptionStorage.shared.syncServerConversation(
          conversation, cacheScope: scope, cacheGeneration: generation, notifySiri: false)
        committed.append(conversation.id)
      } catch { log("Conversation cache sync deferred: \(error.localizedDescription)") }
    }
    if scope.isCurrent(generation) { SiriIndexHooks.conversationsChanged(committed) }
  }

  func delete(
    id: String,
    scope: ConversationCacheWriteScope,
    generation: Int
  ) async throws {
    try await TranscriptionStorage.shared.deleteByBackendId(
      id,
      cacheScope: scope,
      cacheGeneration: generation
    )
  }
}

/// Sole owner of desktop Conversations cache/network reconciliation.
/// AppState is a presentation adapter; views do not choose cache versus API.
@MainActor
final class ConversationRepository {
  private struct MutationWaiter {
    let token: UUID
    let continuation: CheckedContinuation<Void, Never>
  }

  private enum MutationOperation {
    case starred(requested: Bool, mutationId: UUID)
    case title(requested: String, mutationId: UUID)
    case folder(requested: String?, mutationId: UUID)

    func stage(in mutation: inout ConversationPendingMutation) {
      switch self {
      case .starred(let requested, let mutationId): mutation.setStarred(requested, mutationId: mutationId)
      case .title(let requested, let mutationId): mutation.setTitle(requested, mutationId: mutationId)
      case .folder(let requested, let mutationId): mutation.setFolderId(requested, mutationId: mutationId)
      }
    }

    func clearIfCurrent(in mutation: inout ConversationPendingMutation) -> Bool {
      switch self {
      case .starred(_, let mutationId): return mutation.clearStarred(mutationId: mutationId)
      case .title(_, let mutationId): return mutation.clearTitle(mutationId: mutationId)
      case .folder(_, let mutationId): return mutation.clearFolderId(mutationId: mutationId)
      }
    }

    func rollback(_ conversation: ServerConversation, to baseline: ServerConversation) -> ServerConversation {
      var rollback = ConversationPendingMutation()
      switch self {
      case .starred:
        rollback.setStarred(baseline.starred)
      case .title:
        rollback.setTitle(baseline.structured.title)
      case .folder:
        rollback.setFolderId(baseline.folderId)
      }
      return ConversationReconciliationPolicy.apply(mutation: rollback, to: conversation)
    }
  }

  private let remote: ConversationRemoteDataSource
  private let local: ConversationLocalDataSource
  private let cacheWriteScope = ConversationCacheWriteScope()
  private var requestGeneration = 0
  private var searchGeneration = 0
  private var pendingMutations: [String: ConversationPendingMutation] = [:]
  private var mutationBaselines: [String: ServerConversation] = [:]
  private var activeMutationTokens: [String: UUID] = [:]
  private var mutationWaiters: [String: [MutationWaiter]] = [:]
  private var deletionTokens: [String: UUID] = [:]
  private var confirmedRestores: [String: ServerConversation] = [:]
  private var confirmedRestoreRevisions: [String: Date] = [:]
  /// Deleted for good this session. A search that began before the delete still names them.
  private var deletedIDs: Set<String> = []
  private var currentQuery: ConversationListQuery?
  private var nextPageOffset = 0
  private var isLoadingMore = false

  private(set) var conversations: [ServerConversation] = []
  private(set) var count: Int?
  private var isCountAuthoritative = false
  private(set) var hasMore = false
  private(set) var isLoading = false
  private(set) var error: String?
  var onSnapshot: ((ConversationRepositorySnapshot) -> Void)?
  var activeLocalCaptureIds: () -> Set<String> = { [] }
  private nonisolated(unsafe) var ownerChangeObserver: NSObjectProtocol?

  init(remote: ConversationRemoteDataSource, local: ConversationLocalDataSource) {
    self.remote = remote
    self.local = local
    // Owner fencing: an in-place account switch posts only
    // .runtimeOwnerDidChange (never .userDidSignOut), so without this reset the
    // previous owner's conversations keep rendering for the next account and
    // ConversationsPage.onAppear skips its reload because the array is
    // non-empty. Mirrors TasksStore.resetSessionState's subscription.
    ownerChangeObserver = NotificationCenter.default.addObserver(
      forName: .runtimeOwnerDidChange, object: nil, queue: nil
    ) { [weak self] _ in
      MainActor.assumeIsolated {
        self?.reset()
      }
    }
  }

  deinit {
    if let ownerChangeObserver {
      NotificationCenter.default.removeObserver(ownerChangeObserver)
    }
  }

  convenience init() {
    self.init(remote: LiveConversationRemoteDataSource(), local: LiveConversationLocalDataSource())
  }

  private static let pageSize = 50

  /// `pageSize` is no longer part of the decision: `GET /v1/conversations` post-filters each page
  /// after Firestore has applied the limit, so a request for 50 answering with 47 is a full page and
  /// not the last one. Only an empty page — or an authoritative count already reached — ends the
  /// list. See `ServerPaging`.
  private static func hasMorePages(loaded: Int, totalCount: Int?, received: Int) -> Bool {
    ServerPaging.hasMore(received: received, loaded: loaded, total: totalCount)
  }

  /// Returns whether the server answered this load.
  @discardableResult
  func load(query: ConversationListQuery, includeCache: Bool = true) async -> Bool {
    let session = cacheWriteScope.capture()
    let previous = conversations
    requestGeneration += 1
    let generation = requestGeneration
    let queryChanged = currentQuery != query
    currentQuery = query
    isLoading = true
    error = nil
    // A cached count is useful for display but must never suppress a full
    // server page when the authoritative count request is unavailable.
    isCountAuthoritative = false
    if queryChanged {
      conversations = []
      count = nil
      nextPageOffset = 0
      hasMore = false
      emit(.cache)
    }

    if includeCache && query.date == nil {
      do {
        let cached = try await local.list(query: query)
        guard generation == requestGeneration else { return false }
        if !cached.isEmpty {
          let cachedCount = try? await local.count(query: query)
          guard generation == requestGeneration else { return false }
          // Overlay in-flight optimistic mutations before publishing, mirroring
          // the server merge path (mergeList → apply). Without this, a load()
          // that races a pending star/title/folder edit (e.g. the user toggles a
          // filter mid-mutation) paints the bare cached rows and visually reverts
          // the edit until the remote call lands.
          conversations = cached.map { cachedRow in
            // Local storage predates Home projections. Its omitted field must
            // not restart a known failed row while the server is unavailable.
            let projected = ConversationReconciliationPolicy.retainingHomeFailure(
              server: confirmedRestores[cachedRow.id] ?? cachedRow,
              current: previous.first { $0.id == cachedRow.id })
            return ConversationReconciliationPolicy.apply(
              mutation: pendingMutations[cachedRow.id], to: projected)
          }
          count = cachedCount
          emit(.cache)
        }
      } catch {
        // Cache failure is recoverable: the server fetch below remains authoritative.
      }
    }

    do {
      async let listTask = remote.list(query: query, offset: 0, limit: Self.pageSize)
      async let countTask = remote.count(query: query)
      let received = try await listTask
      let serverCount = try? await countTask
      guard generation == requestGeneration else { return false }
      let server = accepting(received)

      let result = ConversationReconciliationPolicy.mergeList(
        server: server,
        current: conversations,
        activeLocalCaptureIds: activeLocalCaptureIds(),
        pendingMutations: pendingMutations,
        pendingMutationTTL: .greatestFiniteMagnitude
      )
      for conversation in server where result.pendingMutations[conversation.id] != nil {
        updateMutationBaseline(id: conversation.id, canonical: conversation)
      }
      pendingMutations = result.pendingMutations
      mutationBaselines = mutationBaselines.filter { pendingMutations[$0.key] != nil }
      conversations = result.conversations
      if let serverCount {
        count = serverCount
        isCountAuthoritative = true
      }
      nextPageOffset = server.count
      hasMore = Self.hasMorePages(
        loaded: nextPageOffset,
        totalCount: isCountAuthoritative ? count : nil,
        received: received.count
      )
      isLoading = false
      emit(.server)
      await storeInBackground(server, session: session)
      return true
    } catch {
      guard generation == requestGeneration else { return false }
      isLoading = false
      if conversations.isEmpty {
        self.error = UserFacingErrorPresentation.message(for: error, while: .conversations)
      }
      emit(conversations.isEmpty ? .server : .cache)
      return false
    }
  }

  @discardableResult
  func refresh(query: ConversationListQuery) async -> Bool {
    await load(query: query, includeCache: false)
  }

  /// Fetch the next server page without discarding conversations already visible.
  /// The backend owns each returned row; the existing page order remains stable.
  func loadMore() async {
    guard let query = currentQuery, hasMore, !isLoading, !isLoadingMore else { return }

    let session = cacheWriteScope.capture()
    requestGeneration += 1
    let generation = requestGeneration
    let offset = nextPageOffset
    isLoadingMore = true
    defer { isLoadingMore = false }

    do {
      let received = try await remote.list(query: query, offset: offset, limit: Self.pageSize)
      guard generation == requestGeneration, currentQuery == query else { return }
      let server = accepting(received)

      let result = ConversationReconciliationPolicy.mergeList(
        server: server,
        current: [],
        pendingMutations: pendingMutations,
        pendingMutationTTL: .greatestFiniteMagnitude
      )
      for conversation in server where result.pendingMutations[conversation.id] != nil {
        updateMutationBaseline(id: conversation.id, canonical: conversation)
      }
      pendingMutations = result.pendingMutations
      mutationBaselines = mutationBaselines.filter { pendingMutations[$0.key] != nil }
      mergeNextPage(result.conversations)
      nextPageOffset = offset + server.count
      hasMore = Self.hasMorePages(
        loaded: nextPageOffset,
        totalCount: isCountAuthoritative ? count : nil,
        received: received.count
      )
      emit(.server)
      await storeInBackground(server, session: session)
    } catch {
      guard generation == requestGeneration else { return }
      emit(.server)
    }
  }

  func search(text: String, includeDiscarded: Bool = false) async throws -> [ServerConversation] {
    let session = cacheWriteScope.capture()
    searchGeneration += 1
    let generation = searchGeneration
    let received = try await remote.search(text: text, includeDiscarded: includeDiscarded)
    guard generation == searchGeneration else { throw CancellationError() }
    let results = accepting(received)
    await storeInBackground(results, session: session)
    return results.filter { !deletedIDs.contains($0.id) }
  }

  func cancelSearch() {
    searchGeneration += 1
  }

  /// Return cache immediately through `onCached`, then always revalidate with
  /// the server. A list projection can never suppress detail revalidation.
  func detail(
    id: String,
    seed: ServerConversation,
    polling: Bool = false,
    userOpen: Bool = false,
    onCached: ((ServerConversation) -> Void)? = nil
  ) async throws -> ServerConversation {
    try await detail(id: id, fallback: seed, polling: polling, userOpen: userOpen, onCached: onCached)
  }

  /// A detail known only by id — another device's recording of an event, which
  /// the loaded list may not hold. Same cache-then-revalidate path, but with no
  /// seed to fall back on a failed fetch with nothing cached throws.
  func detail(id: String) async throws -> ServerConversation {
    try await detail(id: id, fallback: nil, polling: false, userOpen: false, onCached: nil)
  }

  private func detail(
    id: String,
    fallback seed: ServerConversation?,
    polling: Bool,
    userOpen: Bool,
    onCached: ((ServerConversation) -> Void)?
  ) async throws -> ServerConversation {
    let session = cacheWriteScope.capture()
    let projection = conversations.first { $0.id == id } ?? seed
    let cached = try? await local.detail(id: id)
    if let cached {
      try ensureCurrentSession(session)
      onCached?(
        ConversationReconciliationPolicy.retainingLoadedTranscript(
          server: ConversationReconciliationPolicy.retainingHomeFailure(
            server: confirmedRestores[id] ?? cached, current: projection), current: cached))
    }

    do {
      let received = try await remote.detail(id: id, polling: polling, userOpen: userOpen)
      try ensureCurrentSession(session)
      let server = ConversationReconciliationPolicy.retainingHomeFailure(
        server: applyingConfirmedRestore(received),
        current: conversations.first { $0.id == id } ?? projection)
      await storeInBackground([server], session: session)
      try ensureCurrentSession(session)
      let loaded = conversations.first { $0.id == id && !$0.transcriptSegments.isEmpty }
      let shown = ConversationReconciliationPolicy.retainingLoadedTranscript(server: server, current: loaded ?? cached)
      if pendingMutations[id] != nil {
        updateMutationBaseline(id: id, canonical: shown)
      }
      replaceVisible(shown)
      applyPending(id: id)
      emit(.server)
      return shown
    } catch is CancellationError {
      throw CancellationError()
    } catch APIError.httpError(statusCode: 404, detail: _) where hasComeFromServer(projection ?? cached) {
      try ensureCurrentSession(session)
      remove(id: id)
      throw ConversationUnavailableError()
    } catch {
      try ensureCurrentSession(session)
      if let cached = try? await local.detail(id: id) {
        try ensureCurrentSession(session)
        return ConversationReconciliationPolicy.retainingLoadedTranscript(
          server: ConversationReconciliationPolicy.retainingHomeFailure(
            server: confirmedRestores[id] ?? cached, current: conversations.first { $0.id == id } ?? projection),
          current: cached)
      }
      try ensureCurrentSession(session)
      guard let current = conversations.first(where: { $0.id == id }) ?? confirmedRestores[id] ?? seed else {
        throw error
      }
      return current
    }
  }

  /// A recording that hasn't reached the server yet is missing there too, and that must not hide it.
  private func hasComeFromServer(_ row: ServerConversation?) -> Bool {
    row?.updatedAt != nil && row?.status != .inProgress
  }

  func setStarred(id: String, starred: Bool) async throws {
    let operation = MutationOperation.starred(requested: starred, mutationId: UUID())
    try await mutate(id: id, operation: operation) {
      try await self.remote.setStarred(id: id, starred: starred)
    }
  }

  func updateTitle(id: String, title: String) async throws {
    let operation = MutationOperation.title(requested: title, mutationId: UUID())
    try await mutate(id: id, operation: operation) {
      try await self.remote.updateTitle(id: id, title: title)
    }
  }

  /// Restore through the server's explicit keep path. Only publish/cache a
  /// successful canonical response, fenced to the account that requested it.
  func restore(id: String) async throws -> ServerConversation {
    let session = cacheWriteScope.capture()
    let token = await acquireMutationSlot(id: id)
    defer { releaseMutationSlot(id: id, token: token) }
    try ensureCurrentSession(session)
    let restored = try await remote.restore(id: id)
    try ensureCurrentSession(session)
    guard restored.id == id, !restored.discarded, !restored.deleted else {
      throw ConversationRestoreError.stillDiscarded
    }
    confirmedRestores[id] = restored
    confirmedRestoreRevisions.removeValue(forKey: id)
    try? await local.store(restored, scope: cacheWriteScope, generation: session)
    try ensureCurrentSession(session)
    replaceVisible(restored)
    emit(.server)
    return restored
  }

  /// Replace a conversation in local state with a freshly-fetched server
  /// version. Used after reprocess so the row sees the new `status` and full
  /// `structured` payload (not just title), which matters when reprocess
  /// restarts processing or completes. Unlike ordinary detail reads, this response
  /// acknowledges recovery even when it omits the list-only `home_step` field.
  func replace(_ conversation: ServerConversation) {
    let session = cacheWriteScope.capture()
    replaceVisible(conversation, preserveHomeFailure: false)
    emit(.server)
    Task {
      await storeInBackground([conversation], session: session)
    }
  }

  func moveToFolder(id: String, folderId: String?) async throws {
    let operation = MutationOperation.folder(requested: folderId, mutationId: UUID())
    try await mutate(id: id, operation: operation) {
      try await self.remote.moveToFolder(id: id, folderId: folderId)
    }
  }

  func remove(id: String) {
    let removedVisibleRow = conversations.contains { $0.id == id }
    conversations.removeAll { $0.id == id }
    pendingMutations.removeValue(forKey: id)
    if removedVisibleRow {
      if let count {
        self.count = max(0, count - 1)
      }
      // The server pages by offset; removing a loaded row shifts every
      // older row up one slot, so the next loadMore() must start one
      // position earlier or it skips the row that moved into view.
      nextPageOffset = max(0, nextPageOffset - 1)
    }
    emit(.server)
  }

  @discardableResult
  func delete(id: String) async throws -> ConversationDeleteOutcome {
    guard deletionTokens[id] == nil else { throw CancellationError() }
    let session = cacheWriteScope.capture()
    let deletionToken = UUID()
    deletionTokens[id] = deletionToken
    let token = await acquireMutationSlot(id: id)
    defer {
      releaseMutationSlot(id: id, token: token)
      if deletionTokens[id] == deletionToken {
        deletionTokens.removeValue(forKey: id)
      }
    }

    try ensureCurrentSession(session)
    try Task.checkCancellation()
    let outcome = try await remote.delete(id: id)
    try ensureCurrentSession(session)
    guard outcome.succeeded else { return outcome }
    deletedIDs.insert(id)
    do {
      try await local.delete(id: id, scope: cacheWriteScope, generation: session)
    } catch {
      logError("Conversations: Failed to evict deleted conversation from local cache", error: error)
    }
    try ensureCurrentSession(session)
    remove(id: id)
    return outcome
  }

  func reset() {
    requestGeneration += 1
    searchGeneration += 1
    cacheWriteScope.advance()
    for waiters in mutationWaiters.values {
      for waiter in waiters {
        waiter.continuation.resume()
      }
    }
    mutationWaiters = [:]
    activeMutationTokens = [:]
    deletionTokens = [:]
    confirmedRestores = [:]
    confirmedRestoreRevisions = [:]
    deletedIDs = []
    conversations = []
    count = nil
    isCountAuthoritative = false
    nextPageOffset = 0
    hasMore = false
    isLoadingMore = false
    error = nil
    isLoading = false
    pendingMutations = [:]
    mutationBaselines = [:]
    emit(.server)
  }

  private func mergeNextPage(_ page: [ServerConversation]) {
    var indexByID = [String: Int]()
    for (index, conversation) in conversations.enumerated() {
      indexByID[conversation.id] = index
    }
    for conversation in page {
      if let index = indexByID[conversation.id] {
        conversations[index] = conversation
      } else {
        indexByID[conversation.id] = conversations.count
        conversations.append(conversation)
      }
    }
  }

  private func mutate(
    id: String,
    operation: MutationOperation,
    remotely: () async throws -> ServerConversation
  ) async throws {
    guard deletionTokens[id] == nil else { throw CancellationError() }
    let session = cacheWriteScope.capture()
    if mutationBaselines[id] == nil {
      mutationBaselines[id] = conversations.first { $0.id == id }
    }
    var mutation = pendingMutations[id] ?? ConversationPendingMutation()
    operation.stage(in: &mutation)
    pendingMutations[id] = mutation
    applyPending(id: id)
    emit(.optimistic)

    let token = await acquireMutationSlot(id: id)
    defer { releaseMutationSlot(id: id, token: token) }

    do {
      try Task.checkCancellation()
      try ensureCurrentSession(session)
      let canonical = try await remotely()
      try ensureCurrentSession(session)
      updateMutationBaseline(id: id, canonical: canonical)
      _ = clearPendingField(id: id, operation: operation)
      replaceVisible(canonical)
      applyPending(id: id)
      try? await local.store(canonical, scope: cacheWriteScope, generation: session)
      try ensureCurrentSession(session)
      emit(.server)
      discardMutationBaselineIfSettled(id: id)
    } catch is CancellationError {
      if cacheWriteScope.isCurrent(session) {
        rollbackPendingField(id: id, operation: operation)
      }
      throw CancellationError()
    } catch {
      try ensureCurrentSession(session)
      rollbackPendingField(id: id, operation: operation)
      throw error
    }
  }

  private func rollbackPendingField(id: String, operation: MutationOperation) {
    let shouldRollback = clearPendingField(id: id, operation: operation)
    if shouldRollback,
      let baseline = mutationBaselines[id],
      let index = conversations.firstIndex(where: { $0.id == id })
    {
      conversations[index] = operation.rollback(conversations[index], to: baseline)
      applyPending(id: id)
    }
    emit(.rollback)
    discardMutationBaselineIfSettled(id: id)
  }

  private func clearPendingField(id: String, operation: MutationOperation) -> Bool {
    guard var mutation = pendingMutations[id] else { return false }
    let cleared = operation.clearIfCurrent(in: &mutation)
    if mutation.isEmpty {
      pendingMutations.removeValue(forKey: id)
    } else {
      pendingMutations[id] = mutation
    }
    return cleared
  }

  private func updateMutationBaseline(id: String, canonical: ServerConversation) {
    guard let existing = mutationBaselines[id] else {
      mutationBaselines[id] = canonical
      return
    }
    if let incomingRevision = canonical.updatedAt,
      let existingRevision = existing.updatedAt,
      incomingRevision < existingRevision
    {
      return
    }
    mutationBaselines[id] = canonical
  }

  private func discardMutationBaselineIfSettled(id: String) {
    if pendingMutations[id] == nil {
      mutationBaselines.removeValue(forKey: id)
    }
  }

  private func acquireMutationSlot(id: String) async -> UUID {
    let token = UUID()
    guard activeMutationTokens[id] != nil else {
      activeMutationTokens[id] = token
      return token
    }
    await withCheckedContinuation { continuation in
      mutationWaiters[id, default: []].append(
        MutationWaiter(token: token, continuation: continuation)
      )
    }
    return token
  }

  private func releaseMutationSlot(id: String, token: UUID) {
    guard activeMutationTokens[id] == token else { return }
    guard var waiters = mutationWaiters[id], !waiters.isEmpty else {
      activeMutationTokens.removeValue(forKey: id)
      mutationWaiters.removeValue(forKey: id)
      return
    }
    let next = waiters.removeFirst()
    activeMutationTokens[id] = next.token
    if waiters.isEmpty {
      mutationWaiters.removeValue(forKey: id)
    } else {
      mutationWaiters[id] = waiters
    }
    next.continuation.resume()
  }

  private func ensureCurrentSession(_ generation: Int) throws {
    try cacheWriteScope.ensureCurrent(generation)
  }

  private func applyPending(id: String) {
    guard let index = conversations.firstIndex(where: { $0.id == id }) else { return }
    conversations[index] = ConversationReconciliationPolicy.apply(
      mutation: pendingMutations[id],
      to: conversations[index]
    )
  }

  private func replaceVisible(_ conversation: ServerConversation, preserveHomeFailure: Bool = true) {
    guard matchesCurrentQuery(conversation) else {
      let removedVisibleRow = conversations.contains { $0.id == conversation.id }
      conversations.removeAll { $0.id == conversation.id }
      if removedVisibleRow {
        if let count {
          self.count = max(0, count - 1)
        }
        // Same offset shift as `remove(id:)`: a row leaving the current
        // filter (e.g. unstarring under Starred) vacates a loaded slot,
        // so the next page must start one position earlier.
        nextPageOffset = max(0, nextPageOffset - 1)
      }
      return
    }
    guard let index = conversations.firstIndex(where: { $0.id == conversation.id }) else { return }
    let existing = conversations[index]
    if let incoming = conversation.updatedAt,
      let current = existing.updatedAt,
      incoming < current
    {
      return
    }
    let row =
      preserveHomeFailure
      ? ConversationReconciliationPolicy.retainingHomeFailure(server: conversation, current: existing)
      : conversation
    conversations[index] = ConversationReconciliationPolicy.retainingLoadedTranscript(server: row, current: existing)
  }

  private func matchesCurrentQuery(_ conversation: ServerConversation) -> Bool {
    guard let query = currentQuery else { return true }
    if conversation.deleted || (!query.includeDiscarded && conversation.discarded) { return false }
    if query.starredOnly && !conversation.starred { return false }
    if let folderId = query.folderId, conversation.folderId != folderId { return false }
    if let date = query.date {
      let calendar = Calendar.current
      let start = calendar.startOfDay(for: date)
      guard let end = calendar.date(byAdding: .day, value: 1, to: start) else { return false }
      let conversationDate = conversation.startedAt ?? conversation.createdAt
      if conversationDate < start || conversationDate >= end { return false }
    }
    return true
  }

  /// A search index may lag the restore response. Never let an older hidden
  /// hit undo that confirmed mutation; a newer server decision remains truth.
  private func applyingConfirmedRestore(_ row: ServerConversation) -> ServerConversation {
    guard let restored = confirmedRestores[row.id] else { return row }
    // Reprocess can echo the pre-write revision (or omit it). Learn a revision
    // floor only from a subsequent visible server row, never from that echo.
    let newer = row.updatedAt.flatMap { incoming in confirmedRestoreRevisions[row.id].map { incoming > $0 } } ?? false
    let current = row.updatedAt.map { incoming in restored.updatedAt.map { incoming >= $0 } ?? true } ?? false
    if row.deleted || (row.discarded && newer) {
      confirmedRestores.removeValue(forKey: row.id)
      confirmedRestoreRevisions.removeValue(forKey: row.id)
      return row
    }
    if !row.discarded && current {
      let retained = ConversationReconciliationPolicy.retainingLoadedTranscript(server: row, current: restored)
      confirmedRestores[row.id] = retained
      confirmedRestoreRevisions[row.id] = row.updatedAt
      return retained
    }
    return restored
  }

  /// The server's rows without those deleted while the request ran.
  private func accepting(_ received: [ServerConversation]) -> [ServerConversation] {
    received.filter { !deletedIDs.contains($0.id) }.map(applyingConfirmedRestore)
  }

  private func storeInBackground(_ server: [ServerConversation], session: Int) async {
    try? await local.storeMany(server, scope: cacheWriteScope, generation: session)
    // A row deleted before or during the write must not stay in the cache.
    for row in server where deletedIDs.contains(row.id) {
      try? await local.delete(id: row.id, scope: cacheWriteScope, generation: session)
    }
  }

  private func emit(_ source: ConversationSnapshotSource) {
    onSnapshot?(
      ConversationRepositorySnapshot(
        conversations: conversations,
        count: count,
        isLoading: isLoading,
        error: error,
        source: source
      )
    )
  }
}
