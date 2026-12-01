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
enum CoachTab: String, CaseIterable, Equatable, Sendable {
  case session
  case review
  case tasks
  case chat
  case share
  case settings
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
  @Published private(set) var allCandidatesById: [String: CoachCandidate] = [:]
  @Published private(set) var tasks: [CoachTask] = []
  @Published private(set) var taskSourcesById: [String: [CoachTaskSource]] = [:]
  @Published var selectedPendingIds: Set<String> = []
  @Published var candidateDrafts: [String: CoachCandidateDraft] = [:]
  @Published private(set) var chat: [CoachChatMessage] = []
  @Published private(set) var speech: CoachSpeechStatus = .missing
  @Published private(set) var session: CoachSessionStatus = .idle
  @Published private(set) var activeMeetingId: String?
  @Published private(set) var liveTurns: [CoachSegment] = []
  @Published private(set) var recapsByMeetingId: [String: CoachRecap] = [:]
  @Published private(set) var extracting: Set<String> = []
  @Published private(set) var recapping: Set<String> = []
  @Published var selectedTab: CoachTab = .session
  @Published var expandedMeetingId: String?
  @Published private(set) var highlightedCitation: CoachCitationTarget?
  @Published private(set) var citationNavigationGeneration = 0
  @Published private(set) var agentBusy = false
  @Published var proposal: CoachTaskChangeProposal?
  @Published var notice: String?
  @Published var undoTask: CoachTask?
  @Published private(set) var share: CoachShareState = .idle
  @Published private(set) var interruptedCount = 0
  @Published private(set) var modelSettings: CoachModelSettings
  @Published private(set) var persona: CoachPersona = CoachPersona()
  @Published var personaDraft: CoachPersona = CoachPersona()
  @Published private(set) var personaValidationError: String?
  @Published private(set) var personaProposals: [CoachPersonaProposal] = []
  @Published private(set) var personaConflictsByProposalId: [String: String] = [:]
  let chatObserver: CoachChatWindowObserver
  private let onDeviceModel: any CoachModel
  private let httpClient: any LocalInferenceHTTPClient
  private let speechModels: CoachSpeechModels
  private let cards = CoachCardPanel()
  private var capture: CoachCaptureSession?
  private var coach: CoachCardEngine?
  private(set) var activeSessionModel: (any CoachModel)?
  private(set) var activeSessionProvider: CoachModelProvider?
  private(set) var activeSessionPersona: String?
  private var recapGeneration: [String: Int] = [:]
  private var recapTasks: [String: Task<CoachRecap?, Never>] = [:]
  private var learningGeneration: [String: Int] = [:]
  private var learningTasks: [String: Task<[CoachPersonaProposal], Never>] = [:]
  private var stopTasks: [String: Task<CoachExtractionState, Never>] = [:]
  private var workspaceEpoch = 0
  private var isStoreClosed = false
  private let codex = CoachCodexClient()
  private var loginId: String?

  init(
    store: CoachStore,
    model: any CoachModel = AFMCoachModel(),
    httpClient: any LocalInferenceHTTPClient = URLSessionLocalInferenceHTTPClient()
  ) {
    self.store = store
    self.onDeviceModel = model
    self.httpClient = httpClient
    let loadedSettings = CoachModelSettings.load(from: store.directory)
    self.modelSettings = loadedSettings
    self.speechModels = CoachSpeechModels(root: store.directory.appendingPathComponent("SpeechModels"))
    let initialModel: any CoachModel =
      switch loadedSettings.provider {
      case .appleFoundationModels: model
      case .localServer:
        LocalServerCoachModel(
          baseURL: loadedSettings.baseURL, modelName: loadedSettings.modelName, httpClient: httpClient)
      }
    let initialPersona = (try? store.persona()) ?? CoachPersona()
    let initialPersonaSummary = initialPersona.promptSummary
    self.chatObserver = CoachChatWindowObserver(
      store: store,
      extractor: CoachCommitmentExtractor(model: initialModel, persona: initialPersonaSummary)
    )
    chatObserver.makeExtractor = { [weak self] in
      CoachCommitmentExtractor(
        model: self?.resolveModel() ?? initialModel,
        persona: self?.persona.promptSummary ?? initialPersonaSummary
      )
    }
    chatObserver.onProposals = { [weak self] in self?.reload() }
    interruptedCount = (try? store.markActiveMeetingsInterrupted()) ?? 0
    persona = initialPersona
    personaDraft = initialPersona
    personaProposals = (try? store.proposals()) ?? []
    speech = speechModels.isPrepared(Self.language) ? .ready : .missing
    reload()
    expandedMeetingId = meetings.first(where: { $0.id != activeMeetingId })?.id
  }

  // MARK: - Model selection

  func resolveModel(for settings: CoachModelSettings? = nil) -> any CoachModel {
    let active = settings ?? modelSettings
    switch active.provider {
    case .appleFoundationModels:
      return onDeviceModel
    case .localServer:
      return LocalServerCoachModel(
        baseURL: active.baseURL, modelName: active.modelName, httpClient: httpClient)
    }
  }

  func setModelSettings(_ settings: CoachModelSettings) {
    modelSettings = settings
    do {
      try settings.save(to: store.directory)
    } catch {
      notice = "Could not save model settings."
    }
  }

  func setModelProvider(_ provider: CoachModelProvider) {
    var updated = modelSettings
    updated.provider = provider
    setModelSettings(updated)
  }

  func setLoopbackBaseURL(_ baseURL: String) {
    var updated = modelSettings
    updated.baseURL = baseURL
    setModelSettings(updated)
  }

  func setLoopbackModelName(_ modelName: String) {
    var updated = modelSettings
    updated.modelName = modelName
    setModelSettings(updated)
  }

  // MARK: - Persona

  @discardableResult
  func savePersona(now: Date = Date()) -> Bool {
    if let validationError = personaDraft.validationError {
      personaValidationError = validationError
      notice = validationError
      return false
    }
    do {
      let saved = try store.savePersona(personaDraft, now: now)
      persona = saved
      personaDraft = saved
      personaValidationError = nil
      if notice == "Could not save your profile." || (notice?.hasPrefix("Each profile field can be at most") == true) {
        notice = nil
      }
      return true
    } catch {
      let message = "Could not save your profile."
      personaValidationError = message
      notice = message
      return false
    }
  }

  @discardableResult
  func setPersona(_ updated: CoachPersona, now: Date = Date()) -> Bool {
    personaDraft = updated
    return savePersona(now: now)
  }

  @discardableResult
  func approvePersonaProposal(_ id: String, now: Date = Date()) -> CoachPersonaApprovalResult? {
    guard !isStoreClosed else { return nil }
    do {
      let result = try store.updateProposal(id: id, state: .approved, now: now)
      switch result {
      case .approved(let updatedPersona, let proposal):
        personaConflictsByProposalId[id] = nil
        persona = updatedPersona
        personaDraft[proposal.field] = updatedPersona[proposal.field]
      case .conflict(let currentValue, let proposal):
        let displayValue = currentValue.isEmpty ? "Empty" : currentValue
        let message =
          "Conflict: \(proposal.field.title) changed since this proposal was generated (currently \"\(displayValue)\"). Your current value was kept."
        personaConflictsByProposalId[id] = message
        notice = message
      case .dismissed, .sourceRemoved, .noOp, .missing:
        personaConflictsByProposalId[id] = nil
      }
      reload()
      return result
    } catch {
      notice = "Could not update the profile proposal."
      return nil
    }
  }

  @discardableResult
  func dismissPersonaProposal(_ id: String, now: Date = Date()) -> CoachPersonaApprovalResult? {
    guard !isStoreClosed else { return nil }
    do {
      let result = try store.updateProposal(id: id, state: .dismissed, now: now)
      personaConflictsByProposalId[id] = nil
      reload()
      return result
    } catch {
      notice = "Could not dismiss the profile proposal."
      return nil
    }
  }

  func reload() {
    guard !isStoreClosed else { return }
    do {
      meetings = try store.meetings()
      let allRecaps = try store.recaps()
      recapsByMeetingId = Dictionary(lastWriteWins: allRecaps.map { ($0.meetingId, $0) })
      let nextPending = try store.candidates(state: .pending)
      pending = nextPending
      let allCandidates = try store.allCandidates()
      allCandidatesById = Dictionary(lastWriteWins: allCandidates.map { ($0.id, $0) })
      tasks = try store.tasks()
      taskSourcesById = try store.allTaskSources()
      chat = try store.chatMessages()
      let pendingIds = Set(nextPending.map(\.id))
      let savedPersona = try store.persona()
      if personaDraft == persona {
        personaDraft = savedPersona
      }
      persona = savedPersona
      personaProposals = try store.proposals()
      selectedPendingIds = selectedPendingIds.intersection(pendingIds)
      candidateDrafts = candidateDrafts.filter { pendingIds.contains($0.key) }
      if let current = expandedMeetingId,
        !meetings.contains(where: { $0.id == current && $0.id != activeMeetingId })
      {
        expandedMeetingId = meetings.first(where: { $0.id != activeMeetingId })?.id
      }
      if let highlighted = highlightedCitation,
        (try? store.evidence(id: highlighted.turnId, meetingId: highlighted.meetingId)) == nil
      {
        highlightedCitation = nil
      }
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
    let pinnedModel = resolveModel()
    let pinnedProvider = modelSettings.provider
    let pinnedPersona = persona.promptSummary
    activeSessionModel = pinnedModel
    activeSessionProvider = pinnedProvider
    activeSessionPersona = pinnedPersona
    session = .starting
    Task { [weak self] in
      guard let self else { return }
      do {
        let transcriber = try await speechModels.transcriber(for: Self.language)
        let meeting = try store.createMeeting(
          style: style, goal: goal, examples: examples, microphone: microphone, systemAudio: systemAudio)
        let coach = makeCardEngine(
          style: style, goal: goal, examples: examples, persona: pinnedPersona, model: pinnedModel,
          provider: pinnedProvider
        ) { [weak self] card in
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

  @discardableResult
  func makeCardEngine(
    style: CoachSessionStyle,
    goal: String,
    examples: String,
    persona: String? = nil,
    model: (any CoachModel)? = nil,
    provider: CoachModelProvider? = nil,
    now: @escaping () -> Date = Date.init,
    onCard: @escaping @MainActor (CoachCard) -> Void
  ) -> CoachCardEngine {
    let sessionModel = model ?? activeSessionModel ?? resolveModel()
    let sessionProvider = provider ?? activeSessionProvider ?? modelSettings.provider
    let sessionPersona = persona ?? activeSessionPersona ?? self.persona.promptSummary
    activeSessionModel = sessionModel
    activeSessionProvider = sessionProvider
    activeSessionPersona = sessionPersona
    let engine = CoachCardEngine(
      model: sessionModel, style: style, goal: goal, examples: examples, persona: sessionPersona, now: now,
      onCard: onCard)
    engine.onFailure = { [weak self] error in
      self?.notice = CoachModelError.failureMessage(for: error, provider: sessionProvider, operation: .cards)
    }
    self.coach = engine
    return engine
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
      _ = finishActiveSessionForExtraction(meetingId: capture.meeting.id)
    }
  }

  @discardableResult
  func finishActiveSessionForExtraction(meetingId: String) -> Task<CoachExtractionState, Never>? {
    let pinnedModel = activeSessionModel
    let pinnedProvider = activeSessionProvider
    let pinnedPersona = activeSessionPersona ?? persona.promptSummary
    try? store.endMeeting(id: meetingId)
    clearSession()
    expandedMeetingId = meetingId
    reload()
    guard !extracting.contains(meetingId) else { return nil }
    extracting.insert(meetingId)
    let epoch = workspaceEpoch
    let selectedProvider = pinnedProvider ?? modelSettings.provider
    let selectedModel = pinnedModel ?? resolveModel()
    let shouldRecap = !recapping.contains(meetingId)
    let recapGen: Int
    if shouldRecap {
      recapping.insert(meetingId)
      recapGen = (recapGeneration[meetingId] ?? 0) + 1
      recapGeneration[meetingId] = recapGen
    } else {
      recapGen = 0
    }
    let learnGen = (learningGeneration[meetingId] ?? 0) + 1
    learningGeneration[meetingId] = learnGen
    let run = CoachMeetingExtraction(
      store: store,
      extractor: CoachCommitmentExtractor(model: selectedModel, persona: pinnedPersona)
    )
    let generator = CoachRecapGenerator(model: selectedModel)
    let learner = CoachPersonaLearner(model: selectedModel)
    let store = store
    let task = Task { @MainActor [weak self] () -> CoachExtractionState in
      defer {
        if self?.workspaceEpoch == epoch {
          self?.stopTasks[meetingId] = nil
        }
      }
      let outcome = await run.runWithError(meetingId: meetingId)
      guard let self, !self.isStoreClosed, self.workspaceEpoch == epoch else {
        return outcome.state
      }
      if outcome.state == .failed {
        self.notice = CoachModelError.failureMessage(
          for: outcome.error, provider: selectedProvider, operation: .extraction)
      }
      self.extracting.remove(meetingId)
      self.reload()

      if shouldRecap {
        await self.runRecapGeneration(
          meetingId: meetingId,
          generation: recapGen,
          epoch: epoch,
          generator: generator,
          provider: selectedProvider,
          store: store
        )
      }
      guard !self.isStoreClosed, self.workspaceEpoch == epoch else {
        return outcome.state
      }
      await self.runPersonaLearning(
        meetingId: meetingId,
        generation: learnGen,
        epoch: epoch,
        learner: learner,
        provider: selectedProvider,
        store: store
      )
      return outcome.state
    }
    stopTasks[meetingId] = task
    return task
  }

  private func clearSession() {
    capture = nil
    coach = nil
    activeSessionModel = nil
    activeSessionProvider = nil
    activeSessionPersona = nil
    activeMeetingId = nil
    session = .idle
  }

  // MARK: - Review

  @discardableResult
  func extract(
    meetingId: String,
    using pinnedModel: (any CoachModel)? = nil,
    provider pinnedProvider: CoachModelProvider? = nil
  ) -> Task<CoachExtractionState, Never>? {
    guard !extracting.contains(meetingId) else { return nil }
    extracting.insert(meetingId)
    let selectedProvider = pinnedProvider ?? modelSettings.provider
    let selectedModel = pinnedModel ?? resolveModel()
    let selectedPersona = persona.promptSummary
    let run = CoachMeetingExtraction(
      store: store,
      extractor: CoachCommitmentExtractor(model: selectedModel, persona: selectedPersona)
    )
    return Task {
      let outcome = await run.runWithError(meetingId: meetingId)
      if outcome.state == .failed {
        notice = CoachModelError.failureMessage(
          for: outcome.error, provider: selectedProvider, operation: .extraction)
      }
      extracting.remove(meetingId)
      reload()
      return outcome.state
    }
  }

  func recap(for meetingId: String) -> CoachRecap? {
    recapsByMeetingId[meetingId]
  }

  @discardableResult
  func regenerateRecap(meetingId: String) -> Task<CoachRecap?, Never>? {
    generateRecap(meetingId: meetingId)
  }

  @discardableResult
  func generateRecap(
    meetingId: String,
    using pinnedModel: (any CoachModel)? = nil,
    provider pinnedProvider: CoachModelProvider? = nil
  ) -> Task<CoachRecap?, Never>? {
    guard !recapping.contains(meetingId) else { return nil }
    recapping.insert(meetingId)
    let generation = (recapGeneration[meetingId] ?? 0) + 1
    recapGeneration[meetingId] = generation
    let epoch = workspaceEpoch
    let selectedProvider = pinnedProvider ?? modelSettings.provider
    let selectedModel = pinnedModel ?? resolveModel()
    let generator = CoachRecapGenerator(model: selectedModel)
    let store = store
    let task = Task { @MainActor [weak self] () -> CoachRecap? in
      await self?.runRecapGeneration(
        meetingId: meetingId,
        generation: generation,
        epoch: epoch,
        generator: generator,
        provider: selectedProvider,
        store: store
      )
    }
    recapTasks[meetingId] = task
    return task
  }

  @discardableResult
  private func runRecapGeneration(
    meetingId: String,
    generation: Int,
    epoch: Int,
    generator: CoachRecapGenerator,
    provider: CoachModelProvider,
    store: CoachStore
  ) async -> CoachRecap? {
    defer {
      if !isStoreClosed, workspaceEpoch == epoch, recapGeneration[meetingId] == generation {
        recapping.remove(meetingId)
        recapTasks[meetingId] = nil
        reload()
      }
    }
    do {
      guard !isStoreClosed,
        workspaceEpoch == epoch,
        recapGeneration[meetingId] == generation,
        let meeting = try store.meeting(id: meetingId)
      else {
        return nil
      }
      let segments = try store.segments(meetingId: meetingId)
      let recap = try await generator.generate(for: meeting, segments: segments)
      try Task.checkCancellation()
      guard !isStoreClosed,
        workspaceEpoch == epoch,
        recapGeneration[meetingId] == generation
      else {
        return nil
      }
      return try store.saveRecap(
        recap,
        isCurrent: {
          !self.isStoreClosed
            && self.workspaceEpoch == epoch
            && self.recapGeneration[meetingId] == generation
        }
      )
    } catch is CancellationError {
      return nil
    } catch {
      if !isStoreClosed,
        workspaceEpoch == epoch,
        recapGeneration[meetingId] == generation,
        (try? store.meeting(id: meetingId)) != nil
      {
        notice = CoachModelError.failureMessage(for: error, provider: provider, operation: .recap)
      }
      return nil
    }
  }

  @discardableResult
  private func runPersonaLearning(
    meetingId: String,
    generation: Int,
    epoch: Int,
    learner: CoachPersonaLearner,
    provider: CoachModelProvider,
    store: CoachStore
  ) async -> [CoachPersonaProposal] {
    defer {
      if !isStoreClosed, workspaceEpoch == epoch, learningGeneration[meetingId] == generation {
        learningTasks[meetingId] = nil
        reload()
      }
    }
    do {
      guard !isStoreClosed,
        workspaceEpoch == epoch,
        learningGeneration[meetingId] == generation,
        let meeting = try store.meeting(id: meetingId)
      else {
        return []
      }
      let segments = try store.segments(meetingId: meetingId)
      let basePersona = try store.persona()
      let generated = try await learner.generate(
        for: meeting,
        segments: segments,
        basePersona: basePersona
      )
      try Task.checkCancellation()
      guard !isStoreClosed,
        workspaceEpoch == epoch,
        learningGeneration[meetingId] == generation,
        !generated.isEmpty
      else {
        return []
      }
      return try store.savePersonaProposals(
        generated,
        meetingId: meetingId,
        isCurrent: {
          !self.isStoreClosed
            && self.workspaceEpoch == epoch
            && self.learningGeneration[meetingId] == generation
        }
      )
    } catch is CancellationError {
      return []
    } catch {
      if !isStoreClosed,
        workspaceEpoch == epoch,
        learningGeneration[meetingId] == generation,
        (try? store.meeting(id: meetingId)) != nil
      {
        notice = CoachModelError.failureMessage(for: error, provider: provider, operation: .personaLearning)
      }
      return []
    }
  }

  struct ReviewGroup: Identifiable, Equatable {
    let primary: CoachCandidate
    let duplicates: [CoachCandidate]
    let priorMatch: CoachCandidate?
    var id: String { primary.id }
  }

  var reviewGroups: [ReviewGroup] {
    let pendingById = Dictionary(lastWriteWins: pending.map { ($0.id, $0) })
    var childrenByPrimary: [String: [CoachCandidate]] = [:]
    var primaries: [CoachCandidate] = []
    for candidate in pending {
      if let canonicalId = candidate.canonicalCandidateId, canonicalId != candidate.id,
        pendingById[canonicalId] != nil
      {
        childrenByPrimary[canonicalId, default: []].append(candidate)
      } else {
        primaries.append(candidate)
      }
    }
    return primaries.map { primary in
      let prior: CoachCandidate?
      if let canonicalId = primary.canonicalCandidateId, canonicalId != primary.id,
        let target = allCandidatesById[canonicalId], target.state != .pending
      {
        prior = target
      } else {
        prior = nil
      }
      return ReviewGroup(
        primary: primary, duplicates: childrenByPrimary[primary.id] ?? [], priorMatch: prior)
    }
  }

  var allPendingSelected: Bool {
    !pending.isEmpty && selectedPendingIds.count == pending.count
  }

  func toggleSelectAllPending() {
    if allPendingSelected {
      selectedPendingIds.removeAll()
    } else {
      selectedPendingIds = Set(pending.map(\.id))
    }
  }

  func setSelected(_ candidateId: String, _ isSelected: Bool) {
    if isSelected {
      selectedPendingIds.insert(candidateId)
    } else {
      selectedPendingIds.remove(candidateId)
    }
  }

  func draft(for candidate: CoachCandidate) -> CoachCandidateDraft {
    candidateDrafts[candidate.id] ?? CoachCandidateDraft(candidate: candidate)
  }

  func setDraft(_ draft: CoachCandidateDraft) {
    candidateDrafts[draft.candidateId] = draft
  }

  func accept(_ candidate: CoachCandidate, title: String, owner: String, dueDate: String?) {
    attempt("Could not add the task.") {
      try store.accept(candidateId: candidate.id, title: title, owner: owner, dueDate: dueDate)
    }
  }

  func acceptSelected() {
    let selected = pending.filter { selectedPendingIds.contains($0.id) }
    guard !selected.isEmpty else { return }
    let drafts = selected.map { draft(for: $0) }
    attempt("Could not accept the selected proposals.") {
      _ = try store.acceptCandidates(drafts)
    }
  }

  func dismissSelected() {
    let ids = pending.map(\.id).filter { selectedPendingIds.contains($0) }
    guard !ids.isEmpty else { return }
    attempt("Could not dismiss the selected proposals.") {
      try store.dismissCandidates(ids: ids)
    }
  }

  func detachDuplicate(_ candidate: CoachCandidate) {
    attempt("Could not separate the proposal.") {
      try store.detachDuplicate(candidateId: candidate.id)
    }
  }

  func link(_ candidate: CoachCandidate, to task: CoachTask) {
    attempt("Could not link the task.") { try store.link(candidateId: candidate.id, toTask: task.id) }
  }

  func dismiss(_ candidate: CoachCandidate) {
    attempt("Could not dismiss the proposal.") { try store.dismiss(candidateId: candidate.id) }
  }

  func similarTasks(to candidate: CoachCandidate) -> [CoachTask] {
    var matched: [CoachTask] = []
    var seen = Set<String>()
    if let canonicalId = candidate.canonicalCandidateId,
      let canonical = allCandidatesById[canonicalId],
      let taskId = canonical.taskId,
      let task = tasks.first(where: { $0.id == taskId })
    {
      matched.append(task)
      seen.insert(task.id)
    }
    for task in tasks where task.completedAt == nil && CoachText.similarity(task.title, candidate.title) >= 0.5 {
      if seen.insert(task.id).inserted { matched.append(task) }
    }
    return matched
  }

  func sources(for task: CoachTask) -> [CoachTaskSource] {
    if let recorded = taskSourcesById[task.id], !recorded.isEmpty {
      return recorded
    }
    guard let label = task.sourceLabel else { return [] }
    return [
      CoachTaskSource(
        id: task.id, taskId: task.id, candidateId: nil, sourceKind: task.sourceKind ?? .chat,
        meetingId: task.meetingId, evidenceId: task.evidenceId, sourceLabel: label,
        sourceQuote: task.sourceQuote, sourceCapturedAt: task.sourceCapturedAt ?? task.createdAt,
        sourceRemoved: task.sourceRemoved)
    ]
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
    recapGeneration[meeting.id, default: 0] += 1
    recapTasks[meeting.id]?.cancel()
    recapTasks[meeting.id] = nil
    recapping.remove(meeting.id)
    learningGeneration[meeting.id, default: 0] += 1
    learningTasks[meeting.id]?.cancel()
    learningTasks[meeting.id] = nil
    stopTasks[meeting.id]?.cancel()
    stopTasks[meeting.id] = nil
    attempt("Could not delete the session.") { try store.deleteMeeting(id: meeting.id) }
  }

  /// Stops everything, removes the whole private directory, and quits so no
  /// component keeps a handle to the erased store.
  func eraseEverything() async {
    workspaceEpoch += 1
    isStoreClosed = true
    if capture != nil { await capture?.stop() }
    clearSession()
    for id in Array(recapGeneration.keys) {
      recapGeneration[id, default: 0] += 1
      recapTasks[id]?.cancel()
    }
    recapTasks.removeAll()
    recapping.removeAll()
    for id in Array(learningGeneration.keys) {
      learningGeneration[id, default: 0] += 1
      learningTasks[id]?.cancel()
    }
    learningTasks.removeAll()
    for (_, task) in stopTasks {
      task.cancel()
    }
    stopTasks.removeAll()
    extracting.removeAll()
    chatObserver.stop()
    // The ChatGPT login lives in the helper's sandbox container; logging out deletes it.
    if (try? await codex.start()) != nil { try? await codex.logout() }
    await codex.stop()
    cards.hide()
    do {
      try store.close()
      try CoachStore.erase(directory: store.directory)
      meetings = []
      recapsByMeetingId = [:]
      pending = []
      allCandidatesById = [:]
      tasks = []
      taskSourcesById = [:]
      chat = []
      modelSettings = CoachModelSettings()
      persona = CoachPersona()
      personaDraft = CoachPersona()
      personaValidationError = nil
      personaProposals = []
      personaConflictsByProposalId = [:]
      notice = nil
      if PrivateCoachIdentity.isPrivateCoach(bundleIdentifier: Bundle.main.bundleIdentifier) {
        NSApp?.terminate(nil)
      }
    } catch {
      isStoreClosed = false
      notice = "Erase did not finish. Quit and erase again."
    }
  }

  // MARK: - Local chat

  @discardableResult
  func ask(_ question: String) -> Task<Void, Never>? {
    let trimmed = question.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty, !agentBusy else { return nil }
    agentBusy = true
    let history = chat
    attempt("Could not save the message.") { try store.appendChatMessage(role: .user, text: trimmed) }
    let pinnedProvider = modelSettings.provider
    let agent = CoachLocalAgent(model: resolveModel(), store: store)
    return Task {
      do {
        let reply = try await agent.respond(to: trimmed, history: history)
        proposal = reply.proposal
        let storedCitations =
          reply.citationReferences.isEmpty ? reply.citations : reply.citationReferences.map(\.rawValue)
        attempt("Could not save the answer.") {
          try store.appendChatMessage(role: .assistant, text: reply.text, citations: storedCitations)
        }
      } catch {
        notice = CoachModelError.failureMessage(for: error, provider: pinnedProvider, operation: .chat)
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

  func resolveCitation(_ reference: CoachCitationReference) -> CoachResolvedCitation {
    if let meetingId = reference.meetingId, !meetingId.isEmpty {
      if let hit = try? store.evidence(id: reference.turnId, meetingId: meetingId),
        hit.kind == .meeting,
        let resolvedMeetingId = hit.meetingId
      {
        return .turn(
          target: CoachCitationTarget(meetingId: resolvedMeetingId, turnId: hit.id),
          sessionTitle: hit.label,
          text: hit.text
        )
      }
      return .removed
    }
    if let task = tasks.first(where: { $0.id == reference.turnId }) {
      return .task(id: task.id, title: task.title)
    }
    // Legacy bare IDs cannot establish which meeting originally owned a turn.
    if let hit = try? store.evidence(id: reference.turnId), hit.kind != .meeting {
      return .chatQuote(id: hit.id, sourceLabel: hit.label, text: hit.text)
    }
    return .removed
  }

  func resolveCitation(_ raw: String, meetingId: String? = nil) -> CoachResolvedCitation {
    let parsed = CoachCitationReference(rawValue: raw)
    let effective = CoachCitationReference(meetingId: meetingId ?? parsed.meetingId, turnId: parsed.turnId)
    return resolveCitation(effective)
  }

  func citationLabel(_ reference: CoachCitationReference) -> String {
    resolveCitation(reference).label
  }

  func citationLabel(_ raw: String) -> String {
    resolveCitation(raw).label
  }

  @discardableResult
  func navigateToCitation(_ reference: CoachCitationReference) -> Bool {
    guard let target = resolveCitation(reference).navigationTarget else {
      return false
    }
    selectedTab = .session
    if target.meetingId != activeMeetingId {
      expandedMeetingId = target.meetingId
    }
    highlightedCitation = target
    citationNavigationGeneration += 1
    return true
  }

  @discardableResult
  func navigateToCitation(_ raw: String, meetingId: String? = nil) -> Bool {
    let parsed = CoachCitationReference(rawValue: raw)
    let effective = CoachCitationReference(meetingId: meetingId ?? parsed.meetingId, turnId: parsed.turnId)
    return navigateToCitation(effective)
  }

  func isTurnHighlighted(meetingId: String, turnId: String) -> Bool {
    highlightedCitation == CoachCitationTarget(meetingId: meetingId, turnId: turnId)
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
