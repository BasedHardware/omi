// Reliability experiment `locked_uplink_park`: while the phone is locked with a live Omi pendant,
// close the live transcription socket and upload the safety WAL in bursts, so the Wi-Fi / cellular
// radio can sleep between them instead of holding a socket open for every 20 ms packet.
//
// INV-CAP-1: the BLE subscription stays live. The native writer may take custody after a durable
// Dart cut. Rejection leaves the existing WAL and burst timer in charge. Controller effects live in
// capture_uplink_policy.dart; this file is the pure decision and its timers.
import 'dart:async';
import 'dart:collection';

import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/logger.dart';

/// What the controller reports for one park decision. Every field is read fresh.
class LockedUplinkParkInputs {
  const LockedUplinkParkInputs({
    required this.experimentEnabled,
    required this.transcriptVisible,
    required this.pendantLive,
    required this.omiDevice,
    required this.opusCodec,
    required this.walSupported,
    required this.pendantRingCustody,
    required this.lastFrameAccepted,
    required this.retentionRisk,
    required this.storageBackpressure,
    required this.voiceCommand,
    required this.onboarding,
    required this.customStt,
    required this.callActive,
    required this.batchMode,
    required this.keepAudioLocal,
    required this.endPending,
    required this.autoSyncOn,
  });

  final bool experimentEnabled;
  final bool transcriptVisible;

  /// Committed and staged phase pendantLive, not muted, recording state deviceRecord.
  final bool pendantLive;
  final bool omiDevice;
  final bool opusCodec;
  final bool walSupported;

  /// Pendant flash ring retains live frames until the app writes to disk and sends ADVANCE.
  final bool pendantRingCustody;
  final bool lastFrameAccepted;
  final bool retentionRisk;
  final bool storageBackpressure;
  final bool voiceCommand;
  final bool onboarding;
  final bool customStt;
  final bool callActive;
  final bool batchMode;
  final bool keepAudioLocal;
  final bool endPending;

  /// Settings > Offline recordings > auto-sync. Parking defers the uplink to the WAL upload, so a user
  /// who turned that upload off would see nothing until they tapped sync: never park for them.
  final bool autoSyncOn;
}

/// The first reason the uplink may not park (or must unpark), in check order.
enum LockedUplinkParkBlocker {
  experimentOff,
  appInFront,
  debounce,
  transcriptVisible,
  notPendantLive,
  notOmi,
  notOpus,
  walUnsupported,
  noDurableCustody,
  walRefused,
  retentionRisk,
  storageBackpressure,
  voiceCommand,
  onboarding,
  customStt,
  call,
  batchMode,
  keepAudioLocal,
  endPending,
  autoSyncOff,
}

/// End/button unparks already offer the sealed tail for upload. Avoid queueing
/// a full backlog drain ahead of that latency-sensitive tail.
bool shouldResumeParkedUplinkBacklog(String reason) => reason != 'end' && reason != 'button';

/// The pure park rule, apart from the app lifecycle and its debounce. Null means park.
LockedUplinkParkBlocker? lockedUplinkParkBlocker(LockedUplinkParkInputs i) {
  if (!i.experimentEnabled) return LockedUplinkParkBlocker.experimentOff;
  if (i.transcriptVisible) return LockedUplinkParkBlocker.transcriptVisible;
  if (!i.pendantLive) return LockedUplinkParkBlocker.notPendantLive;
  if (!i.omiDevice) return LockedUplinkParkBlocker.notOmi;
  if (!i.opusCodec) return LockedUplinkParkBlocker.notOpus;
  if (!i.walSupported) return LockedUplinkParkBlocker.walUnsupported;
  if (!i.pendantRingCustody) return LockedUplinkParkBlocker.noDurableCustody;
  if (!i.lastFrameAccepted) return LockedUplinkParkBlocker.walRefused;
  if (i.retentionRisk) return LockedUplinkParkBlocker.retentionRisk;
  if (i.storageBackpressure) return LockedUplinkParkBlocker.storageBackpressure;
  if (i.voiceCommand) return LockedUplinkParkBlocker.voiceCommand;
  if (i.onboarding) return LockedUplinkParkBlocker.onboarding;
  if (i.customStt) return LockedUplinkParkBlocker.customStt;
  if (i.callActive) return LockedUplinkParkBlocker.call;
  if (i.batchMode) return LockedUplinkParkBlocker.batchMode;
  if (i.keepAudioLocal) return LockedUplinkParkBlocker.keepAudioLocal;
  if (i.endPending) return LockedUplinkParkBlocker.endPending;
  if (!i.autoSyncOn) return LockedUplinkParkBlocker.autoSyncOff;
  return null;
}

/// Park state, the 30 s background debounce and the 150 s burst timer.
class LockedUplinkPark {
  LockedUplinkPark({
    required CaptureScheduling scheduling,
    required DateTime Function() now,
    required LockedUplinkParkInputs Function() inputs,
    required void Function() onPark,
    required void Function(String reason) onUnpark,
    required Future<void> Function() sealAndFlush,
    required this.wake,
    void Function(LockedUplinkParkInterval)? emitInterval,
    this.burstWake,
    this.enterNative,
    this.exitNative,
    this.nativeDisabled,
  })  : _emitInterval = emitInterval ?? const TypedEvents().emit,
        _scheduling = scheduling,
        _now = now,
        _inputs = inputs,
        _onPark = onPark,
        _onUnpark = onUnpark,
        _sealAndFlush = sealAndFlush;

  static const experiment = 'locked_uplink_park';
  static const debounce = Duration(seconds: 30);
  static const burstInterval = Duration(seconds: 150);

  /// The longest an End waits for the parked tail to be sealed, flushed and offered for upload.
  static const endTailTimeout = Duration(seconds: 10);

  /// Memory ceiling for WAL-refused frames held across an unpark-to-reconnect gap
  /// (~1 hour of 16-32 kbps Opus audio, while preventing jetsam on multi-hour offline outages).
  static const maxRefusedBytes = 16 * 1024 * 1024;

  final CaptureScheduling _scheduling;
  final DateTime Function() _now;
  final LockedUplinkParkInputs Function() _inputs;
  final void Function() _onPark;
  final void Function(String reason) _onUnpark;
  final Future<void> Function() _sealAndFlush;

  /// Offers sealed WALs for upload (production: the transfer coordinator's mobileBatchReady wake).
  Future<void> Function() wake;

  /// Offers the burst window's uploads (production: the coordinator's parkedUplinkBurst wake, which
  /// also drains historical backlog held back while parked). Null bursts through [wake].
  Future<void> Function()? burstWake;

  final Future<bool> Function()? enterNative;
  final Future<void> Function()? exitNative;
  final bool Function()? nativeDisabled;
  Future<bool>? _entry;
  bool _native = false;
  bool get nativeActive => _native;

  final void Function(LockedUplinkParkInterval) _emitInterval;
  late DateTime _parkedAt;
  int _bursts = 0;
  DateTime? _pausedSince;
  bool _parked = false;
  bool _closed = false;
  bool _awaitingReconnect = false;
  Timer? _recheck;
  Timer? _burst;
  Future<void>? _tail;
  final ListQueue<List<int>> _refusedFrames = ListQueue<List<int>>();
  int _refusedBytes = 0;

  bool get parked => _parked;
  bool get hasRefusedFrames => _refusedFrames.isNotEmpty;
  bool get awaitingReconnect => _awaitingReconnect;

  /// Holds a WAL-refused frame while the uplink recovers after leaving the park.
  void holdRefusedFrame(List<int> payload) {
    if (_closed) return;
    final copy = List<int>.of(payload);
    while (_refusedFrames.isNotEmpty && _refusedBytes + copy.length > maxRefusedBytes) {
      _refusedBytes -= _refusedFrames.removeFirst().length;
    }
    _refusedFrames.addLast(copy);
    _refusedBytes += copy.length;
  }

  /// Marks the live socket reconnected and replays any held refused frames in FIFO order.
  void drainRefusedFrames(void Function(List<int>) send) {
    _awaitingReconnect = false;
    if (_refusedFrames.isEmpty) return;
    final pending = _refusedFrames.toList(growable: false);
    _refusedFrames.clear();
    _refusedBytes = 0;
    for (final frame in pending) {
      send(frame);
    }
  }

  void clearRefusedFrames() {
    _awaitingReconnect = false;
    _refusedFrames.clear();
    _refusedBytes = 0;
  }

  /// Why the uplink may not park right now; null means it may.
  LockedUplinkParkBlocker? get blocker {
    final pausedSince = _pausedSince;
    if (pausedSince == null) return LockedUplinkParkBlocker.appInFront;
    if (_refusedFrames.isNotEmpty) return LockedUplinkParkBlocker.walRefused;
    final rule = lockedUplinkParkBlocker(_inputs());
    if (rule == LockedUplinkParkBlocker.experimentOff) return rule;
    if (_now().difference(pausedSince) < debounce) return LockedUplinkParkBlocker.debounce;
    return rule;
  }

  /// AppLifecycleState.paused: the park is considered once the app stays there for [debounce].
  void appPaused() {
    if (_closed || _pausedSince != null) return;
    _pausedSince = _now();
    _armRecheck();
  }

  /// AppLifecycleState.resumed: the reader is back; the live socket returns at once.
  void appResumed() {
    _pausedSince = null;
    _recheck?.cancel();
    _recheck = null;
    unpark('app_resumed');
  }

  /// Parks when every condition holds, unparks when any stops holding. Returns the blocker.
  LockedUplinkParkBlocker? evaluate() {
    if (_closed) return LockedUplinkParkBlocker.appInFront;
    final reason = blocker;
    if (reason == null) {
      if (!_parked) _park();
    } else if (_parked) {
      unpark(reason.name);
    }
    return reason;
  }

  /// For a caller about to open the live socket: true only while parked and still allowed to be.
  bool holdsUplink() => _parked && evaluate() == null;

  void _park() {
    _parkedAt = _now();
    _bursts = 0;
    _parked = true;
    _recheck?.cancel();
    _recheck = null;
    _burst = _scheduling.periodic(burstInterval, (_) {
      if (evaluate() != null) return;
      _bursts++; // Dart burst wakes only, excluding the tail and native uploads.
      unawaited(_safeWake(burst: true));
    });
    Logger.debug('[Capture] locked_uplink_park: parked');
    _onPark();
    if (enterNative != null && exitNative != null && nativeDisabled?.call() != true) {
      final entry = _entry = _tryNative();
      unawaited(entry.then((accepted) {
        if (!accepted || !identical(entry, _entry)) return;
        _native = true;
        _burst?.cancel();
        _burst = null;
      }));
    }
  }

  Future<bool> _tryNative() async {
    try {
      return await enterNative!();
    } catch (_) {
      Logger.debug('[Capture] native park rejected, keeping WAL bursts');
      return false;
    }
  }

  Future<void> _handBack(Future<bool> entry) async {
    try {
      if (await entry) await exitNative!();
    } catch (_) {
      Logger.debug('[Capture] native park handback failed, retaining native files');
    }
  }

  Future<void>? _leaveNative() {
    final entry = _entry;
    _entry = null;
    _native = false;
    return entry == null ? null : _handBack(entry);
  }

  /// Leaves the park: stops the bursts, seals and offers the parked tail for upload, and hands the
  /// live socket back to recovery. No-op when not parked.
  void unpark(String reason) {
    if (!_parked) return;
    _parked = false;
    _awaitingReconnect = true;
    _burst?.cancel();
    _burst = null;
    Logger.debug('[Capture] locked_uplink_park: unparked ($reason)');
    // Snapshot before handback clears native ownership. A pending entry never owned this interval.
    final native = _native;
    final elapsed = _now().difference(_parkedAt);
    final bursts = _bursts;
    _tail = _flushTail(_leaveNative());
    _onUnpark(reason);
    try {
      final key = reason.startsWith('system_surface_') ? 'system_surface' : reason;
      _emitInterval(LockedUplinkParkInterval(
        durationS: elapsed.isNegative ? 0 : elapsed.inSeconds,
        unparkReason: LockedUplinkParkIntervalUnparkReason.values.firstWhere(
          (value) => value.name == key || value.wireName == key,
          orElse: () => LockedUplinkParkIntervalUnparkReason.other,
        ),
        parkKind: native ? LockedUplinkParkIntervalParkKind.native : LockedUplinkParkIntervalParkKind.dart,
        bursts: bursts,
      ));
    } catch (_) {
      Logger.debug('[Capture] park interval telemetry unavailable');
    }
    // Still in the background: a passing blocker (a voice question, an End) may park again later.
    if (_pausedSince != null && !_closed) _armRecheck();
  }

  /// Before an End is forwarded: unparks, and returns what the End must await (bounded) so the
  /// parked audio is sealed, on disk and offered for upload before the server can finalize. Null
  /// when nothing was parked since the last End: that End is not delayed by even a microtask.
  Future<void>? beforeEnd() {
    unpark('end');
    final tail = _tail;
    _tail = null;
    return tail?.timeout(endTailTimeout, onTimeout: () {
      Logger.debug('[Capture] locked_uplink_park: parked tail still uploading at End');
    });
  }

  Future<void> _flushTail(Future<void>? handback) async {
    if (handback != null) await handback;
    try {
      await _sealAndFlush();
    } catch (error) {
      Logger.debug('[Capture] locked_uplink_park: tail seal failed: $error');
    }
    await _safeWake();
  }

  Future<void> _safeWake({bool burst = false}) async {
    try {
      await (burst ? burstWake ?? wake : wake)();
    } catch (error) {
      Logger.debug('[Capture] locked_uplink_park: burst wake failed: $error');
    }
  }

  void _armRecheck() {
    _recheck?.cancel();
    _recheck = _scheduling.once(debounce, () {
      _recheck = null;
      if (_closed || _pausedSince == null || _parked) return;
      final reason = evaluate();
      // An account without the experiment is not polled every 30 s in the background.
      if (reason != null && reason != LockedUplinkParkBlocker.experimentOff) _armRecheck();
    });
  }

  void close() {
    _closed = true;
    _parked = false;
    unawaited(_leaveNative());
    _awaitingReconnect = false;
    _refusedFrames.clear();
    _refusedBytes = 0;
    _recheck?.cancel();
    _burst?.cancel();
    _recheck = _burst = null;
  }
}
