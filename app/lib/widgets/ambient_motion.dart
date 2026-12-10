import 'dart:async';

import 'package:flutter/widgets.dart';

/// How often an ambient status mark may change. A repeating
/// [AnimationController] composites a frame on every refresh (about 60–120 Hz)
/// for a mark that only needs to read as alive.
const Duration kAmbientMotionStep = Duration(milliseconds: 1200);

/// Resumed, inactive, or not yet known. Paused, hidden, and detached are not.
///
/// A paused or hidden app already drops frames in the engine. Callers that
/// also stop their ticker do not resume one that was left running.
bool ambientForeground([AppLifecycleState? lifecycle]) {
  final life = lifecycle ?? WidgetsBinding.instance.lifecycleState;
  return life == null || life == AppLifecycleState.resumed || life == AppLifecycleState.inactive;
}

/// Foreground, motion allowed, and this subtree's tickers enabled.
bool ambientMotionAllowed(
  BuildContext context, {
  AppLifecycleState? lifecycle,
}) {
  if (!ambientForeground(lifecycle)) return false;
  if (MediaQuery.maybeDisableAnimationsOf(context) ?? false) return false;
  return TickerMode.valuesOf(context).enabled;
}

/// Steps [builder] while [ambientMotionAllowed] and [enabled]. One timer
/// callback per [step], not one frame per refresh.
class AmbientMotion extends StatefulWidget {
  const AmbientMotion({
    super.key,
    required this.builder,
    this.enabled = true,
    this.step = kAmbientMotionStep,
  });

  final bool enabled;
  final Duration step;

  /// [active] is false when the pulse is held still (paused, hidden, reduce
  /// motion, or [TickerMode] off). [phase] increments once per [step].
  final Widget Function(BuildContext context, bool active, int phase) builder;

  @override
  State<AmbientMotion> createState() => _AmbientMotionState();
}

class _AmbientMotionState extends State<AmbientMotion> with WidgetsBindingObserver {
  Timer? _timer;
  int _phase = 0;
  bool _active = false;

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
  void didUpdateWidget(AmbientMotion oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.step != oldWidget.step) {
      _timer?.cancel();
      _timer = null;
    }
    _sync();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (!mounted) return;
    final before = (_active, _phase);
    _sync(lifecycle: state);
    if ((_active, _phase) != before) setState(() {});
  }

  void _sync({AppLifecycleState? lifecycle}) {
    final allow = widget.enabled && ambientMotionAllowed(context, lifecycle: lifecycle);
    if (allow) {
      _active = true;
      _timer ??= Timer.periodic(widget.step, (_) {
        if (!mounted) return;
        setState(() => _phase++);
      });
      return;
    }
    _timer?.cancel();
    _timer = null;
    _active = false;
    _phase = 0;
  }

  @override
  void dispose() {
    _timer?.cancel();
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => widget.builder(context, _active, _phase);
}
