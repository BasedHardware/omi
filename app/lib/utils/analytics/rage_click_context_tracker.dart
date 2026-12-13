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
/// `AnalyticsManager.pageOpened` names a page just before its route is pushed,
/// so the name in effect at push time belongs to that route, or to the page
/// beneath it when the route names nothing. When a route is popped, the name
/// recorded for the route now on top comes back; a route pushed before any
/// name was set gets the generic `unnamed_screen`.
class ScreenContextObserver extends NavigatorObserver {
  ScreenContextObserver({String? Function()? current, void Function(String name)? restore})
      : _current = current ?? (() => AnalyticsManager().screenName),
        _restore = restore ?? ((name) => AnalyticsManager().setInteractionContext(screenName: name, target: 'screen'));

  final String? Function() _current;
  final void Function(String name) _restore;
  final Expando<({String? name})> _names = Expando();

  @override
  void didPush(Route<dynamic> route, Route<dynamic>? previousRoute) => _names[route] = (name: _current());

  @override
  void didReplace({Route<dynamic>? newRoute, Route<dynamic>? oldRoute}) {
    if (newRoute != null) _names[newRoute] = (name: _current());
  }

  @override
  void didPop(Route<dynamic> route, Route<dynamic>? previousRoute) {
    final recorded = previousRoute == null ? null : _names[previousRoute];
    if (recorded != null) _restore(recorded.name ?? 'unnamed_screen');
  }
}
