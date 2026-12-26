// Orders the reads and saves of one account switch, so an older read never replaces a newer choice.
// Shared by every Settings page instance: a save outlives the page that started it.
// A read or save belongs to the sign-in it began in. After that ends, its answer is dropped, and the
// next sign-in does not wait for it.

@MainActor
final class AccountSwitchSync {
  static let storeRecordings = AccountSwitchSync()
  static let dailySummary = AccountSwitchSync()
  static let meetingScreenshots = AccountSwitchSync()

  private let currentOwnerID: @MainActor () -> String?
  private var revision = 0
  /// The newest save, until it settles. It ends after every earlier save of the same sign-in.
  private var lastSave: (ownerID: String?, task: Task<Void, Never>)?

  /// The default tells two sign-ins to the same account apart as well.
  init(
    currentOwnerID: @escaping @MainActor () -> String? = {
      RuntimeOwnerIdentity.captureAuthorizationSnapshot().map { "\($0.ownerID)/\($0.authorizationGeneration)" }
    }
  ) {
    self.currentOwnerID = currentOwnerID
  }

  /// Runs `save` after the saves already asked for, so the last tap is the last write.
  /// `isLatest` is false once a newer tap owns the switch.
  @discardableResult
  func save(
    _ save: @escaping @MainActor (_ isLatest: @MainActor () -> Bool) async -> Void
  ) -> Task<Void, Never> {
    revision += 1
    let ownRevision = revision
    let ownerID = currentOwnerID()
    let previous = lastSave.flatMap { $0.ownerID == ownerID ? $0.task : nil }
    let task = Task { @MainActor in
      await previous?.value
      // A tap that waited its turn must not be written to the next account.
      if currentOwnerID() == ownerID { await save { self.revision == ownRevision } }
      if revision == ownRevision { lastSave = nil }
    }
    lastSave = (ownerID, task)
    return task
  }

  /// Reads the account and applies the answer only when no save ran since the read began.
  /// Otherwise it waits for the save and reads again. An answer that comes after the
  /// sign-in ended is not applied: it says nothing about the account now shown.
  func load<Value: Sendable>(
    _ fetch: @MainActor () async throws -> Value,
    apply: @MainActor (Value) -> Void
  ) async throws {
    let ownerID = currentOwnerID()
    while true {
      while let lastSave, lastSave.ownerID == ownerID { await lastSave.task.value }
      try Task.checkCancellation()
      let revisionAtStart = revision
      let value = try await fetch()
      guard currentOwnerID() == ownerID else { throw CancellationError() }
      if revision == revisionAtStart {
        apply(value)
        return
      }
    }
  }
}
