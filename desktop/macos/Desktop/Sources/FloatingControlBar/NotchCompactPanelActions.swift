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
  static let restoreDefaultsKey = "shortcut_notchPowerRestore"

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

/// What the custom button at the end of the bottom row does. Only actions the app already has.
enum NotchCustomButtonAction: String, CaseIterable, Sendable {
  /// Opens the main chat, the same thing clicking the idle notch's right side does.
  case askOmi

  static let defaultsKey = "shortcut_notchCustomButton"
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
