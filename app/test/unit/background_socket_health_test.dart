import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/capture/background_socket_health.dart';

void main() {
  test('reports connected and disconnected exposure and a completed gap', () {
    var now = 0;
    final meter = BackgroundSocketHealth(nowMs: () => now);
    meter.frame('a', 'capture', background: true, connected: true);
    now = 400;
    meter.frame('a', 'capture', background: true, connected: true);
    now = 600;
    meter.closed('a', 'capture', background: true);
    now = 700;
    meter.frame('a', 'capture', background: true, connected: false);
    now = 1000;
    meter.frame('a', 'capture', background: true, connected: false);
    now = 3000;
    meter.frame('a', 'capture', background: true, connected: false);
    now = 3100;
    expect(meter.reconnected('a', 'capture'), {
      'type': 'background_socket_health',
      'connected_ms': 400,
      'disconnected_ms': 300,
      'gap_ms': 2500,
    });
    expect(meter.reconnected('a', 'capture'), isNull);
  });

  test('drops stale observations when the owner or recording changes', () {
    final meter = BackgroundSocketHealth(nowMs: () => 0);
    meter.closed('a', 'recording', background: true);
    expect(meter.reconnected('b', 'recording'), isNull);
    meter.closed('b', 'recording', background: true);
    expect(meter.reconnected('b', 'other'), isNull);
  });
}
