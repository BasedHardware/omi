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
  private struct Found {
    var owner: String?
    var items: [SignedOutRecordings.Item] = []
    var recordedBeforeSignIn = false
  }

  @Published private var latest = Found()
  @Published private(set) var busy = false

  /// Nothing of an account that has just left, before the next one is loaded.
  private var found: Found { latest.owner == AuthState.shared.userId ? latest : Found() }
  var items: [SignedOutRecordings.Item] { found.items }
  var recordedBeforeSignIn: Bool { found.recordedBeforeSignIn }

  func load() async {
    let owner = AuthState.shared.userId
    let items = await RecordingOwnerScope.task { (try? await TranscriptionStorage.shared.signedOutRecordings()) ?? [] }
      .value
    guard owner == AuthState.shared.userId else { return }
    latest = Found(owner: owner, items: items, recordedBeforeSignIn: SignInHistory().recordedBeforeSignIn(of: owner))
  }

  func dismiss() {
    SignInHistory().dismissRecordedBeforeSignIn(of: found.owner)
    latest.recordedBeforeSignIn = false
  }

  func keep(_ item: SignedOutRecordings.Item, onSaved: @escaping () async -> Void) async {
    guard
      let session = await answer(
        for: item.owner, { try await TranscriptionStorage.shared.keepSignedOutRecording(item.id) })
    else { return }
    await RecordingOwnerScope.task(for: item.owner) {
      await ConversationFinalizationService.shared.finalizeSession(id: session, reason: .retry)
      if RecordingOwnerScope.isCurrent { await onSaved() }
    }.value
  }

  func delete(_ item: SignedOutRecordings.Item) async {
    _ = await answer(for: item.owner) { try await TranscriptionStorage.shared.deleteSignedOutRecording(item.id) }
  }

  /// An answer belongs to the account it was asked for. Once another one is signed in, a tap that
  /// was still on its way does nothing.
  private func answer<Value: Sendable>(
    for owner: String, _ operation: @escaping () async throws -> Value
  ) async -> Value? {
    guard !busy, owner == AuthState.shared.userId else { return nil }
    busy = true
    defer { busy = false }
    let result = await RecordingOwnerScope.task(for: owner) { () -> Value? in
      do { return try await operation() } catch {
        logError("SignedOutRecordings: The answer could not be stored", error: error)
        return nil
      }
    }.value
    if result == nil, owner == AuthState.shared.userId {
      OmiToastCenter.shared.notice("Couldn't save your choice. Try again.", systemImage: "exclamationmark.triangle")
    }
    await load()
    return result
  }
}
