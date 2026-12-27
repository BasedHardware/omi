import Foundation

/// Decides whose a recording is that was made while nobody was signed in.
///
/// Such a time is called a stretch. It belongs to the account that signs in at its end only when
/// that is the account that was signed in at its start. Everything lives in one value, written at
/// once. What it does not know belongs to nobody.
struct SignInHistory {
  struct Stretch: Codable, Equatable {
    let id: String
    let from: Date
    var to: Date?
  }

  private struct State: Codable, Equatable {
    /// The account that is or was signed in last.
    var owner: String?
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
        if owner == ownerID {
          // An older one than these would only be asked about.
          settled = Array((settled + [stretch.id]).suffix(50))
        } else {
          stretch.to = date
          foreign.append(stretch)
          if owner != nil, openHasRecording { noteOwner = ownerID }
        }
      }
      open = nil
      openHasRecording = false
      owner = ownerID
    }
  }

  private static let lock = NSLock()
  var defaults: UserDefaults = .standard

  private var stored: State? {
    defaults.data(forKey: .signInHistory).flatMap { try? JSONDecoder().decode(State.self, from: $0) }
  }

  /// A login that ended in an app version without this history left its account in the defaults. Any
  /// later sign-in would have replaced it there, and a sign-out would have removed it.
  private var state: State { stored ?? State(owner: defaults.string(forKey: .authUserId)) }

  private func change(_ edit: (inout State) -> Void) {
    Self.lock.withLock {
      let old = stored
      var new = state
      edit(&new)
      guard new != old else { return }
      defaults.set(try? JSONEncoder().encode(new), forKey: .signInHistory)
    }
  }

  /// Runs before the new session itself is stored, so nothing is uploaded before it is known, and
  /// once more after it, for a recording that started in between.
  func noteSignedIn(_ ownerID: String, at date: Date = Date()) {
    change { $0.signIn(ownerID, at: date) }
  }

  /// A session restored from an app version without this history was never noted as a sign-in.
  func noteLoginEnded(ownerID: String?, at date: Date = Date()) {
    change {
      if let ownerID, $0.owner != ownerID { $0.signIn(ownerID, at: date) }
      if $0.open == nil { $0.open = Stretch(id: UUID().uuidString, from: date) }
    }
  }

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

  /// Marks that need no answer. Nobody else has signed in during the open stretch so far.
  var settled: [String] {
    let state = state
    return state.settled + [state.open?.id].compactMap { $0 }
  }

  var foreign: [Stretch] { state.foreign }

  /// Whether to tell this account that Omi was already recording before it signed in.
  func recordedBeforeSignIn(of ownerID: String?) -> Bool { ownerID != nil && state.noteOwner == ownerID }

  func dismissRecordedBeforeSignIn() { change { $0.noteOwner = nil } }
}
