import CoreGraphics

/// Open-on-click hands the small peek over to the open notch without the surface stepping back:
/// while it opens the surface only grows, and while it closes it only shrinks.
///
/// The peek and the open expansion are combined with `max`, not added. Opening from a peek
/// therefore starts at the peeked size, and dropping the peek once the expansion has passed it
/// changes nothing on screen.
enum NotchPeekHandoff {
  /// What the view does with its peek progress when something changes.
  enum PeekUpdate: Equatable {
    /// Animate the peek to this progress: the pointer arriving at or leaving a closed notch.
    case animate(to: CGFloat)
    /// Set it to this progress with no animation.
    case snap(to: CGFloat)
    /// Leave it where it is.
    case keep
  }

  /// The pointer started or stopped peeking. A peek that ends because the notch is opening is
  /// kept, so the open grows out of it instead of first pulling back to the closed size.
  static func peekChanged(peeking: Bool, menuOpen: Bool) -> PeekUpdate {
    if peeking { return .animate(to: 1) }
    return menuOpen ? .keep : .animate(to: 0)
  }

  /// The notch opened or closed. On open the peek stays until `openFinished`. On close it goes
  /// with no animation, so the only moving part is the shrinking expansion.
  static func menuChanged(open: Bool) -> PeekUpdate {
    open ? .keep : .snap(to: 0)
  }

  /// The open animation has finished, so the expansion is past the peek and removing the peek
  /// leaves the size unchanged.
  static let openFinished: PeekUpdate = .snap(to: 0)

  /// An open animation reported done. Only the latest open, still showing, drops the peek: an
  /// earlier one finishing after a close and a reopen would snap the new open back.
  static func openCompleted(generation: Int, currentGeneration: Int, menuVisible: Bool) -> PeekUpdate {
    menuVisible && generation == currentGeneration ? openFinished : .keep
  }

  /// Size past the closed notch along one axis, from the open expansion and the peek (both in
  /// points). Never smaller than either one.
  static func extent(expansion: CGFloat, peek: CGFloat) -> CGFloat {
    max(expansion, peek)
  }
}
