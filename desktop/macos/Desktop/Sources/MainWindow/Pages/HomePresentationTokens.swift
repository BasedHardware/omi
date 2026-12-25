import OmiTheme
import SwiftUI

/// Home's token register, mapped onto the glass vocabulary.
///
/// These were hand-mixed near-blacks for a dark page. On the light-pinned glass panel
/// every one of them was the panel's own colour — the surface compiled and drew, and was
/// blank. Mapping the register (rather than its ~133 call sites) moves the whole page and
/// keeps `DashboardPage.swift` byte-for-byte at its line-count baseline.
///
/// Glass carries two type rungs, so `muted` and `faint` both resolve to `Ink.secondary`
/// rather than inventing a third that fails contrast on this ground.
enum HomePalette {
  /// The page paints nothing: the glass panel owns the one ground in the window.
  static let paper = Color.clear
  static let ink = Ink.primary
  static let secondary = Ink.secondary
  static let muted = Ink.secondary
  static let green = Ink.listeningGreen
}

enum HomeStatusState: Equatable {
  /// Capturing right now.
  case active
  /// Switched on but not capturing yet: Only Meetings waiting for a call. Its own state so that
  /// green (`active`) only ever means "recording now".
  case armed
  case inactive
  case blocked

  /// Switched on: capturing now or armed to. The states that wear no off-slash.
  var isOn: Bool { self == .active || self == .armed }
}
