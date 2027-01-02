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
  /// The server refused a retry because it is still working on the conversation.
  var refused: (ServerConversation) async -> Void = { _ in }

  var body: some View {
    VStack(alignment: .leading, spacing: 12) {
      if !conversations.isEmpty {
        if showHeader { Text("Needs attention").font(.headline).foregroundStyle(Ink.primary) }
        ForEach(conversations) { conversation in
          FailureActivityRow(
            conversation: conversation, onOpen: { onOpen(conversation) },
            retry: {
              try await retry(conversation)
            }, refused: { await refused(conversation) })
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

  private let retry: () async throws -> Void
  private let refused: () async -> Void

  /// `refused` runs when the server answers that it is still working on this conversation.
  init(retry: @escaping () async throws -> Void, refused: @escaping () async -> Void = {}) {
    self.retry = retry
    self.refused = refused
  }

  func run() async {
    guard !busy else { return }
    busy = true
    failed = false
    defer { busy = false }
    do { try await retry() } catch APIError.httpError(statusCode: 409, detail: _) { await refused() } catch {
      failed = true
    }
  }
}

/// What an Activity row says about its conversation and the one action the server will accept for it.
struct FailureActivityPresentation: Equatable {
  enum Action: Equatable { case tryAgain, viewPlan }

  let status: String
  /// When it was recorded, unless the title says that already. Then only another day is worth naming.
  let when: String?
  let action: Action?

  init(_ conversation: ServerConversation, now: Date = Date()) {
    if let wait = conversation.transcriptionWait {
      status = wait.label
      action = wait == .held ? .viewPlan : nil
    } else {
      (status, action) = ("Processing failed", .tryAgain)
    }
    let start = conversation.startedAt ?? conversation.createdAt
    if conversation.isLocked || !conversation.titleSaysStartTime {
      when = OmiDateFormat.timestamp(start, now: now)
    } else {
      let isToday = Calendar.autoupdatingCurrent.isDate(start, inSameDayAs: now)
      when = isToday || !conversation.hasIdentifyingTitle ? nil : OmiDateFormat.dayHeader(start, now: now)
    }
  }
}

private struct FailureActivityRow: View {
  let conversation: ServerConversation
  let onOpen: () -> Void
  @StateObject private var retryState: FailureActivityRetryController

  init(
    conversation: ServerConversation, onOpen: @escaping () -> Void, retry: @escaping () async throws -> Void,
    refused: @escaping () async -> Void
  ) {
    self.conversation = conversation
    self.onOpen = onOpen
    _retryState = StateObject(wrappedValue: FailureActivityRetryController(retry: retry, refused: refused))
  }

  private var presentation: FailureActivityPresentation { FailureActivityPresentation(conversation) }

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
          Text([presentation.status, presentation.when].compactMap { $0 }.joined(separator: " · "))
            .font(.caption).foregroundStyle(Ink.secondary)
          if retryState.failed { Text("Couldn't retry. Try again.").font(.caption).foregroundStyle(Ink.primary) }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
      }
      .buttonStyle(.plain)
      switch presentation.action {
      case .tryAgain:
        Button(retryState.busy ? "Retrying…" : "Try Again") {
          Task { await retryState.run() }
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
