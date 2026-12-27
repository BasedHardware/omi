import Foundation

extension AuthService {
  /// Whether the last launch left a deleted account signed in. Its cleanup then has to sign it out.
  ///
  /// Someone else may have signed in before that cleanup was done. The deleted account's files on this Mac go
  /// then, and the signed-in account stays as it is.
  func acceptedDeletionNeedsSignOut() async -> Bool {
    let defaults = UserDefaults.standard
    guard let deleted = defaults.string(forKey: .acceptedAccountDeletionOwnerId) else { return false }
    let signedIn = defaults.string(forKey: .authUserId) ?? ""
    guard !signedIn.isEmpty, signedIn != deleted else { return true }
    do {
      try RewindDatabase.removeFiles(ofDeletedOwner: deleted)
      ChatDraftStore.shared.clearAll(ownerID: deleted)
      await ClientTelemetryTransport.shared.purgeOwner(deleted)
      defaults.removeObject(forKey: .acceptedAccountDeletionOwnerId)
    } catch {
      logError("AUTH: The files of a deleted account could not be removed; the next launch tries again", error: error)
    }
    return false
  }
}
