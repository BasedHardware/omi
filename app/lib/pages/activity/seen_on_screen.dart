import 'dart:math';

import 'package:flutter/rendering.dart';
import 'package:flutter/widgets.dart';

/// Calls [onSeen] once at least half of [child] is drawn inside its scroll view, on a page nothing
/// covers, and again after a scroll until the owner passes null. While it is null nothing is watched.
class SeenOnScreen extends StatefulWidget {
  const SeenOnScreen({super.key, required this.onSeen, required this.child});

  final VoidCallback? onSeen;
  final Widget child;

  @override
  State<SeenOnScreen> createState() => _SeenOnScreenState();
}

class _SeenOnScreenState extends State<SeenOnScreen> {
  ModalRoute<Object?>? _route;
  ScrollPosition? _position;
  bool _watching = false;
  bool _checkQueued = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _unwatch();
    // Both also report the changes no scroll does: another page on top or gone, a resized window.
    _route = ModalRoute.of(context);
    MediaQuery.maybeSizeOf(context);
    _position = Scrollable.maybeOf(context)?.position;
    _update();
  }

  @override
  void didUpdateWidget(SeenOnScreen old) {
    super.didUpdateWidget(old);
    _update();
  }

  @override
  void dispose() {
    _unwatch();
    super.dispose();
  }

  void _update() {
    if (widget.onSeen == null) return _unwatch();
    if (!_watching) {
      _watching = true;
      _position?.addListener(_queueCheck);
      _route?.animation?.addStatusListener(_onTransition);
      _route?.secondaryAnimation?.addStatusListener(_onTransition);
    }
    _queueCheck();
  }

  void _unwatch() {
    if (!_watching) return;
    _watching = false;
    _position?.removeListener(_queueCheck);
    _route?.animation?.removeStatusListener(_onTransition);
    _route?.secondaryAnimation?.removeStatusListener(_onTransition);
  }

  void _onTransition(AnimationStatus _) => _queueCheck();

  /// One look per frame, after layout.
  void _queueCheck() {
    if (_checkQueued) return;
    _checkQueued = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _checkQueued = false;
      if (mounted && _watching && _onScreen()) widget.onSeen?.call();
    });
  }

  bool _onScreen() {
    final route = _route;
    if (route != null) {
      if (!route.isCurrent) return false;
      // Current again as soon as the page above starts to leave: wait until it is gone.
      if (!(route.animation?.isCompleted ?? true) || !(route.secondaryAnimation?.isDismissed ?? true)) return false;
    }
    final box = context.findRenderObject();
    if (box is! RenderBox || !box.hasSize) return false;
    final viewport = RenderAbstractViewport.maybeOf(box);
    if (viewport is! RenderBox) return true;
    final view = Offset.zero & (viewport as RenderBox).size;
    final rect = MatrixUtils.transformRect(box.getTransformTo(viewport), Offset.zero & box.size);
    return rect.intersect(view).height >= min(rect.height, view.height) / 2;
  }

  @override
  Widget build(BuildContext context) => widget.child;
}
