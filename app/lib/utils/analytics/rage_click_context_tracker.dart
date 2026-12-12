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
/// Only names fixed in code leave the phone: a `Semantics.identifier` shaped like
/// one, otherwise the control's role. Rendered text, semantics labels and
/// tooltips can hold a person's name, email or conversation title, so they are
/// never read. The screen comes only from code-defined page names
/// (`AnalyticsManager.pageOpened`, the Home tabs), not from this tracker.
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

/// A code-defined identifier: lowercase words joined by `_`, `.`, `-` or `:`.
/// Spaces, `@` and capitals are refused so prose or an email cannot pass.
final RegExp _codeIdentifier = RegExp(r'^[a-z][a-z0-9_.:-]{0,63}$');

String? _findTarget(List<RenderObject> path) {
  for (final node in path) {
    if (node is! SemanticsAnnotationsMixin) continue;
    final identifier = node.properties.identifier;
    if (identifier != null && _codeIdentifier.hasMatch(identifier)) return identifier;
  }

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
