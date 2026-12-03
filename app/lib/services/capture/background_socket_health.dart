/// In-memory exposure for a single Flutter pendant capture. A long gap
/// between audio callbacks is not evidence of ongoing capture.
class BackgroundSocketHealth {
  BackgroundSocketHealth({int Function()? nowMs}) : _nowMs = nowMs ?? (() => _uptime.elapsedMilliseconds);

  static final Stopwatch _uptime = Stopwatch()..start();
  final int Function() _nowMs;
  String? _recordingId;
  String? _owner;
  int? _lastFrame;
  int? _gapStart;
  int? _lastReport;
  int _connectedMs = 0;
  int _disconnectedMs = 0;

  void _bind(String owner, String recordingId) {
    if (_owner == owner && _recordingId == recordingId) return;
    _owner = owner;
    _recordingId = recordingId;
    _lastFrame = _gapStart = _lastReport = null;
    _connectedMs = _disconnectedMs = 0;
  }

  Map<String, Object>? frame(String owner, String recordingId, {required bool background, required bool connected}) {
    _bind(owner, recordingId);
    final now = _nowMs();
    final last = _lastFrame;
    _lastFrame = background ? now : null;
    if (background && last != null && now - last <= 1000) {
      if (connected) {
        _connectedMs += now - last;
      } else {
        _disconnectedMs += now - last;
      }
    }
    if (!background || !connected || now - (_lastReport ??= now) < 60000) return null;
    return _report(now);
  }

  void closed(String owner, String recordingId, {required bool background}) {
    _bind(owner, recordingId);
    _lastFrame = null;
    if (background) _gapStart ??= _nowMs();
  }

  Map<String, Object>? reconnected(String owner, String recordingId) {
    _bind(owner, recordingId);
    final start = _gapStart;
    _gapStart = null;
    _lastFrame = null;
    if (start == null) return null;
    final now = _nowMs();
    return _report(now, gapMs: now - start);
  }

  Map<String, Object>? _report(int now, {int? gapMs}) {
    _lastReport = now;
    if (_connectedMs + _disconnectedMs == 0 && gapMs == null) return null;
    final payload = <String, Object>{
      'type': 'background_socket_health',
      'connected_ms': _connectedMs.clamp(0, 14400000),
      'disconnected_ms': _disconnectedMs.clamp(0, 14400000),
      if (gapMs != null) 'gap_ms': gapMs.clamp(0, 14400000),
    };
    _connectedMs = _disconnectedMs = 0;
    return payload;
  }
}
