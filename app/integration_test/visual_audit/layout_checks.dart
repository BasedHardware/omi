// What a person would call broken on a captured page: text that runs off the phone or is cut by the
// box around it. runAuditVariant calls useSystemFont and overflowProblems for every captured step.
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter/rendering.dart';
import 'package:flutter/widgets.dart';
import 'package:omi/ui/ui.dart';

/// Gives text that names no font the app's Android font, as a phone does. flutter_test draws it in
/// blocks four times as wide. Takes effect at the next layout.
void useSystemFont(RenderObject node) {
  if (node is RenderParagraph && _namesNoFont(node.text, inherits: false)) node.text = _inRoboto(node.text);
  node.visitChildren(useSystemFont);
}

bool _namesNoFont(InlineSpan span, {required bool inherits}) {
  final style = span.style;
  final family = style?.fontFamily;
  final unnamed = family == null ? !inherits || style?.inherit == false : family.startsWith('CupertinoSystem');
  return unnamed ||
      (span is TextSpan && (span.children ?? const []).any((child) => _namesNoFont(child, inherits: true)));
}

InlineSpan _inRoboto(InlineSpan span, {bool inherits = false}) {
  if (span is! TextSpan) return span;
  final family = span.style?.fontFamily;
  final named = family != null && !family.startsWith('CupertinoSystem');
  return TextSpan(
    text: span.text,
    style: named || (inherits && span.style == null)
        ? span.style
        : (span.style ?? const TextStyle()).copyWith(fontFamily: 'Roboto'),
    children: [for (final child in span.children ?? const <InlineSpan>[]) _inRoboto(child, inherits: true)],
    recognizer: span.recognizer,
    semanticsLabel: span.semanticsLabel,
  );
}

/// Rows and columns whose children do not fit, with the app widget and line that built each.
List<String> overflowProblems(RenderObject surface) {
  final problems = <String>[];
  void visit(RenderObject node) {
    if (node is RenderOffstage && node.offstage) return;
    if (node is RenderFlex && node.toStringShort().contains('OVERFLOWING')) {
      problems.add('${node.direction == Axis.horizontal ? 'row' : 'column'} overflows [${_builtBy(node)}]');
    }
    node.visitChildren(visit);
  }

  visit(surface);
  return problems;
}

String _builtBy(RenderObject node) {
  final creator = node.debugCreator;
  if (creator is! DebugCreator) return '?';
  final chain = [creator.element];
  creator.element.visitAncestorElements((element) {
    chain.add(element);
    return chain.length < 40;
  });
  for (final element in chain) {
    final json = element.toDiagnosticsNode().toJsonMap(InspectorSerializationDelegate(
          service: WidgetInspectorService.instance,
        ));
    final location = json['creationLocation'];
    final file = location is Map ? '${location['file']}' : '';
    final at = file.lastIndexOf('/app/lib/');
    if (at >= 0) return '${element.widget.runtimeType} ${file.substring(at + 5)}:${(location as Map)['line']}';
  }
  return '?';
}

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
    } else if (node is RenderTransform) {
      // Moved by its owner, as a page header that follows the scroll is.
      childClip = Rect.largest;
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
        final letter = node.textScaler.scale(node.text.style?.fontSize ?? 14);
        if (visible && text.length > 5 && node.size.width < 2 * letter && node.size.height > 3.5 * letter) {
          problems.add('text is squeezed to a letter or two a line: "$label"');
        }
        if (visible && _splitsAWord(node, text)) problems.add('a word is broken in the middle: "$label"');
        if (visible && node.didExceedMaxLines && _isButtonLabel(node)) problems.add('button label is cut: "$label"');
        if (visible &&
            !node.softWrap &&
            node.overflow != TextOverflow.ellipsis &&
            node.getMaxIntrinsicWidth(double.infinity) > node.size.width + 1) {
          problems.add('text fades out before its end: "$label"');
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

/// A short label squeezed until a word no longer fits a line. At the accessibility sizes one word can be
/// wider than the phone, so only ordinary text counts.
bool _splitsAWord(RenderParagraph node, String text) {
  if (text.length > 40 || text.contains('/') || node.textScaler.scale(10) > 15) return false;
  final plain = node.text.toPlainText();
  return RegExp(r'\p{L}{3,14}', unicode: true).allMatches(plain).any((word) {
    final boxes = node.getBoxesForSelection(TextSelection(baseOffset: word.start, extentOffset: word.end));
    return boxes.isNotEmpty && boxes.any((box) => box.top > boxes.first.bottom - 1);
  });
}

bool _isButtonLabel(RenderParagraph node) {
  final creator = node.debugCreator;
  return creator is DebugCreator && creator.element.findAncestorWidgetOfExactType<OmiButton>() != null;
}

Rect _onSurface(RenderBox box, RenderObject surface) =>
    MatrixUtils.transformRect(box.getTransformTo(surface), Offset.zero & box.size);

/// False under a sheet, dialog or bar: a touch there would not reach [node].
bool _isOnTop(RenderObject node, Offset at, RenderBox surface) {
  final result = BoxHitTestResult();
  surface.hitTest(result, position: at);
  return result.path.any((entry) => entry.target == node);
}

/// Text whose colour is almost the colour behind it. [pixels] is [surface] as raw RGBA at 1x, [width]
/// pixels wide. The background is the commonest other colour in the text's box; text under
/// something else is skipped.
List<String> textContrastProblems(RenderRepaintBoundary surface, ByteData pixels, int width, {double least = 1.6}) {
  final problems = <String>[];
  final screen = Offset.zero & surface.size;
  void visit(RenderObject node) {
    if (node is RenderOffstage && node.offstage) return;
    if (node is RenderOpacity && node.opacity < 1) return;
    if (node is RenderAnimatedOpacity && node.opacity.value < 1) return;
    if (node is RenderFractionalTranslation && node.translation != Offset.zero && node.size == surface.size) return;
    if (node is RenderParagraph && node.hasSize && node.text.toPlainText().trim().length > 1) {
      final rect = _onSurface(node, surface);
      final colour = node.text.style?.color;
      if (colour != null &&
          !rect.isEmpty &&
          screen.contains(rect.topLeft) &&
          screen.contains(rect.bottomRight) &&
          _isOnTop(node, rect.center, surface)) {
        final counts = <int, int>{};
        for (var y = rect.top.ceil(); y < rect.bottom.floor(); y++) {
          for (var x = rect.left.ceil(); x < rect.right.floor(); x++) {
            // The top four bits of each channel: a blur is many near-equal colours.
            final rgba = pixels.getUint32((y * width + x) * 4) & 0xF0F0F0FF;
            counts[rgba] = (counts[rgba] ?? 0) + 1;
          }
        }
        // Heavy lettering can fill more of its box than any one background colour. Text that really is
        // invisible leaves no second colour.
        if (counts.length > 1) counts.remove((colour.toARGB32() << 8 | 0xFF) & 0xF0F0F0FF);
        if (counts.isNotEmpty) {
          final common = counts.entries.reduce((a, b) => a.value >= b.value ? a : b).key;
          final behind = Color(0xFF000000 | (common >> 8) * 17 ~/ 16);
          final light = Color.alphaBlend(colour, behind).computeLuminance() + 0.05;
          final dark = behind.computeLuminance() + 0.05;
          final ratio = math.max(light, dark) / math.min(light, dark);
          if (ratio < least) {
            problems
                .add('text can hardly be seen (contrast ${ratio.toStringAsFixed(1)}): "${node.text.toPlainText()}"');
          }
        }
      }
    }
    node.visitChildren(visit);
  }

  visit(surface);
  return problems;
}
