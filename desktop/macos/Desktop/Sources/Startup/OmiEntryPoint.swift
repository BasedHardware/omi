import Foundation

/// Picks the application before any cloud-owning singleton exists.
///
/// The private coach bundle must never construct `AppState`, `AuthState.shared`, or
/// `AppDelegate`: their initializers own auth restore, remote configuration, and
/// background sync. Selection is by the signed bundle identifier, not a launcher
/// variable, so a Finder relaunch takes the same branch.
@main
enum OmiEntryPoint {
  static func main() {
    if PrivateCoachIdentity.isPrivateCoach(bundleIdentifier: Bundle.main.bundleIdentifier) {
      PrivateCoachApp.main()
    } else {
      OMIApp.main()
    }
  }
}
