import Foundation

/// Ties recording work to the account it was started for.
///
/// Recording rows are addressed by per-account ids, and the work that writes,
/// finishes and uploads them suspends many times. A scope carries
/// the owning account through those suspensions as task-local state, so every
/// nested `Task`, storage call and request can tell whether that account is
/// still the open one. Work whose account is no longer open ends with
/// `CancellationError`; its row stays in the account's own database and is
/// picked up there by `TranscriptionRetryService`.
enum RecordingOwnerScope {
  /// The account whose local recording database this work may touch.
  @TaskLocal static var ownerID: String?

  /// The signed-in session this work may send requests for.
  @TaskLocal static var authorization: RuntimeOwnerAuthorizationSnapshot?

  /// Inherited work must never acquire a replacement session after a suspension.
  static var session: RuntimeOwnerAuthorizationSnapshot? {
    authorization ?? RuntimeOwnerIdentity.captureAuthorizationSnapshot(expectedOwnerID: ownerID)
  }

  /// The account whose database is open now. Storage falls back to the same
  /// name while nobody is signed in and before the first account is restored.
  private static var openOwner: String { RewindDatabase.currentUserId ?? "anonymous" }

  /// The owner new work should be bound to: the enclosing scope's, otherwise the
  /// account whose database is open now.
  static var binding: String { ownerID ?? openOwner }

  /// Whether the enclosing scope's account is still the open one. Work outside
  /// any scope is always current.
  static var isCurrent: Bool { ownerID == nil || ownerID == openOwner }

  /// Whether the enclosing scope's signed-in session is still the current one.
  static var isAuthorized: Bool { authorization.map { RuntimeOwnerIdentity.isAuthorizationCurrent($0) } ?? true }

  static func requireCurrentOwner() throws {
    guard isCurrent else { throw CancellationError() }
  }

  static func requireAuthorization() throws {
    guard isAuthorized else { throw CancellationError() }
  }

  /// Recovery and finalization need both the original session and its open database.
  /// Local stop writes use ownerID alone so they can drain while sign-out revokes requests.
  nonisolated(nonsending) static func withSignedInOwner(
    _ operation: () async throws -> Void
  ) async rethrows {
    guard let session, session.ownerID == binding, isCurrent, isAuthorized else { return }
    try await $authorization.withValue(session) {
      try await $ownerID.withValue(session.ownerID) {
        try await operation()
      }
    }
  }

  /// Run a long operation, such as an import, for the session it starts in: its
  /// requests stop when that session ends.
  nonisolated(nonsending) static func forCurrentSession<Value>(
    _ operation: () async throws -> Value
  ) async rethrows -> Value {
    try await $authorization.withValue(session) {
      try await operation()
    }
  }

  /// Start detached work for the enclosing scope's session, otherwise for the
  /// current one. Nothing starts without a session, or when `ownerID` is given
  /// and is not the signed-in account.
  @discardableResult
  static func detached(
    ownerID: String? = nil,
    priority: _Concurrency.TaskPriority? = nil,
    _ operation: @escaping @Sendable () async -> Void
  ) -> Task<Void, Never>? {
    guard let session = authorization ?? RuntimeOwnerIdentity.captureAuthorizationSnapshot(expectedOwnerID: ownerID)
    else { return nil }
    return Task.detached(priority: priority) { await $authorization.withValue(session) { await operation() } }
  }

  /// Start main-actor work bound to this account, otherwise to `binding`.
  @MainActor
  @discardableResult
  static func task<Value: Sendable>(
    for owner: String? = nil, _ operation: @escaping @MainActor () async -> Value
  ) -> Task<Value, Never> {
    $ownerID.withValue(owner ?? binding) { Task { await operation() } }
  }

  /// Run a capture callback in the scope its recording started in, or not at all
  /// once that scope's account has been replaced.
  @MainActor
  static func resume(_ owner: String?, _ work: @MainActor () -> Void) {
    $ownerID.withValue(owner) {
      guard isCurrent else { return }
      work()
    }
  }
}
