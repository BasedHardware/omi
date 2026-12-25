import 'dart:async';

import 'package:flutter/widgets.dart';

/// Tracks inbound Listen activity and carries one drop across failed upgrades.
/// One recording in the phone socket pool. No identity leaves this object.
class ListenReconnect with WidgetsBindingObserver {
  static const silenceCode = 4024;
  final Duration? limit;
  final Stopwatch _clock = Stopwatch()..start();
  final int Function()? now;
  int get _ms => now?.call() ?? _clock.elapsedMilliseconds;
  Timer? _timer;
  int _last = 0, _deadline = 0, _start = 0, _dial = 0;
  int _failed = 0, _failedDial = 0;
  String? _drop;
  int _closed = 0;
  bool _background = false;
  VoidCallback? _expire;

  ListenReconnect(this.limit, {this.now});

  static ListenReconnect? fromPayload(Object? payload, String arm) {
    if ((arm != 'control' && arm != 'test') || payload is! Map || payload['enabled'] != true) return null;
    final seconds = payload['seconds'];
    if (seconds is! int || seconds < 24 || seconds > 60) return null;
    return ListenReconnect(arm == 'test' ? Duration(seconds: seconds) : null);
  }

  void begin() => _start = _ms;

  // The successful dial cannot be timed before its own upgrade request.
  // d accumulates failed dials only. w includes all retries before this attempt.
  int _bounded(int ms) => ms.clamp(0, 3600000);
  void headers(Map<String, String> headers) {
    _dial = _ms;
    if (_drop != null) {
      headers['X-Omi-Reconnect'] = '$_drop;n=$_failed;w=${_bounded(_start - _closed)};'
          'k=${_bounded(_dial - _start)};d=${_bounded(_failedDial)}';
    }
  }

  void failed({bool dial = false}) {
    if (_drop == null) return;
    if (_failed < 999) _failed++;
    if (dial) _failedDial += _ms - _dial;
  }

  void connected(VoidCallback expire) {
    _drop = null;
    _failed = _failedDial = 0;
    _expire = expire;
    WidgetsBinding.instance.addObserver(this);
    _background = WidgetsBinding.instance.lifecycleState == AppLifecycleState.paused;
    frame();
    if (limit != null) _arm();
  }

  void frame() {
    _last = _ms;
    _deadline = _last + (limit?.inMilliseconds ?? 0);
  }

  // One outstanding timer. Frames move the deadline without allocating timers.
  void _arm() {
    _timer = Timer(Duration(milliseconds: _deadline - _ms), () {
      if (_ms < _deadline) {
        _arm();
      } else {
        _expire?.call();
      }
    });
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _background = state == AppLifecycleState.paused || state == AppLifecycleState.hidden;
    if (state == AppLifecycleState.resumed && limit != null) {
      _deadline = _ms + limit!.inMilliseconds;
    }
  }

  void retire({String? cause}) {
    if (_expire == null) return;
    _timer?.cancel();
    _expire = null;
    WidgetsBinding.instance.removeObserver(this);
    if (cause == null) return;
    _closed = _ms;
    _drop = 'v=1;g=${limit == null ? 0 : 1};c=$cause;q=${_bounded(_closed - _last)};b=${_background ? 1 : 0}';
  }
}
