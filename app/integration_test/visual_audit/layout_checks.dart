// What a person would call broken on a captured page: text that runs off the phone or is cut by the
// box around it. Overflow stripes are reported by the framework itself (see runAuditVariant).
import 'package:flutter/rendering.dart';

/// Problems in the text painted under [surface]. Text inside something that scrolls sideways is
/// reachable, so only the scroll view's own bounds are not a problem there.
List<String> textLayoutProblems(RenderRepaintBoundary surface) {
  final problems = <String>[];
  final screen = Offset.zero & surface.size;

  void visit(RenderObject node, {required bool sideways, required Rect clip}) {
    if (node is RenderOffstage && node.offstage) return;
    if (node is RenderOpacity && node.opacity == 0) return;
    // A page on its way in or out, or resting behind the page on top of it.
    if (node is RenderFractionalTranslation && node.translation != Offset.zero && node.size == surface.size) return;
    var childSideways = sideways;
    var childClip = clip;
    if (node is RenderViewportBase) {
      // A row scrolled out of view is not cut off.
      childClip = Rect.largest;
      if (axisDirectionToAxis(node.axisDirection) == Axis.horizontal) childSideways = true;
    } else if (node is RenderBox && node.hasSize && node is RenderAbstractViewport) {
      childClip = Rect.largest;
      childSideways = true;
    } else if (node is RenderBox && node.hasSize && (node is RenderClipRect || node is RenderClipRRect)) {
      childClip = clip.intersect(_onSurface(node, surface));
    }
    if (node is RenderParagraph && node.hasSize) {
      final text = node.text.toPlainText(includePlaceholders: false).trim();
      final isIcon = text.runes.length <= 1 || text.runes.every((r) => r >= 0xE000 && r <= 0xF8FF);
      if (text.isNotEmpty && !isIcon && node.size.width > 0) {
        final label = text.length > 60 ? '${text.substring(0, 60)}…' : text;
        final rect = _onSurface(node, surface);
        final visible = rect.overlaps(screen);
        if (visible && !childSideways && (rect.left < -1 || rect.right > screen.right + 1)) {
          problems.add('text runs off the side: "$label"');
        }
        final full = node.getMaxIntrinsicHeight(node.size.width);
        if (visible && node.maxLines == null && full > node.size.height + 1) {
          problems.add('text is taller than its box (${full.round()} > ${node.size.height.round()}): "$label"');
        } else if (visible && clip != Rect.largest && !clip.isEmpty) {
          if (rect.bottom > clip.bottom + 2 || rect.top < clip.top - 2) {
            problems.add('text is cut by the box around it: "$label"');
          }
        }
      }
    }
    node.visitChildren((child) => visit(child, sideways: childSideways, clip: childClip));
  }

  visit(surface, sideways: false, clip: Rect.largest);
  return problems;
}

Rect _onSurface(RenderBox box, RenderObject surface) =>
    MatrixUtils.transformRect(box.getTransformTo(surface), Offset.zero & box.size);
