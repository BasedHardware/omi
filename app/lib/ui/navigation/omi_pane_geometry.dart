// Window and fold geometry for adaptive two-pane navigation.
// Splits a window on its hinge or midpoint while reserving horizontal safe areas.
part of 'omi_panes.dart';

/// How a window is divided. Recomputed from [MediaQuery]; holds no state.
@immutable
class OmiPaneGeometry {
  const OmiPaneGeometry._({
    required this.window,
    required this.enabled,
    this.leftInset = 0,
    this.rightInset = 0,
    this.left,
    this.right,
    this.tabletopFold,
  });

  static const OmiPaneGeometry off = OmiPaneGeometry._(window: Size.zero, enabled: false);

  /// The narrowest useful pane at the default text size: the width of a small phone.
  static const double minPaneWidth = 340;

  /// Keeps an ordinary phone held sideways in one pane.
  static const double minPaneHeight = 480;

  /// The widest a lone page's column gets on a large window, and that window's shortest side.
  static const double readableWidth = 600;

  factory OmiPaneGeometry.of(MediaQueryData media, {required bool enabled}) {
    if (!enabled || media.size.isEmpty) return off;
    final size = media.size;
    Rect? tabletop;
    Rect? upright;
    for (final DisplayFeature feature in media.displayFeatures) {
      if (feature.type != DisplayFeatureType.hinge && feature.type != DisplayFeatureType.fold) continue;
      final bounds = feature.bounds;
      if (bounds.width >= size.width && bounds.top > 0 && bounds.bottom < size.height) {
        if (feature.state == DisplayFeatureState.postureHalfOpened) tabletop = bounds;
      } else if (bounds.height >= size.height && bounds.left > 0 && bounds.right < size.width) {
        upright = bounds;
      }
    }
    final minimum = minPaneWidth * _textScale(media);
    Rect? left;
    Rect? right;
    if (size.height >= minPaneHeight) {
      final splits = [if (upright != null) (upright.left, upright.right), (size.width / 2, size.width / 2)];
      for (final (end, start) in splits) {
        // What a page can use: iPhone Duo's clock and Control Center stand in one side safe area.
        if (end - media.padding.left < minimum || size.width - start - media.padding.right < minimum) continue;
        left = Rect.fromLTRB(0, 0, end, size.height);
        right = Rect.fromLTRB(start, 0, size.width, size.height);
        break;
      }
    }
    return OmiPaneGeometry._(
      window: size,
      enabled: true,
      leftInset: media.padding.left,
      rightInset: media.padding.right,
      left: left,
      right: right,
      tabletopFold: tabletop,
    );
  }

  /// Larger text needs wider panes; smaller text does not make a narrower pane useful.
  static double _textScale(MediaQueryData media) => (media.textScaler.scale(16) / 16).clamp(1.0, 2.0);

  final Size window;

  /// False when the kill switch is on: every route is a [OmiPaneSlot.window].
  final bool enabled;

  /// The window's side safe areas. Backgrounds run under them; pages, sheets and [readable] do not.
  final double leftInset;
  final double rightInset;

  /// The panes by position on the screen, side safe areas included; null when only one fits.
  final Rect? left;
  final Rect? right;

  /// The fold of a phone standing half open like a laptop, across the window. Content that must not
  /// bend over it goes above or below. Dialogs and sheets already avoid it (`DisplayFeatureSubScreen`).
  final Rect? tabletopFold;

  bool get twoPane => left != null;

  Rect leading(TextDirection direction) => direction == TextDirection.ltr ? left! : right!;
  Rect trailing(TextDirection direction) => direction == TextDirection.ltr ? right! : left!;

  /// The centred column a lone page gets on a window as large as an unfolded phone; null when the
  /// page fills the window.
  Rect? get readable {
    final usable = window.width - leftInset - rightInset;
    if (!enabled || window.shortestSide < readableWidth || usable <= readableWidth) return null;
    return Rect.fromLTWH(leftInset + (usable - readableWidth) / 2, 0, readableWidth, window.height);
  }

  @override
  bool operator ==(Object other) =>
      other is OmiPaneGeometry &&
      other.window == window &&
      other.enabled == enabled &&
      other.leftInset == leftInset &&
      other.rightInset == rightInset &&
      other.left == left &&
      other.right == right &&
      other.tabletopFold == tabletopFold;

  @override
  int get hashCode => Object.hash(window, enabled, leftInset, rightInset, left, right, tabletopFold);
}
