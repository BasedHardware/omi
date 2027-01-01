import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'package:omi/ui/omi_tokens.dart';

/// Spinner sizes. [small] sits inside a button or row, [regular] is a section or page load,
/// [large] is a blocking overlay.
enum OmiSpinnerSize {
  small(16),
  regular(24),
  large(36);

  const OmiSpinnerSize(this.diameter);

  final double diameter;
}

/// The one activity indicator: white, 2pt stroke, three sizes.
///
/// Use it for every spinner — in a button, a row, a list footer, an overlay. For a page body that
/// is loading for the first time use [OmiLoadingState], which centres a regular spinner with an
/// optional label. Never scale a spinner with `Transform.scale`; pick a size.
class OmiSpinner extends StatelessWidget {
  const OmiSpinner({super.key, this.size = OmiSpinnerSize.regular, this.color, this.label});

  final OmiSpinnerSize size;

  /// Arc colour. Defaults to [OmiColors.accent]; pass the button's foreground inside a filled
  /// button.
  final Color? color;

  /// Optional text under the spinner ("Loading tasks…"). Also its accessibility label.
  final String? label;

  @override
  Widget build(BuildContext context) {
    final spinner = SizedBox.square(
      dimension: size.diameter,
      child: CircularProgressIndicator(
        strokeWidth: 2,
        color: color ?? OmiColors.accent,
        semanticsLabel: label,
      ),
    );
    if (label == null) return spinner;
    return Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        spinner,
        const SizedBox(height: OmiSpacing.sm),
        ExcludeSemantics(
          child: Text(
            label!,
            textAlign: TextAlign.center,
            style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
          ),
        ),
      ],
    );
  }
}

/// [OmiSpinner]'s arc held at one angle: three quarters of a circle, same diameter, colour and 2pt
/// stroke, with no ticker of its own.
///
/// For a surface that must not run a vsync animation for long (a home row that can stay on screen
/// for hours). The caller turns it, for example with [Transform.rotate] on a timer; keep the arc
/// under a [RepaintBoundary] so turning it moves a layer instead of repainting the stroke.
class OmiSpinnerArc extends StatelessWidget {
  const OmiSpinnerArc({super.key, this.size = OmiSpinnerSize.regular, this.color});

  /// Three quarters of a turn, like [OmiSpinner]'s arc mid-sweep.
  static const double sweep = math.pi * 1.5;

  static const double strokeWidth = 2;

  final OmiSpinnerSize size;

  /// Arc colour. Defaults to [OmiColors.accent].
  final Color? color;

  @override
  Widget build(BuildContext context) {
    return CustomPaint(
      size: Size.square(size.diameter),
      painter: _OmiArcPainter(color ?? OmiColors.accent),
    );
  }
}

/// Starts at 12 o'clock, inset by half the stroke so the round caps stay inside the box.
class _OmiArcPainter extends CustomPainter {
  const _OmiArcPainter(this.color);

  final Color color;

  @override
  void paint(Canvas canvas, Size size) {
    final rect = (Offset.zero & size).deflate(OmiSpinnerArc.strokeWidth / 2);
    canvas.drawArc(
      rect,
      -math.pi / 2,
      OmiSpinnerArc.sweep,
      false,
      Paint()
        ..color = color
        ..style = PaintingStyle.stroke
        ..strokeWidth = OmiSpinnerArc.strokeWidth
        ..strokeCap = StrokeCap.round,
    );
  }

  @override
  bool shouldRepaint(_OmiArcPainter oldDelegate) => oldDelegate.color != color;
}
