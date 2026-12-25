// The Omi drawn on pages of the omi.me look (omi_fresh.dart), with its light, and the listening wave.
// Motion here is decoration: Reduce Motion stills it.
import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'package:omi/gen/assets.gen.dart';
import 'package:omi/ui/omi_tokens.dart';

/// The pendant's light.
enum OmiLight { blue, red, off }

/// Omi without its cord, as the light on it looks now. [pressing] shows a press on a loop; [listening]
/// sends rings out. It gives way on a short screen.
class OmiFreshPendant extends StatefulWidget {
  const OmiFreshPendant({
    super.key,
    required this.light,
    this.size = 268,
    this.pressing = false,
    this.listening = false,
  });

  final OmiLight light;
  final double size;
  final bool pressing;
  final bool listening;

  static String asset(OmiLight light) => switch (light) {
        OmiLight.blue => Assets.images.omiWithoutRope.path,
        OmiLight.red => Assets.images.omiWithoutRopeRed.path,
        OmiLight.off => Assets.images.omiWithoutRopeTurnedOff.path,
      };

  @override
  State<OmiFreshPendant> createState() => _OmiFreshPendantState();
}

class _OmiFreshPendantState extends State<OmiFreshPendant> with SingleTickerProviderStateMixin {
  late final AnimationController _loop = AnimationController(vsync: this, duration: const Duration(milliseconds: 1800));

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _sync();
  }

  @override
  void didUpdateWidget(OmiFreshPendant oldWidget) {
    super.didUpdateWidget(oldWidget);
    _sync();
  }

  void _sync() {
    final moving = (widget.pressing || widget.listening) && !(MediaQuery.maybeDisableAnimationsOf(context) ?? false);
    if (moving && !_loop.isAnimating) _loop.repeat();
    if (!moving && _loop.isAnimating) {
      _loop.stop();
      _loop.value = 0;
    }
  }

  @override
  void dispose() {
    _loop.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final size = math.min(widget.size, MediaQuery.sizeOf(context).height * 0.3);
    final pixels = (size * MediaQuery.devicePixelRatioOf(context)).round();
    final picture = AnimatedSwitcher(
      duration: OmiMotion.of(context).standard,
      child: Image.asset(
        OmiFreshPendant.asset(widget.light),
        key: ValueKey(widget.light),
        width: size,
        height: size,
        cacheWidth: pixels,
        gaplessPlayback: true,
      ),
    );
    return ExcludeSemantics(
      child: AnimatedBuilder(
        animation: _loop,
        child: picture,
        builder: (context, child) {
          final t = _loop.value;
          // In by a third, held a moment, then out.
          final press = !widget.pressing
              ? 0.0
              : t < 0.3
                  ? t / 0.3
                  : (t < 0.45 ? 1.0 : math.max(0.0, 1 - (t - 0.45) / 0.3));
          return Stack(
            alignment: Alignment.center,
            clipBehavior: Clip.none,
            children: [
              if (widget.listening)
                for (var ring = 0; ring < 3; ring++) _ring(size, (t + ring / 3) % 1),
              Transform.scale(scale: 1 - 0.045 * press, child: child),
            ],
          );
        },
      ),
    );
  }

  /// Rings do not take part in layout, so nothing under the picture moves.
  Widget _ring(double size, double at) => Positioned.fill(
        child: Transform.scale(
          scale: 1.06 + 0.5 * at,
          child: DecoratedBox(
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              border: Border.all(color: OmiFresh.blue.withValues(alpha: 0.45 * (1 - at)), width: 1.5),
            ),
          ),
        ),
      );
}

/// Sound as bars. [phase] moves them; still when it stays.
class OmiFreshWave extends StatelessWidget {
  const OmiFreshWave({super.key, required this.color, this.phase = 0, this.level = 1, this.height = 34});

  final Color color;
  final double phase;
  final double level;
  final double height;

  @override
  Widget build(BuildContext context) => ExcludeSemantics(
        child: SizedBox(
          height: height,
          width: double.infinity,
          child: CustomPaint(painter: _WavePainter(color, phase, level)),
        ),
      );
}

class _WavePainter extends CustomPainter {
  const _WavePainter(this.color, this.phase, this.level);

  final Color color;
  final double phase;
  final double level;

  static const _shape = [.2, .35, .6, .3, .75, 1.0, .55, .35, .8, .5, .25, .45, .7, .95, .6, .3, .2, .4, .65, .4, .85];

  @override
  void paint(Canvas canvas, Size size) {
    const bar = 3.0;
    const step = 6.0;
    final paint = Paint()..color = color;
    for (var i = 0; i * step + bar <= size.width; i++) {
      final sway = phase == 0 ? 1.0 : 0.6 + 0.4 * math.sin(phase * 2 * math.pi + i * 0.7).abs();
      final height = math.max(4.0, size.height * _shape[i % _shape.length] * sway * level.clamp(0.0, 1.0));
      canvas.drawRRect(
        RRect.fromRectAndRadius(
          Rect.fromLTWH(i * step, (size.height - height) / 2, bar, height),
          const Radius.circular(2),
        ),
        paint,
      );
    }
  }

  @override
  bool shouldRepaint(_WavePainter old) => old.color != color || old.phase != phase || old.level != level;
}
