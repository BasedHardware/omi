import Foundation
import OmiSupport

/// Gives every account its own pendant audio store.
///
/// A store owns one account's folder (`users/<account>/wals`), its index and the
/// frames it has not written yet. Work started on a store finishes on that same
/// store, so an account change neither moves nor drops a recording: it waits on
/// disk and uploads only while its own account is signed in.
///
/// The earlier `wals` folder is not tied to an account, so it is neither read,
/// uploaded nor removed.
@MainActor
enum WALOwnerStores {
  private static var stores: [String: WALService] = [:]

  /// Takes no recordings: with nobody signed in there is no account to keep them for.
  private static let signedOut = WALService(walDirectory: nil, acceptsRecordings: false)

  static func store(
    for ownerID: String?,
    root: URL = DesktopLocalProfile.applicationSupportURL()
  ) -> WALService {
    guard let ownerID, let directory = directory(for: ownerID, root: root) else { return signedOut }
    if let store = stores[directory.path] { return store }
    let store = WALService(walDirectory: directory, ownerID: ownerID)
    stores[directory.path] = store
    return store
  }

  static func directory(for ownerID: String, root: URL) -> URL? {
    guard !ownerID.isEmpty, ownerID != ".", ownerID != "..", !ownerID.contains("/") else { return nil }
    return
      root
      .appendingPathComponent("users", isDirectory: true)
      .appendingPathComponent(ownerID, isDirectory: true)
      .appendingPathComponent("wals", isDirectory: true)
  }
}

extension WALService {
  /// The signed-in account's store. Hold on to the returned store for work that
  /// spans suspensions instead of asking again.
  static var shared: WALService { WALOwnerStores.store(for: RuntimeOwnerIdentity.currentOwnerId()) }
}
