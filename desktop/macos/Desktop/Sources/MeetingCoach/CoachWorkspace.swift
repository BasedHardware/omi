import AppKit
import Foundation

// Owns the private coach's UI state and wires sessions, extraction, chat and sharing together.
// Nothing here leaves the device unless the user presses a share action.

enum CoachSpeechStatus: Equatable {
  case missing
  case preparing
  case ready
  case failed(String)
}

enum CoachSessionStatus: Equatable {
  case idle
  case starting
  case live(CoachCapturePhase)
  case finishing
}

enum CoachShareState: Equatable {
  case idle
  case connecting
  case signedOut
  case signingIn
  case signedIn(email: String?)
  case asking(partial: String)
  case answered(String)
  case failed(String)
}

/// Main-actor owner of the private workspace: one store, at most one live session, and
/// the on-device model. Views read published snapshots; every write goes through here.
@MainActor
final class CoachWorkspace: ObservableObject {
  // shortcut: English only (Parakeet v2); add a language picker when another language is needed.
  static let language = STTLanguageCapability.Selection.english

  let store: CoachStore
  @Published private(set) var meetings: [CoachMeeting] = []
  @Published private(set) var pending: [CoachCandidate] = []
  @Published private(set) var tasks: [CoachTask] = []
  @Published private(set) var chat: [CoachChatMessage] = []
  @Published private(set) var speech: CoachSpeechStatus = .missing
  @Published private(set) var session: CoachSessionStatus = .idle
  @Published private(set) var activeMeetingId: String?
  @Published private(set) var liveTurns: [CoachSegment] = []
  @Published private(set) var extracting: Set<String> = []
  @Published private(set) var agentBusy = false
  @Published var proposal: CoachTaskChangeProposal?
  @Published var notice: String?
  @Published var undoTask: CoachTask?
  @Published private(set) var share: CoachShareState = .idle
  @Published private(set) var interruptedCount = 0

  let chatObserver: CoachChatWindowObserver
  private let model: any CoachModel
  private let speechModels: CoachSpeechModels
  private let cards = CoachCardPanel()
  private var capture: CoachCaptureSession?
  private var coach: CoachCardEngine?
  private let codex = CoachCodexClient()
  private var loginId: String?

  init(store: CoachStore, model: any CoachModel = AFMCoachModel()) {
    self.store = store
    self.model = model
    self.speechModels = CoachSpeechModels(root: store.directory.appendingPathComponent("SpeechModels"))
    self.chatObserver = CoachChatWindowObserver(store: store, extractor: CoachCommitmentExtractor(model: model))
    chatObserver.onProposals = { [weak self] in self?.reload() }
    interruptedCount = (try? store.markActiveMeetingsInterrupted()) ?? 0
    speech = speechModels.isPrepared(Self.language) ? .ready : .missing
    reload()
  }

  func reload() {
    do {
      meetings = try store.meetings()
      pending = try store.candidates(state: .pending)
      tasks = try store.tasks()
      chat = try store.chatMessages()
    } catch {
      notice = "Could not read the private workspace."
    }
  }

  private func attempt(_ failure: String, _ body: () throws -> Void) {
    do {
      try body()
    } catch {
      notice = failure
    }
    reload()
  }

  // MARK: - Speech model

  func prepareSpeechModel() {
    guard speech != .preparing else { return }
    speech = .preparing
    let models = speechModels
    Task {
      do {
        try await models.prepare(Self.language)
        speech = models.isPrepared(Self.language) ? .ready : .failed("The download did not complete.")
      } catch {
        speech = .failed("The speech model could not be downloaded.")
      }
    }
  }

  // MARK: - Sessions

  func startSession(style: CoachSessionStyle, goal: String, examples: String, microphone: Bool, systemAudio: Bool) {
    guard session == .idle else { return }
    guard speech == .ready else {
      notice = "Prepare the speech model first."
      return
    }
    session = .starting
    Task { [weak self] in
      guard let self else { return }
      do {
        let transcriber = try await speechModels.transcriber(for: Self.language)
        let meeting = try store.createMeeting(
          style: style, goal: goal, examples: examples, microphone: microphone, systemAudio: systemAudio)
        let coach = CoachCardEngine(model: model, style: style, goal: goal, examples: examples) { [weak self] card in
          self?.cards.show(card)
        }
        let capture = CoachCaptureSession(
          meeting: meeting, store: store, language: Self.language, transcriber: transcriber
        ) { [weak self] segment in
          self?.liveTurns.append(segment)
          self?.coach?.ingest(segment)
        }
        capture.onPhaseChange = { [weak self] phase in
          guard let self, self.capture === capture else { return }
          if phase != .stopped { self.session = .live(phase) }
          if case .paused = phase { self.coach?.halt() }
        }
        self.coach = coach
        self.capture = capture
        activeMeetingId = meeting.id
        liveTurns = []
        reload()
        try await capture.start()
      } catch {
        await capture?.stop()
        if let id = activeMeetingId { try? store.endMeeting(id: id) }
        clearSession()
        notice = (error as? LocalizedError)?.errorDescription ?? "The session could not start."
      }
    }
  }

  func pauseSession() {
    Task { await capture?.pause(.user) }
  }

  func resumeSession() {
    Task {
      do {
        coach?.resume()
        try await capture?.resume()
      } catch {
        notice = (error as? LocalizedError)?.errorDescription ?? "Audio could not resume."
      }
    }
  }

  func stopSession() {
    guard let capture, session != .finishing else { return }
    session = .finishing
    coach?.halt()
    cards.hide()
    Task {
      await capture.stop()
      if let failure = capture.recorder.failure {
        notice = "Some turns could not be saved: \(failure.localizedDescription)"
      }
      let meetingId = capture.meeting.id
      try? store.endMeeting(id: meetingId)
      clearSession()
      reload()
      extract(meetingId: meetingId)
    }
  }

  private func clearSession() {
    capture = nil
    coach = nil
    activeMeetingId = nil
    session = .idle
  }

  // MARK: - Review

  func extract(meetingId: String) {
    guard !extracting.contains(meetingId) else { return }
    extracting.insert(meetingId)
    let run = CoachMeetingExtraction(store: store, extractor: CoachCommitmentExtractor(model: model))
    Task {
      _ = await run.run(meetingId: meetingId)
      extracting.remove(meetingId)
      reload()
    }
  }

  func accept(_ candidate: CoachCandidate, title: String, owner: String, dueDate: String?) {
    attempt("Could not add the task.") {
      try store.accept(candidateId: candidate.id, title: title, owner: owner, dueDate: dueDate)
    }
  }

  func link(_ candidate: CoachCandidate, to task: CoachTask) {
    attempt("Could not link the task.") { try store.link(candidateId: candidate.id, toTask: task.id) }
  }

  func dismiss(_ candidate: CoachCandidate) {
    attempt("Could not dismiss the proposal.") { try store.dismiss(candidateId: candidate.id) }
  }

  func similarTasks(to candidate: CoachCandidate) -> [CoachTask] {
    tasks.filter { $0.completedAt == nil && CoachText.similarity($0.title, candidate.title) >= 0.5 }
  }

  // MARK: - Tasks

  func createTask(title: String, dueDate: String?) {
    attempt("Could not add the task.") { _ = try store.createTask(title: title, owner: "me", dueDate: dueDate) }
  }

  func setCompleted(_ task: CoachTask, _ completed: Bool) {
    update(task) { $0.completedAt = completed ? Date() : nil }
  }

  func update(_ task: CoachTask, _ change: @escaping (inout CoachTask) -> Void) {
    attempt("Could not update the task.") {
      if case .stale = try store.updateTask(id: task.id, expectedRevision: task.revision, change) {
        notice = "That task changed elsewhere. Showing the latest version."
      }
    }
  }

  func delete(_ task: CoachTask) {
    attempt("Could not delete the task.") { undoTask = try store.deleteTask(id: task.id) }
  }

  func undoDelete() {
    guard let task = undoTask else { return }
    undoTask = nil
    attempt("Could not restore the task.") { try store.restoreTask(task) }
  }

  // MARK: - Meetings

  func segments(for meetingId: String) -> [CoachSegment] {
    (try? store.segments(meetingId: meetingId)) ?? []
  }

  func deleteMeeting(_ meeting: CoachMeeting) {
    guard meeting.id != activeMeetingId else { return }
    attempt("Could not delete the session.") { try store.deleteMeeting(id: meeting.id) }
  }

  /// Stops everything, removes the whole private directory, and quits so no
  /// component keeps a handle to the erased store.
  func eraseEverything() async {
    if capture != nil { await capture?.stop() }
    clearSession()
    chatObserver.stop()
    // The ChatGPT login lives in the helper's sandbox container; logging out deletes it.
    if (try? await codex.start()) != nil { try? await codex.logout() }
    await codex.stop()
    cards.hide()
    do {
      try store.close()
      try CoachStore.erase(directory: store.directory)
      NSApp.terminate(nil)
    } catch {
      notice = "Erase did not finish. Quit and erase again."
    }
  }

  // MARK: - Local chat

  func ask(_ question: String) {
    let trimmed = question.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty, !agentBusy else { return }
    agentBusy = true
    let history = chat
    attempt("Could not save the message.") { try store.appendChatMessage(role: .user, text: trimmed) }
    let agent = CoachLocalAgent(model: model, store: store)
    Task {
      do {
        let reply = try await agent.respond(to: trimmed, history: history)
        proposal = reply.proposal
        attempt("Could not save the answer.") {
          try store.appendChatMessage(role: .assistant, text: reply.text, citations: reply.citations)
        }
      } catch {
        notice = "Apple Intelligence could not answer on this Mac."
      }
      agentBusy = false
    }
  }

  func confirmProposal() {
    guard let proposal else { return }
    self.proposal = nil
    attempt("Could not change the task.") {
      let result = try store.updateTask(id: proposal.taskId, expectedRevision: proposal.expectedRevision) {
        proposal.apply(to: &$0, now: Date())
      }
      switch result {
      case .applied: break
      case .stale: notice = "The task changed after the suggestion. Nothing was changed."
      case .missing: notice = "That task no longer exists."
      }
    }
  }

  func clearChat() {
    attempt("Could not clear the chat.") { try store.clearChat() }
  }

  func citationLabel(_ id: String) -> String {
    if let task = tasks.first(where: { $0.id == id }) { return "Task: \(task.title)" }
    if let hit = try? store.evidence(id: id) { return "\(hit.label): \(hit.text)" }
    return "Source removed"
  }

  // MARK: - Cloud sharing

  func connectChatGPT() {
    share = .connecting
    Task {
      do {
        let account = try await codex.start()
        share = account.map { .signedIn(email: $0.email) } ?? .signedOut
      } catch {
        share = .failed((error as? LocalizedError)?.errorDescription ?? "Codex could not start.")
      }
    }
  }

  func signInChatGPT() {
    share = .signingIn
    Task {
      do {
        let login = try await codex.startLogin()
        loginId = login.loginId
        NSWorkspace.shared.open(login.url)
        try await codex.waitForLogin(login.loginId)
        loginId = nil
        let account = try await codex.account()
        share = account.map { .signedIn(email: $0.email) } ?? .signedOut
      } catch {
        loginId = nil
        share = .failed((error as? LocalizedError)?.errorDescription ?? "Sign-in did not finish.")
      }
    }
  }

  func cancelSignIn() {
    guard let loginId else { return }
    Task { await codex.cancelLogin(loginId) }
  }

  func signOutChatGPT() {
    Task {
      try? await codex.logout()
      await codex.stop()
      share = .idle
    }
  }

  func askChatGPT(_ text: String) {
    share = .asking(partial: "")
    Task { [weak self] in
      guard let self else { return }
      do {
        let answer = try await codex.ask(text) { [weak self] partial in
          Task { @MainActor in
            if case .asking = self?.share { self?.share = .asking(partial: partial) }
          }
        }
        share = .answered(answer)
      } catch is CancellationError {
        share = .answered("Stopped.")
      } catch {
        share = .failed((error as? LocalizedError)?.errorDescription ?? "ChatGPT did not answer.")
      }
    }
  }

  func stopChatGPT() {
    Task { await codex.interrupt() }
  }

  func resetShare() {
    Task {
      let account = try? await codex.account()
      share = account.map { .signedIn(email: $0.email) } ?? .idle
    }
  }
}
