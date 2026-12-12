import Combine
import Foundation

/// What Omi was capturing, saved when the power button turns everything off so the next press
/// can put it back.
struct NotchCaptureSnapshot: Equatable, Sendable {
  var audio: Bool
  var screen: Bool
  /// Audio was in Always On rather than Only Meetings.
  var alwaysOn: Bool

  var capturesAnything: Bool { audio || screen }
}

/// The power button beside the title: Omi as a whole.
enum NotchPowerControl {
  /// UserDefaults key for what to restore.
  static let restoreDefaultsKey: DefaultsKey = .shortcutNotchPowerRestore

  /// With nothing saved, turning Omi on turns on audio and screen.
  static let defaultRestore = NotchCaptureSnapshot(audio: true, screen: true, alwaysOn: false)

  enum Press: Equatable, Sendable {
    /// Turn audio and screen off, saving this first.
    case turnOff(saving: NotchCaptureSnapshot)
    /// Turn these back on.
    case turnOn(NotchCaptureSnapshot)
  }

  /// On means Omi is capturing anything.
  static func isOn(audio: Bool, screen: Bool) -> Bool {
    audio || screen
  }

  static func press(current: NotchCaptureSnapshot, saved: NotchCaptureSnapshot?) -> Press {
    if current.capturesAnything {
      return .turnOff(saving: current)
    }
    if let saved, saved.capturesAnything {
      return .turnOn(saved)
    }
    return .turnOn(defaultRestore)
  }

  // MARK: - Saved form

  private static let audioToken = "audio"
  private static let screenToken = "screen"
  private static let alwaysOnToken = "alwaysOn"

  static func encode(_ snapshot: NotchCaptureSnapshot) -> [String] {
    var tokens: [String] = []
    if snapshot.audio { tokens.append(audioToken) }
    if snapshot.screen { tokens.append(screenToken) }
    if snapshot.alwaysOn { tokens.append(alwaysOnToken) }
    return tokens
  }

  /// Nil when nothing usable was saved. Unknown entries are ignored.
  static func decode(_ tokens: [String]?) -> NotchCaptureSnapshot? {
    guard let tokens else { return nil }
    let snapshot = NotchCaptureSnapshot(
      audio: tokens.contains(audioToken),
      screen: tokens.contains(screenToken),
      alwaysOn: tokens.contains(alwaysOnToken))
    return snapshot.capturesAnything ? snapshot : nil
  }
}

/// Always On waiting on the microphone. The power button can restore a snapshot saved in Always
/// On while the mic is not allowed (revoked, or never granted on this Mac). Turning audio on lands
/// in Only Meetings and asks for the mic, and Always On cannot be set without it
/// (`CaptureListeningLogic.listeningModeSelection`), so it is applied once the permission arrives.
enum NotchPendingAlwaysOn {
  enum Resolution: Equatable, Sendable {
    /// Keep waiting for the microphone.
    case wait
    /// The microphone is allowed: switch to Always On.
    case apply
    /// Stop waiting: the user picked another mode (or turned audio off) in the meantime.
    case drop
  }

  static func resolve(
    hasMicrophonePermission: Bool, currentMode: AssistantSettings.AudioRecordingMode
  ) -> Resolution {
    // Restoring audio leaves it in Only Meetings; any other mode is a choice made since.
    guard currentMode == .onlyMeetings else { return .drop }
    return hasMicrophonePermission ? .apply : .wait
  }

  @MainActor private static var permissionUpdates: AnyCancellable?

  /// Applies Always On once `appState` reports the microphone allowed. Replaces any earlier wait.
  @MainActor static func waitForMicrophone(appState: AppState) {
    permissionUpdates = appState.$hasMicrophonePermission
      .receive(on: DispatchQueue.main)
      .sink { granted in
        MainActor.assumeIsolated { settle(hasMicrophonePermission: granted) }
      }
  }

  /// The power button turned Omi off, so nothing should switch back on by itself.
  @MainActor static func cancel() {
    permissionUpdates = nil
  }

  @MainActor private static func settle(hasMicrophonePermission: Bool) {
    switch resolve(
      hasMicrophonePermission: hasMicrophonePermission,
      currentMode: AssistantSettings.shared.audioRecordingMode)
    {
    case .wait:
      return
    case .apply:
      // The same effects as choosing Always On in Settings or the status menu.
      let effects = CaptureListeningLogic.ListeningModeEffects.live
      effects.persist(.always)
      effects.track(.always)
    case .drop:
      break
    }
    cancel()
  }
}

/// What the custom button at the end of the bottom row does. Only actions the app already has.
enum NotchCustomButtonAction: String, CaseIterable, Sendable {
  /// Opens the main chat, the same thing clicking the idle notch's right side does.
  case askOmi

  static let defaultsKey: DefaultsKey = .shortcutNotchCustomButton
  static let defaultAction: NotchCustomButtonAction = .askOmi

  /// Unknown or missing values fall back to the default.
  static func decode(_ rawValue: String?) -> NotchCustomButtonAction {
    rawValue.flatMap(NotchCustomButtonAction.init(rawValue:)) ?? defaultAction
  }

  var title: String {
    switch self {
    case .askOmi: return "Ask Omi"
    }
  }

  var iconName: String {
    switch self {
    case .askOmi: return "bubble.left"
    }
  }

  var help: String {
    switch self {
    case .askOmi: return "Ask Omi in the main chat"
    }
  }
}
