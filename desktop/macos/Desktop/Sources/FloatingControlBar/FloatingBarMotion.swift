import SwiftUI

/// The floating bar's named motion, in one place, until the app-wide tokens in
/// `Theme/OmiMotion.swift` absorb them. Every call still goes through `OmiMotion.withGated` /
/// `.omiAnimation`, so Reduce Motion is honored at the call site as before.
///
/// Springs the bar used before this file, and where each went:
///
/// | Was | Now |
/// |---|---|
/// | `.spring(0.24, 0.9)` ×4, `.spring(0.22, 0.9)` | `responseSurface` |
/// | `.spring(0.35, 0.82)` | `notice` |
/// | `.spring(0.28, 0.85)` | `inlineFeedback` |
/// | `.spring(0.18, 0.74)` | `logoHover` |
/// | `.spring(0.35, 0.75)` / `.spring(0.3, 1.0)` | `hoverMenuExpand` / `hoverMenuCollapse` (defined on the window, where source tests pin them) |
enum FloatingBarMotion {
  /// The Ask Omi answer surface appearing or leaving.
  static let responseSurface: Animation = .spring(response: 0.24, dampingFraction: 0.9)
  /// A notch notice card arriving or being replaced by the next one.
  static let notice: Animation = .spring(response: 0.35, dampingFraction: 0.82)
  /// A confirmation line inside a surface ("Share link copied").
  static let inlineFeedback: Animation = .spring(response: 0.28, dampingFraction: 0.85)
  /// The notch logo's hover pop: quick and slightly under-damped so it reads as a response.
  static let logoHover: Animation = .spring(response: 0.18, dampingFraction: 0.74)
  /// Open-on-click mode: the closed notch easing out a little under the pointer.
  static let notchPeek: Animation = .spring(response: 0.22, dampingFraction: 0.7)

  /// Compact notch panel opening, in three steps: the surface widens, the panel area drops
  /// down a beat later, then the two boxes fade in one after the other. The size springs are
  /// critically damped, so the surface only grows and never overshoots and bounces back up.
  enum CompactPanelOpen {
    static let surfaceWiden: Animation = .spring(response: 0.45, dampingFraction: 1.0)
    static let panelDrop: Animation = .spring(response: 0.45, dampingFraction: 1.0).delay(0.1)
    static let leftBox: Animation = .easeOut(duration: 0.24).delay(0.2)
    static let rightBox: Animation = .easeOut(duration: 0.24).delay(0.26)
  }

  /// Compact notch panel closing, in one motion: the boxes fade out while the surface shrinks
  /// straight back to the closed notch, width and height together.
  enum CompactPanelClose {
    static let boxes: Animation = .easeOut(duration: 0.12)
    static let surface: Animation = .spring(response: 0.3, dampingFraction: 1.0)
  }

  /// The listening box taking the whole panel when there are no tasks, and giving half back when
  /// one arrives. The same no-overshoot spring as the open; the button names fade in a beat
  /// after the widening starts and leave first on the way back.
  enum CompactPanelWiden {
    static let boxes: Animation = .spring(response: 0.45, dampingFraction: 1.0)
    static let rowTitlesIn: Animation = .easeOut(duration: 0.3).delay(0.15)
    static let rowTitlesOut: Animation = .easeOut(duration: 0.15)
  }

  /// The closed notch's level bars appearing when transcription starts and leaving when it stops.
  static let closedLevelBars: Animation = .easeOut(duration: 0.2)

  /// A compact panel button's label appearing under the pointer: well inside 80 ms.
  static let compactPanelHoverLabel: Animation = .easeOut(duration: 0.06)

  /// How far each box slides down as it fades in, and how blurred it starts.
  static let compactPanelBoxSlide: CGFloat = 6
  static let compactPanelBoxBlur: CGFloat = 3
  /// The hover menu (agent switcher) opening and closing.
  @MainActor static var hoverMenuExpand: Animation { FloatingControlBarWindow.notchHoverMenuExpandAnimation }
  @MainActor static var hoverMenuCollapse: Animation { FloatingControlBarWindow.notchHoverMenuCollapseAnimation }

  /// Hover chrome fading in or out (action rows, toggles).
  static let hoverFade: TimeInterval = 0.15
  /// A small state swap inside a surface (rating thanks replacing the rating row).
  static let stateFade: TimeInterval = 0.2
}
