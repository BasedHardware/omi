import 'dart:math' as math;

import 'package:flutter/widgets.dart';

import 'package:omi/ui/ui.dart';
import 'package:omi/widgets/ambient_motion.dart';

/// Home's live mark. [OmiBreathingDot] repeats a vsync ticker for a 2.4s ring,
/// which keeps the GPU compositing for the whole recording. The mark stays
/// that dot, held still, and steps its opacity so recording still reads as active.
class QuietLiveMark extends StatelessWidget {
  const QuietLiveMark({super.key});

  @override
  Widget build(BuildContext context) {
    return AmbientMotion(
      builder: (context, active, phase) {
        return RepaintBoundary(
          child: Opacity(
            opacity: active && phase.isOdd ? 0.45 : 1,
            child: const TickerMode(enabled: false, child: OmiBreathingDot()),
          ),
        );
      },
    );
  }
}

/// How often [QuietSpinner] turns its arc by a quarter. Brisk enough to read
/// as working, still one timer wakeup and one 16pt repaint per step, never a
/// vsync frame.
const Duration kQuietSpinnerStep = Duration(milliseconds: 500);

/// A home-row activity spinner that does not run [CircularProgressIndicator]'s
/// vsync ticker. It paints [OmiSpinner]'s arc (accent, 2pt stroke, same
/// diameter) and turns it a quarter per [kQuietSpinnerStep].
///
/// An indeterminate [CircularProgressIndicator] with its ticker muted stays at
/// t = 0, where it paints an almost zero sweep: a dot at 12 o'clock rather than
/// an arc (SCA-7091 follow-up). Reduce motion, a paused app, or a muted
/// [TickerMode] hold the arc still instead.
class QuietSpinner extends StatelessWidget {
  const QuietSpinner({super.key, this.size = OmiSpinnerSize.small});

  final OmiSpinnerSize size;

  @override
  Widget build(BuildContext context) {
    return AmbientMotion(
      step: kQuietSpinnerStep,
      builder: (context, active, phase) {
        return RepaintBoundary(
          child: CustomPaint(
            size: Size.square(size.diameter),
            painter: QuietSpinnerPainter(color: OmiColors.accent, quarterTurns: active ? phase % 4 : 0),
          ),
        );
      },
    );
  }
}

/// The arc [QuietSpinner] paints: three quarters of a circle, 2pt stroke,
/// inset so the stroke stays inside the box and centred on it.
class QuietSpinnerPainter extends CustomPainter {
  const QuietSpinnerPainter({required this.color, required this.quarterTurns});

  static const double strokeWidth = 2;

  final Color color;
  final int quarterTurns;

  /// Three quarters of a turn, like [OmiSpinner]'s arc mid-sweep.
  double get sweep => math.pi * 1.5;

  double get startAngle => -math.pi / 2 + quarterTurns * math.pi / 2;

  @override
  void paint(Canvas canvas, Size size) {
    final rect = (Offset.zero & size).deflate(strokeWidth / 2);
    canvas.drawArc(
      rect,
      startAngle,
      sweep,
      false,
      Paint()
        ..color = color
        ..style = PaintingStyle.stroke
        ..strokeWidth = strokeWidth
        ..strokeCap = StrokeCap.round,
    );
  }

  @override
  bool shouldRepaint(QuietSpinnerPainter oldDelegate) =>
      oldDelegate.color != color || oldDelegate.quarterTurns != quarterTurns;
}
