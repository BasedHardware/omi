import 'dart:async';

import 'package:flutter/widgets.dart';

/// Periodic work that runs only while the app is in the foreground.
///
/// A null lifecycle (unit tests, before the binding reports one) counts as
/// foreground. paused, inactive, hidden, and detached cancel the timer so a
/// locked phone does not wake the main isolate. [active] stays true while
/// backgrounded so [stop] can still tell a started poll from one that never
/// started.
class ForegroundPoll {
  ForegroundPoll(this.interval, this.onTick, {this.tickOnArm = false});

  final Duration interval;
  final void Function() onTick;
  final bool tickOnArm;

  Timer? _timer;
  bool active = false;

  bool get isTicking => _timer?.isActive ?? false;

  static bool suppressed(AppLifecycleState? state) => state != null && state != AppLifecycleState.resumed;

  void start() {
    if (active) return;
    active = true;
    arm();
  }

  void stop() {
    active = false;
    _timer?.cancel();
    _timer = null;
  }

  void onLifecycle(AppLifecycleState state) {
    if (!active) return;
    if (state == AppLifecycleState.resumed) {
      arm();
    } else {
      _timer?.cancel();
      _timer = null;
    }
  }

  void arm() {
    _timer?.cancel();
    if (!active || suppressed(WidgetsBinding.instance.lifecycleState)) {
      _timer = null;
      return;
    }
    _timer = Timer.periodic(interval, (_) => onTick());
    if (tickOnArm) onTick();
  }
}
