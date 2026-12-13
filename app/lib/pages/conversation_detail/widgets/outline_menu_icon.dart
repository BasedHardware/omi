// Menu glyphs drawn as outlines, for the experimental design. The icon font has these shapes only
// filled, which reads heavier than the outline glyphs beside them; these share one stroke weight.
import 'dart:math' as math;

import 'package:flutter/widgets.dart';

import 'package:omi/ui/ui.dart';

/// The shapes [OutlineMenuIcon] can draw.
enum OutlineGlyph { wand, search, reprocess, layers }

/// One outline glyph in the colour of the surrounding [IconTheme]. At the default size its
/// stroke is about 1.5 points, the weight of the icon font's outline set at 16 points.
class OutlineMenuIcon extends StatelessWidget {
  const OutlineMenuIcon(this.glyph, {super.key, this.size = 18, this.color});

  final OutlineGlyph glyph;
  final double size;
  final Color? color;

  @override
  Widget build(BuildContext context) {
    final ink = color ?? IconTheme.of(context).color ?? OmiColors.textPrimary;
    return SizedBox.square(dimension: size, child: CustomPaint(painter: _OutlineGlyphPainter(glyph, ink)));
  }
}

class _OutlineGlyphPainter extends CustomPainter {
  const _OutlineGlyphPainter(this.glyph, this.ink);

  final OutlineGlyph glyph;
  final Color ink;

  @override
  void paint(Canvas canvas, Size size) {
    // Drawn on a 24-unit square.
    canvas.scale(size.width / 24);
    final stroke = Paint()
      ..color = ink
      ..style = PaintingStyle.stroke
      ..strokeWidth = 2
      ..strokeCap = StrokeCap.round
      ..strokeJoin = StrokeJoin.round;
    switch (glyph) {
      case OutlineGlyph.wand:
        _wand(canvas, stroke);
      case OutlineGlyph.search:
        canvas.drawCircle(const Offset(10.5, 10.5), 6.8, stroke);
        canvas.drawLine(const Offset(15.6, 15.6), const Offset(20.8, 20.8), stroke);
      case OutlineGlyph.reprocess:
        _halfTurn(canvas, stroke);
        canvas.translate(12, 12);
        canvas.rotate(math.pi);
        canvas.translate(-12, -12);
        _halfTurn(canvas, stroke);
      case OutlineGlyph.layers:
        canvas.drawPath(
          Path()
            ..moveTo(12, 3.4)
            ..lineTo(20.6, 7.9)
            ..lineTo(12, 12.4)
            ..lineTo(3.4, 7.9)
            ..close(),
          stroke,
        );
        for (final y in const [12.1, 16.3]) {
          canvas.drawPath(
            Path()
              ..moveTo(3.4, y)
              ..lineTo(12, y + 4.5)
              ..lineTo(20.6, y),
            stroke,
          );
        }
    }
  }

  /// A rounded bar from the lower left to the upper right, its tip marked off, with three sparkles.
  void _wand(Canvas canvas, Paint stroke) {
    canvas.save();
    canvas.translate(9.3, 14.7);
    canvas.rotate(-math.pi / 4);
    canvas.drawRRect(
      RRect.fromRectAndRadius(const Rect.fromLTRB(-8.2, -2.4, 8.2, 2.4), const Radius.circular(1.3)),
      stroke,
    );
    canvas.drawLine(const Offset(3.6, -2.4), const Offset(3.6, 2.4), stroke);
    canvas.restore();

    void sparkle(Offset at, double arm) {
      canvas.drawLine(at.translate(-arm, 0), at.translate(arm, 0), stroke);
      canvas.drawLine(at.translate(0, -arm), at.translate(0, arm), stroke);
    }

    sparkle(const Offset(20, 4.2), 2.1);
    sparkle(const Offset(8.6, 3.6), 1.4);
    sparkle(const Offset(20.4, 14.6), 1.4);
  }

  /// The upper half of the two-arrow circle: an arc over the top that runs into an arrow corner
  /// at the upper right. The lower half is the same shape turned half a circle.
  void _halfTurn(Canvas canvas, Paint stroke) {
    const start = math.pi;
    const sweep = 130 * math.pi / 180;
    canvas.drawPath(
      Path()
        ..addArc(Rect.fromCircle(center: const Offset(12, 12), radius: 8), start, sweep)
        ..lineTo(19.6, 8.4),
      stroke,
    );
    canvas.drawPath(
      Path()
        ..moveTo(19.6, 3.6)
        ..lineTo(19.6, 8.4)
        ..lineTo(14.8, 8.4),
      stroke,
    );
  }

  @override
  bool shouldRepaint(_OutlineGlyphPainter oldDelegate) => oldDelegate.ink != ink || oldDelegate.glyph != glyph;
}
