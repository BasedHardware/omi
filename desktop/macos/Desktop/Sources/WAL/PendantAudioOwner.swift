import Foundation

/// Whose the pendant audio kept in `wals/` is.
///
/// The files don't name their account, and nothing in the app writes new ones: no screen starts a sync.
/// They belong to the signed-in account only if this Mac shows no trace of another one. Otherwise
/// they stay on disk and are never uploaded.
enum PendantAudioOwner {
  /// Left in `wals/` when an account is deleted from a Mac that has had several.
  private static let severalAccountsMark = ".several-accounts"

  static func isOnlyAccount(_ account: String, profileRoot: URL, settings: UserDefaults) -> Bool {
    guard !FileManager.default.fileExists(atPath: mark(in: profileRoot).path),
      let folders = try? FileManager.default.contentsOfDirectory(
        at: profileRoot.appendingPathComponent("users", isDirectory: true), includingPropertiesForKeys: nil,
        options: .skipsHiddenFiles)
    else { return false }
    let accounts = Set(folders.map(\.lastPathComponent)).subtracting(["anonymous"])
    return accounts == [account] && accountsInSettings(settings).isSubset(of: [account])
  }

  /// Call before the deleted account's folder goes: after that, the next account would look like the
  /// only one there has been.
  static func accountWillBeDeleted(_ account: String, profileRoot: URL, settings: UserDefaults) throws {
    let audio = audioFolder(in: profileRoot)
    guard FileManager.default.fileExists(atPath: audio.path) else { return }
    if isOnlyAccount(account, profileRoot: profileRoot, settings: settings) {
      try FileManager.default.removeItem(at: audio)
    } else {
      try Data().write(to: mark(in: profileRoot))
    }
  }

  /// The task list has left `tasksFullSyncCompleted_v<n>_<account>` for every account since the first
  /// release, and deleting an account leaves it there.
  private static func accountsInSettings(_ settings: UserDefaults) -> Set<String> {
    Set(
      settings.dictionaryRepresentation().keys.compactMap { key in
        guard let prefix = key.range(of: #"^tasksFullSyncCompleted_v\d+_"#, options: .regularExpression)
        else { return nil }
        return String(key[prefix.upperBound...])
      })
  }

  private static func audioFolder(in profileRoot: URL) -> URL {
    profileRoot.appendingPathComponent("wals", isDirectory: true)
  }

  private static func mark(in profileRoot: URL) -> URL {
    audioFolder(in: profileRoot).appendingPathComponent(severalAccountsMark)
  }
}
