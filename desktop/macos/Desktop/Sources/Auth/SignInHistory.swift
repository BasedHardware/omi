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

  private struct State: Codable {
    /// The account that is or was signed in last.
    var owner: String?
    /// Since nobody is signed in.
    var open: Stretch?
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

  private var state: State {
    defaults.data(forKey: .signInHistory).flatMap { try? JSONDecoder().decode(State.self, from: $0) } ?? State()
  }

  private func change(_ edit: (inout State) -> Void) {
    Self.lock.withLock {
      var state = state
      edit(&state)
      defaults.set(try? JSONEncoder().encode(state), forKey: .signInHistory)
    }
  }

  /// Runs before the new session itself is stored, so nothing is uploaded before it is known.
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

  /// The mark for a recording that starts now; nil while an account is signed in.
  @discardableResult
  func markForRecording(at date: Date = Date()) -> String? {
    guard !defaults.bool(forKey: .authIsSignedIn) else { return nil }
    var mark: String?
    change {
      let stretch = $0.open ?? Stretch(id: UUID().uuidString, from: date)
      $0.open = stretch
      $0.openHasRecording = true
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
