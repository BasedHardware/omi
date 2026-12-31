import 'dart:async';
import 'dart:math' as math;
import 'dart:ui' show DisplayFeature, DisplayFeatureState, DisplayFeatureType, FlutterView;

import 'package:flutter/cupertino.dart' show CupertinoRouteTransitionMixin;
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter/services.dart' show MethodChannel;

import 'package:omi/ui/components/omi_icon_button.dart';
import 'package:omi/ui/omi_tokens.dart';

part 'omi_pane_anchor.dart';
part 'omi_pane_frame.dart';
part 'omi_pane_geometry.dart';
part 'omi_pane_route.dart';
part 'omi_side_rail.dart';

/// Two panes on an unfolded phone (docs/ux-contract.md §1, "Two panes").
///
/// The app keeps one root [Navigator] and one path through it: Home, a conversation, Ask Omi, a
/// cited conversation. A phone shows the last step of that path; a window with room for two shows
/// the last two side by side. Folding and unfolding change rectangles only: no route is pushed,
/// popped or rebuilt, so scroll offsets, drafts and playback carry over.
///
/// * [OmiPaneGeometry] decides whether two panes fit, and where they split.
/// * [OmiPanesController] observes the navigator and gives every route its [OmiPaneSlot].
/// * [OmiPaneRoute] is the route mixin that draws a page inside its slot.
/// * [OmiPaneHost] is Home: its page on one side and Ask Omi at rest on the other.
/// * [OmiPaneAnchor] keeps a sheet in the pane it was opened from.
/// * [OmiSideRail] puts a page's controls in the strip iPhone Duo keeps beside it, and [OmiPageBar]
///   does so for every page with an ordinary top bar.

/// Where a route is drawn.
enum OmiPaneSlot {
  /// The whole window, exactly as without panes: onboarding, paywalls, calls, viewers, dialogs.
  window,

  /// Alone, because one pane is all that fits.
  single,

  /// The side reading starts from: the step before the last one.
  leading,

  /// The other side: the last step.
  trailing,

  /// Under the two visible steps.
  hidden;

  bool get docked => this == leading || this == trailing || this == hidden;
}

/// Follows the root navigator and places its routes. Pass it to `MaterialApp.navigatorObservers`
/// and to [OmiPanes].
class OmiPanesController extends NavigatorObserver with ChangeNotifier {
  final List<Route<dynamic>> _routes = [];
  Map<Route<dynamic>, OmiPaneSlot> _slots = const {};
  Map<Route<dynamic>, Route<dynamic>> _beside = const {};
  Route<dynamic>? _home;
  OmiPaneGeometry _geometry = OmiPaneGeometry.off;
  final _PaneLayoutNotifier _layout = _PaneLayoutNotifier();
  bool _notifyQueued = false;
  bool _resized = false;
  bool _layoutDirty = false;
  bool _hadPanes = false;
  bool _wasActive = false;
  bool _disposed = false;

  OmiPaneGeometry get geometry => _geometry;

  /// The route's slot, or null once it has left the navigator.
  OmiPaneSlot? slotOf(Route<dynamic> route) => _slots[route];

  /// The step shown in the trailing pane beside [route], when [route] is in the leading one.
  Route<dynamic>? besideOf(Route<dynamic> route) => _beside[route];

  /// Whether a page carrying [key] currently stands in the trailing pane beside any leading pane.
  bool isKeyBeside(Object key) => _beside.values.any((route) => route is OmiPaneRoute && route.paneKey == key);

  bool isHome(Route<dynamic> route) => identical(route, _home);

  bool get _homeCovered => _home != null && _routes.contains(_home) && _beside[_home] == null;

  /// Whether the reader can see [route]: it is on top, or it is the pane beside the top one.
  bool isVisible(Route<dynamic> route) {
    if (_routes.isEmpty) return false;
    final top = _routes.last;
    return identical(top, route) || identical(_beside[route], top);
  }

  /// The step [route] was opened over: [route] itself, or the one under a dialog or menu.
  Route<dynamic>? _stepUnder(Route<dynamic>? route) {
    var index = route == null ? _routes.length - 1 : _routes.indexOf(route);
    while (index > 0 && _routes[index] is! PageRoute) {
      index--;
    }
    return index < 0 ? null : _routes[index];
  }

  /// Whether a chat sheet is open anywhere, so Home does not keep a second chat alive.
  bool get _chatOpen => _routes.any((route) => route is OmiPaneRoute && route.isChat);

  void _attachHome(Route<dynamic> route) {
    if (identical(_home, route)) return;
    _home = route;
    _place();
  }

  void _detachHome(Route<dynamic> route) {
    if (!identical(_home, route)) return;
    _home = null;
    _place();
  }

  void _setGeometry(OmiPaneGeometry geometry) {
    if (_geometry == geometry) return;
    _geometry = geometry;
    _place(resized: true);
  }

  @override
  void didPush(Route<dynamic> route, Route<dynamic>? previousRoute) {
    _routes.add(route);
    if (route is OmiPaneRoute) route._panes = this;
    _place();
  }

  @override
  void didPop(Route<dynamic> route, Route<dynamic>? previousRoute) => _forget(route);

  @override
  void didRemove(Route<dynamic> route, Route<dynamic>? previousRoute) => _forget(route);

  @override
  void didReplace({Route<dynamic>? newRoute, Route<dynamic>? oldRoute}) {
    if (newRoute is OmiPaneRoute) newRoute._panes = this;
    final index = oldRoute == null ? -1 : _routes.indexOf(oldRoute);
    if (newRoute != null) {
      index < 0 ? _routes.add(newRoute) : _routes[index] = newRoute;
    } else if (index >= 0) {
      _routes.removeAt(index);
    }
    _place();
  }

  void _forget(Route<dynamic> route) {
    if (_routes.remove(route)) _place();
  }

  /// Gives every route its slot. A window route ends a run of steps; so does a dialog or sheet, whose
  /// next page covers it as it does on a phone.
  void _place({bool resized = false}) {
    final slots = <Route<dynamic>, OmiPaneSlot>{};
    final beside = <Route<dynamic>, Route<dynamic>>{};
    final steps = <Route<dynamic>>[];
    void flush() {
      _placeSteps(steps, slots, beside);
      steps.clear();
    }

    final home = _home;
    final active = _geometry.enabled && home != null && _routes.contains(home);
    for (final route in _routes) {
      final isStep = active && (identical(route, home) || (route is OmiPaneRoute && !route.fullWindow));
      if (isStep) {
        steps.add(route);
      } else {
        flush();
        slots[route] = OmiPaneSlot.window;
      }
    }
    flush();

    final before = _slots;
    final hasPanes = active && _geometry.twoPane;
    final affectsLayout = resized || hasPanes || _hadPanes || active != _wasActive;
    if (!resized && mapEquals(before, slots) && mapEquals(_beside, beside)) return;
    _slots = slots;
    _beside = beside;
    _hadPanes = hasPanes;
    _wasActive = active;
    _layoutDirty |= affectsLayout;
    _resized |= resized;
    for (final route in _routes) {
      if (route is! OmiPaneRoute || isHome(route)) continue;
      final from = before[route];
      final to = slots[route]!;
      route._lastSlot = to;
      if (!resized && from == to) continue;
      // A pane that slides keeps what is under it painted until it has arrived.
      route._settled = resized || from == null || !from.docked || !to.docked;
    }
    _announce();
  }

  void _placeSteps(
    List<Route<dynamic>> steps,
    Map<Route<dynamic>, OmiPaneSlot> slots,
    Map<Route<dynamic>, Route<dynamic>> beside,
  ) {
    if (steps.isEmpty) return;
    final last = steps.last;
    if (!_geometry.twoPane) {
      for (final route in steps) {
        slots[route] = OmiPaneSlot.single;
      }
      return;
    }
    if (steps.length == 1) {
      // Home fills the other pane itself ([OmiPaneHost]); any other lone step has nothing beside it.
      slots[last] = isHome(last) ? OmiPaneSlot.leading : OmiPaneSlot.single;
      return;
    }
    final previous = steps[steps.length - 2];
    if (_sharesState(previous, last)) {
      // Two conversation pages share one detail provider, so they never stand side by side.
      _placeSteps(steps.sublist(0, steps.length - 1), slots, beside);
      slots[last] = OmiPaneSlot.single;
      return;
    }
    for (final route in steps) {
      slots[route] = OmiPaneSlot.hidden;
    }
    slots[previous] = OmiPaneSlot.leading;
    slots[last] = OmiPaneSlot.trailing;
    beside[previous] = last;
  }

  static bool _sharesState(Route<dynamic> a, Route<dynamic> b) =>
      a is OmiPaneRoute && b is OmiPaneRoute && a.paneGroup != null && a.paneGroup == b.paneGroup;

  /// Widgets and overlay entries may not change while the tree is being built, so a change found
  /// there (Home mounting, a resized window) is announced after the frame.
  void _announce() {
    if (SchedulerBinding.instance.schedulerPhase != SchedulerPhase.persistentCallbacks) {
      _publish();
      return;
    }
    if (_notifyQueued) return;
    _notifyQueued = true;
    SchedulerBinding.instance.addPostFrameCallback((_) {
      _notifyQueued = false;
      if (!_disposed) _publish();
    });
  }

  void _publish() {
    final resized = _resized;
    final layoutDirty = _layoutDirty;
    _resized = false;
    _layoutDirty = false;
    for (final (index, route) in _routes.indexed) {
      if (route is! OmiPaneRoute) continue;
      route._syncOpacity();
      if (resized) route._resized(_routes.elementAtOrNull(index + 1));
    }
    notifyListeners();
    if (layoutDirty) _layout.bump();
  }

  @override
  void dispose() {
    _disposed = true;
    _layout.dispose();
    super.dispose();
  }
}

class _PaneLayoutNotifier extends ChangeNotifier {
  void bump() => notifyListeners();
}

/// Puts [OmiPaneGeometry] and the controller above the navigator. One, in `MaterialApp.builder`.
class OmiPanes extends StatefulWidget {
  const OmiPanes({super.key, required this.controller, this.enabled, this.railFoot, required this.child});

  final OmiPanesController controller;

  /// Follows the kill switch; null is always on.
  final ValueListenable<bool>? enabled;

  /// What stands at the foot of a pushed page's side rail ([OmiPageBar]): Home, Tasks and Ask Omi.
  final List<Widget> Function(BuildContext context)? railFoot;
  final Widget child;

  static OmiPanesController? _controllerOf(BuildContext context) =>
      context.getInheritedWidgetOfExactType<_OmiPanesScope>()?.controller;

  static _OmiPanesScope? _watch(BuildContext context) => context.dependOnInheritedWidgetOfExactType<_OmiPanesScope>();

  /// The controller, for a listener that outlives a build. Null without panes in the tree.
  static OmiPanesController? controllerOf(BuildContext context) => _controllerOf(context);

  /// How the window is divided; rebuilds the caller when that changes.
  static OmiPaneGeometry geometryOf(BuildContext context) => _watch(context)?.geometry ?? OmiPaneGeometry.off;

  /// Whether the reader can see the page [context] is in: its route is on top, or it is the pane
  /// beside the top one. Use this instead of `ModalRoute.isCurrent` to decide whether a page should
  /// keep refreshing.
  static bool isVisible(BuildContext context) {
    final route = ModalRoute.of(context);
    if (route == null || route.isCurrent) return true;
    return _controllerOf(context)?.isVisible(route) ?? false;
  }

  /// Whether two panes fit, for an opener choosing between a sheet and a step. Does not subscribe.
  static bool twoPane(BuildContext context) => _controllerOf(context)?.geometry.twoPane ?? false;

  /// Whether a page opened now would have iPhone Duo's strip beside it, for an opener choosing between
  /// a sheet, which has no rail, and a page. Does not subscribe.
  static bool hasSideStrip(BuildContext context) {
    final geometry = _controllerOf(context)?.geometry;
    if (geometry == null) return false;
    return OmiRailSpace._of(MediaQueryData.fromView(View.of(context)), geometry) != null;
  }

  /// Whether this window has iPhone Duo's strip, so every page in it keeps [OmiRailSpace.homeBarInset]
  /// at the foot. A control that floats there rests on the inset itself, level across both panes.
  static bool besideStrip(BuildContext context) => _watch(context)?.strip ?? false;

  /// The room to leave under the last row of a page whose usual [room] is for a button floating over
  /// it, which on iPhone Duo stands in the side rail.
  static double scrollEnd(BuildContext context, double room) =>
      OmiSideRail.shownIn(context) ? math.min(room, MediaQuery.viewPaddingOf(context).bottom + OmiSpacing.xl) : room;

  static List<Widget> _railFootOf(BuildContext context) => _watch(context)?.railFoot?.call(context) ?? const [];

  /// Whether Home is under the page [context] is in and out of sight, so the page's rail offers the
  /// way back to it.
  static bool homeCovered(BuildContext context) => _watch(context)?.controller._homeCovered ?? false;

  /// Closes every page above Home. One that holds unsaved edits asks first; false when the reader
  /// stays with it.
  static Future<bool> backToHome(BuildContext context) async {
    final navigator = Navigator.of(context);
    final panes = _controllerOf(context);
    if (panes == null) return false;
    final home = panes._home;
    final at = home == null ? -1 : panes._routes.indexOf(home);
    if (at < 0) return false;
    final above = panes._routes.sublist(at + 1);
    while (navigator.mounted && home!.isActive) {
      final top = panes._routes.last;
      // Home, or something a page opened as it closed (an offer after a recap).
      if (!above.contains(top)) return true;
      if (top is OmiPaneRoute && !top._leavesFreely) {
        if (!await top._askToLeave()) return false;
        // What it asked may have closed it.
        if (!navigator.mounted || !top.isActive) continue;
      } else if (top.popDisposition == RoutePopDisposition.doNotPop) {
        return false;
      }
      // An open search field closes before its page does.
      final closesInside = top.willHandlePopInternally;
      navigator.pop();
      if (!closesInside && panes._routes.lastOrNull == top) return false;
    }
    return false;
  }

  /// Whether the page [context] is in stands beside another one, so it neither floats over nor
  /// covers anything.
  static bool isDocked(BuildContext context) {
    final scope = _watch(context);
    final route = ModalRoute.of(context);
    if (scope == null || route == null) return false;
    return scope.controller.slotOf(route)?.docked ?? (route is OmiPaneRoute && (route._lastSlot?.docked ?? false));
  }

  /// Whether Ask Omi is open in the pane beside this page, so the page needs no Ask button.
  static bool askOmiBeside(BuildContext context) {
    final scope = _watch(context);
    final route = ModalRoute.of(context);
    if (scope == null || route == null) return false;
    final panes = scope.controller;
    if (panes.slotOf(route) != OmiPaneSlot.leading) return false;
    final beside = panes.besideOf(route);
    return beside == null ? panes.isHome(route) : beside is OmiPaneRoute && beside.isChat;
  }

  /// Pushes [route] from the page [context] is in. A step opened from the leading pane takes the
  /// place of the one beside it, asking first when that one holds unsaved edits (then nothing is
  /// pushed if the reader keeps editing). Everywhere else this is `Navigator.push`.
  static Future<T?> push<T extends Object?>(BuildContext context, Route<T> route) {
    final navigator = Navigator.of(context);
    final beside = _replacedBy(context, route);
    if (beside == null) return navigator.push(route);
    if (beside._leavesFreely) return _replace(navigator, beside, route);
    return beside._askToLeave().then((leaves) => leaves ? _replace(navigator, beside, route) : null);
  }

  static OmiPaneRoute<dynamic>? _replacedBy(BuildContext context, Route<dynamic> next) {
    if (next is! OmiPaneRoute || next.fullWindow) return null;
    final from = ModalRoute.of(context);
    final panes = _controllerOf(context);
    if (from == null || panes == null || !panes.isVisible(from)) return null;
    final beside = panes.besideOf(from);
    return beside is OmiPaneRoute ? beside : null;
  }

  static Future<T?> _replace<T>(NavigatorState navigator, OmiPaneRoute<dynamic> old, Route<T> next) {
    if (old.isActive && navigator.mounted) {
      // The pane stays where it is while its content changes (ux-contract §10, motion).
      old._exitsInPlace = true;
      (next as OmiPaneRoute)._entersInPlace = true;
      while (old.isActive && old.isCurrent) {
        navigator.pop();
      }
    }
    return navigator.mounted ? navigator.push(next) : Future<T?>.value();
  }

  @override
  State<OmiPanes> createState() => _OmiPanesState();
}

class _OmiPanesState extends State<OmiPanes> with WidgetsBindingObserver {
  bool get _enabled => widget.enabled?.value ?? true;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    widget.enabled?.addListener(_changed);
  }

  @override
  void didUpdateWidget(OmiPanes oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.enabled == widget.enabled) return;
    oldWidget.enabled?.removeListener(_changed);
    widget.enabled?.addListener(_changed);
  }

  void _changed() => setState(() {});

  FlutterView? _view;
  TextScaler _textScaler = TextScaler.noScaling;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _view = View.of(context);
    _textScaler = MediaQuery.textScalerOf(context);
  }

  /// Before the frame that lays the new window out, so routes under the last one are already
  /// painting when the phone unfolds.
  @override
  void didChangeMetrics() {
    final view = _view;
    if (view == null) return;
    final media = MediaQueryData.fromView(view).copyWith(textScaler: _textScaler);
    widget.controller._setGeometry(OmiPaneGeometry.of(media, enabled: _enabled));
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    widget.enabled?.removeListener(_changed);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final geometry = OmiPaneGeometry.of(MediaQuery.of(context), enabled: _enabled);
    widget.controller._setGeometry(geometry);
    final media = MediaQuery.of(context);
    final strip = OmiRailSpace._of(media, geometry) != null;
    EdgeInsets low(EdgeInsets insets) =>
        strip ? insets.copyWith(bottom: math.min(insets.bottom, OmiRailSpace.homeBarInset)) : insets;
    return _OmiPanesScope(
      controller: widget.controller,
      geometry: geometry,
      strip: strip,
      railFoot: widget.railFoot,
      child: MediaQuery(
        data: media.copyWith(padding: low(media.padding), viewPadding: low(media.viewPadding)),
        child: widget.child,
      ),
    );
  }
}

class _OmiPanesScope extends InheritedNotifier<_PaneLayoutNotifier> {
  _OmiPanesScope({
    required this.controller,
    required this.geometry,
    required this.strip,
    required this.railFoot,
    required super.child,
  }) : super(notifier: controller._layout);

  final OmiPanesController controller;
  final OmiPaneGeometry geometry;
  final bool strip;
  final List<Widget> Function(BuildContext context)? railFoot;

  @override
  bool updateShouldNotify(_OmiPanesScope oldWidget) =>
      super.updateShouldNotify(oldWidget) || oldWidget.geometry != geometry || oldWidget.strip != strip;
}

/// Closes the page [context] is in, even when another pane is on top of it.
///
/// `Navigator.pop(context)` always closes the top route. From a page in the leading pane, or one
/// that has been covered since, that is somebody else's page. Use this to close your own; inside a
/// dialog or a sheet `Navigator.pop` is still right.
void omiPop<T extends Object?>(BuildContext context, [T? result]) {
  final navigator = Navigator.of(context);
  final route = ModalRoute.of(context);
  if (route == null || route.isCurrent) {
    navigator.pop(result);
    return;
  }
  // The first route is Home or sign-in: something is always under the reader.
  if (!route.isActive || route.isFirst) return;
  route.onPopInvokedWithResult(true, result);
  navigator.removeRoute(route, result);
}

/// Puts [next] in the place of the page [context] is in, whichever pane that is.
/// `Navigator.pushReplacement` always replaces the top route.
void omiReplace(BuildContext context, Route<dynamic> next) {
  final navigator = Navigator.of(context);
  final route = ModalRoute.of(context);
  if (route == null || route.isCurrent) {
    unawaited(navigator.pushReplacement(next));
  } else if (route.isActive) {
    navigator.replace(oldRoute: route, newRoute: next);
  }
}

/// What a back or close button does: [omiPop], unless the page has a say ([PopScope]).
Future<void> omiMaybePop(BuildContext context) async {
  final route = ModalRoute.of(context);
  if (route == null || route.isCurrent) {
    await Navigator.maybePop(context);
    return;
  }
  if (route.willHandlePopInternally) {
    // An open drawer or search field: that closes, not the page.
    route.didPop(null);
    return;
  }
  if (route.popDisposition == RoutePopDisposition.doNotPop) {
    route.onPopInvokedWithResult(false, null);
    return;
  }
  omiPop(context);
}
