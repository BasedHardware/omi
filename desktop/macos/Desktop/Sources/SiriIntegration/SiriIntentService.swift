import Foundation

enum SiriFailure: Error, Equatable {
  case auth, network, quota, rateLimited, server, cancelled, unsupported
  case recordingOff, micDenied, nothingToStop, capturePaused

  var outcome: String {
    switch self {
    case .auth, .micDenied: "auth"
    case .network: "network"
    case .quota: "quota"
    case .rateLimited: "rate_limited"
    case .server, .recordingOff, .nothingToStop, .capturePaused: "server"
    case .cancelled: "cancelled"
    case .unsupported: "server"
    }
  }

  func message(for action: String) -> String {
    if action == "ask" {
      switch self {
      case .auth: return "Open Omi and sign in first."
      case .network: return "Omi couldn't finish the answer. Open Omi and ask in chat."
      case .quota: return "Your Omi limit has been reached."
      case .rateLimited: return "Omi is receiving too many requests. Try again shortly."
      case .unsupported: return "What would you like to ask Omi?"
      case .cancelled: return "The question was cancelled."
      default: return "Omi couldn't answer right now. Open Omi and try again."
      }
    }
    if action == "start_listening" || action == "stop_listening" {
      switch self {
      case .recordingOff: return "Turn on audio recording in Omi first."
      case .micDenied: return "Allow microphone access in Omi first."
      case .nothingToStop: return "Omi isn't listening right now."
      case .capturePaused: return "Omi is paused. Open Omi to resume."
      case .auth: return "Open Omi and sign in first."
      case .network: return "I couldn't reach Omi to control listening."
      case .quota: return "Your Omi limit has been reached, so listening couldn't start."
      case .rateLimited: return "Omi is receiving too many requests. Try again shortly."
      case .server, .unsupported:
        return action == "start_listening"
          ? "Omi couldn't start listening right now." : "Omi couldn't stop listening right now."
      case .cancelled: return "The action was cancelled."
      }
    }
    let changed = action == "complete" ? "the task wasn't changed" : "nothing was saved"
    switch self {
    case .auth: return "Open Omi and sign in first."
    case .network:
      return action == "open" ? "I couldn't reach Omi to open that." : "I couldn't reach Omi, so \(changed)."
    case .quota: return "Your Omi limit has been reached, so \(changed)."
    case .rateLimited: return "Omi is receiving too many requests. Try again shortly."
    case .server:
      return action == "open"
        ? "Omi couldn't open that right now."
        : action == "complete" ? "Omi couldn't change the task right now." : "Omi couldn't save that right now."
    case .cancelled: return "The action was cancelled."
    case .recordingOff, .micDenied, .nothingToStop, .capturePaused: return "Omi couldn't complete that action."
    case .unsupported:
      return action == "open"
        ? "That item is no longer available in Omi."
        : action == "create_note_fields"
          ? "Omi can only save note text to Memories."
          : action == "create_task_fields"
            ? "Omi can only create tasks with a title, due date, and the Omi list."
            : action == "complete" ? "Omi can only change task completion through Siri." : "Tell Omi what to save."
    }
  }

  static func classify(_ error: Error) -> SiriFailure {
    if let scoped = error as? SiriActionFailure { return scoped.failure }
    if let failure = error as? SiriFailure { return failure }
    if error is CancellationError { return .cancelled }
    if let error = error as? APIError {
      switch error {
      case .unauthorized: return .auth
      case .httpError(let status, _):
        switch status {
        case 401, 403: return .auth
        case 402: return .quota
        case 429: return .rateLimited
        default: return .server
        }
      case .syncRateLimited: return .rateLimited
      case .invalidResponse, .decodingError: return .server
      default: return .server
      }
    }
    if let error = error as? URLError {
      return error.code == .cancelled ? .cancelled : .network
    }
    return .server
  }
}

enum SiriListeningState {
  static func requireActive(isTranscribing: Bool, isAwaitingMeeting: Bool) throws {
    if isAwaitingMeeting { throw SiriFailure.capturePaused }
    if !isTranscribing { throw SiriFailure.server }
  }
}

struct SiriActionFailure: LocalizedError, Equatable {
  let action: String
  let failure: SiriFailure
  var errorDescription: String? { failure.message(for: action) }
}

enum SiriAskResult {
  case answered(String)
  case pending, draft
}

enum SiriIntentService {
  @TaskLocal static var memoryWriter: (@Sendable (String) async throws -> ServerMemory)?
  @TaskLocal static var answerWriter: (@Sendable (String) async throws -> String?)?
  @TaskLocal static var taskCompletionWriter: (@Sendable (String) async throws -> TaskActionItem)?
  @TaskLocal static var taskCreationWriter: (@Sendable (String, Date?) async throws -> TaskActionItem)?
  static func normalizedMemory(_ input: String) -> String {
    var value = input.trimmingCharacters(in: .whitespacesAndNewlines)
    if value.lowercased().hasPrefix("that ") {
      value = String(value.dropFirst(5)).trimmingCharacters(in: .whitespacesAndNewlines)
    }
    return value
  }

  static func normalizedQuestion(_ input: String) -> String {
    var value = input.trimmingCharacters(in: .whitespacesAndNewlines)
    for prefix in ["ask omi about ", "ask omi ", "ask about ", "ask "] where value.lowercased().hasPrefix(prefix) {
      value = String(value.dropFirst(prefix.count)).trimmingCharacters(in: .whitespacesAndNewlines)
      break
    }
    return value
  }

  static func attemptedAnswerResult(_ answer: String?) -> SiriAskResult {
    answer.map(SiriAskResult.answered) ?? .pending
  }

  /// Use the canonical main-chat provider so Siri's turn belongs to the same
  /// journal and answer timeline as a typed Ask Omi turn.
  @MainActor
  static func ask(_ input: String) async throws -> SiriAskResult {
    let question = normalizedQuestion(input)
    guard !question.isEmpty else { throw SiriActionFailure(action: "ask", failure: .unsupported) }
    guard let authorization = RuntimeOwnerIdentity.captureAuthorizationSnapshot() else {
      throw SiriFailure.auth
    }
    if let answerWriter {
      let answer = try await answerWriter(question)
      guard RuntimeOwnerIdentity.isAuthorizationCurrent(authorization) else { throw SiriFailure.cancelled }
      // The writer ran. A missing response may follow an accepted send, so
      // opening chat must never cause an automatic second send.
      return attemptedAnswerResult(answer)
    }
    guard let provider = ChatProvider.mainInstance, provider.canAcceptSend else {
      return .draft
    }
    // Siri has a short execution window. Once a send starts, an unfinished
    // answer stays in main chat; opening that timeline must not duplicate it.
    let (stream, continuation) = AsyncStream<String?>.makeStream()
    Task { @MainActor in
      continuation.yield(await provider.sendMessage(question))
      continuation.finish()
    }
    let timeout = Task {
      do { try await Task.sleep(for: .seconds(18)) } catch { return }
      continuation.yield(nil)
      continuation.finish()
    }
    var iterator = stream.makeAsyncIterator()
    let answer = await iterator.next() ?? nil
    timeout.cancel()
    guard RuntimeOwnerIdentity.isAuthorizationCurrent(authorization) else { throw SiriFailure.cancelled }
    return attemptedAnswerResult(answer)
  }

  static func remember(_ input: String) async throws -> ServerMemory {
    try await remember(input, create: memoryWriter ?? liveCreateMemory)
  }

  /// The injected writer is also used by backend-free tests of the exact
  /// normalization and failure path used by RememberIntent.perform().
  static func remember(
    _ input: String,
    create: @Sendable (String) async throws -> ServerMemory
  ) async throws -> ServerMemory {
    let content = normalizedMemory(input)
    guard !content.isEmpty else { throw SiriActionFailure(action: "remember", failure: .unsupported) }
    do { return try await create(content) } catch {
      throw SiriActionFailure(action: "remember", failure: SiriFailure.classify(error))
    }
  }

  private static func liveCreateMemory(_ content: String) async throws -> ServerMemory {
    guard let authorization = RuntimeOwnerIdentity.captureAuthorizationSnapshot() else {
      throw SiriFailure.auth
    }
    let result = try await APIClient.shared.createMemory(
      content: content, visibility: "private", category: .manual, tags: ["siri"],
      expectedOwnerId: authorization.ownerID, authorizationSnapshot: authorization)
    return await confirmedMemoryResult(result) {
      guard RuntimeOwnerIdentity.isAuthorizationCurrent(authorization) else {
        throw LocalMutationAuthorizationError.revoked
      }
      _ = try await MemoryStorage.shared.syncServerMemory(
        result, authorization: TasksStore.localMutationAuthorization(snapshot: authorization))
    }
  }

  /// A confirmed backend create is the Remember success boundary. A cache
  /// refresh may be deferred after an account transition without causing a
  /// second server write on the user's next attempt.
  static func confirmedMemoryResult(
    _ result: ServerMemory,
    cache: @Sendable () async throws -> Void
  ) async -> ServerMemory {
    do {
      try await cache()
    } catch {
      log("Siri memory cache refresh deferred: \(error.localizedDescription)")
    }
    return result
  }

  static func completeTask(id: String) async throws -> TaskActionItem {
    try await completeTask(id: id, update: taskCompletionWriter ?? liveCompleteTask)
  }

  static func completeTask(
    id: String,
    update: @Sendable (String) async throws -> TaskActionItem
  ) async throws -> TaskActionItem {
    guard !id.hasPrefix("local_") else { throw SiriActionFailure(action: "complete", failure: .unsupported) }
    do { return try await update(id) } catch {
      throw SiriActionFailure(action: "complete", failure: SiriFailure.classify(error))
    }
  }

  @MainActor
  private static func liveCompleteTask(_ id: String) async throws -> TaskActionItem {
    guard let authorization = RuntimeOwnerIdentity.captureAuthorizationSnapshot() else {
      throw SiriFailure.auth
    }
    var confirmed: TaskActionItem?
    try await TasksStore.shared.finishTask(id: id, authorizationSnapshot: authorization) {
      confirmed = try await APIClient.shared.updateActionItem(
        id: id, completed: true, expectedOwnerId: authorization.ownerID,
        authorizationSnapshot: authorization)
    }
    guard let result = confirmed, RuntimeOwnerIdentity.isAuthorizationCurrent(authorization) else {
      throw SiriFailure.cancelled
    }
    do {
      try await ActionItemStorage.shared.syncTaskActionItems(
        [result],
        authorization: TasksStore.localMutationAuthorization(snapshot: authorization))
    } catch { log("Siri task cache refresh deferred: \(error.localizedDescription)") }
    return result
  }

  static func createTask(title: String, dueDate: Date?) async throws -> TaskActionItem {
    try await createTask(title: title, dueDate: dueDate, create: taskCreationWriter ?? liveCreateTask)
  }

  static func createTask(
    title: String, dueDate: Date?,
    create: @Sendable (String, Date?) async throws -> TaskActionItem
  ) async throws -> TaskActionItem {
    let trimmed = title.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { throw SiriActionFailure(action: "create", failure: .unsupported) }
    do { return try await create(trimmed, dueDate) } catch {
      throw SiriActionFailure(action: "create", failure: SiriFailure.classify(error))
    }
  }

  private static func liveCreateTask(_ title: String, _ dueDate: Date?) async throws -> TaskActionItem {
    guard let authorization = RuntimeOwnerIdentity.captureAuthorizationSnapshot() else {
      throw SiriFailure.auth
    }
    let result = try await APIClient.shared.createActionItem(
      description: title, dueAt: dueDate, source: "siri",
      expectedOwnerId: authorization.ownerID, authorizationSnapshot: authorization)
    guard RuntimeOwnerIdentity.isAuthorizationCurrent(authorization) else { throw SiriFailure.cancelled }
    do {
      try await ActionItemStorage.shared.syncTaskActionItems(
        [result],
        authorization: TasksStore.localMutationAuthorization(snapshot: authorization))
    } catch { log("Siri task cache refresh deferred: \(error.localizedDescription)") }
    return result
  }
}
