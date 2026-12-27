import 'package:flutter/material.dart';

import 'package:omi/ui/omi_tokens.dart';

/// Runs one looping animation while its subtree is on screen. [builder] gets null instead of an
/// animation, and nothing ticks, under Reduce Motion or a muted [TickerMode].
class OmiLoop extends StatefulWidget {
  const OmiLoop({super.key, required this.duration, required this.builder, this.reverse = false});

  final Duration duration;
  final bool reverse;
  final Widget Function(BuildContext context, Animation<double>? animation) builder;

  @override
  State<OmiLoop> createState() => _OmiLoopState();
}

class _OmiLoopState extends State<OmiLoop> with SingleTickerProviderStateMixin {
  late final AnimationController _controller = AnimationController(vsync: this, duration: widget.duration);

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final animate = OmiMotion.of(context).standard != Duration.zero && TickerMode.valuesOf(context).enabled;
    if (animate == _controller.isAnimating) return;
    animate ? _controller.repeat(reverse: widget.reverse) : _controller.stop();
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => widget.builder(context, _controller.isAnimating ? _controller : null);
}

/// Words that name work still running ("Writing summary…"), with a neutral band of light passing
/// over them. Still, in the secondary ink, under Reduce Motion.
class OmiLightSweepText extends StatelessWidget {
  const OmiLightSweepText(this.text, {super.key, required this.style, this.maxLines});

  final String text;
  final TextStyle style;
  final int? maxLines;

  @override
  Widget build(BuildContext context) {
    return OmiLoop(
      duration: const Duration(milliseconds: 2100),
      builder: (context, animation) {
        final words = Text(
          text,
          maxLines: maxLines,
          overflow: maxLines == null ? null : TextOverflow.ellipsis,
          style: style.copyWith(color: animation == null ? OmiColors.textSecondary : OmiColors.textPrimary),
        );
        if (animation == null) return words;
        final colors = [OmiColors.textTertiary, OmiColors.textPrimary, OmiColors.textTertiary];
        return RepaintBoundary(
          child: AnimatedBuilder(
            animation: animation,
            child: words,
            builder: (context, child) => ShaderMask(
              blendMode: BlendMode.srcIn,
              shaderCallback: (bounds) => LinearGradient(
                colors: colors,
                stops: const [0.3, 0.5, 0.7],
                transform: _Slide(animation.value * 2 - 1),
              ).createShader(bounds),
              child: child,
            ),
          ),
        );
      },
    );
  }
}

/// Moves a gradient sideways by [widths] of the box it fills.
class _Slide extends GradientTransform {
  const _Slide(this.widths);

  final double widths;

  @override
  Matrix4 transform(Rect bounds, {TextDirection? textDirection}) =>
      Matrix4.translationValues(bounds.width * widths, 0, 0);
}
