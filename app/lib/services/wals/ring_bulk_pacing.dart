import 'dart:math' as math;

/// Adapts bulk windows without delaying the first read on a new link.
/// Only controls READ admission. Never supplies a cursor or a custody proof.
class RingBulkPacing {
  int _failures = 0;
  int? _limit;
  DateTime? _resume;
  Object? _link;

  int window(int maximum) => math.min(maximum, _limit ?? maximum);

  /// Carry a smaller window across reconnects, never a delay.
  Duration beforeRead(Object link, DateTime now) {
    if (_link != link) {
      _link = link;
      _resume = null;
    }
    final wait = _resume?.difference(now);
    _resume = null;
    return wait != null && wait > Duration.zero ? wait : Duration.zero;
  }

  void finish({
    required DateTime now,
    required int requested,
    required int received,
    required bool confirmed,
    required bool liveGap,
    required int maximum,
  }) {
    if (!confirmed || received < requested) {
      _failures = math.min(5, _failures + 1);
      // Aim to finish before the next dropout. A silent read gives no
      // throughput estimate, so probe with a short burst.
      _limit = (received ~/ 2).clamp(1, 32);
      if (received == 0) _limit = 8;
      _resume = now.add(Duration(milliseconds: (received == 0 ? 200 : 100) << (_failures - 1)));
    } else if (liveGap) {
      // The last hole may have clipped requested to a single record.
      _limit = math.min(32, math.max(1, window(maximum) ~/ 2));
      _resume = now.add(const Duration(milliseconds: 200));
    } else {
      _failures = 0;
      if (_limit != null) {
        final next = _limit! * 2;
        _limit = next >= maximum ? null : next;
      }
    }
  }
}
