// Schedule transport of sealed mobile Standard batch WALs. The existing
// journal and WAL index retain custody of the files across a restart.
import 'dart:async';

import 'package:omi/services/experiments/locked_park_v2.dart';
import 'package:omi/services/wals/wal.dart';

enum MobileBatchHoldState {
  background('bg300', Duration(seconds: 300)),
  foregroundPreview('fg_preview300', Duration(seconds: 300)),
  foreground('fg60', Duration(seconds: 60));

  const MobileBatchHoldState(this.header, this.limit);
  final String header;
  final Duration limit;
}

typedef MobileBatchRelease = ({MobileBatchHoldState state, int releasedAtMs, int? overlapAtMs});

/// A fresh process has no holds, so journal recovery can upload immediately.
class MobileBatchUploadHold {
  MobileBatchUploadHold({
    required this.enabled,
    this.silenceEnabled,
    this.rememberArm,
    required void Function() wake,
    DateTime Function()? now,
    Future<void> Function()? refreshFlags,
    bool Function()? transferInFlight,
    bool foreground = true,
  })  : _wake = wake,
        _now = now ?? DateTime.now,
        _refreshFlags = refreshFlags,
        _transferInFlight = transferInFlight,
        _foreground = foreground;

  static const _flagTick = Duration(seconds: 15);
  static const _flagRefreshInterval = Duration(seconds: 60);

  // Include VAD hangover and publication time. Leave 5s for background admission.
  Duration get _quietWindow => _foreground ? const Duration(seconds: 15) : const Duration(seconds: 25);
  final bool? Function()? silenceEnabled;
  final Future<void> Function(String, bool)? rememberArm;
  final bool Function() enabled;
  final void Function() _wake;
  final DateTime Function() _now;
  final Future<void> Function()? _refreshFlags;
  final bool Function()? _transferInFlight;
  final _pending = <String, _HeldWal>{};
  var _released = Expando<MobileBatchRelease>();
  bool _foreground;
  bool _preview = false;
  bool _disposed = false;
  Timer? _timer;
  DateTime? _lastFlagRefresh;

  MobileBatchHoldState get _state => !_foreground
      ? MobileBatchHoldState.background
      : _preview
          ? MobileBatchHoldState.foregroundPreview
          : MobileBatchHoldState.foreground;

  void sealed(Wal wal) {
    if (_disposed || !enabled() || wal.recordingSessionId?.isNotEmpty != true) return;
    final sealedAt = _now();
    // Keep the timestamp through process eviction. The stored hint never
    // reinstates a hold when the WAL index is loaded.
    wal.mobileBatchHold = (sealedAtMs: sealedAt.millisecondsSinceEpoch, state: _state.header);
    final arm = silenceEnabled?.call();
    _pending[wal.id] = _HeldWal(wal, sealedAt, arm);
    final path = wal.filePath;
    if (path != null && arm != null) unawaited(rememberArm?.call(path, arm));
  }

  /// False means this seal uses its original immediate upload wake.
  bool published(Wal wal) {
    final pending = _pending[wal.id];
    if (pending != null) {
      pending.published = true;
      tick();
      return true;
    }
    final release = _released[wal];
    if (release == null) return false;
    if (_transferInFlight?.call() == true) {
      _released[wal] = (
        state: release.state,
        releasedAtMs: release.releasedAtMs,
        overlapAtMs: _now().millisecondsSinceEpoch,
      );
    }
    // A foreground or end signal arrived while the index write was in flight.
    _wake();
    return true;
  }

  /// A publication failure or an explicit single-file upload ends this hold.
  void forget(Wal wal) {
    if (_pending.remove(wal.id) != null) tick();
  }

  bool isHeld(Wal wal) => _pending.containsKey(wal.id);

  String label(Wal wal) {
    if (!enabled()) return 'none';
    if (_pending.containsKey(wal.id)) return _state.header;
    return _released[wal]?.state.header ?? indexedLabel(wal);
  }

  MobileBatchRelease? releaseFor(Wal wal) => _released[wal];

  static String indexedLabel(Wal wal) {
    final state = wal.mobileBatchHold?.state;
    return state != null && MobileBatchHoldState.values.any((value) => value.header == state) ? state : 'none';
  }

  static int? oldestSealedAtMs(Iterable<Wal> files) {
    int? oldest;
    for (final wal in files) {
      final sealedAtMs = wal.mobileBatchHold?.sealedAtMs;
      if (sealedAtMs != null && (oldest == null || sealedAtMs < oldest)) oldest = sealedAtMs;
    }
    return oldest;
  }

  void setForeground(bool foreground) {
    if (_foreground == foreground) return;
    final previous = _state;
    _foreground = foreground;
    if (foreground) _release(_pending.values.toList(), previous);
    tick();
  }

  void setPreview(bool running) {
    if (_preview == running) return;
    _preview = running;
    tick();
  }

  /// The VAD seal registers synchronously, before publication. Keep the
  /// deadline on those files only, including any awaiting the durable index.
  void silenceChanged(String recordingSessionId, DateTime? lastSpeech) {
    if (_pending.isEmpty || (lastSpeech != null && silenceEnabled?.call() != true)) return;
    var changed = false;
    for (final entry in _pending.values) {
      if (entry.wal.recordingSessionId != recordingSessionId || entry.lastSpeech == lastSpeech) continue;
      entry.lastSpeech = lastSpeech;
      changed = true;
    }
    if (changed) tick();
  }

  void captureEnded(String recordingSessionId) {
    _release(_pending.values.where((entry) => entry.wal.recordingSessionId == recordingSessionId).toList(), _state);
    tick();
  }

  void _release(List<_HeldWal> entries, MobileBatchHoldState state) {
    if (entries.isEmpty) return;
    final releasedAtMs = _now().millisecondsSinceEpoch;
    final overlaps = _transferInFlight?.call() == true;
    var readyToUpload = false;
    for (final entry in entries) {
      _pending.remove(entry.wal.id);
      _released[entry.wal] = (
        state: state,
        releasedAtMs: releasedAtMs,
        overlapAtMs: overlaps && entry.published ? releasedAtMs : null,
      );
      readyToUpload |= entry.published;
    }
    if (readyToUpload) _wake();
  }

  void tick() {
    _timer?.cancel();
    _timer = null;
    if (_pending.isEmpty) return;
    final state = _state;
    if (!enabled()) {
      _release(_pending.values.toList(), state);
      return;
    }
    final now = _now();
    final groups = <(String, bool?), List<_HeldWal>>{};
    for (final entry in _pending.values) {
      if (entry.published) groups.putIfAbsent((entry.wal.recordingSessionId!, entry.arm), () => []).add(entry);
    }
    final shorten = silenceEnabled?.call() == true;
    // In the background wake only at an actual release, and never fetch flags: the hold cap bounds the
    // wait, and the return to the foreground releases every file. More seals and silence changes call
    // tick themselves.
    final refreshFlags = _foreground ? _refreshFlags : null;
    final last = _lastFlagRefresh;
    final due = last == null ? Duration.zero : _flagRefreshInterval - now.difference(last);
    var nextTick = _flagTick;
    if (!_foreground && LockedParkV2.enabled) nextTick = state.limit;
    for (final group in groups.values) {
      var remaining = state.limit;
      var audioMicros = 0;
      for (final entry in group) {
        audioMicros += entry.wal.totalFrames * Duration.microsecondsPerSecond ~/ entry.wal.codec.getFramesPerSecond();
        final speech = entry.lastSpeech;
        if (entry.arm == true && shorten && speech != null) {
          final quietAge = now.difference(speech);
          final untilQuiet = quietAge.isNegative ? Duration.zero : _quietWindow - quietAge;
          if (untilQuiet < remaining) remaining = untilQuiet;
        }
        final age = now.difference(entry.sealedAt);
        final untilDue = age.isNegative ? Duration.zero : state.limit - age;
        if (untilDue < remaining) remaining = untilDue;
      }
      if (audioMicros >= state.limit.inMicroseconds || remaining <= Duration.zero) {
        _release(group, state);
      } else if (remaining < nextTick) {
        nextTick = remaining;
      }
    }
    if (_pending.isEmpty) return;
    _timer = Timer(nextTick, tick);
    if (refreshFlags != null && due <= Duration.zero) {
      _lastFlagRefresh = now;
      unawaited(refreshFlags().then((_) => tick()));
    }
  }

  void clear() {
    _timer?.cancel();
    _timer = null;
    _pending.clear();
    _released = Expando<MobileBatchRelease>();
    _lastFlagRefresh = null;
  }

  /// A buffer may still seal and publish its last file during provider teardown.
  void dispose() {
    _disposed = true;
    clear();
  }
}

class _HeldWal {
  _HeldWal(this.wal, this.sealedAt, this.arm);
  final bool? arm;
  final Wal wal;
  final DateTime sealedAt;
  DateTime? lastSpeech;
  bool published = false;
}
