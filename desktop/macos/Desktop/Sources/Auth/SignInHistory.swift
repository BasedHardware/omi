import Foundation

/// Decides whose a recording is that was made while nobody was signed in.
///
/// Such a time is called a stretch. It belongs to the account that signs in at its end only when
/// that is the account that was signed in at its start, and nobody chose to sign out in between.
/// Everything lives in one value, written at once. What it does not know belongs to nobody.
struct SignInHistory {
  struct Stretch: Codable, Equatable {
    let id: String
    let from: Date
    var to: Date?
  }

  /// A field added later must be optional: a value that can't be read makes recordings wait.
  struct State: Codable, Equatable {
    /// The account that is or was signed in last.
    var owner: String?
    /// That account's sign-out was chosen, or the account is gone from the defaults.
    var signedOut = false
    /// Since nobody is signed in.
    var open: Stretch?
    /// The microphone was on during it.
    var openHasRecording = false
    /// Ended by the account that was signed in before.
    var settled: [String] = []
    /// Ended by another account.
    var foreign: [Stretch] = []
    /// The account that has yet to see that Omi was recording before it signed in.
    var noteOwner: String?

    mutating func signIn(_ ownerID: String, at date: Date) {
      if var stretch = open {
        if owner == ownerID, !signedOut {
          // An older one than these would only be asked about.
          settled = Array((settled + [stretch.id]).suffix(50))
        } else {
          stretch.to = date
          foreign.append(stretch)
          if let owner, owner != ownerID, openHasRecording { noteOwner = ownerID }
        }
      }
      open = nil
      openHasRecording = false
      signedOut = false
      owner = ownerID
    }
  }

  private static let lock = NSLock()
  var defaults: UserDefaults = .standard

  var state: State { Self.lock.withLock { load() ?? unwritten } }

  /// A login that ended in an app version without this history left its account in the defaults. Any
  /// later sign-in would have replaced it there, and a sign-out would have removed it.
  private var unwritten: State { State(owner: defaults.string(forKey: .authUserId)) }

  /// Nil when there never was one. One that can't be read is replaced at once by one that knows
  /// nothing: no account, and every recording begun so far waits for an answer.
  private func load() -> State? {
    guard let value = defaults.object(forKey: .signInHistory) else { return nil }
    if let data = value as? Data, let state = try? JSONDecoder().decode(State.self, from: data) { return state }
    let begun = Stretch(id: UUID().uuidString, from: Date(timeIntervalSince1970: 0), to: Date())
    let lost = State(foreign: [begun])
    store(lost)
    log("SignInHistory: could not be read; recordings that are not saved yet wait for an answer")
    return lost
  }

  private func store(_ state: State) { defaults.set(try? JSONEncoder().encode(state), forKey: .signInHistory) }

  private func change(_ edit: (inout State) -> Void) {
    Self.lock.withLock {
      let old = load()
      var new = old ?? unwritten
      edit(&new)
      if new != old { store(new) }
    }
  }

  func noteSignedIn(_ ownerID: String, at date: Date = Date()) {
    change { $0.signIn(ownerID, at: date) }
  }

  /// A session restored from an app version without this history was never noted as a sign-in.
  func noteLoginEnded(ownerID: String, at date: Date = Date()) {
    change {
      if $0.owner != ownerID { $0.signIn(ownerID, at: date) }
      if $0.open == nil { $0.open = Stretch(id: UUID().uuidString, from: date) }
    }
  }

  /// After a sign-out the person chose, even the same account is asked.
  func noteSignedOut() { change { $0.signedOut = true } }

  /// The mark for a recording that is open now; nil while an account is signed in. An open one may
  /// still be waiting for a meeting with the microphone off.
  @discardableResult
  func markForRecording(listening: Bool = false, at date: Date = Date()) -> String? {
    var mark: String?
    change {
      guard !defaults.bool(forKey: .authIsSignedIn) else { return }
      let stretch = $0.open ?? Stretch(id: UUID().uuidString, from: date)
      $0.open = stretch
      if listening { $0.openHasRecording = true }
      mark = stretch.id
    }
    return mark
  }

  /// Whether to tell this account that Omi was already recording before it signed in.
  func recordedBeforeSignIn(of ownerID: String?) -> Bool { ownerID != nil && state.noteOwner == ownerID }

  func dismissRecordedBeforeSignIn(of ownerID: String?) {
    change { if $0.noteOwner == ownerID { $0.noteOwner = nil } }
  }
}

extension UserDefaults {
  /// The one place that changes whose session is stored, so `SignInHistory` hears of every change:
  /// before it, so nothing is uploaded until it is known whose it is, and once more after a sign-in,
  /// for a recording that started in between. An account without a session is a login that ended.
  func storeAccount(_ ownerID: String?, signedIn: Bool) {
    let history = SignInHistory(defaults: self)
    if let ownerID {
      if signedIn { history.noteSignedIn(ownerID) } else { history.noteLoginEnded(ownerID: ownerID) }
    } else {
      history.noteSignedOut()
    }
    set(signedIn, forKey: .authIsSignedIn)
    set(ownerID, forKey: .authUserId)
    if signedIn, let ownerID { history.noteSignedIn(ownerID) }
  }
}
