// Executes the agent's on-device tools: contacts, messages, mail, and
// AppleScript actuation against the user's own machine.
//
// Everything routes through kernel-owned policy rather than improvised shell --
// untrusted values reach osascript as argv only, and actuation never resolves
// without a dispatch or scoped grant (desktop/macos/docs/device-tool-surface.md).
@preconcurrency import AVFoundation
import AppKit
@preconcurrency import ApplicationServices
import CryptoKit
import Foundation
@preconcurrency import GRDB
@preconcurrency import UserNotifications

private enum ChatToolOwnerAuthorization {
  @TaskLocal static var snapshot: RuntimeOwnerAuthorizationSnapshot?
}

/// Bridges callback-based macOS permission APIs into structured concurrency.
/// Cancellation wins exactly once and late TCC callbacks are ignored, so an
/// owner transition never waits indefinitely for a user to answer an OS prompt.
private final class CancellablePermissionContinuation<Value: Sendable>: @unchecked Sendable {
  private let lock = NSLock()
  private var continuation: CheckedContinuation<Value?, Never>?
  private var isFinished = false
  private var result: Value?

  func install(_ continuation: CheckedContinuation<Value?, Never>) {
    let completedResult: Value?
    let shouldResume: Bool
    lock.lock()
    if isFinished {
      completedResult = result
      shouldResume = true
    } else {
      self.continuation = continuation
      completedResult = nil
      shouldResume = false
    }
    lock.unlock()
    if shouldResume {
      continuation.resume(returning: completedResult)
    }
  }

  func finish(_ value: Value?) {
    let continuationToResume: CheckedContinuation<Value?, Never>?
    lock.lock()
    guard !isFinished else {
      lock.unlock()
      return
    }
    isFinished = true
    result = value
    continuationToResume = continuation
    continuation = nil
    lock.unlock()
    continuationToResume?.resume(returning: value)
  }
}

/// Executes tool calls from Gemini and returns results
/// Tools: execute_sql (read/write SQL on omi.db), semantic_search (vector similarity)
@MainActor
class ChatToolExecutor {

  struct DailyRecapItem: Codable, Sendable {
    var title: String
    var summary: String? = nil
    var minutes: Double? = nil
    var captures: Int? = nil
    var firstSeenAt: String? = nil
    var lastSeenAt: String? = nil
    var emoji: String? = nil
    var sourceId: String? = nil
    var citationMarker: String? = nil
    var createdAt: String? = nil
    var completed: Bool? = nil
    var priority: String? = nil
    var status: String? = nil
    var durationSeconds: Int? = nil
    var category: String? = nil
    var context: String? = nil
  }

  struct DailyRecapSection: Codable, Sendable {
    let name: String
    let total: Int
    let items: [DailyRecapItem]
  }

  private struct DailyRecapSource: Sendable {
    let kind: String
    let sourceID: String
    let title: String
    let preview: String

    var toolSource: APIClient.ToolSource {
      APIClient.ToolSource(
        kind: kind,
        sourceID: sourceID,
        title: title,
        preview: preview,
        createdAt: nil,
        momentTimestampMs: nil,
        appName: nil,
        url: nil)
    }
  }

  private struct DailyRecapReadResult: Sendable {
    let sources: [DailyRecapSource]
    let totals: [String: Int]
    let sections: [DailyRecapSection]
  }

  private struct DailyRecapPayload: Codable, Sendable {
    let ok: Bool
    let tool: String
    let totals: [String: Int]
    let sections: [DailyRecapSection]
  }

  struct CanonicalGoalCreationInput: Equatable {
    let title: String
    let desiredOutcome: String
    let whyItMatters: String?
    let successCriteria: [String]
  }

  nonisolated static var currentOwnerAuthorizationSnapshot: RuntimeOwnerAuthorizationSnapshot? {
    ChatToolOwnerAuthorization.snapshot
  }

  // MARK: - Onboarding State

  /// Set by the live onboarding flow before starting the chat
  static var onboardingAppState: AppState?
  /// Called when AI invokes complete_onboarding
  static var onCompleteOnboarding: (() -> Void)?
  /// Called when AI invokes ask_followup — delivers quick-reply options to the UI
  static var onQuickReplyOptions: ((_ options: [String]) -> Void)?
  /// Called when AI invokes ask_followup — delivers the question text to the UI
  static var onQuickReplyQuestion: ((_ question: String) -> Void)?
  /// Called when AI invokes save_knowledge_graph — notifies the graph view to update
  static var onKnowledgeGraphUpdated: (() -> Void)?
  /// Called when scan_files completes — used to kick off parallel exploration
  static var onScanFilesCompleted: ((_ fileCount: Int) -> Void)?
  /// Called when request_permission returns "pending" — used to trigger the permission help timer
  static var onPermissionPending: ((_ permissionType: String) -> Void)?

  /// Email/calendar insights from background reading (set by the live onboarding flow)
  static var emailInsightsText: String?
  static var calendarInsightsText: String?

  private static var fileScanFileCount = 0

  nonisolated static let onboardingPermissionTypes = [
    "screen_recording",
    "microphone",
    "notifications",
    "accessibility",
    "automation",
    "full_disk_access",
  ]

  /// Permissions the device tool surface needs but onboarding never asks for.
  /// `contacts` backs search_contacts; the rest are the TCC grants macOS demands
  /// when run_applescript drives Calendar, Reminders, or Photos.
  nonisolated static let deviceToolPermissionTypes = [
    "contacts",
    "calendars",
    "reminders",
    "photos",
  ]

  nonisolated static let allPermissionTypes = onboardingPermissionTypes + deviceToolPermissionTypes

  nonisolated static var onboardingPermissionTypesDescription: String {
    onboardingPermissionTypes.joined(separator: ", ")
  }

  nonisolated static func onboardingPermissionStatusPayload(
    screenRecording: Bool,
    microphone: Bool,
    notifications: Bool,
    accessibility: Bool,
    automation: Bool,
    fullDiskAccess: Bool
  ) -> [String: String] {
    [
      "screen_recording": screenRecording ? "granted" : "not_granted",
      "microphone": microphone ? "granted" : "not_granted",
      "notifications": notifications ? "granted" : "not_granted",
      "accessibility": accessibility ? "granted" : "not_granted",
      "automation": automation ? "granted" : "not_granted",
      "full_disk_access": fullDiskAccess ? "granted" : "not_granted",
    ]
  }

  struct LocalFileScanOutcome {
    let hasReadableUserFileTarget: Bool
    let didCompleteSuccessfully: Bool
    let indexedFileCount: Int
    /// User-file folders (e.g. "~/Downloads") the scan could not read because
    /// access was denied. System targets like /Applications are excluded.
    let deniedUserFolders: [String]
    /// Agent-facing markdown scan report for the chat surface. UI surfaces
    /// must compose their messages from the structured fields instead.
    let summaryText: String
  }

  /// Execute a tool call and return the result as a string
  static func execute(
    _ toolCall: ToolCall,
    originatingChatMode: ChatMode? = nil,
    originatingClientScope: String? = nil,
    originatingSurfaceRef: AgentSurfaceReference? = nil,
    originatingSessionID: String? = nil,
    originatingRunId: String? = nil,
    originatingAttemptId: String? = nil,
    toolCapabilityRef: String? = nil,
    chatFirstControlGeneration: Int? = nil,
    originatingUserText: String? = nil,
    isOnboardingSurface: Bool = false,
    expectedOwnerID: String? = nil,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot? = nil,
    screenHistoryAllowed: Bool = isChatScreenshotSharingEnabled,
    backendAPIClient: APIClient = .shared
  ) async -> String {
    let pinnedOwnerID = expectedOwnerID ?? RuntimeOwnerIdentity.currentOwnerId()
    let allowsSignedOutOnboardingPermission =
      isOnboardingSurface
      && ["request_permission", "check_permission_status"].contains(toolCall.name)
    guard pinnedOwnerID != nil || allowsSignedOutOnboardingPermission else {
      return authorizedOwnerChangedResult()
    }
    let pinnedAuthorization: RuntimeOwnerAuthorizationSnapshot?
    if let pinnedOwnerID {
      guard
        let authorization = authorizationSnapshot
          ?? RuntimeOwnerIdentity.captureAuthorizationSnapshot(expectedOwnerID: pinnedOwnerID),
        authorization.ownerID == pinnedOwnerID,
        RuntimeOwnerIdentity.isAuthorizationCurrent(authorization)
      else {
        return authorizedOwnerChangedResult()
      }
      pinnedAuthorization = authorization
    } else {
      pinnedAuthorization = nil
    }
    guard isExpectedOwnerCurrent(pinnedOwnerID, authorizationSnapshot: pinnedAuthorization) else {
      return authorizedOwnerChangedResult()
    }
    return await ChatToolOwnerAuthorization.$snapshot.withValue(pinnedAuthorization) {
      let result = await executeUnchecked(
        toolCall,
        originatingChatMode: originatingChatMode,
        originatingClientScope: originatingClientScope,
        originatingSurfaceRef: originatingSurfaceRef,
        originatingSessionID: originatingSessionID,
        originatingRunId: originatingRunId,
        originatingAttemptId: originatingAttemptId,
        toolCapabilityRef: toolCapabilityRef,
        chatFirstControlGeneration: chatFirstControlGeneration,
        originatingUserText: originatingUserText,
        isOnboardingSurface: isOnboardingSurface,
        expectedOwnerID: pinnedOwnerID,
        screenHistoryAllowed: screenHistoryAllowed,
        backendAPIClient: backendAPIClient)
      guard isExpectedOwnerCurrent(pinnedOwnerID) else {
        return authorizedOwnerChangedResult()
      }
      return result
    }
  }

  private static func executeUnchecked(
    _ toolCall: ToolCall,
    originatingChatMode: ChatMode?,
    originatingClientScope: String?,
    originatingSurfaceRef: AgentSurfaceReference?,
    originatingSessionID: String?,
    originatingRunId: String?,
    originatingAttemptId: String?,
    toolCapabilityRef: String?,
    chatFirstControlGeneration: Int?,
    originatingUserText: String?,
    isOnboardingSurface: Bool,
    expectedOwnerID: String?,
    screenHistoryAllowed: Bool,
    backendAPIClient: APIClient
  ) async -> String {
    log("Executing tool: \(toolCall.name) with args: \(redactedArgumentSummary(for: toolCall))")
    let telemetryContext = ScreenContextTelemetryContext.from(
      surfaceRef: originatingSurfaceRef,
      runId: originatingRunId
    )

    if case .failed(let message) = physicalExecutionPrecondition(
      toolName: toolCall.name, screenHistoryAllowed: screenHistoryAllowed)
    {
      log("Tool \(toolCall.name) failed its physical execution precondition")
      if ScreenContextToolTelemetry.isScreenContextTool(toolCall.name) {
        ScreenContextToolTelemetry.trackToolResult(
          toolName: toolCall.name,
          context: telemetryContext,
          ok: false,
          failureCode: .screenshotSharingDisabled,
          permissionTCCGranted: CGPreflightScreenCaptureAccess()
        )
      }
      return message
    }

    switch GeneratedToolExecutors.chatDispatch(for: toolCall.name) {
    case .executeSql:
      return await executeSQL(
        toolCall.arguments,
        expectedOwnerID: expectedOwnerID,
        screenHistoryAllowed: screenHistoryAllowed)

    case .semanticSearch:
      return await executeSemanticSearch(
        toolCall.arguments,
        runID: originatingRunId,
        attemptID: originatingAttemptId,
        expectedOwnerID: expectedOwnerID)

    case .getDailyRecap:
      return await executeDailyRecap(
        toolCall.arguments,
        runID: originatingRunId,
        attemptID: originatingAttemptId,
        expectedOwnerID: expectedOwnerID,
        screenHistoryAllowed: screenHistoryAllowed)

    case .searchTasks:
      return await executeSearchTasks(
        toolCall.arguments, expectedOwnerID: expectedOwnerID, screenHistoryAllowed: screenHistoryAllowed)

    case .completeTask:
      return await executeCompleteTask(
        toolCall.arguments,
        expectedOwnerID: expectedOwnerID)

    case .deleteTask:
      return await executeDeleteTask(
        toolCall.arguments,
        expectedOwnerID: expectedOwnerID)

    case .renderChatBlocks:
      return await ChatFirstBlockToolExecutor.execute(
        toolCall.arguments,
        surface: originatingSurfaceRef,
        sessionID: originatingSessionID,
        runID: originatingRunId,
        attemptID: originatingAttemptId,
        capabilityRef: toolCapabilityRef,
        controlGeneration: chatFirstControlGeneration,
        expectedOwnerID: expectedOwnerID,
        authorizationSnapshot: currentOwnerAuthorizationSnapshot,
        api: backendAPIClient)

    case .getCanonicalGoals:
      return await executeGetCanonicalGoals(
        toolCall.arguments,
        runID: originatingRunId,
        attemptID: originatingAttemptId,
        expectedOwnerID: expectedOwnerID,
        authorizationSnapshot: currentOwnerAuthorizationSnapshot,
        api: backendAPIClient)

    case .createCanonicalGoal:
      return await executeCreateCanonicalGoal(
        toolCall.arguments,
        controlGeneration: chatFirstControlGeneration,
        expectedOwnerID: expectedOwnerID,
        authorizationSnapshot: currentOwnerAuthorizationSnapshot,
        api: backendAPIClient)

    case .createMemory:
      return await executeCreateMemory(
        toolCall.arguments,
        originatingUserText: originatingUserText,
        originatingSurface: originatingSurfaceRef,
        originatingClientScope: originatingClientScope,
        expectedOwnerID: expectedOwnerID,
        authorizationSnapshot: currentOwnerAuthorizationSnapshot,
        api: backendAPIClient)

    case .createContextReminder:
      let text = (toolCall.arguments["text"] as? String) ?? ""
      return await ContextReminderCoordinator.shared.createFromCurrentContext(
        text: text,
        expectedOwnerID: expectedOwnerID,
        authorizationSnapshot: currentOwnerAuthorizationSnapshot)

    case .showRewindEvidence:
      return await executeShowRewindEvidence(
        toolCall.arguments,
        context: telemetryContext,
        surface: originatingSurfaceRef,
        sessionID: originatingSessionID,
        runID: originatingRunId,
        attemptID: originatingAttemptId,
        capabilityRef: toolCapabilityRef,
        controlGeneration: chatFirstControlGeneration,
        expectedOwnerID: expectedOwnerID,
        authorizationSnapshot: currentOwnerAuthorizationSnapshot)

    // Onboarding tools
    case .requestPermission:
      let isOnboardingRequest = isOnboardingSurface
      let permissionAuthorization = currentOwnerAuthorizationSnapshot
      guard
        let result = await performOwnerBoundAsyncPhysicalEffect(
          expectedOwnerID: expectedOwnerID,
          authorizationSnapshot: permissionAuthorization,
          ownerIsCurrent: {
            isPermissionAuthorizationCurrent(
              $0,
              authorizationSnapshot: permissionAuthorization)
          },
          effect: {
            await executeRequestPermission(
              toolCall.arguments,
              expectedOwnerID: expectedOwnerID,
              authorizationSnapshot: permissionAuthorization)
          })
      else { return authorizedOwnerChangedResult() }
      guard
        isPermissionAuthorizationCurrent(
          expectedOwnerID,
          authorizationSnapshot: permissionAuthorization)
      else { return authorizedOwnerChangedResult() }
      let permType = toolCall.arguments["type"] as? String ?? "unknown"
      let granted = permissionToolResultGranted(result)
      if isOnboardingRequest {
        AnalyticsManager.shared.onboardingChatToolUsed(
          tool: "request_permission",
          properties: ["permission": permType, "result": granted ? "granted" : "pending"])
        if !granted {
          let callback = onPermissionPending
          DispatchQueue.main.async {
            publishPermissionPendingIfCurrent(
              permType,
              expectedOwnerID: expectedOwnerID,
              authorizationSnapshot: permissionAuthorization,
              callback: callback)
          }
        }
      }
      return result

    case .checkPermissionStatus:
      let permissionAuthorization = currentOwnerAuthorizationSnapshot
      let result = await executeCheckPermissionStatus(
        toolCall.arguments,
        expectedOwnerID: expectedOwnerID,
        authorizationSnapshot: permissionAuthorization)
      guard
        isPermissionAuthorizationCurrent(
          expectedOwnerID,
          authorizationSnapshot: permissionAuthorization)
      else { return authorizedOwnerChangedResult() }
      AnalyticsManager.shared.onboardingChatToolUsed(tool: "check_permission_status")
      return result

    case .scanFiles:
      AnalyticsManager.shared.onboardingChatToolUsed(tool: "scan_files")
      return await executeScanFiles(toolCall.arguments, expectedOwnerID: expectedOwnerID)

    case .setUserPreferences:
      let result = await executeSetUserPreferences(
        toolCall.arguments,
        expectedOwnerID: expectedOwnerID,
        api: backendAPIClient)
      guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
      var props: [String: Any] = [:]
      if let name = toolCall.arguments["name"] as? String {
        props["name_changed"] = true
        props["name"] = name
      }
      if let lang = toolCall.arguments["language"] as? String { props["language"] = lang }
      AnalyticsManager.shared.onboardingChatToolUsed(
        tool: "set_user_preferences", properties: props)
      return result

    case .askFollowup:
      let result = await executeAskFollowup(
        toolCall.arguments,
        expectedOwnerID: expectedOwnerID)
      guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
      let question = toolCall.arguments["question"] as? String ?? ""
      let optionCount = (toolCall.arguments["options"] as? [String])?.count ?? 0
      AnalyticsManager.shared.onboardingChatToolUsed(
        tool: "ask_followup",
        properties: ["question_length": question.count, "option_count": optionCount])
      return result

    case .completeOnboarding:
      if !OnboardingChatPersistence.isGoalCompleted {
        return
          "ERROR: Cannot complete onboarding yet. The user has NOT set their monthly goal. You MUST call ask_followup to ask about their top goal this month BEFORE calling complete_onboarding. Call get_email_insights first for context, then ask the goal question."
      }
      let result = await executeCompleteOnboarding(
        toolCall.arguments,
        expectedOwnerID: expectedOwnerID)
      guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
      AnalyticsManager.shared.onboardingChatToolUsed(tool: "complete_onboarding")
      return result

    case .saveKnowledgeGraph:
      let result = await executeSaveKnowledgeGraph(
        toolCall.arguments,
        expectedOwnerID: expectedOwnerID)
      guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
      let nodeCount = (toolCall.arguments["nodes"] as? [[String: Any]])?.count ?? 0
      let edgeCount = (toolCall.arguments["edges"] as? [[String: Any]])?.count ?? 0
      AnalyticsManager.shared.onboardingChatToolUsed(
        tool: "save_knowledge_graph", properties: ["nodes": nodeCount, "edges": edgeCount])
      return result

    case .getEmailInsights:
      let result = executeGetEmailInsights()
      AnalyticsManager.shared.onboardingChatToolUsed(
        tool: "get_email_insights",
        properties: [
          "has_email": emailInsightsText != nil, "has_calendar": calendarInsightsText != nil,
        ])
      return result

    case .captureScreen:
      return await executeCaptureScreen(
        context: telemetryContext,
        expectedOwnerID: expectedOwnerID)

    case .getWorkContext:
      return await executeGetWorkContext(
        toolCall.arguments,
        context: telemetryContext,
        expectedOwnerID: expectedOwnerID)

    case .searchContacts:
      return await executeSearchContacts(toolCall.arguments)

    case .listMessageChats:
      return await executeListMessageChats(toolCall.arguments)

    case .readMessageHistory:
      return await executeReadMessageHistory(toolCall.arguments)

    case .listMailMessages:
      return await executeListMailMessages(toolCall.arguments)

    // send_message and run_applescript actuate the machine. The kernel already
    // resolved a dispatch or scoped grant before dispatching here; the owner
    // bind below is the second gate, matching request_permission.
    case .sendMessage:
      guard
        let result = await performOwnerBoundAsyncPhysicalEffect(
          expectedOwnerID: expectedOwnerID,
          effect: { await executeSendMessage(toolCall.arguments) })
      else { return authorizedOwnerChangedResult() }
      return result

    case .runApplescript:
      guard
        let result = await performOwnerBoundAsyncPhysicalEffect(
          expectedOwnerID: expectedOwnerID,
          effect: { await executeRunAppleScript(toolCall.arguments) })
      else { return authorizedOwnerChangedResult() }
      return result

    case .fillCloudConnectorForm:
      guard
        let result = await performOwnerBoundAsyncPhysicalEffect(
          expectedOwnerID: expectedOwnerID,
          effect: {
            await CloudConnectorFormAutomation.fill(
              toolCall.arguments,
              expectedOwnerID: expectedOwnerID)
          })
      else { return authorizedOwnerChangedResult() }
      return result

    // Backend RAG/calendar tools — call Python backend /v1/tools/* endpoints
    case .getConversations, .searchConversations, .getMemories, .searchMemories, .getActionItems,
      .createActionItem, .updateActionItem, .createCalendarEvent:
      return await executeBackendTool(
        toolCall,
        runID: originatingRunId,
        attemptID: originatingAttemptId,
        surfaceKind: originatingSurfaceRef?.surfaceKind,
        expectedOwnerID: expectedOwnerID,
        api: backendAPIClient)

    case .getProductKb:
      return ProductKnowledgeTool.execute(arguments: toolCall.arguments)

    case .unhandled:
      if toolCall.name == "get_local_status" {
        return await executeLocalStatus(expectedOwnerID: expectedOwnerID)
      }
      if toolCall.name == "search_transcripts" {
        return await ChatLocalHybridTool.execute(
          toolCall.arguments, runID: originatingRunId, attemptID: originatingAttemptId,
          expectedOwnerID: expectedOwnerID, sourceKinds: [.transcriptChunk])
      }
      if toolCall.name == "web_search" {
        return await executeWebSearch(
          toolCall.arguments, expectedOwnerID: expectedOwnerID)
      }
      return "Unknown tool: \(toolCall.name)"
    }
  }

  private static func executeWebSearch(
    _ arguments: [String: Any],
    expectedOwnerID: String?
  ) async -> String {
    guard NegativeFeedbackRemediationFeature.isEnabled else {
      return "Unknown tool: web_search"
    }
    guard !AppState.isPaywalledEffective else {
      return "Web search is only available on paid Omi plans."
    }
    guard let query = arguments["query"] as? String, !query.isEmpty else {
      return "Error: query is required"
    }
    guard let expectedOwnerID else { return authorizedOwnerChangedResult() }
    do {
      return try await APIClient.shared.searchPublicWebForVoice(
        query: query,
        expectedOwnerID: expectedOwnerID)
    } catch {
      return "The web lookup failed. Please try again."
    }
  }

  private static func executeGetCanonicalGoals(
    _ arguments: [String: Any],
    runID: String?,
    attemptID: String?,
    expectedOwnerID: String?,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot?,
    api: APIClient
  ) async -> String {
    guard let expectedOwnerID, let authorizationSnapshot else { return authorizedOwnerChangedResult() }
    let includeEnded = (arguments["include_ended"] as? Bool) ?? false
    do {
      let goals = try await api.getCanonicalGoals(
        includeEnded: includeEnded,
        expectedOwnerId: expectedOwnerID,
        authorizationSnapshot: authorizationSnapshot
      )
      guard isExpectedOwnerCurrent(expectedOwnerID, authorizationSnapshot: authorizationSnapshot) else {
        return authorizedOwnerChangedResult()
      }
      let result = goals.prefix(20).map { goal -> [String: Any] in
        var value: [String: Any] = [
          "goal_id": goal.id,
          "title": goal.title,
          "status": goal.status.rawValue,
        ]
        if !goal.desiredOutcome.isEmpty { value["description"] = goal.desiredOutcome }
        if let focusRank = goal.focusRank { value["focus_rank"] = focusRank }
        return value
      }
      let data = try JSONSerialization.data(withJSONObject: ["goals": result])
      let text = String(data: data, encoding: .utf8) ?? #"{"goals":[]}"#
      let sources = goals.prefix(20).map { goal in
        APIClient.ToolSource(
          kind: ChatCitationReference.Kind.goal.rawValue,
          sourceID: goal.id,
          title: goal.title,
          preview: goal.desiredOutcome,
          createdAt: nil,
          momentTimestampMs: nil,
          appName: nil,
          url: nil)
      }
      let references = await ChatCitationProvenanceRegistry.shared.register(
        sources, runID: runID, attemptID: attemptID)
      return ChatCitationProvenanceRegistry.annotatedToolResult(text, references: references)
    } catch {
      return #"{"ok":false,"error":"canonical_goals_unavailable"}"#
    }
  }

  private static func executeCreateCanonicalGoal(
    _ arguments: [String: Any],
    controlGeneration: Int?,
    expectedOwnerID: String?,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot?,
    api: APIClient
  ) async -> String {
    guard let expectedOwnerID, let authorizationSnapshot, let controlGeneration else {
      return #"{"ok":false,"error":"chat_first_capability_unavailable"}"#
    }
    guard let input = canonicalGoalCreationInput(arguments) else {
      return #"{"ok":false,"error":"invalid_canonical_goal"}"#
    }
    do {
      let goal = try await api.createCanonicalGoal(
        title: input.title,
        desiredOutcome: input.desiredOutcome,
        whyItMatters: input.whyItMatters,
        successCriteria: input.successCriteria,
        accountGeneration: controlGeneration,
        idempotencyKey: "chat-first-goal:\(UUID().uuidString.lowercased())"
      )
      guard isExpectedOwnerCurrent(expectedOwnerID, authorizationSnapshot: authorizationSnapshot) else {
        return authorizedOwnerChangedResult()
      }
      let data = try JSONSerialization.data(
        withJSONObject: [
          "goal_id": goal.goalId,
          "title": goal.title,
          "status": goal.status.rawValue,
        ]
      )
      return String(data: data, encoding: .utf8) ?? #"{"ok":false,"error":"canonical_goal_unavailable"}"#
    } catch {
      return #"{"ok":false,"error":"canonical_goal_unavailable"}"#
    }
  }

  nonisolated static func isExpectedOwnerCurrent(
    _ expectedOwnerID: String?,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot? = nil
  ) -> Bool {
    if let authorization = authorizationSnapshot ?? ChatToolOwnerAuthorization.snapshot {
      return (expectedOwnerID == nil || authorization.ownerID == expectedOwnerID)
        && RuntimeOwnerIdentity.isAuthorizationCurrent(authorization)
    }
    guard let expectedOwnerID else { return true }
    return AuthorizedToolExecution.isOwnerCurrent(expectedOwnerID)
  }

  /// Permission onboarding is the one authorized signed-out tool path. A nil
  /// owner therefore needs its own fail-closed rule instead of the generic
  /// "no expected owner" behavior: it remains valid only while still signed
  /// out and outside an effective-owner transition.
  nonisolated static func isPermissionAuthorizationCurrent(
    _ expectedOwnerID: String?,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot?
  ) -> Bool {
    guard !Task.isCancelled else { return false }
    if let authorizationSnapshot {
      return (expectedOwnerID == nil || authorizationSnapshot.ownerID == expectedOwnerID)
        && RuntimeOwnerIdentity.isAuthorizationCurrent(authorizationSnapshot)
    }
    if let expectedOwnerID {
      return AuthorizedToolExecution.isOwnerCurrent(expectedOwnerID)
    }
    return !RuntimeOwnerIdentity.effectiveOwnerTransitionInProgress
      && RuntimeOwnerIdentity.currentOwnerId() == nil
  }

  /// Cancellation-aware adapter used by TCC callback APIs. The callback may
  /// still arrive after cancellation, but it can no longer resume or publish
  /// into the revoked owner-bound task.
  nonisolated static func awaitCancellablePermissionRequest<Value: Sendable>(
    _ register: @escaping @Sendable (@escaping @Sendable (Value) -> Void) -> Void
  ) async -> Value? {
    let state = CancellablePermissionContinuation<Value>()
    return await withTaskCancellationHandler {
      await withCheckedContinuation { continuation in
        state.install(continuation)
        guard !Task.isCancelled else {
          state.finish(nil)
          return
        }
        register { value in
          state.finish(value)
        }
      }
    } onCancel: {
      state.finish(nil)
    }
  }

  nonisolated static func awaitCancellableAsyncRequest<Value: Sendable>(
    _ operation: @escaping @Sendable () async -> Value
  ) async -> Value? {
    let state = CancellablePermissionContinuation<Value>()
    return await withTaskCancellationHandler {
      await withCheckedContinuation { continuation in
        state.install(continuation)
        guard !Task.isCancelled else {
          state.finish(nil)
          return
        }
        Task {
          state.finish(await operation())
        }
      }
    } onCancel: {
      state.finish(nil)
    }
  }

  nonisolated static func authorizedOwnerChangedResult() -> String {
    #"{"ok":false,"error":{"code":"authorized_execution_owner_changed","message":"The signed-in account changed while the authorized tool was executing."}}"#
  }

  @MainActor
  static func performOwnerBoundPhysicalEffect<T: Sendable>(
    expectedOwnerID: String?,
    ownerIsCurrent: (String?) -> Bool = { isExpectedOwnerCurrent($0) },
    effect: () -> T
  ) -> T? {
    guard ownerIsCurrent(expectedOwnerID) else { return nil }
    return effect()
  }

  @MainActor
  static func performOwnerBoundAsyncPhysicalEffect<T: Sendable>(
    expectedOwnerID: String?,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot? = nil,
    ownerIsCurrent: ((String?) -> Bool)? = nil,
    prepare: () async -> Void = {},
    effect: () async -> T
  ) async -> T? {
    let validateOwner =
      ownerIsCurrent ?? {
        isExpectedOwnerCurrent($0, authorizationSnapshot: authorizationSnapshot)
      }
    guard !Task.isCancelled, validateOwner(expectedOwnerID) else { return nil }
    await prepare()
    guard !Task.isCancelled, validateOwner(expectedOwnerID) else { return nil }
    let value = await effect()
    guard !Task.isCancelled, validateOwner(expectedOwnerID) else { return nil }
    return value
  }

  // MARK: - Physical Execution Preconditions

  nonisolated enum PhysicalExecutionPrecondition: Equatable {
    case satisfied
    case failed(String)
  }

  /// `screenHistoryAllowed` is the switch itself for Omi's own chat, voice, and agents. Only the
  /// local API an outside agent was connected to by hand passes something else.
  nonisolated static func physicalExecutionPrecondition(
    toolName: String,
    screenHistoryAllowed: Bool = isChatScreenshotSharingEnabled
  ) -> PhysicalExecutionPrecondition {
    switch toolName {
    case "capture_screen", "get_screenshot", "show_rewind_evidence":
      if isChatScreenshotSharingEnabled {
        return .satisfied
      }
      return .failed(
        executionPreconditionFailedMessage(
          toolName: toolName,
          reason: "screenshot_sharing_disabled",
          message:
            "Screenshot sharing is turned off. The user can enable \"Screen Sharing in Chat\" in Settings → Floating Bar to let Omi see the screen."
        ))

    case "semantic_search", "search_screen_history", "get_work_context":
      if screenHistoryAllowed {
        return .satisfied
      }
      return .failed(screenHistoryDisabledResult(toolName: toolName))

    default:
      return .satisfied
    }
  }

  /// User-facing grant for the screen in chat, voice, and dictation. Stored in
  /// UserDefaults so the nonisolated policy check can read it synchronously;
  /// absent key means enabled (default on).
  nonisolated static var isChatScreenshotSharingEnabled: Bool {
    UserDefaults.standard.object(forKey: DefaultsKey.chatScreenshotSharingEnabled.rawValue) == nil
      || UserDefaults.standard.bool(forKey: DefaultsKey.chatScreenshotSharingEnabled)
  }

  nonisolated static func executionPreconditionFailedMessage(
    toolName: String,
    reason: String,
    message: String
  ) -> String {
    let payload =
      [
        "ok": false,
        "code": "execution_precondition_failed",
        "reason": reason,
        "tool": toolName,
        "message": message,
      ] as [String: Any]
    guard
      let data = try? JSONSerialization.data(withJSONObject: payload, options: [.sortedKeys]),
      let json = String(data: data, encoding: .utf8)
    else {
      return "EXECUTION_PRECONDITION_FAILED: \(message)"
    }
    return "EXECUTION_PRECONDITION_FAILED: \(json)"
  }

  private nonisolated static func permissionRequiredMessage(
    toolName: String,
    permission: String,
    message: String
  ) -> String {
    let payload =
      [
        "ok": false,
        "code": "permission_required",
        "tool": toolName,
        "permission": permission,
        "message": message,
        "next_tool": "request_permission",
        "next_tool_arguments": ["type": permission],
      ] as [String: Any]
    guard
      let data = try? JSONSerialization.data(withJSONObject: payload, options: [.sortedKeys]),
      let json = String(data: data, encoding: .utf8)
    else {
      return "PERMISSION_REQUIRED: \(message)"
    }
    return "PERMISSION_REQUIRED: \(json)"
  }

  /// Execute multiple tool calls and return results keyed by tool name
  static func executeAll(_ toolCalls: [ToolCall]) async -> [String: String] {
    var results: [String: String] = [:]

    for call in toolCalls {
      results[call.name] = await execute(call)
    }

    return results
  }

  // MARK: - Screen Capture

  /// Capture the current screen and return the file path
  private static func executeCaptureScreen(
    context: ScreenContextTelemetryContext,
    expectedOwnerID: String?
  ) async -> String {
    guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
    if let refusal = captureRefusedForExcludedApp(context: context) { return refusal }
    guard CGPreflightScreenCaptureAccess() else {
      ScreenContextToolTelemetry.trackToolResult(
        toolName: "capture_screen",
        context: context,
        ok: false,
        failureCode: .permissionDenied,
        permissionTCCGranted: false
      )
      return permissionRequiredMessage(
        toolName: "capture_screen",
        permission: "screen_recording",
        message:
          "Screen Recording permission is not granted. Tell the user Omi cannot see their current screen yet and ask whether they want to grant access. Call request_permission with type=screen_recording only after they explicitly request or affirm it."
      )
    }
    guard
      let capture = performOwnerBoundPhysicalEffect(
        expectedOwnerID: expectedOwnerID,
        effect: { ScreenCaptureManager.captureScreenWithDetailTiles() }) ?? nil
    else {
      guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
      ScreenContextToolTelemetry.trackToolResult(
        toolName: "capture_screen",
        context: context,
        ok: false,
        failureCode: .captureFailed,
        permissionTCCGranted: true
      )
      return "Error: Failed to capture screen"
    }
    ScreenContextToolTelemetry.trackToolResult(
      toolName: "capture_screen",
      context: context,
      ok: true,
      permissionTCCGranted: true
    )
    return captureScreenToolResult(
      fullPath: capture.fullImageURL.path,
      tiles: capture.tiles.map { (label: $0.label, rect: $0.rect, path: $0.url.path) }
    )
  }

  private static func executeShowRewindEvidence(
    _ arguments: [String: Any],
    context: ScreenContextTelemetryContext,
    surface: AgentSurfaceReference?,
    sessionID: String?,
    runID: String?,
    attemptID: String?,
    capabilityRef: String?,
    controlGeneration: Int?,
    expectedOwnerID: String?,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot?
  ) async -> String {
    guard
      let expectedOwnerID,
      let authorizationSnapshot,
      let surface,
      surface.surfaceKind == "main_chat",
      let sessionID,
      let runID,
      let attemptID,
      let capabilityRef,
      let controlGeneration,
      controlGeneration >= 0,
      isExpectedOwnerCurrent(expectedOwnerID, authorizationSnapshot: authorizationSnapshot)
    else { return authorizedOwnerChangedResult() }
    let rawID = arguments["screenshot_id"]
    let screenshotID: Int64?
    if let value = rawID as? Int64 {
      screenshotID = value
    } else if let value = rawID as? Int {
      screenshotID = Int64(value)
    } else if let value = rawID as? Double, value.rounded() == value {
      screenshotID = Int64(value)
    } else if let value = rawID as? String {
      screenshotID = Int64(value.trimmingCharacters(in: .whitespacesAndNewlines))
    } else {
      screenshotID = nil
    }
    guard let screenshotID, screenshotID >= 0 else {
      return "Error: screenshot_id is required"
    }

    do {
      guard let screenshot = try await RewindDatabase.shared.getScreenshot(id: screenshotID) else {
        ScreenContextToolTelemetry.trackToolResult(
          toolName: "show_rewind_evidence",
          context: context,
          ok: false,
          failureCode: .imageUnavailable,
          permissionTCCGranted: CGPreflightScreenCaptureAccess())
        return "Error: Screenshot not found"
      }
      if let refusal = storedScreenshotRefusal(screenshot) { return "Error: \(refusal)" }
      let data: Data
      do {
        data = try await RewindStorage.shared.loadScreenshotData(for: screenshot)
      } catch {
        try await RewindStorage.shared.initialize()
        data = try await RewindStorage.shared.loadScreenshotData(for: screenshot)
      }
      guard isExpectedOwnerCurrent(expectedOwnerID, authorizationSnapshot: authorizationSnapshot) else {
        return authorizedOwnerChangedResult()
      }
      // Journal resources must survive cache eviction, and their paths must
      // never alias across signed-in owners. Hashing the owner and attempt
      // keeps raw account IDs out of the filesystem while preserving a stable
      // snapshot for this exact producing turn.
      let ownerDigest = SHA256.hash(data: Data(expectedOwnerID.utf8))
        .prefix(12)
        .map { String(format: "%02x", $0) }
        .joined()
      let evidenceDigest = SHA256.hash(
        data: Data("\(attemptID)\u{0}\(screenshotID)".utf8)
      )
      .prefix(12)
      .map { String(format: "%02x", $0) }
      .joined()
      let applicationSupport = try FileManager.default.url(
        for: .applicationSupportDirectory,
        in: .userDomainMask,
        appropriateFor: nil,
        create: true
      )
      let evidenceRoot =
        applicationSupport
        .appendingPathComponent("Omi", isDirectory: true)
        .appendingPathComponent("ChatEvidence", isDirectory: true)
        .appendingPathComponent(ownerDigest, isDirectory: true)
      try FileManager.default.createDirectory(
        at: evidenceRoot,
        withIntermediateDirectories: true,
        attributes: [.posixPermissions: NSNumber(value: Int16(0o700))]
      )
      try FileManager.default.setAttributes(
        [.posixPermissions: NSNumber(value: Int16(0o700))],
        ofItemAtPath: evidenceRoot.path
      )
      let outputURL = evidenceRoot.appendingPathComponent("rewind-\(evidenceDigest).jpg")
      try data.write(to: outputURL, options: .atomic)
      try FileManager.default.setAttributes(
        [.posixPermissions: NSNumber(value: Int16(0o600))],
        ofItemAtPath: outputURL.path
      )
      let resource = ChatResource.localGeneratedFile(
        id: "rewind-evidence:\(evidenceDigest)",
        title: "Rewind evidence",
        subtitle: "Screenshot evidence",
        mimeType: "image/jpeg",
        uri: outputURL.absoluteString
      )
      _ = try await AgentRuntimeProcess.shared.appendChatFirstEvidence(
        clientId: "chat-first-rewind-evidence",
        surface: surface,
        ownerID: expectedOwnerID,
        sessionID: sessionID,
        runID: runID,
        attemptID: attemptID,
        capabilityRef: capabilityRef,
        controlGeneration: controlGeneration,
        resource: resource,
        authorizationSnapshot: authorizationSnapshot
      )
      ScreenContextToolTelemetry.trackToolResult(
        toolName: "show_rewind_evidence",
        context: context,
        ok: true,
        imageBytes: data.count,
        permissionTCCGranted: CGPreflightScreenCaptureAccess())
      let reference = await ChatCitationProvenanceRegistry.shared.register(
        kind: .screenshot,
        sourceID: String(screenshotID),
        title: screenshot.windowTitle ?? screenshot.appName,
        preview: screenshot.ocrText ?? "Screenshot evidence",
        createdAt: ISO8601DateFormatter().string(from: screenshot.timestamp),
        appName: screenshot.appName,
        runID: runID,
        attemptID: attemptID)
      return ChatCitationProvenanceRegistry.annotatedToolResult(
        #"{"ok":true,"evidence_attached":true}"#,
        references: reference.map { [$0] } ?? [])
    } catch {
      ScreenContextToolTelemetry.trackToolResult(
        toolName: "show_rewind_evidence",
        context: context,
        ok: false,
        failureCode: .imageUnavailable,
        permissionTCCGranted: CGPreflightScreenCaptureAccess())
      return "Error: Failed to load screenshot evidence"
    }
  }

  /// Format the capture_screen tool result: the full-screen path first (the
  /// original single-line contract), then native-resolution detail tiles. Vision
  /// APIs downscale a full-Retina frame until dense UI text (product titles,
  /// prices, labels) is illegible — the model then guesses instead of reading.
  /// The tile listing tells it where to re-read at native sharpness. Pure and
  /// nonisolated so it is hermetically testable.
  nonisolated static func captureScreenToolResult(
    fullPath: String,
    tiles: [(label: String, rect: CGRect, path: String)]
  ) -> String {
    guard !tiles.isEmpty else { return fullPath }
    var lines = [fullPath]
    lines.append("")
    lines.append(
      "Detail tiles (native resolution). The full screenshot above gets downscaled before you see it, "
        + "which can make small text unreadable. Before quoting or relying on small on-screen text "
        + "(titles, prices, sizes, labels) or choosing between similar-looking items, Read the tile "
        + "covering that part of the screen and take the exact text from it:")
    for tile in tiles {
      let r = tile.rect
      lines.append(
        "- \(tile.label) (x \(Int(r.minX))-\(Int(r.maxX)), y \(Int(r.minY))-\(Int(r.maxY))): \(tile.path)")
    }
    return lines.joined(separator: "\n")
  }

  private static func executeGetWorkContext(
    _ arguments: [String: Any],
    context: ScreenContextTelemetryContext,
    expectedOwnerID: String?
  ) async -> String {
    guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
    let payloadBox = await ScreenContextWorkContextBuilder.payloadBox(arguments: RuntimeJSONPayloadBox(arguments))
    let payload = payloadBox.value
    guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
    let telemetry = ScreenContextWorkContextBuilder.telemetryValues(from: payload)
    ScreenContextToolTelemetry.trackToolResult(
      toolName: "get_work_context",
      context: context,
      ok: telemetry.ok && telemetry.screenNowAvailable == true,
      failureCode: telemetry.failureCode,
      screenNowAvailable: telemetry.screenNowAvailable,
      timelineCount: telemetry.timelineCount,
      latestCaptureAgeSeconds: telemetry.latestCaptureAgeSeconds,
      hasOCRPreview: telemetry.hasOCRPreview,
      imageBytes: telemetry.imageBytes,
      permissionTCCGranted: CGPreflightScreenCaptureAccess()
    )
    guard
      let data = try? JSONSerialization.data(withJSONObject: payload, options: [.prettyPrinted, .sortedKeys]),
      let json = String(data: data, encoding: .utf8)
    else {
      return #"{"ok":false,"name":"get_work_context","failure_code":"unknown"}"#
    }
    return json
  }

  // MARK: - SQL Execution

  /// Blocked SQL keywords that are never allowed
  private static let blockedKeywords: Set<String> = [
    "DROP", "ALTER", "CREATE", "PRAGMA", "ATTACH", "DETACH", "VACUUM",
  ]

  /// Execute a SQL query on omi.db
  private static func executeSQL(
    _ args: [String: Any],
    expectedOwnerID: String?,
    screenHistoryAllowed: Bool
  ) async -> String {
    return await executeSQL(
      args, dbQueue: nil, expectedOwnerID: expectedOwnerID, screenHistoryAllowed: screenHistoryAllowed)
  }

  static func executeSQL(
    _ args: [String: Any],
    dbQueue: DatabasePool?,
    expectedOwnerID: String?,
    timeZone: TimeZone = .current,
    screenHistoryAllowed: Bool = isChatScreenshotSharingEnabled
  ) async -> String {
    guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
    guard let query = args["query"] as? String, !query.isEmpty else {
      return "Error: query is required"
    }
    let parameters: [String]
    if let providedParameters = args["parameters"] {
      guard let values = providedParameters as? [String] else {
        return "Error: parameters must be an array of strings"
      }
      parameters = values
    } else {
      parameters = []
    }

    let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
    let upper = trimmed.uppercased()
    let readOnly = (args["read_only"] as? Bool) == true

    // Block dangerous keywords
    for keyword in blockedKeywords {
      // Match keyword at word boundary (start of string or after whitespace/punctuation)
      if upper.range(of: "\\b\(keyword)\\b", options: .regularExpression) != nil {
        return "Error: \(keyword) statements are not allowed"
      }
    }

    // Block multi-statement queries (semicolon followed by another statement)
    let statements = trimmed.components(separatedBy: ";")
      .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
      .filter { !$0.isEmpty }
    if statements.count > 1 {
      return "Error: multi-statement queries are not allowed. Send one statement at a time."
    }

    // Determine query type
    let isSelect = upper.hasPrefix("SELECT") || upper.hasPrefix("WITH")
    let isInsert = upper.hasPrefix("INSERT")
    let isUpdate = upper.hasPrefix("UPDATE")
    let isDelete = upper.hasPrefix("DELETE")
    if readOnly && !isReadOnlySQLStatement(trimmed) {
      return "Error: this SQL surface is read-only. Use SELECT or read-only WITH queries."
    }

    // Block UPDATE/DELETE without WHERE
    if (isUpdate || isDelete) && !upper.contains("WHERE") {
      return "Error: \(isUpdate ? "UPDATE" : "DELETE") without WHERE clause is not allowed"
    }

    guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
    let databaseQueue: DatabasePool
    if let dbQueue {
      databaseQueue = dbQueue
    } else if let dbQueue = await RewindDatabase.shared.getDatabaseQueue() {
      databaseQueue = dbQueue
    } else {
      return "Error: database not available"
    }

    do {
      if isSelect {
        return try await executeSelectQuery(
          trimmed,
          upper: upper,
          parameters: parameters,
          dbQueue: databaseQueue,
          expectedOwnerID: expectedOwnerID,
          timeZone: timeZone,
          screenHistoryAllowed: screenHistoryAllowed)
      } else if !readOnly && (isInsert || isUpdate || isDelete) {
        return try await executeWriteQuery(
          trimmed,
          parameters: parameters,
          dbQueue: databaseQueue,
          expectedOwnerID: expectedOwnerID,
          screenHistoryAllowed: screenHistoryAllowed)
      } else {
        return "Error: only SELECT, INSERT, UPDATE, DELETE statements are allowed"
      }
    } catch {
      logError("Tool execute_sql failed", error: error)
      return "Error: The local database could not complete that query."
    }
  }

  nonisolated static func isReadOnlySQLStatement(_ query: String) -> Bool {
    let keywordSQL = sqlForKeywordScan(query)
    let upper = keywordSQL.trimmingCharacters(in: .whitespacesAndNewlines).uppercased()
    guard upper.hasPrefix("SELECT") || upper.hasPrefix("WITH") else {
      return false
    }
    for keyword in ["INSERT", "UPDATE", "DELETE", "REPLACE"] {
      if upper.range(of: "\\b\(keyword)\\b", options: .regularExpression) != nil {
        return false
      }
    }
    return true
  }

  private nonisolated static func sqlForKeywordScan(_ query: String) -> String {
    var result = ""
    var index = query.startIndex

    while index < query.endIndex {
      let character = query[index]
      let next = query.index(after: index)
      let nextCharacter = next < query.endIndex ? query[next] : nil

      if character == "-", nextCharacter == "-" {
        index = next
        while index < query.endIndex, query[index] != "\n" {
          index = query.index(after: index)
        }
        result.append(" ")
        continue
      }

      if character == "/", nextCharacter == "*" {
        index = query.index(after: next)
        while index < query.endIndex {
          let after = query.index(after: index)
          if query[index] == "*", after < query.endIndex, query[after] == "/" {
            index = query.index(after: after)
            break
          }
          index = after
        }
        result.append(" ")
        continue
      }

      if character == "'" || character == "\"" || character == "`" {
        index = skipQuotedSQLToken(in: query, from: index, closing: character)
        result.append(" ")
        continue
      }

      if character == "[" {
        index = skipQuotedSQLToken(in: query, from: index, closing: "]")
        result.append(" ")
        continue
      }

      result.append(character)
      index = next
    }

    return result
  }

  private nonisolated static func skipQuotedSQLToken(in query: String, from start: String.Index, closing: Character)
    -> String.Index
  {
    var index = query.index(after: start)
    while index < query.endIndex {
      let character = query[index]
      let next = query.index(after: index)
      if character == closing {
        if next < query.endIndex, query[next] == closing {
          index = query.index(after: next)
          continue
        }
        return next
      }
      index = next
    }
    return query.endIndex
  }

  /// Execute a SELECT query and format results as text
  private static func executeSelectQuery(
    _ query: String,
    upper: String,
    parameters: [String],
    dbQueue: DatabasePool,
    expectedOwnerID: String?,
    timeZone: TimeZone,
    screenHistoryAllowed: Bool
  )
    async throws -> String
  {
    guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
    // Auto-append LIMIT 200 if no LIMIT clause
    var finalQuery = query
    if !upper.contains("LIMIT") {
      // Remove trailing semicolon if present
      if finalQuery.hasSuffix(";") {
        finalQuery = String(finalQuery.dropLast())
      }
      finalQuery += " LIMIT 200"
    }

    let query = finalQuery
    let formatted = try await dbQueue.read { db -> (text: String, count: Int?) in
      let statement: Statement
      switch try authorizedStatement(query, parameters: parameters, in: db, screenHistoryAllowed: screenHistoryAllowed)
      {
      case .allowed(let allowed): statement = allowed
      case .refused(let refusal): return (refusal, nil)
      }
      let rows = try Row.fetchAll(statement)
      return SQLQueryResultProjection.format(rows: rows, query: query, timeZone: timeZone)
    }
    guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
    guard let count = formatted.count else { return formatted.text }

    log("Tool execute_sql returned \(count) rows")
    return formatted.text
  }

  /// Execute a write (INSERT/UPDATE/DELETE) query
  static func executeWriteQuery(
    _ query: String,
    parameters: [String] = [],
    dbQueue: DatabasePool,
    expectedOwnerID: String?,
    screenHistoryAllowed: Bool = isChatScreenshotSharingEnabled,
    ownerIsCurrent: @escaping @Sendable (String?) -> Bool = { isExpectedOwnerCurrent($0) }
  ) async throws
    -> String
  {
    guard ownerIsCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
    let authorization = LocalMutationAuthorization {
      ownerIsCurrent(expectedOwnerID)
    }
    let written: (changes: Int, refusal: String?)
    do {
      written = try await authorization.withCommitLeaseSuppressingSupersededResult {
        try await dbQueue.write { db -> (changes: Int, refusal: String?) in
          try authorization.require()
          switch try authorizedStatement(
            query, parameters: parameters, in: db, screenHistoryAllowed: screenHistoryAllowed)
          {
          case .allowed(let statement): try statement.execute()
          case .refused(let refusal): return (0, refusal)
          }
          try authorization.require()
          return (db.changesCount, nil)
        }
      }
    } catch LocalMutationAuthorizationError.revoked {
      return authorizedOwnerChangedResult()
    }
    guard ownerIsCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
    if let refusal = written.refusal { return refusal }
    let changes = written.changes

    log("Tool execute_sql write: \(changes) row(s) affected")

    // If the query modified the action_items table, refresh TasksStore from local cache
    let completedPostCommitEffects = await executeOwnerBoundSQLPostCommitEffects(
      changes: changes,
      query: query,
      expectedOwnerID: expectedOwnerID,
      reloadTasks: {
        await TasksStore.shared.reloadFromLocalCache(
          expectedOwnerID: expectedOwnerID,
          authorizationSnapshot: currentOwnerAuthorizationSnapshot)
      },
      retryUnsyncedTasks: {
        await TasksStore.shared.retryUnsyncedItems(
          includeRecent: true,
          expectedOwnerID: expectedOwnerID,
          authorizationSnapshot: currentOwnerAuthorizationSnapshot)
      })
    guard completedPostCommitEffects else { return authorizedOwnerChangedResult() }

    return "OK: \(changes) row(s) affected"
  }

  static func executeOwnerBoundSQLPostCommitEffects(
    changes: Int,
    query: String,
    expectedOwnerID: String?,
    ownerIsCurrent: (String?) -> Bool = { isExpectedOwnerCurrent($0) },
    reloadTasks: () async -> Void,
    retryUnsyncedTasks: () async -> Void
  ) async -> Bool {
    guard ownerIsCurrent(expectedOwnerID) else { return false }
    guard changes > 0 else { return true }
    let upper = query.uppercased()
    guard upper.contains("ACTION_ITEMS") else { return true }
    log("Tool execute_sql: action_items modified, refreshing TasksStore")
    await reloadTasks()
    guard ownerIsCurrent(expectedOwnerID) else { return false }
    if upper.contains("INSERT") {
      await retryUnsyncedTasks()
      guard ownerIsCurrent(expectedOwnerID) else { return false }
    }
    return true
  }

  /// Backend tools that write the user's tasks to the server. Unlike the local
  /// `execute_sql` write path (handled above), the `create_action_item` /
  /// `update_action_item` backend tools had no post-write refresh — so an
  /// agent-created task was persisted on the server but never pulled into the
  /// local TasksStore, leaving it invisible in the task list until a manual
  /// reload (while the "+" button, which writes through TasksStore, showed up
  /// immediately). Returns false when the expected owner is no longer current.
  static func backendToolWritesTasks(_ toolName: String) -> Bool {
    toolName == "create_action_item" || toolName == "update_action_item"
  }

  /// A task finished in chat is finished on this Mac too, so a repeating one gets its next occurrence.
  private static func finishingTask(
    _ id: String, when finishes: Bool, update: () async throws -> APIClient.ToolResponse
  ) async throws -> APIClient.ToolResponse {
    guard finishes, let authorization = currentOwnerAuthorizationSnapshot else { return try await update() }
    struct Refused: Error { let response: APIClient.ToolResponse }
    var response: APIClient.ToolResponse?
    do {
      try await TasksStore.shared.finishTask(id: id, authorizationSnapshot: authorization) {
        let answer = try await update()
        if answer.isError { throw Refused(response: answer) }
        response = answer
      }
    } catch let refused as Refused {
      return refused.response
    }
    guard let response else { throw CancellationError() }
    return response
  }

  static func executeBackendTaskWritePostEffects(
    toolName: String,
    expectedOwnerID: String?,
    ownerIsCurrent: (String?) -> Bool = { isExpectedOwnerCurrent($0) },
    refreshTasksFromServer: () async -> Void
  ) async -> Bool {
    guard backendToolWritesTasks(toolName) else { return true }
    guard ownerIsCurrent(expectedOwnerID) else { return false }
    log("Tool \(toolName): backend task write, refreshing TasksStore from server")
    await refreshTasksFromServer()
    return ownerIsCurrent(expectedOwnerID)
  }

  // MARK: - Local Status

  private static func executeLocalStatus(expectedOwnerID: String?) async -> String {
    guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
    guard await RewindDatabase.shared.getDatabaseQueue() != nil else {
      return """
        {
          "ok": false,
          "mode": "local_omi_desktop",
          "database_available": false,
          "screen_history_available": false,
          "local_affordances": \(localAffordancesJSON()),
          "message": "Omi Desktop is running, but the local database is not available yet."
        }
        """
    }
    guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }

    do {
      let stats = try await RewindDatabase.shared.getStats()
      guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
      let formatter = ISO8601DateFormatter()
      let payload: [String: Any] = [
        "ok": true,
        "mode": "local_omi_desktop",
        "database_available": true,
        "screen_history_available": stats.total > 0,
        "screenshot_count": stats.total,
        "indexed_screenshot_count": stats.indexed,
        "oldest_capture_at": stats.oldestDate.map { formatter.string(from: $0) } ?? NSNull(),
        "latest_capture_at": stats.newestDate.map { formatter.string(from: $0) } ?? NSNull(),
        "local_affordances": localAffordances,
        "recommended_first_tools": [
          "search_screen_history for fuzzy Rewind/OCR questions",
          "get_screenshot after a search result returns a screenshot_id",
          "get_daily_recap for today/yesterday/this week",
          "execute_sql for exact read-only local database questions",
        ],
      ]
      guard
        let data = try? JSONSerialization.data(withJSONObject: payload, options: [.prettyPrinted, .sortedKeys]),
        let json = String(data: data, encoding: .utf8)
      else {
        return "Local Omi Desktop is available. Screenshots: \(stats.total), indexed: \(stats.indexed)."
      }
      return json
    } catch {
      logError("Tool get_local_status failed", error: error)
      return """
        {
          "ok": false,
          "mode": "local_omi_desktop",
          "database_available": false,
          "screen_history_available": false,
          "local_affordances": \(localAffordancesJSON()),
          "message": "Failed to read local Omi status: \(error.localizedDescription)"
        }
        """
    }
  }

  private static let localAffordances = [
    "Rewind screen history and OCR search",
    "raw screenshot image retrieval by screenshot_id",
    "local transcription and conversation tables",
    "read-only SQL over the local Omi Desktop database",
    "daily activity recaps",
    "indexed files and app/window activity",
    "local goals and progress data",
    "local task search, completion, and deletion",
  ]

  private static func localAffordancesJSON() -> String {
    guard
      let data = try? JSONSerialization.data(withJSONObject: localAffordances, options: [.sortedKeys]),
      let json = String(data: data, encoding: .utf8)
    else {
      return "[]"
    }
    return json
  }

  // MARK: - Daily Recap

  /// Get a pre-formatted daily activity recap
  static func executeDailyRecap(
    _ args: [String: Any],
    runID: String?,
    attemptID: String?,
    expectedOwnerID: String?,
    screenHistoryAllowed: Bool
  ) async -> String {
    guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
    let daysAgo = max(0, (args["days_ago"] as? Int) ?? 1)
    let dateLabel = daysAgo == 0 ? "Today" : daysAgo == 1 ? "Yesterday" : "Past \(daysAgo) days"

    guard let dbQueue = await RewindDatabase.shared.getDatabaseQueue() else {
      return "Error: database not available"
    }
    guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }

    // UTC-vs-UTC: local midnight converted back to UTC so "today" does not shift by offset.
    let lowerBound = DesktopChatTimestampFormat.SQLDayBounds.startAsUTC(daysAgo: daysAgo)
    let upperBound = DesktopChatTimestampFormat.SQLDayBounds.exclusiveEndAsUTC(daysAgo: daysAgo)

    let excludedApps = ScreenSharingGate.excludedApps
    let excludedMarks = databaseQuestionMarks(count: excludedApps.count)
    let excludedNames = StatementArguments(excludedApps)

    do {
      let result = try await dbQueue.read { db in
        // Q1: App usage. The screen-derived parts (apps, focus, observations) stay out of the
        // recap when screen sharing is off.
        let apps =
          !screenHistoryAllowed
          ? []
          : try Row.fetchAll(
            db,
            sql: DesktopChatTimestampFormat.appUsageSQL(
              from: lowerBound, to: upperBound, excludedAppMarks: excludedMarks),
            arguments: excludedNames)

        // Q2: Conversations
        let convos = try Row.fetchAll(
          db,
          sql: """
            SELECT backendId, title, overview, emoji, category, startedAt, finishedAt,
                ROUND((julianday(finishedAt) - julianday(startedAt)) * 1440, 1) as duration_min
            FROM transcription_sessions
            WHERE startedAt >= \(lowerBound)
                AND startedAt < \(upperBound)
                AND deleted = 0 AND discarded = 0
            ORDER BY startedAt DESC
            """)

        // Q3: Action items
        let tasks = try Row.fetchAll(
          db,
          sql: """
            SELECT backendId, description, completed, priority, createdAt FROM action_items
            WHERE createdAt >= \(lowerBound)
                AND createdAt < \(upperBound)
                AND deleted = 0
            ORDER BY createdAt DESC
            """)

        // Q4: Focus sessions
        let focusSessions =
          !screenHistoryAllowed
          ? []
          : try Row.fetchAll(
            db,
            sql: """
              SELECT status, appOrSite, description, durationSeconds FROM focus_sessions
              WHERE createdAt >= \(lowerBound)
                  AND createdAt < \(upperBound) AND appOrSite NOT IN (\(excludedMarks))
                  AND NOT EXISTS (
                    SELECT 1 FROM screenshots s
                    WHERE s.id = focus_sessions.screenshotId AND s.appName IN (\(excludedMarks)))
              ORDER BY createdAt DESC
              """, arguments: excludedNames + excludedNames)

        // Q5: Memories created
        let memories = try Row.fetchAll(
          db,
          sql: """
            SELECT backendId, content, category, source FROM memories
            WHERE createdAt >= \(lowerBound)
                AND createdAt < \(upperBound)
                AND deleted = 0
            ORDER BY createdAt DESC
            """)

        // Q6: Observations (screen context summaries)
        let observations =
          !screenHistoryAllowed
          ? []
          : try Row.fetchAll(
            db,
            sql: """
              SELECT appName, currentActivity, contextSummary FROM observations
              WHERE createdAt >= \(lowerBound)
                  AND createdAt < \(upperBound) AND appName NOT IN (\(excludedMarks))
              ORDER BY createdAt DESC
              LIMIT 20
              """, arguments: excludedNames)

        var sources = [DailyRecapSource]()
        var typedSections = [
          DailyRecapSection(
            name: "summary",
            total: 1,
            items: [
              DailyRecapItem(
                title: "\(dateLabel) recap",
                summary: screenHistoryAllowed
                  ? nil : "Apps, focus, and screen activity are left out. \(screenHistoryDisabledMessage)")
            ])
        ]
        func note(
          kind: ChatCitationReference.Kind,
          sourceID: String?,
          title: String,
          preview: String
        ) -> String {
          let trimmed = sourceID?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
          guard !trimmed.isEmpty else { return "" }
          sources.append(
            DailyRecapSource(
              kind: kind.rawValue,
              sourceID: trimmed,
              title: title,
              preview: preview))
          return " {{cite:\(sources.count)}}"
        }

        let timeZone = TimeZone.current
        func localTime(_ column: String, _ row: Row) -> String {
          DesktopChatTimestampFormat.formatSQLCell(column: column, value: row[column], timeZone: timeZone) ?? ""
        }

        var appItems = [DailyRecapItem]()
        if !apps.isEmpty {
          for app in apps {
            let name = app["appName"] as? String ?? "Unknown"
            let minutes = app["minutes"] as? Double ?? 0
            let screenshots = Self.rowInt(app["screenshots"]) ?? 0
            appItems.append(
              DailyRecapItem(
                title: name,
                minutes: minutes,
                captures: screenshots,
                firstSeenAt: localTime("firstSeenAt", app),
                lastSeenAt: localTime("lastSeenAt", app)))
          }
        }
        typedSections.append(DailyRecapSection(name: "apps", total: apps.count, items: appItems))

        var conversationItems = [DailyRecapItem]()
        if !convos.isEmpty {
          for convo in convos {
            let title = convo["title"] as? String ?? "Untitled"
            let overview = convo["overview"] as? String ?? "No summary"
            let emoji = convo["emoji"] as? String ?? ""
            let durMin = convo["duration_min"] as? Double ?? 0
            let marker = note(
              kind: .conversation,
              sourceID: convo["backendId"] as? String,
              title: title,
              preview: overview)
            conversationItems.append(
              DailyRecapItem(
                title: title,
                summary: overview,
                minutes: durMin,
                emoji: emoji,
                sourceId: convo["backendId"] as? String ?? "",
                citationMarker: marker.trimmingCharacters(in: .whitespaces),
                createdAt: localTime("startedAt", convo)))
          }
        }
        typedSections.append(
          DailyRecapSection(name: "conversations", total: convos.count, items: conversationItems))

        var taskItems = [DailyRecapItem]()
        if !tasks.isEmpty {
          for task in tasks {
            let desc = task["description"] as? String ?? ""
            let completed = (Self.rowInt(task["completed"]) ?? 0) == 1
            let priority = task["priority"] as? String ?? ""
            let marker = note(
              kind: .task,
              sourceID: task["backendId"] as? String,
              title: desc,
              preview: desc)
            taskItems.append(
              DailyRecapItem(
                title: desc,
                sourceId: task["backendId"] as? String ?? "",
                citationMarker: marker.trimmingCharacters(in: .whitespaces),
                createdAt: localTime("createdAt", task),
                completed: completed,
                priority: priority))
          }
        }
        typedSections.append(DailyRecapSection(name: "tasks", total: tasks.count, items: taskItems))

        // Focus sessions
        let focusItems = focusSessions.map { session in
          DailyRecapItem(
            title: session["appOrSite"] as? String ?? "",
            summary: session["description"] as? String ?? "",
            status: session["status"] as? String ?? "",
            durationSeconds: Self.rowInt(session["durationSeconds"]) ?? 0)
        }
        typedSections.append(
          DailyRecapSection(name: "focus", total: focusSessions.count, items: focusItems))

        // Memories
        var memoryItems = [DailyRecapItem]()
        if !memories.isEmpty {
          for memory in memories {
            let content = memory["content"] as? String ?? ""
            let category = memory["category"] as? String ?? ""
            let marker = note(
              kind: .memory,
              sourceID: memory["backendId"] as? String,
              title: content,
              preview: content)
            memoryItems.append(
              DailyRecapItem(
                title: content,
                summary: content,
                sourceId: memory["backendId"] as? String ?? "",
                citationMarker: marker.trimmingCharacters(in: .whitespaces),
                category: category))
          }
        }
        typedSections.append(
          DailyRecapSection(name: "memories", total: memories.count, items: memoryItems))

        // Observations (context summaries)
        let observationItems = observations.map { observation in
          DailyRecapItem(
            title: observation["appName"] as? String ?? "",
            summary: observation["currentActivity"] as? String ?? "",
            context: observation["contextSummary"] as? String ?? "")
        }
        typedSections.append(
          DailyRecapSection(name: "observations", total: observations.count, items: observationItems))

        log(
          "Tool get_daily_recap: \(apps.count) apps, \(convos.count) convos, \(tasks.count) tasks, \(focusSessions.count) focus, \(memories.count) memories, \(observations.count) observations"
        )
        return DailyRecapReadResult(
          sources: sources,
          totals: [
            "summary": 1,
            "apps": apps.count,
            "conversations": convos.count,
            "tasks": tasks.count,
            "focus": focusSessions.count,
            "memories": memories.count,
            "observations": observations.count,
          ],
          sections: typedSections)
      }
      guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
      let references = await ChatCitationProvenanceRegistry.shared.register(
        result.sources.map(\.toolSource), runID: runID, attemptID: attemptID)
      let typedResult = typedDailyRecapToolResult(result)
      return resolvingCitationMarkers(in: typedResult, references: references)
    } catch {
      logError("Tool get_daily_recap failed", error: error)
      return "Error: \(error.localizedDescription)"
    }
  }

  // MARK: - Semantic Search

  struct ScreenHistorySearchResult: Sendable {
    let screenshotId: Int64
    let score: Double
    let relevance: String
    let isLocal: Bool
  }

  struct SemanticSearchDependencies: Sendable {
    var runtime: LocalEmbeddingRuntime = .makeDefault()
    var policy: ScreenEmbeddingPolicy? = nil
    var legacySearch:
      @Sendable (String, Date, Date, String?, Int) async throws -> [(screenshotId: Int64, similarity: Float)] = {
        query, start, end, app, topK in
        try await OCREmbeddingService.shared.searchSimilar(
          query: query, startDate: start, endDate: end, appFilter: app, topK: topK)
      }
    var textSearch: @Sendable (String, Date, Date, String?, Int) async throws -> [Screenshot] = {
      query, start, end, app, limit in
      try await RewindDatabase.shared.search(
        query: query, appFilter: app, startDate: start, endDate: end, limit: limit,
        excludedApps: ScreenSharingGate.excludedApps)
    }
    var screenshot: @Sendable (Int64) async throws -> Screenshot? = { id in
      try await RewindDatabase.shared.getScreenshot(id: id)
    }
  }

  /// Search screenshots using vector similarity
  static func executeSemanticSearch(
    _ args: [String: Any],
    runID: String?,
    attemptID: String?,
    expectedOwnerID: String?,
    dependencies: SemanticSearchDependencies = SemanticSearchDependencies()
  ) async -> String {
    guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
    guard let query = args["query"] as? String, !query.isEmpty else {
      return "Error: query is required"
    }

    let days = max(1, intArgument(args["days"]) ?? 7)
    let appFilter = args["app_filter"] as? String
    let limit = min(max(1, intArgument(args["limit"]) ?? 15), 50)

    let calendar = Calendar.current
    let endDate = Date()
    let startDate = calendar.date(byAdding: .day, value: -days, to: endDate) ?? endDate

    do {
      let runtime = dependencies.runtime
      let searchResults = try await ScreenHistorySearchRoute.search(runtime: runtime, policy: dependencies.policy) {
        engine in
        guard let owner = RewindCaptureOwnerSnapshot.capture(), owner.isCurrent() else {
          throw LocalMutationAuthorizationError.revoked
        }
        let store = try await RewindDatabase.shared.localEmbeddingStore(owner: owner)
        let search = LocalHybridSearch(
          store: store, runtime: runtime,
          authorization: LocalMutationAuthorization { owner.isCurrent() })
        let hits = try await search.search(
          query: query, engine: engine, startDate: startDate,
          endDate: endDate, appFilter: appFilter, limit: limit, sourceKinds: [.screenshot])
        return hits.map {
          ScreenHistorySearchResult(
            screenshotId: $0.sourceId, score: $0.fusedScore,
            relevance: "hybrid: \($0.matchedBy.rawValue)", isLocal: true)
        }
      } legacy: {
        let words = (try? await dependencies.textSearch(query, startDate, endDate, appFilter, limit)) ?? []
        return try await historyHits(words: words) {
          try await dependencies.legacySearch(query, startDate, endDate, appFilter, max(limit * 2, 20))
        }
      }
      guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }

      log("Tool semantic_search returned \(searchResults.count) candidates")

      // Filter by similarity threshold and fetch screenshot details
      let displayTimeZone = TimeZone.current

      var lines: [String] = []
      var sources = [APIClient.ToolSource]()
      var count = 0

      for result in searchResults where result.isLocal || result.score > Double(Float(0.3)) {
        guard isExpectedOwnerCurrent(expectedOwnerID) else {
          return authorizedOwnerChangedResult()
        }
        guard
          let screenshot = try? await dependencies.screenshot(result.screenshotId),
          !ScreenSharingGate.isAppExcluded(screenshot.appName)
        else {
          continue
        }
        guard isExpectedOwnerCurrent(expectedOwnerID) else {
          return authorizedOwnerChangedResult()
        }

        count += 1
        let dateStr = DesktopChatTimestampFormat.userFacing(
          screenshot.timestamp, timeZone: displayTimeZone)
        let windowTitle = screenshot.windowTitle ?? ""
        let titlePart = windowTitle.isEmpty ? "" : " - \(windowTitle)"
        lines.append(
          "\n\(count). [\(dateStr)] \(screenshot.appName)\(titlePart) (screenshot_id: \(result.screenshotId), \(result.relevance))"
        )

        // Include OCR text preview (truncated)
        if let ocrText = screenshot.ocrText, !ocrText.isEmpty {
          let preview = String(ocrText.prefix(300))
            .replacingOccurrences(of: "\n", with: " ")
            .trimmingCharacters(in: .whitespacesAndNewlines)
          lines.append("   Content: \(preview)")
        }
        sources.append(
          APIClient.ToolSource(
            kind: ChatCitationReference.Kind.screenshot.rawValue,
            sourceID: String(result.screenshotId),
            title: windowTitle.isEmpty ? screenshot.appName : windowTitle,
            preview: screenshot.ocrText ?? "",
            createdAt: ISO8601DateFormatter().string(from: screenshot.timestamp),
            momentTimestampMs: nil,
            appName: screenshot.appName,
            url: nil))

        if count >= limit { break }
      }

      var matchedByText = false
      if lines.isEmpty {
        let fallback = await Self.screenTextFallback(
          query: query, appFilter: appFilter, startDate: startDate, endDate: endDate, limit: limit)
        guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
        (lines, sources, count, matchedByText) = (fallback.lines, fallback.sources, fallback.count, fallback.count > 0)
      }

      if lines.isEmpty {
        return await emptySemanticSearchMessage(
          query: query,
          days: days,
          appFilter: appFilter,
          expectedOwnerID: expectedOwnerID)
      }

      let matchNote = matchedByText ? " (exact text match)" : ""
      lines.insert("Found \(count) screenshot(s) matching \"\(query)\"\(matchNote):", at: 0)

      log("Tool semantic_search returned \(count) results")
      let references = await ChatCitationProvenanceRegistry.shared.register(
        sources, runID: runID, attemptID: attemptID)
      return ChatCitationProvenanceRegistry.annotatedToolResult(
        lines.joined(separator: "\n"), references: references)
    } catch {
      logError("Tool semantic_search failed", error: error)
      return "Error: Failed to search: \(error.localizedDescription). "
        + "For recent-work or document/page/file location, call get_work_context instead of querying screenshots.ocrText."
    }
  }

  private static func emptySemanticSearchMessage(
    query: String,
    days: Int,
    appFilter: String?,
    expectedOwnerID: String?
  ) async -> String {
    guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
    do {
      let stats = try await RewindDatabase.shared.getStats()
      guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
      if stats.total == 0 {
        return """
          No screen history is available yet. Omi Desktop has not captured screenshots on this Mac, so there are no results for "\(query)".
          """
      }
      if stats.indexed == 0 {
        return """
          Omi has \(stats.total) screenshot(s), but they are not ready to search yet. Use get_work_context for recent work, or SQL only for counts and exact structured checks.
          """
      }
      let appText = appFilter.map { " with app filter \"\($0)\"" } ?? ""
      return """
        No matching screen-history results for "\(query)" in the last \(days) day(s)\(appText). Local history exists (\(stats.total) screenshot(s), \(stats.indexed) indexed), so use get_work_context for recent work or try broader semantic terms; use execute_sql only for counts and exact structured filters.
        """
    } catch {
      return
        "No screenshots found matching \"\(query)\" in the last \(days) day(s). Local status could not be read: \(error.localizedDescription)"
    }
  }

  private static func intArgument(_ value: Any?) -> Int? {
    if let value = value as? Int { return value }
    if let value = value as? Double { return Int(value) }
    if let value = value as? String { return Int(value.trimmingCharacters(in: .whitespacesAndNewlines)) }
    return nil
  }

  /// Reads an integer value out of a GRDB `Row`. GRDB decodes SQLite INTEGER
  /// columns to `Int64`, and `Int64 as? Int` is ALWAYS nil in Swift (no numeric
  /// bridging), so a bare `row["col"] as? Int` silently falls through to its
  /// default. Prefer `Int64`, fall back to `Int` for any already-Int value.
  /// `nonisolated` so non-main-actor tests (and callers) can use this pure
  /// helper without hopping the actor.
  nonisolated static func rowInt(_ value: Any?) -> Int? {
    (value as? Int64).map(Int.init) ?? (value as? Int)
  }

  /// Resolve the action-item id from `update_action_item` args across surfaces.
  /// Realtime-voice advertises the param as `id` (schemaOverride in
  /// omi-tool-manifest.ts); chat/pi-mono/stdio advertise `action_item_id`.
  /// Accept either so a voice update doesn't hard-fail on its own schema.
  /// Returns nil for missing/empty/non-string, which the caller maps to an error.
  nonisolated static func resolveActionItemID(_ args: [String: Any]) -> String? {
    guard let id = (args["action_item_id"] ?? args["id"]) as? String, !id.isEmpty else { return nil }
    return id
  }

  // MARK: - Task Search

  /// Vector similarity search on action_items + staged_tasks using EmbeddingService
  private static func executeSearchTasks(
    _ args: [String: Any],
    expectedOwnerID: String?,
    screenHistoryAllowed: Bool
  ) async -> String {
    guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
    guard let authorization = RuntimeOwnerIdentity.captureAuthorizationSnapshot(expectedOwnerID: expectedOwnerID) else {
      return authorizedOwnerChangedResult()
    }
    guard let query = args["query"] as? String, !query.isEmpty else {
      return "Error: query is required"
    }

    let includeCompleted = (args["include_completed"] as? Bool) ?? false

    do {
      // Ensure index is loaded
      if !(await EmbeddingService.shared.indexLoaded) {
        guard isExpectedOwnerCurrent(expectedOwnerID) else {
          return authorizedOwnerChangedResult()
        }
        await EmbeddingService.shared.loadIndex()
      }
      guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }

      // Verify index actually has entries (loadIndex swallows errors)
      if !(await EmbeddingService.shared.indexLoaded) {
        return "Error: embedding index failed to load. Task vector search is unavailable."
      }

      // Embed the query text. The in-memory index is keyed by (source, id), so
      // each search result resolves deterministically against its own table
      // instead of the old staged-first/action-fallback guessing that returned an
      // unrelated task when action_item and staged_task rowids collided.
      let queryEmbedding = try await EmbeddingService.shared.embed(
        text: query, taskType: "RETRIEVAL_QUERY", authorization: authorization)
      guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }

      // Search the in-memory index (action_items + staged_tasks share this index)
      let vectorResults = await EmbeddingService.shared.searchSimilar(
        query: queryEmbedding, topK: 15)
      guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }

      var lines: [String] = []
      var count = 0

      for result in vectorResults where result.similarity > 0.3 {
        guard isExpectedOwnerCurrent(expectedOwnerID) else {
          return authorizedOwnerChangedResult()
        }
        switch result.source {
        case .staged:
          guard screenHistoryAllowed, let staged = try? await StagedTaskStorage.shared.getStagedTask(id: result.id)
          else {
            continue
          }
          guard isExpectedOwnerCurrent(expectedOwnerID) else {
            return authorizedOwnerChangedResult()
          }
          if staged.deleted { continue }
          if !includeCompleted && staged.completed { continue }
          count += 1
          let check = staged.completed ? "[x]" : "[ ]"
          let sim = String(format: "%.2f", result.similarity)
          lines.append(
            "\(count). \(check) \(staged.description) (similarity: \(sim), id: \(result.id), source: staged_tasks)"
          )
        case .actionItem:
          guard let record = try? await ActionItemStorage.shared.getActionItem(id: result.id) else {
            continue
          }
          guard isExpectedOwnerCurrent(expectedOwnerID) else {
            return authorizedOwnerChangedResult()
          }
          if record.deleted { continue }
          if !includeCompleted && record.completed { continue }
          count += 1
          let check = record.completed ? "[x]" : "[ ]"
          let pri = (record.priority ?? "").isEmpty ? "" : " [\(record.priority!)]"
          let sim = String(format: "%.2f", result.similarity)
          lines.append(
            "\(count). \(check) \(record.description)\(pri) (similarity: \(sim), id: \(record.toTaskActionItem().id), source: action_items)"
          )
        }

        if count >= 10 { break }
      }

      if lines.isEmpty {
        return
          "No tasks found matching \"\(query)\". The embedding index may not be loaded yet, or no tasks have embeddings."
      }

      lines.insert("Found \(count) task(s) matching \"\(query)\":", at: 0)
      log("Tool search_tasks returned \(count) results")
      return lines.joined(separator: "\n")
    } catch {
      logError("Tool search_tasks failed", error: error)
      return "Error: \(error.localizedDescription)"
    }
  }

  // MARK: - Task Tools

  /// Mark a task completed via TasksStore (handles local + API sync)
  private static func executeCompleteTask(
    _ args: [String: Any],
    expectedOwnerID: String?
  ) async -> String {
    guard isExpectedOwnerCurrent(expectedOwnerID) else {
      return authorizedOwnerChangedResult()
    }
    guard let taskId = args["task_id"] as? String, !taskId.isEmpty else {
      return "Error: task_id is required"
    }

    do {
      guard let task = try await ActionItemStorage.shared.getLocalActionItem(byBackendId: taskId)
      else {
        return "Error: task not found with id '\(taskId)'"
      }
      guard isExpectedOwnerCurrent(expectedOwnerID) else {
        return authorizedOwnerChangedResult()
      }

      if task.isRetired {
        return "Error: task '\(task.description)' has been deleted"
      }

      if task.completed {
        log("Tool complete_task: '\(task.description)' was already completed")
        return "OK: task '\(task.description)' is already completed"
      }

      let saved = await TasksStore.shared.toggleTask(
        task,
        expectedOwnerID: expectedOwnerID,
        authorizationSnapshot: currentOwnerAuthorizationSnapshot)

      guard isExpectedOwnerCurrent(expectedOwnerID) else {
        return authorizedOwnerChangedResult()
      }
      guard saved else {
        return "Error: task '\(task.description)' could not be marked as completed and is still open"
      }

      log("Tool complete_task: marked '\(task.description)' as completed")
      return "OK: task '\(task.description)' marked as completed"
    } catch {
      logError("Tool complete_task failed", error: error)
      return "Error: \(error.localizedDescription)"
    }
  }

  /// Delete a task via TasksStore (handles local + API sync)
  private static func executeDeleteTask(
    _ args: [String: Any],
    expectedOwnerID: String?
  ) async -> String {
    guard isExpectedOwnerCurrent(expectedOwnerID) else {
      return authorizedOwnerChangedResult()
    }
    guard let taskId = args["task_id"] as? String, !taskId.isEmpty else {
      return "Error: task_id is required"
    }

    do {
      guard let task = try await ActionItemStorage.shared.getLocalActionItem(byBackendId: taskId)
      else {
        return "Error: task not found with id '\(taskId)'"
      }
      guard isExpectedOwnerCurrent(expectedOwnerID) else {
        return authorizedOwnerChangedResult()
      }

      if task.isRetired {
        return "Error: task '\(task.description)' is already deleted"
      }

      await TasksStore.shared.deleteTask(
        task,
        expectedOwnerID: expectedOwnerID,
        authorizationSnapshot: currentOwnerAuthorizationSnapshot)

      guard isExpectedOwnerCurrent(expectedOwnerID) else {
        return authorizedOwnerChangedResult()
      }

      log("Tool delete_task: deleted '\(task.description)'")
      return "OK: task '\(task.description)' deleted"
    } catch {
      logError("Tool delete_task failed", error: error)
      return "Error: \(error.localizedDescription)"
    }
  }

  // MARK: - Onboarding Tools

  /// Request a specific macOS permission
  private static func executeRequestPermission(
    _ args: [String: Any],
    expectedOwnerID: String?,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot?
  ) async -> String {
    guard
      isPermissionAuthorizationCurrent(
        expectedOwnerID,
        authorizationSnapshot: authorizationSnapshot)
    else { return authorizedOwnerChangedResult() }
    guard let type = permissionType(from: args) else {
      return permissionJSON([
        "ok": false,
        "status": "error",
        "error": "missing_permission_type",
        "valid_types": onboardingPermissionTypes,
      ])
    }

    AnalyticsManager.shared.permissionRequested(permission: type)
    let appState = onboardingAppState ?? AppState.current

    switch type {
    case "screen_recording":
      guard
        isPermissionAuthorizationCurrent(
          expectedOwnerID,
          authorizationSnapshot: authorizationSnapshot)
      else { return authorizedOwnerChangedResult() }
      appState?.screenRecordingGrantAttempts += 1
      let requestResult = await awaitCancellablePermissionRequest { completion in
        Task { @MainActor in
          guard
            isPermissionAuthorizationCurrent(
              expectedOwnerID,
              authorizationSnapshot: authorizationSnapshot)
          else {
            completion(false)
            return
          }
          let granted =
            await ScreenCaptureService
            .requestAllScreenCapturePermissionsAwaitingScreenCaptureKit()
          guard
            isPermissionAuthorizationCurrent(
              expectedOwnerID,
              authorizationSnapshot: authorizationSnapshot)
          else {
            completion(false)
            return
          }
          completion(granted)
        }
      }
      guard let screenRecordingGranted = requestResult,
        isPermissionAuthorizationCurrent(
          expectedOwnerID,
          authorizationSnapshot: authorizationSnapshot)
      else { return authorizedOwnerChangedResult() }
      // Already granted → don't reopen System Settings over a toggle that's
      // already on (mirrors requestScreenRecordingAccessAndOpenSettings).
      if !screenRecordingGranted {
        _ = openPermissionPrivacySettings(
          pane: "Privacy_ScreenCapture",
          expectedOwnerID: expectedOwnerID,
          authorizationSnapshot: authorizationSnapshot)
        // Same drag-to-grant mechanic as Full Disk Access. macOS pre-registers
        // the row here, but the card still walks the user to the right toggle —
        // and re-adds the app if the row was removed via tccutil or a reset.
        Task { await PermissionDragGuidance.presentDragToGrantHelper(for: .screenRecording) }
        try? await Task.sleep(nanoseconds: 2_000_000_000)
        guard
          isPermissionAuthorizationCurrent(
            expectedOwnerID,
            authorizationSnapshot: authorizationSnapshot)
        else { return authorizedOwnerChangedResult() }
      }
      appState?.checkScreenRecordingPermission()
      return permissionRequestResult(
        type: type,
        granted: ScreenCaptureService.checkPermission(),
        pendingMessage:
          "User needs to toggle Screen Recording for Omi in System Settings. Don't restart yet — the restart is deferred until after Full Disk Access so it happens once.",
        requiresRestart: false
      )

    case "microphone":
      guard
        isPermissionAuthorizationCurrent(
          expectedOwnerID,
          authorizationSnapshot: authorizationSnapshot)
      else { return authorizedOwnerChangedResult() }
      // A denied grant is spent: `requestAccess` never resurfaces it, and forcing
      // System Settings from a chat turn repeats the auto-reprompt class. Report it.
      let microphoneAction = MicrophoneCaptureAuthorizationPolicy.action(
        for: AudioCaptureService.authorizationStatus())
      if microphoneAction == .surfacePermissionAlert {
        guard
          isPermissionAuthorizationCurrent(
            expectedOwnerID,
            authorizationSnapshot: authorizationSnapshot)
        else { return authorizedOwnerChangedResult() }
        appState?.hasMicrophonePermission = false
        return permissionRequestResult(
          type: type, granted: false,
          pendingMessage:
            "Microphone permission is denied at the system level; tell the user to re-enable it in System Settings › Privacy & Security › Microphone.",
          requiresRestart: false)
      }
      NSApp.activate()
      guard let granted = await requestMicrophonePermissionDirectly(),
        isPermissionAuthorizationCurrent(
          expectedOwnerID,
          authorizationSnapshot: authorizationSnapshot)
      else { return authorizedOwnerChangedResult() }
      appState?.hasMicrophonePermission = granted
      if granted, let appState, appState.hasCompletedOnboarding {
        guard
          isPermissionAuthorizationCurrent(
            expectedOwnerID,
            authorizationSnapshot: authorizationSnapshot)
        else { return authorizedOwnerChangedResult() }
        appState.startTranscription()
      }
      return permissionRequestResult(
        type: type,
        granted: granted,
        pendingMessage: "User needs to allow microphone access in the system dialog.",
        requiresRestart: false
      )

    case "notifications":
      guard
        isPermissionAuthorizationCurrent(
          expectedOwnerID,
          authorizationSnapshot: authorizationSnapshot)
      else { return authorizedOwnerChangedResult() }
      // Same rule as microphone: a denied authorization is spent — no re-request,
      // no forced System Settings jump from a chat turn.
      guard let preStatus = await notificationAuthorizationStatusDirectly(),
        isPermissionAuthorizationCurrent(
          expectedOwnerID,
          authorizationSnapshot: authorizationSnapshot)
      else { return authorizedOwnerChangedResult() }
      if preStatus == .denied {
        appState?.hasNotificationPermission = false
        appState?.notificationAuthorizationStatus = .denied
        return permissionRequestResult(
          type: type, granted: false,
          pendingMessage:
            "Notifications are denied at the system level; tell the user to re-enable Omi in System Settings › Notifications.",
          requiresRestart: false)
      }
      guard let granted = await requestNotificationPermissionDirectly(),
        isPermissionAuthorizationCurrent(
          expectedOwnerID,
          authorizationSnapshot: authorizationSnapshot)
      else { return authorizedOwnerChangedResult() }
      appState?.hasNotificationPermission = granted
      if !granted, preStatus == .notDetermined {
        // The user just answered the system prompt with No, so the real TCC state
        // is now .denied. Without this the cache still reads .notDetermined and a
        // later caller treats a spent authorization as still askable.
        appState?.notificationAuthorizationStatus = .denied
        _ = openNotificationPrivacySettings(
          expectedOwnerID: expectedOwnerID,
          authorizationSnapshot: authorizationSnapshot)
      }
      return permissionRequestResult(
        type: type,
        granted: granted,
        pendingMessage:
          "User needs to allow notifications in the system dialog or enable Omi in System Settings > Notifications.",
        requiresRestart: false
      )

    case "accessibility":
      guard
        isPermissionAuthorizationCurrent(
          expectedOwnerID,
          authorizationSnapshot: authorizationSnapshot)
      else { return authorizedOwnerChangedResult() }
      UserDefaults.standard.set(false, forKey: .onboardingAccessibilitySkipped)
      requestAccessibilityPermissionDirectly(
        expectedOwnerID: expectedOwnerID,
        authorizationSnapshot: authorizationSnapshot)
      try? await Task.sleep(nanoseconds: 2_000_000_000)
      guard
        isPermissionAuthorizationCurrent(
          expectedOwnerID,
          authorizationSnapshot: authorizationSnapshot)
      else { return authorizedOwnerChangedResult() }
      appState?.checkAccessibilityPermission()
      return permissionRequestResult(
        type: type,
        granted: AXIsProcessTrusted(),
        pendingMessage: "User needs to toggle Accessibility for Omi in System Settings.",
        requiresRestart: false
      )

    case "automation":
      guard
        let status = await triggerAutomationPermissionDirectly(
          expectedOwnerID: expectedOwnerID,
          authorizationSnapshot: authorizationSnapshot),
        isPermissionAuthorizationCurrent(
          expectedOwnerID,
          authorizationSnapshot: authorizationSnapshot)
      else { return authorizedOwnerChangedResult() }
      let granted = status == noErr
      appState?.hasAutomationPermission = granted
      appState?.automationPermissionError = automationPermissionError(for: status)
      if !granted {
        _ = openAutomationPrivacySettings(
          expectedOwnerID: expectedOwnerID,
          authorizationSnapshot: authorizationSnapshot)
      }
      return permissionRequestResult(
        type: type,
        granted: granted,
        pendingMessage: "User needs to toggle Automation for Omi in System Settings.",
        requiresRestart: false
      )

    case "full_disk_access":
      guard
        isPermissionAuthorizationCurrent(
          expectedOwnerID,
          authorizationSnapshot: authorizationSnapshot)
      else { return authorizedOwnerChangedResult() }
      // Already granted → skip Settings and the drag card entirely (mirrors
      // the notifications/automation cases, which only open when denied).
      if !checkFullDiskAccessDirectly() {
        _ = openPermissionPrivacySettings(
          pane: "Privacy_AllFiles",
          expectedOwnerID: expectedOwnerID,
          authorizationSnapshot: authorizationSnapshot)
        // Same drag-to-grant mechanic as Screen Recording: drop the app into the
        // Full Disk Access list to add and enable it in one gesture.
        Task { await PermissionDragGuidance.presentDragToGrantHelper(for: .fullDiskAccess) }
        try? await Task.sleep(nanoseconds: 3_000_000_000)
        guard
          isPermissionAuthorizationCurrent(
            expectedOwnerID,
            authorizationSnapshot: authorizationSnapshot)
        else { return authorizedOwnerChangedResult() }
      }
      let granted = checkFullDiskAccessDirectly()
      appState?.hasFullDiskAccess = granted
      return permissionRequestResult(
        type: type,
        granted: granted,
        pendingMessage:
          "User needs to toggle Full Disk Access for Omi in System Settings > Privacy & Security > Full Disk Access, then quit and reopen the app. This restart also applies the Screen Recording grant.",
        requiresRestart: true
      )

    default:
      if deviceToolPermissionTypes.contains(type) {
        return await requestDeviceToolPermission(
          type,
          expectedOwnerID: expectedOwnerID,
          authorizationSnapshot: authorizationSnapshot)
      }
      return permissionJSON([
        "ok": false,
        "status": "error",
        "error": "unknown_permission_type",
        "permission": type,
        "valid_types": allPermissionTypes,
      ])
    }
  }

  /// Check status of all macOS permissions
  private static func executeCheckPermissionStatus(
    _ args: [String: Any],
    expectedOwnerID: String?,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot?
  ) async -> String {
    guard
      isPermissionAuthorizationCurrent(
        expectedOwnerID,
        authorizationSnapshot: authorizationSnapshot)
    else { return authorizedOwnerChangedResult() }
    let appState = onboardingAppState ?? AppState.current
    guard
      let statuses = await currentPermissionStatuses(
        appState: appState,
        expectedOwnerID: expectedOwnerID,
        authorizationSnapshot: authorizationSnapshot)
    else { return authorizedOwnerChangedResult() }
    guard
      isPermissionAuthorizationCurrent(
        expectedOwnerID,
        authorizationSnapshot: authorizationSnapshot)
    else { return authorizedOwnerChangedResult() }
    var allStatuses = statuses.merging(deviceToolPermissionStatuses()) { existing, _ in existing }
    allStatuses["full_disk_access"] = fullDiskAccessStatus()
    if let type = permissionType(from: args), allPermissionTypes.contains(type) {
      return permissionJSON([
        "ok": true,
        "permission": type,
        "status": allStatuses[type] ?? "unknown",
      ])
    }

    return permissionJSON(["ok": true, "permissions": allStatuses])
  }

  private static func permissionType(from args: [String: Any]) -> String? {
    let raw = (args["type"] ?? args["permission"]) as? String
    return raw?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
  }

  private static func permissionJSON(_ payload: [String: Any]) -> String {
    guard
      let data = try? JSONSerialization.data(withJSONObject: payload, options: [.prettyPrinted, .sortedKeys]),
      let json = String(data: data, encoding: .utf8)
    else {
      return "\(payload)"
    }
    return json
  }

  private static func permissionRequestResult(
    type: String,
    granted: Bool,
    pendingMessage: String,
    requiresRestart: Bool
  ) -> String {
    permissionJSON([
      "ok": granted,
      "permission": type,
      "status": granted ? "granted" : "pending",
      "message": granted ? "\(type) permission granted." : pendingMessage,
      "requires_restart": requiresRestart && !granted,
    ])
  }

  private static func permissionToolResultGranted(_ result: String) -> Bool {
    guard
      let data = result.data(using: .utf8),
      let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
      let status = json["status"] as? String
    else {
      return result.trimmingCharacters(in: .whitespacesAndNewlines) == "granted"
    }
    return status == "granted"
  }

  private static func currentPermissionStatuses(
    appState: AppState?,
    expectedOwnerID: String?,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot?
  ) async -> [String: String]? {
    guard let notificationsGranted = await notificationPermissionGranted(),
      isPermissionAuthorizationCurrent(
        expectedOwnerID,
        authorizationSnapshot: authorizationSnapshot)
    else { return nil }

    let screenRecordingGranted = ScreenCaptureService.checkPermission()
    let microphoneGranted = AudioCaptureService.checkPermission()
    // `AXIsProcessTrusted()` alone is only half the accessibility answer: it goes stale after a
    // re-sign, and it cannot see the stuck grant where TCC reports yes while AX calls are
    // refused. Take the same projection the Permissions page uses, so this tool and that page
    // can never disagree — and so writing the flag here cannot leave `isAccessibilityBroken`
    // describing a different machine than `hasAccessibilityPermission`.
    let accessibilitySignals = AppState.probeAccessibilitySignals(
      targets: AppState.accessibilityProbeTargets())
    let accessibilityProjection = AppState.accessibilityProjection(accessibilitySignals)
    let accessibilityGranted = accessibilityProjection.hasPermission
    // The automation probe may start System Events and wait for LaunchServices
    // (up to ~5s on a cold target), so it must never run on the main actor —
    // same rule as `AppState.refreshAutomationPermission`.
    let automationStatus = await Task.detached(priority: .userInitiated) {
      AppState.queryAutomationPermissionStatus()
    }.value
    let fullDiskAccessGranted = checkFullDiskAccessDirectly()
    guard
      isPermissionAuthorizationCurrent(
        expectedOwnerID,
        authorizationSnapshot: authorizationSnapshot)
    else { return nil }

    appState?.hasScreenRecordingPermission = ScreenRecordingPermissionPolicy.uiPermissionGranted(
      tccGranted: screenRecordingGranted)
    appState?.hasMicrophonePermission = microphoneGranted
    appState?.hasNotificationPermission = notificationsGranted
    appState?.hasAccessibilityPermission = accessibilityGranted
    appState?.isAccessibilityBroken = accessibilityProjection.isBroken
    // `-600` is "System Events unreachable", not an answer about the grant (see accessibility above).
    let automationGranted = appState?.applyAutomationPermissionStatus(automationStatus) ?? (automationStatus == noErr)
    appState?.hasFullDiskAccess = fullDiskAccessGranted

    return onboardingPermissionStatusPayload(
      screenRecording: screenRecordingGranted,
      microphone: microphoneGranted,
      notifications: notificationsGranted,
      accessibility: accessibilityGranted,
      automation: automationGranted,
      fullDiskAccess: fullDiskAccessGranted
    )
  }

  private static func requestMicrophonePermissionDirectly() async -> Bool? {
    await awaitCancellablePermissionRequest { completion in
      AVCaptureDevice.requestAccess(for: .audio) { granted in
        completion(granted)
      }
    }
  }

  private static func notificationPermissionGranted() async -> Bool? {
    await awaitCancellablePermissionRequest { completion in
      UserNotificationCallbackBridge.authorizationStatus { authorizationStatus in
        completion(authorizationStatus == .authorized)
      }
    }
  }

  private static func notificationAuthorizationStatusDirectly() async -> UNAuthorizationStatus? {
    await awaitCancellablePermissionRequest { completion in
      UserNotificationCallbackBridge.authorizationStatus { authorizationStatus in
        completion(authorizationStatus)
      }
    }
  }

  private static func requestNotificationPermissionDirectly() async -> Bool? {
    await awaitCancellablePermissionRequest { completion in
      UserNotificationCallbackBridge.requestAuthorization { result in
        completion(result.granted)
      }
    }
  }

  private static func requestAccessibilityPermissionDirectly(
    expectedOwnerID: String?,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot?
  ) {
    guard
      isPermissionAuthorizationCurrent(
        expectedOwnerID,
        authorizationSnapshot: authorizationSnapshot)
    else { return }
    let options = ["AXTrustedCheckOptionPrompt": true] as CFDictionary
    let granted = AXIsProcessTrustedWithOptions(options)
    if !granted {
      _ = PermissionDragGuidance.openAccessibilitySettings(
        isAuthorized: {
          isPermissionAuthorizationCurrent(expectedOwnerID, authorizationSnapshot: authorizationSnapshot)
        })
    }
  }

  private static func triggerAutomationPermissionDirectly(
    expectedOwnerID: String?,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot?
  ) async -> OSStatus? {
    await awaitCancellablePermissionRequest { completion in
      // The synchronous AppleScript call is the OS permission request and may
      // outlive cancellation while the TCC prompt is visible. Keep that narrow
      // request outside the tracked parent, but fence every step and route its
      // completion through the once-resume cancellation adapter above.
      Task { @MainActor in
        guard
          isPermissionAuthorizationCurrent(
            expectedOwnerID,
            authorizationSnapshot: authorizationSnapshot)
        else {
          completion(OSStatus(errAEEventNotPermitted))
          return
        }
        let launchScript = NSAppleScript(source: "launch application \"System Events\"")
        var launchError: NSDictionary?
        launchScript?.executeAndReturnError(&launchError)
        try? await Task.sleep(nanoseconds: 500_000_000)
        guard
          isPermissionAuthorizationCurrent(
            expectedOwnerID,
            authorizationSnapshot: authorizationSnapshot)
        else {
          completion(OSStatus(errAEEventNotPermitted))
          return
        }
        let script = NSAppleScript(
          source: """
            tell application "System Events"
              return name of first process whose frontmost is true
            end tell
            """)
        var error: NSDictionary?
        script?.executeAndReturnError(&error)
        guard
          isPermissionAuthorizationCurrent(
            expectedOwnerID,
            authorizationSnapshot: authorizationSnapshot)
        else {
          completion(OSStatus(errAEEventNotPermitted))
          return
        }
        // The passive probe may start System Events and wait for LaunchServices
        // (up to ~5s), so it cannot run inside this `Task { @MainActor … }` —
        // hop off, then route the answer back through `completion` (the
        // once-resume adapter already tolerates a late completion).
        Task.detached(priority: .userInitiated) {
          let status = AppState.queryAutomationPermissionStatus()
          await MainActor.run {
            guard
              isPermissionAuthorizationCurrent(
                expectedOwnerID,
                authorizationSnapshot: authorizationSnapshot)
            else {
              completion(OSStatus(errAEEventNotPermitted))
              return
            }
            completion(status)
          }
        }
      }
    }
  }

  private nonisolated static func automationPermissionError(for status: OSStatus) -> OSStatus {
    (status == noErr || status == -1743 || status == -1744) ? 0 : status
  }

  @MainActor
  private static func openPermissionPrivacySettings(
    pane: String,
    expectedOwnerID: String?,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot?,
    open: (URL) -> Bool = { NSWorkspace.shared.open($0) }
  ) -> Bool {
    guard
      isPermissionAuthorizationCurrent(
        expectedOwnerID,
        authorizationSnapshot: authorizationSnapshot),
      let url = URL(
        string: "x-apple.systempreferences:com.apple.preference.security?\(pane)")
    else { return false }
    ShellSummon.suspendForPermissionPrompt()
    return open(url)
  }

  @MainActor
  private static func openNotificationPrivacySettings(
    expectedOwnerID: String?,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot?,
    open: (URL) -> Bool = { NSWorkspace.shared.open($0) }
  ) -> Bool {
    guard
      isPermissionAuthorizationCurrent(
        expectedOwnerID,
        authorizationSnapshot: authorizationSnapshot)
    else { return false }
    let bundleID = Bundle.main.bundleIdentifier ?? "com.omi.computer-macos"
    guard
      let url = URL(
        string: "x-apple.systempreferences:com.apple.preference.notifications?id=\(bundleID)")
    else { return false }
    ShellSummon.suspendForPermissionPrompt()
    return open(url)
  }

  @MainActor
  static func openAutomationPrivacySettings(
    expectedOwnerID: String?,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot? = nil,
    ownerIsCurrent: ((String?) -> Bool)? = nil,
    open: (URL) -> Bool = { NSWorkspace.shared.open($0) }
  ) -> Bool {
    let validateOwner =
      ownerIsCurrent ?? {
        isPermissionAuthorizationCurrent($0, authorizationSnapshot: authorizationSnapshot)
      }
    guard validateOwner(expectedOwnerID) else { return false }
    guard
      let url = URL(
        string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Automation")
    else { return false }
    ShellSummon.suspendForPermissionPrompt()
    return open(url)
  }

  @MainActor
  static func publishPermissionPendingIfCurrent(
    _ permissionType: String,
    expectedOwnerID: String?,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot?,
    callback: ((String) -> Void)?
  ) {
    guard
      isPermissionAuthorizationCurrent(
        expectedOwnerID,
        authorizationSnapshot: authorizationSnapshot)
    else { return }
    callback?(permissionType)
  }

  private static func checkFullDiskAccessDirectly() -> Bool {
    FullDiskAccessProbe.currentState() == .granted
  }

  /// Scan files BLOCKING — triggers folder access dialogs, waits for scan, returns results
  private static func executeScanFiles(
    _: [String: Any],
    expectedOwnerID: String?
  ) async -> String {
    guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
    let outcome = await scanLocalFiles(expectedOwnerID: expectedOwnerID)
    guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
    fileScanFileCount = outcome.indexedFileCount
    onScanFilesCompleted?(outcome.indexedFileCount)
    return outcome.summaryText
  }

  static func scanLocalFiles(
    expectedOwnerID: String? = nil,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot? = nil
  ) async -> LocalFileScanOutcome {
    func ownerChangedOutcome() -> LocalFileScanOutcome {
      LocalFileScanOutcome(
        hasReadableUserFileTarget: false,
        didCompleteSuccessfully: false,
        indexedFileCount: 0,
        deniedUserFolders: [],
        summaryText: authorizedOwnerChangedResult())
    }
    func isAuthorized() -> Bool {
      !Task.isCancelled
        && isExpectedOwnerCurrent(expectedOwnerID, authorizationSnapshot: authorizationSnapshot)
    }

    guard isAuthorized() else { return ownerChangedOutcome() }
    let fm = FileManager.default
    let homeDir = fm.homeDirectoryForCurrentUser
    let scanTargets: [(label: String, pathForUser: String, url: URL, countsAsUserFileAccess: Bool)] = {
      var targets: [(String, String, URL, Bool)] = []

      let homeFolders = ["Downloads", "Documents", "Desktop", "Developer", "Projects"]
      for folder in homeFolders {
        let url = homeDir.appendingPathComponent(folder)
        if fm.fileExists(atPath: url.path) {
          targets.append((folder, "~/\(folder)", url, true))
        }
      }

      let applicationsURL = URL(fileURLWithPath: "/Applications")
      if fm.fileExists(atPath: applicationsURL.path) {
        targets.append(("Applications", "/Applications", applicationsURL, false))
      }

      // Apple Notes local stores (container + group container)
      let notesCandidates: [(String, String, URL, Bool)] = [
        (
          "Apple Notes (Container)",
          "~/Library/Containers/com.apple.Notes/Data/Library/Notes",
          homeDir.appendingPathComponent("Library/Containers/com.apple.Notes/Data/Library/Notes"),
          false
        ),
        (
          "Apple Notes (Group)",
          "~/Library/Group Containers/group.com.apple.notes",
          homeDir.appendingPathComponent("Library/Group Containers/group.com.apple.notes"),
          false
        ),
      ]
      for candidate in notesCandidates where fm.fileExists(atPath: candidate.2.path) {
        targets.append(candidate)
      }

      return targets
    }()

    // Pre-check folder access — this triggers macOS TCC dialogs
    var deniedFolders: [String] = []
    var deniedUserFolders: [String] = []
    var accessibleFolders: [URL] = []
    var readableUserFileTargetCount = 0
    for target in scanTargets {
      guard isAuthorized() else { return ownerChangedOutcome() }
      do {
        _ = try fm.contentsOfDirectory(
          at: target.url,
          includingPropertiesForKeys: [.fileSizeKey],
          options: [.skipsHiddenFiles]
        )
        accessibleFolders.append(target.url)
        if target.countsAsUserFileAccess {
          readableUserFileTargetCount += 1
        }
      } catch {
        let nsError = error as NSError
        if nsError.domain == NSCocoaErrorDomain && nsError.code == 257 {
          // Permission denied — TCC dialog was shown or already denied
          deniedFolders.append(target.pathForUser)
          if target.countsAsUserFileAccess {
            deniedUserFolders.append(target.pathForUser)
          }
        } else {
          // Other error (e.g. folder doesn't exist) — skip silently
          log("FileIndexer: Pre-check failed for \(target.label): \(error.localizedDescription)")
        }
      }
    }

    // Actually scan accessible folders (blocking)
    guard isAuthorized() else { return ownerChangedOutcome() }
    let shouldContinue: @Sendable () -> Bool = {
      !Task.isCancelled
        && ChatToolExecutor.isExpectedOwnerCurrent(
          expectedOwnerID,
          authorizationSnapshot: authorizationSnapshot)
    }
    let count = await FileIndexerService.shared.scanFolders(
      accessibleFolders,
      shouldContinue: shouldContinue)
    guard isAuthorized() else { return ownerChangedOutcome() }
    log(
      "Onboarding file scan completed: \(count) files indexed, \(deniedFolders.count) folders denied"
    )

    // Build results from database
    var didCompleteSuccessfully = true
    var out: String
    do {
      out = try await getFileScanResultsFromDB(expectedOwnerID: expectedOwnerID)
      guard isAuthorized() else { return ownerChangedOutcome() }
    } catch {
      didCompleteSuccessfully = false
      out = "Error: \(error.localizedDescription)"
    }

    if !deniedFolders.isEmpty {
      out += "\n\n## FOLDER ACCESS DENIED\n"
      out += "The following folders were NOT scanned because the user didn't grant access:\n"
      for folder in deniedFolders {
        out += "- \(folder)\n"
      }
      out +=
        "\nTell the user to click 'Allow' on the macOS dialogs, then call scan_files again to pick up those folders."
    }

    return LocalFileScanOutcome(
      hasReadableUserFileTarget: readableUserFileTargetCount > 0,
      didCompleteSuccessfully: didCompleteSuccessfully,
      indexedFileCount: count,
      deniedUserFolders: deniedUserFolders,
      summaryText: out)
  }

  private enum FileScanResultsError: LocalizedError {
    case databaseNotAvailable

    var errorDescription: String? { "database not available" }
  }

  /// Get file scan results from the database
  private static func getFileScanResultsFromDB(expectedOwnerID: String?) async throws -> String {
    guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
    guard let dbQueue = await RewindDatabase.shared.getDatabaseQueue() else {
      throw FileScanResultsError.databaseNotAvailable
    }
    guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }

    do {
      let result = try await dbQueue.read { db in
        // File type breakdown
        let typeBreakdown = try Row.fetchAll(
          db,
          sql: """
                SELECT fileType, COUNT(*) as count
                FROM indexed_files
                GROUP BY fileType
                ORDER BY count DESC
                LIMIT 10
            """)

        // Project indicators
        let projectIndicators = try Row.fetchAll(
          db,
          sql: """
                SELECT filename, path FROM indexed_files
                WHERE filename IN ('package.json', 'Cargo.toml', 'Podfile', 'go.mod',
                    'requirements.txt', 'Pipfile', 'setup.py', 'pyproject.toml',
                    'build.gradle', 'pom.xml', 'CMakeLists.txt', 'Makefile',
                    '.xcodeproj', '.xcworkspace', 'Package.swift', 'Gemfile',
                    'composer.json', 'mix.exs', 'pubspec.yaml')
                LIMIT 30
            """)

        // Recently modified files
        let recentFiles = try Row.fetchAll(
          db,
          sql: """
                SELECT filename, path, fileType, modifiedAt FROM indexed_files
                ORDER BY modifiedAt DESC
                LIMIT 15
            """)

        // Applications
        let apps = try Row.fetchAll(
          db,
          sql: """
                SELECT filename, path FROM indexed_files
                WHERE folder = '/Applications' AND fileExtension = 'app'
                ORDER BY filename
                LIMIT 30
            """)

        let totalCount = try Int.fetchOne(db, sql: "SELECT COUNT(*) FROM indexed_files") ?? 0

        var out = "# File Scan Results (\(totalCount) files indexed)\n\n"

        out += "## File Types\n"
        for row in typeBreakdown {
          let type = row["fileType"] as? String ?? "unknown"
          let count = Self.rowInt(row["count"]) ?? 0
          out += "- \(type): \(count) files\n"
        }

        out += "\n## Project Indicators (build files found)\n"
        if projectIndicators.isEmpty {
          out += "- No project build files found\n"
        } else {
          for row in projectIndicators {
            let filename = row["filename"] as? String ?? ""
            let path = row["path"] as? String ?? ""
            // Extract project directory name
            let dir = (path as NSString).deletingLastPathComponent
            let projectName = (dir as NSString).lastPathComponent
            out += "- \(projectName)/\(filename)\n"
          }
        }

        out += "\n## Recently Modified Files\n"
        for row in recentFiles {
          let filename = row["filename"] as? String ?? ""
          let fileType = row["fileType"] as? String ?? ""
          let modifiedAt = row["modifiedAt"] as? String ?? ""
          out += "- \(filename) (\(fileType)) — modified \(modifiedAt)\n"
        }

        if !apps.isEmpty {
          out += "\n## Installed Applications\n"
          let appNames = apps.compactMap {
            ($0["filename"] as? String)?.replacingOccurrences(of: ".app", with: "")
          }
          out += appNames.joined(separator: ", ")
          out += "\n"
        }

        let taskCandidates = try Row.fetchAll(
          db,
          sql: """
                SELECT description, priority, source
                FROM action_items
                WHERE deleted = 0 AND completed = 0
                ORDER BY
                    CASE priority
                        WHEN 'high' THEN 0
                        WHEN 'medium' THEN 1
                        ELSE 2
                    END,
                    COALESCE(relevanceScore, 999) ASC,
                    createdAt DESC
                LIMIT 8
            """)

        if !taskCandidates.isEmpty {
          out += "\n## Existing Task Candidates\n"
          for row in taskCandidates {
            let description = row["description"] as? String ?? ""
            let priority = row["priority"] as? String ?? "normal"
            let source = row["source"] as? String ?? "unknown"
            out += "- [\(priority)] \(description) (source: \(source))\n"
          }
        }

        log(
          "Tool get_file_scan_results: \(totalCount) files, \(projectIndicators.count) projects, \(apps.count) apps"
        )
        return out
      }
      guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
      return result
    } catch {
      logError("Tool get_file_scan_results failed", error: error)
      throw error
    }
  }

  /// Return email/calendar insights from background reading
  private static func executeGetEmailInsights() -> String {
    var sections: [String] = []

    if let email = emailInsightsText, !email.isEmpty {
      sections.append("## Email Insights\n\(email)")
    }
    if let calendar = calendarInsightsText, !calendar.isEmpty {
      sections.append("## Calendar Insights\n\(calendar)")
    }

    if sections.isEmpty {
      return
        "No email insights available yet. The background reading may still be in progress, or no browser with a Gmail session was found."
    }

    return sections.joined(separator: "\n\n")
  }

  /// Set user preferences (language, name)
  private static func executeSetUserPreferences(
    _ args: [String: Any],
    expectedOwnerID: String?,
    api: APIClient
  ) async -> String {
    var results: [String] = []

    if let language = args["language"] as? String, !language.isEmpty {
      let normalizedLanguage = AssistantSettings.normalizeTranscriptionLanguageCode(language)
      var languageSaved = true
      if let expectedOwnerID {
        do {
          _ = try await api.updateUserLanguage(
            normalizedLanguage,
            expectedOwnerId: expectedOwnerID,
            authorizationSnapshot: currentOwnerAuthorizationSnapshot)
        } catch {
          logError("Tool set_user_preferences: failed to save language", error: error)
          languageSaved = false
        }
        guard isExpectedOwnerCurrent(expectedOwnerID) else {
          return authorizedOwnerChangedResult()
        }
      }
      if languageSaved {
        AssistantSettings.shared.transcriptionLanguage = normalizedLanguage
        let supportsMulti = AssistantSettings.supportsAutoDetect(normalizedLanguage)
        AssistantSettings.shared.transcriptionAutoDetect = supportsMulti
        results.append("Language set to \(normalizedLanguage)")
      } else {
        results.append("Error: the language could not be saved and is unchanged")
      }
    }

    if let name = args["name"] as? String, !name.isEmpty {
      guard isExpectedOwnerCurrent(expectedOwnerID) else {
        return authorizedOwnerChangedResult()
      }
      await AuthService.shared.updateGivenName(
        name,
        expectedOwnerID: expectedOwnerID,
        authorizationSnapshot: currentOwnerAuthorizationSnapshot)
      guard isExpectedOwnerCurrent(expectedOwnerID) else {
        return authorizedOwnerChangedResult()
      }
      results.append("Name updated to \(name)")
    }

    if results.isEmpty {
      return
        "No preferences were changed. Provide 'language' (code like 'en', 'es', 'ja') and/or 'name' (string)."
    }
    return results.joined(separator: ". ") + "."
  }

  // MARK: - Knowledge Graph Tool

  /// Save a knowledge graph extracted by the AI during file exploration
  private static func executeSaveKnowledgeGraph(
    _ args: [String: Any],
    expectedOwnerID: String?
  ) async -> String {
    guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
    var nodesArray = args["nodes"] as? [[String: Any]]
    var edgesArray = args["edges"] as? [[String: Any]] ?? []
    // Only the backend-extract path when there is text to extract from. A blank or
    // whitespace-only `discovery_text` alongside explicit nodes/edges must still save
    // the provided graph — the manifest keeps nodes/edges accepted for compatibility.
    let discoveryText =
      (args["discovery_text"] as? String)?
      .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    if !discoveryText.isEmpty {
      switch await KnowledgeGraphToolSupport.resolveDiscoveryText(
        discoveryText, expectedOwnerId: expectedOwnerID)
      {
      case .success(let graph):
        nodesArray = graph.nodesAsPayload
        edgesArray = graph.edgesAsPayload
      case .failure(let message):
        // Explicit nodes are a usable graph on their own; losing them because the
        // extract call failed would be a regression of the compatibility path.
        guard nodesArray != nil else { return message }
        DesktopDiagnosticsManager.shared.recordFallback(
          area: "knowledge_graph",
          from: "backend_extract",
          to: "tool_provided_nodes",
          reason: "extract_failed",
          outcome: .degraded)
      }
    }
    guard let nodesArray else {
      return "Error: 'discovery_text' or 'nodes' is required"
    }

    let now = Date()
    var nodeRecords: [LocalKGNodeRecord] = []
    var edgeRecords: [LocalKGEdgeRecord] = []

    // Deduplicate nodes by label (case-insensitive)
    var seenLabels: [String: String] = [:]  // lowercase label → nodeId
    var idRemap: [String: String] = [:]  // original id → canonical id

    for node in nodesArray {
      guard let id = node["id"] as? String,
        let label = node["label"] as? String
      else { continue }

      let nodeType = node["node_type"] as? String ?? "concept"
      let aliases = node["aliases"] as? [String] ?? []
      let lowerLabel = label.lowercased()

      if let existingId = seenLabels[lowerLabel] {
        idRemap[id] = existingId
        continue
      }

      seenLabels[lowerLabel] = id
      idRemap[id] = id

      var aliasesJson: String?
      if !aliases.isEmpty, let data = try? JSONEncoder().encode(aliases) {
        aliasesJson = String(data: data, encoding: .utf8)
      }

      nodeRecords.append(
        LocalKGNodeRecord(
          nodeId: id,
          label: label,
          nodeType: nodeType,
          aliasesJson: aliasesJson,
          sourceFileIds: nil,
          createdAt: now,
          updatedAt: now
        ))
    }

    for edge in edgesArray {
      guard let sourceId = edge["source_id"] as? String,
        let targetId = edge["target_id"] as? String,
        let label = edge["label"] as? String
      else { continue }

      let remappedSource = idRemap[sourceId] ?? sourceId
      let remappedTarget = idRemap[targetId] ?? targetId

      // Skip self-referencing edges
      guard remappedSource != remappedTarget else { continue }

      let edgeId =
        "\(remappedSource)_\(remappedTarget)_\(label.lowercased().replacingOccurrences(of: " ", with: "_"))"
      edgeRecords.append(
        LocalKGEdgeRecord(
          edgeId: edgeId,
          sourceNodeId: remappedSource,
          targetNodeId: remappedTarget,
          label: label,
          createdAt: now
        ))
    }

    do {
      guard isExpectedOwnerCurrent(expectedOwnerID) else {
        return authorizedOwnerChangedResult()
      }
      try await KnowledgeGraphStorage.shared.mergeGraph(
        nodes: nodeRecords,
        edges: edgeRecords,
        authorization: LocalMutationAuthorization {
          isExpectedOwnerCurrent(expectedOwnerID)
        })
      guard isExpectedOwnerCurrent(expectedOwnerID) else {
        return authorizedOwnerChangedResult()
      }
      log("Local graph built with \(nodeRecords.count) nodes, \(edgeRecords.count) edges")
      onKnowledgeGraphUpdated?()
      return
        "OK: saved \(nodeRecords.count) nodes and \(edgeRecords.count) edges to local knowledge graph"
    } catch LocalMutationAuthorizationError.revoked {
      return authorizedOwnerChangedResult()
    } catch {
      logError("Tool save_knowledge_graph failed", error: error)
      return "Error: \(error.localizedDescription)"
    }
  }

  /// Present a follow-up question with quick-reply options to the user
  private static func executeAskFollowup(
    _ args: [String: Any],
    expectedOwnerID: String?
  ) async -> String {
    guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
    guard let question = args["question"] as? String else {
      return "Error: 'question' parameter is required"
    }
    let options = (args["options"] as? [String]) ?? []

    // Notify the UI to render quick-reply buttons
    onQuickReplyOptions?(options)
    onQuickReplyQuestion?(question)

    return "Presented to user: \"\(question)\" with options: \(options.joined(separator: ", "))"
  }

  /// Complete the onboarding process
  private static func executeCompleteOnboarding(
    _ args: [String: Any],
    expectedOwnerID: String?
  ) async -> String {
    guard isExpectedOwnerCurrent(expectedOwnerID) else { return authorizedOwnerChangedResult() }
    guard let appState = onboardingAppState else {
      return "Error: onboarding not active"
    }

    // Log analytics for each permission
    let permissions: [(String, Bool)] = [
      ("screen_recording", appState.hasScreenRecordingPermission),
      ("microphone", appState.hasMicrophonePermission),
      ("accessibility", appState.hasAccessibilityPermission),
      ("automation", appState.hasAutomationPermission),
    ]
    for (name, granted) in permissions {
      if granted {
        AnalyticsManager.shared.permissionGranted(permission: name)
      } else {
        AnalyticsManager.shared.permissionSkipped(permission: name)
      }
    }

    // Mark that the tool was called so the "Continue to App" button shows even after restart
    OnboardingChatPersistence.markToolCompleted()

    // Call the completion callback
    onCompleteOnboarding?()

    // Clean up state
    onboardingAppState = nil
    onCompleteOnboarding = nil
    onQuickReplyOptions = nil
    onQuickReplyQuestion = nil
    onKnowledgeGraphUpdated = nil
    onScanFilesCompleted = nil
    onPermissionPending = nil
    fileScanFileCount = 0

    return "Onboarding completed successfully! The app is now set up."
  }

  // MARK: - Date Validation

  /// Validates an ISO 8601 date string has a timezone offset by parsing it.
  /// Catches format errors (missing timezone, garbage input). Calendar validity
  /// (e.g. Feb 30 -> Mar 1 normalization) is left to the backend's datetime parser.
  static func validateISODate(_ dateStr: String, paramName: String) -> (valid: String?, error: String?) {
    let formatter = ISO8601DateFormatter()
    formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    if formatter.date(from: dateStr) != nil {
      return (dateStr, nil)
    }
    formatter.formatOptions = [.withInternetDateTime]
    if formatter.date(from: dateStr) != nil {
      return (dateStr, nil)
    }
    return (
      nil,
      "Error: \(paramName) must be ISO format with timezone offset (e.g. 2024-01-19T15:00:00-08:00 or 2024-01-19T15:00:00+07:00). Got: \(dateStr)"
    )
  }

  // MARK: - Backend RAG Tools

  /// The model-visible failure envelope for a tool that did not succeed.
  ///
  /// `relay-tool-result.ts` treats `ok:false` (or an `error` key) as canonical and
  /// flips the invocation outcome to `failed`. Returning prose instead left a failed
  /// write indistinguishable from a successful one, which is how "I've added that"
  /// was spoken over a write that never landed.
  nonisolated static func toolFailureEnvelope(code: String, message: String) -> String {
    let payload: [String: Any] = ["ok": false, "error": ["code": code, "message": message]]
    guard let data = try? JSONSerialization.data(withJSONObject: payload),
      let json = String(data: data, encoding: .utf8)
    else {
      return "{\"ok\":false,\"error\":{\"code\":\"\(code)\"}}"
    }
    return json
  }

  /// Production constructor for already-typed per-record sections. This is the
  /// executor boundary used by recap and backend read tools; it deliberately
  /// does not parse rendered Markdown back into records.
  nonisolated static func typedReadToolResult(
    toolName: String,
    sections: [[String: Any]],
    totals: [String: Int]
  ) -> String {
    let payload: [String: Any] = [
      "ok": true,
      "tool": toolName,
      "totals": totals,
      "sections": sections,
    ]
    guard let data = try? JSONSerialization.data(withJSONObject: payload, options: [.sortedKeys]),
      let json = String(data: data, encoding: .utf8)
    else {
      return toolFailureEnvelope(
        code: "typed_tool_result_encoding_failed", message: "The typed tool result could not be encoded.")
    }
    return json
  }

  /// Encodes the value-typed recap only after the GRDB read has crossed back
  /// to the executor actor. No `[String: Any]` value escapes the database
  /// closure under strict concurrency checking.
  private nonisolated static func typedDailyRecapToolResult(
    _ result: DailyRecapReadResult
  ) -> String {
    let payload = DailyRecapPayload(
      ok: true,
      tool: "get_daily_recap",
      totals: result.totals,
      sections: result.sections)
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys]
    guard let data = try? encoder.encode(payload),
      let json = String(data: data, encoding: .utf8)
    else {
      return toolFailureEnvelope(
        code: "typed_tool_result_encoding_failed", message: "The typed tool result could not be encoded.")
    }
    return json
  }

  /// Builds the typed read-tool boundary without discarding the backend's rendered detail.
  /// Older servers may omit `sources`; in that case the rendered result remains the canonical
  /// model-visible content instead of becoming a successful empty section.
  nonisolated static func typedBackendReadToolResult(
    toolName: String,
    resultText: String,
    sources: [APIClient.ToolSource]?,
    references: [ChatCitationReference]
  ) -> String {
    let sources = sources ?? []
    guard !sources.isEmpty else {
      let content = resultText.isEmpty ? "No result text returned." : resultText
      return typedReadToolResult(
        toolName: toolName,
        sections: [["name": "text", "total": 1, "items": [content]]],
        totals: ["text": 1])
    }

    let sectionName =
      toolName == "get_action_items"
      ? "action_items"
      : toolName.contains("conversation") ? "conversations" : "memories"
    let segments = renderedRecordSegments(
      resultText, toolName: toolName, expectedCount: sources.count)
    let items: [[String: Any]] = sources.enumerated().map { index, source in
      var item: [String: Any] = [
        "title": source.title,
        "summary": source.preview,
        "sourceId": source.sourceID,
      ]
      if let createdAt = source.createdAt { item["createdAt"] = createdAt }
      if let momentTimestampMs = source.momentTimestampMs {
        item["momentTimestampMs"] = momentTimestampMs
      }
      if let appName = source.appName { item["appName"] = appName }
      if let url = source.url { item["url"] = url }
      if let segments { item["content"] = utf8Prefix(segments[index], maximumBytes: 2 * 1024) }
      if references.indices.contains(index) { item["citationMarker"] = "[\(references[index].ordinal)]" }
      return item
    }
    var sections: [[String: Any]] = [
      ["name": sectionName, "total": items.count, "items": items]
    ]
    var totals = [sectionName: items.count]
    if segments == nil, !resultText.isEmpty {
      sections.append(["name": "text", "total": 1, "items": [resultText]])
      totals["text"] = 1
    }
    return typedReadToolResult(toolName: toolName, sections: sections, totals: totals)
  }

  private nonisolated static func renderedRecordSegments(
    _ resultText: String,
    toolName: String,
    expectedCount: Int
  ) -> [String]? {
    guard expectedCount > 0 else { return nil }
    let pattern: String
    if toolName.contains("conversation") {
      pattern = #"(?m)^Conversation #\d+\s*$"#
    } else if toolName == "get_action_items" {
      pattern = #"(?m)^\d+\.\s+"#
    } else {
      pattern = #"(?m)^-\s+"#
    }
    guard let expression = try? NSRegularExpression(pattern: pattern) else { return nil }
    let range = NSRange(resultText.startIndex..., in: resultText)
    let matches = expression.matches(in: resultText, range: range)
    guard matches.count == expectedCount else { return nil }
    return renderedRecordSegmentsForTesting(
      resultText, matchRanges: matches.map(\.range), expectedCount: expectedCount)
  }

  nonisolated static func renderedRecordSegmentsForTesting(
    _ resultText: String,
    matchRanges: [NSRange],
    expectedCount: Int
  ) -> [String]? {
    guard matchRanges.count == expectedCount else { return nil }
    let fullRange = NSRange(resultText.startIndex..., in: resultText)
    let segments: [String] = matchRanges.enumerated().compactMap { index, matchRange in
      let start = matchRange.location
      let end = index + 1 < matchRanges.count ? matchRanges[index + 1].location : fullRange.length
      guard let segmentRange = Range(NSRange(location: start, length: end - start), in: resultText)
      else { return nil }
      return resultText[segmentRange].trimmingCharacters(in: .whitespacesAndNewlines)
    }
    return segments.count == expectedCount ? segments : nil
  }

  private nonisolated static func utf8Prefix(_ value: String, maximumBytes: Int) -> String {
    guard value.utf8.count > maximumBytes else { return value }
    let suffix = "…"
    let contentLimit = max(0, maximumBytes - suffix.utf8.count)
    var bytes = 0
    var result = ""
    for character in value {
      let size = String(character).utf8.count
      guard bytes + size <= contentLimit else { break }
      result.append(character)
      bytes += size
    }
    return result + suffix
  }

  nonisolated static func resolvingCitationMarkers(
    in result: String,
    references: [ChatCitationReference]
  ) -> String {
    var resolved = result
    for (index, reference) in references.enumerated() {
      resolved = resolved.replacingOccurrences(
        of: "{{cite:\(index + 1)}}", with: "[\(reference.ordinal)]")
    }
    return resolved.replacingOccurrences(
      of: #"\s*\{\{cite:\d+\}\}"#,
      with: "",
      options: .regularExpression)
  }

  nonisolated static func backendConversationDefaults(
    surfaceKind: String?
  ) -> (limit: Int, includeTranscript: Bool) {
    let realtime = surfaceKind == "realtime" || surfaceKind == "realtime_voice"
    return realtime ? (5, false) : (20, true)
  }

  private static func executeBackendTool(
    _ toolCall: ToolCall,
    runID: String?,
    attemptID: String?,
    surfaceKind: String?,
    expectedOwnerID: String?,
    api: APIClient
  ) async -> String {
    let args = toolCall.arguments
    let conversationDefaults = backendConversationDefaults(surfaceKind: surfaceKind)

    func backendFailureEnvelope(_ response: APIClient.ToolResponse) -> String {
      toolFailureEnvelope(code: "backend_tool_failed", message: response.resultText)
    }

    func annotated(_ response: APIClient.ToolResponse) async -> String {
      if response.isError { return backendFailureEnvelope(response) }
      let sources: [APIClient.ToolSource]
      if let typedSources = response.sources {
        sources = typedSources
      } else {
        sources = await legacyListToolSources(
          toolName: toolCall.name,
          arguments: args,
          expectedOwnerID: expectedOwnerID,
          api: api)
      }
      let references = await ChatCitationProvenanceRegistry.shared.register(
        sources, runID: runID, attemptID: attemptID)
      return typedBackendReadToolResult(
        toolName: toolCall.name,
        resultText: response.resultText,
        sources: sources,
        references: references)
    }

    do {
      // Validate date parameters before sending to backend
      var validatedStartDate: String? = nil
      var validatedEndDate: String? = nil
      if let sd = args["start_date"] as? String {
        let result = validateISODate(sd, paramName: "start_date")
        if let error = result.error { return error }
        validatedStartDate = result.valid
      }
      if let ed = args["end_date"] as? String {
        let result = validateISODate(ed, paramName: "end_date")
        if let error = result.error { return error }
        validatedEndDate = result.valid
      }

      switch toolCall.name {
      case "get_conversations":
        let resp = try await api.toolGetConversations(
          startDate: validatedStartDate,
          endDate: validatedEndDate,
          limit: args["limit"] as? Int ?? conversationDefaults.limit,
          offset: args["offset"] as? Int ?? 0,
          includeTranscript: args["include_transcript"] as? Bool ?? conversationDefaults.includeTranscript,
          expectedOwnerId: expectedOwnerID,
          authorizationSnapshot: currentOwnerAuthorizationSnapshot
        )
        return await annotated(resp)

      case "search_conversations":
        guard let query = args["query"] as? String, !query.isEmpty else {
          return "Error: query is required"
        }
        let resp = try await api.toolSearchConversations(
          query: query,
          startDate: validatedStartDate,
          endDate: validatedEndDate,
          limit: args["limit"] as? Int ?? 5,
          includeTranscript: args["include_transcript"] as? Bool ?? conversationDefaults.includeTranscript,
          expectedOwnerId: expectedOwnerID,
          authorizationSnapshot: currentOwnerAuthorizationSnapshot
        )
        return await annotated(resp)

      case "get_memories":
        let resp = try await api.toolGetMemories(
          limit: args["limit"] as? Int ?? 50,
          offset: args["offset"] as? Int ?? 0,
          startDate: validatedStartDate,
          endDate: validatedEndDate,
          expectedOwnerId: expectedOwnerID,
          authorizationSnapshot: currentOwnerAuthorizationSnapshot
        )
        return await annotated(resp)

      case "search_memories":
        guard let query = args["query"] as? String, !query.isEmpty else {
          return "Error: query is required"
        }
        let resp = try await api.toolSearchMemories(
          query: query,
          limit: args["limit"] as? Int ?? 5,
          expectedOwnerId: expectedOwnerID,
          authorizationSnapshot: currentOwnerAuthorizationSnapshot
        )
        return await annotated(resp)

      case "get_action_items":
        var validatedDueStart: String? = nil
        var validatedDueEnd: String? = nil
        if let ds = args["due_start_date"] as? String {
          let result = validateISODate(ds, paramName: "due_start_date")
          if let error = result.error { return error }
          validatedDueStart = result.valid
        }
        if let de = args["due_end_date"] as? String {
          let result = validateISODate(de, paramName: "due_end_date")
          if let error = result.error { return error }
          validatedDueEnd = result.valid
        }
        let resp = try await api.toolGetActionItems(
          limit: args["limit"] as? Int ?? 50,
          offset: args["offset"] as? Int ?? 0,
          completed: args["completed"] as? Bool,
          startDate: validatedStartDate,
          endDate: validatedEndDate,
          dueStartDate: validatedDueStart,
          dueEndDate: validatedDueEnd,
          expectedOwnerId: expectedOwnerID,
          authorizationSnapshot: currentOwnerAuthorizationSnapshot
        )
        return await annotated(resp)
      case "create_action_item":
        guard let desc = args["description"] as? String, !desc.isEmpty else {
          return "Error: description is required"
        }
        var validatedDueAt: String? = nil
        if let da = args["due_at"] as? String {
          let result = validateISODate(da, paramName: "due_at")
          if let error = result.error { return error }
          validatedDueAt = result.valid
        }
        let resp = try await api.toolCreateActionItem(
          description: desc,
          dueAt: validatedDueAt,
          conversationId: args["conversation_id"] as? String,
          expectedOwnerId: expectedOwnerID,
          authorizationSnapshot: currentOwnerAuthorizationSnapshot
        )
        guard
          await executeBackendTaskWritePostEffects(
            toolName: "create_action_item",
            expectedOwnerID: expectedOwnerID,
            refreshTasksFromServer: {
              await TasksStore.shared.refreshDashboardTasksFromServer(
                expectedOwnerID: expectedOwnerID,
                authorizationSnapshot: currentOwnerAuthorizationSnapshot)
            })
        else { return authorizedOwnerChangedResult() }
        return resp.isError ? backendFailureEnvelope(resp) : resp.resultText
      case "update_action_item":
        guard let itemId = resolveActionItemID(args) else {
          return "Error: action_item_id is required"
        }
        var validatedUpdateDueAt: String? = nil
        if let da = args["due_at"] as? String {
          let result = validateISODate(da, paramName: "due_at")
          if let error = result.error { return error }
          validatedUpdateDueAt = result.valid
        }
        let update = {
          try await api.toolUpdateActionItem(
            id: itemId,
            completed: args["completed"] as? Bool,
            description: args["description"] as? String,
            dueAt: validatedUpdateDueAt,
            expectedOwnerId: expectedOwnerID,
            authorizationSnapshot: currentOwnerAuthorizationSnapshot
          )
        }
        let resp = try await finishingTask(
          itemId, when: args["completed"] as? Bool == true, update: update)
        guard
          await executeBackendTaskWritePostEffects(
            toolName: "update_action_item",
            expectedOwnerID: expectedOwnerID,
            refreshTasksFromServer: {
              await TasksStore.shared.refreshDashboardTasksFromServer(
                expectedOwnerID: expectedOwnerID,
                authorizationSnapshot: currentOwnerAuthorizationSnapshot)
            })
        else { return authorizedOwnerChangedResult() }
        return resp.isError ? backendFailureEnvelope(resp) : resp.resultText
      case "create_calendar_event":
        guard let rawTitle = args["title"] as? String else {
          return "Error: title is required"
        }
        let title = rawTitle.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !title.isEmpty else {
          return "Error: title is required"
        }
        guard let startTime = args["start_time"] as? String, !startTime.isEmpty else {
          return "Error: start_time is required"
        }
        guard let endTime = args["end_time"] as? String, !endTime.isEmpty else {
          return "Error: end_time is required"
        }
        let validatedStart = validateISODate(startTime, paramName: "start_time")
        if let error = validatedStart.error { return error }
        let validatedEnd = validateISODate(endTime, paramName: "end_time")
        if let error = validatedEnd.error { return error }
        let resp = try await api.toolCreateCalendarEvent(
          title: title,
          startTime: validatedStart.valid ?? startTime,
          endTime: validatedEnd.valid ?? endTime,
          description: args["description"] as? String,
          location: args["location"] as? String,
          attendees: args["attendees"] as? String,
          expectedOwnerId: expectedOwnerID,
          authorizationSnapshot: currentOwnerAuthorizationSnapshot
        )
        return resp.isError ? backendFailureEnvelope(resp) : resp.resultText
      default:
        return "Unknown backend tool: \(toolCall.name)"
      }
    } catch {
      log("Backend tool error (\(toolCall.name)): \(error)")
      return toolFailureEnvelope(
        code: "backend_tool_unreachable",
        message: "Error calling backend: \(error.localizedDescription)")
    }
  }

  /// Compatibility for development servers that predate the typed `sources` field. It never
  /// guesses from titles or prose: the same owner-bound list endpoint is queried with the same
  /// filters, and its canonical entity IDs become the temporary typed projection. Once every
  /// deployed backend returns `sources`, this path becomes an inert fallback.
  private static func legacyListToolSources(
    toolName: String,
    arguments: [String: Any],
    expectedOwnerID: String?,
    api: APIClient
  ) async -> [APIClient.ToolSource] {
    guard isExpectedOwnerCurrent(expectedOwnerID) else { return [] }
    let limit = min(max(arguments["limit"] as? Int ?? 20, 1), 128)
    let offset = max(arguments["offset"] as? Int ?? 0, 0)
    let formatter = ISO8601DateFormatter()
    formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    let fallbackFormatter = ISO8601DateFormatter()
    func date(_ key: String) -> Date? {
      guard let value = arguments[key] as? String else { return nil }
      return formatter.date(from: value) ?? fallbackFormatter.date(from: value)
    }
    func iso(_ value: Date?) -> String? {
      value.map { formatter.string(from: $0) }
    }

    do {
      switch toolName {
      case "get_conversations":
        let values = try await api.getConversations(
          limit: limit,
          offset: offset,
          startDate: date("start_date"),
          endDate: date("end_date"),
          authorizationSnapshot: currentOwnerAuthorizationSnapshot)
        guard isExpectedOwnerCurrent(expectedOwnerID) else { return [] }
        return values.map {
          APIClient.ToolSource(
            kind: ChatCitationReference.Kind.conversation.rawValue,
            sourceID: $0.id,
            title: $0.title,
            preview: $0.overview,
            createdAt: iso($0.createdAt),
            momentTimestampMs: nil,
            appName: nil,
            url: nil)
        }
      case "get_memories":
        // The v3 list has no date-range filter. Refuse a potentially different result set rather
        // than attach plausible-but-wrong memories when the legacy tool call was date-scoped.
        guard arguments["start_date"] == nil, arguments["end_date"] == nil else { return [] }
        let values = try await api.getMemories(
          limit: limit,
          offset: offset,
          authorizationSnapshot: currentOwnerAuthorizationSnapshot)
        guard isExpectedOwnerCurrent(expectedOwnerID) else { return [] }
        return values.map {
          APIClient.ToolSource(
            kind: ChatCitationReference.Kind.memory.rawValue,
            sourceID: $0.id,
            title: $0.headline ?? "Memory",
            preview: $0.content,
            createdAt: iso($0.createdAt),
            momentTimestampMs: nil,
            appName: $0.sourceApp,
            url: nil)
        }
      case "get_action_items":
        let response = try await api.getActionItems(
          limit: limit,
          offset: offset,
          completed: arguments["completed"] as? Bool,
          startDate: date("start_date"),
          endDate: date("end_date"),
          dueStartDate: date("due_start_date"),
          dueEndDate: date("due_end_date"),
          expectedOwnerId: expectedOwnerID,
          authorizationSnapshot: currentOwnerAuthorizationSnapshot)
        guard isExpectedOwnerCurrent(expectedOwnerID) else { return [] }
        return response.items.map {
          APIClient.ToolSource(
            kind: ChatCitationReference.Kind.task.rawValue,
            sourceID: $0.id,
            title: $0.description,
            preview: $0.contextSummary ?? $0.description,
            createdAt: iso($0.createdAt),
            momentTimestampMs: nil,
            appName: nil,
            url: nil)
        }
      default:
        return []
      }
    } catch {
      return []
    }
  }
}
