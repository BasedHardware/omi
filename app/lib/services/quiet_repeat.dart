import 'dart:async';
import 'dart:math';

import 'package:flutter/scheduler.dart';

/// Asks the server the same question again, at growing gaps, while the app is on screen. Every gap is up to a
/// fifth shorter or longer, so that phones that lost the server together do not all come back together.
class QuietRepeat {
  static const _firstGap = Duration(seconds: 30);
  static const _longestGap = Duration(minutes: 5);

  Timer? _timer;
  Duration _gap = _firstGap;

  /// Runs [ask] once, after the next gap. Without a screen, where the state is unknown, it waits on.
  void next(void Function() ask) {
    _timer?.cancel();
    _timer = Timer(_gap * (0.8 + 0.4 * Random().nextDouble()), () {
      if (SchedulerBinding.instance.lifecycleState != AppLifecycleState.resumed) return next(ask);
      ask();
    });
    final doubled = _gap * 2;
    _gap = doubled < _longestGap ? doubled : _longestGap;
  }

  /// Stops asking, and starts with the first gap again.
  void reset() {
    _timer?.cancel();
    _gap = _firstGap;
  }
}
