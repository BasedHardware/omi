import 'dart:async';
import 'dart:math';

import 'package:flutter/material.dart';

import 'package:omi/ui/omi_tokens.dart';
import 'package:omi/utils/l10n_extensions.dart';

// --- Waveform painter ---

class _WaveformPainter extends CustomPainter {
  final double phase;
  final Color color;
  final double amplitude;

  _WaveformPainter({required this.phase, required this.color, this.amplitude = 1.0});

  @override
  void paint(Canvas canvas, Size size) {
    final paint = Paint()
      ..color = color
      ..strokeWidth = 2.0
      ..style = PaintingStyle.stroke
      ..strokeCap = StrokeCap.round;

    final path = Path();
    final midY = size.height / 2;

    for (double x = 0; x < size.width; x += 1) {
      final normalized = x / size.width;
      final wave = sin((normalized * 4 * pi) + phase) * (8 * amplitude);
      final noise = sin((normalized * 11 * pi) + phase * 1.7) * (4 * amplitude);
      if (x == 0) {
        path.moveTo(x, midY + wave + noise);
      } else {
        path.lineTo(x, midY + wave + noise);
      }
    }
    canvas.drawPath(path, paint);
  }

  @override
  bool shouldRepaint(_WaveformPainter oldDelegate) =>
      phase != oldDelegate.phase || amplitude != oldDelegate.amplitude || color != oldDelegate.color;
}

// --- Inline waveform bar (inside white selected card) ---

class _WaveformBar extends StatelessWidget {
  final double wavePhase;
  final bool showStar;
  final bool isMuted;

  const _WaveformBar({required this.wavePhase, this.showStar = false, this.isMuted = false});

  @override
  Widget build(BuildContext context) {
    return Container(
      height: 48,
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
      decoration:
          BoxDecoration(color: OmiColors.textPrimary.withValues(alpha: 0.06), borderRadius: BorderRadius.circular(12)),
      child: Row(
        children: [
          Container(
            width: 8,
            height: 8,
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              color: isMuted ? const Color(0xFFEF5350) : const Color(0xFF4CAF50),
            ),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: CustomPaint(
              painter: _WaveformPainter(
                phase: wavePhase,
                color: isMuted
                    ? const Color(0xFFEF5350).withValues(alpha: 0.5)
                    : showStar
                        ? const Color(0xFFFFB300).withValues(alpha: 0.6)
                        : OmiColors.textSecondary,
                amplitude: isMuted ? 0.1 : 1.0,
              ),
              size: const Size(double.infinity, 28),
            ),
          ),
          if (showStar) ...[const SizedBox(width: 10), const Icon(Icons.star, color: Color(0xFFFFB300), size: 20)],
          if (isMuted) ...[const SizedBox(width: 10), const Icon(Icons.mic_off, color: Color(0xFFEF5350), size: 16)],
        ],
      ),
    );
  }
}

// --- End Conversation Demo ---

enum _EndStage { live, stopping, saved }

/// Double tap ends the conversation: the live waveform settles flat, becomes a saved conversation
/// with a check mark ("Saved. New conversation started."), then a fresh live waveform returns.
class EndConversationDemo extends StatefulWidget {
  final int doublePressCount;

  const EndConversationDemo({super.key, required this.doublePressCount});

  /// How long the waveform takes to settle, and how long "Saved" stays before recording resumes.
  static const settle = Duration(milliseconds: 350);
  static const savedHold = Duration(milliseconds: 2200);

  @override
  State<EndConversationDemo> createState() => _EndConversationDemoState();
}

class _EndConversationDemoState extends State<EndConversationDemo> with SingleTickerProviderStateMixin {
  late AnimationController _controller;
  _EndStage _stage = _EndStage.live;
  Timer? _stageTimer;

  @override
  void initState() {
    super.initState();
    _controller = AnimationController(vsync: this, duration: const Duration(seconds: 3))..repeat();
  }

  @override
  void didUpdateWidget(EndConversationDemo oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.doublePressCount > oldWidget.doublePressCount) {
      _stageTimer?.cancel();
      setState(() => _stage = _EndStage.stopping);
      _stageTimer = Timer(EndConversationDemo.settle, () {
        if (!mounted) return;
        setState(() => _stage = _EndStage.saved);
        _stageTimer = Timer(EndConversationDemo.savedHold, () {
          if (mounted) setState(() => _stage = _EndStage.live);
        });
      });
    }
  }

  @override
  void dispose() {
    _stageTimer?.cancel();
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final saved = _stage == _EndStage.saved;
    return AnimatedContainer(
      duration: const Duration(milliseconds: 200),
      height: 48,
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
      decoration: BoxDecoration(
        color: saved ? OmiColors.success.withValues(alpha: 0.16) : OmiColors.textPrimary.withValues(alpha: 0.06),
        borderRadius: BorderRadius.circular(12),
      ),
      child: AnimatedSwitcher(
        duration: const Duration(milliseconds: 280),
        switchInCurve: Curves.easeOutBack,
        transitionBuilder: (child, animation) => FadeTransition(
          opacity: animation,
          child: ScaleTransition(scale: Tween(begin: 0.92, end: 1.0).animate(animation), child: child),
        ),
        child: saved ? _savedRow(context) : _liveRow(settling: _stage == _EndStage.stopping),
      ),
    );
  }

  Widget _liveRow({required bool settling}) {
    return Row(
      key: const ValueKey('end_conversation_demo_live'),
      children: [
        AnimatedContainer(
          duration: EndConversationDemo.settle,
          width: 8,
          height: 8,
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            color: settling ? OmiColors.textTertiary : const Color(0xFF4CAF50),
          ),
        ),
        const SizedBox(width: 10),
        Expanded(
          child: TweenAnimationBuilder<double>(
            tween: Tween(end: settling ? 0.0 : 1.0),
            duration: EndConversationDemo.settle,
            curve: Curves.easeOut,
            builder: (context, amplitude, _) => AnimatedBuilder(
              animation: _controller,
              builder: (context, _) => CustomPaint(
                painter: _WaveformPainter(
                  phase: _controller.value * 2 * pi * 3,
                  color: OmiColors.textSecondary,
                  amplitude: amplitude,
                ),
                size: const Size(double.infinity, 28),
              ),
            ),
          ),
        ),
      ],
    );
  }

  Widget _savedRow(BuildContext context) {
    return Row(
      key: const ValueKey('end_conversation_demo_saved'),
      children: [
        Icon(Icons.check_circle_rounded, color: OmiColors.success, size: 20),
        const SizedBox(width: 10),
        Expanded(
          child: Text(
            context.l10n.deviceOnboardingEndConversationSaved,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: OmiType.subhead.copyWith(color: OmiColors.success, fontWeight: FontWeight.w600),
          ),
        ),
      ],
    );
  }
}

// --- Mute/Unmute Demo ---

class MuteUnmuteDemo extends StatefulWidget {
  final int doublePressCount;

  const MuteUnmuteDemo({super.key, required this.doublePressCount});

  @override
  State<MuteUnmuteDemo> createState() => _MuteUnmuteDemoState();
}

class _MuteUnmuteDemoState extends State<MuteUnmuteDemo> with SingleTickerProviderStateMixin {
  late AnimationController _controller;

  @override
  void initState() {
    super.initState();
    _controller = AnimationController(vsync: this, duration: const Duration(seconds: 3))..repeat();
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final isMuted = widget.doublePressCount.isOdd;
    return AnimatedBuilder(
      animation: _controller,
      builder: (context, _) {
        final phase = _controller.value * 2 * pi * 3;
        return _WaveformBar(wavePhase: phase, isMuted: isMuted);
      },
    );
  }
}

// --- Star Conversation Demo ---

class StarConversationDemo extends StatefulWidget {
  final int doublePressCount;

  const StarConversationDemo({super.key, required this.doublePressCount});

  @override
  State<StarConversationDemo> createState() => _StarConversationDemoState();
}

class _StarConversationDemoState extends State<StarConversationDemo> with SingleTickerProviderStateMixin {
  late AnimationController _controller;

  @override
  void initState() {
    super.initState();
    _controller = AnimationController(vsync: this, duration: const Duration(seconds: 3))..repeat();
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final isStarred = widget.doublePressCount.isOdd;
    return AnimatedBuilder(
      animation: _controller,
      builder: (context, _) {
        final phase = _controller.value * 2 * pi * 3;
        return _WaveformBar(wavePhase: phase, showStar: isStarred);
      },
    );
  }
}
