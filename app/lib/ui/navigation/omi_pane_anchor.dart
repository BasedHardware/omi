part of 'omi_panes.dart';

/// The pane something floating (a sheet) was opened from. It stays over that pane, so it never lies
/// across the fold, and takes the whole window when the phone is folded to one pane.
///
/// Read it with [OmiPaneAnchor.of] when the sheet is opened; [OmiPaneAnchored] draws it there.
@immutable
class OmiPaneAnchor {
  const OmiPaneAnchor._(this._step) : _beside = false;

  /// Ask Omi resting beside Home: it is part of Home's route but stands in the other pane.
  const OmiPaneAnchor._companion()
      : _step = null,
        _beside = true;

  /// The pane [context] is in. A sheet opened from a sheet stays in the same pane, one opened from a
  /// dialog goes to the page under it, and one opened without a page (a deep link) to the last step.
  factory OmiPaneAnchor.of(BuildContext context) =>
      context.getInheritedWidgetOfExactType<_PaneAnchorScope>()?.anchor ??
      OmiPaneAnchor._(OmiPanes._controllerOf(context)?._stepUnder(ModalRoute.of(context)));

  final Route<dynamic>? _step;
  final bool _beside;

  /// Null for the whole window: one pane, or opened from a page that covers both.
  Rect? _rect(_OmiPanesScope? scope, TextDirection direction) {
    if (scope == null || !scope.geometry.twoPane) return null;
    if (_beside) return scope.geometry.trailing(direction);
    final step = _step;
    return switch (step == null ? null : scope.controller.slotOf(step)) {
      OmiPaneSlot.trailing => scope.geometry.trailing(direction),
      OmiPaneSlot.leading || OmiPaneSlot.hidden => scope.geometry.leading(direction),
      _ => null,
    };
  }
}

/// Lays [builder]'s widget out in [anchor]'s pane, with the [MediaQuery] of a window that size. For
/// the page of a route on the root navigator, whose barrier still covers the whole window.
class OmiPaneAnchored extends StatelessWidget {
  const OmiPaneAnchored({super.key, required this.anchor, required this.builder});

  final OmiPaneAnchor anchor;
  final WidgetBuilder builder;

  @override
  Widget build(BuildContext context) {
    final media = MediaQuery.of(context);
    final scope = OmiPanes._watch(context);
    // A nested navigator does not start at the window's corner; its sheets keep its own box.
    final onRoot = scope != null && identical(Navigator.of(context), scope.controller.navigator);
    final rect = onRoot ? anchor._rect(scope, Directionality.of(context)) : null;
    // One shape either way, so what is open survives folding and unfolding.
    return Padding(
      padding: rect == null
          ? EdgeInsets.zero
          : EdgeInsets.fromLTRB(rect.left, rect.top, media.size.width - rect.right, media.size.height - rect.bottom),
      child: MediaQuery(
        data: rect == null ? media : _mediaIn(media, rect),
        child: _PaneAnchorScope(anchor: anchor, child: Builder(builder: builder)),
      ),
    );
  }
}

class _PaneAnchorScope extends InheritedWidget {
  const _PaneAnchorScope({required this.anchor, required super.child});

  final OmiPaneAnchor anchor;

  @override
  bool updateShouldNotify(_PaneAnchorScope oldWidget) => anchor != oldWidget.anchor;
}
