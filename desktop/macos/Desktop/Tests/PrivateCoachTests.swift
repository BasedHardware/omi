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

  func testDismissedChatProposalNeverReturnsAndKeepsNoText() throws {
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
    XCTAssertEqual(dismissed.map(\.quote), [""])
    XCTAssertEqual(dismissed.map(\.title), [""])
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
}

final class PrivateCoachValidationTests: XCTestCase {
  func testExtractorDropsInventedQuotesAndUnknownSources() {
    let evidence = [CoachEvidence(id: "e1", label: "Microphone", text: "I'll send the contract by Monday.")]
    let draft = CoachCommitmentDraft(items: [
      .init(evidenceId: "e1", quote: "send the contract", title: "Send contract", owner: "me", dueDate: "2027-03-01"),
      .init(evidenceId: "e1", quote: "sign the lease", title: "Sign lease", owner: "me", dueDate: ""),
      .init(evidenceId: "e9", quote: "send the contract", title: "Ghost", owner: "me", dueDate: ""),
      .init(evidenceId: "e1", quote: "Send the contract", title: "Duplicate", owner: "me", dueDate: "2027-02-30"),
    ])

    let proposals = CoachCommitmentExtractor.validate(
      draft, evidence: evidence, calendar: Calendar(identifier: .gregorian))

    XCTAssertEqual(
      proposals,
      [
        CoachProposal(
          evidenceId: "e1", quote: "send the contract", title: "Send contract", owner: "me", dueDate: "2027-03-01")
      ])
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
