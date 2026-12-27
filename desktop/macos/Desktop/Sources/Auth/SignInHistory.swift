import Foundation

/// Decides whether a recording made while nobody was signed in belongs to the account that comes
/// back: only when no other account has signed in on this Mac in between.
///
/// That time is called a stretch. A recording keeps the stretch it was made in, and a stretch ends
/// when a different account id signs in, so A-B-A never looks like A alone. Missing values match
/// nothing.
struct SignInHistory {
  var defaults: UserDefaults = .standard

  var stretch: String {
    if let stretch = defaults.string(forKey: .signInStretch) { return stretch }
    let stretch = UUID().uuidString
    defaults.set(stretch, forKey: .signInStretch)
    return stretch
  }

  /// Runs before the new session itself is stored: a crash in between ends the stretch early,
  /// never late.
  func noteSignedIn(_ ownerID: String) {
    let previous = defaults.string(forKey: .lastSignedInOwnerId)
    guard previous != ownerID || defaults.string(forKey: .signInStretch) == nil else { return }
    let recorded = defaults.string(forKey: .signedOutRecordingStretch)
    if previous != nil, previous != ownerID, let recorded, recorded == defaults.string(forKey: .signInStretch) {
      defaults.set(ownerID, forKey: .signedOutRecordingNoteOwnerId)
    }
    defaults.removeObject(forKey: .signedOutRecordingStretch)
    defaults.set(UUID().uuidString, forKey: .signInStretch)
    defaults.set(ownerID, forKey: .lastSignedInOwnerId)
  }

  /// A session restored from an app version without this history was never noted as a sign-in.
  func noteLoginEnded(ownerID: String?, at date: Date = Date()) {
    if let ownerID { noteSignedIn(ownerID) }
    defaults.set(["at": date, "stretch": stretch] as [String: Any], forKey: .lastLoginEnd)
  }

  /// When a login last ended by itself, and the stretch it ended in.
  var lastLoginEnd: (at: Date, stretch: String)? {
    guard let saved = defaults.object(forKey: .lastLoginEnd) as? [String: Any],
      let at = saved["at"] as? Date, let stretch = saved["stretch"] as? String
    else { return nil }
    return (at, stretch)
  }

  /// The mark for a recording that starts now; nil while an account is signed in.
  func markForNewRecording() -> String? {
    guard !defaults.bool(forKey: .authIsSignedIn) else { return nil }
    let stretch = stretch
    defaults.set(stretch, forKey: .signedOutRecordingStretch)
    return stretch
  }

  /// Whether to tell this account that Omi was already recording before it signed in.
  func recordedBeforeSignIn(of ownerID: String?) -> Bool {
    ownerID != nil && defaults.string(forKey: .signedOutRecordingNoteOwnerId) == ownerID
  }

  func dismissRecordedBeforeSignIn() {
    defaults.removeObject(forKey: .signedOutRecordingNoteOwnerId)
  }
}
