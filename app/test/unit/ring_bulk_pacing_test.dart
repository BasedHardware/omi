import 'dart:math' as math;

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/wals/ring_bulk_pacing.dart';

void main() {
  final now = DateTime.utc(2026);
  const maximum = 2700;
  late RingBulkPacing pacing;
  setUp(() => pacing = RingBulkPacing());

  void finish(int received, {bool confirmed = true, bool gap = false}) => pacing.finish(
        now: now,
        requested: pacing.window(maximum),
        received: received,
        confirmed: confirmed,
        liveGap: gap,
        maximum: maximum,
      );

  for (var seconds = 1; seconds <= 5; seconds++) {
    test('$seconds second links can finish a retry even when partial data gets no credit', () {
      var credited = 0;
      for (var epoch = 0; epoch < 8; epoch++) {
        expect(pacing.beforeRead(epoch, now), Duration.zero);
        final wanted = pacing.window(maximum);
        final delivered = math.min(wanted, seconds * 32);
        if (delivered == wanted) credited += delivered;
        finish(delivered, confirmed: delivered == wanted);
      }
      expect(credited, greaterThanOrEqualTo(32));
    });
  }

  test('silent stalls back off, cap, then return to full speed after confirmed progress', () {
    expect(pacing.beforeRead(1, now), Duration.zero);
    for (final ms in [200, 400, 800, 1600, 3200, 3200]) {
      finish(0, confirmed: false);
      expect(pacing.beforeRead(1, now), Duration(milliseconds: ms));
    }
    expect(pacing.window(maximum), 8);
    for (var i = 0; i < 10; i++) {
      finish(pacing.window(maximum));
      expect(pacing.beforeRead(1, now), Duration.zero);
    }
    expect(pacing.window(maximum), maximum);
  });

  test('a live gap during a clipped one-record hole paces the configured window', () {
    pacing.beforeRead(1, now);
    pacing.finish(now: now, requested: 1, received: 1, confirmed: true, liveGap: true, maximum: maximum);
    expect(pacing.beforeRead(1, now), const Duration(milliseconds: 200));
    expect(pacing.window(maximum), 32);
  });

  test('partial data, missing reclaim ACK and a live gap pace the same link', () {
    pacing.beforeRead(1, now);
    finish(20, confirmed: false);
    expect(pacing.window(maximum), 10);
    expect(pacing.beforeRead(1, now), const Duration(milliseconds: 100));
    finish(10, confirmed: false);
    expect(pacing.beforeRead(1, now), const Duration(milliseconds: 200));
    finish(5, gap: true);
    expect(pacing.window(maximum), 2);
    expect(pacing.beforeRead(1, now), const Duration(milliseconds: 200));
    finish(2);
    expect(pacing.beforeRead(1, now), Duration.zero);
    expect(pacing.window(maximum), 4);
  });
}
