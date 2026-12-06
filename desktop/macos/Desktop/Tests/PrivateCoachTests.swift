import XCTest

@testable import Omi_Computer

/// Replays canned JSON answers in order and records each prompt it was given.
private final class ScriptedCoachModel: CoachModel, @unchecked Sendable {
  struct Exhausted: Error {}
  struct Scripted: Error {}

  private let lock = NSLock()
  private var answers: [String?]
  private(set) var prompts: [String] = []
  let contextWindowTokens = 1_000

  /// A `nil` answer throws, standing in for an unavailable or failed model call.
  init(_ answers: [String?]) { self.answers = answers }

  var callCount: Int { lock.withLock { prompts.count } }

  func generate<T: Decodable & Sendable>(_ type: T.Type, prompt: String, schema: LocalInferenceJSONSchema)
    async throws -> T
  {
    let next: String? = try lock.withLock {
      prompts.append(prompt)
      guard !answers.isEmpty else { throw Exhausted() }
      return answers.removeFirst()
    }
    guard let next else { throw Scripted() }
    return try JSONDecoder().decode(T.self, from: Data(next.utf8))
  }
}

private func json(_ object: Any) -> String {
  String(decoding: (try? JSONSerialization.data(withJSONObject: object)) ?? Data(), as: UTF8.self)
}

final class PrivateCoachStoreTests: XCTestCase {
  private let root = FileManager.default.temporaryDirectory.appendingPathComponent("PrivateCoach-\(UUID().uuidString)")
  private var opened: CoachStore?
  private var store: CoachStore { get throws { try XCTUnwrap(opened) } }

  override func setUpWithError() throws {
    opened = try CoachStore(directory: root.appendingPathComponent("Private"))
  }

  override func tearDownWithError() throws {
    try opened?.close()
    try? FileManager.default.removeItem(at: root)
  }

  private func meetingWithTurn(_ text: String) throws -> (CoachMeeting, CoachSegment) {
    let meeting = try store.createMeeting(
      style: .meeting, goal: "", examples: "", microphone: true, systemAudio: false)
    let segment = try store.insertSegment(
      meetingId: meeting.id, id: UUID().uuidString, channel: .microphone, start: 0, end: 4, text: text, kind: .speech)
    return (meeting, segment)
  }

  private func proposal(_ segment: CoachSegment, quote: String, title: String) -> CoachProposal {
    CoachProposal(evidenceId: segment.id, quote: quote, title: title, owner: "me", dueDate: nil)
  }

  func testStorageIsOwnerOnlyAndHiddenFromSpotlight() throws {
    let directory = root.appendingPathComponent("Private")
    let mode = try FileManager.default.attributesOfItem(atPath: directory.path)[.posixPermissions] as? Int
    XCTAssertEqual(mode, 0o700)
    let database = directory.appendingPathComponent(CoachStore.databaseFileName).path
    XCTAssertEqual(try FileManager.default.attributesOfItem(atPath: database)[.posixPermissions] as? Int, 0o600)
    XCTAssertTrue(
      FileManager.default.fileExists(atPath: directory.appendingPathComponent(".metadata_never_index").path))
    XCTAssertEqual(try directory.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup, true)
  }

  func testAcceptingTwiceCreatesExactlyOneTask() throws {
    let (meeting, segment) = try meetingWithTurn("I will send the deck on Friday")
    _ = try store.commitMeetingBatch(
      meetingId: meeting.id, cursor: 1, proposals: [proposal(segment, quote: "send the deck", title: "Send deck")])
    let candidate = try XCTUnwrap(store.candidates(state: .pending).first)

    let first = try store.accept(candidateId: candidate.id, title: "Send the deck", owner: "me", dueDate: "2027-01-08")
    let second = try store.accept(candidateId: candidate.id, title: "Send the deck", owner: "me", dueDate: "2027-01-08")

    XCTAssertEqual(first, second)
    let tasks = try store.tasks()
    XCTAssertEqual(tasks.map(\.title), ["Send the deck"])
    XCTAssertEqual(tasks.first?.sourceQuote, "send the deck")
    XCTAssertEqual(try store.candidates(state: .pending), [])
  }

  func testBatchAdvancesCursorAndSkipsRepeatedQuote() throws {
    let (meeting, segment) = try meetingWithTurn("Let's book the venue")
    let book = proposal(segment, quote: "book the venue", title: "Book venue")

    XCTAssertEqual(try store.commitMeetingBatch(meetingId: meeting.id, cursor: 1, proposals: [book]), 1)
    XCTAssertEqual(try store.commitMeetingBatch(meetingId: meeting.id, cursor: 1, proposals: [book]), 0)
    XCTAssertEqual(try store.meeting(id: meeting.id)?.extractionCursor, 1)
  }

  func testDismissedChatProposalNeverReturnsAndRetainsContextForSemanticDedup() throws {
    let chat = CoachProposal(
      evidenceId: "capture-1", quote: "Can you review the PR?", title: "Review PR", owner: "me", dueDate: nil)
    _ = try store.insertChatProposals(
      appKey: "com.tinyspeck.slackmacgap", sourceLabel: "Slack", captureId: "capture-1", capturedAt: Date(),
      proposals: [chat])
    let candidate = try XCTUnwrap(store.candidates(state: .pending).first)
    try store.dismiss(candidateId: candidate.id)

    let reinserted = try store.insertChatProposals(
      appKey: "com.tinyspeck.slackmacgap", sourceLabel: "Slack", captureId: "capture-2", capturedAt: Date(),
      proposals: [chat])

    XCTAssertEqual(reinserted, 0)
    let dismissed = try store.candidates(state: .dismissed)
    XCTAssertEqual(dismissed.map(\.quote), ["Can you review the PR?"])
    XCTAssertEqual(dismissed.map(\.title), ["Review PR"])
    XCTAssertEqual(
      try store.searchEvidence(terms: ["review"], meetingId: nil), [],
      "dismissed chat proposals remain excluded from evidence search")
  }

  func testRevokedSourceInsertsNothing() throws {
    let chat = CoachProposal(evidenceId: "c", quote: "ship it tomorrow", title: "Ship", owner: "me", dueDate: nil)
    let inserted = try store.insertChatProposals(
      appKey: "app", sourceLabel: "App", captureId: "c", capturedAt: Date(), proposals: [chat], isCurrent: { false })
    XCTAssertEqual(inserted, 0)
    XCTAssertEqual(try store.candidates(state: .pending), [])
  }

  func testStaleRevisionLeavesTaskUnchanged() throws {
    let task = try store.createTask(title: "Draft agenda", owner: "me", dueDate: nil)
    _ = try store.updateTask(id: task.id, expectedRevision: 1) { $0.title = "Draft the agenda" }

    let result = try store.updateTask(id: task.id, expectedRevision: 1) { $0.title = "Overwritten" }

    guard case .stale(let current) = result else { return XCTFail("expected stale, got \(result)") }
    XCTAssertEqual(current.title, "Draft the agenda")
    XCTAssertEqual(try store.task(id: task.id)?.revision, 2)
  }

  func testDeletedTaskRestoresWithUndo() throws {
    let task = try store.createTask(title: "Call Sam", owner: "me", dueDate: "2027-02-01")
    let removed = try XCTUnwrap(store.deleteTask(id: task.id))
    XCTAssertEqual(try store.tasks(), [])
    try store.restoreTask(removed)
    XCTAssertEqual(try store.tasks(), [removed])
    XCTAssertEqual(removed.title, task.title)
  }

  func testSearchTreatsWildcardsLiterally() throws {
    let (meeting, literal) = try meetingWithTurn("We hit 50% of the target")
    _ = try store.insertSegment(
      meetingId: meeting.id, id: "other", channel: .system, start: 5, end: 8, text: "Revenue was 5000", kind: .speech)

    let hits = try store.searchEvidence(terms: ["50%"], meetingId: nil)

    XCTAssertEqual(hits.map(\.id), [literal.id])
  }

  func testDeletingMeetingKeepsTasksButRemovesTheirSource() throws {
    let (meeting, segment) = try meetingWithTurn("I'll file the expense report")
    _ = try store.commitMeetingBatch(
      meetingId: meeting.id, cursor: 1,
      proposals: [proposal(segment, quote: "file the expense report", title: "File expenses")])
    let candidate = try XCTUnwrap(store.candidates(state: .pending).first)
    let taskId = try store.accept(candidateId: candidate.id, title: "File expenses", owner: "me", dueDate: nil)

    try store.deleteMeeting(id: meeting.id)

    XCTAssertNil(try store.meeting(id: meeting.id))
    XCTAssertEqual(try store.segments(meetingId: meeting.id), [])
    XCTAssertEqual(try store.searchEvidence(terms: ["expense"], meetingId: nil), [])
    let task = try XCTUnwrap(store.task(id: taskId))
    XCTAssertTrue(task.sourceRemoved)
    XCTAssertNil(task.sourceQuote)
  }

  func testInterruptedSessionIsMarkedOnRelaunch() throws {
    let (meeting, _) = try meetingWithTurn("hello")
    XCTAssertEqual(try store.markActiveMeetingsInterrupted(), 1)
    XCTAssertEqual(try store.meeting(id: meeting.id)?.state, .interrupted)
    XCTAssertEqual(try store.markActiveMeetingsInterrupted(), 0)
  }

  func testMeetingExtractionResumesFromLastCommittedBatch() async throws {
    let meeting = try store.createMeeting(style: .meeting, goal: "", examples: "", microphone: true, systemAudio: false)
    let filler = String(repeating: "status update ", count: 60)
    let first = try store.insertSegment(
      meetingId: meeting.id, id: "s1", channel: .microphone, start: 0, end: 5, text: "I will email Dana. " + filler,
      kind: .speech)
    _ = try store.insertSegment(
      meetingId: meeting.id, id: "s2", channel: .system, start: 5, end: 9, text: "Please send the budget. " + filler,
      kind: .speech)
    let firstAnswer = json([
      "items": [
        ["evidenceId": first.id, "quote": "I will email Dana", "title": "Email Dana", "owner": "me", "dueDate": ""]
      ]
    ])
    let secondAnswer = json([
      "items": [
        ["evidenceId": "s2", "quote": "send the budget", "title": "Send budget", "owner": "me", "dueDate": "nope"]
      ]
    ])

    let failing = ScriptedCoachModel([firstAnswer, nil])
    let state = try await CoachMeetingExtraction(store: store, extractor: CoachCommitmentExtractor(model: failing))
      .run(meetingId: meeting.id)
    XCTAssertEqual(state, .failed)
    XCTAssertEqual(try store.meeting(id: meeting.id)?.extractionCursor, 1)

    let retry = ScriptedCoachModel([secondAnswer])
    let retried = try await CoachMeetingExtraction(store: store, extractor: CoachCommitmentExtractor(model: retry))
      .run(meetingId: meeting.id)

    XCTAssertEqual(retried, .processed)
    XCTAssertEqual(retry.callCount, 1)
    let pending = try store.candidates(state: .pending)
    XCTAssertEqual(Set(pending.map(\.title)), ["Email Dana", "Send budget"])
    XCTAssertNil(pending.first { $0.title == "Send budget" }?.dueDate)
  }

  func testSameQuoteInDifferentRoomsInsertsBothAndLegacyAppScopeStillDedups() throws {
    let chat = CoachProposal(
      evidenceId: "c1", quote: "Please review the design doc", title: "Review design doc", owner: "me", dueDate: nil)
    let firstRoom = try store.insertChatProposals(
      appKey: "com.tinyspeck.slackmacgap", roomTitle: "#design", sourceLabel: "Slack: #design",
      captureId: "c1", capturedAt: Date(), proposals: [chat])
    let sameRoomAgain = try store.insertChatProposals(
      appKey: "com.tinyspeck.slackmacgap", roomTitle: "#design", sourceLabel: "Slack: #design",
      captureId: "c2", capturedAt: Date(), proposals: [chat])
    let secondRoom = try store.insertChatProposals(
      appKey: "com.tinyspeck.slackmacgap", roomTitle: "#launch", sourceLabel: "Slack: #launch",
      captureId: "c3", capturedAt: Date(), proposals: [chat])

    XCTAssertEqual([firstRoom, sameRoomAgain, secondRoom], [1, 0, 1])
    let pending = try store.candidates(state: .pending)
    XCTAssertEqual(pending.map(\.sourceLabel), ["Slack: #design", "Slack: #launch"])
    XCTAssertEqual(
      pending.map(\.sourceKey),
      ["chat:com.tinyspeck.slackmacgap:design", "chat:com.tinyspeck.slackmacgap:launch"])

    // Legacy v1 candidate in Room A (sourceKey 'chat:<app>', sourceLabel 'Slack: #design') must dedup/match Room A
    // but must NOT suppress, appear in priors for, or link in Room B ('Slack: #launch').
    let legacyRoomA = CoachProposal(
      evidenceId: "c4", quote: "Update the roadmap", title: "Update roadmap", owner: "me", dueDate: nil)
    XCTAssertEqual(
      try store.insertChatProposals(
        appKey: "com.tinyspeck.slackmacgap", roomTitle: "", sourceLabel: "Slack: #design",
        captureId: "c4", capturedAt: Date(), proposals: [legacyRoomA]), 1)
    let legacyRow = try XCTUnwrap(store.candidates(state: .pending).first { $0.title == "Update roadmap" })
    XCTAssertEqual(legacyRow.sourceKey, "chat:com.tinyspeck.slackmacgap")

    // Same room A (#design) is deduplicated by the legacy row:
    XCTAssertEqual(
      try store.insertChatProposals(
        appKey: "com.tinyspeck.slackmacgap", roomTitle: "#design", sourceLabel: "Slack: #design",
        captureId: "c5", capturedAt: Date(), proposals: [legacyRoomA]), 0)
    XCTAssertTrue(
      try store.knownChatFingerprints(
        appKey: "com.tinyspeck.slackmacgap", roomTitle: "#design", sourceLabel: "Slack: #design"
      ).contains(legacyRow.fingerprint))
    XCTAssertTrue(
      try store.priorCandidates(
        sourceKey: CoachCandidate.chatSourceKey(appBundleID: "com.tinyspeck.slackmacgap", roomTitle: "#design"),
        legacyAppKey: "chat:com.tinyspeck.slackmacgap",
        sourceLabel: "Slack: #design"
      ).contains { $0.id == legacyRow.id })

    // Different room B (#launch) is NOT suppressed, does NOT include legacy Room A in priors/fingerprints, and rejects canonical link:
    XCTAssertFalse(
      try store.knownChatFingerprints(
        appKey: "com.tinyspeck.slackmacgap", roomTitle: "#launch", sourceLabel: "Slack: #launch"
      ).contains(legacyRow.fingerprint))
    XCTAssertFalse(
      try store.priorCandidates(
        sourceKey: CoachCandidate.chatSourceKey(appBundleID: "com.tinyspeck.slackmacgap", roomTitle: "#launch"),
        legacyAppKey: "chat:com.tinyspeck.slackmacgap",
        sourceLabel: "Slack: #launch"
      ).contains { $0.id == legacyRow.id })
    let roomBWithBogusLegacyLink = CoachProposal(
      evidenceId: "c6", quote: "Update the roadmap", title: "Update roadmap B", owner: "me", dueDate: nil,
      canonicalCandidateId: legacyRow.id)
    XCTAssertEqual(
      try store.insertChatProposals(
        appKey: "com.tinyspeck.slackmacgap", roomTitle: "#launch", sourceLabel: "Slack: #launch",
        captureId: "c6", capturedAt: Date(), proposals: [roomBWithBogusLegacyLink]), 1)
    let insertedRoomB = try XCTUnwrap(store.candidates(state: .pending).first { $0.title == "Update roadmap B" })
    XCTAssertNil(insertedRoomB.canonicalCandidateId, "legacy row from Room A must not link in Room B")
  }

  func testRecapPersistsReplacesInPlaceCascadesOnMeetingDeleteAndRejectsUnattributedSaves() throws {
    let meeting = try store.createMeeting(
      style: .meeting, goal: "Launch plan", examples: "", microphone: true, systemAudio: true)
    let s1 = try store.insertSegment(
      meetingId: meeting.id, id: "s1", channel: .microphone, start: 0, end: 4,
      text: "We decided to launch on Friday.", kind: .speech)
    let s2 = try store.insertSegment(
      meetingId: meeting.id, id: "s2", channel: .system, start: 5, end: 9,
      text: "Who owns the status page update?", kind: .speech)
    let gap = try store.insertSegment(
      meetingId: meeting.id, id: "gap-1", channel: .microphone, start: 10, end: 12,
      text: "Audio paused", kind: .gap)
    let otherMeeting = try store.createMeeting(
      style: .meeting, goal: "Other", examples: "", microphone: true, systemAudio: false)
    let otherSeg = try store.insertSegment(
      meetingId: otherMeeting.id, id: "other-s1", channel: .microphone, start: 0, end: 3,
      text: "Separate meeting turn.", kind: .speech)

    let first = try XCTUnwrap(
      store.saveRecap(
        id: "recap-1",
        meetingId: meeting.id,
        summary: "Agreed on Friday launch and raised a status page question.",
        citations: [s1.id, s2.id],
        decisions: [CoachRecapItem(text: "Launch on Friday.", citations: [s1.id])],
        openQuestions: [CoachRecapItem(text: "Who owns the status page update?", citations: [s2.id])],
        now: Date(timeIntervalSince1970: 1_800_000_000)
      ))
    XCTAssertEqual(try store.recap(meetingId: meeting.id), first)
    XCTAssertEqual(try store.recaps().count, 1)

    // Regenerating overwrites the single recap record for that meeting rather than accumulating.
    let second = try XCTUnwrap(
      store.saveRecap(
        id: "recap-2",
        meetingId: meeting.id,
        summary: "Refined summary: Friday launch confirmed.",
        citations: [s1.id],
        decisions: [CoachRecapItem(text: "Ship Friday morning.", citations: [s1.id])],
        openQuestions: [],
        now: Date(timeIntervalSince1970: 1_800_000_060)
      ))
    XCTAssertEqual(try store.recaps().map(\.id), ["recap-2"])
    XCTAssertEqual(try store.recap(meetingId: meeting.id)?.summary, second.summary)
    XCTAssertEqual(
      try store.recap(meetingId: meeting.id)?.decisionItems,
      [CoachRecapItem(text: "Ship Friday morning.", citations: [s1.id])])
    XCTAssertEqual(try store.recap(meetingId: meeting.id)?.openQuestionItems, [])

    // Saving with non-speech (.gap), foreign-meeting, unknown, or empty citations fails closed and keeps `second`.
    XCTAssertThrowsError(
      try store.saveRecap(
        meetingId: meeting.id, summary: "Bad gap cite", citations: [gap.id], decisions: [], openQuestions: [])
    )
    XCTAssertThrowsError(
      try store.saveRecap(
        meetingId: meeting.id, summary: "Foreign cite", citations: [otherSeg.id], decisions: [], openQuestions: [])
    )
    XCTAssertThrowsError(
      try store.saveRecap(
        meetingId: meeting.id, summary: "Empty cite", citations: [], decisions: [], openQuestions: [])
    )
    XCTAssertNil(
      try store.saveRecap(
        meetingId: meeting.id, summary: "Stale generation", citations: [s1.id], decisions: [],
        openQuestions: [], isCurrent: { false })
    )
    XCTAssertEqual(try store.recap(meetingId: meeting.id), second)

    // Deleting the meeting removes its recap and blocks late saves.
    try store.deleteMeeting(id: meeting.id)
    XCTAssertNil(try store.recap(meetingId: meeting.id))
    XCTAssertEqual(try store.recaps(), [])
    XCTAssertThrowsError(
      try store.saveRecap(
        meetingId: meeting.id, summary: "Late write after delete", citations: [s1.id],
        decisions: [], openQuestions: [])
    )
  }

  func testSemanticDuplicatePersistsValidatedCanonicalLinkAndRejectsCrossRoomLink() throws {
    let first = CoachProposal(
      evidenceId: "c1", quote: "I will send the slides today", title: "Send slides", owner: "me", dueDate: nil)
    _ = try store.insertChatProposals(
      appKey: "com.tinyspeck.slackmacgap", roomTitle: "#launch", sourceLabel: "Slack: #launch",
      captureId: "c1", capturedAt: Date(), proposals: [first])
    let canonical = try XCTUnwrap(store.candidates(state: .pending).first)

    let sameRoomDup = CoachProposal(
      evidenceId: "c2", quote: "Sending over the presentation deck shortly", title: "Send presentation deck",
      owner: "me", dueDate: nil, canonicalCandidateId: canonical.id)
    _ = try store.insertChatProposals(
      appKey: "com.tinyspeck.slackmacgap", roomTitle: "#launch", sourceLabel: "Slack: #launch",
      captureId: "c2", capturedAt: Date(), proposals: [sameRoomDup])

    let otherRoomAttempt = CoachProposal(
      evidenceId: "c3", quote: "I can share the slides in this channel", title: "Share slides",
      owner: "me", dueDate: nil, canonicalCandidateId: canonical.id)
    _ = try store.insertChatProposals(
      appKey: "com.tinyspeck.slackmacgap", roomTitle: "#random", sourceLabel: "Slack: #random",
      captureId: "c3", capturedAt: Date(), proposals: [otherRoomAttempt])

    let pending = try store.candidates(state: .pending)
    XCTAssertEqual(pending.count, 3)
    let dupRow = try XCTUnwrap(pending.first { $0.title == "Send presentation deck" })
    XCTAssertEqual(dupRow.canonicalCandidateId, canonical.id)
    let crossRoomRow = try XCTUnwrap(pending.first { $0.title == "Share slides" })
    XCTAssertNil(crossRoomRow.canonicalCandidateId, "cross-room candidate ID must not link across rooms")

    try store.detachDuplicate(candidateId: dupRow.id)
    let detached = try XCTUnwrap(store.candidates(state: .pending).first { $0.id == dupRow.id })
    XCTAssertNil(detached.canonicalCandidateId)
  }

  func testPriorCandidatesIncludePendingAcceptedAndDismissedWithinRoomOnly() throws {
    let p1 = CoachProposal(evidenceId: "c1", quote: "draft the memo", title: "Draft memo", owner: "me", dueDate: nil)
    let p2 = CoachProposal(evidenceId: "c2", quote: "book the room", title: "Book room", owner: "me", dueDate: nil)
    let p3 = CoachProposal(evidenceId: "c3", quote: "order lunch", title: "Order lunch", owner: "me", dueDate: nil)
    _ = try store.insertChatProposals(
      appKey: "slack", roomTitle: "#ops", sourceLabel: "Slack: #ops", captureId: "c1", capturedAt: Date(),
      proposals: [p1, p2, p3])
    _ = try store.insertChatProposals(
      appKey: "slack", roomTitle: "#other", sourceLabel: "Slack: #other", captureId: "c4", capturedAt: Date(),
      proposals: [
        CoachProposal(evidenceId: "c4", quote: "unrelated room task", title: "Other", owner: "me", dueDate: nil)
      ])

    let opsPending = try store.candidates(state: .pending).filter { $0.sourceLabel == "Slack: #ops" }
    _ = try store.accept(candidateId: opsPending[0].id, title: "Draft memo", owner: "me", dueDate: nil)
    try store.dismiss(candidateId: opsPending[1].id)

    let priors = try store.priorCandidates(
      sourceKey: CoachCandidate.chatSourceKey(appBundleID: "slack", roomTitle: "#ops"),
      legacyAppKey: "chat:slack",
      sourceLabel: "Slack: #ops")
    XCTAssertEqual(Set(priors.map(\.state)), [.pending, .accepted, .dismissed])
    XCTAssertEqual(priors.count, 3)
    XCTAssertTrue(priors.contains { $0.state == .dismissed && $0.quote == "book the room" })
  }

  func testBulkAcceptAndDismissHonorEditedDraftsCollapseDuplicatesAndRollBackOnFailure() throws {
    let p1 = CoachProposal(evidenceId: "c1", quote: "send report", title: "Send report", owner: "me", dueDate: nil)
    let p2 = CoachProposal(evidenceId: "c2", quote: "review budget", title: "Review budget", owner: "me", dueDate: nil)
    let p3 = CoachProposal(evidenceId: "c3", quote: "clean desk", title: "Clean desk", owner: "me", dueDate: nil)
    _ = try store.insertChatProposals(
      appKey: "slack", roomTitle: "#team", sourceLabel: "Slack: #team", captureId: "c1", capturedAt: Date(),
      proposals: [p1, p2, p3])
    let initialPending = try store.candidates(state: .pending)
    XCTAssertEqual(initialPending.count, 3)

    // Insert a semantic duplicate of p1 in the same room.
    let dupOfP1 = CoachProposal(
      evidenceId: "c4", quote: "share the report today", title: "Share report", owner: "me", dueDate: nil,
      canonicalCandidateId: initialPending[0].id)
    _ = try store.insertChatProposals(
      appKey: "slack", roomTitle: "#team", sourceLabel: "Slack: #team", captureId: "c4", capturedAt: Date(),
      proposals: [dupOfP1])
    let pending = try store.candidates(state: .pending)
    XCTAssertEqual(pending.count, 4)
    let duplicateCandidate = try XCTUnwrap(pending.first { $0.canonicalCandidateId == initialPending[0].id })

    // 1. Atomic rollback when one draft has an invalid date.
    XCTAssertThrowsError(
      try store.acceptCandidates([
        CoachCandidateDraft(candidateId: pending[0].id, title: "Edited report", owner: "alex", dueDate: "2027-05-01"),
        CoachCandidateDraft(candidateId: pending[1].id, title: "Edited budget", owner: "me", dueDate: "bad-date"),
      ]))
    XCTAssertEqual(try store.tasks(), [])
    XCTAssertEqual(try store.candidates(state: .pending).count, 4)

    // 2. Atomic rollback when one candidate in the batch is not pending (dismissed) or missing.
    try store.dismissCandidates(ids: [pending[2].id])
    XCTAssertThrowsError(
      try store.acceptCandidates([
        CoachCandidateDraft(candidateId: pending[0].id, title: "Edited report", owner: "alex", dueDate: "2027-05-01"),
        CoachCandidateDraft(candidateId: pending[2].id, title: "Dismissed item", owner: "me", dueDate: nil),
      ]))
    XCTAssertEqual(
      try store.tasks(), [], "partial failure on non-pending candidate must roll back earlier accepts in batch")
    XCTAssertEqual(try store.candidates(state: .pending).count, 3)

    // 3. Bulk accepting both a canonical candidate and its duplicate (even with duplicate listed first)
    // creates 1 task for the group with 2 provenance sources, plus 1 task for the independent candidate.
    let acceptedIds = try store.acceptCandidates([
      CoachCandidateDraft(candidateId: duplicateCandidate.id, title: "Duplicate title", owner: "me", dueDate: nil),
      CoachCandidateDraft(candidateId: pending[0].id, title: "Edited report", owner: "alex", dueDate: "2027-05-01"),
      CoachCandidateDraft(candidateId: pending[1].id, title: "Edited budget", owner: "sam", dueDate: nil),
    ])
    XCTAssertEqual(acceptedIds.count, 3)
    XCTAssertEqual(acceptedIds[0], acceptedIds[1], "duplicate and canonical must resolve to the same task ID")
    let idempotentIds = try store.acceptCandidates([
      CoachCandidateDraft(candidateId: pending[0].id, title: "Edited report", owner: "alex", dueDate: "2027-05-01")
    ])
    XCTAssertEqual(acceptedIds[0], idempotentIds.first)

    let tasks = try store.tasks()
    XCTAssertEqual(Set(tasks.map(\.title)), ["Edited report", "Edited budget"])
    let reportTask = try XCTUnwrap(tasks.first { $0.title == "Edited report" })
    XCTAssertEqual(reportTask.owner, "alex")
    XCTAssertEqual(reportTask.dueDate, "2027-05-01")
    let reportSources = try store.taskSources(taskId: reportTask.id)
    XCTAssertEqual(reportSources.count, 2)
    XCTAssertEqual(Set(reportSources.compactMap(\.sourceQuote)), ["send report", "share the report today"])
    XCTAssertEqual(try store.candidates(state: .pending), [])
  }

  func testLinkedTaskPreservesMultipleSourcesAcrossStoreReopenWithoutDuplicates() throws {
    let t1 = Date(timeIntervalSince1970: 1_700_000_000)
    let t2 = Date(timeIntervalSince1970: 1_700_000_600)
    _ = try store.insertChatProposals(
      appKey: "slack", roomTitle: "#eng", sourceLabel: "Slack: #eng", captureId: "c1", capturedAt: t1,
      proposals: [
        CoachProposal(
          evidenceId: "c1", quote: "I will fix the login bug", title: "Fix login bug", owner: "me", dueDate: nil)
      ])
    _ = try store.insertChatProposals(
      appKey: "slack", roomTitle: "#support", sourceLabel: "Slack: #support", captureId: "c2", capturedAt: t2,
      proposals: [
        CoachProposal(
          evidenceId: "c2", quote: "Can you patch the sign-in issue?", title: "Patch sign-in issue", owner: "me",
          dueDate: nil)
      ])
    let candidates = try store.candidates(state: .pending)
    let taskId = try store.accept(
      candidateId: candidates[0].id, title: "Fix login bug", owner: "me", dueDate: "2027-06-01", now: t1)
    try store.link(candidateId: candidates[1].id, toTask: taskId)
    // Repeated link and restoreTask must remain idempotent and never create duplicate task_source rows.
    try store.link(candidateId: candidates[1].id, toTask: taskId)
    let currentTask = try XCTUnwrap(store.task(id: taskId))
    try store.restoreTask(currentTask)

    try opened?.close()
    opened = try CoachStore(directory: root.appendingPathComponent("Private"))

    let reopenedTask = try XCTUnwrap(store.task(id: taskId))
    XCTAssertEqual(reopenedTask.sourceLabel, "Slack: #eng")
    XCTAssertEqual(reopenedTask.sourceQuote, "I will fix the login bug")
    XCTAssertEqual(reopenedTask.sourceCapturedAt, t1)

    try store.link(candidateId: candidates[1].id, toTask: taskId)
    try store.restoreTask(reopenedTask)

    let sources = try store.taskSources(taskId: taskId)
    XCTAssertEqual(sources.count, 2)
    XCTAssertEqual(sources.map(\.sourceLabel), ["Slack: #eng", "Slack: #support"])
    XCTAssertEqual(
      sources.map(\.sourceQuote),
      ["I will fix the login bug", "Can you patch the sign-in issue?"])
    XCTAssertEqual(sources.map(\.sourceCapturedAt), [t1, t2])
  }
}

final class PrivateCoachValidationTests: XCTestCase {
  func testExtractorDropsInventedQuotesAndUnknownSources() throws {
    let evidence = [CoachEvidence(id: "e1", label: "Microphone", text: "I'll send the contract by Monday.")]
    let draft = CoachCommitmentDraft(items: [
      .init(evidenceId: "e1", quote: "send the contract", title: "Send contract", owner: "me", dueDate: "2027-03-01"),
      .init(evidenceId: "e1", quote: "sign the lease", title: "Sign lease", owner: "me", dueDate: ""),
      .init(evidenceId: "e9", quote: "send the contract", title: "Ghost", owner: "me", dueDate: ""),
      .init(evidenceId: "e1", quote: "Send the contract", title: "Duplicate", owner: "me", dueDate: "2027-02-30"),
    ])

    let proposals = CoachCommitmentExtractor.validate(
      draft, evidence: evidence, calendar: Calendar(identifier: .gregorian),
      now: try XCTUnwrap(CoachDay.date(from: "2027-02-28")))

    let priors = [
      CoachPriorCandidate(id: "prior-1", state: .pending, title: "Send contract", quote: "send the contract")
    ]
    let withPriors = CoachCommitmentExtractor.validate(
      CoachCommitmentDraft(items: [
        .init(
          evidenceId: "e1", quote: "send the contract", title: "Send contract", owner: "me",
          dueDate: "2027-03-01", duplicateOfId: "prior-1"),
        .init(
          evidenceId: "e1", quote: "Monday", title: "Bogus link", owner: "me",
          dueDate: "", duplicateOfId: "unknown-id"),
      ]),
      evidence: evidence, priorCandidates: priors, calendar: Calendar(identifier: .gregorian),
      now: try XCTUnwrap(CoachDay.date(from: "2027-02-28")))
    XCTAssertEqual(withPriors.map(\.canonicalCandidateId), ["prior-1", nil])

    XCTAssertEqual(
      proposals,
      [
        CoachProposal(
          evidenceId: "e1", quote: "send the contract", title: "Send contract", owner: "me", dueDate: "2027-03-01")
      ])
    XCTAssertNoThrow(try AFMJSONSchemaBridge.parse(CoachCommitmentExtractor.schema))
  }

  func testDeadlinesAreGroundedInTheCommitmentSentence() throws {
    var calendar = Calendar(identifier: .gregorian)
    calendar.timeZone = try XCTUnwrap(TimeZone(secondsFromGMT: 0))
    func deadline(_ text: String, quote: String, proposed: String, today: String) throws -> String? {
      let now = try XCTUnwrap(CoachDay.date(from: today, calendar: calendar))
      let result = CoachCommitmentExtractor.validate(
        CoachCommitmentDraft(items: [
          .init(evidenceId: "e", quote: quote, title: "Task", owner: "Sam", dueDate: proposed)
        ]), evidence: [CoachEvidence(id: "e", label: "System audio", text: text)],
        calendar: calendar, now: now)
      return try XCTUnwrap(result.first).dueDate
    }
    XCTAssertNil(
      try deadline(
        "We decided to ship Friday. Sam will send the invoice. The weather is nice.",
        quote: "Sam will send the invoice.", proposed: "2026-12-07", today: "2026-12-01"))
    XCTAssertEqual(
      try deadline(
        "Priya will draft the partnership memo by Wednesday.",
        quote: "Priya will draft the partnership memo by Wednesday.", proposed: "2026-12-06",
        today: "2026-12-01"), "2026-12-02")
    XCTAssertEqual(
      try deadline(
        "Send it by Friday.", quote: "Send it", proposed: "", today: "2026-12-31"), "2027-01-01")
    XCTAssertEqual(
      try deadline(
        "Send it by 2027-01-15.", quote: "Send it", proposed: "2027-01-15", today: "2026-12-01"),
      "2027-01-15")
  }

  func testRecapMustCiteOnlySpeechTurnsFromThatMeeting() throws {
    let segments = [
      CoachSegment(
        id: "s1", meetingId: "m1", seq: 1, channel: .microphone, startOffset: 0, endOffset: 1,
        text: "We decided to freeze scope today.", kind: .speech, committedAt: Date()),
      CoachSegment(
        id: "s2", meetingId: "m1", seq: 2, channel: .system, startOffset: 1, endOffset: 2,
        text: "Do we need legal sign-off before Tuesday?", kind: .speech, committedAt: Date()),
      CoachSegment(
        id: "gap-1", meetingId: "m1", seq: 3, channel: .microphone, startOffset: 2, endOffset: 3,
        text: "Reconnect gap", kind: .gap, committedAt: Date()),
      CoachSegment(
        id: "other-m2", meetingId: "m2", seq: 1, channel: .system, startOffset: 0, endOffset: 1,
        text: "Different meeting turn", kind: .speech, committedAt: Date()),
    ]

    let valid = CoachRecapGenerator.validate(
      CoachRecapDraft(
        summary: "  Scope is frozen while legal sign-off remains open. ",
        citations: ["s1", "s2", "s1"],
        decisions: [.init(text: " Freeze scope today. ", citations: ["s1", "s1"])],
        openQuestions: [.init(text: " Do we need legal sign-off before Tuesday? ", citations: ["s2"])]
      ),
      segments: segments,
      meetingId: "m1"
    )
    let recap = try XCTUnwrap(valid)
    XCTAssertEqual(recap.summary, "Scope is frozen while legal sign-off remains open.")
    XCTAssertEqual(recap.citationIDs, ["s1", "s2"])
    XCTAssertEqual(recap.decisionItems, [CoachRecapItem(text: "Freeze scope today.", citations: ["s1"])])
    XCTAssertEqual(
      recap.openQuestionItems,
      [CoachRecapItem(text: "Do we need legal sign-off before Tuesday?", citations: ["s2"])])

    // Empty summary or missing citations on summary/decision/openQuestion must be rejected, never invented.
    XCTAssertNil(
      CoachRecapGenerator.validate(
        CoachRecapDraft(summary: "   ", citations: ["s1"], decisions: [], openQuestions: []),
        segments: segments, meetingId: "m1"))
    XCTAssertNil(
      CoachRecapGenerator.validate(
        CoachRecapDraft(summary: "Valid summary", citations: [], decisions: [], openQuestions: []),
        segments: segments, meetingId: "m1"))
    XCTAssertNil(
      CoachRecapGenerator.validate(
        CoachRecapDraft(
          summary: "Valid summary", citations: ["s1"],
          decisions: [.init(text: "Uncited decision", citations: [])], openQuestions: []),
        segments: segments, meetingId: "m1"))
    XCTAssertNil(
      CoachRecapGenerator.validate(
        CoachRecapDraft(
          summary: "Valid summary", citations: ["s1"], decisions: [],
          openQuestions: [.init(text: "Uncited question", citations: [])]),
        segments: segments, meetingId: "m1"))

    // Citing unknown, .gap, or another meeting's segment ID rejects the draft rather than silently stripping it.
    XCTAssertNil(
      CoachRecapGenerator.validate(
        CoachRecapDraft(summary: "Cites gap", citations: ["s1", "gap-1"], decisions: [], openQuestions: []),
        segments: segments, meetingId: "m1"))
    XCTAssertNil(
      CoachRecapGenerator.validate(
        CoachRecapDraft(
          summary: "Cites other meeting", citations: ["s1"],
          decisions: [.init(text: "Cross-meeting leak", citations: ["other-m2"])], openQuestions: []),
        segments: segments, meetingId: "m1"))
    XCTAssertNil(
      CoachRecapGenerator.validate(
        CoachRecapDraft(
          summary: "Cites invented id", citations: ["s1"], decisions: [],
          openQuestions: [.init(text: "Invented turn", citations: ["invented-99"])]),
        segments: segments, meetingId: "m1"))

    XCTAssertNoThrow(try AFMJSONSchemaBridge.parse(CoachRecapGenerator.schema))
  }
  func testCardMustCiteOnlyTurnsItWasShown() {
    let shown = [
      CoachSegment(
        id: "t1", meetingId: "m", seq: 0, channel: .system, startOffset: 0, endOffset: 3, text: "What's your timeline?",
        kind: .speech, committedAt: Date())
    ]
    let now = Date()
    XCTAssertNil(
      CoachCardEngine.validate(
        CoachCardDraft(kind: "reply", text: "Two weeks.", sourceIds: ["t1", "t7"]), shown: shown, at: now))
    XCTAssertNil(
      CoachCardEngine.validate(CoachCardDraft(kind: "none", text: "x", sourceIds: ["t1"]), shown: shown, at: now))
    XCTAssertNil(
      CoachCardEngine.validate(
        CoachCardDraft(kind: "reply", text: String(repeating: "a", count: 281), sourceIds: ["t1"]), shown: shown,
        at: now))
    let card = CoachCardEngine.validate(
      CoachCardDraft(kind: "Question", text: " Which milestone matters most? ", sourceIds: ["t1"]), shown: shown,
      at: now)
    XCTAssertEqual(card?.kind, .question)
    XCTAssertEqual(card?.text, "Which milestone matters most?")
  }
}

@MainActor
final class PrivateCoachCardEngineTests: XCTestCase {
  private func turn(_ id: String) -> CoachSegment {
    CoachSegment(
      id: id, meetingId: "m", seq: 0, channel: .system, startOffset: 0, endOffset: 2, text: "Any questions?",
      kind: .speech, committedAt: Date())
  }

  func testCooldownAndHaltSuppressCards() async {
    var now = Date(timeIntervalSince1970: 1_000)
    let answer = json(["kind": "question", "text": "Ask about pricing.", "sourceIds": ["a"]])
    let model = ScriptedCoachModel([answer, answer, answer])
    var cards: [CoachCard] = []
    let engine = CoachCardEngine(
      model: model, style: .meeting, goal: "", examples: "", now: { now }, onCard: { cards.append($0) })

    await engine.ingest(turn("a"))?.value
    XCTAssertEqual(cards.map(\.text), ["Ask about pricing."])

    now += 5
    XCTAssertNil(engine.ingest(turn("b")), "inside the cooldown no request starts")

    now += CoachCardEngine.cooldown
    let fenced = engine.ingest(turn("c"))
    engine.halt()
    await fenced?.value
    XCTAssertEqual(cards.count, 1, "an answer arriving after pause is dropped")
  }
}

final class PrivateCoachAgentTests: XCTestCase {
  private let root = FileManager.default.temporaryDirectory.appendingPathComponent("PrivateCoach-\(UUID().uuidString)")
  private var opened: CoachStore?
  private var store: CoachStore { get throws { try XCTUnwrap(opened) } }

  override func setUpWithError() throws {
    opened = try CoachStore(directory: root.appendingPathComponent("Private"))
  }

  override func tearDownWithError() throws {
    try opened?.close()
    try? FileManager.default.removeItem(at: root)
  }

  private func step(
    _ action: String, terms: [String] = [], list: String = "", taskId: String = "", title: String = "",
    dueDate: String = "", answer: String = "", citations: [String] = []
  ) -> String {
    json([
      "action": action, "terms": terms, "list": list, "taskId": taskId, "title": title, "dueDate": dueDate,
      "completed": "", "answer": answer, "citations": citations,
    ])
  }

  func testAnswerKeepsOnlyCitationsItActuallyRead() async throws {
    let meeting = try store.createMeeting(style: .meeting, goal: "", examples: "", microphone: true, systemAudio: false)
    let segment = try store.insertSegment(
      meetingId: meeting.id, id: "seg-1", channel: .system, start: 0, end: 3, text: "The launch moved to May",
      kind: .speech)
    let model = ScriptedCoachModel([
      step("find_evidence", terms: ["launch"]),
      step("answer", answer: "The launch moved to May.", citations: [segment.id, "invented"]),
    ])

    let reply = try await CoachLocalAgent(model: model, store: store).respond(to: "When is the launch?", history: [])

    XCTAssertEqual(reply.text, "The launch moved to May.")
    XCTAssertEqual(reply.citations, [segment.id])
    XCTAssertTrue(model.prompts[1].contains("The launch moved to May"))
  }

  func testTaskChangeIsProposedOnlyForTasksItListed() async throws {
    let task = try store.createTask(title: "Book flights", owner: "me", dueDate: nil)
    let model = ScriptedCoachModel([
      step("propose_task_change", taskId: task.id, dueDate: "2027-04-02"),
      step("list_tasks", list: "unscheduled"),
      step("propose_task_change", taskId: task.id, dueDate: "2027-04-02", answer: "Due April 2."),
    ])

    let reply = try await CoachLocalAgent(model: model, store: store).respond(
      to: "Make flights due April 2", history: [])

    let proposal = try XCTUnwrap(reply.proposal)
    XCTAssertEqual(proposal.taskId, task.id)
    XCTAssertEqual(proposal.expectedRevision, 1)
    var after = task
    proposal.apply(to: &after, now: Date())
    XCTAssertEqual(after.dueDate, "2027-04-02")
    XCTAssertEqual(try store.task(id: task.id)?.dueDate, nil, "nothing is written before the user confirms")
  }

  func testReadBudgetEndsTheLoop() async throws {
    let model = ScriptedCoachModel(Array(repeating: step("find_evidence", terms: ["anything"]), count: 10))

    let reply = try await CoachLocalAgent(model: model, store: store).respond(to: "Loop forever", history: [])

    XCTAssertEqual(reply.citations, [])
    XCTAssertEqual(model.callCount, CoachLocalAgent.maxReads + 1)
  }
}

@MainActor
final class PrivateCoachChatWindowTests: XCTestCase {
  private let root = FileManager.default.temporaryDirectory.appendingPathComponent("PrivateCoach-\(UUID().uuidString)")
  private var opened: CoachStore?
  private var store: CoachStore { get throws { try XCTUnwrap(opened) } }

  override func setUpWithError() throws {
    opened = try CoachStore(directory: root.appendingPathComponent("Private"))
  }

  override func tearDownWithError() throws {
    try opened?.close()
    try? FileManager.default.removeItem(at: root)
  }

  private let source = CoachWindowSource(
    windowID: 42, pid: 7, appBundleID: "com.tinyspeck.slackmacgap", appName: "Slack", title: "#launch")

  func testIdenticalFrameIsNotReadTwiceAndClosedWindowStopsWatching() async throws {
    let frames = FrameQueue([.text("Dana: can you send the deck?"), .text("Dana: can you send the deck?"), .windowGone])
    let answer = json([
      "items": [
        ["evidenceId": "", "quote": "can you send the deck", "title": "Send deck", "owner": "me", "dueDate": ""]
      ]
    ])
    let model = EvidenceEchoModel(answer: answer)
    let observer = try CoachChatWindowObserver(
      store: store, extractor: CoachCommitmentExtractor(model: model), capture: { _ in await frames.next() })
    let revoked = observer.select(source)
    let generation = observer.select(source)
    let revokedPass = await observer.pass(generation: revoked)
    XCTAssertFalse(revokedPass, "a replaced selection never captures")

    let first = await observer.pass(generation: generation)
    let repeated = await observer.pass(generation: generation)
    let closed = await observer.pass(generation: generation)
    XCTAssertEqual([first, repeated, closed], [true, true, false])

    XCTAssertEqual(model.calls, 1)
    XCTAssertEqual(try store.candidates(state: .pending).map(\.title), ["Send deck"])
    XCTAssertEqual(observer.status, .windowGone)
  }

  func testStoppedSourceIsNotCaptured() async throws {
    let frames = FrameQueue([.text("anything")])
    let observer = try CoachChatWindowObserver(
      store: store, extractor: CoachCommitmentExtractor(model: ScriptedCoachModel([])),
      capture: { _ in await frames.next() })
    let generation = observer.select(source)
    observer.stop()

    let continued = await observer.pass(generation: generation)
    let taken = await frames.taken
    XCTAssertFalse(continued)
    XCTAssertEqual(taken, 0)
  }

  func testSameWindowRoomTitleRefreshSkippedFrameAndFailClosedUnreadableTitle() async throws {
    let frames = FrameQueue([
      .skipped,
      .text("Dana: please send the Q1 deck", windowTitle: "#launch"),
      .text("Sam: could you share the Q1 slides?", windowTitle: "#launch"),
      .text("Dana: please send the Q1 deck", windowTitle: "#exec-review"),
      .text("Dana: please send the Q1 deck", windowTitle: nil),
    ])
    let model = RoomAwareEchoModel()
    let observer = try CoachChatWindowObserver(
      store: store, extractor: CoachCommitmentExtractor(model: model), capture: { _ in await frames.next() })
    let generation = observer.select(source)

    // Pass 0 (.skipped) is a no-op and does not invoke the model or insert anything.
    let pass0 = await observer.pass(generation: generation)
    XCTAssertTrue(pass0)
    XCTAssertEqual(try store.candidates(state: .pending), [])

    let pass1 = await observer.pass(generation: generation)
    let pass2 = await observer.pass(generation: generation)
    let pass3 = await observer.pass(generation: generation)
    XCTAssertEqual([pass1, pass2, pass3], [true, true, true])
    XCTAssertEqual(observer.source?.title, "#exec-review")

    // Pass 4 has windowTitle: nil (live title unreadable): must fail closed to app-only scope ("Slack", "chat:com.tinyspeck.slackmacgap")
    // and never attribute the frame to the stale "#exec-review" room.
    let pass4 = await observer.pass(generation: generation)
    XCTAssertTrue(pass4)
    XCTAssertEqual(observer.source?.title, "")
    let allPending = try store.candidates(state: .pending)
    XCTAssertEqual(allPending.count, 4)
    let fallbackCandidate = try XCTUnwrap(allPending.last)
    XCTAssertEqual(fallbackCandidate.sourceLabel, "Slack")
    XCTAssertEqual(fallbackCandidate.sourceKey, "chat:com.tinyspeck.slackmacgap")

    let workspace = try CoachWorkspace(store: store, model: model)
    XCTAssertEqual(workspace.pending.count, 4)
    // In #launch, the second proposal was linked as a semantic duplicate of the first.
    XCTAssertEqual(workspace.reviewGroups.count, 3)
    let launchGroup = try XCTUnwrap(workspace.reviewGroups.first { $0.primary.sourceLabel == "Slack: #launch" })
    XCTAssertEqual(launchGroup.duplicates.count, 1)
    let execGroup = try XCTUnwrap(workspace.reviewGroups.first { $0.primary.sourceLabel == "Slack: #exec-review" })
    XCTAssertEqual(execGroup.duplicates.count, 0)

    // Select all includes the primary and its collapsed duplicate child; accepting selected creates 1 task with 2 sources for #launch.
    workspace.toggleSelectAllPending()
    XCTAssertTrue(workspace.allPendingSelected)
    workspace.setSelected(fallbackCandidate.id, false)
    XCTAssertFalse(workspace.allPendingSelected)

    var edited = workspace.draft(for: launchGroup.primary)
    edited.title = "Send Q1 launch deck"
    workspace.setDraft(edited)
    workspace.acceptSelected()

    XCTAssertEqual(workspace.pending.map(\.id), [fallbackCandidate.id])
    XCTAssertEqual(Set(workspace.tasks.map(\.title)), ["Send Q1 launch deck", "Send the Q1 deck"])
    let launchTask = try XCTUnwrap(workspace.tasks.first { $0.title == "Send Q1 launch deck" })
    XCTAssertEqual(workspace.sources(for: launchTask).count, 2)
    XCTAssertEqual(workspace.sources(for: launchTask).map(\.sourceLabel), ["Slack: #launch", "Slack: #launch"])
  }
}

private final class RoomAwareEchoModel: CoachModel, @unchecked Sendable {
  let contextWindowTokens = 1_000

  func generate<T: Decodable & Sendable>(_ type: T.Type, prompt: String, schema: LocalInferenceJSONSchema)
    async throws -> T
  {
    let sourceId = String(prompt.components(separatedBy: "<<<SOURCE id=").dropFirst().first?.prefix(36) ?? "")
    let priorId = String(prompt.components(separatedBy: "<<<SOURCE id=").dropFirst(2).first?.prefix(36) ?? "")
    let isSecondLaunchMsg = prompt.contains("share the Q1 slides")
    let item: [String: String] =
      isSecondLaunchMsg
      ? [
        "evidenceId": String(sourceId),
        "quote": "share the Q1 slides",
        "title": "Share Q1 slides",
        "owner": "me",
        "dueDate": "",
        "duplicateOfId": priorId,
      ]
      : [
        "evidenceId": String(sourceId),
        "quote": "please send the Q1 deck",
        "title": "Send the Q1 deck",
        "owner": "me",
        "dueDate": "",
        "duplicateOfId": "",
      ]
    let payload = json(["items": [item]])
    return try JSONDecoder().decode(T.self, from: Data(payload.utf8))
  }
}

private actor FrameQueue {
  private var frames: [CoachWindowCapture]
  private(set) var taken = 0
  init(_ frames: [CoachWindowCapture]) { self.frames = frames }
  func next() -> CoachWindowCapture {
    taken += 1
    return frames.isEmpty ? .failed : frames.removeFirst()
  }
}

/// Chat evidence IDs are generated per frame, so this model cites whichever SOURCE id
/// the prompt contains.
private final class EvidenceEchoModel: CoachModel, @unchecked Sendable {
  private let lock = NSLock()
  private let answer: String
  private var count = 0
  let contextWindowTokens = 1_000
  init(answer: String) { self.answer = answer }
  var calls: Int { lock.withLock { count } }

  func generate<T: Decodable & Sendable>(_ type: T.Type, prompt: String, schema: LocalInferenceJSONSchema)
    async throws -> T
  {
    lock.withLock { count += 1 }
    let id = prompt.components(separatedBy: "<<<SOURCE id=").dropFirst().first?.prefix(36) ?? ""
    let filled = answer.replacingOccurrences(of: "\"evidenceId\":\"\"", with: "\"evidenceId\":\"\(id)\"")
    return try JSONDecoder().decode(T.self, from: Data(filled.utf8))
  }
}

private actor SequencedCoachHTTPClient: LocalInferenceHTTPClient {
  struct RecordedCall: Equatable, Sendable {
    let url: URL
    let model: String
    let prompt: String
  }

  private(set) var calls: [RecordedCall] = []
  private var handlers: [@Sendable (RecordedCall) async throws -> (Data, URLResponse)] = []

  func enqueueJSON(_ content: String, statusCode: Int = 200, onCall: (@Sendable () async -> Void)? = nil) {
    handlers.append { call in
      await onCall?()
      let payload = try JSONSerialization.data(withJSONObject: [
        "choices": [["message": ["content": content], "finish_reason": "stop"]]
      ])
      let response = try XCTUnwrap(
        HTTPURLResponse(
          url: call.url, statusCode: statusCode, httpVersion: "HTTP/1.1", headerFields: nil))
      return (payload, response)
    }
  }

  func enqueueRawBody(_ rawBody: String, statusCode: Int) {
    handlers.append { call in
      let response = try XCTUnwrap(
        HTTPURLResponse(
          url: call.url, statusCode: statusCode, httpVersion: "HTTP/1.1", headerFields: nil))
      return (Data(rawBody.utf8), response)
    }
  }

  func enqueueError(_ error: Error) {
    handlers.append { _ in throw error }
  }

  func send(_ request: URLRequest) async throws -> (Data, URLResponse) {
    let url = request.url ?? URL(fileURLWithPath: "/")
    let body = request.httpBody ?? Data()
    let object = (try? JSONSerialization.jsonObject(with: body) as? [String: Any]) ?? [:]
    let model = (object["model"] as? String) ?? ""
    let messages = (object["messages"] as? [[String: Any]]) ?? []
    let prompt = (messages.first?["content"] as? String) ?? ""
    let call = RecordedCall(url: url, model: model, prompt: prompt)
    calls.append(call)
    guard !handlers.isEmpty else {
      throw URLError(.cannotConnectToHost)
    }
    let handler = handlers.removeFirst()
    return try await handler(call)
  }
}

@MainActor
final class PrivateCoachModelSelectionTests: XCTestCase {
  private let root = FileManager.default.temporaryDirectory.appendingPathComponent("PrivateCoach-\(UUID().uuidString)")
  private var opened: CoachStore?
  private var store: CoachStore { get throws { try XCTUnwrap(opened) } }

  override func setUpWithError() throws {
    opened = try CoachStore(directory: root.appendingPathComponent("Private"))
  }

  override func tearDownWithError() throws {
    try opened?.close()
    try? FileManager.default.removeItem(at: root)
  }

  func testModelSettingsPersistInPrivateDirectoryAndResetOnErase() throws {
    let directory = root.appendingPathComponent("Private")
    let initial = try CoachWorkspace(store: store, model: ScriptedCoachModel([]))
    XCTAssertEqual(initial.modelSettings.provider, .appleFoundationModels)
    XCTAssertEqual(initial.modelSettings.baseURL, CoachModelSettings.defaultBaseURL)
    XCTAssertEqual(initial.modelSettings.modelName, CoachModelSettings.defaultModelName)
    XCTAssertNil(initial.modelSettings.validationError)

    initial.setModelProvider(.localServer)
    initial.setLoopbackBaseURL("http://127.0.0.1:18080/v1")
    initial.setLoopbackModelName("qwen2.5-coder:7b")
    XCTAssertNil(initial.modelSettings.validationError)

    let settingsFile = CoachModelSettings.fileURL(in: directory)
    XCTAssertTrue(FileManager.default.fileExists(atPath: settingsFile.path))
    let perms = try FileManager.default.attributesOfItem(atPath: settingsFile.path)[.posixPermissions] as? Int
    XCTAssertEqual(perms, 0o600)

    let reopened = try CoachWorkspace(store: store, model: ScriptedCoachModel([]))
    XCTAssertEqual(
      reopened.modelSettings,
      CoachModelSettings(
        provider: .localServer, baseURL: "http://127.0.0.1:18080/v1", modelName: "qwen2.5-coder:7b"))

    try opened?.close()
    opened = nil
    try CoachStore.erase(directory: directory)
    XCTAssertFalse(FileManager.default.fileExists(atPath: settingsFile.path))

    opened = try CoachStore(directory: directory)
    let afterErase = try CoachWorkspace(store: store, model: ScriptedCoachModel([]))
    XCTAssertEqual(afterErase.modelSettings.provider, .appleFoundationModels)
    XCTAssertEqual(afterErase.modelSettings.baseURL, CoachModelSettings.defaultBaseURL)
    XCTAssertEqual(afterErase.modelSettings.modelName, CoachModelSettings.defaultModelName)
  }

  func testSelectedLoopbackProviderReceivesExactEndpointAndModelWithoutFallback() async throws {
    let http = SequencedCoachHTTPClient()
    let onDevice = ScriptedCoachModel([
      json([
        "action": "answer", "terms": [], "list": "", "taskId": "", "title": "", "dueDate": "",
        "completed": "", "answer": "Should never be called", "citations": [],
      ])
    ])
    let workspace = try CoachWorkspace(store: store, model: onDevice, httpClient: http)

    // Configure one loopback endpoint first, then select a second loopback endpoint before running operations.
    workspace.setModelSettings(
      CoachModelSettings(
        provider: .localServer, baseURL: "http://127.0.0.1:11434/v1", modelName: "unselected-model"))
    workspace.setModelSettings(
      CoachModelSettings(
        provider: .localServer, baseURL: "http://localhost:18080/v1", modelName: "selected-qwen"))

    let meeting = try store.createMeeting(
      style: .meeting, goal: "Launch", examples: "", microphone: true, systemAudio: false)
    let segment = try store.insertSegment(
      meetingId: meeting.id, id: "seg-loopback", channel: .microphone, start: 0, end: 4,
      text: "I will send the release checklist tomorrow.", kind: .speech)

    await http.enqueueJSON(
      json([
        "items": [
          [
            "evidenceId": segment.id,
            "quote": "I will send the release checklist tomorrow.",
            "title": "Send release checklist",
            "owner": "me",
            "dueDate": "",
            "duplicateOfId": "",
          ]
        ]
      ]))
    let extractState = await workspace.extract(meetingId: meeting.id)?.value
    XCTAssertEqual(extractState, .processed)
    XCTAssertEqual(workspace.pending.map(\.title), ["Send release checklist"])

    await http.enqueueJSON(
      json([
        "action": "answer", "terms": [], "list": "", "taskId": "", "title": "", "dueDate": "",
        "completed": "", "answer": "Checklist is queued.", "citations": [],
      ]))
    await workspace.ask("What is queued?")?.value
    XCTAssertEqual(workspace.chat.last?.text, "Checklist is queued.")

    // Now make the selected loopback server fail: must fail visibly with zero fallback to unselected loopback or on-device AFM.
    await http.enqueueError(URLError(.cannotConnectToHost))
    await workspace.ask("Will this fall back?")?.value
    XCTAssertEqual(workspace.notice, "Could not reach the local model server on this Mac.")
    XCTAssertEqual(workspace.chat.count, 3, "failed second question must not append an assistant answer")

    let calls = await http.calls
    XCTAssertEqual(calls.count, 3)
    XCTAssertTrue(
      calls.allSatisfy {
        $0.url.absoluteString == "http://localhost:18080/v1/chat/completions" && $0.model == "selected-qwen"
      },
      "only the selected loopback endpoint and model may receive requests; got \(calls)"
    )
    XCTAssertFalse(calls.contains { $0.url.absoluteString.contains("11434") || $0.model == "unselected-model" })
    XCTAssertEqual(
      onDevice.callCount, 0, "on-device AFM must never be called as a fallback when localServer is selected")
  }

  func testPinnedProviderIdentityAcrossSessionStopExtractionWatcherAndChat() async throws {
    let http = SequencedCoachHTTPClient()
    let workspace = try CoachWorkspace(store: store, model: ScriptedCoachModel([]), httpClient: http)

    // 1. Live session starts under session-model-a; settings change mid-session to later-model-b;
    // both live cards and stop-triggered extraction must stay pinned to session-model-a.
    workspace.setModelSettings(
      CoachModelSettings(
        provider: .localServer, baseURL: "http://127.0.0.1:18081/v1", modelName: "session-model-a"))
    let meeting = try store.createMeeting(
      style: .meeting, goal: "Pricing", examples: "", microphone: true, systemAudio: false)
    let segment = try store.insertSegment(
      meetingId: meeting.id, id: "turn-1", channel: .system, start: 0, end: 3,
      text: "I will share the pricing sheet today.", kind: .speech)

    var shownCards: [CoachCard] = []
    let engine = workspace.makeCardEngine(style: .meeting, goal: "Pricing", examples: "") {
      shownCards.append($0)
    }
    await http.enqueueJSON(
      json(["kind": "reply", "text": "Confirm the enterprise tier.", "sourceIds": [segment.id]]))
    await engine.ingest(segment)?.value
    XCTAssertEqual(shownCards.map(\.text), ["Confirm the enterprise tier."])

    // Change settings while the session is still active, before stopping.
    workspace.setModelSettings(
      CoachModelSettings(
        provider: .localServer, baseURL: "http://127.0.0.1:18082/v1", modelName: "later-model-b"))

    await http.enqueueJSON(
      json([
        "items": [
          [
            "evidenceId": segment.id,
            "quote": "I will share the pricing sheet today.",
            "title": "Share pricing sheet",
            "owner": "me",
            "dueDate": "",
            "duplicateOfId": "",
          ]
        ]
      ]))
    await http.enqueueJSON(
      json([
        "summary": "Discussed sharing the enterprise pricing sheet today.",
        "citations": [segment.id],
        "decisions": [],
        "openQuestions": [],
      ]))
    await http.enqueueJSON(json(["proposals": []]))
    let stopExtraction = await workspace.finishActiveSessionForExtraction(meetingId: meeting.id)?.value
    XCTAssertEqual(stopExtraction, .processed)
    XCTAssertEqual(workspace.pending.map(\.title), ["Share pricing sheet"])
    XCTAssertEqual(
      workspace.recap(for: meeting.id)?.summary,
      "Discussed sharing the enterprise pricing sheet today.")
    // 2. Chat watcher pins its provider when `select` starts a watch run, keeping it across passes even if settings change mid-watch.
    let frames = FrameQueue([
      .text("Alex: I will book the review room", windowTitle: "#ops"),
      .text("Alex: I will update the runbook", windowTitle: "#ops"),
      .text("Alex: I will close the incident ticket", windowTitle: "#ops"),
    ])
    let observer = try CoachChatWindowObserver(
      store: store,
      extractor: CoachCommitmentExtractor(model: workspace.resolveModel()),
      capture: { _ in await frames.next() })
    observer.makeExtractor = {
      CoachCommitmentExtractor(model: workspace.resolveModel())
    }
    let watchSource = CoachWindowSource(
      windowID: 99, pid: 12, appBundleID: "com.tinyspeck.slackmacgap", appName: "Slack", title: "#ops")

    // Watch run 1 starts under later-model-b (18082).
    let gen1 = observer.select(watchSource)
    await http.enqueueJSON(json(["items": []]))
    let pass1 = await observer.pass(generation: gen1)
    XCTAssertTrue(pass1)

    // Mid-watch change to watcher-model-c (18083) must NOT alter gen1's in-flight watch run.
    workspace.setModelSettings(
      CoachModelSettings(
        provider: .localServer, baseURL: "http://127.0.0.1:18083/v1", modelName: "watcher-model-c"))
    await http.enqueueJSON(json(["items": []]))
    let pass2 = await observer.pass(generation: gen1)
    XCTAssertTrue(pass2)

    // Starting a new watch run (gen2) picks up watcher-model-c (18083).
    let gen2 = observer.select(watchSource)
    await http.enqueueJSON(json(["items": []]))
    let pass3 = await observer.pass(generation: gen2)
    XCTAssertTrue(pass3)

    // 3. Multi-step chat (`ask`) pins its model across all steps of the agent loop even if settings change after step 1.
    await http.enqueueJSON(
      json([
        "action": "find_evidence", "terms": ["pricing"], "list": "", "taskId": "", "title": "",
        "dueDate": "", "completed": "", "answer": "", "citations": [],
      ]),
      onCall: { @MainActor in
        workspace.setModelSettings(
          CoachModelSettings(
            provider: .localServer, baseURL: "http://127.0.0.1:18084/v1", modelName: "after-chat-started-d"))
      })
    await http.enqueueJSON(
      json([
        "action": "answer", "terms": [], "list": "", "taskId": "", "title": "", "dueDate": "",
        "completed": "", "answer": "Pricing sheet is being shared today.", "citations": [segment.id],
      ]))
    await workspace.ask("What about pricing?")?.value
    XCTAssertEqual(workspace.chat.last?.text, "Pricing sheet is being shared today.")

    let calls = await http.calls
    XCTAssertEqual(
      calls.map(\.model),
      [
        "session-model-a",  // live card
        "session-model-a",  // stop-session extraction (still pinned to session-model-a)
        "session-model-a",  // stop-session recap (still pinned to session-model-a)
        "session-model-a",  // stop-session persona learning (still pinned to session-model-a)
        "later-model-b",  // watch gen1 pass 1
        "later-model-b",  // watch gen1 pass 2 (still pinned to later-model-b despite mid-watch change)
        "watcher-model-c",  // watch gen2 pass 3 (new watch run uses new selection)
        "watcher-model-c",  // chat step 1 (find_evidence)
        "watcher-model-c",  // chat step 2 (answer stays pinned to watcher-model-c)
      ])
  }

  func testInvalidOrNonLoopbackEndpointSendsNoHTTPAndFailsVisibly() async throws {
    let http = SequencedCoachHTTPClient()
    let onDevice = ScriptedCoachModel([])
    let workspace = try CoachWorkspace(store: store, model: onDevice, httpClient: http)
    let meeting = try store.createMeeting(
      style: .meeting, goal: "", examples: "", microphone: true, systemAudio: false)
    _ = try store.insertSegment(
      meetingId: meeting.id, id: "seg-1", channel: .microphone, start: 0, end: 3,
      text: "I will call Jordan tomorrow.", kind: .speech)

    for invalid in [
      CoachModelSettings(provider: .localServer, baseURL: "https://api.openai.com/v1", modelName: "gpt-4o"),
      CoachModelSettings(provider: .localServer, baseURL: "http://10.0.0.4:11434/v1", modelName: "local"),
      CoachModelSettings(provider: .localServer, baseURL: "file:///etc/passwd", modelName: "local"),
      CoachModelSettings(provider: .localServer, baseURL: "   ", modelName: "local"),
      CoachModelSettings(provider: .localServer, baseURL: "http://127.0.0.1:11434/v1", modelName: "   "),
    ] {
      workspace.setModelSettings(invalid)
      XCTAssertNotNil(workspace.modelSettings.validationError, "expected validation error for \(invalid)")

      workspace.notice = nil
      let state = await workspace.extract(meetingId: meeting.id)?.value
      XCTAssertEqual(state, .failed)
      XCTAssertNotNil(workspace.notice)

      workspace.notice = nil
      await workspace.ask("Any tasks?")?.value
      XCTAssertNotNil(workspace.notice)
    }

    let calls = await http.calls
    XCTAssertEqual(calls, [], "invalid or non-loopback configuration must never send an HTTP request")
    XCTAssertEqual(onDevice.callCount, 0)
    XCTAssertEqual(try store.candidates(state: .pending), [])
    XCTAssertEqual(try store.tasks(), [])
  }

  func testUnavailableServerOrUnstructuredOutputWritesNothingAndNeverEchoesSensitiveText() async throws {
    let http = SequencedCoachHTTPClient()
    let workspace = try CoachWorkspace(store: store, model: ScriptedCoachModel([]), httpClient: http)
    workspace.setModelSettings(
      CoachModelSettings(provider: .localServer, baseURL: "http://127.0.0.1:11434/v1", modelName: "local"))

    let secretLine = "CONFIDENTIAL_ACQUISITION_CODE_9481: I will send the term sheet Friday."
    let meeting = try store.createMeeting(
      style: .meeting, goal: "", examples: "", microphone: true, systemAudio: false)
    _ = try store.insertSegment(
      meetingId: meeting.id, id: "seg-secret", channel: .microphone, start: 0, end: 4,
      text: secretLine, kind: .speech)

    // 1. Server returns HTTP 500 echoing the confidential transcript in its error body.
    await http.enqueueRawBody("error: failed on prompt \(secretLine)", statusCode: 500)
    let httpFailState = await workspace.extract(meetingId: meeting.id)?.value
    XCTAssertEqual(httpFailState, .failed)
    XCTAssertEqual(workspace.notice, "The local model server returned HTTP 500.")
    XCTAssertFalse(workspace.notice?.contains("CONFIDENTIAL_ACQUISITION_CODE_9481") ?? true)
    XCTAssertEqual(try store.candidates(state: .pending), [])

    // 2. Server returns 200 OK with free-text prose instead of the required JSON schema.
    await http.enqueueJSON("Sure! Task: Send the term sheet Friday (\(secretLine))")
    let proseFailState = await workspace.extract(meetingId: meeting.id)?.value
    XCTAssertEqual(proseFailState, .failed)
    XCTAssertEqual(
      workspace.notice, "The local model returned an invalid structured response. Nothing was saved.")
    XCTAssertEqual(try store.candidates(state: .pending), [])
    XCTAssertEqual(try store.tasks(), [])

    // 3. Chat agent receives non-schema JSON: must fail closed without saving a free-text assistant reply.
    await http.enqueueJSON(#"{"unexpected":"free text reply"}"#)
    await workspace.ask("What is the secret?")?.value
    XCTAssertEqual(
      workspace.notice, "The local model returned an invalid structured response. Nothing was saved.")
    XCTAssertEqual(
      workspace.chat.map(\.role), [.user], "unverifiable output must not be stored as an assistant message")

    // 4. Chat window watcher stops watching and surfaces a fail-visible message when the server returns invalid JSON.
    let frames = FrameQueue([.text("Dana: please send the contract", windowTitle: "#legal")])
    let observer = try CoachChatWindowObserver(
      store: store,
      extractor: CoachCommitmentExtractor(model: workspace.resolveModel()),
      capture: { _ in await frames.next() })
    let gen = observer.select(
      CoachWindowSource(
        windowID: 55, pid: 9, appBundleID: "com.tinyspeck.slackmacgap", appName: "Slack", title: "#legal"))
    await http.enqueueJSON("not-a-json-object")
    let continued = await observer.pass(generation: gen)
    XCTAssertFalse(continued)
    XCTAssertEqual(observer.status, .modelFailed)
    XCTAssertEqual(
      observer.lastErrorMessage,
      "The local model returned an invalid structured response. Watching stopped.")
    XCTAssertEqual(try store.candidates(state: .pending), [])
  }
}

// MARK: - Meeting Recaps (e01s03)

@MainActor
final class PrivateCoachRecapTests: XCTestCase {
  private let directory = FileManager.default.temporaryDirectory
    .appendingPathComponent("omi-coach-recap-\(UUID().uuidString)", isDirectory: true)
    .appendingPathComponent("Private", isDirectory: true)
  private var opened: CoachStore?
  private var store: CoachStore { get throws { try XCTUnwrap(opened) } }

  override func setUp() async throws {
    opened = try CoachStore(directory: directory)
  }

  override func tearDown() async throws {
    opened = nil
    try? FileManager.default.removeItem(at: directory.deletingLastPathComponent())
  }

  func testStopSessionAutoGeneratesRecapNeverCreatesTasksAndRegenerateReplacesSingleRecord() async throws {
    let store = try self.store
    let model = ScriptedCoachModel([
      // 1. Stop-session commitment extraction: commitment lands in Review only.
      json([
        "items": [
          [
            "evidenceId": "seg-commit",
            "quote": "I will send the revised pricing deck by Friday.",
            "title": "Send revised pricing deck",
            "owner": "me",
            "dueDate": "",
            "duplicateOfId": "",
          ]
        ]
      ]),
      // 2. Stop-session automatic recap generation.
      json([
        "summary": "We agreed on the annual discount cap and noted an open question on EU billing.",
        "citations": ["seg-decision", "seg-commit"],
        "decisions": [
          [
            "text": "Cap annual discounts at 15 percent.",
            "citations": ["seg-decision"],
          ]
        ],
        "openQuestions": [
          [
            "text": "Does EU billing require VAT validation at checkout?",
            "citations": ["seg-unrelated"],
          ]
        ],
      ]),
      json(["proposals": []]),
      // 3. Manual Regenerate overwrites the existing recap.
      json([
        "summary": "Regenerated recap: 15 percent discount cap confirmed; pricing deck due Friday.",
        "citations": ["seg-decision"],
        "decisions": [
          [
            "text": "Hold the 15 percent annual discount ceiling.",
            "citations": ["seg-decision"],
          ]
        ],
        "openQuestions": [],
      ]),
    ])
    let workspace = CoachWorkspace(store: store, model: model)
    let meeting = try store.createMeeting(
      style: .meeting, goal: "Pricing sign-off", examples: "", microphone: true, systemAudio: true)
    _ = try store.insertSegment(
      meetingId: meeting.id, id: "seg-decision", channel: .system, start: 0, end: 4,
      text: "We decided to cap annual discounts at 15 percent.", kind: .speech)
    _ = try store.insertSegment(
      meetingId: meeting.id, id: "seg-commit", channel: .microphone, start: 5, end: 9,
      text: "I will send the revised pricing deck by Friday.", kind: .speech)
    _ = try store.insertSegment(
      meetingId: meeting.id, id: "seg-unrelated", channel: .system, start: 10, end: 14,
      text: "The coffee machine on floor three is loud. Does EU billing require VAT validation at checkout?",
      kind: .speech)

    let extractionState = await workspace.finishActiveSessionForExtraction(meetingId: meeting.id)?.value
    XCTAssertEqual(extractionState, .processed)
    XCTAssertEqual(workspace.expandedMeetingId, meeting.id)
    XCTAssertEqual(workspace.pending.map(\.title), ["Send revised pricing deck"])
    XCTAssertEqual(workspace.tasks, [], "recap generation must never create tasks")
    XCTAssertEqual(try store.tasks(), [])

    let firstRecap = try XCTUnwrap(workspace.recap(for: meeting.id))
    XCTAssertEqual(
      firstRecap.summary,
      "We agreed on the annual discount cap and noted an open question on EU billing.")
    XCTAssertEqual(firstRecap.citationIDs, ["seg-decision", "seg-commit"])
    XCTAssertEqual(
      firstRecap.decisionItems,
      [CoachRecapItem(text: "Cap annual discounts at 15 percent.", citations: ["seg-decision"])])
    XCTAssertEqual(
      firstRecap.openQuestionItems,
      [
        CoachRecapItem(
          text: "Does EU billing require VAT validation at checkout?", citations: ["seg-unrelated"])
      ])
    XCTAssertTrue(
      workspace.citationLabel(
        CoachCitationReference(meetingId: meeting.id, turnId: "seg-decision")
      )
      .contains("We decided to cap annual discounts at 15 percent."))
    XCTAssertEqual(try store.recaps().count, 1)

    // Manual Regenerate replaces the prior recap in place without duplicating records or creating tasks.
    let regenerated = await workspace.regenerateRecap(meetingId: meeting.id)?.value
    XCTAssertEqual(
      regenerated?.summary,
      "Regenerated recap: 15 percent discount cap confirmed; pricing deck due Friday.")
    XCTAssertEqual(try store.recaps().count, 1)
    XCTAssertEqual(workspace.recap(for: meeting.id)?.summary, regenerated?.summary)
    XCTAssertEqual(
      workspace.recap(for: meeting.id)?.decisionItems,
      [CoachRecapItem(text: "Hold the 15 percent annual discount ceiling.", citations: ["seg-decision"])])
    XCTAssertEqual(workspace.recap(for: meeting.id)?.openQuestionItems, [])
    XCTAssertEqual(workspace.tasks, [])
  }

  func testFailedRecapGenerationPreservesExistingRecapTranscriptAndReviewAndNeverCreatesTasks() async throws {
    let store = try self.store
    let http = SequencedCoachHTTPClient()
    let workspace = CoachWorkspace(store: store, model: ScriptedCoachModel([]), httpClient: http)
    workspace.setModelSettings(
      CoachModelSettings(provider: .localServer, baseURL: "http://127.0.0.1:18090/v1", modelName: "local-recap"))

    let meeting = try store.createMeeting(
      style: .meeting, goal: "Release readiness", examples: "", microphone: true, systemAudio: true)
    let s1 = try store.insertSegment(
      meetingId: meeting.id, id: "seg-1", channel: .microphone, start: 0, end: 4,
      text: "We decided to cut the release branch today. I will tag v1.2 tonight.", kind: .speech)

    // Initial stop succeeds for both extraction and recap.
    await http.enqueueJSON(
      json([
        "items": [
          [
            "evidenceId": s1.id,
            "quote": "I will tag v1.2 tonight.",
            "title": "Tag v1.2 release",
            "owner": "me",
            "dueDate": "",
            "duplicateOfId": "",
          ]
        ]
      ]))
    await http.enqueueJSON(
      json([
        "summary": "Release branch cut agreed for today.",
        "citations": [s1.id],
        "decisions": [["text": "Cut the release branch today.", "citations": [s1.id]]],
        "openQuestions": [],
      ]))
    await http.enqueueJSON(json(["proposals": []]))
    let state = await workspace.finishActiveSessionForExtraction(meetingId: meeting.id)?.value
    XCTAssertEqual(state, .processed)
    let savedRecap = try XCTUnwrap(workspace.recap(for: meeting.id))
    XCTAssertEqual(workspace.pending.map(\.title), ["Tag v1.2 release"])
    XCTAssertEqual(workspace.tasks, [])

    // 1. Model server stops/unreachable on Regenerate: error shows, prior recap + transcript + Review remain intact.
    await http.enqueueError(URLError(.cannotConnectToHost))
    let unreachableResult = await workspace.regenerateRecap(meetingId: meeting.id)?.value
    XCTAssertNil(unreachableResult)
    XCTAssertEqual(workspace.notice, "Could not reach the local model server on this Mac.")
    XCTAssertEqual(workspace.recap(for: meeting.id), savedRecap)
    XCTAssertEqual(try store.recap(meetingId: meeting.id), savedRecap)
    XCTAssertEqual(workspace.segments(for: meeting.id).map(\.id), [s1.id])
    XCTAssertEqual(workspace.pending.map(\.title), ["Tag v1.2 release"])
    XCTAssertEqual(workspace.tasks, [])

    // 2. Model returns unattributed/hallucinated citation on Regenerate: rejected, prior recap preserved.
    workspace.notice = nil
    await http.enqueueJSON(
      json([
        "summary": "Hallucinated recap citing unknown segment.",
        "citations": ["invented-seg-id"],
        "decisions": [],
        "openQuestions": [],
      ]))
    let invalidResult = await workspace.regenerateRecap(meetingId: meeting.id)?.value
    XCTAssertNil(invalidResult)
    XCTAssertEqual(
      workspace.notice, "The local model returned an invalid structured response. Nothing was saved.")
    XCTAssertEqual(workspace.recap(for: meeting.id), savedRecap)
    XCTAssertEqual(try store.recaps(), [savedRecap])

    // Review and transcript remain usable after failed regeneration.
    let candidate = try XCTUnwrap(workspace.pending.first)
    workspace.accept(candidate, title: candidate.title, owner: candidate.owner, dueDate: nil)
    XCTAssertEqual(workspace.tasks.map(\.title), ["Tag v1.2 release"])
    XCTAssertEqual(workspace.segments(for: meeting.id).map(\.text), [s1.text])
  }

  func testLongTranscriptRecapBatchesAllTurnsWithoutTruncationAndReducesCitations() async throws {
    let store = try self.store
    let part1Text = "We decided to adopt SQLite WAL mode. " + String(repeating: "alpha ", count: 120)
    let part2Text = "We decided to pin loopback ports. " + String(repeating: "bravo ", count: 120)
    let part3Text = "Should we support custom ports in v2? " + String(repeating: "charlie ", count: 120)

    let meeting = try store.createMeeting(
      style: .meeting, goal: "Architecture review", examples: "", microphone: true, systemAudio: true)
    let s1 = try store.insertSegment(
      meetingId: meeting.id, id: "long-s1", channel: .microphone, start: 0, end: 10,
      text: part1Text, kind: .speech)
    let s2 = try store.insertSegment(
      meetingId: meeting.id, id: "long-s2", channel: .system, start: 11, end: 20,
      text: part2Text, kind: .speech)
    let s3 = try store.insertSegment(
      meetingId: meeting.id, id: "long-s3", channel: .microphone, start: 21, end: 30,
      text: part3Text, kind: .speech)
    let segments = try store.segments(meetingId: meeting.id)

    // With contextWindowTokens = 1_000, batchCharacters = 1_000 so the 3 turns (~750 chars each) split into 3 map batches + 1 reduce call.
    let model = ScriptedCoachModel([
      json([
        "summary": "Part 1 covered SQLite WAL mode.",
        "citations": [s1.id],
        "decisions": [["text": "Adopt SQLite WAL mode.", "citations": [s1.id]]],
        "openQuestions": [],
      ]),
      json([
        "summary": "Part 2 covered loopback port pinning.",
        "citations": [s2.id],
        "decisions": [["text": "Pin loopback ports.", "citations": [s2.id]]],
        "openQuestions": [],
      ]),
      json([
        "summary": "Part 3 raised a v2 custom port question.",
        "citations": [s3.id],
        "decisions": [],
        "openQuestions": [["text": "Should we support custom ports in v2?", "citations": [s3.id]]],
      ]),
      json([
        "summary": "Adopted WAL mode and loopback pinning, with one open question on v2 custom ports.",
        "citations": [s1.id, s2.id, s3.id],
        "decisions": [
          ["text": "Adopt SQLite WAL mode.", "citations": [s1.id]],
          ["text": "Pin loopback ports.", "citations": [s2.id]],
        ],
        "openQuestions": [
          ["text": "Should we support custom ports in v2?", "citations": [s3.id]]
        ],
      ]),
    ])
    let generator = CoachRecapGenerator(model: model)
    let recap = try await generator.generate(for: meeting, segments: segments)

    XCTAssertEqual(model.callCount, 4, "expected 3 map batches + 1 reduce pass")
    XCTAssertTrue(model.prompts[0].contains(part1Text), "batch 1 must include full turn 1 without truncation")
    XCTAssertTrue(model.prompts[1].contains(part2Text), "batch 2 must include full turn 2 without truncation")
    XCTAssertTrue(model.prompts[2].contains(part3Text), "batch 3 must include full turn 3 without truncation")
    XCTAssertEqual(recap.citationIDs, [s1.id, s2.id, s3.id])
    XCTAssertEqual(recap.decisionItems.map(\.text), ["Adopt SQLite WAL mode.", "Pin loopback ports."])
    XCTAssertEqual(recap.openQuestionItems.map(\.text), ["Should we support custom ports in v2?"])
  }

  func testConcurrentRegenerateAndMidFlightMeetingDeletionDoNotDuplicateOrResurrectRecap() async throws {
    let store = try self.store
    let http = SequencedCoachHTTPClient()
    let workspace = CoachWorkspace(store: store, model: ScriptedCoachModel([]), httpClient: http)
    workspace.setModelSettings(
      CoachModelSettings(provider: .localServer, baseURL: "http://127.0.0.1:18091/v1", modelName: "pinned-recap-a"))

    let meeting = try store.createMeeting(
      style: .meeting, goal: "Concurrency check", examples: "", microphone: true, systemAudio: false)
    let s1 = try store.insertSegment(
      meetingId: meeting.id, id: "seg-race-1", channel: .microphone, start: 0, end: 3,
      text: "We decided to ship the recap feature.", kind: .speech)

    // 1. While a regenerate is in flight, a second regenerate call on the same meeting is a no-op,
    // and mid-flight model setting changes do not affect the pinned in-flight request.
    var secondAttemptDuringFlight: Task<CoachRecap?, Never>? = nil
    await http.enqueueJSON(
      json([
        "summary": "Ship the recap feature.",
        "citations": [s1.id],
        "decisions": [["text": "Ship the recap feature.", "citations": [s1.id]]],
        "openQuestions": [],
      ]),
      onCall: { @MainActor in
        secondAttemptDuringFlight = workspace.regenerateRecap(meetingId: meeting.id)
        workspace.setModelSettings(
          CoachModelSettings(
            provider: .localServer, baseURL: "http://127.0.0.1:18092/v1", modelName: "changed-mid-recap-b"))
      })
    let firstResult = await workspace.regenerateRecap(meetingId: meeting.id)?.value
    XCTAssertNotNil(firstResult)
    XCTAssertNil(
      secondAttemptDuringFlight, "concurrent regenerate for the same meeting must not start a duplicate task")
    XCTAssertEqual(try store.recaps().count, 1)

    // 2. If the meeting is deleted while regenerate is in flight, the late response writes nothing and shows no error.
    await http.enqueueJSON(
      json([
        "summary": "Late recap after delete.",
        "citations": [s1.id],
        "decisions": [],
        "openQuestions": [],
      ]),
      onCall: { @MainActor in
        workspace.deleteMeeting(meeting)
      })
    let deletedResult = await workspace.regenerateRecap(meetingId: meeting.id)?.value
    XCTAssertNil(deletedResult)
    XCTAssertNil(workspace.notice)
    XCTAssertNil(workspace.recap(for: meeting.id))
    XCTAssertEqual(try store.recaps(), [])

    let calls = await http.calls
    XCTAssertEqual(calls.map(\.model), ["pinned-recap-a", "changed-mid-recap-b"])
  }
}

// MARK: - Navigable Citations (e01s04)

@MainActor
final class PrivateCoachCitationNavigationTests: XCTestCase {
  private let directory = FileManager.default.temporaryDirectory
    .appendingPathComponent("omi-coach-citations-\(UUID().uuidString)", isDirectory: true)
    .appendingPathComponent("Private", isDirectory: true)
  private var opened: CoachStore?

  private var store: CoachStore {
    get throws { try XCTUnwrap(opened) }
  }

  override func setUp() async throws {
    opened = try CoachStore(directory: directory)
  }

  override func tearDown() async throws {
    try opened?.close()
    opened = nil
    try? FileManager.default.removeItem(at: directory.deletingLastPathComponent())
  }

  func testChatAndRecapCitationsCarrySessionAndTurnIdsAndNavigateToExactTurn() async throws {
    let store = try self.store
    let meetingA = try store.createMeeting(
      style: .meeting, goal: "Launch plan", examples: "", microphone: true, systemAudio: true,
      now: Date(timeIntervalSince1970: 1_700_000_000))
    let turnA1 = try store.insertSegment(
      meetingId: meetingA.id, id: "turn-a1", channel: .system, start: 0, end: 4,
      text: "We decided to ship the desktop build on Friday.", kind: .speech)
    let turnA2 = try store.insertSegment(
      meetingId: meetingA.id, id: "turn-a2", channel: .microphone, start: 5, end: 9,
      text: "Sam will send the invoice before noon.", kind: .speech)

    let meetingB = try store.createMeeting(
      style: .meeting, goal: "Follow-up", examples: "", microphone: true, systemAudio: true,
      now: Date(timeIntervalSince1970: 1_700_003_600))
    let turnB1 = try store.insertSegment(
      meetingId: meetingB.id, id: "turn-b1", channel: .system, start: 0, end: 4,
      text: "Should we support custom ports in v2?", kind: .speech)

    _ = try store.saveRecap(
      meetingId: meetingA.id,
      summary: "Agreed on Friday desktop ship and invoice follow-up.",
      citations: [turnA1.id],
      decisions: [CoachRecapItem(text: "Ship desktop build Friday.", citations: [turnA1.id])],
      openQuestions: [CoachRecapItem(text: "Invoice timing confirmed?", citations: [turnA2.id])]
    )

    let model = ScriptedCoachModel([
      json([
        "action": "find_evidence", "terms": ["invoice"], "list": "", "taskId": "", "title": "",
        "dueDate": "", "completed": "", "answer": "", "citations": [],
      ]),
      json([
        "action": "answer", "terms": [], "list": "", "taskId": "", "title": "",
        "dueDate": "", "completed": "",
        "answer": "Sam will send the invoice before noon.",
        "citations": [turnA2.id],
      ]),
    ])
    let workspace = CoachWorkspace(store: store, model: model)
    XCTAssertEqual(workspace.expandedMeetingId, meetingB.id, "newest session starts expanded")

    // 1. Ask a chat question from the Chat tab; persisted message carries (sessionId, turnId).
    workspace.selectedTab = .chat
    await workspace.ask("Who sends the invoice?")?.value
    let answerMsg = try XCTUnwrap(workspace.chat.last)
    XCTAssertEqual(answerMsg.citationIDs, [turnA2.id])
    XCTAssertEqual(
      answerMsg.citationReferences,
      [CoachCitationReference(meetingId: meetingA.id, turnId: turnA2.id)])

    let chatRef = try XCTUnwrap(answerMsg.citationReferences.first)
    XCTAssertEqual(
      workspace.resolveCitation(chatRef),
      .turn(
        target: CoachCitationTarget(meetingId: meetingA.id, turnId: turnA2.id),
        sessionTitle: meetingA.title,
        text: turnA2.text
      ))

    // 2. Navigating from the chat citation switches to Session, expands meetingA, and highlights turnA2.
    XCTAssertTrue(workspace.navigateToCitation(chatRef))
    XCTAssertEqual(workspace.selectedTab, .session)
    XCTAssertEqual(workspace.expandedMeetingId, meetingA.id)
    XCTAssertEqual(
      workspace.highlightedCitation,
      CoachCitationTarget(meetingId: meetingA.id, turnId: turnA2.id))
    XCTAssertTrue(workspace.isTurnHighlighted(meetingId: meetingA.id, turnId: turnA2.id))
    XCTAssertFalse(workspace.isTurnHighlighted(meetingId: meetingA.id, turnId: turnA1.id))
    XCTAssertFalse(workspace.isTurnHighlighted(meetingId: meetingB.id, turnId: turnB1.id))
    XCTAssertEqual(workspace.citationNavigationGeneration, 1)

    // 3. Recap citations carry (meetingId, turnId) and navigate identically.
    let recap = try XCTUnwrap(workspace.recap(for: meetingA.id))
    let decisionRef = try XCTUnwrap(recap.citationReferences(for: recap.decisionItems[0]).first)
    XCTAssertEqual(decisionRef, CoachCitationReference(meetingId: meetingA.id, turnId: turnA1.id))
    XCTAssertTrue(workspace.navigateToCitation(decisionRef))
    XCTAssertEqual(workspace.selectedTab, .session)
    XCTAssertEqual(workspace.expandedMeetingId, meetingA.id)
    XCTAssertEqual(
      workspace.highlightedCitation,
      CoachCitationTarget(meetingId: meetingA.id, turnId: turnA1.id))
    XCTAssertTrue(workspace.isTurnHighlighted(meetingId: meetingA.id, turnId: turnA1.id))
    XCTAssertFalse(workspace.isTurnHighlighted(meetingId: meetingA.id, turnId: turnA2.id))
    XCTAssertEqual(workspace.citationNavigationGeneration, 2)
  }

  func testDeletedSessionCitationsReadRemovedAndNeverResolveToIdenticalTextOrReusedTurnId() throws {
    let store = try self.store
    let sharedQuote = "We decided to ship Friday. Sam will send the invoice."
    let deletedMeeting = try store.createMeeting(
      style: .meeting, goal: "Original session", examples: "", microphone: true, systemAudio: true,
      now: Date(timeIntervalSince1970: 1_700_010_000))
    let deletedTurn = try store.insertSegment(
      meetingId: deletedMeeting.id, id: "shared-turn-id", channel: .system, start: 0, end: 5,
      text: sharedQuote, kind: .speech)
    _ = try store.commitMeetingBatch(
      meetingId: deletedMeeting.id,
      cursor: 1,
      proposals: [
        CoachProposal(
          evidenceId: deletedTurn.id,
          quote: "Sam will send the invoice.",
          title: "Send the invoice",
          owner: "Sam",
          dueDate: nil
        )
      ])
    let candidate = try XCTUnwrap(store.candidates(state: .pending).first)
    let taskId = try store.accept(
      candidateId: candidate.id, title: candidate.title, owner: candidate.owner, dueDate: nil)
    let savedRecap = try XCTUnwrap(
      store.saveRecap(
        meetingId: deletedMeeting.id,
        summary: "Ship Friday and send the invoice.",
        citations: [deletedTurn.id],
        decisions: [CoachRecapItem(text: "Ship Friday.", citations: [deletedTurn.id])],
        openQuestions: []
      ))
    let chatMsg = try store.appendChatMessage(
      role: .assistant, text: "You decided to ship Friday.", citations: [deletedTurn.id])

    // Another session contains the exact same transcript text in a live turn.
    let survivingMeeting = try store.createMeeting(
      style: .meeting, goal: "Surviving session", examples: "", microphone: true, systemAudio: true,
      now: Date(timeIntervalSince1970: 1_700_020_000))
    let survivingSameTextTurn = try store.insertSegment(
      meetingId: survivingMeeting.id, id: "other-turn-id", channel: .system, start: 0, end: 5,
      text: sharedQuote, kind: .speech)

    let workspace = CoachWorkspace(store: store, model: ScriptedCoachModel([]))
    let chatCitationRef = try XCTUnwrap(chatMsg.citationReferences.first)
    let recapCitationRef = try XCTUnwrap(savedRecap.summaryCitationReferences.first)
    let legacyCitation = CoachCitationReference(rawValue: deletedTurn.id)
    XCTAssertEqual(workspace.resolveCitation(legacyCitation), .removed)
    XCTAssertEqual(
      chatCitationRef, CoachCitationReference(meetingId: deletedMeeting.id, turnId: deletedTurn.id))
    XCTAssertEqual(
      recapCitationRef, CoachCitationReference(meetingId: deletedMeeting.id, turnId: deletedTurn.id))
    XCTAssertTrue(workspace.navigateToCitation(chatCitationRef))
    XCTAssertEqual(
      workspace.highlightedCitation,
      CoachCitationTarget(meetingId: deletedMeeting.id, turnId: deletedTurn.id))

    // Delete the original session.
    workspace.deleteMeeting(deletedMeeting)

    // Even if the surviving session also reuses the deleted turn's raw segment ID after deletion,
    // any citation bound to `deletedMeeting.id` must still resolve as `.removed` and never remap.
    _ = try store.insertSegment(
      meetingId: survivingMeeting.id, id: deletedTurn.id, channel: .microphone, start: 6, end: 10,
      text: sharedQuote, kind: .speech)
    workspace.reload()

    XCTAssertNil(
      workspace.highlightedCitation, "deleting the highlighted turn's session clears highlight state")
    XCTAssertEqual(workspace.resolveCitation(chatCitationRef), .removed)
    XCTAssertEqual(workspace.resolveCitation(recapCitationRef), .removed)
    XCTAssertEqual(workspace.resolveCitation(legacyCitation), .removed)
    XCTAssertEqual(workspace.citationLabel(legacyCitation), "Source removed")
    XCTAssertEqual(workspace.citationLabel(chatCitationRef), "Source removed")
    XCTAssertEqual(workspace.citationLabel(recapCitationRef), "Source removed")

    // Attempting to navigate a deleted session's citation is a no-op and never jumps to survivingMeeting.
    workspace.selectedTab = .chat
    workspace.expandedMeetingId = nil
    XCTAssertFalse(workspace.navigateToCitation(chatCitationRef))
    XCTAssertFalse(workspace.navigateToCitation(recapCitationRef))
    XCTAssertFalse(workspace.navigateToCitation(legacyCitation))
    XCTAssertEqual(workspace.selectedTab, .chat)
    XCTAssertNil(workspace.expandedMeetingId)
    XCTAssertNil(workspace.highlightedCitation)
    XCTAssertFalse(
      workspace.isTurnHighlighted(meetingId: survivingMeeting.id, turnId: survivingSameTextTurn.id))
    XCTAssertFalse(
      workspace.isTurnHighlighted(meetingId: survivingMeeting.id, turnId: deletedTurn.id))

    // Accepted task from the deleted session remains with Source Removed provenance.
    let keptTask = try XCTUnwrap(workspace.tasks.first(where: { $0.id == taskId }))
    XCTAssertTrue(keptTask.sourceRemoved)
    XCTAssertNil(keptTask.sourceQuote)
    XCTAssertTrue(workspace.sources(for: keptTask).allSatisfy(\.sourceRemoved))
  }
}

// MARK: - DevOps Persona Model (e02s01)

@MainActor
final class PrivateCoachPersonaTests: XCTestCase {
  private let directory = FileManager.default.temporaryDirectory
    .appendingPathComponent("omi-coach-persona-\(UUID().uuidString)", isDirectory: true)
    .appendingPathComponent("Private", isDirectory: true)
  private var opened: CoachStore?
  private var store: CoachStore { get throws { try XCTUnwrap(opened) } }

  override func setUp() async throws {
    opened = try CoachStore(directory: directory)
  }

  override func tearDown() async throws {
    try? opened?.close()
    opened = nil
    try? FileManager.default.removeItem(at: directory.deletingLastPathComponent())
  }

  func testManualProfileSaveRelaunchFieldLimitsAndFailedPersistencePreserveDraft() throws {
    let store = try self.store
    let initial = CoachWorkspace(store: store, model: ScriptedCoachModel([]))
    XCTAssertTrue(initial.persona.isEmpty)
    XCTAssertEqual(initial.personaDraft, CoachPersona())
    XCTAssertNil(initial.personaValidationError)

    let exact512 = String(repeating: "k", count: CoachPersona.maxFieldCharacters)
    let savedAt = Date(timeIntervalSince1970: 1_750_000_000)
    let profile = CoachPersona(
      role: "Staff DevOps Engineer",
      stack: exact512,
      responsibilities: "Own Kubernetes cluster upgrades, Terraform modules, and incident response.",
      goals: "Cut deployment lead time below 15 minutes with zero-downtime rollouts.",
      updatedAt: savedAt
    )
    XCTAssertTrue(initial.setPersona(profile, now: savedAt))
    XCTAssertNil(initial.personaValidationError)
    XCTAssertNil(initial.notice)
    XCTAssertEqual(initial.persona.role, profile.role)
    XCTAssertEqual(initial.persona.stack, exact512)
    XCTAssertEqual(initial.persona.responsibilities, profile.responsibilities)
    XCTAssertEqual(initial.persona.goals, profile.goals)

    try opened?.close()
    opened = try CoachStore(directory: directory)
    let relaunched = CoachWorkspace(store: try self.store, model: ScriptedCoachModel([]))
    XCTAssertEqual(relaunched.persona, initial.persona)
    XCTAssertEqual(relaunched.personaDraft, initial.persona)

    let tooLong513 = String(repeating: "x", count: CoachPersona.maxFieldCharacters + 1)
    for field in CoachPersonaField.allCases {
      var invalidDraft = relaunched.persona
      invalidDraft[field] = tooLong513
      relaunched.personaDraft = invalidDraft
      XCTAssertFalse(relaunched.savePersona())
      XCTAssertNotNil(relaunched.personaValidationError)
      XCTAssertEqual(relaunched.notice, relaunched.personaValidationError)
      XCTAssertEqual(relaunched.personaDraft[field], tooLong513, "editable draft must remain intact for \(field)")
      XCTAssertEqual(relaunched.persona, initial.persona, "saved profile must not be overwritten by invalid \(field)")
      XCTAssertEqual(try self.store.persona(), initial.persona)
    }
    XCTAssertThrowsError(try self.store.savePersona(CoachPersona(role: tooLong513)))

    var unsavedDraft = initial.persona
    unsavedDraft.goals = "Migrate staging to Argo CD this quarter."
    relaunched.personaDraft = unsavedDraft
    try opened?.close()
    XCTAssertFalse(relaunched.savePersona())
    XCTAssertEqual(relaunched.personaValidationError, "Could not save your profile.")
    XCTAssertEqual(relaunched.notice, "Could not save your profile.")
    XCTAssertEqual(relaunched.personaDraft.goals, "Migrate staging to Argo CD this quarter.")
    XCTAssertEqual(relaunched.persona, initial.persona)

    opened = try CoachStore(directory: directory)
    let reopenedAgain = CoachWorkspace(store: try self.store, model: ScriptedCoachModel([]))
    XCTAssertTrue(reopenedAgain.setPersona(CoachPersona()))
    XCTAssertTrue(reopenedAgain.persona.isEmpty)
    XCTAssertEqual(try self.store.persona().isEmpty, true)
  }

  func testPersonaPromptConditioningSnapshotIsolationEmptyProfileByteIdentityAndNonCitableSource() async throws {
    let store = try self.store
    let now = Date(timeIntervalSince1970: 1_750_010_000)
    let turn = CoachSegment(
      id: "seg-1",
      meetingId: "m-1",
      seq: 1,
      channel: .system,
      startOffset: 0,
      endOffset: 2,
      text: "Review the Terraform state lock tomorrow and Dana will update the Helm chart.",
      kind: .speech,
      committedAt: now
    )

    let emptyEngine = CoachCardEngine(
      model: ScriptedCoachModel([]),
      style: .meeting,
      goal: "Ship release",
      examples: "",
      persona: "",
      now: { now },
      onCard: { _ in }
    )
    let whitespaceEngine = CoachCardEngine(
      model: ScriptedCoachModel([]),
      style: .meeting,
      goal: "Ship release",
      examples: "",
      persona: "   \n ",
      now: { now },
      onCard: { _ in }
    )
    let emptyCardPrompt = emptyEngine.prompt(for: [turn])
    XCTAssertEqual(emptyCardPrompt, whitespaceEngine.prompt(for: [turn]))
    XCTAssertFalse(emptyCardPrompt.contains("USER_PROFILE"))

    let personaA = CoachPersona(
      role: "Staff SRE",
      stack: "Kubernetes, Terraform",
      responsibilities: "Cluster upgrades",
      goals: "Zero-downtime deploys"
    )
    let conditionedEngine = CoachCardEngine(
      model: ScriptedCoachModel([]),
      style: .meeting,
      goal: "Ship release",
      examples: "",
      persona: personaA.promptSummary,
      now: { now },
      onCard: { _ in }
    )
    let conditionedCardPrompt = conditionedEngine.prompt(for: [turn])
    XCTAssertTrue(conditionedCardPrompt.contains("<<<USER_PROFILE>>>"))
    XCTAssertTrue(conditionedCardPrompt.contains("Role: Staff SRE"))
    XCTAssertTrue(conditionedCardPrompt.contains("Stack: Kubernetes, Terraform"))
    XCTAssertFalse(conditionedCardPrompt.contains("<<<SOURCE id=USER_PROFILE>>>"))

    let evidence = [CoachEvidence(id: turn.id, label: "System audio", text: turn.text)]
    let emptyExtractor = CoachCommitmentExtractor(model: ScriptedCoachModel([]), persona: "")
    let whitespaceExtractor = CoachCommitmentExtractor(model: ScriptedCoachModel([]), persona: "  \n ")
    let emptyExtractPrompt = emptyExtractor.prompt(evidence: evidence, priorCandidates: [], now: now)
    XCTAssertEqual(
      emptyExtractPrompt,
      whitespaceExtractor.prompt(evidence: evidence, priorCandidates: [], now: now)
    )
    XCTAssertFalse(emptyExtractPrompt.contains("USER_PROFILE"))

    let conditionedExtractor = CoachCommitmentExtractor(
      model: ScriptedCoachModel([]),
      persona: personaA.promptSummary
    )
    let conditionedExtractPrompt = conditionedExtractor.prompt(evidence: evidence, priorCandidates: [], now: now)
    XCTAssertTrue(conditionedExtractPrompt.contains("<<<USER_PROFILE>>>"))
    XCTAssertTrue(conditionedExtractPrompt.contains("Role: Staff SRE"))
    XCTAssertFalse(conditionedExtractPrompt.contains("<<<SOURCE id=USER_PROFILE>>>"))

    XCTAssertNil(
      CoachCardEngine.validate(
        CoachCardDraft(kind: "reply", text: "Ask about Terraform state", sourceIds: ["USER_PROFILE"]),
        shown: [turn],
        at: now
      )
    )
    let validatedItems = CoachCommitmentExtractor.validate(
      CoachCommitmentDraft(items: [
        .init(
          evidenceId: "USER_PROFILE",
          quote: "Staff SRE",
          title: "Upgrade cluster",
          owner: "me",
          dueDate: ""
        ),
        .init(
          evidenceId: turn.id,
          quote: "Zero-downtime deploys",
          title: "Deploy goal",
          owner: "me",
          dueDate: ""
        ),
        .init(
          evidenceId: turn.id,
          quote: "Review the Terraform state lock tomorrow",
          title: "Review Terraform state lock",
          owner: "Staff SRE",
          dueDate: "tomorrow"
        ),
        .init(
          evidenceId: turn.id,
          quote: "Dana will update the Helm chart",
          title: "Update Helm chart",
          owner: "Dana",
          dueDate: ""
        ),
      ]),
      against: evidence,
      priorCandidates: [],
      persona: personaA.promptSummary,
      now: now,
      calendar: .current
    )
    XCTAssertEqual(validatedItems.count, 2)
    XCTAssertEqual(validatedItems[0].title, "Review Terraform state lock")
    XCTAssertEqual(validatedItems[0].owner, "", "persona role not present in source text must not assign task owner")
    XCTAssertEqual(validatedItems[1].title, "Update Helm chart")
    XCTAssertEqual(validatedItems[1].owner, "Dana")

    let meeting = try store.createMeeting(
      style: .meeting, goal: "Deploy", examples: "", microphone: true, systemAudio: true, now: now
    )
    let liveSegment = try store.insertSegment(
      meetingId: meeting.id,
      id: "seg-live-1",
      channel: .system,
      start: 0,
      end: 2,
      text: "We should check the Terraform state lock before applying.",
      kind: .speech,
      now: now
    )
    let model = ScriptedCoachModel([
      json(["items": []]),
      json([
        "summary": "Reviewed Terraform state lock.",
        "citations": [liveSegment.id],
        "decisions": [],
        "openQuestions": [],
      ]),
      json(["proposals": []]),
      json(["items": []]),
    ])
    let workspace = CoachWorkspace(store: store, model: model)
    XCTAssertTrue(workspace.setPersona(personaA, now: now))
    let cardEngine = workspace.makeCardEngine(
      style: .meeting, goal: "Deploy", examples: "", model: model, provider: .appleFoundationModels, now: { now },
      onCard: { _ in }
    )

    let personaB = CoachPersona(
      role: "Platform Architect",
      stack: "Argo CD, Eksctl",
      responsibilities: "GitOps rollout",
      goals: "Multi-region failover"
    )
    XCTAssertTrue(workspace.setPersona(personaB, now: now.addingTimeInterval(5)))

    XCTAssertTrue(cardEngine.prompt(for: [liveSegment]).contains("Role: Staff SRE"))
    XCTAssertFalse(cardEngine.prompt(for: [liveSegment]).contains("Platform Architect"))

    let stopTask = try XCTUnwrap(workspace.finishActiveSessionForExtraction(meetingId: meeting.id))
    let stopState = await stopTask.value
    XCTAssertEqual(stopState, .processed)
    let firstPrompts = model.prompts.filter { $0.contains("You find explicit commitments") }
    let stopExtractPrompt = try XCTUnwrap(firstPrompts.first)
    XCTAssertTrue(stopExtractPrompt.contains("Role: Staff SRE"))
    XCTAssertFalse(stopExtractPrompt.contains("Platform Architect"))

    _ = try store.insertSegment(
      meetingId: meeting.id,
      id: "seg-live-2",
      channel: .system,
      start: 2,
      end: 4,
      text: "I will verify the Argo CD rollout tomorrow.",
      kind: .speech,
      now: now.addingTimeInterval(6)
    )
    let retryTask = try XCTUnwrap(workspace.extract(meetingId: meeting.id))
    let retryState = await retryTask.value
    XCTAssertEqual(retryState, .processed)
    let allExtractPrompts = model.prompts.filter { $0.contains("You find explicit commitments") }
    let retryExtractPrompt = try XCTUnwrap(allExtractPrompts.last)
    XCTAssertTrue(retryExtractPrompt.contains("Role: Platform Architect"))
    let chatExtractor = workspace.chatObserver.makeExtractor()
    let chatPrompt = chatExtractor.prompt(
      evidence: [CoachEvidence(id: "c1", label: "Slack: #infra", text: "I will rotate the webhook key today.")],
      priorCandidates: [],
      now: now
    )
    XCTAssertTrue(chatPrompt.contains("Role: Platform Architect"))
  }

  func testPersonaLearningValidationApprovalConflictDismissalAndFailureRecovery() async throws {
    let store = try self.store
    let now = Date(timeIntervalSince1970: 1_750_020_000)

    let emptyMeeting = try store.createMeeting(
      style: .meeting, goal: "Silent check", examples: "", microphone: true, systemAudio: true, now: now
    )
    let emptyLearnerModel = ScriptedCoachModel([])
    let emptyLearner = CoachPersonaLearner(model: emptyLearnerModel)
    let skipped = try await emptyLearner.generate(
      for: emptyMeeting,
      segments: [],
      basePersona: CoachPersona(),
      now: now
    )
    XCTAssertEqual(skipped, [])
    XCTAssertEqual(emptyLearnerModel.callCount, 0, "empty transcript must skip learning inference")

    let otherMeeting = try store.createMeeting(
      style: .meeting, goal: "Other", examples: "", microphone: true, systemAudio: true, now: now
    )
    let otherTurn = try store.insertSegment(
      meetingId: otherMeeting.id,
      id: "seg-other-meeting",
      channel: .system,
      start: 0,
      end: 2,
      text: "We switched our service mesh to Cilium in production.",
      kind: .speech,
      now: now
    )

    let meeting = try store.createMeeting(
      style: .meeting, goal: "Infra retro", examples: "", microphone: true, systemAudio: true, now: now
    )
    let s1 = try store.insertSegment(
      meetingId: meeting.id,
      id: "seg-learn-1",
      channel: .microphone,
      start: 0,
      end: 4,
      text: "We migrated our cluster networking to Cilium and Argo CD, and I will update the runbook today.",
      kind: .speech,
      now: now
    )
    let s2 = try store.insertSegment(
      meetingId: meeting.id,
      id: "seg-learn-2",
      channel: .system,
      start: 5,
      end: 9,
      text: "Our Q3 goal is sub-5-minute Canary rollbacks across all regions.",
      kind: .speech,
      now: now.addingTimeInterval(5)
    )
    let gapTurn = try store.insertSegment(
      meetingId: meeting.id,
      id: "seg-gap",
      channel: .system,
      start: 9,
      end: 10,
      text: "Sub-second failover",
      kind: .gap,
      now: now.addingTimeInterval(6)
    )

    let initialPersona = CoachPersona(
      role: "Senior SRE",
      stack: "Kubernetes, Flannel",
      responsibilities: "Cluster networking",
      goals: "15-minute rollbacks",
      updatedAt: now
    )
    let tooLongProposed = String(repeating: "z", count: CoachPersona.maxFieldCharacters + 1)
    let http = SequencedCoachHTTPClient()
    let workspace = CoachWorkspace(store: store, model: ScriptedCoachModel([]), httpClient: http)
    XCTAssertTrue(workspace.setPersona(initialPersona, now: now))
    workspace.setModelSettings(
      CoachModelSettings(
        provider: .localServer,
        baseURL: "http://127.0.0.1:18095/v1",
        modelName: "pinned-learn-model"
      )
    )
    _ = workspace.makeCardEngine(
      style: .meeting,
      goal: "Infra retro",
      examples: "",
      model: workspace.resolveModel(),
      provider: workspace.modelSettings.provider,
      now: { now },
      onCard: { _ in }
    )
    workspace.setModelSettings(
      CoachModelSettings(
        provider: .localServer,
        baseURL: "http://127.0.0.1:18096/v1",
        modelName: "later-unpinned-model"
      )
    )

    await http.enqueueJSON(
      json([
        "items": [
          [
            "evidenceId": s1.id,
            "quote": "I will update the runbook today.",
            "title": "Update runbook",
            "owner": "me",
            "dueDate": "",
            "duplicateOfId": "",
          ]
        ]
      ])
    )
    await http.enqueueJSON(
      json([
        "summary": "Reviewed Cilium migration and Q3 rollback goals.",
        "citations": [s1.id, s2.id],
        "decisions": [],
        "openQuestions": [],
      ])
    )
    await http.enqueueJSON(
      json([
        "proposals": [
          [
            "field": "unknownField",
            "proposedText": "Ignored unknown field",
            "turnId": s1.id,
            "quote": "We migrated our cluster networking to Cilium and Argo CD",
          ],
          [
            "field": "role",
            "proposedText": tooLongProposed,
            "turnId": s1.id,
            "quote": "We migrated our cluster networking to Cilium and Argo CD",
          ],
          [
            "field": "role",
            "proposedText": "Principal SRE",
            "turnId": s1.id,
            "quote": "This quote does not appear in turn 1",
          ],
          [
            "field": "role",
            "proposedText": "Principal SRE",
            "turnId": otherTurn.id,
            "quote": "We switched our service mesh to Cilium in production.",
          ],
          [
            "field": "role",
            "proposedText": "Principal SRE",
            "turnId": gapTurn.id,
            "quote": "Sub-second failover",
          ],
          [
            "field": "stack",
            "proposedText": "Kubernetes, Cilium, Argo CD",
            "turnId": s1.id,
            "quote": "We migrated our cluster networking to Cilium and Argo CD",
          ],
          [
            "field": "stack",
            "proposedText": "Second stack update in same run must be dropped",
            "turnId": s1.id,
            "quote": "We migrated our cluster networking to Cilium and Argo CD",
          ],
          [
            "field": "goals",
            "proposedText": "Sub-5-minute Canary rollbacks across all regions",
            "turnId": s2.id,
            "quote": "Our Q3 goal is sub-5-minute Canary rollbacks across all regions.",
          ],
          [
            "field": "responsibilities",
            "proposedText": "Cilium service mesh ownership",
            "turnId": s1.id,
            "quote": "We migrated our cluster networking to Cilium and Argo CD",
          ],
        ]
      ])
    )

    let stopTask = try XCTUnwrap(workspace.finishActiveSessionForExtraction(meetingId: meeting.id))
    let stopState = await stopTask.value
    XCTAssertEqual(stopState, .processed)
    let recordedCalls = await http.calls
    XCTAssertEqual(
      recordedCalls.map(\.model),
      ["pinned-learn-model", "pinned-learn-model", "pinned-learn-model"]
    )
    XCTAssertEqual(workspace.persona, initialPersona, "proposals must stay pending until approved")
    XCTAssertEqual(workspace.personaProposals.count, 3)
    let stackProposal = try XCTUnwrap(workspace.personaProposals.first(where: { $0.field == .stack }))
    let goalsProposal = try XCTUnwrap(workspace.personaProposals.first(where: { $0.field == .goals }))
    let respProposal = try XCTUnwrap(workspace.personaProposals.first(where: { $0.field == .responsibilities }))
    XCTAssertEqual(stackProposal.baseValue, "Kubernetes, Flannel")
    XCTAssertEqual(stackProposal.proposedText, "Kubernetes, Cilium, Argo CD")
    XCTAssertEqual(stackProposal.citationReference, CoachCitationReference(meetingId: meeting.id, turnId: s1.id))
    XCTAssertEqual(stackProposal.state, .pending)

    let approveStack = workspace.approvePersonaProposal(stackProposal.id, now: now.addingTimeInterval(10))
    if case .approved(let updatedPersona, let updatedProposal) = approveStack {
      XCTAssertEqual(updatedProposal.state, .approved)
      XCTAssertEqual(updatedPersona.stack, "Kubernetes, Cilium, Argo CD")
      XCTAssertEqual(updatedPersona.role, initialPersona.role)
      XCTAssertEqual(updatedPersona.responsibilities, initialPersona.responsibilities)
      XCTAssertEqual(updatedPersona.goals, initialPersona.goals)
    } else {
      XCTFail("Expected .approved for stack proposal, got \(String(describing: approveStack))")
    }

    let dismissGoals = workspace.dismissPersonaProposal(goalsProposal.id, now: now.addingTimeInterval(11))
    if case .dismissed(let dismissedProposal) = dismissGoals {
      XCTAssertEqual(dismissedProposal.state, .dismissed)
    } else {
      XCTFail("Expected .dismissed for goals proposal, got \(String(describing: dismissGoals))")
    }
    XCTAssertEqual(workspace.persona.goals, "15-minute rollbacks")

    var manualEdit = workspace.persona
    manualEdit.responsibilities = "Manual on-call rotation and incident command"
    XCTAssertTrue(workspace.setPersona(manualEdit, now: now.addingTimeInterval(12)))

    let staleResult = workspace.approvePersonaProposal(respProposal.id, now: now.addingTimeInterval(13))
    if case .conflict(let currentValue, let conflictedProposal) = staleResult {
      XCTAssertEqual(currentValue, "Manual on-call rotation and incident command")
      XCTAssertEqual(conflictedProposal.id, respProposal.id)
    } else {
      XCTFail("Expected .conflict for stale responsibilities proposal, got \(String(describing: staleResult))")
    }
    XCTAssertNotNil(workspace.personaConflictsByProposalId[respProposal.id])
    XCTAssertEqual(
      workspace.persona.responsibilities,
      "Manual on-call rotation and incident command",
      "stale proposal approval must never overwrite manual edits"
    )
    XCTAssertEqual(
      try store.persona().responsibilities,
      "Manual on-call rotation and incident command"
    )

    try? opened?.close()
    opened = try CoachStore(directory: directory)
    let relaunched = CoachWorkspace(store: try self.store, model: ScriptedCoachModel([]))
    XCTAssertEqual(relaunched.persona.stack, "Kubernetes, Cilium, Argo CD")
    XCTAssertEqual(relaunched.persona.goals, "15-minute rollbacks")
    XCTAssertEqual(relaunched.persona.responsibilities, "Manual on-call rotation and incident command")
    let persistedProposals = try self.store.proposals()
    XCTAssertEqual(
      persistedProposals.first(where: { $0.id == stackProposal.id })?.state,
      .approved
    )
    XCTAssertEqual(
      persistedProposals.first(where: { $0.id == goalsProposal.id })?.state,
      .dismissed
    )
    XCTAssertEqual(
      persistedProposals.first(where: { $0.id == respProposal.id })?.state,
      .pending
    )

    let m2 = try self.store.createMeeting(
      style: .meeting, goal: "Failure check", examples: "", microphone: true, systemAudio: true, now: now
    )
    let m2Turn = try self.store.insertSegment(
      meetingId: m2.id,
      id: "seg-fail-1",
      channel: .microphone,
      start: 0,
      end: 3,
      text: "I will audit the IAM roles tomorrow.",
      kind: .speech,
      now: now
    )
    let failHTTP = SequencedCoachHTTPClient()
    let failWorkspace = CoachWorkspace(store: try self.store, model: ScriptedCoachModel([]), httpClient: failHTTP)
    failWorkspace.setModelSettings(
      CoachModelSettings(
        provider: .localServer,
        baseURL: "http://127.0.0.1:18097/v1",
        modelName: "fail-learn-model"
      )
    )
    await failHTTP.enqueueJSON(
      json([
        "items": [
          [
            "evidenceId": m2Turn.id,
            "quote": "I will audit the IAM roles tomorrow.",
            "title": "Audit IAM roles",
            "owner": "me",
            "dueDate": "",
            "duplicateOfId": "",
          ]
        ]
      ])
    )
    await failHTTP.enqueueJSON(
      json([
        "summary": "Agreed to audit IAM roles tomorrow.",
        "citations": [m2Turn.id],
        "decisions": [],
        "openQuestions": [],
      ])
    )
    await failHTTP.enqueueError(URLError(.cannotConnectToHost))
    let personaBeforeFailure = failWorkspace.persona
    let failStop = try XCTUnwrap(failWorkspace.finishActiveSessionForExtraction(meetingId: m2.id))
    let failStopState = await failStop.value
    XCTAssertEqual(failStopState, .processed)
    XCTAssertEqual(failWorkspace.persona, personaBeforeFailure)
    XCTAssertTrue(failWorkspace.pending.map(\.title).contains("Audit IAM roles"))
    XCTAssertEqual(failWorkspace.recap(for: m2.id)?.summary, "Agreed to audit IAM roles tomorrow.")
    XCTAssertEqual(failWorkspace.notice, "Could not reach the local model server on this Mac.")
    XCTAssertEqual(
      try self.store.proposals().filter { $0.meetingId == m2.id },
      [],
      "provider failure during learning must write no proposals and preserve existing outputs"
    )
  }

  func testPersonaDeletionSourceRemovedTombstoneReusedTurnIdEraseFencingAndMigration() async throws {
    let now = Date(timeIntervalSince1970: 1_750_030_000)
    let migratedDirectory = directory.deletingLastPathComponent()
      .appendingPathComponent("MigratedPrivate", isDirectory: true)

    var v3Store: CoachStore? = try CoachStore(directory: migratedDirectory, upToMigration: "v3")
    let preV4Meeting = try XCTUnwrap(
      v3Store?.createMeeting(
        style: .meeting, goal: "Legacy v3", examples: "", microphone: true, systemAudio: true, now: now
      )
    )
    let preV4Turn = try XCTUnwrap(
      v3Store?.insertSegment(
        meetingId: preV4Meeting.id,
        id: "seg-v3",
        channel: .microphone,
        start: 0,
        end: 3,
        text: "I will rotate the vault root token tomorrow.",
        kind: .speech,
        now: now
      )
    )
    let preV4Task = try XCTUnwrap(
      v3Store?.createTask(title: "Rotate vault token", owner: "me", dueDate: nil, now: now)
    )
    _ = try v3Store?.saveRecap(
      meetingId: preV4Meeting.id,
      summary: "Agreed to rotate vault root token.",
      citations: [preV4Turn.id],
      decisions: [],
      openQuestions: [],
      now: now
    )
    try v3Store?.close()
    v3Store = nil

    let migratedStore = try CoachStore(directory: migratedDirectory)
    defer { try? migratedStore.close() }
    XCTAssertEqual(try migratedStore.meetings().map(\.id), [preV4Meeting.id])
    XCTAssertEqual(try migratedStore.tasks().map(\.id), [preV4Task.id])
    XCTAssertEqual(try migratedStore.recap(meetingId: preV4Meeting.id)?.summary, "Agreed to rotate vault root token.")
    XCTAssertTrue(try migratedStore.persona().isEmpty)
    XCTAssertEqual(try migratedStore.proposals(), [])

    let store = try self.store
    let http = SequencedCoachHTTPClient()
    let workspace = CoachWorkspace(store: store, model: ScriptedCoachModel([]), httpClient: http)
    workspace.setModelSettings(
      CoachModelSettings(
        provider: .localServer,
        baseURL: "http://127.0.0.1:18098/v1",
        modelName: "privacy-model"
      )
    )
    let m1 = try store.createMeeting(
      style: .meeting, goal: "Privacy m1", examples: "", microphone: true, systemAudio: true, now: now
    )
    let sharedTurnId = "shared-turn-id"
    _ = try store.insertSegment(
      meetingId: m1.id,
      id: sharedTurnId,
      channel: .microphone,
      start: 0,
      end: 4,
      text: "I am Lead Platform SRE running Terraform and aiming for zero-downtime upgrades.",
      kind: .speech,
      now: now
    )

    await http.enqueueJSON(json(["items": []]))
    await http.enqueueJSON(
      json([
        "summary": "Discussed platform SRE role and upgrade goals.",
        "citations": [sharedTurnId],
        "decisions": [],
        "openQuestions": [],
      ])
    )
    await http.enqueueJSON(
      json([
        "proposals": [
          [
            "field": "role",
            "proposedText": "Lead Platform SRE",
            "turnId": sharedTurnId,
            "quote": "I am Lead Platform SRE",
          ],
          [
            "field": "stack",
            "proposedText": "Terraform",
            "turnId": sharedTurnId,
            "quote": "running Terraform",
          ],
          [
            "field": "goals",
            "proposedText": "Zero-downtime upgrades",
            "turnId": sharedTurnId,
            "quote": "aiming for zero-downtime upgrades",
          ],
        ]
      ])
    )
    let stopM1 = try XCTUnwrap(workspace.finishActiveSessionForExtraction(meetingId: m1.id))
    let stopM1State = await stopM1.value
    XCTAssertEqual(stopM1State, .processed)

    let roleProposal = try XCTUnwrap(workspace.personaProposals.first(where: { $0.field == .role }))
    let stackProposal = try XCTUnwrap(workspace.personaProposals.first(where: { $0.field == .stack }))
    let goalsProposal = try XCTUnwrap(workspace.personaProposals.first(where: { $0.field == .goals }))

    if case .approved = workspace.approvePersonaProposal(roleProposal.id, now: now.addingTimeInterval(1)) {
    } else {
      XCTFail("Expected first role approval to succeed")
    }
    if case .noOp = workspace.approvePersonaProposal(roleProposal.id, now: now.addingTimeInterval(2)) {
    } else {
      XCTFail("Expected repeated approval to be a no-op")
    }
    if case .noOp = workspace.dismissPersonaProposal(roleProposal.id, now: now.addingTimeInterval(3)) {
    } else {
      XCTFail("Expected dismissing an already-approved proposal to be a no-op")
    }
    if case .dismissed = workspace.dismissPersonaProposal(stackProposal.id, now: now.addingTimeInterval(4)) {
    } else {
      XCTFail("Expected stack dismissal to succeed")
    }
    if case .noOp = workspace.dismissPersonaProposal(stackProposal.id, now: now.addingTimeInterval(5)) {
    } else {
      XCTFail("Expected repeated dismissal to be a no-op")
    }
    if case .noOp = workspace.approvePersonaProposal(stackProposal.id, now: now.addingTimeInterval(6)) {
    } else {
      XCTFail("Expected approving an already-dismissed proposal to be a no-op")
    }
    XCTAssertEqual(workspace.persona.role, "Lead Platform SRE")
    XCTAssertEqual(workspace.persona.stack, "")

    let m2 = try store.createMeeting(
      style: .meeting, goal: "Reused turn id meeting", examples: "", microphone: true, systemAudio: true, now: now
    )
    _ = try store.insertSegment(
      meetingId: m2.id,
      id: "other-turn-id",
      channel: .microphone,
      start: 0,
      end: 4,
      text: "I am Lead Platform SRE running Terraform and aiming for zero-downtime upgrades.",
      kind: .speech,
      now: now.addingTimeInterval(10)
    )

    workspace.deleteMeeting(m1)
    _ = try store.insertSegment(
      meetingId: m2.id,
      id: sharedTurnId,
      channel: .microphone,
      start: 5,
      end: 9,
      text: "I am Lead Platform SRE running Terraform and aiming for zero-downtime upgrades.",
      kind: .speech,
      now: now.addingTimeInterval(11)
    )
    workspace.reload()
    XCTAssertEqual(
      workspace.persona.role, "Lead Platform SRE", "approved profile values remain user-owned after source deletion")

    let tombstones = try store.proposals().filter { $0.meetingId == m1.id }
    XCTAssertEqual(tombstones.count, 3)
    for tombstone in tombstones {
      XCTAssertEqual(tombstone.state, .sourceRemoved)
      XCTAssertEqual(tombstone.baseValue, "")
      XCTAssertEqual(tombstone.proposedText, "")
      XCTAssertEqual(tombstone.quote, "")
      XCTAssertEqual(workspace.resolveCitation(tombstone.citationReference), .removed)
      XCTAssertEqual(workspace.citationLabel(tombstone.citationReference), "Source removed")
      XCTAssertFalse(workspace.navigateToCitation(tombstone.citationReference))
    }
    XCTAssertEqual(
      workspace.resolveCitation(CoachCitationReference(meetingId: nil, turnId: sharedTurnId)),
      .removed,
      "bare turn id without meetingId must never resolve to a live meeting reusing that turn id"
    )
    if case .sourceRemoved = workspace.approvePersonaProposal(goalsProposal.id, now: now.addingTimeInterval(15)) {
    } else {
      XCTFail("Approving a proposal from a deleted meeting must return .sourceRemoved")
    }
    XCTAssertEqual(workspace.persona.goals, "")

    let mRaceDelete = try store.createMeeting(
      style: .meeting, goal: "Race delete", examples: "", microphone: true, systemAudio: true, now: now
    )
    let raceDeleteTurn = try store.insertSegment(
      meetingId: mRaceDelete.id,
      id: "seg-race-delete",
      channel: .microphone,
      start: 0,
      end: 3,
      text: "Our stack now includes Crossplane.",
      kind: .speech,
      now: now
    )
    await http.enqueueJSON(json(["items": []]))
    await http.enqueueJSON(
      json([
        "summary": "Crossplane discussion.",
        "citations": [raceDeleteTurn.id],
        "decisions": [],
        "openQuestions": [],
      ])
    )
    await http.enqueueJSON(
      json([
        "proposals": [
          [
            "field": "stack",
            "proposedText": "Crossplane",
            "turnId": raceDeleteTurn.id,
            "quote": "Our stack now includes Crossplane.",
          ]
        ]
      ]),
      onCall: { @MainActor in
        workspace.deleteMeeting(mRaceDelete)
      }
    )
    let raceDeleteStop = try XCTUnwrap(workspace.finishActiveSessionForExtraction(meetingId: mRaceDelete.id))
    _ = await raceDeleteStop.value
    XCTAssertEqual(
      try store.proposals().filter { $0.meetingId == mRaceDelete.id },
      [],
      "late learning response after meeting deletion must not persist proposals"
    )
    XCTAssertNil(workspace.notice)

    let mRaceErase = try store.createMeeting(
      style: .meeting, goal: "Race erase", examples: "", microphone: true, systemAudio: true, now: now
    )
    let raceEraseTurn = try store.insertSegment(
      meetingId: mRaceErase.id,
      id: "seg-race-erase",
      channel: .microphone,
      start: 0,
      end: 3,
      text: "Our goal is 99.99% availability.",
      kind: .speech,
      now: now
    )
    await http.enqueueJSON(json(["items": []]))
    await http.enqueueJSON(
      json([
        "summary": "Availability goal discussion.",
        "citations": [raceEraseTurn.id],
        "decisions": [],
        "openQuestions": [],
      ])
    )
    await http.enqueueJSON(
      json([
        "proposals": [
          [
            "field": "goals",
            "proposedText": "99.99% availability",
            "turnId": raceEraseTurn.id,
            "quote": "Our goal is 99.99% availability.",
          ]
        ]
      ]),
      onCall: { @MainActor in
        await workspace.eraseEverything()
      }
    )
    let raceEraseStop = try XCTUnwrap(workspace.finishActiveSessionForExtraction(meetingId: mRaceErase.id))
    _ = await raceEraseStop.value
    XCTAssertFalse(FileManager.default.fileExists(atPath: directory.path))
    XCTAssertTrue(workspace.persona.isEmpty)
    XCTAssertTrue(workspace.personaDraft.isEmpty)
    XCTAssertEqual(workspace.personaProposals, [])
    XCTAssertNil(workspace.notice)

    opened = try CoachStore(directory: directory)
    let freshAfterErase = CoachWorkspace(store: try self.store, model: ScriptedCoachModel([]))
    XCTAssertTrue(freshAfterErase.persona.isEmpty)
    XCTAssertEqual(freshAfterErase.personaProposals, [])
  }
}
