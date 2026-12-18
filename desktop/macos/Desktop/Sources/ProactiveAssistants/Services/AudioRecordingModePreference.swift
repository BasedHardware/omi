import Foundation

/// Persists recording intent and the active policy to resume after an explicit pause.
@MainActor
struct AudioRecordingModePreference {
  enum Mode: String, CaseIterable {
    case off
    case always
    case onlyMeetings
  }

  nonisolated static let modeKey = "audioRecordingMode"
  nonisolated static let lastEnabledModeKey = "lastEnabledAudioRecordingMode"

  let defaults: UserDefaults

  var mode: Mode {
    get { Mode(rawValue: defaults.string(forKey: Self.modeKey) ?? "") ?? .onlyMeetings }
    nonmutating set {
      // An upgrading user may already have Always selected without a remembered mode.
      let enabledMode = newValue == .off ? mode : newValue
      if enabledMode != .off {
        defaults.set(enabledMode.rawValue, forKey: Self.lastEnabledModeKey)
      }
      defaults.set(newValue.rawValue, forKey: Self.modeKey)
    }
  }

  /// A resume choice only; it never independently authorizes capture while mode is Off.
  var resumedMode: Mode {
    guard mode == .off else { return mode }
    let remembered = Mode(rawValue: defaults.string(forKey: Self.lastEnabledModeKey) ?? "") ?? .onlyMeetings
    return remembered == .off ? .onlyMeetings : remembered
  }

  func setEnabled(_ enabled: Bool) {
    mode = enabled ? resumedMode : .off
  }
}
