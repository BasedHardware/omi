import Combine
import OmiTheme
import SwiftUI

/// The same Activity rows are used by the product and headless render evidence.
/// Owns failure navigation and retry feedback without introducing another chat.
struct FailedConversationsActivitySection: View {
  let conversations: [ServerConversation]
  var showHeader = true
  let onOpen: (ServerConversation) -> Void
  let retry: (ServerConversation) async throws -> Void
  /// Reads the conversation again after the server refused a retry.
  var refresh: (ServerConversation) async -> Void = { _ in }

  var body: some View {
    VStack(alignment: .leading, spacing: 12) {
      if !conversations.isEmpty {
        if showHeader { Text("Needs attention").font(.headline).foregroundStyle(Ink.primary) }
        ForEach(conversations) { conversation in
          FailureActivityRow(
            conversation: conversation, onOpen: { onOpen(conversation) },
            retry: {
              try await retry(conversation)
            }, refresh: { await refresh(conversation) })
        }
      }
    }
    .accessibilityIdentifier("activity-failed-conversations")
  }
}

@MainActor
final class FailureActivityRetryController: ObservableObject {
  @Published private(set) var busy = false
  @Published private(set) var failed = false
  /// The server answered that it is still working on this conversation, so there is nothing to
  /// retry. True until a newer answer settles it, or for as long as the phone remembers it.
  @Published private(set) var stillWorking = false
  static let refusalLifetimeSeconds: Double = 600

  private let retry: () async throws -> Void
  private let refresh: () async -> Void
  private let sleeper: ProcessingConversationWatcher.Sleeper
  private var refused: ServerConversation?
  private var expiry: Task<Void, Never>?

  init(
    retry: @escaping () async throws -> Void,
    refresh: @escaping () async -> Void = {},
    sleeper: @escaping ProcessingConversationWatcher.Sleeper = { try await Task.sleep(nanoseconds: $0) }
  ) {
    self.retry = retry
    self.refresh = refresh
    self.sleeper = sleeper
  }

  deinit { expiry?.cancel() }

  func run(_ conversation: ServerConversation) async {
    guard !busy else { return }
    busy = true
    failed = false
    defer { busy = false }
    do { try await retry() } catch APIError.httpError(statusCode: 409, detail: _) {
      refused = conversation
      stillWorking = true
      expiry?.cancel()
      expiry = Task { [weak self, sleeper] in
        guard (try? await sleeper(UInt64(Self.refusalLifetimeSeconds * 1_000_000_000))) != nil else { return }
        await self?.refresh()
        guard !Task.isCancelled else { return }
        self?.stillWorking = false
      }
      await refresh()
    } catch { failed = true }
  }

  /// A row the server settled since the refusal can be retried again. The same answer as before
  /// cannot: that is the one the server refused.
  func observe(_ answer: ServerConversation) {
    guard stillWorking, let refused, answer.status == .completed || answer.status == .failed,
      answer.status != refused.status || answer.updatedAt != refused.updatedAt
        || answer.transcriptionWait != refused.transcriptionWait
    else { return }
    stillWorking = false
    expiry?.cancel()
  }
}

/// What an Activity row says about its conversation and the one action the server will accept for it.
struct FailureActivityPresentation: Equatable {
  enum Action: Equatable { case tryAgain, viewPlan }

  let status: String
  let action: Action?

  init(_ conversation: ServerConversation, stillWorking: Bool = false) {
    if let wait = conversation.transcriptionWait {
      status = wait.label
      action = wait == .held ? .viewPlan : nil
    } else if stillWorking {
      (status, action) = ("Still processing", nil)
    } else {
      (status, action) = ("Processing failed", .tryAgain)
    }
  }
}

private struct FailureActivityRow: View {
  let conversation: ServerConversation
  let onOpen: () -> Void
  @StateObject private var retryState: FailureActivityRetryController

  init(
    conversation: ServerConversation, onOpen: @escaping () -> Void, retry: @escaping () async throws -> Void,
    refresh: @escaping () async -> Void
  ) {
    self.conversation = conversation
    self.onOpen = onOpen
    _retryState = StateObject(wrappedValue: FailureActivityRetryController(retry: retry, refresh: refresh))
  }

  private var presentation: FailureActivityPresentation {
    FailureActivityPresentation(conversation, stillWorking: retryState.stillWorking)
  }

  private var isWaiting: Bool {
    conversation.transcriptionWait.map { $0 != .failed } ?? false
  }

  var body: some View {
    HStack(spacing: 12) {
      Image(systemName: isWaiting ? "waveform" : "exclamationmark.triangle")
        .foregroundStyle(Ink.secondary)
      Button(action: onOpen) {
        VStack(alignment: .leading, spacing: 4) {
          Text(conversation.isLocked ? "Processing failed" : conversation.displayTitle)
            .font(.body).foregroundStyle(Ink.primary)
          Text("\(presentation.status) · \(OmiDateFormat.timestamp(conversation.startedAt ?? conversation.createdAt))")
            .font(.caption).foregroundStyle(Ink.secondary)
          if retryState.failed { Text("Couldn't retry. Try again.").font(.caption).foregroundStyle(Ink.primary) }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
      }
      .buttonStyle(.plain)
      switch presentation.action {
      case .tryAgain:
        Button(retryState.busy ? "Retrying…" : "Try Again") {
          Task { await retryState.run(conversation) }
        }
        .buttonStyle(OmiButtonStyle(.secondary, size: .compact))
        .disabled(retryState.busy)
        .accessibilityIdentifier("activity-retry-\(conversation.id)")
      case .viewPlan:
        Button("View Plan") {
          NotificationCenter.default.post(name: .navigateToPlanSettings, object: nil)
        }
        .buttonStyle(OmiButtonStyle(.secondary, size: .compact))
        .accessibilityIdentifier("activity-view-plan-\(conversation.id)")
      case nil: EmptyView()
      }
    }
    .padding(14)
    .onChange(of: conversation) { _, answer in retryState.observe(answer) }
    .accessibilityIdentifier("activity-failed-\(conversation.id)")
  }
}

struct HomeFailuresMovedState: View {
  let openActivity: () -> Void

  var body: some View {
    VStack(spacing: 12) {
      Text("No conversations here").font(.headline).foregroundStyle(Ink.primary)
      Button("Activity", action: openActivity).buttonStyle(OmiButtonStyle(.secondary))
    }
    .frame(maxWidth: .infinity, minHeight: 180)
    .accessibilityIdentifier("home-failures-moved")
  }
}
