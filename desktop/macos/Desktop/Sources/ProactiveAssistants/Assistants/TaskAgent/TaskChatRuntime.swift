import Foundation

/// `@preconcurrency` boundary mirroring `AgentArtifactProjectionLoading`. It lets
/// the non-Sendable `[String: Any]` tool/context payloads cross into the
/// `AgentBridge` actor without Sendable conformance, which `[String: Any]` can
/// never satisfy. Each call site forwards an already-copied local value.
@preconcurrency protocol TaskChatRuntimeControlBridge {
  func controlTool(
    name: String,
    input: [String: Any],
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot?
  ) async throws -> String

  func updateContextSource(
    sessionId: String,
    surfaceKind: String,
    source: AgentContextSource,
    sourceRevision: String,
    outcome: AgentContextSourceOutcome,
    capturedAtMs: Int,
    expiresAtMs: Int?,
    payload: [String: Any],
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot?
  ) async throws -> AgentContextSourceUpdateReceipt

  #if DEBUG
    func debugAutomationControlTool(
      name: String,
      input: [String: Any],
      ownerId: String
    ) async throws -> String
  #endif
}

extension AgentBridge: @preconcurrency TaskChatRuntimeControlBridge {}
/// `@unchecked Sendable` carrier for the non-Sendable `[String: Any]` tool
/// payloads that must cross from `@MainActor` `TaskChatRuntime` into the
/// `AgentBridge` actor. The box is unwrapped inside the actor (same isolation),
/// so the dictionary never actually races across a boundary.
struct TaskToolInputBox: @unchecked Sendable {
  let value: [String: Any]
  init(_ value: [String: Any]) { self.value = value }
}

extension AgentBridge {
  /// Sendable entry point: accept the boxed payload so the non-Sendable
  /// `[String: Any]` does not itself cross the actor boundary.
  func controlTool(
    name: String,
    input box: TaskToolInputBox,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot?
  ) async throws -> String {
    try await controlTool(name: name, input: box.value, authorizationSnapshot: authorizationSnapshot)
  }

  #if DEBUG
    func debugAutomationControlTool(
      name: String,
      input box: TaskToolInputBox,
      ownerId: String
    ) async throws -> String {
      try await debugAutomationControlTool(name: name, input: box.value, ownerId: ownerId)
    }
  #endif
}

/// The one task-chat turn the shared bridge may run. Reserved synchronously before any
/// suspension, so a Stop that lands while the bridge starts or the session resolves is
/// recorded instead of dropped, and two sends cannot both pass admission across an await.
/// A Stop names the turn that pressed it, so one left over from an ended turn cannot
/// mark a later send's reservation.
struct TaskChatTurnReservation: Equatable {
  private(set) var workstreamId: String?
  private(set) var turnId: String?
  private(set) var interruptRequested = false

  mutating func reserve(_ workstreamId: String, turnId: String) -> Bool {
    guard self.workstreamId == nil else { return false }
    self.workstreamId = workstreamId
    self.turnId = turnId
    interruptRequested = false
    return true
  }

  /// Records a Stop for the named reserved turn. False when that turn does not hold the bridge.
  mutating func requestInterrupt(_ workstreamId: String, turnId: String) -> Bool {
    guard self.workstreamId == workstreamId, self.turnId == turnId else { return false }
    interruptRequested = true
    return true
  }

  func isInterruptRequested(_ workstreamId: String, turnId: String) -> Bool {
    self.workstreamId == workstreamId && self.turnId == turnId && interruptRequested
  }

  mutating func release(_ workstreamId: String, turnId: String) {
    guard self.workstreamId == workstreamId, self.turnId == turnId else { return }
    self.workstreamId = nil
    self.turnId = nil
    interruptRequested = false
  }
}

/// Shared agent bridge for task-backed workstream surfaces. Session identity and
/// execution truth live in the kernel; this bridge is transport only.
@MainActor
enum TaskChatRuntime {
  struct QueryRouting: Equatable, Sendable {
    let adapterId: String
    let modelProfile: String?
    let workingDirectory: String
    let runMode: String
  }

  private static var agentBridge: AgentBridge?
  private static var turnReservation = TaskChatTurnReservation()

  static func prepareSession(
    workstreamId: String,
    workspacePath: String,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot
  ) async throws -> AgentSurfaceSession {
    try requireCurrent(authorizationSnapshot)
    let bridge = try await sharedBridge()
    try requireCurrent(authorizationSnapshot)
    let routing = try queryRouting(
      bridgePreference: UserDefaults.standard.string(forKey: .chatBridgeMode),
      runMode: "act",
      workspacePath: workspacePath
    )
    let session = try await bridge.resolveSurfaceSession(
      .workstream(workstreamId: workstreamId),
      creationProfile: AgentSessionCreationProfile(
        adapterId: routing.adapterId,
        modelProfile: routing.modelProfile,
        workingDirectory: routing.workingDirectory
      ),
      authorizationSnapshot: authorizationSnapshot
    )
    try requireCurrent(authorizationSnapshot)
    return session
  }

  /// Only called by the explicit recovery button. Resolving a thread or changing
  /// defaults never rewrites its pinned provider or removes its journal.
  static func useOmiAI(
    workstreamId: String,
    workspacePath: String,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot
  ) async throws -> AgentExecutionProfile {
    let session = try await prepareSession(
      workstreamId: workstreamId,
      workspacePath: workspacePath,
      authorizationSnapshot: authorizationSnapshot
    )
    let preference = UserDefaults.standard.string(forKey: .chatBridgeMode)
    let mode = ChatProvider.BridgeMode(rawValue: preference ?? "piMono") ?? .piMono
    let routing = try queryRouting(
      bridgePreference: preference,
      runMode: "act",
      workspacePath: workspacePath
    )
    guard mode == .piMono || mode == .omiAI,
      session.profile.adapterId == AgentAdapterId.acp.rawValue
    else {
      throw BridgeError.agentError("The thread's AI provider changed. Reopen the task and check its provider.")
    }
    let bridge = try await sharedBridge()
    try requireCurrent(authorizationSnapshot)
    let migrated = try await bridge.migrateSessionExecutionProfile(
      sessionId: session.sessionId,
      expectedProfileGeneration: session.profile.profileGeneration,
      adapterId: routing.adapterId,
      modelProfile: routing.modelProfile,
      workingDirectory: routing.workingDirectory,
      authorizationSnapshot: authorizationSnapshot
    )
    try requireCurrent(authorizationSnapshot)
    return migrated.profile
  }

  static func attachJournalEvents(
    workstreamId: String,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot,
    wake: @escaping @Sendable @MainActor () -> Void
  ) async throws -> UUID {
    try requireCurrent(authorizationSnapshot)
    let bridge = try await sharedBridge()
    try requireCurrent(authorizationSnapshot)
    await KernelJournalEventHub.shared.attach(bridge: bridge)
    try requireCurrent(authorizationSnapshot)
    return KernelJournalEventHub.shared.subscribe(
      surface: .workstream(workstreamId: workstreamId),
      wake: wake
    )
  }

  static func listJournalTurns(
    workstreamId: String,
    ownerID: String,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot,
    afterTurnSeq: Int,
    limit: Int = 100
  ) async throws -> AgentRuntimeProcess.JournalOperationResult {
    try requireCurrent(authorizationSnapshot, expectedOwnerID: ownerID)
    _ = try await prepareSession(
      workstreamId: workstreamId,
      workspacePath: configuredWorkspacePath,
      authorizationSnapshot: authorizationSnapshot
    )
    let bridge = try await sharedBridge()
    try requireCurrent(authorizationSnapshot, expectedOwnerID: ownerID)
    return try await bridge.listJournalTurns(
      surface: .workstream(workstreamId: workstreamId),
      ownerID: ownerID,
      afterTurnSeq: afterTurnSeq,
      limit: limit,
      authorizationSnapshot: authorizationSnapshot
    )
  }

  static func recordJournalExchange(
    workstreamId: String,
    ownerID: String,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot,
    turns: [KernelJournalTurnWrite]
  ) async throws -> AgentRuntimeProcess.JournalOperationResult {
    try requireCurrent(authorizationSnapshot, expectedOwnerID: ownerID)
    _ = try await prepareSession(
      workstreamId: workstreamId,
      workspacePath: configuredWorkspacePath,
      authorizationSnapshot: authorizationSnapshot
    )
    let bridge = try await sharedBridge()
    try requireCurrent(authorizationSnapshot, expectedOwnerID: ownerID)
    return try await bridge.recordJournalExchange(
      surface: .workstream(workstreamId: workstreamId),
      ownerID: ownerID,
      turns: turns,
      authorizationSnapshot: authorizationSnapshot
    )
  }

  static func recordJournalMessage(
    workstreamId: String,
    ownerID: String,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot,
    message: ChatMessage,
    status: KernelJournalTurnStatus,
    continuityKey: String? = nil
  ) async throws -> KernelJournalTurn {
    try requireCurrent(authorizationSnapshot, expectedOwnerID: ownerID)
    _ = try await prepareSession(
      workstreamId: workstreamId,
      workspacePath: configuredWorkspacePath,
      authorizationSnapshot: authorizationSnapshot
    )
    let bridge = try await sharedBridge()
    try requireCurrent(authorizationSnapshot, expectedOwnerID: ownerID)
    return try await bridge.recordJournalTurn(
      surface: .workstream(workstreamId: workstreamId),
      ownerID: ownerID,
      turn: message.journalWrite(
        origin: "workstream",
        status: status,
        continuityKey: continuityKey,
        messageSource: "workstream"
      ),
      authorizationSnapshot: authorizationSnapshot
    )
  }

  static func updateJournalMessage(
    workstreamId: String,
    ownerID: String,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot,
    message: ChatMessage,
    status: KernelJournalTurnStatus? = nil
  ) async throws -> KernelJournalTurn {
    try requireCurrent(authorizationSnapshot, expectedOwnerID: ownerID)
    let bridge = try await sharedBridge()
    try requireCurrent(authorizationSnapshot, expectedOwnerID: ownerID)
    return try await bridge.updateJournalTurn(
      surface: .workstream(workstreamId: workstreamId),
      ownerID: ownerID,
      update: message.journalUpdate(status: status),
      authorizationSnapshot: authorizationSnapshot
    )
  }

  /// Atomically projects the final assistant payload onto the exact canonical
  /// run attempt. The kernel validates run + attempt ownership and derives the
  /// terminal journal status; Swift cannot choose it.
  static func terminalizeJournalMessage(
    workstreamId: String,
    ownerID: String,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot,
    message: ChatMessage,
    producingRunId: String,
    producingAttemptId: String
  ) async throws -> KernelJournalTurn {
    try requireCurrent(authorizationSnapshot, expectedOwnerID: ownerID)
    let bridge = try await sharedBridge()
    try requireCurrent(authorizationSnapshot, expectedOwnerID: ownerID)
    return try await bridge.terminalizeJournalTurn(
      surface: .workstream(workstreamId: workstreamId),
      ownerID: ownerID,
      terminalization: KernelJournalTurnTerminalization(
        turnId: message.id,
        producingRunId: producingRunId,
        producingAttemptId: producingAttemptId,
        disposition: .accept,
        content: message.text,
        contentBlocksJSON: ChatContentBlockCodec.encode(message.contentBlocks) ?? "[]",
        resourcesJSON: ChatResource.encodeResourcesForPersistence(message.displayResources) ?? "[]"
      ),
      authorizationSnapshot: authorizationSnapshot
    )
  }

  static func importLegacyMessages(
    workstreamId: String,
    ownerID: String,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot,
    messages: [ChatMessage]
  ) async throws {
    guard !messages.isEmpty else { return }
    guard messages.count <= TaskChatLegacyCompatibilityMetadata.pageSize else {
      throw BridgeError.agentError("Legacy task chat import page exceeds compatibility bound")
    }
    for message in messages {
      _ = try await recordJournalMessage(
        workstreamId: workstreamId,
        ownerID: ownerID,
        authorizationSnapshot: authorizationSnapshot,
        message: message,
        status: .completed
      )
    }
  }

  static func query(
    prompt: String,
    workstreamId: String,
    producingTurnId: String,
    workspacePath: String,
    mode: String,
    taskContext: String?,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot,
    onTextDelta: @escaping AgentBridge.TextDeltaHandler,
    onToolActivity: @escaping AgentBridge.ToolActivityHandler,
    onThinkingDelta: @escaping AgentBridge.ThinkingDeltaHandler,
    onToolResultDisplay: @escaping AgentBridge.ToolResultDisplayHandler,
    onAuthRequired: @escaping AgentBridge.AuthRequiredHandler,
    onAuthSuccess: @escaping AgentBridge.AuthSuccessHandler
  ) async throws -> AgentBridge.QueryResult {
    try requireCurrent(authorizationSnapshot)
    let bridge = try await sharedBridge()
    try requireCurrent(authorizationSnapshot)
    try checkTurnInterrupt(workstreamId: workstreamId, turnId: producingTurnId)
    let surface = AgentSurfaceReference.workstream(workstreamId: workstreamId)
    let bridgePreference = UserDefaults.standard.string(forKey: .chatBridgeMode)
    let routing = try queryRouting(
      bridgePreference: bridgePreference,
      runMode: mode,
      workspacePath: workspacePath
    )
    let creationProfile = AgentSessionCreationProfile(
      adapterId: routing.adapterId,
      modelProfile: routing.modelProfile,
      workingDirectory: routing.workingDirectory
    )
    let session = try await bridge.resolveSurfaceSession(
      surface,
      creationProfile: creationProfile,
      authorizationSnapshot: authorizationSnapshot
    )
    try requireCurrent(authorizationSnapshot)
    var snapshot = try await bridge.getContextSnapshot(
      sessionId: session.sessionId,
      surfaceKind: surface.surfaceKind,
      authorizationSnapshot: authorizationSnapshot
    )
    let contextInputs: [(AgentContextSource, AgentContextSourceOutcome, [String: Any])] = [
      (
        .workspace,
        workspacePath.isEmpty ? .empty : .available,
        await taskWorkspaceContext(workspacePath: workspacePath, adapterId: routing.adapterId).value
      ),
      (
        .surface,
        taskContext?.isEmpty == false ? .available : .empty,
        taskContext?.isEmpty == false ? ["taskContext": taskContext!] : [:]
      ),
    ]
    for (source, outcome, payload) in contextInputs {
      let revision = try AgentContextRevision.make(source: source, payload: payload, outcome: outcome)
      guard snapshot.sourceRevision(for: source) != revision else { continue }
      _ = try await (bridge as any TaskChatRuntimeControlBridge).updateContextSource(
        sessionId: session.sessionId,
        surfaceKind: surface.surfaceKind,
        source: source,
        sourceRevision: revision,
        outcome: outcome,
        capturedAtMs: Int(Date().timeIntervalSince1970 * 1_000),
        expiresAtMs: nil,
        payload: payload,
        authorizationSnapshot: authorizationSnapshot
      )
      try requireCurrent(authorizationSnapshot)
      snapshot = try await bridge.getContextSnapshot(
        sessionId: session.sessionId,
        surfaceKind: surface.surfaceKind,
        authorizationSnapshot: authorizationSnapshot
      )
    }
    await bridge.warmupSession(
      session,
      authorizationSnapshot: authorizationSnapshot
    )
    try requireCurrent(authorizationSnapshot)
    // A Stop that arrived before the bridge owned a request had nothing to interrupt.
    try checkTurnInterrupt(workstreamId: workstreamId, turnId: producingTurnId)
    // Same wrap main chat applies (ChatProvider.query): the task context packet carries
    // due_at ISO strings, and the agent resolves "Friday"/"next week" against the host
    // clock. The block rides in the user turn; nothing downstream hashes the prompt into
    // a cached system prefix (SCA-358).
    return try await bridge.query(
      prompt: ChatPromptBuilder.currentTimePrompt(for: prompt),
      session: session,
      surface: surface,
      mode: routing.runMode,
      producingTurnId: producingTurnId,
      expectedContext: snapshot.freshness,
      authorizationSnapshot: authorizationSnapshot,
      onTextDelta: onTextDelta,
      onToolActivity: onToolActivity,
      onThinkingDelta: onThinkingDelta,
      onToolResultDisplay: onToolResultDisplay,
      onAuthRequired: onAuthRequired,
      onAuthSuccess: onAuthSuccess
    )
  }

  /// Task chat has skill tools but no ChatProvider instance to index skills for
  /// them, so the run carries the same compact catalog main chat injects —
  /// unless the resolved lane owns its own skills source (the ACP plugin).
  /// The return is boxed: a nonisolated async function's result crosses back
  /// to the caller's isolation, and `[String: Any]` is not Sendable.
  nonisolated static func taskWorkspaceContext(
    workspacePath: String,
    adapterId: String
  ) async -> TaskToolInputBox {
    guard !workspacePath.isEmpty else { return TaskToolInputBox([:]) }
    var payload: [String: Any] = ["workingDirectory": workspacePath]
    guard ChatProvider.shouldInjectSkillCatalog(adapterId: adapterId) else {
      return TaskToolInputBox(payload)
    }
    // The projection is dictionary-valued (never Sendable), so it crosses the
    // detachment boundary boxed, exactly like the tool-input payloads above.
    payload["skillCatalog"] = await Task.detached(priority: .utility) {
      TaskToolInputBox(ChatProvider.skillCatalogProjectionFromDisk(workspace: workspacePath))
    }.value.value
    return TaskToolInputBox(payload)
  }

  nonisolated static func queryRouting(
    bridgePreference: String?,
    runMode: String,
    workspacePath: String
  ) throws -> QueryRouting {
    let preference = ChatProvider.BridgeMode(rawValue: bridgePreference ?? "piMono") ?? .piMono
    let harness = ChatProvider.harnessMode(for: preference)
    guard let adapterId = AgentRuntimeProcess.adapterId(forHarnessMode: harness) else {
      throw BridgeError.agentError("Unknown AI runtime mode: \(harness)")
    }
    return QueryRouting(
      adapterId: adapterId,
      modelProfile: AgentRuntimeRouting.defaultModelProfile(
        harnessMode: harness,
        chatBridgeMode: preference.rawValue
      ),
      workingDirectory: workspacePath.isEmpty
        ? AgentRuntimeProcess.defaultArtifactsDirectory()
        : workspacePath,
      runMode: runMode
    )
  }

  private static var configuredWorkspacePath: String {
    let path = TaskAgentSettings.shared.workingDirectory
    return path.isEmpty ? NSHomeDirectory() : path
  }

  static func beginTurn(workstreamId: String, turnId: String) throws {
    guard turnReservation.reserve(workstreamId, turnId: turnId) else {
      throw BridgeError.requestAlreadyActive
    }
  }

  static func endTurn(workstreamId: String, turnId: String) {
    turnReservation.release(workstreamId, turnId: turnId)
  }

  static func interrupt(
    workstreamId: String,
    turnId: String,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot
  ) async {
    guard RuntimeOwnerIdentity.isAuthorizationCurrent(authorizationSnapshot) else { return }
    guard turnReservation.requestInterrupt(workstreamId, turnId: turnId) else { return }
    await agentBridge?.interrupt(authorizationSnapshot: authorizationSnapshot)
  }

  static func checkTurnInterrupt(workstreamId: String, turnId: String) throws {
    if turnReservation.isInterruptRequested(workstreamId, turnId: turnId) { throw BridgeError.stopped }
  }

  static func controlTool(name: String, input: [String: Any]) async throws -> String {
    guard let authorizationSnapshot = RuntimeOwnerIdentity.captureAuthorizationSnapshot() else {
      throw LocalMutationAuthorizationError.revoked
    }
    return try await controlTool(
      name: name,
      input: input,
      authorizationSnapshot: authorizationSnapshot
    )
  }

  static func controlTool(
    name: String,
    input: [String: Any],
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot
  ) async throws -> String {
    guard RuntimeOwnerIdentity.isAuthorizationCurrent(authorizationSnapshot) else {
      throw LocalMutationAuthorizationError.revoked
    }
    let bridge = try await sharedBridge()
    guard RuntimeOwnerIdentity.isAuthorizationCurrent(authorizationSnapshot) else {
      throw LocalMutationAuthorizationError.revoked
    }
    return try await bridge.controlTool(
      name: name,
      input: TaskToolInputBox(input),
      authorizationSnapshot: authorizationSnapshot
    )
  }

  private nonisolated static func requireCurrent(
    _ authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot,
    expectedOwnerID: String? = nil
  ) throws {
    if let expectedOwnerID, authorizationSnapshot.ownerID != expectedOwnerID {
      throw LocalMutationAuthorizationError.revoked
    }
    guard RuntimeOwnerIdentity.isAuthorizationCurrent(authorizationSnapshot) else {
      throw LocalMutationAuthorizationError.revoked
    }
  }

  #if DEBUG
    static func debugAutomationControlTool(name: String, input: [String: Any]) async throws -> String {
      let bridge = try await sharedBridge()
      return try await bridge.debugAutomationControlTool(
        name: name, input: TaskToolInputBox(input), ownerId: "scenario-13-automation-owner")
    }

    static func debugImportLegacyTurn(taskId: String) async throws {
      let bridge = try await sharedBridge()
      let message = ChatMessage(
        id: "debug-legacy-task-turn",
        text: "Draft the launch email",
        createdAt: Date(timeIntervalSince1970: 1_783_669_600),
        sender: .user,
        turnOwner: .taskChat(taskId)
      )
      _ = try await bridge.recordJournalTurn(
        surface: .taskChat(taskId: taskId),
        turn: message.journalWrite(
          origin: "task_chat",
          status: .completed,
          messageSource: "task_chat"
        )
      )
    }
  #endif

  /// Consumes a pending ~/.omi/mcp.json change at this surface's turn
  /// boundary. Task chat never goes through ChatProvider.ensureBridgeStarted —
  /// the only other consumer — so a change deferred mid-turn, or noticed while
  /// a respawn was already in flight, would otherwise wait for a main-chat
  /// turn a task-chat-only session never runs. Both bridges drive
  /// `AgentRuntimeProcess.shared`, so the coordinator's respawn reaches this
  /// surface too. Internal so tests drive exactly what `sharedBridge` runs.
  static func applyPendingUserMcpChangeAtTurnBoundary() async {
    await UserMcpRuntimeRefresh.shared.applyAtTurnBoundary()
  }

  private static func sharedBridge() async throws -> AgentBridge {
    // See applyPendingUserMcpChangeAtTurnBoundary: no runtime work is issued
    // before this point, and the restart refuses while requests are active.
    await applyPendingUserMcpChangeAtTurnBoundary()
    if let agentBridge { return agentBridge }

    let mode = UserDefaults.standard.string(forKey: .chatBridgeMode) ?? "piMono"
    let harness = ChatProvider.harnessMode(for: ChatProvider.BridgeMode(rawValue: mode) ?? .piMono)
    let bridge = AgentClient.makeBridge(harnessMode: harness)
    agentBridge = bridge
    log("TaskChatRuntime: shared task-chat bridge initialized")
    return bridge
  }
}
