// Reliability experiment `locked_uplink_park`: while the phone is locked with a live Omi pendant,
// close the live transcription socket and upload the safety WAL in bursts, so the Wi-Fi / cellular
// radio can sleep between them instead of holding a socket open for every 20 ms packet.
//
// INV-CAP-1: the BLE subscription stays live. The native writer may take custody after a durable
// Dart cut. Rejection leaves the existing WAL and burst timer in charge. Controller effects live in
// capture_uplink_policy.dart; this file is the pure decision and its timers.
import 'dart:async';
import 'dart:collection';

import 'package:omi/services/experiments/locked_park_v2.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/power_signpost.dart';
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
    this.nativeRetryReady,
    this.onUplinkOwed,
    this.heldDispatches,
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

  /// Native handoff attempts after a retryable refusal, per park interval. Each one seals the live WAL.
  static const maxNativeRetries = 3;

  /// Live marks arrive every few seconds. A refusal they cannot by themselves clear waits this long.
  static const nativeRetrySpacing = Duration(seconds: 30);

  /// Blockers a ring custody event can clear (a BLE stream blip or a frame the WAL briefly refused).
  /// Once the debounce has passed, custody progress re-evaluates these at once instead of after another 30 s.
  static const custodyBlockers = {
    LockedUplinkParkBlocker.notPendantLive,
    LockedUplinkParkBlocker.noDurableCustody,
    LockedUplinkParkBlocker.walRefused,
  };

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

  /// True when the last native refusal was transient (custody or proof not yet caught up), its owner,
  /// recording, device and session are unchanged, and the contiguous proof now reaches the write head.
  final bool Function()? nativeRetryReady;

  /// The park did not resume after [defersUplink] held the live socket back: reopen it now.
  final void Function()? onUplinkOwed;

  /// Monotonic count of transfer passes the park held (diagnostic; interval telemetry reports the delta).
  final int Function()? heldDispatches;
  Future<bool>? _entry;

  /// The last native handback. A new entry waits for it, so a fast re-park never overlaps a prior exit.
  Future<void>? _handback;
  bool _entryPending = false;
  bool _nativeRetryArmed = false;
  int _nativeAttempts = 0;
  bool _native = false;
  bool get nativeActive => _native;

  final void Function(LockedUplinkParkInterval) _emitInterval;
  late DateTime _parkedAt;
  int _bursts = 0;
  int _heldAtPark = 0;
  int _entryWaitS = 0;
  LockedUplinkParkBlocker? _lastBlocker;
  DateTime? _pausedSince;
  bool _parked = false;
  bool _closed = false;
  bool _awaitingReconnect = false;
  bool _uplinkOwed = false;
  Timer? _recheck;
  Timer? _burst;
  Future<void>? _tail;
  final ListQueue<List<int>> _refusedFrames = ListQueue<List<int>>();
  int _refusedBytes = 0;

  int _interval = 0;
  int get interval => _interval;
  bool get parked => _parked;
  bool get hasRefusedFrames => _refusedFrames.isNotEmpty;
  bool get awaitingReconnect => _awaitingReconnect;

  /// True from a session change in the background (a pendant reconnect) until the park resumes or its
  /// recheck finds it cannot. Reopening the live socket for those seconds would only wake the radio.
  bool get defersUplink => _uplinkOwed;

  /// Starts holding frames that have no durable copy until the live socket is back.
  void awaitReconnect() {
    if (!_closed) _awaitingReconnect = true;
  }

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
    if (_waitForCustody) scheduleMicrotask(custodyChanged);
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
    _lastBlocker = null;
    _uplinkOwed = false;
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
    } else {
      _noteBlocker(reason);
    }
    return reason;
  }

  /// Whether [custodyChanged] could act now: a retryable native refusal while parked, or a custody blip
  /// blocking the park while in the background. False otherwise (always with the experiment off), so the
  /// controller does no work per live mark.
  bool get awaitsCustody {
    if (_closed) return false;
    if (_parked) return _nativeRetryArmed && !_entryPending && !_native;
    return _pausedSince != null && custodyBlockers.contains(_lastBlocker);
  }

  /// Ring custody accepted a live mark or raised its durable frontier. Never called per packet.
  /// Not parked: once the debounce has passed, a custody blip that has cleared parks now rather than
  /// at the next 30 s recheck. Parked on the Dart route: retries a transiently refused native handoff.
  void custodyChanged() {
    if (_closed) return;
    if (_parked) {
      if (_native || _entryPending || !_nativeRetryArmed) return;
      if (_nativeAttempts > maxNativeRetries || nativeRetryReady?.call() != true) return;
      _startNative();
      return;
    }
    final pausedSince = _pausedSince;
    if (pausedSince == null || !custodyBlockers.contains(_lastBlocker)) return;
    if (_now().difference(pausedSince) < debounce) return;
    final reason = evaluate();
    if (reason != null && !_waitForCustody && _recheck == null && reason != LockedUplinkParkBlocker.experimentOff) {
      _armRecheck();
    }
  }

  void _noteBlocker(LockedUplinkParkBlocker? reason) {
    if (reason == _lastBlocker || reason == LockedUplinkParkBlocker.experimentOff) return;
    _lastBlocker = reason;
    if (reason == null) return;
    PowerSignpost.event('locked_uplink_park.blocked', reason.name);
  }

  /// For a caller about to open the live socket: true only while parked and still allowed to be.
  bool holdsUplink() => _parked && evaluate() == null;

  void _park() {
    _interval++;
    _uplinkOwed = false;
    _parkedAt = _now();
    _bursts = 0;
    _heldAtPark = heldDispatches?.call() ?? 0;
    final pausedSince = _pausedSince;
    _entryWaitS = pausedSince == null ? 0 : _parkedAt.difference(pausedSince).inSeconds;
    if (_lastBlocker != null) {
      PowerSignpost.event('locked_uplink_park.cleared', _lastBlocker!.name);
    }
    _lastBlocker = null;
    _nativeAttempts = 0;
    _nativeRetryArmed = false;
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
    if (enterNative != null && exitNative != null && nativeDisabled?.call() != true) _startNative();
  }

  /// One native handoff attempt at a time. A refusal leaves the WAL and burst timer in charge; a retryable
  /// one is retried from [custodyChanged] once its proof has caught up, within this park only.
  void _startNative() {
    _nativeAttempts++;
    _nativeRetryArmed = false;
    _entryPending = true;
    final entry = _entry = _tryNative();
    unawaited(entry.then((accepted) {
      if (!identical(entry, _entry)) return;
      _entryPending = false;
      if (!accepted) {
        _nativeRetryArmed = _parked && nativeRetryReady != null;
        return;
      }
      _native = true;
      _burst?.cancel();
      _burst = null;
    }));
  }

  Future<bool> _tryNative() async {
    try {
      final interval = _interval;
      final prior = _handback;
      if (prior != null) {
        await prior;
        if (LockedParkV2.enabled && (!_parked || interval != _interval || blocker != null)) return false;
      }
      return await enterNative!();
    } catch (error) {
      Logger.debug('[Capture] native park rejected, keeping WAL bursts: ${error.runtimeType}');
      return false;
    }
  }

  Future<void> _handBack(Future<bool> entry) async {
    try {
      if (await entry) await exitNative!();
    } catch (error) {
      Logger.debug('[Capture] native park handback failed, retaining native files: ${error.runtimeType}');
    }
  }

  Future<void>? _leaveNative() {
    final entry = _entry;
    _entry = null;
    _entryPending = false;
    _nativeRetryArmed = false;
    _native = false;
    return entry == null ? null : _handBack(entry);
  }

  /// Leaves the park: stops the bursts, seals and offers the parked tail for upload, and hands the
  /// live socket back to recovery. No-op when not parked.
  void unpark(String reason) {
    if (!_parked) return;
    _parked = false;
    _awaitingReconnect = true;
    _uplinkOwed = reason == 'session_changed' && _pausedSince != null;
    _burst?.cancel();
    _burst = null;
    Logger.debug('[Capture] locked_uplink_park: unparked ($reason)');
    // Snapshot before handback clears native ownership. A pending entry never owned this interval.
    final native = _native;
    final elapsed = _now().difference(_parkedAt);
    final bursts = _bursts;
    final attempts = _nativeAttempts;
    final held = (heldDispatches?.call() ?? 0) - _heldAtPark;
    final handback = _leaveNative();
    if (handback != null) _handback = handback;
    // A fast re-park can unpark again before the prior tail finished: End awaits every outstanding tail.
    _tail = _flushTail(handback, _tail);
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
        entryWaitS: _entryWaitS,
        nativeAttempts: attempts,
        heldDispatches: held < 0 ? 0 : held,
      ));
    } catch (_) {
      Logger.debug('[Capture] park interval telemetry unavailable');
    }
    // Still in the background: a passing blocker (a voice question, an End) may park again later.
    // A custody blip parks again on custody progress; anything else waits for the 30 s recheck.
    _lastBlocker = switch (reason) {
      'no_durable_custody' || 'noDurableCustody' => LockedUplinkParkBlocker.noDurableCustody,
      'wal_refused' || 'walRefused' => LockedUplinkParkBlocker.walRefused,
      'notPendantLive' || 'session_changed' => LockedUplinkParkBlocker.notPendantLive,
      _ => null,
    };
    if (_pausedSince != null && !_closed && !_waitForCustody) _armRecheck();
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

  Future<void> _flushTail(Future<void>? handback, Future<void>? prior) async {
    if (prior != null) await prior;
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

  // A missing ring or WAL acceptance has an explicit recovery signal. Keep
  // the old fallback for policy changes without a corresponding notification.
  bool get _waitForCustody =>
      LockedParkV2.enabled &&
      (_lastBlocker == LockedUplinkParkBlocker.noDurableCustody || _lastBlocker == LockedUplinkParkBlocker.walRefused);

  void _armRecheck() {
    _recheck?.cancel();
    _recheck = _scheduling.once(debounce, () {
      _recheck = null;
      if (_closed || _pausedSince == null || _parked) return;
      final reason = evaluate();
      // An account without the experiment is not polled every 30 s in the background.
      if (reason != null && reason != LockedUplinkParkBlocker.experimentOff && !_waitForCustody) _armRecheck();
      if (reason != null && _uplinkOwed) {
        _uplinkOwed = false;
        onUplinkOwed?.call();
      }
    });
  }

  void close() {
    _closed = true;
    _parked = false;
    _lastBlocker = null;
    unawaited(_leaveNative());
    _awaitingReconnect = false;
    _refusedFrames.clear();
    _refusedBytes = 0;
    _recheck?.cancel();
    _burst?.cancel();
    _recheck = _burst = null;
  }
}
