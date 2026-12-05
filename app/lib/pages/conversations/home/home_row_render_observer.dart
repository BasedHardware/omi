import 'package:flutter/rendering.dart';
import 'package:flutter/widgets.dart';

/// Reports a row only when it contributes to a composited frame inside its
/// ancestor clips. Sliver cache layout and hidden tab layout do not count.
class HomeRowRenderObserver extends SingleChildRenderObjectWidget {
  const HomeRowRenderObserver(
      {super.key, required this.shouldObserve, required this.onComposited, required super.child});

  final bool Function() shouldObserve;
  final VoidCallback onComposited;

  @override
  RenderObject createRenderObject(BuildContext context) => _RenderRowObserver(shouldObserve, onComposited);

  @override
  void updateRenderObject(BuildContext context, RenderObject renderObject) {
    (renderObject as _RenderRowObserver)
      ..shouldObserve = shouldObserve
      ..onComposited = onComposited;
  }
}

class _RenderRowObserver extends RenderProxyBox {
  _RenderRowObserver(this.shouldObserve, this.onComposited);

  bool Function() shouldObserve;
  VoidCallback onComposited;
  VoidCallback? _removeObserver;

  @override
  void paint(PaintingContext context, Offset offset) {
    _removeObserver?.call();
    _removeObserver = context.addCompositionCallback((layer) {
      if (layer.attached && attached && shouldObserve() && _hasVisiblePixels()) onComposited();
    });
    super.paint(context, offset);
  }

  bool _hasVisiblePixels() {
    var visible = MatrixUtils.transformRect(getTransformTo(null), paintBounds);
    RenderObject child = this;
    for (var ancestor = parent; ancestor != null; ancestor = ancestor.parent) {
      if (!ancestor.paintsChild(child)) return false;
      final clip = ancestor.describeApproximatePaintClip(child);
      if (clip != null) {
        visible = visible.intersect(MatrixUtils.transformRect(ancestor.getTransformTo(null), clip));
        if (visible.isEmpty) return false;
      }
      child = ancestor;
    }
    return visible.overlaps(child.paintBounds);
  }

  @override
  void detach() {
    _removeObserver?.call();
    _removeObserver = null;
    super.detach();
  }
}
