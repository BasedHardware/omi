import Foundation

/// Ties a whole operation to the account that started it.
///
/// While `account` is set, every API request (`APIClient.buildHeaders` and `validateExpectedOwner`)
/// and every storage actor's pool (`RewindRepository.databasePool`) is refused once that account's
/// session ends, however deep the call or however long the wait before it. Child tasks inherit the
/// binding. A refusal is a `CancellationError`: nothing failed, and the work stays queued in the
/// first account's database.
enum OwnerBoundWork {
  @TaskLocal static var account: RuntimeOwnerAuthorizationSnapshot?

  /// The account to bind new work to: the one already bound, else the one signed in. Nil while
  /// signed out or during an account change, when recovery has nobody to work for.
  static func accountToBind() -> RuntimeOwnerAuthorizationSnapshot? {
    account ?? RuntimeOwnerIdentity.captureAuthorizationSnapshot()
  }

  /// Throws when the bound account's session has ended. Always passes for unbound work.
  static func require() throws {
    guard let account else { return }
    guard RuntimeOwnerIdentity.isAuthorizationCurrent(account) else { throw CancellationError() }
  }
}
