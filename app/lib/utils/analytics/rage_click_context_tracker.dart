import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/widgets.dart';

import 'package:omi/utils/analytics/analytics_manager.dart';

typedef RageClickContextCallback = void Function({required String target});

/// Adds the tapped Flutter control to native iOS rage-click events.
///
/// PostHog's iOS detector sees Flutter as one `FlutterView`, so its native
/// element hierarchy cannot name the Dart widget that was tapped. This widget
/// resolves each pointer against the render objects under it and registers the
/// result as the `target` super property. A rage click is detected on the third
/// nearby tap, so the matching context from the earlier taps is already native.
///
/// Only the control's role leaves the phone (`button`, `link`, `text_field`,
/// `slider`, `tap_target`, else `unlabeled_surface`). Rendered text, semantics
/// labels, identifiers and tooltips can hold a person's name, email or
/// conversation title, so they are never read. The screen comes only from
/// code-defined page names (`AnalyticsManager.pageOpened`, the Home tabs), kept
/// in step with the route stack by [ScreenContextObserver].
///
/// It reads the semantics annotations already present in the render tree
/// instead of holding a `SemanticsHandle`: a held handle makes every frame of
/// the app compile the semantics tree (about 15% of UI-thread frame work while
/// scrolling a list, measured in `test/perf/rage_click_semantics_cost_test.dart`).
class RageClickContextTracker extends StatelessWidget {
  const RageClickContextTracker({super.key, required this.child, this.onContext});

  final Widget child;
  final RageClickContextCallback? onContext;

  void _onPointerDown(PointerDownEvent event) {
    final target = resolveRageClickTarget(event.position, viewId: event.viewId);
    if (target == null) return;

    final callback = onContext ?? AnalyticsManager().setInteractionContext;
    callback(target: target);
  }

  @override
  Widget build(BuildContext context) {
    return Listener(behavior: HitTestBehavior.translucent, onPointerDown: _onPointerDown, child: child);
  }
}

@visibleForTesting
String? resolveRageClickTarget(Offset position, {required int viewId}) {
  final result = HitTestResult();
  RendererBinding.instance.hitTestInView(result, position, viewId);
  // Deepest first; the root is last.
  final path = <RenderObject>[
    for (final entry in result.path)
      if (entry.target is RenderObject) entry.target as RenderObject,
  ];
  if (path.isEmpty) return null;

  final routeIndex = path.indexWhere((o) => o is SemanticsAnnotationsMixin && o.properties.scopesRoute == true);
  final inRoute = routeIndex < 0 ? path : path.sublist(0, routeIndex);
  return _findTarget(inRoute) ?? 'unlabeled_surface';
}

String? _findTarget(List<RenderObject> path) {
  // The control's kind, nearest first; a plain tap handler only when no node
  // says what it is (Material buttons put their gesture handler below the
  // node that marks them as a button).
  for (final node in path) {
    if (node is SemanticsAnnotationsMixin) {
      final p = node.properties;
      if (p.button == true) return 'button';
      if (p.link == true) return 'link';
      if (p.textField == true) return 'text_field';
      if (p.slider == true) return 'slider';
    }
    if (node is RenderEditable) return 'text_field';
  }
  for (final node in path) {
    if (node is SemanticsAnnotationsMixin && node.properties.onTap != null) return 'tap_target';
    if (node is RenderSemanticsGestureHandler && node.onTap != null) return 'tap_target';
  }
  return null;
}

/// Keeps the code-defined `screen` analytics name on the page in view after a
/// route closes, instead of the last page that was named.
///
/// Each name change is saved, a microtask later, against the route then on
/// top. A page named just before its push (most `pageOpened` callers) lands on
/// its own route; a Home tab, or a page named in `initState` or `build`, lands
/// on the route already showing. A pushed route starts with the name of the
/// page beneath it. When a route closes, the saved name of the route now on
/// top comes back, or the generic `unnamed_screen` when it has none, as after a
/// sign-out reset.
class ScreenContextObserver extends NavigatorObserver {
  ScreenContextObserver({ValueListenable<String?>? current, void Function(String name)? restore})
      : _current = current ?? AnalyticsManager.currentScreen,
        _restore = restore ?? ((name) => AnalyticsManager().setInteractionContext(screenName: name, target: 'screen')) {
    _current.addListener(_changed);
  }

  final ValueListenable<String?> _current;
  final void Function(String name) _restore;
  Expando<String> _names = Expando();
  Route<dynamic>? _top;

  void _changed() {
    // A sign-out reset clears the name; forget every page's saved name with it.
    if (_current.value == null) _names = Expando();
    _save();
  }

  void _save() => scheduleMicrotask(() {
        final top = _top;
        if (top != null) _names[top] = _current.value;
      });

  void _closed(Route<dynamic> route, Route<dynamic>? previousRoute) {
    if (route != _top) return;
    _top = previousRoute;
    if (previousRoute != null) _restore(_names[previousRoute] ?? 'unnamed_screen');
  }

  @override
  void didPush(Route<dynamic> route, Route<dynamic>? previousRoute) {
    _top = route;
    _save();
  }

  @override
  void didReplace({Route<dynamic>? newRoute, Route<dynamic>? oldRoute}) {
    if (oldRoute != _top || newRoute == null) return;
    _top = newRoute;
    _save();
  }

  @override
  void didPop(Route<dynamic> route, Route<dynamic>? previousRoute) => _closed(route, previousRoute);

  @override
  void didRemove(Route<dynamic> route, Route<dynamic>? previousRoute) => _closed(route, previousRoute);
}
