@preconcurrency import AVFoundation
import Combine
import SwiftUI
@preconcurrency import UserNotifications

@MainActor
extension AppState {
  private var currentConversationQuery: ConversationListQuery {
    ConversationListQuery(
      starredOnly: showStarredOnly,
      date: selectedDateFilter,
      folderId: selectedFolderId,
      includeDiscarded: showDiscardedConversations
    )
  }

  /// Cache-first load owned by ConversationRepository. The repository emits
  /// the cached projection immediately and quietly replaces it with server truth.
  func loadConversations() async {
    await conversationRepository.load(query: currentConversationQuery)
    // Every capture-stop path ends here; the Saving card has held the Live
    // card's slot until this load could show the conversation as a row.
    isFinalizingCapture = false
    NotificationCenter.default.post(name: .conversationsPageDidLoad, object: nil)
  }

  /// Server-only revalidation for activation and Cmd+R. Returns whether the server answered.
  @discardableResult
  func refreshConversations() async -> Bool {
    guard AuthState.shared.isSignedIn else { return false }
    let answered = await conversationRepository.refresh(query: currentConversationQuery)
    NotificationCenter.default.post(name: .conversationsPageDidLoad, object: nil)
    return answered
  }

  var canLoadMoreConversations: Bool {
    conversationRepository.hasMore
  }

  func loadMoreConversations() async {
    await conversationRepository.loadMore()
  }

  /// Say that a change was not saved. A cancelled one was replaced by a newer action or account.
  private func noticeFailedChange(_ message: String, _ error: Error) {
    guard !(error is CancellationError) else { return }
    OmiToastCenter.shared.notice(message, systemImage: "exclamationmark.triangle")
  }

  /// Optimistically update star state, then settle from the canonical mutation response.
  func setConversationStarred(_ conversationId: String, starred: Bool) async {
    do {
      try await conversationRepository.setStarred(id: conversationId, starred: starred)
      conversationChanged.send((id: conversationId, deleted: false))
    } catch {
      logError("Conversations: Failed to update starred state", error: error)
      noticeFailedChange("Couldn't change the star. Try again.", error)
    }
  }

  /// Toggle starred filter and reload conversations
  func toggleStarredFilter() async {
    showStarredOnly.toggle()
    await loadConversations()
  }

  /// Set date filter and reload conversations
  func setDateFilter(_ date: Date?) async {
    selectedDateFilter = date
    await loadConversations()
  }

  /// Clear all filters and reload conversations
  func clearFilters() async {
    showStarredOnly = false
    showDiscardedConversations = false
    selectedDateFilter = nil
    selectedFolderId = nil
    await loadConversations()
  }

  func toggleDiscardedConversations() async {
    showDiscardedConversations.toggle()
    cancelConversationSearch()
    await loadConversations()
  }

  func restoreConversation(_ id: String) async throws -> ServerConversation {
    let generation = ownerScopeGeneration
    let restored = try await conversationRepository.restore(id: id)
    guard generation == ownerScopeGeneration else { throw CancellationError() }
    conversationRestored.send(restored)
    return restored
  }

  /// Set folder filter and reload conversations
  func setFolderFilter(_ folderId: String?) async {
    selectedFolderId = folderId
    await loadConversations()
  }

  // MARK: - Folder Management

  /// Load folders from API. `fetch` is a test seam (production uses APIClient).
  func loadFolders(fetch: (() async throws -> [Folder])? = nil) async {
    guard !isLoadingFolders else { return }

    isLoadingFolders = true
    let generation = ownerScopeGeneration

    do {
      let fetchedFolders: [Folder]
      if let fetch {
        fetchedFolders = try await fetch()
      } else {
        fetchedFolders = try await APIClient.shared.getFolders()
      }
      // Owner fence: a previous account's in-flight response must not
      // repopulate folders after an account switch reset them.
      guard generation == ownerScopeGeneration else { return }
      folders = fetchedFolders
      log("Folders: Loaded \(fetchedFolders.count) folders")
    } catch {
      guard generation == ownerScopeGeneration else { return }
      logError("Folders: Failed to load", error: error)
    }

    isLoadingFolders = false
  }

  /// Create a new folder
  func createFolder(name: String, description: String? = nil, color: String? = nil) async -> Folder? {
    let generation = ownerScopeGeneration
    do {
      let folder = try await APIClient.shared.createFolder(
        name: name, description: description, color: color)
      // Fence like loadFolders: an in-flight mutation must not repopulate the
      // next account's folders after an in-place account switch reset them.
      guard generation == ownerScopeGeneration else { return nil }
      folders.append(folder)
      log("Folders: Created folder '\(name)'")
      return folder
    } catch {
      logError("Folders: Failed to create folder", error: error)
      if generation == ownerScopeGeneration { noticeFailedChange("Couldn't create the folder. Try again.", error) }
      return nil
    }
  }

  /// Delete a folder
  @discardableResult
  func deleteFolder(_ folderId: String, moveToFolderId: String? = nil) async -> Bool {
    let generation = ownerScopeGeneration
    do {
      try await APIClient.shared.deleteFolder(id: folderId, moveToFolderId: moveToFolderId)
      guard generation == ownerScopeGeneration else { return false }
      folders.removeAll { $0.id == folderId }
      if selectedFolderId == folderId {
        selectedFolderId = nil
      }
      log("Folders: Deleted folder \(folderId)")
      return true
    } catch {
      logError("Folders: Failed to delete folder", error: error)
      if generation == ownerScopeGeneration { noticeFailedChange("Couldn't delete the folder. Try again.", error) }
      return false
    }
  }

  /// Update a folder
  @discardableResult
  func updateFolder(_ folderId: String, name: String?, description: String?, color: String?) async -> Bool {
    let generation = ownerScopeGeneration
    do {
      let updated = try await APIClient.shared.updateFolder(
        id: folderId, name: name, description: description, color: color)
      guard generation == ownerScopeGeneration else { return false }
      if let index = folders.firstIndex(where: { $0.id == folderId }) {
        folders[index] = updated
      }
      log("Folders: Updated folder \(folderId)")
      return true
    } catch {
      logError("Folders: Failed to update folder", error: error)
      if generation == ownerScopeGeneration { noticeFailedChange("Couldn't change the folder. Try again.", error) }
      return false
    }
  }

  /// Move a conversation through the single conversation repository.
  func moveConversationToFolder(_ conversationId: String, folderId: String?) async {
    do {
      try await conversationRepository.moveToFolder(id: conversationId, folderId: folderId)
      conversationChanged.send((id: conversationId, deleted: false))
      log("Folders: Moved conversation \(conversationId) to folder \(folderId ?? "none")")
    } catch {
      logError("Folders: Failed to move conversation to folder", error: error)
      noticeFailedChange("Couldn't move the conversation. Try again.", error)
    }
  }

  /// Optimistically update title, then settle from the canonical mutation response.
  @discardableResult
  func updateConversationTitle(_ conversationId: String, title: String) async -> Bool {
    do {
      try await conversationRepository.updateTitle(id: conversationId, title: title)
      conversationChanged.send((id: conversationId, deleted: false))
      return true
    } catch {
      logError("Conversations: Failed to update title", error: error)
      noticeFailedChange("Couldn't rename the conversation. Try again.", error)
      return false
    }
  }

  /// Replace a conversation in local state with a freshly-fetched server
  /// version. Used after reprocess so the row sees the new `status` and full
  /// `structured` payload (not just title), which matters when reprocess
  /// transitions a `.failed` conversation back to `.completed`.
  func replaceConversation(_ refreshed: ServerConversation) {
    conversationRepository.replace(refreshed)
  }

  func loadConversationDetail(
    _ conversation: ServerConversation,
    polling: Bool = false,
    userOpen: Bool = false,
    onCached: ((ServerConversation) -> Void)? = nil,
    onUnavailable: (() -> Void)? = nil
  ) async -> ServerConversation {
    do {
      return try await conversationRepository.detail(
        id: conversation.id,
        seed: conversation,
        polling: polling,
        userOpen: userOpen,
        onCached: onCached
      )
    } catch {
      if error is ConversationUnavailableError {
        conversationChanged.send((id: conversation.id, deleted: true))
        onUnavailable?()
      }
      return conversation
    }
  }

  /// Loads a conversation by id through the repository, for callers that hold
  /// only an id (a capture-group member the list has not loaded). Nil on failure.
  func loadConversation(id: String) async -> ServerConversation? {
    do {
      return try await conversationRepository.detail(id: id)
    } catch {
      if error is ConversationUnavailableError { conversationChanged.send((id: id, deleted: true)) }
      logError("Conversations: Failed to load conversation by id", error: error)
      return nil
    }
  }

  func searchConversations(_ query: String) async throws -> [ServerConversation] {
    try await conversationRepository.search(text: query, includeDiscarded: showDiscardedConversations)
  }

  func cancelConversationSearch() {
    conversationRepository.cancelSearch()
  }

  func deleteConversation(_ conversationId: String) async -> ConversationDeleteOutcome {
    do {
      let outcome = try await conversationRepository.delete(id: conversationId)
      if outcome.succeeded {
        HomeFailurePlacementStore.shared.forget(conversationId)
        // The server removes this conversation's memories with it.
        NotificationCenter.default.post(
          name: .conversationDeleted, object: nil,
          userInfo: ["conversationId": conversationId, "localOnly": true])
        conversationChanged.send((id: conversationId, deleted: true))
      }
      return outcome
    } catch {
      logError("Conversations: Failed to delete conversation", error: error)
      return .failed(message: UserFacingErrorPresentation.message(for: error, while: .conversationDeletion))
    }
  }

  /// Splits a recording out of the event it was grouped into, then refetches so
  /// every member's membership reflects the server.
  func separateConversationFromCaptureGroup(_ conversationId: String) async -> Bool {
    do {
      try await APIClient.shared.separateConversationFromCaptureGroup(id: conversationId)
      await refreshConversations()
      return true
    } catch {
      logError("Conversations: Failed to separate conversation from its capture group", error: error)
      return false
    }
  }

  // MARK: - People (Speaker Profiles)

  /// Fetches all people from the OMI API. `fetch` is a test seam.
  func fetchPeople(fetch: (() async throws -> [Person])? = nil) async {
    let generation = ownerScopeGeneration
    do {
      let fetchedPeople: [Person]
      if let fetch {
        fetchedPeople = try await fetch()
      } else {
        fetchedPeople = try await APIClient.shared.getPeople()
      }
      // Owner fence: see loadFolders.
      guard generation == ownerScopeGeneration else { return }
      people = fetchedPeople
      log("People: Loaded \(fetchedPeople.count) people")
    } catch {
      guard generation == ownerScopeGeneration else { return }
      logError("People: Failed to load", error: error)
    }
  }

  /// Creates a new person and adds to local cache
  func createPerson(name: String) async -> Person? {
    let generation = ownerScopeGeneration
    do {
      let person = try await APIClient.shared.createPerson(name: name)
      guard generation == ownerScopeGeneration else { return nil }
      people.append(person)
      log("People: Created person '\(name)' with id \(person.id)")
      return person
    } catch {
      logError("People: Failed to create person", error: error)
      return nil
    }
  }

  /// Assigns segments to a person or user via bulk API
  /// When a backend bulk-assign fails, only "the conversation does not exist
  /// there yet" may fall back to a local-first assignment — any other failure
  /// (auth, validation, server error) must surface to the user, because the
  /// backend HAS the conversation and rejected the change.
  enum SpeakerAssignmentFallbackPolicy {
    static func keepsAssignmentLocally(statusCode: Int) -> Bool {
      statusCode == 404
    }
  }

  /// The wire targets a caller may send: backend segment ids, or `#index:N`
  /// positional fallbacks for segments stored without ids (the same contract
  /// the backend's `_resolve_bulk_segment_indices` accepts). The local half of
  /// an assignment must resolve BOTH — matching only ids silently drops every
  /// positional target on the floor.
  enum SpeakerAssignmentTargets {
    static let indexPrefix = "#index:"

    static func parse(_ targets: [String]) -> (ids: [String], orders: [Int]) {
      var ids: [String] = []
      var orders: [Int] = []
      for target in targets {
        if target.hasPrefix(indexPrefix), let order = Int(target.dropFirst(indexPrefix.count)) {
          orders.append(order)
        } else {
          ids.append(target)
        }
      }
      return (ids, orders)
    }
  }

  func assignSpeakerToSegments(
    conversationId: String,
    segmentIds: [String],
    personId: String?,
    isUser: Bool,
    isCurrent: @MainActor () -> Bool = { true }
  ) async -> Bool {
    do {
      try await APIClient.shared.assignSegmentsBulk(
        conversationId: conversationId,
        segmentIds: segmentIds,
        isUser: isUser,
        personId: personId
      )
      log("People: Assigned \(segmentIds.count) segments in conversation \(conversationId)")
    } catch let APIError.httpError(statusCode, _)
      where SpeakerAssignmentFallbackPolicy.keepsAssignmentLocally(statusCode: statusCode)
    {
      // The conversation has not reached the backend yet (a pending local session,
      // or one recovering from local fallback data). The assignment is still the
      // user's decision: keep it locally — the finalization sync uploads every
      // segment's person_id/is_user with the conversation itself, so the backend
      // converges once the session syncs. Failing here surfaced as the
      // "Couldn't assign this speaker" report on Beta.
      log("People: Conversation \(conversationId) not on backend yet; keeping speaker assignment local")
      guard isCurrent() else { return false }
      // Here the local store is the ONLY holder of the user's decision — if the
      // write did not land (no matching session, no matching segment, or a
      // storage error) reporting success would silently drop the assignment.
      let persisted = await applySpeakerAssignmentLocally(
        conversationId: conversationId, segmentIds: segmentIds, personId: personId, isUser: isUser)
      DesktopDiagnosticsManager.shared.recordFallback(
        area: "speaker_assignment",
        from: "backend_bulk_assign",
        to: "local_store",
        reason: "conversation_not_synced",
        outcome: persisted ? .degraded : .exhausted
      )
      if !persisted {
        log(
          "People: Conversation \(conversationId) is neither on the backend (\(statusCode)) nor in local storage — assignment failed"
        )
      }
      return persisted
    } catch {
      logError("People: Failed to assign segments", error: error)
      return false
    }
    // Backend accepted the change — it owns the assignment now. The local
    // mirror is best-effort: a conversation recorded on another device has no
    // local session, and 0 updated rows is expected there.
    guard isCurrent() else { return true }
    _ = await applySpeakerAssignmentLocally(
      conversationId: conversationId, segmentIds: segmentIds, personId: personId, isUser: isUser)
    return true
  }

  /// Apply the same assignment to any conversation copy, including the detail and list.
  static func assigningSpeaker(
    _ conversation: ServerConversation, targets: [String], personId: String?, isUser: Bool
  ) -> ServerConversation {
    var updated = conversation
    let parsed = SpeakerAssignmentTargets.parse(targets)
    let ids = Set(parsed.ids)
    let orders = Set(parsed.orders)
    for index in updated.transcriptSegments.indices
    where ids.contains(updated.transcriptSegments[index].id)
      || updated.transcriptSegments[index].backendId.map(ids.contains) == true
      || orders.contains(index)
    {
      let old = updated.transcriptSegments[index]
      updated.transcriptSegments[index] = TranscriptSegment(
        id: old.id, backendId: old.backendId, text: old.text, speaker: old.speaker,
        isUser: isUser, personId: isUser ? nil : personId, start: old.start,
        end: old.end, translations: old.translations)
    }
    return updated
  }

  /// Give segments shown under a placeholder person the id the server created for them.
  static func replacingSpeaker(
    _ placeholderId: String, with personId: String, in conversation: ServerConversation
  ) -> ServerConversation {
    let targets = conversation.transcriptSegments.filter { $0.personId == placeholderId }.map(\.id)
    guard !targets.isEmpty else { return conversation }
    return assigningSpeaker(conversation, targets: targets, personId: personId, isUser: false)
  }

  /// The local SQLite cache survives restarts and carries assignments for pending sessions.
  /// - Returns: whether the SQLite write actually updated at least one segment.
  ///   False means nothing durable holds the assignment (no local session, no
  ///   matching segment, or a storage error).
  @discardableResult
  private func applySpeakerAssignmentLocally(
    conversationId: String,
    segmentIds: [String],
    personId: String?,
    isUser: Bool
  ) async -> Bool {
    let targets = SpeakerAssignmentTargets.parse(segmentIds)
    // Also update the local SQLite cache so the assignment survives restarts —
    // and, for a conversation the backend does not have yet, so the finalization
    // sync can carry person_id/is_user up with the session. Awaited: returning
    // success before the write lands would let a quit drop the user's decision.
    do {
      let updatedRows = try await TranscriptionStorage.shared.updateSpeakerAssignmentByBackendId(
        conversationId,
        segmentIds: targets.ids,
        fallbackSegmentOrders: targets.orders,
        isUser: isUser,
        personId: isUser ? nil : personId
      )
      return updatedRows > 0
    } catch {
      logError("People: Failed to persist speaker assignment locally", error: error)
      return false
    }
  }

  enum LiveSpeakerAssignment {
    struct Context {
      let backendConversationId: String?
      let sessionId: Int64?
    }

    @MainActor
    static func run(
      context: Context,
      isCurrent: @MainActor () -> Bool,
      persistBackend: (String) async throws -> [String],
      persistLocal: (Int64) async throws -> Int,
      flushPendingWrites: () async -> Void,
      notifySocket: ([String]) -> Void,
      applyAssignment: @MainActor () -> Void
    ) async -> Bool {
      guard isCurrent() else { return false }
      if let backendId = context.backendConversationId {
        let acknowledgedIds: [String]
        do {
          acknowledgedIds = try await persistBackend(backendId)
        } catch {
          return false
        }
        guard isCurrent() else { return false }
        notifySocket(acknowledgedIds)
        applyAssignment()
        if isCurrent(), let sessionId = context.sessionId {
          _ = try? await persistLocal(sessionId)
        }
        return true
      }

      await flushPendingWrites()
      guard isCurrent() else { return false }
      guard let sessionId = context.sessionId else { return false }
      let updated: Int
      do {
        updated = try await persistLocal(sessionId)
      } catch {
        return false
      }
      guard updated > 0 else { return false }
      guard isCurrent() else { return false }
      applyAssignment()
      return true
    }
  }

  func assignLiveSpeaker(speakerId: Int, personId: String) async -> Bool {
    guard isTranscribing else { return false }
    let context = LiveSpeakerAssignment.Context(
      backendConversationId: currentBackendConversationId ?? pendingBackendConversationId,
      sessionId: currentSessionId
    )
    let owner = RecordingOwnerScope.binding
    let session = RuntimeOwnerIdentity.captureAuthorizationSnapshot()
    let ownerGeneration = ownerScopeGeneration
    let generation = recordingGeneration
    let useLocalSTT = sttSession.useLocalSTT
    let isCurrent: @MainActor () -> Bool = { [weak self] in
      guard let self else { return false }
      return self.isTranscribing
        && self.ownerScopeGeneration == ownerGeneration
        && self.recordingGeneration == generation
        && self.currentSessionId == context.sessionId
        && (self.currentBackendConversationId ?? self.pendingBackendConversationId)
          == context.backendConversationId
        && self.sttSession.useLocalSTT == useLocalSTT
    }

    return await LiveSpeakerAssignment.run(
      context: context,
      isCurrent: isCurrent,
      persistBackend: { backendId in
        guard let session else { throw APIError.unauthorized }
        let updated = try await RecordingOwnerScope.$authorization.withValue(session) {
          try await APIClient.shared.assignConversationSpeaker(
            conversationId: backendId, speakerId: speakerId, personId: personId)
        }
        guard updated.id == backendId else { throw APIError.invalidResponse }
        return updated.transcriptSegments
          .filter { $0.speakerId == speakerId && $0.personId == personId && !$0.isUser }
          .compactMap(\.id)
      },
      persistLocal: { sessionId in
        try await RecordingOwnerScope.$ownerID.withValue(owner) {
          try await TranscriptionStorage.shared.updateLiveSpeakerAssignment(
            sessionId: sessionId, speakerId: speakerId, personId: personId)
        }
      },
      flushPendingWrites: { await flushTranscriptPersistence() },
      notifySocket: { [weak self] segmentIds in
        self?.transcriptionService?.notifySpeakerAssigned(
          personId: personId, segmentIds: segmentIds)
      },
      applyAssignment: { [weak self] in
        self?.liveSpeakerPersonMap[speakerId] = personId
        self?.liveManualSpeakerPersonMap[speakerId] = personId
      }
    )
  }

  // MARK: - Backend Segment Handling

  /// Handle incoming transcript segments from Python backend `/v4/listen`.
  /// Backend sends pre-merged segments with speaker attribution — no client-side word merging needed.
}
