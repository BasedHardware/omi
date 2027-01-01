// Route mixin and page contract for adaptive two-pane navigation.
// Lets docked routes stay non-opaque and barrier-free beside the leading pane.
part of 'omi_panes.dart';

/// What a page tells the panes about itself. `routeToPage` reads it, so callers pass nothing.
abstract interface class OmiPanePage {
  /// Pages of one group share state and are never shown side by side.
  Object? get paneGroup;

  /// What the page shows (a conversation id), so the row that opened it can mark itself.
  Object? get paneKey;

  /// Whether the page puts its controls in iPhone Duo's side strip ([OmiSideRail]).
  bool get sideRail;
}

/// A route that is one step of the path and can stand in a pane. Built by `omiPageRoute`; the chat
/// and search sheets mix it in themselves.
///
/// Docked, a route is not opaque and has no modal barrier, which is all it takes for the pane beside
/// it to stay painted, tappable and readable by a screen reader.
mixin OmiPaneRoute<T> on PageRoute<T> {
  OmiPanesController? _panes;
  OmiPaneSlot? _lastSlot;
  bool _settled = true;
  bool _entersInPlace = false;
  bool _exitsInPlace = false;
  final List<_OmiPaneLeaveGuardState> _leaveGuards = [];

  /// Always the whole window: calls, paywalls, firmware updates, viewers.
  bool get fullWindow => false;

  Object? get paneGroup => null;
  Object? get paneKey => null;

  /// The page builds its own [OmiSideRail], so it gets the side strip instead of an inset.
  bool get sideRail => false;

  /// The chat sheet. Home drops its own resting chat while one is open.
  bool get isChat => false;

  /// Whether the route shows the page below it when it is alone (a sheet), or covers it (a page).
  bool get floats => false;

  OmiPaneSlot get paneSlot {
    // A route on its way out keeps the pane it was in.
    return _panes?.slotOf(this) ?? _lastSlot ?? OmiPaneSlot.window;
  }

  bool get docked => paneSlot.docked && !(_panes?.isHome(this) ?? false);

  @override
  bool get opaque {
    if (docked) return paneSlot != OmiPaneSlot.trailing && _settled;
    return floats ? false : super.opaque;
  }

  void _syncOpacity() {
    if (overlayEntries.isEmpty || !(animation?.isCompleted ?? false)) return;
    overlayEntries.first.opaque = opaque;
  }

  /// Asks [canTransitionTo] again after the window folded or unfolded under [next].
  void _resized(Route<dynamic>? next) {
    if (next != null && isActive) didChangeNext(next);
  }

  void _arrived() {
    if (_settled) return;
    _settled = true;
    _syncOpacity();
  }

  bool get _leavesFreely => popDisposition != RoutePopDisposition.doNotPop;

  Future<bool> _askToLeave() async {
    final questions = [for (final guard in _leaveGuards) guard.widget.confirm].nonNulls.toList();
    for (final confirm in questions) {
      if (!await confirm()) return false;
    }
    if (questions.isNotEmpty) return true;
    // The page has its own reason to stay; let it answer the way it answers Back.
    await navigator?.maybePop();
    return !isActive;
  }

  /// Docked, the next page arrives beside this one, so this one has no exit to play.
  @override
  bool canTransitionTo(TransitionRoute<dynamic> nextRoute) => !paneSlot.docked && super.canTransitionTo(nextRoute);

  /// A swipe on the leading pane must not drag it out from under the trailing one.
  @override
  bool get popGestureEnabled => isCurrent && super.popGestureEnabled;

  @override
  Widget buildModalBarrier() => _PaneBarrier(route: this, child: super.buildModalBarrier());

  @override
  Widget buildTransitions(
    BuildContext context,
    Animation<double> animation,
    Animation<double> secondaryAnimation,
    Widget child,
  ) =>
      buildPaneTransitions(context, animation, secondaryAnimation, child, super.buildTransitions);

  /// Draws [child] in this route's pane. [transitions] is the route's own animation; docked, it runs
  /// inside the pane and never moves the page beside it.
  @protected
  Widget buildPaneTransitions(
    BuildContext context,
    Animation<double> animation,
    Animation<double> secondaryAnimation,
    Widget child,
    RouteTransitionsBuilder transitions,
  ) {
    if (OmiPanes._watch(context) == null) return transitions(context, animation, secondaryAnimation, child);
    final still = docked && (_exitsInPlace || (_entersInPlace && animation.status != AnimationStatus.reverse));
    Widget body = transitions(
      context,
      still ? kAlwaysCompleteAnimation : animation,
      secondaryAnimation,
      _PageColumn(route: this, child: child),
    );
    if (still && !_exitsInPlace) {
      body = FadeTransition(opacity: animation, child: body);
    } else {
      // Isolate the route's transition repaints without adding an opacity layer.
      body = RepaintBoundary(child: body);
    }
    return _PaneFrame(panes: _panes, route: this, child: body);
  }
}

/// Nothing at all while the route is in the trailing pane: a modal barrier would swallow the
/// leading pane's touches and hide it from screen readers.
class _PaneBarrier extends StatelessWidget {
  const _PaneBarrier({required this.route, required this.child});

  final OmiPaneRoute<dynamic> route;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    OmiPanes._watch(context);
    return route.docked && route.paneSlot == OmiPaneSlot.trailing ? const SizedBox.shrink() : child;
  }
}

/// Asks [confirm] before another page takes this page's pane. For `OmiUnsavedChangesGuard`.
class OmiPaneLeaveGuard extends StatefulWidget {
  const OmiPaneLeaveGuard({super.key, required this.confirm, required this.child});

  /// Null while there is nothing to lose.
  final Future<bool> Function()? confirm;
  final Widget child;

  @override
  State<OmiPaneLeaveGuard> createState() => _OmiPaneLeaveGuardState();
}

class _OmiPaneLeaveGuardState extends State<OmiPaneLeaveGuard> {
  OmiPaneRoute<dynamic>? _route;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _route?._leaveGuards.remove(this);
    final route = ModalRoute.of(context);
    _route = route is OmiPaneRoute ? (route.._leaveGuards.add(this)) : null;
  }

  @override
  void dispose() {
    _route?._leaveGuards.remove(this);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => widget.child;
}
