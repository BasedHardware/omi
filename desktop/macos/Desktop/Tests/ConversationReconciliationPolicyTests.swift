import XCTest

@testable import Omi_Computer

final class ConversationReconciliationPolicyTests: XCTestCase {
  func testPendingMutationPreservesUnrecognizedVisibilityForSiriScope() {
    let server = makeConversation(id: "hidden", visibility: "hidden")
    var mutation = ConversationPendingMutation()
    mutation.setTitle("Changed title")
    let result = ConversationReconciliationPolicy.apply(mutation: mutation, to: server)
    XCTAssertEqual(result.visibility, "hidden")
  }

  func testAudioClockCopyPreservesUnrecognizedVisibilityForSiriScope() {
    let server = makeConversation(id: "hidden", visibility: "hidden")
    XCTAssertEqual(server.onAudioClock(segments: [], startedAt: server.createdAt).visibility, "hidden")
  }

  func testServerStatusAndSummaryWinOverStaleCache() {
    let local = makeConversation(
      id: "c1",
      title: "Cache title",
      overview: "old summary",
      status: .processing
    )
    let server = makeConversation(
      id: "c1",
      title: "Server title",
      overview: "fresh summary",
      status: .completed
    )

    let result = ConversationReconciliationPolicy.mergeList(server: [server], current: [local])

    XCTAssertEqual(result.conversations.map(\.id), ["c1"])
    XCTAssertEqual(result.conversations[0].status, .completed)
    XCTAssertEqual(result.conversations[0].structured.overview, "fresh summary")
    XCTAssertEqual(result.conversations[0].structured.title, "Server title")
    XCTAssertTrue(result.pendingMutations.isEmpty)
  }

  func testServerListWithoutTranscriptKeepsLoadedLocalTranscript() {
    let segment = TranscriptSegment(
      id: "s1", text: "the first line of the meeting transcript", speaker: "SPEAKER_00", isUser: false,
      personId: nil, start: 0, end: 1)
    var local = makeConversation(id: "c1", title: "", status: .processing)
    local.transcriptSegments = [segment]
    local.transcriptSegmentsIncluded = true
    var server = makeConversation(id: "c1", title: "", status: .processing)
    server.transcriptSegmentsIncluded = false

    let result = ConversationReconciliationPolicy.mergeList(server: [server], current: [local])

    XCTAssertEqual(result.conversations[0].transcriptSegments.map(\.id), ["s1"])
    XCTAssertTrue(result.conversations[0].transcriptSegmentsIncluded)
    XCTAssertEqual(result.conversations[0].displayTitle, "The first line of the meeting transcript")
  }

  func testServerListWithTranscriptWinsOverLocal() {
    var local = makeConversation(id: "c1", status: .processing)
    local.transcriptSegments = [
      TranscriptSegment(
        id: "old", text: "old words", speaker: nil, isUser: false, personId: nil, start: 0, end: 1)
    ]
    var server = makeConversation(id: "c1", status: .completed)
    server.transcriptSegmentsIncluded = true
    server.transcriptSegments = [
      TranscriptSegment(
        id: "new", text: "new words", speaker: nil, isUser: false, personId: nil, start: 0, end: 1)
    ]

    let result = ConversationReconciliationPolicy.mergeList(server: [server], current: [local])
    XCTAssertEqual(result.conversations[0].transcriptSegments.map(\.id), ["new"])

    // An empty transcript doesn't prove silence.
    server.transcriptSegments = []
    let unread = ConversationReconciliationPolicy.mergeList(server: [server], current: [local])
    XCTAssertEqual(unread.conversations[0].transcriptSegments.map(\.id), ["old"])
  }

  func testDetailWithoutAHomeStepKeepsTheTranscriptionStepUntilATranscriptArrives() {
    var row = makeConversation(id: "remote", title: "", status: .processing)
    row.homeStep = "transcribing"
    var detail = makeConversation(id: "remote", title: "", status: .processing)
    detail.transcriptSegmentsIncluded = true
    let kept = ConversationReconciliationPolicy.retainingHomeFailure(server: detail, current: row)
    XCTAssertEqual(kept.displayState, .awaitingTranscription(.transcribing))

    detail.transcriptSegments = [
      TranscriptSegment(id: "s1", text: "Hello", speaker: nil, isUser: true, personId: nil, start: 0, end: 1)
    ]
    let transcribed = ConversationReconciliationPolicy.retainingHomeFailure(server: detail, current: row)
    XCTAssertEqual(transcribed.displayState, .processing)
  }

  func testPendingEditKeepsTheTranscriptionWait() {
    let late = ServerConversation(
      id: "late", createdAt: Date(timeIntervalSince1970: 1_000), startedAt: nil, finishedAt: nil,
      structured: Structured(title: "", overview: "", emoji: "", category: "", actionItems: [], events: []),
      transcriptSegments: [], transcriptSegmentsIncluded: false, geolocation: nil, photos: [], appsResults: [],
      source: nil, language: nil, status: .completed, homeStep: "failed", tileState: "transcribing",
      transcriptionWaitState: "overdue", transcriptionAdmission: "allowance_held", discarded: false,
      deleted: false, isLocked: false, starred: false, folderId: nil, inputDeviceName: nil)
    var mutation = ConversationPendingMutation()
    mutation.setTitle("Mine")
    let edited = ConversationReconciliationPolicy.apply(mutation: mutation, to: late)
    XCTAssertEqual(edited.transcriptionWait, .held)
    XCTAssertEqual(edited.transcriptionWaitState, "overdue")
    XCTAssertEqual(edited.tileState, "transcribing")
    XCTAssertEqual(edited.displayTitle, "Mine")
  }

  func testStaleLocalTitleDoesNotMaskServerWithoutPendingMutation() {
    let local = makeConversation(id: "c1", title: "Local stale")
    let server = makeConversation(id: "c1", title: "Server fresh")

    let result = ConversationReconciliationPolicy.mergeList(server: [server], current: [local])

    XCTAssertEqual(result.conversations[0].structured.title, "Server fresh")
  }

  func testPendingTitleMutationRemainsOwnedByItsOperationWhenServerMatches() {
    let local = makeConversation(id: "c1", title: "Optimistic local")
    let serverLagging = makeConversation(id: "c1", title: "Server old")
    var mutation = ConversationPendingMutation()
    mutation.setTitle("Optimistic local")

    let lagging = ConversationReconciliationPolicy.mergeList(
      server: [serverLagging],
      current: [local],
      pendingMutations: ["c1": mutation]
    )

    XCTAssertEqual(lagging.conversations[0].structured.title, "Optimistic local")
    XCTAssertEqual(lagging.pendingMutations["c1"]?.title, "Optimistic local")

    let serverCaughtUp = makeConversation(id: "c1", title: "Optimistic local")
    let caughtUp = ConversationReconciliationPolicy.mergeList(
      server: [serverCaughtUp],
      current: lagging.conversations,
      pendingMutations: lagging.pendingMutations
    )

    XCTAssertEqual(caughtUp.conversations[0].structured.title, "Optimistic local")
    XCTAssertEqual(caughtUp.pendingMutations["c1"]?.title, "Optimistic local")
  }

  func testExpiredPendingMutationDoesNotMaskNewerServerValue() {
    let baseTime = Date(timeIntervalSince1970: 10_000)
    let local = makeConversation(id: "c1", title: "Optimistic local")
    let serverSuperseded = makeConversation(id: "c1", title: "Server from another client")
    var mutation = ConversationPendingMutation()
    mutation.setTitle("Optimistic local")
    mutation.titleRecordedAt = baseTime

    let result = ConversationReconciliationPolicy.mergeList(
      server: [serverSuperseded],
      current: [local],
      pendingMutations: ["c1": mutation],
      now: baseTime.addingTimeInterval(121),
      pendingMutationTTL: 120
    )

    XCTAssertEqual(result.conversations[0].structured.title, "Server from another client")
    XCTAssertNil(result.pendingMutations["c1"])
  }

  func testExpiredPendingMutationForMissingServerRowIsDropped() {
    let baseTime = Date(timeIntervalSince1970: 10_000)
    let server = makeConversation(id: "server-row")
    var expired = ConversationPendingMutation()
    expired.setTitle("Never returned again")
    expired.titleRecordedAt = baseTime

    let result = ConversationReconciliationPolicy.mergeList(
      server: [server],
      current: [server],
      pendingMutations: ["missing-row": expired],
      now: baseTime.addingTimeInterval(121),
      pendingMutationTTL: 120
    )

    XCTAssertEqual(result.conversations.map(\.id), ["server-row"])
    XCTAssertTrue(result.pendingMutations.isEmpty)
  }

  func testPendingStarAndFolderMutationsRemainOwnedByTheirOperationsWhenServerMatches() {
    let local = makeConversation(id: "c1", starred: true, folderId: "local-folder")
    let serverLagging = makeConversation(id: "c1", starred: false, folderId: "server-folder")
    var mutation = ConversationPendingMutation()
    mutation.setStarred(true)
    mutation.setFolderId("local-folder")

    let lagging = ConversationReconciliationPolicy.mergeList(
      server: [serverLagging],
      current: [local],
      pendingMutations: ["c1": mutation]
    )

    XCTAssertTrue(lagging.conversations[0].starred)
    XCTAssertEqual(lagging.conversations[0].folderId, "local-folder")
    XCTAssertEqual(lagging.pendingMutations["c1"]?.starred, true)

    let serverCaughtUp = makeConversation(id: "c1", starred: true, folderId: "local-folder")
    let caughtUp = ConversationReconciliationPolicy.mergeList(
      server: [serverCaughtUp],
      current: lagging.conversations,
      pendingMutations: lagging.pendingMutations
    )

    XCTAssertTrue(caughtUp.conversations[0].starred)
    XCTAssertEqual(caughtUp.conversations[0].folderId, "local-folder")
    XCTAssertEqual(caughtUp.pendingMutations["c1"]?.starred, true)
    XCTAssertEqual(caughtUp.pendingMutations["c1"]?.folderId, "local-folder")
  }

  // MARK: - Per-field TTL independence (review feedback)

  /// A later star change must NOT refresh the TTL of an older title overlay.
  func testLaterStarMutationDoesNotRefreshOlderTitleOverlayTTL() {
    let baseTime = Date(timeIntervalSince1970: 10_000)
    let server = makeConversation(id: "c1", title: "Server title", starred: false)

    var mutation = ConversationPendingMutation()
    mutation.setTitle("Optimistic title")
    mutation.titleRecordedAt = baseTime  // title recorded at T+0

    // 60 seconds later, user also stars the conversation — title is 60s old
    mutation.setStarred(true)
    // setStarred stamps starredRecordedAt, but does NOT touch titleRecordedAt

    // At T+121, title is expired (121 > 120) but star is only 61s old (not expired)
    let result = ConversationReconciliationPolicy.mergeList(
      server: [server],
      current: [server],
      pendingMutations: ["c1": mutation],
      now: baseTime.addingTimeInterval(121),
      pendingMutationTTL: 120
    )

    // Title overlay should have expired — server title wins
    XCTAssertEqual(result.conversations[0].structured.title, "Server title")
    // Star overlay is still within TTL — pending star still wins
    XCTAssertTrue(result.conversations[0].starred)
    XCTAssertEqual(result.pendingMutations["c1"]?.starred, true)
    XCTAssertNil(result.pendingMutations["c1"]?.title)
  }

  /// Each field expires independently; when all fields are expired the
  /// whole mutation entry is removed even if the conversation is in the server list.
  func testAllFieldsExpiredRemovesMutationEvenWhenConversationPresent() {
    let baseTime = Date(timeIntervalSince1970: 10_000)
    let server = makeConversation(id: "c1", title: "Server title", starred: false)

    var mutation = ConversationPendingMutation()
    mutation.setTitle("Old title")
    mutation.titleRecordedAt = baseTime
    mutation.setStarred(true)
    mutation.starredRecordedAt = baseTime

    let result = ConversationReconciliationPolicy.mergeList(
      server: [server],
      current: [server],
      pendingMutations: ["c1": mutation],
      now: baseTime.addingTimeInterval(121),
      pendingMutationTTL: 120
    )

    XCTAssertTrue(result.pendingMutations.isEmpty)
    XCTAssertEqual(result.conversations[0].structured.title, "Server title")
    XCTAssertFalse(result.conversations[0].starred)
  }

  func testServerOrderIsPreservedAndSyncedCacheRowsMissingFromServerAreDropped() {
    let localOnlySynced = makeConversation(id: "stale", createdAt: Date(timeIntervalSince1970: 999))
    let serverOlder = makeConversation(id: "older", createdAt: Date(timeIntervalSince1970: 100))
    let serverNewer = makeConversation(id: "newer", createdAt: Date(timeIntervalSince1970: 200))

    let result = ConversationReconciliationPolicy.mergeList(
      server: [serverOlder, serverNewer],
      current: [localOnlySynced, serverNewer, serverOlder]
    )

    XCTAssertEqual(result.conversations.map(\.id), ["older", "newer"])
  }

  func testLocalInProgressRowsSurviveUntilBackendCreatesServerConversation() {
    let localRecording = makeConversation(id: "local-live", status: .inProgress)
    let server = makeConversation(id: "server-conversation")

    let result = ConversationReconciliationPolicy.mergeList(
      server: [server],
      current: [localRecording],
      activeLocalCaptureIds: [localRecording.id]
    )

    XCTAssertEqual(result.conversations.map(\.id), ["server-conversation", "local-live"])
  }

  func testCachedInProgressRowMissingFromServerIsDroppedWithoutActiveCapture() {
    let row = makeConversation(id: "old-capture", status: .inProgress)
    let result = ConversationReconciliationPolicy.mergeList(server: [], current: [row])
    XCTAssertTrue(result.conversations.isEmpty)
  }

  func testUnrelatedActiveCaptureDoesNotPreserveStaleRow() {
    let row = makeConversation(id: "old-capture", status: .inProgress)
    let result = ConversationReconciliationPolicy.mergeList(
      server: [], current: [row], activeLocalCaptureIds: ["new-capture"])
    XCTAssertTrue(result.conversations.isEmpty)
  }

  private func makeConversation(
    id: String,
    title: String = "Title",
    overview: String = "Overview",
    status: ConversationStatus = .completed,
    starred: Bool = false,
    visibility: String = "private",
    folderId: String? = nil,
    createdAt: Date = Date(timeIntervalSince1970: 1_000)
  ) -> ServerConversation {
    ServerConversation(
      id: id,
      createdAt: createdAt,
      startedAt: createdAt,
      finishedAt: createdAt.addingTimeInterval(60),
      structured: Structured(
        title: title,
        overview: overview,
        emoji: "💬",
        category: "other",
        actionItems: [],
        events: []
      ),
      transcriptSegments: [],
      transcriptSegmentsIncluded: true,
      geolocation: nil,
      photos: [],
      appsResults: [],
      source: .desktop,
      language: "en",
      status: status,
      discarded: false,
      deleted: false,
      isLocked: false,
      visibility: visibility,
      starred: starred,
      folderId: folderId,
      inputDeviceName: nil,
      deferred: false
    )
  }
}
