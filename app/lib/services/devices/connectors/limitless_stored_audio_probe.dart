// Tells a pendant whose sound stopped reaching the phone from a pendant in a quiet room.
// The Limitless writes the sound it hears to its own flash while it streams, so flash that
// fills at the rate of sound while no live frame arrives is sound the phone is not getting.
// A quiet or muted pendant only adds the odd firmware log page and never reaches that rate.

import 'dart:async';

/// Watches the pendant's flash pointers for as long as one capture owns one link.
///
/// It only reads the pendant's status and asks for the live stream again. It never drains,
/// acknowledges, resets or disconnects, so sound stored on the pendant stays there.
class LimitlessStoredAudioProbe {
  LimitlessStoredAudioProbe({
    required this.interval,
    required this.isCurrent,
    required this.readStatus,
    required this.reactivate,
    required this.onAudioMissing,
    DateTime Function()? now,
  }) : _now = now ?? DateTime.now {
    _arm();
  }

  /// One page holds about 1.4 s of sound, so constant sound writes about 43 pages a minute.
  /// Idle firmware writes about 4 a minute, all logs (issue #5733).
  static const int soundPagesPerMinute = 20;

  /// Two sounding stretches: the first asks for the stream again, the second proves it did not help.
  static const int stretchesToDeclare = 2;

  final Duration interval;
  final bool Function() isCurrent;
  final Future<Map<String, int>?> Function() readStatus;
  final Future<void> Function() reactivate;

  /// True once sound is known not to arrive, false on the next live frame or when the watch ends.
  final void Function(bool missing) onAudioMissing;

  /// Wall clock, not a stopwatch: iOS freezes the app between Bluetooth wakes, and a page rate
  /// needs the time the pendant had, not the time the app ran.
  final DateTime Function() _now;

  Timer? _timer;
  bool _heardFrame = false;
  bool _closed = false;
  bool _missing = false;
  int _soundingStretches = 0;
  ({int newestPage, DateTime at})? _baseline;

  void observeFrame() {
    if (_closed) return;
    _heardFrame = true;
    _setMissing(false);
  }

  void close() {
    if (_closed) return;
    _closed = true;
    _timer?.cancel();
    _setMissing(false);
  }

  void _arm() => _timer = Timer(interval, () => unawaited(_probe()));

  Future<void> _probe() async {
    try {
      if (!isCurrent()) return close();
      if (!_heardFrame) await _compare();
    } catch (_) {
      // An unanswered status says nothing about sound. The link layer owns a dead link.
    }
    if (_heardFrame) {
      _heardFrame = false;
      _baseline = null;
      _soundingStretches = 0;
    }
    if (!_closed) _arm();
  }

  Future<void> _compare() async {
    final newestPage = (await readStatus())?['newest_flash_page'];
    // A frame can land while the status is on its way: then sound does arrive.
    if (newestPage == null || _closed || _heardFrame || !isCurrent()) return;
    final at = _now();
    final baseline = _baseline;
    _baseline = (newestPage: newestPage, at: at);
    if (baseline == null) return;
    final elapsed = at.difference(baseline.at);
    final pages = newestPage - baseline.newestPage;
    if (elapsed < interval ~/ 2 || pages < soundPagesPerMinute) return;
    if (pages * Duration.millisecondsPerMinute < soundPagesPerMinute * elapsed.inMilliseconds) return;
    if (++_soundingStretches >= stretchesToDeclare) _setMissing(true);
    await reactivate();
  }

  void _setMissing(bool missing) {
    if (_missing == missing) return;
    _missing = missing;
    onAudioMissing(missing);
  }
}
