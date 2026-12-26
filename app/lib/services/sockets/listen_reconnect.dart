// Measure phone Listen drops without driving the socket lifecycle.
// Carry one report through retries until the next successful upgrade.
import 'package:flutter/widgets.dart';

import 'package:omi/services/connectivity_service.dart';

/// Only reuse a pending drop when we know it's the same recording.
class ListenReconnectPool {
  (String, String?)? _recording;
  ListenReconnect? _report;

  ListenReconnect forRecording(String owner, String? id) {
    final key = (owner, id);
    if (owner.isEmpty || id == null || id.isEmpty || key != _recording) {
      _recording = key;
      _report = ListenReconnect();
    }
    return _report!;
  }
}

/// Passive measurements only. No recording key goes into the report.
class ListenReconnect {
  ListenReconnect({this.now, this.network});

  final int Function()? now;
  final ConnectivityService? network;
  ConnectivityService get _network => network ?? ConnectivityService();
  final _clock = Stopwatch()..start();
  int get _ms => now?.call() ?? _clock.elapsedMilliseconds;
  int? _last, _audio;
  int _start = 0, _dial = 0, _closed = 0, _failed = 0, _failedDial = 0;
  String? _openedOn, _drop;

  String get _interface => switch (_network.observedInterface) {
        'wifi' => 'wifi',
        'cellular' => 'cellular',
        'offline' => 'none',
        'unknown' => 'unknown',
        _ => 'other',
      };

  void begin() => _start = _ms;

  // Failed dials are already included in w. The current dial hasn't happened yet.
  String _bounded(int? ms) => ms == null ? 'unknown' : ms.clamp(0, 3600000).toString();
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

  void connected() {
    _drop = null;
    _failed = _failedDial = 0;
    _openedOn = _interface;
    _last = _audio = null;
  }

  void frame() => _last = _ms;
  void audio() => _audio = _ms;

  void retire({String cause = 'local'}) {
    if (_openedOn == null) return;
    _closed = _ms;
    String age(int? at) => _bounded(at == null ? null : _closed - at);
    final background = switch (WidgetsBinding.instance.lifecycleState) {
      AppLifecycleState.paused || AppLifecycleState.hidden => '1',
      null => 'unknown',
      _ => '0',
    };
    _drop = 'v=1;c=$cause;q=${age(_last)};a=${age(_audio)};i=$_openedOn>$_interface;'
        'h=${_bounded(_network.interfaceChangeAgeMs)};b=$background';
    _openedOn = null;
  }
}
