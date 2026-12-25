// Orders the reads and saves of one account switch, so an older read never replaces a newer choice.
// Shared by every Settings page instance: a save outlives the page that started it.

@MainActor
final class AccountSwitchSync {
  static let storeRecordings = AccountSwitchSync()
  static let dailySummary = AccountSwitchSync()
  static let meetingScreenshots = AccountSwitchSync()

  private let currentOwnerID: @MainActor () -> String?
  private var revision = 0
  private var pendingSaves = 0
  private var lastSave: Task<Void, Never>?

  init(currentOwnerID: @escaping @MainActor () -> String? = { RuntimeOwnerIdentity.currentOwnerId() }) {
    self.currentOwnerID = currentOwnerID
  }

  /// Runs `save` after the saves already asked for, so the last tap is the last write.
  /// `isLatest` is false once a newer tap owns the switch.
  @discardableResult
  func save(
    _ save: @escaping @MainActor (_ isLatest: @MainActor () -> Bool) async -> Void
  ) -> Task<Void, Never> {
    revision += 1
    pendingSaves += 1
    let ownRevision = revision
    let ownerID = currentOwnerID()
    let previous = lastSave
    let task = Task { @MainActor in
      await previous?.value
      // A tap that waited its turn must not be written to the next account.
      if currentOwnerID() == ownerID { await save { self.revision == ownRevision } }
      pendingSaves -= 1
    }
    lastSave = task
    return task
  }

  /// Reads the account and applies the answer only when no save ran since the read began.
  /// Otherwise it waits for the save and reads again.
  func load<Value: Sendable>(
    _ fetch: @MainActor () async throws -> Value,
    apply: @MainActor (Value) -> Void
  ) async throws {
    while true {
      while pendingSaves > 0 { await lastSave?.value }
      try Task.checkCancellation()
      let revisionAtStart = revision
      let value = try await fetch()
      if revision == revisionAtStart {
        apply(value)
        return
      }
    }
  }
}
