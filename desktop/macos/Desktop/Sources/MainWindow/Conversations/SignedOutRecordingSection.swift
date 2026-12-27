import OmiTheme
import SwiftUI

/// What was recorded while nobody was signed in: a line for the account that signed in afterwards,
/// and a question per recording for the account that was signed in before.
struct SignedOutRecordingSection: View {
  static let recordedBeforeSignIn = "Omi was recording before you signed in. That part isn't in your account."
  static let question = "Recorded while you were signed out. Keep or delete?"

  /// Runs once a kept recording is saved.
  let onSaved: () async -> Void
  @StateObject private var store = SignedOutRecordingStore()
  @ObservedObject private var auth = AuthState.shared

  var body: some View {
    VStack(spacing: 0) {
      if store.recordedBeforeSignIn {
        row(Self.recordedBeforeSignIn) {
          OmiIconButton("xmark", help: "Dismiss") { store.dismiss() }
            .accessibilityIdentifier("signed-out-recording-dismiss")
        }
      }
      ForEach(store.items) { item in
        row(Self.question, detail: Self.detail(item)) {
          Button("Keep") { Task { await store.keep(item, onSaved: onSaved) } }
            .buttonStyle(OmiButtonStyle(.secondary, size: .compact))
            .accessibilityIdentifier("signed-out-recording-keep")
          Button("Delete") { Task { await store.delete(item) } }
            .buttonStyle(OmiButtonStyle(.secondary, size: .compact))
            .accessibilityIdentifier("signed-out-recording-delete")
        }
        .disabled(store.busy)
      }
    }
    .task(id: auth.userId) { await store.load() }
    .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
      Task { await store.load() }
    }
  }

  static func detail(_ item: SignedOutRecordings.Item, now: Date = Date()) -> String {
    [OmiDateFormat.timestamp(item.startedAt, now: now), OmiDateFormat.duration(item.duration)].joined(separator: " · ")
  }

  private func row(
    _ text: String, detail: String? = nil, @ViewBuilder actions: () -> some View
  ) -> some View {
    HStack(spacing: 12) {
      Image(systemName: "waveform").foregroundStyle(Ink.secondary)
      VStack(alignment: .leading, spacing: 4) {
        Text(text).font(.body).foregroundStyle(Ink.primary)
        if let detail { Text(detail).font(.caption).foregroundStyle(Ink.secondary) }
      }
      .frame(maxWidth: .infinity, alignment: .leading)
      actions()
    }
    .padding(14)
  }
}

@MainActor
final class SignedOutRecordingStore: ObservableObject {
  @Published private(set) var items: [SignedOutRecordings.Item] = []
  @Published private(set) var recordedBeforeSignIn = false
  @Published private(set) var busy = false

  func load() async {
    let owner = AuthState.shared.userId
    recordedBeforeSignIn = SignInHistory().recordedBeforeSignIn(of: owner)
    let found = await RecordingOwnerScope.task { (try? await TranscriptionStorage.shared.signedOutRecordings()) ?? [] }
      .value
    items = owner == AuthState.shared.userId ? found : []
  }

  func dismiss() {
    SignInHistory().dismissRecordedBeforeSignIn()
    recordedBeforeSignIn = false
  }

  func keep(_ item: SignedOutRecordings.Item, onSaved: @escaping () async -> Void) async {
    guard
      let session = await answer({ try await TranscriptionStorage.shared.keepSignedOutRecording(item.id) })
    else { return }
    await RecordingOwnerScope.task {
      await ConversationFinalizationService.shared.finalizeSession(id: session, reason: .retry)
      if RecordingOwnerScope.isCurrent { await onSaved() }
    }.value
  }

  func delete(_ item: SignedOutRecordings.Item) async {
    _ = await answer { try await TranscriptionStorage.shared.deleteSignedOutRecording(item.id) }
  }

  private func answer<Value: Sendable>(_ operation: @escaping () async throws -> Value) async -> Value? {
    guard !busy else { return nil }
    busy = true
    defer { busy = false }
    let result = await RecordingOwnerScope.task { () -> Value? in
      do { return try await operation() } catch {
        logError("SignedOutRecordings: The answer could not be stored", error: error)
        return nil
      }
    }.value
    if result == nil {
      OmiToastCenter.shared.notice("Couldn't save your choice. Try again.", systemImage: "exclamationmark.triangle")
    }
    await load()
    return result
  }
}
