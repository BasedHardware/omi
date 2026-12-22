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

/// How long [QuietSpinner] turns before it settles. Connecting, finishing up
/// and transcribing are over well inside this; a state that sticks (a pendant
/// left out of range on "Reconnecting…") then costs only the live mark's slow
/// opacity step instead of 30 frames a second for hours. Coming back to the
/// app starts a fresh window.
const Duration kQuietSpinnerTimeout = Duration(seconds: 30);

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

/// A home-row activity spinner with a hard battery bound.
///
/// It turns [OmiSpinnerArc] (the [OmiSpinner] arc: accent, 2pt stroke, same
/// diameter) on a shared 30 fps timer instead of [CircularProgressIndicator]'s
/// vsync ticker, so there is never a transient frame callback. It turns only
/// while the app is in front, motion is allowed and [TickerMode] is on, and
/// for at most [kQuietSpinnerTimeout]; then the arc holds still and steps its
/// opacity like [QuietLiveMark].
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
  Timer? _window;
  bool _expired = false;
  bool _spinning = false;
  bool _visible = false;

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
    final before = (_spinning, _expired);
    _sync(lifecycle: state);
    if ((_spinning, _expired) != before) setState(() {});
  }

  void _openWindow() {
    _expired = false;
    _window?.cancel();
    _window = Timer(kQuietSpinnerTimeout, () {
      if (!mounted) return;
      _expired = true;
      _sync();
      setState(() {});
    });
  }

  void _sync({AppLifecycleState? lifecycle}) {
    final visible = ambientMotionAllowed(context, lifecycle: lifecycle);
    if (visible != _visible) {
      _visible = visible;
      if (visible) {
        _openWindow();
      } else {
        _window?.cancel();
        _window = null;
      }
    }
    final spin = visible && !_expired;
    if (spin == _spinning) return;
    _spinning = spin;
    spin ? _QuietSpinnerClock.attach() : _QuietSpinnerClock.detach();
  }

  @override
  void dispose() {
    _window?.cancel();
    if (_spinning) _QuietSpinnerClock.detach();
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final arc = RepaintBoundary(child: OmiSpinnerArc(size: widget.size));
    final Widget mark;
    if (_spinning) {
      mark = ValueListenableBuilder<double>(
        valueListenable: _QuietSpinnerClock.turns,
        builder: (context, turns, child) => Transform.rotate(angle: turns * 2 * math.pi, child: child),
        child: arc,
      );
    } else if (_expired) {
      mark = AmbientMotion(
        builder: (context, active, phase) => Opacity(opacity: active && phase.isOdd ? 0.45 : 1, child: arc),
      );
    } else {
      mark = arc;
    }
    return RepaintBoundary(child: mark);
  }
}
