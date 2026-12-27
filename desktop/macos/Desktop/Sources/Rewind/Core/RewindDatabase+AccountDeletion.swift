import Foundation
import OmiSupport

extension RewindDatabase {
  /// Apply the local-data half of the account-deletion acceptance boundary.
  ///
  /// Ordinary sign-out and requests that fail before the backend accepts a
  /// durable deletion intent pass `accepted == false` and preserve every file.
  /// Once accepted, the current owner directory is removed before credentials
  /// are cleared. The legacy shared Rewind artifacts are also removed for the
  /// non-isolated production profile so they cannot migrate into a later UID.
  func applyAcceptedAccountDeletionLocalDataPolicy(
    ownerID: String?,
    accepted: Bool,
    profileRoot: URL? = nil,
    legacyRoot: URL? = nil,
    includeLegacyStorage: Bool? = nil
  ) throws {
    guard accepted else { return }
    guard let ownerID, !ownerID.isEmpty else {
      throw RewindError.storageError("Accepted account deletion has no cleanup owner")
    }
    let ownerDirectory = try Self.directory(ofDeletedOwner: ownerID, profileRoot: profileRoot)

    close()

    let fileManager = FileManager.default
    if fileManager.fileExists(atPath: ownerDirectory.path) {
      try fileManager.removeItem(at: ownerDirectory)
    }

    let shouldDeleteLegacy =
      includeLegacyStorage
      ?? Self.shouldMigrateLegacyStorage(isolatedStorage: DesktopLocalProfile.usesIsolatedStorage)
    guard shouldDeleteLegacy else { return }

    let resolvedLegacyRoot: URL
    if let legacyRoot {
      resolvedLegacyRoot = legacyRoot
    } else {
      guard
        let appSupport = fileManager.urls(
          for: .applicationSupportDirectory,
          in: .userDomainMask
        ).first
      else {
        throw RewindError.storageError("Application Support is unavailable for local-data deletion")
      }
      resolvedLegacyRoot = appSupport.appendingPathComponent("Omi", isDirectory: true)
    }
    for artifact in [
      "omi.db", "omi.db-wal", "omi.db-shm", ".omi_running",
      "Screenshots", "Videos", "backups",
    ] {
      let target = resolvedLegacyRoot.appendingPathComponent(artifact)
      if fileManager.fileExists(atPath: target.path) {
        try fileManager.removeItem(at: target)
      }
    }
    let legacyAnonymousDirectory =
      resolvedLegacyRoot
      .appendingPathComponent("users", isDirectory: true)
      .appendingPathComponent("anonymous", isDirectory: true)
    if fileManager.fileExists(atPath: legacyAnonymousDirectory.path) {
      try fileManager.removeItem(at: legacyAnonymousDirectory)
    }
    log("RewindDatabase: Removed accepted account-deletion local data")
  }

  /// The files of a deleted account while someone else is signed in, whose database may be open already.
  nonisolated static func removeFiles(ofDeletedOwner ownerID: String, signedIn: String) throws {
    let ownerDirectory = try directory(ofDeletedOwner: ownerID, profileRoot: nil)
    // A disk that doesn't tell upper from lower case has one folder for both of these names.
    guard ownerID.caseInsensitiveCompare(signedIn) != .orderedSame else {
      throw RewindError.storageError("The deleted account's folder may be the signed-in account's")
    }
    guard FileManager.default.fileExists(atPath: ownerDirectory.path) else { return }
    try FileManager.default.removeItem(at: ownerDirectory)
  }

  /// A folder right inside `users/`, and not the shared one for the time before a sign-in.
  nonisolated static func directory(ofDeletedOwner ownerID: String, profileRoot: URL?) throws -> URL {
    let invalid = RewindError.storageError("Invalid account owner for local-data deletion")
    guard !ownerID.isEmpty, ![".", "..", "anonymous"].contains(ownerID.lowercased()),
      !ownerID.contains(where: { "/\\\0".contains($0) })
    else { throw invalid }
    let users = (profileRoot ?? DesktopLocalProfile.applicationSupportURL())
      .appendingPathComponent("users", isDirectory: true)
    let directory = users.appendingPathComponent(ownerID, isDirectory: true)
    guard directory.standardizedFileURL.deletingLastPathComponent().path == users.standardizedFileURL.path
    else { throw invalid }
    return directory
  }

  /// The pre-account storage root (`Omi/`), when it still holds a database and a
  /// signed-in account is there to receive it. `users/anonymous` is never a
  /// source: what it holds has no known owner, so it stays where it is. Neither is
  /// the root once someone signed in before a deleted account was cleaned up.
  static func legacyMigrationSource(
    omiDir: URL, targetUserId: String, fileManager: FileManager = .default, defaults: UserDefaults = .standard
  ) -> URL? {
    let deleted = defaults.string(forKey: .acceptedAccountDeletionOwnerId) ?? targetUserId
    guard targetUserId != "anonymous", deleted == targetUserId,
      !defaults.bool(forKey: .preAccountStorageHasNoOwner),
      fileManager.fileExists(atPath: omiDir.appendingPathComponent("omi.db").path)
    else { return nil }
    return omiDir
  }
}
