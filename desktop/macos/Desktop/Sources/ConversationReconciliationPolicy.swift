import Foundation

/// Local user edits that have succeeded locally/API-side but may not be reflected
/// in the next eventually-consistent server list response yet.
///
/// The reconciliation layer treats these as short-lived overlays. Everything
/// else in the server list remains authoritative over cache data.
///
/// Each field carries its own `recordedAt` so that a later star or folder change
/// does not accidentally refresh the TTL of an older title overlay (and vice-versa).
struct ConversationPendingMutation: Equatable {
  var title: String?
  var starred: Bool?
  var titleRecordedAt: Date?
  var starredRecordedAt: Date?
  private(set) var titleMutationId: UUID?
  private(set) var starredMutationId: UUID?
  private(set) var folderId: String?
  private(set) var hasFolderIdMutation: Bool = false
  private(set) var folderIdRecordedAt: Date?
  private(set) var folderIdMutationId: UUID?

  var isEmpty: Bool {
    title == nil && starred == nil && !hasFolderIdMutation
  }

  mutating func setTitle(_ title: String?, mutationId: UUID = UUID()) {
    self.title = title
    titleRecordedAt = Date()
    titleMutationId = mutationId
  }

  mutating func setStarred(_ starred: Bool, mutationId: UUID = UUID()) {
    self.starred = starred
    starredRecordedAt = Date()
    starredMutationId = mutationId
  }

  mutating func setFolderId(_ folderId: String?, mutationId: UUID = UUID()) {
    self.folderId = folderId
    hasFolderIdMutation = true
    folderIdRecordedAt = Date()
    folderIdMutationId = mutationId
  }

  mutating func clearTitle(mutationId: UUID) -> Bool {
    guard titleMutationId == mutationId else { return false }
    self.title = nil
    titleRecordedAt = nil
    titleMutationId = nil
    return true
  }

  mutating func clearStarred(mutationId: UUID) -> Bool {
    guard starredMutationId == mutationId else { return false }
    self.starred = nil
    starredRecordedAt = nil
    starredMutationId = nil
    return true
  }

  mutating func clearFolderId(mutationId: UUID) -> Bool {
    guard hasFolderIdMutation, folderIdMutationId == mutationId else { return false }
    self.folderId = nil
    hasFolderIdMutation = false
    folderIdRecordedAt = nil
    folderIdMutationId = nil
    return true
  }

  /// Expire individual fields whose TTL has elapsed. The whole mutation is
  /// removed once every field has either resolved or expired.
  mutating func expireFields(now: Date, ttl: TimeInterval) {
    if title != nil, let recorded = titleRecordedAt,
      now.timeIntervalSince(recorded) > ttl
    {
      title = nil
      titleRecordedAt = nil
      titleMutationId = nil
    }
    if starred != nil, let recorded = starredRecordedAt,
      now.timeIntervalSince(recorded) > ttl
    {
      starred = nil
      starredRecordedAt = nil
      starredMutationId = nil
    }
    if hasFolderIdMutation, let recorded = folderIdRecordedAt,
      now.timeIntervalSince(recorded) > ttl
    {
      folderId = nil
      hasFolderIdMutation = false
      folderIdRecordedAt = nil
      folderIdMutationId = nil
    }
  }

}

struct ConversationReconciliationResult: Equatable {
  let conversations: [ServerConversation]
  let pendingMutations: [String: ConversationPendingMutation]
}

enum ConversationReconciliationPolicy {
  /// Merge a server-authoritative list response over whatever the UI currently
  /// renders. The server controls list ordering and all non-pending fields;
  /// local state only survives as explicit pending user-edit overlays.
  static func mergeList(
    server: [ServerConversation],
    current: [ServerConversation],
    activeLocalCaptureIds: Set<String> = [],
    pendingMutations: [String: ConversationPendingMutation] = [:],
    now: Date = Date(),
    pendingMutationTTL: TimeInterval = 120
  ) -> ConversationReconciliationResult {
    let serverIds = Set(server.map(\.id))
    var nextPending = pendingMutations

    // Per-field TTL expiration: each overlay field is independently evaluated
    // so a recent star change doesn't keep an older title overlay alive.
    for id in nextPending.keys {
      nextPending[id]?.expireFields(now: now, ttl: pendingMutationTTL)
      if nextPending[id]?.isEmpty ?? true {
        nextPending.removeValue(forKey: id)
      }
    }

    let currentByID = Dictionary(current.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
    var merged = server.map { serverConversation in
      apply(
        mutation: nextPending[serverConversation.id],
        to: retainingLoadedTranscript(server: serverConversation, current: currentByID[serverConversation.id])
      )
    }

    // Preserve genuinely local in-progress rows that have not reached the
    // backend yet. Synced cache rows missing from the server response are not
    // retained, because doing so masks filtered/deleted/backend-updated state.
    let localOnly = current.filter { conversation in
      !serverIds.contains(conversation.id)
        && shouldPreserveLocalOnly(conversation, activeLocalCaptureIds: activeLocalCaptureIds)
    }
    merged.append(contentsOf: localOnly)

    return ConversationReconciliationResult(
      conversations: merged,
      pendingMutations: nextPending
    )
  }

  /// Detail endpoints on older servers omit the list-only Home projection.
  /// Keep that failure while the pipeline is still active; terminal status or
  /// an explicit projection can acknowledge recovery. A transcription step is
  /// kept until the detail brings a transcript, or the row would read as a
  /// summary that is stuck.
  static func retainingHomeFailure(
    server: ServerConversation,
    current: ServerConversation?
  ) -> ServerConversation {
    guard server.homeStep == nil, let current, current.id == server.id,
      [.inProgress, .processing, .merging].contains(server.status),
      current.homeStep == "failed"
        || (current.homeStep == "transcribing" && server.transcriptSegmentsIncluded
          && server.transcriptSegments.isEmpty)
    else { return server }
    var retained = server
    retained.homeStep = current.homeStep
    return retained
  }

  /// List responses omit `transcript_segments`; that means "not loaded", not
  /// "empty". A row that already holds a loaded transcript (local capture
  /// cache, or a detail fetch) keeps it so a processing row's provisional
  /// title does not flicker back to the clock on every list refresh.
  /// An empty transcript doesn't prove silence either: the server also sends
  /// one when it couldn't read the words.
  static func retainingLoadedTranscript(
    server: ServerConversation,
    current: ServerConversation?
  ) -> ServerConversation {
    guard !server.transcriptSegmentsIncluded || answersWithoutWords(server),
      let current, !current.transcriptSegments.isEmpty
    else { return server }
    // A projected list row is bound to the server's current transcript. Do not attach a
    // previously loaded transcript unless its verified projection names the same bytes.
    if let projection = server.localSummary {
      guard current.localSummary?.transcriptVerified == true,
        current.localSummary?.transcriptSha256 == projection.transcriptSha256
      else { return server }
    }
    var retained = server
    retained.transcriptSegments = current.transcriptSegments
    retained.transcriptSegmentsIncluded = true
    retained.localSummary?.transcriptVerified = true
    return retained
  }

  /// A transcript that came back empty, though the server neither locks nor deletes the conversation.
  private static func answersWithoutWords(_ server: ServerConversation) -> Bool {
    server.transcriptSegmentsIncluded && server.transcriptSegments.isEmpty && !server.isLocked && !server.deleted
  }

  static func apply(
    mutation: ConversationPendingMutation?,
    to serverConversation: ServerConversation
  ) -> ServerConversation {
    guard let mutation, !mutation.isEmpty else {
      return serverConversation
    }

    var structured = serverConversation.structured
    if let title = mutation.title {
      structured.title = title
    }

    return ServerConversation(
      id: serverConversation.id,
      createdAt: serverConversation.createdAt,
      updatedAt: serverConversation.updatedAt,
      startedAt: serverConversation.startedAt,
      finishedAt: serverConversation.finishedAt,
      arrivalAt: serverConversation.arrivalAt,
      isFromCache: serverConversation.isFromCache,
      structured: structured,
      transcriptSegments: serverConversation.transcriptSegments,
      transcriptSegmentsIncluded: serverConversation.transcriptSegmentsIncluded,
      geolocation: serverConversation.geolocation,
      photos: serverConversation.photos,
      appsResults: serverConversation.appsResults,
      source: serverConversation.source,
      language: serverConversation.language,
      status: serverConversation.status,
      homeStep: serverConversation.homeStep,
      tileState: serverConversation.tileState,
      transcriptionWaitState: serverConversation.transcriptionWaitState,
      transcriptionAdmission: serverConversation.transcriptionAdmission,
      discarded: serverConversation.discarded,
      deleted: serverConversation.deleted,
      isLocked: serverConversation.isLocked,
      visibility: serverConversation.visibility,
      starred: mutation.starred ?? serverConversation.starred,
      folderId: mutation.hasFolderIdMutation ? mutation.folderId : serverConversation.folderId,
      inputDeviceName: serverConversation.inputDeviceName,
      deferred: serverConversation.deferred,
      localSummary: serverConversation.localSummary,
      captureGroup: serverConversation.captureGroup
    )
  }

  private static func shouldPreserveLocalOnly(
    _ conversation: ServerConversation, activeLocalCaptureIds: Set<String>
  ) -> Bool {
    activeLocalCaptureIds.contains(conversation.id)
      && conversation.status == .inProgress && !conversation.deleted && !conversation.discarded
  }
}
