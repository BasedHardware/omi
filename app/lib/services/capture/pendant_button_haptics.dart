// Owns pendant button haptic feedback patterns and bounded BLE write retries.
//
// Constraint: button haptics are best-effort confirmation and must never block
// capture transitions, outlive disposal/device switches, or let a stale retry
// fire after a newer button gesture. Timers are acquired through CaptureScheduling
// (CaptureLifetime in production) so disposal cancels every pending retry. CV1 maps
// level 1 -> 100 ms, 2 -> 300 ms, 3 -> 500 ms (omi/firmware/omi/src/haptic.c), so
// repeated short pulses need a gap longer than 100 ms to remain perceptibly distinct.
import 'dart:async';

import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/utils/logger.dart';

/// Short confirmation buzz (100 ms on CV1 firmware).
const int pendantHapticShortLevel = 1;

/// Medium confirmation buzz (300 ms on CV1 firmware).
const int pendantHapticMediumLevel = 2;

/// Start-to-start spacing between two 100 ms pulses (100 ms buzz + 120 ms off-gap).
/// Firmware cancels its off-timer on re-trigger, so gaps <= 100 ms fuse into one buzz.
const Duration pendantHapticShortPulseGap = Duration(milliseconds: 220);

/// Bounded backoff delays for transient BLE GATT write failures during audio streaming.
const List<Duration> pendantHapticRetryDelays = <Duration>[
  Duration(milliseconds: 60),
  Duration(milliseconds: 120),
];

/// Serializes and retries pendant button haptics with generation-fenced cancellation.
class PendantButtonHaptics {
  PendantButtonHaptics({
    CaptureScheduling? scheduling,
    Future<void> Function(Duration)? delay,
  })  : _scheduling = scheduling,
        _delay = delay;

  final CaptureScheduling? _scheduling;
  final Future<void> Function(Duration)? _delay;
  int _generation = 0;
  bool _disposed = false;
  Timer? _activeTimer;
  Completer<void>? _activeWaiter;

  /// Sends a single haptic pulse, retrying transient BLE failures while this gesture is current.
  Future<bool> playPulse({
    required Future<bool> Function(int level) write,
    required int level,
    bool Function()? shouldContinue,
  }) async {
    if (_disposed) return false;
    final generation = ++_generation;
    _cancelPendingWait();
    return _sendWithRetry(
      write: write,
      level: level,
      generation: generation,
      shouldContinue: shouldContinue ?? _alwaysContinue,
    );
  }

  /// Sends two distinct short pulses (100 ms on, 120 ms off, 100 ms on) for failure feedback.
  Future<bool> playFailureDoublePulse({
    required Future<bool> Function(int level) write,
    bool Function()? shouldContinue,
  }) async {
    if (_disposed) return false;
    final generation = ++_generation;
    _cancelPendingWait();
    final keepGoing = shouldContinue ?? _alwaysContinue;
    final first = await _sendWithRetry(
      write: write,
      level: pendantHapticShortLevel,
      generation: generation,
      shouldContinue: keepGoing,
    );
    if (!first) return false;
    if (!await _wait(pendantHapticShortPulseGap, generation, keepGoing)) return false;
    return _sendWithRetry(
      write: write,
      level: pendantHapticShortLevel,
      generation: generation,
      shouldContinue: keepGoing,
    );
  }

  void dispose() {
    _disposed = true;
    _generation++;
    _cancelPendingWait();
  }

  Future<bool> _sendWithRetry({
    required Future<bool> Function(int level) write,
    required int level,
    required int generation,
    required bool Function() shouldContinue,
  }) async {
    final maxAttempts = 1 + pendantHapticRetryDelays.length;
    for (var attempt = 0; attempt < maxAttempts; attempt++) {
      if (!_isCurrent(generation, shouldContinue)) return false;
      var sent = false;
      try {
        sent = await write(level);
      } catch (error) {
        Logger.warning('Pendant haptic write failed (level $level, attempt ${attempt + 1}/$maxAttempts): $error');
      }
      if (sent) return true;
      if (attempt < pendantHapticRetryDelays.length) {
        if (!await _wait(pendantHapticRetryDelays[attempt], generation, shouldContinue)) {
          return false;
        }
      }
    }
    Logger.warning('Pendant haptic level $level dropped after $maxAttempts attempts');
    return false;
  }

  bool _isCurrent(int generation, bool Function() shouldContinue) =>
      !_disposed && generation == _generation && shouldContinue();

  Future<bool> _wait(Duration duration, int generation, bool Function() shouldContinue) async {
    if (!_isCurrent(generation, shouldContinue)) return false;
    final customDelay = _delay;
    if (customDelay != null) {
      await customDelay(duration);
      return _isCurrent(generation, shouldContinue);
    }
    final scheduling = _scheduling;
    if (scheduling == null) return false;
    _cancelPendingWait();
    final completer = Completer<void>();
    _activeWaiter = completer;
    _activeTimer = scheduling.once(duration, () {
      if (identical(_activeWaiter, completer)) {
        _activeTimer = null;
        _activeWaiter = null;
      }
      if (!completer.isCompleted) completer.complete();
    });
    await completer.future;
    return _isCurrent(generation, shouldContinue);
  }

  void _cancelPendingWait() {
    _activeTimer?.cancel();
    _activeTimer = null;
    final waiter = _activeWaiter;
    _activeWaiter = null;
    if (waiter != null && !waiter.isCompleted) waiter.complete();
  }

  static bool _alwaysContinue() => true;
}
