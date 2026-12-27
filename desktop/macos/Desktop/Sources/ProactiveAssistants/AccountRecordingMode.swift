import Foundation

/// The recording mode is a choice of the person, not of the Mac. Its keys hold the mode of one
/// account at a time. When another account signs in, or nobody is signed in any more, the mode is
/// put aside for its own account and comes back with it. No account gets the mode of another one.
extension AssistantSettings {
  nonisolated static let recordingModeHolderDefaultsKey = "audioRecordingMode.holder"
  nonisolated static let keptRecordingModesDefaultsKey = "audioRecordingMode.kept"

  /// The mode an account had when it last left this Mac.
  func keptAudioRecordingMode(of ownerID: String?) -> AudioRecordingMode? {
    ownerID.flatMap { keptModes[$0]?.first }.flatMap(AudioRecordingMode.init(rawValue:))
  }

  func forgetAudioRecordingMode(of ownerID: String) {
    keptModes[ownerID] = nil
  }

  /// Runs inside every owner transition, while nothing records. It is silent: the session that
  /// starts next reads the mode, and a sign-in alone must not start capture.
  func handOverAudioRecordingMode(from previousOwner: String?, to nextOwner: String?) {
    let defaults = UserDefaults.standard
    // Empty: nobody's. Missing: from before modes had an account. Then the account that finished
    // onboarding here, or that was signed in, is the one that chose the mode in place.
    let holder =
      defaults.string(forKey: Self.recordingModeHolderDefaultsKey)
      ?? OnboardingFlow.completionOwner(in: defaults) ?? previousOwner
    guard holder != (nextOwner ?? "") else {
      defaults.set(holder, forKey: Self.recordingModeHolderDefaultsKey)
      return
    }
    let lastEnabled = defaults.string(forKey: Self.lastEnabledAudioRecordingModeDefaultsKey)
    if let holder, !holder.isEmpty {
      keptModes[holder] = [audioRecordingMode.rawValue] + [lastEnabled].compactMap { $0 }
    }
    // Nobody's until the exchange is complete. If the app quits in between, the next start does not
    // take a half-written mode for one that this account chose.
    defaults.set("", forKey: Self.recordingModeHolderDefaultsKey)
    let own = nextOwner.flatMap { keptModes[$0] } ?? []
    replaceAudioRecordingMode(own.first.flatMap(AudioRecordingMode.init(rawValue:)), lastEnabled: own.dropFirst().first)
    defaults.set(nextOwner ?? "", forKey: Self.recordingModeHolderDefaultsKey)
  }

  /// The mode, then the last one that was not off, by account.
  private var keptModes: [String: [String]] {
    get { UserDefaults.standard.dictionary(forKey: Self.keptRecordingModesDefaultsKey) as? [String: [String]] ?? [:] }
    set { UserDefaults.standard.set(newValue, forKey: Self.keptRecordingModesDefaultsKey) }
  }
}
