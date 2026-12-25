import 'package:flutter/material.dart';

import 'package:omi/widgets/ambient_motion.dart';

class ScanningRippleWidget extends StatefulWidget {
  final bool isScanning;
  final double size;

  /// Ring colour; white by default (the dark pairing page). Light screens pass the text colour.
  final Color color;

  const ScanningRippleWidget({super.key, required this.isScanning, this.size = 300, this.color = Colors.white});

  @override
  State<ScanningRippleWidget> createState() => _ScanningRippleWidgetState();
}

class _ScanningRippleWidgetState extends State<ScanningRippleWidget>
    with SingleTickerProviderStateMixin, WidgetsBindingObserver {
  late final AnimationController _controller;

  @override
  void initState() {
    super.initState();
    _controller = AnimationController(duration: const Duration(milliseconds: 2500), vsync: this);
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _sync();
  }

  @override
  void didUpdateWidget(ScanningRippleWidget oldWidget) {
    super.didUpdateWidget(oldWidget);
    _sync();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _sync(lifecycle: state);
  }

  void _sync({AppLifecycleState? lifecycle}) {
    final allow = widget.isScanning && ambientMotionAllowed(context, lifecycle: lifecycle);
    if (allow) {
      if (!_controller.isAnimating) _controller.repeat();
      return;
    }
    _controller.stop();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return RepaintBoundary(
      child: AnimatedBuilder(
        animation: _controller,
        builder: (context, child) {
          return CustomPaint(
            size: Size(widget.size, widget.size),
            painter: _RipplePainter(progress: _controller.value, color: widget.color),
          );
        },
      ),
    );
  }
}

class _RipplePainter extends CustomPainter {
  final double progress;
  final Color color;
  static const int _rippleCount = 3;

  _RipplePainter({required this.progress, required this.color});

  @override
  void paint(Canvas canvas, Size size) {
    final center = Offset(size.width / 2, size.height / 2);
    final maxRadius = size.width / 2;

    for (int i = 0; i < _rippleCount; i++) {
      final rippleProgress = (progress + i / _rippleCount) % 1.0;
      final radius = maxRadius * rippleProgress;
      final opacity = (1.0 - rippleProgress) * 0.6;
      final paint = Paint()
        ..color = color.withValues(alpha: opacity.clamp(0.0, 1.0))
        ..style = PaintingStyle.stroke
        ..strokeWidth = 1.5 + (1.0 - rippleProgress) * 1.5;
      canvas.drawCircle(center, radius, paint);
    }
  }

  @override
  bool shouldRepaint(_RipplePainter oldDelegate) => oldDelegate.progress != progress;
}
