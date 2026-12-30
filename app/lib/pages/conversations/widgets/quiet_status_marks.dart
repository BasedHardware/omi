import 'dart:async';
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

/// One frame of [QuietSpinner]'s turn, 30 a second. On a 120 Hz ProMotion
/// screen that is a quarter of the frames a vsync ticker would draw, and each
/// one only moves a cached layer; the stroke is never repainted.
const Duration kQuietSpinnerFrame = Duration(microseconds: 33333);

/// One full turn of [QuietSpinner], about the pace of the iOS activity
/// indicator: 12 degrees a frame, which reads as smooth at 16pt.
const Duration kQuietSpinnerTurn = Duration(seconds: 1);

/// One timer for every [QuietSpinner] on screen, so three spinning rows still
/// draw 30 frames a second, not 90 out of phase, and turn together.
abstract final class _QuietSpinnerClock {
  static final ValueNotifier<double> turns = ValueNotifier<double>(0);
  static Timer? _timer;
  static int _spinners = 0;

  static void attach() {
    _spinners++;
    _timer ??= Timer.periodic(kQuietSpinnerFrame, (timer) {
      // Timer.tick counts missed ticks too, so a late frame lands where the
      // wall clock says the arc should be instead of falling behind.
      final elapsed = timer.tick * kQuietSpinnerFrame.inMicroseconds;
      turns.value = (elapsed % kQuietSpinnerTurn.inMicroseconds) / kQuietSpinnerTurn.inMicroseconds;
    });
  }

  static void detach() {
    _spinners--;
    if (_spinners > 0) return;
    _spinners = 0;
    _timer?.cancel();
    _timer = null;
    turns.value = 0;
  }
}

/// Spinners attached to the shared clock; zero means no timer is running.
@visibleForTesting
int get debugQuietSpinnerClockSpinners => _QuietSpinnerClock._spinners;

/// A home-row activity spinner with a low foreground redraw budget.
///
/// It turns [OmiSpinnerArc] (the [OmiSpinner] arc: accent, 2pt stroke, same
/// diameter) on a shared 30 fps timer instead of [CircularProgressIndicator]'s
/// vsync ticker, so there is never a transient frame callback. It turns only
/// while the app is in front, motion is allowed and [TickerMode] is on, and
/// stops its clock as soon as the row is hidden, paused or under Reduce Motion.
///
/// An indeterminate [CircularProgressIndicator] with its ticker muted stays at
/// t = 0, where it paints a dot at 12 o'clock rather than an arc, and a
/// quarter turn every 500ms read as a stutter on a 120 Hz screen (SCA-7091
/// follow-ups).
class QuietSpinner extends StatefulWidget {
  const QuietSpinner({super.key, this.size = OmiSpinnerSize.small});

  final OmiSpinnerSize size;

  @override
  State<QuietSpinner> createState() => _QuietSpinnerState();
}

class _QuietSpinnerState extends State<QuietSpinner> with WidgetsBindingObserver {
  bool _spinning = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _sync();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (!mounted) return;
    final before = _spinning;
    _sync(lifecycle: state);
    if (_spinning != before) setState(() {});
  }

  void _sync({AppLifecycleState? lifecycle}) {
    final spin = ambientMotionAllowed(context, lifecycle: lifecycle);
    if (spin == _spinning) return;
    _spinning = spin;
    spin ? _QuietSpinnerClock.attach() : _QuietSpinnerClock.detach();
  }

  @override
  void dispose() {
    if (_spinning) _QuietSpinnerClock.detach();
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final arc = RepaintBoundary(child: OmiSpinnerArc(size: widget.size));
    final Widget mark = _spinning
        ? ValueListenableBuilder<double>(
            valueListenable: _QuietSpinnerClock.turns,
            builder: (context, turns, child) => Transform.rotate(angle: turns * 2 * math.pi, child: child),
            child: arc,
          )
        : arc;
    return RepaintBoundary(child: mark);
  }
}
