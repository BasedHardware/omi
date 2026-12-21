import OmiTheme
import SwiftUI

/// What the Home ask bar puts in its trailing slot, as a decision rather than a
/// chain of `if`s inside the view.
///
/// Home's ask bar is the app's primary composer, and it shipped without two of
/// the three controls the other composers carry: there was no microphone at all,
/// and Send existed only once you had already typed. Everything before the first
/// keystroke — the state a composer spends most of its life in — rendered as a
/// paperclip and a Connect chip, which is a chat box with no visible way to chat.
///
/// Stating it as a value is what makes "Send is always on screen" testable
/// without a screenshot: the old rule had a fourth branch that resolved to
/// `EmptyView()`, and an empty branch is invisible to every check except the eye.
enum HomeAskBarPrimaryAction: Equatable {
  /// Send. `isArmed` is only whether there is anything to send yet — the disc
  /// stays mounted either way, because a send button that appears on the first
  /// keystroke is one nobody can find before it.
  case send(isArmed: Bool)
  /// Stop, while a turn is in flight. Same slot and same weight as Send: a
  /// primary that thins out the moment it becomes the only control is a button
  /// that disappears exactly when it starts to matter.
  case stop(isStopping: Bool)
}

/// The Home ask bar's trailing cluster, resolved from composer state.
struct HomeAskBarControls: Equatable {
  let primary: HomeAskBarPrimaryAction
  /// Home's own Connect entry point, which no other composer has. It yields the
  /// slot as soon as the bar is engaged — a draft in flight, text typed, or the
  /// field focused — so Send is never competing with a second filled capsule for
  /// the same corner.
  let showsConnect: Bool

  static func resolve(
    isSending: Bool,
    isStopping: Bool,
    hasText: Bool,
    isFocused: Bool
  ) -> HomeAskBarControls {
    if isSending {
      return HomeAskBarControls(primary: .stop(isStopping: isStopping), showsConnect: false)
    }
    return HomeAskBarControls(primary: .send(isArmed: hasText), showsConnect: !hasText && !isFocused)
  }
}
