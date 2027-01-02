// What this Mac still owes an account whose deletion the server has accepted.
//
// A note with the owner's ID stays in the defaults until nothing of that account is left here. While it is there,
// no other account may be given the files that were made before accounts had folders of their own.

import Foundation

extension AuthService {
  /// The backend has durably admitted deletion. Persist the cleanup owner before any local transition so a
  /// crash/relaunch cannot restore this account and migrate its local Rewind data into a new UID.
  ///
  /// What is stored once per Mac goes now: later it can't be told from what the next account has set up.
  func recordAcceptedAccountDeletion(ownerID: String) {
    UserDefaults.standard.set(ownerID, forKey: .acceptedAccountDeletionOwnerId)
    AnalyticsManager.shared.forgetPerson()
    Self.clearMachineWideConnectorGrants()
    OnboardingChatPersistence.clear()
  }

  /// Whether the last launch left a deleted account signed in. Its cleanup then has to sign it out.
  ///
  /// Someone else may have signed in before that cleanup was done. The deleted account's files on this Mac go
  /// then, and the signed-in account stays as it is. While any of them is left, the next launch tries again.
  func acceptedDeletionNeedsSignOut(
    drafts: ChatDraftStore? = nil, diagnostics: ClientTelemetryTransport = .shared
  ) async -> Bool {
    let defaults = UserDefaults.standard
    guard let deleted = defaults.string(forKey: .acceptedAccountDeletionOwnerId) else { return false }
    let signedIn = defaults.string(forKey: .authUserId) ?? ""
    guard !signedIn.isEmpty, signedIn != deleted else { return true }
    defaults.set(true, forKey: .preAccountStorageHasNoOwner)
    do {
      try RewindDatabase.removeFiles(ofDeletedOwner: deleted, signedIn: signedIn)
      let draftsGone = (drafts ?? .shared).clearAll(ownerID: deleted)
      let diagnosticsGone = await diagnostics.purgeOwner(deleted)
      guard draftsGone, diagnosticsGone else {
        throw RewindError.storageError("Drafts gone \(draftsGone), diagnostics gone \(diagnosticsGone)")
      }
      defaults.removeObject(forKey: .acceptedAccountDeletionOwnerId)
    } catch {
      logError("AUTH: The files of a deleted account could not be removed; the next launch tries again", error: error)
    }
    return false
  }
}
