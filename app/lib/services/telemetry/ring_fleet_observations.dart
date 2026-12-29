import 'package:omi/services/devices/connectors/device_connection.dart';

/// Owns passive fleet measurements for one active ring connection.
/// Uses the existing INFO and reader events without issuing BLE commands.
class RingFleetObservations {
  RingFleetObservations({int Function()? monotonicMicros})
      : _now = monotonicMicros ??
            (() {
              final clock = Stopwatch()..start();
              return () => clock.elapsedMicroseconds;
            })();

  final int Function() _now;
  static const _freshMicros = 2 * Duration.microsecondsPerMinute;
  int? _windowStart;
  ({RingInfo info, int time, int readMicros, int foregroundMicros})? _previous;
  int _unreadMicros = 0;
  int _readerMicros = 0;
  int _drainMicros = 0;
  int _drained = 0;
  int _fgDrainMicros = 0;
  int _fgDrained = 0;
  int _readingTotal = 0;
  int _foregroundTotal = 0;
  int? _readerStart;
  int? _foregroundStart;
  bool? _droppedIncreased;
  bool _full = false;
  final Map<String, int> _passes = {};

  void readerChanged(bool running) {
    final start = _readerStart;
    if (running && start == null) {
      _readerStart = _now();
    } else if (!running && start != null) {
      _readingTotal += _now() - start;
      _readerStart = null;
    }
  }

  void foregroundBacklogChanged(bool present) {
    final start = _foregroundStart;
    if (present && start == null) {
      _foregroundStart = _now();
    } else if (!present && start != null) {
      _foregroundTotal += _now() - start;
      _foregroundStart = null;
    }
  }

  void observe(RingInfo info) {
    if (info.capacityPackets <= 0 || info.unreadPackets < 0 || info.unreadPackets > info.capacityPackets) return;
    final now = _now();
    final windowStart = _windowStart ??= now;
    if (now - windowStart >= Duration.microsecondsPerHour) {
      _clearWindow();
      _windowStart = now;
      _previous = null;
    }
    final readMicros = _readingTotal + (now - (_readerStart ?? now));
    final foregroundMicros = _foregroundTotal + (now - (_foregroundStart ?? now));
    final last = _previous;
    _previous = (
      info: info,
      time: now,
      readMicros: readMicros,
      foregroundMicros: foregroundMicros,
    );
    _full |= info.unreadPackets == info.capacityPackets;
    if (last == null) return;
    final elapsed = now - last.time;
    final old = last.info;
    if (info.ringId != old.ringId ||
        info.capacityPackets != old.capacityPackets ||
        info.readSeq < old.readSeq ||
        info.writeSeq < old.writeSeq ||
        info.droppedPackets < old.droppedPackets) {
      _clearWindow();
      _full = info.unreadPackets == info.capacityPackets;
      return;
    }
    if (elapsed <= 0 || elapsed > _freshMicros || old.unreadPackets == 0) return;
    _unreadMicros += elapsed;
    _readerMicros += readMicros - last.readMicros;

    // A monotonic pointer alone cannot identify the ring across a reset.
    if (info.ringId == null || info.ringId == 0) return;
    final dropped = info.droppedPackets - old.droppedPackets;
    final net = old.unreadPackets - info.unreadPackets - dropped;
    _droppedIncreased = (_droppedIncreased ?? false) || dropped > 0;
    _drainMicros += elapsed;
    _drained += net;
    if (foregroundMicros - last.foregroundMicros == elapsed) {
      _fgDrainMicros += elapsed;
      _fgDrained += net;
    }
  }

  void pass(String outcome) {
    _passes.update(
      outcome,
      (count) => count < 10000 ? count + 1 : count,
      ifAbsent: () => 1,
    );
  }

  ({RingInfo info, Map<String, Object> values})? take() {
    final last = _previous;
    if (last == null || _now() - last.time > _freshMicros) {
      _clearWindow();
      _previous = null;
      return null;
    }
    final info = last.info;
    final values = <String, Object>{
      'fill_ratio': info.unreadPackets / info.capacityPackets,
      'full_observed': _full || info.unreadPackets == info.capacityPackets ? 1 : 0,
      if (_droppedIncreased != null) 'dropped_increased': _droppedIncreased! ? 1 : 0,
      if (_unreadMicros > 0) 'read_share_ratio': _readerMicros / _unreadMicros,
      if (_drainMicros > 0) 'net_drain_packets_per_second': _drained * Duration.microsecondsPerSecond / _drainMicros,
      if (_fgDrainMicros > 0)
        'fg_backlog_drain_packets_per_second': _fgDrained * Duration.microsecondsPerSecond / _fgDrainMicros,
      if (_passes.isNotEmpty) 'passes': Map<String, int>.of(_passes),
    };
    _clearWindow();
    return (info: info, values: values);
  }

  void _clearWindow() {
    _windowStart = null;
    _unreadMicros = _readerMicros = _drainMicros = _drained = _fgDrainMicros = _fgDrained = 0;
    _droppedIncreased = null;
    _full = false;
    _passes.clear();
  }
}
