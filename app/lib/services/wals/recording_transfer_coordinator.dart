import 'dart:async';

import 'package:flutter/foundation.dart';

import 'package:omi/utils/logger.dart';
import 'package:omi/utils/reliability_experiments.dart';
import 'package:omi/services/wals/sync_wake_scope.dart';
import 'package:omi/services/wals/sync_job_poller.dart';
import 'package:omi/services/wals/upload_trace.dart';
import 'package:omi/services/wals/ring_drain_policy.dart';
import 'package:omi/services/wals/sync_transfer_keep_alive.dart';

/// The event that made another recording-transfer pass worthwhile.
///
/// All recording recovery paths use this closed set so a wake can be audited
/// without introducing a second recovery owner.
enum WakeTrigger {
  startup,
  periodic,
  foregrounded,
  mobileBatchReady,

  /// Explicitly reviewed historical phone audio. Keep ordinary upload policy,
  /// without the ring read and broad retry reset of a manual Sync.
  phoneBacklogReady,
  connectivityRestored,
  deviceConnected,
  socketReconnected,
  dataStalled,
  cooldownElapsed,
  userRetry,
  ringChunkDurable,
  liveTailDurable,
  manualRingUpload,

  /// The 150 s burst of a parked live uplink (`locked_uplink_park`). It offers
  /// the sealed live tail like [mobileBatchReady], and historical backlog held
  /// back while the uplink is parked uploads in this same radio window.
  parkedUplinkBurst,

  /// A park ended while the app is still backgrounded; resume the held backlog.
  parkedUplinkUnparked,

  /// The phone started charging while backgrounded. Uploads the backlog that pacing and a parked
  /// uplink hold back, without the burst budget, for as long as the phone charges.
  chargingStarted,

  /// Periodic in-process wake while recordings wait to upload. Wake sources
  /// are all event-driven otherwise, and a missed event stranded rows for hours.
  watchdog,
}

typedef RecordingTransferPassTimedOut = void Function(WakeTrigger trigger, Duration limit);

/// Result reported by the production drain seam.
///
/// A local WAL upload can fail per batch and still return normally from
/// `syncAll`. [failed] makes that durable retry signal explicit without
/// changing WAL state transitions: failed WALs remain retryable (`miss`).
class RecordingTransferDrainResult {
  const RecordingTransferDrainResult({
    required this.attempted,
    required this.failed,
    required this.needsReconciliation,
    this.contended = false,
    this.heldOnly = false,
    this.refreshed = false,
  });

  /// Nothing eligible to drain (empty backlog). Not a retry signal.
  const RecordingTransferDrainResult.skipped()
      : attempted = false,
        failed = false,
        needsReconciliation = false,
        contended = false,
        heldOnly = false,
        refreshed = false;

  /// The parked uplink held the drain at its dispatch edge; the next burst or unpark uploads it.
  /// Not a retry or failure signal.
  const RecordingTransferDrainResult.held()
      : attempted = false,
        failed = false,
        needsReconciliation = false,
        contended = false,
        heldOnly = true,
        refreshed = false;

  /// Drain could not run because another sync owned the seam. Retry later.
  const RecordingTransferDrainResult.contended()
      : attempted = false,
        failed = false,
        needsReconciliation = false,
        contended = true,
        heldOnly = false,
        refreshed = false;

  final bool attempted;
  final bool failed;
  final bool needsReconciliation;
  final bool contended;
  final bool heldOnly;

  /// The drain already re-read the pending inventory after its uploads, so the
  /// coordinator need not take a second identical snapshot right after it.
  final bool refreshed;
}

typedef RecordingTransferPass = Future<void> Function();
typedef RecordingTransferDrain = Future<RecordingTransferDrainResult> Function();
typedef RecordingTransferCooldownScheduler = void Function(Duration delay, void Function() callback);
typedef RecordingTransferTimeoutScheduler = void Function(Duration delay, void Function() callback);
typedef AcquireTransferLease = Future<Future<void> Function()> Function();

/// Whether a background backlog pass should drain only recent phone audio (thermal or unplugged
/// low-power pacing, see backlog_pacing.dart). Null or false keeps the ordinary drain.
typedef RecordingTransferBacklogPaced = Future<bool> Function();

/// The single owner for recording recovery.
///
/// Foreground, device reconnect, watchdog and periodic wakes discover and drain
/// backlog. Background wakes run at most two serial passes plus bounded retries;
/// only the OS periodic window fences live capture, and every pass has a hard
/// time limit. A running pass keeps its Android transfer
/// keep-alive until completion or cancellation so screen-off cannot kill
/// BLE/cloud file sync (#5221). It knows no provider or transport details.
class RecordingTransferCoordinator {
  RecordingTransferCoordinator({
    required RecordingTransferPass reconcile,
    required RecordingTransferPass discover,
    required RecordingTransferPass refreshPending,
    required RecordingTransferDrain drain,
    RecordingTransferDrain? drainLiveCapture,
    RecordingTransferDrain? drainParkedBurst,
    required bool Function() autoUploadEnabled,
    Stream<bool>? connectivityChanges,
    bool initiallyConnected = true,
    DateTime Function()? clock,
    RecordingTransferCooldownScheduler? scheduleCooldown,
    RecordingTransferTimeoutScheduler? scheduleTimeout,
    void Function()? onTransferAdmitted,
    AcquireTransferLease? acquireTransferLease,
    RecordingTransferPass? onConnectivityRestored,
    Stream<void>? networkChanges,
    bool Function()? hasPendingWork,
    bool Function()? hasAcceptedJobs,
    RecordingTransferPassTimedOut? onPassTimedOut,
    RecordingTransferCooldownScheduler? scheduleDeferredWake,
    RecordingTransferBacklogPaced? backlogPaced,
    this.passTimeLimit = defaultPassTimeLimit,
    this.fencedPassTimeLimit = defaultFencedPassTimeLimit,
    this.watchdogInterval = defaultWatchdogInterval,
  })  : _reconcile = reconcile,
        _discover = discover,
        _refreshPending = refreshPending,
        _drain = drain,
        _drainLiveCapture = drainLiveCapture,
        _drainParkedBurst = drainParkedBurst,
        _autoUploadEnabled = autoUploadEnabled,
        _clock = clock ?? DateTime.now,
        _scheduleCooldown = scheduleCooldown,
        _scheduleTimeout = scheduleTimeout,
        _onTransferAdmitted = onTransferAdmitted,
        _acquireTransferLease = acquireTransferLease,
        _onConnectivityRestored = onConnectivityRestored,
        _hasPendingWork = hasPendingWork,
        _hasAcceptedJobs = hasAcceptedJobs,
        _onPassTimedOut = onPassTimedOut,
        _scheduleDeferredWake = scheduleDeferredWake,
        _backlogPaced = backlogPaced {
    _configured = true;
    _listenToConnectivity(connectivityChanges, initiallyConnected, networkChanges);
    _armWatchdog();
  }

  RecordingTransferCoordinator._singleton()
      : _reconcile = _noop,
        _discover = _noop,
        _refreshPending = _noop,
        _drain = _skippedDrain,
        _drainLiveCapture = _skippedDrain,
        _autoUploadEnabled = _disabled,
        _clock = DateTime.now,
        _scheduleDeferredWake = null,
        passTimeLimit = defaultPassTimeLimit,
        fencedPassTimeLimit = defaultFencedPassTimeLimit,
        watchdogInterval = defaultWatchdogInterval;

  /// No-progress limit on an ordinary pass. Radio DATA renews this deadline;
  /// the pendant reader itself has much shorter first-data/silence deadlines.
  static const defaultPassTimeLimit = Duration(minutes: 60);

  /// Hard limit on a pass that fences live capture (OS-granted periodic window).
  static const defaultFencedPassTimeLimit = Duration(minutes: 10);
  static const defaultWatchdogInterval = Duration(minutes: 10);

  /// In the background, live-tail wakes (one per sealed phone file, every few seconds while a pendant
  /// streams) start at most one pass per this interval. Each file is already on disk; only its upload
  /// waits, so the radio wakes once a minute instead of once per file.
  static const backgroundLiveTailInterval = Duration(seconds: 60);

  /// Background retries stop after this many consecutive failures; the
  /// watchdog keeps waking at [watchdogInterval] after that.
  static const _maxBackgroundRetries = 6;

  final Duration passTimeLimit;
  final Duration fencedPassTimeLimit;
  final Duration watchdogInterval;

  static final RecordingTransferCoordinator instance = RecordingTransferCoordinator._singleton();

  static Future<void> _noop() async {}
  static Future<RecordingTransferDrainResult> _skippedDrain() async => const RecordingTransferDrainResult.skipped();
  static bool _disabled() => false;

  static const List<Duration> _failureBackoff = [
    Duration(seconds: 5),
    Duration(seconds: 10),
    Duration(seconds: 20),
    Duration(seconds: 60),
  ];

  RecordingTransferPass _reconcile;
  RecordingTransferPass _discover;
  RecordingTransferPass _refreshPending;
  RecordingTransferDrain _drain;
  RecordingTransferDrain? _drainLiveCapture;
  RecordingTransferDrain? _drainParkedBurst;
  bool Function() _autoUploadEnabled;
  final DateTime Function() _clock;
  RecordingTransferCooldownScheduler? _scheduleCooldown;
  RecordingTransferTimeoutScheduler? _scheduleTimeout;
  void Function()? _onTransferAdmitted;
  AcquireTransferLease? _acquireTransferLease;
  RecordingTransferPass? _onConnectivityRestored;
  bool Function()? _hasPendingWork;
  bool Function()? _hasAcceptedJobs;
  Timer? _receiptTimer;
  RecordingTransferPassTimedOut? _onPassTimedOut;
  final RecordingTransferCooldownScheduler? _scheduleDeferredWake;
  RecordingTransferBacklogPaced? _backlogPaced;
  DateTime? _lastLiveTailPassAt;
  Timer? _liveTailTimer;
  bool _liveTailDeferred = false;
  int _liveTailGeneration = 0;
  WakeTrigger? _activeWakeTrigger;
  void Function({String? deviceId, bool fromBle})? onRingWake;

  /// True while the live uplink is parked (`locked_uplink_park`: locked,
  /// pendant live, durable custody, no retention risk). Background backlog
  /// wakes then upload only phone audio and leave historical recordings for
  /// the next [WakeTrigger.parkedUplinkBurst] or the unpark, so the radio can
  /// sleep between bursts. Null (experiment off, no capture) changes nothing.
  bool Function()? holdsBacklogForParkedUplink;

  /// Whether the phone is charging now. Unplugging ends the exemption of a [WakeTrigger.chargingStarted]
  /// pass at its next dispatch. Null counts as charging: only that wake asks.
  bool Function()? charging;

  /// Passes the park held instead of uploading (diagnostic; park interval telemetry reports the delta).
  int get heldDispatches => _heldDispatches;
  int _heldDispatches = 0;

  bool Function() _parkHoldFor(WakeTrigger trigger) => () => !_foreground && _holdsBacklogForParkedUplink(trigger);

  /// Bind the wake's authorization once, but recheck foreground and parking before each status GET.
  bool Function()? get activeParkHold {
    final trigger = _activeWakeTrigger;
    return trigger == null ? null : _parkHoldFor(trigger);
  }

  /// For the drain seam, immediately before it dispatches uploads: true (and counted) when the park holds
  /// the pass that owns it. Parking can begin across any await of the pass, so the drain asks at its edge.
  bool holdActiveDispatch() {
    if (activeParkHold?.call() != true) return false;
    _heldDispatches++;
    UploadTrace.instance.noteGate('background');
    return true;
  }

  Future<bool> Function()? onManualRingWake;
  Future<void>? _manualRingSync;
  int _manualRingGeneration = 0;

  /// A Sync the user started that has not yet finished a clean backlog pass. While it is set, later
  /// passes (the cooldown retry after a rate limit or a dropped connection, a reconnect, the
  /// watchdog) keep uploading even with automatic upload off. Without it, a Custom STT user's Sync
  /// ended at the first 429 and nothing resumed it, with the backlog still on the phone (#27618).
  bool _userSyncOwed = false;

  void cancelManualRingSync() {
    _manualRingGeneration++;
    _manualRingSync = null;
    _userSyncOwed = false;
  }

  /// The pass that currently owns the transfer seam, if any, including an
  /// abandoned one that has not exited yet. A bulk clear waits on it (bounded)
  /// after cancelling, so it does not delete files an upload is still reading.
  Future<void>? get activePass => _inFlight ?? _abandonedPass;

  /// A storage notification can reach Dart in the background while HTTP is
  /// waiting. Never enqueue this on the upload pass.
  void wakeRingFromBle(String deviceId) => onRingWake?.call(deviceId: deviceId, fromBle: true);

  void wakeForRingChunk() {
    if (_abandonedPassRunning || nextCooldownAt != null || !_autoUploadEnabled()) return;
    unawaited(wake(WakeTrigger.ringChunkDurable));
  }

  StreamSubscription<bool>? _connectivitySubscription;
  StreamSubscription<void>? _networkChangeSubscription;
  Timer? _watchdogTimer;
  Timer? _cooldownTimer;
  Future<void>? _inFlight;
  WakeTrigger? _pendingWake;
  Object? _pendingReadyPhoneWake;
  WakeTrigger? _wakeBeforeConfigured;
  bool _configured = false;
  final _foregroundState = ValueNotifier(true);
  ValueListenable<bool> get foregroundState => _foregroundState;
  bool get _foreground => _foregroundState.value;
  bool _backgroundLeaseLost = false;

  void cancelUnprotectedPass() {
    _backgroundLeaseLost = true;
    _passGeneration++;
    _pendingWake = null;
  }

  bool _wasConnected = true;
  int _failureStreak = 0;
  int _cooldownGeneration = 0;
  int _periodicGeneration = 0;
  bool _periodicDrainInFlight = false;
  int _passGeneration = 0;
  int _deviceProgress = 0;

  /// Called for nonempty ring DATA at admission, before disk work can queue.
  /// Control notifications and elapsed wall time cannot keep a read alive.
  void noteDeviceProgress() {
    if (_inFlight != null) _deviceProgress++;
  }

  Future<void>? _abandonedPass;

  /// Retire an expired OS window before any further discovery/upload stage.
  /// Returns true only while that window's own drain is running, the one
  /// transfer the window may cancel. A pass another wake started, or a device
  /// transfer the user started, keeps running after the window ends.
  bool cancelPeriodicWake() {
    _periodicGeneration++;
    if (_pendingWake == WakeTrigger.periodic) _pendingWake = null;
    return _periodicDrainInFlight;
  }

  /// Visible to tests and diagnostics; this is not persisted because timers are
  /// foreground-only and startup is always another wake.
  DateTime? nextCooldownAt;

  /// True while a recovery pass (including a chained pending wake) is running.
  /// Cooldown timers start that pass with [unawaited]; observers must use
  /// [waitUntilIdle] rather than a wall-clock sleep.
  bool get hasInFlight => _inFlight != null;

  /// True while an automatic background pass that can drain historical phone WALs is active.
  bool get hasActiveBackgroundBacklogPass {
    if (_foreground || _inFlight == null) return false;
    return switch (_activeWakeTrigger) {
      WakeTrigger.periodic ||
      WakeTrigger.deviceConnected ||
      WakeTrigger.ringChunkDurable ||
      WakeTrigger.watchdog ||
      WakeTrigger.chargingStarted ||
      WakeTrigger.parkedUplinkUnparked =>
        true,
      _ => false,
    };
  }

  /// Completes when no recovery pass is running, including wakes chained from
  /// [_pendingWake]. Bounded: a stuck pass fails instead of hanging teardown.
  Future<void> waitUntilIdle({int maxTurns = 32}) async {
    for (var i = 0; i < maxTurns; i++) {
      final active = _inFlight;
      if (active != null) {
        await active;
        continue;
      }
      // `whenComplete` may start a chained wake on a later microtask.
      await Future<void>.delayed(Duration.zero);
      if (_inFlight == null) return;
    }
    throw StateError('RecordingTransferCoordinator did not become idle after $maxTurns turns');
  }

  /// Configures the application singleton after the provider can surface
  /// reconciliation and presentation results. Wakes received before that point
  /// are retained rather than dropped.
  void configure({
    required RecordingTransferPass reconcile,
    required RecordingTransferPass discover,
    required RecordingTransferPass refreshPending,
    required RecordingTransferDrain drain,
    RecordingTransferDrain? drainLiveCapture,
    RecordingTransferDrain? drainParkedBurst,
    required bool Function() autoUploadEnabled,
    required Stream<bool> connectivityChanges,
    required bool initiallyConnected,
    void Function()? onTransferAdmitted,
    AcquireTransferLease? acquireTransferLease,
    RecordingTransferPass? onConnectivityRestored,
    Stream<void>? networkChanges,
    bool Function()? hasPendingWork,
    bool Function()? hasAcceptedJobs,
    RecordingTransferPassTimedOut? onPassTimedOut,
    RecordingTransferBacklogPaced? backlogPaced,
  }) {
    _reconcile = reconcile;
    _discover = discover;
    _refreshPending = refreshPending;
    _drain = drain;
    _drainLiveCapture = drainLiveCapture;
    _drainParkedBurst = drainParkedBurst;
    _autoUploadEnabled = autoUploadEnabled;
    _onTransferAdmitted = onTransferAdmitted ?? _onTransferAdmitted;
    _acquireTransferLease = acquireTransferLease ?? _acquireTransferLease;
    _onConnectivityRestored = onConnectivityRestored ?? _onConnectivityRestored;
    _hasPendingWork = hasPendingWork ?? _hasPendingWork;
    _receiptTimer?.cancel();
    _hasAcceptedJobs = hasAcceptedJobs;
    _onPassTimedOut = onPassTimedOut ?? _onPassTimedOut;
    _backlogPaced = backlogPaced ?? _backlogPaced;
    _configured = true;
    _listenToConnectivity(connectivityChanges, initiallyConnected, networkChanges);
    _armWatchdog();

    final queued = _wakeBeforeConfigured;
    _wakeBeforeConfigured = null;
    if (queued != null) {
      scheduleMicrotask(() => _wakeUpload(queued));
    }
  }

  void _listenToConnectivity(Stream<bool>? connectivityChanges, bool initiallyConnected, Stream<void>? networkChanges) {
    _connectivitySubscription?.cancel();
    _wasConnected = initiallyConnected;
    _connectivitySubscription = connectivityChanges?.listen((isConnected) {
      final restored = isConnected && !_wasConnected;
      _wasConnected = isConnected;
      if (restored) {
        unawaited(wake(WakeTrigger.connectivityRestored));
      }
    });
    // A wifi -> cellular handover never reports offline, but uploads bound to
    // the old interface are dead and new ones may now succeed.
    _networkChangeSubscription?.cancel();
    _networkChangeSubscription = networkChanges?.listen((_) {
      if (_wasConnected) unawaited(wake(WakeTrigger.connectivityRestored));
    });
  }

  void _armWatchdog() {
    _watchdogTimer?.cancel();
    _watchdogTimer = null;
    if (_hasPendingWork == null) return;
    _watchdogTimer = Timer.periodic(watchdogInterval, (_) => watchdogTick());
  }

  /// Wakes a pass while work is pending and none is running. A pass that
  /// overruns is ended by its own time limit, never by this tick. While parked the pass would be held,
  /// so the inventory is not even read, unless the phone is charging: that drain resumes here after a failure.
  @visibleForTesting
  void watchdogTick() {
    if (_inFlight != null || !(_userSyncOwed || _autoUploadEnabled())) return;
    final parked = !_foreground && _holdsBacklogForParkedUplink(WakeTrigger.watchdog);
    if (parked && charging?.call() != true) return;
    final pending = _hasPendingWork;
    if (pending == null || !pending()) return;
    unawaited(wake(parked ? WakeTrigger.chargingStarted : WakeTrigger.watchdog));
  }

  /// Records the foreground state. Retries and the cooldown-end wake keep
  /// running in the background while the process is alive (bounded by
  /// [_maxBackgroundRetries]); a coalesced extra pass stays foreground-only (#5221).
  void setForeground(bool isForeground) {
    if (!isForeground) {
      _pendingWake = _readyPhoneWake(_pendingWake);
    }
    _foregroundState.value = isForeground;
    // A live tail deferred in the background uploads as soon as the user is back.
    if (isForeground && _liveTailDeferred) {
      _cancelDeferredLiveTail();
      scheduleMicrotask(() => unawaited(_admitLiveTail()));
    }
  }

  /// True while a background live-tail wake waits on the deferred timer.
  @visibleForTesting
  bool get hasDeferredLiveTail => _liveTailDeferred;

  /// Background live-tail wakes within [backgroundLiveTailInterval] of the last admitted one wait on a
  /// single deferred timer. Returns true when [trigger] was deferred.
  bool _deferLiveTail(WakeTrigger trigger) {
    if (trigger != WakeTrigger.liveTailDurable || _foreground || !_configured) return false;
    final last = _lastLiveTailPassAt;
    if (last == null) return false;
    final elapsed = _clock().difference(last);
    if (elapsed < Duration.zero || elapsed >= backgroundLiveTailInterval) return false;
    if (_liveTailDeferred) return true;
    _liveTailDeferred = true;
    final generation = ++_liveTailGeneration;
    void fire() {
      if (generation != _liveTailGeneration) return;
      _liveTailTimer = null;
      unawaited(_admitLiveTail());
    }

    final delay = backgroundLiveTailInterval - elapsed;
    final scheduler = _scheduleDeferredWake;
    if (scheduler != null) {
      scheduler(delay, fire);
    } else {
      _liveTailTimer = Timer(delay, fire);
    }
    return true;
  }

  Future<void> _admitLiveTail() {
    _liveTailDeferred = false;
    return _wakeUpload(WakeTrigger.liveTailDurable, coalesced: true);
  }

  void _cancelDeferredLiveTail() {
    _liveTailGeneration++;
    _liveTailDeferred = false;
    _liveTailTimer?.cancel();
    _liveTailTimer = null;
  }

  /// Coalesces concurrent events into a single extra serial pass. Five wakes
  /// during one pass therefore run at most two passes and never parallel drains,
  /// including while backgrounded.
  Future<void> wake(WakeTrigger trigger) {
    switch (trigger) {
      case WakeTrigger.deviceConnected:
      case WakeTrigger.foregrounded:
      case WakeTrigger.startup:
        onRingWake?.call();
      case WakeTrigger.userRetry:
        final readRing = onManualRingWake;
        if (readRing != null) {
          final active = _manualRingSync;
          if (active != null) return active;
          late final Future<void> request;
          request = _syncManualRing(readRing).whenComplete(() {
            // A cancelled request can finish after a replacement starts.
            if (identical(_manualRingSync, request)) _manualRingSync = null;
          });
          return _manualRingSync = request;
        }
      default:
        break;
    }
    return _wakeUpload(trigger);
  }

  Future<void> _syncManualRing(Future<bool> Function() readRing) async {
    final generation = _manualRingGeneration;
    // Start submitting phone audio immediately. One pass after the ring's
    // last durable write covers everything missed by that early snapshot.
    final read = readRing();
    await Future.wait<void>([read, _wakeUpload(WakeTrigger.userRetry)]);
    if (!await read) return;
    while (generation == _manualRingGeneration) {
      final active = _inFlight ?? _abandonedPass;
      if (active == null) {
        await _wakeUpload(WakeTrigger.manualRingUpload);
        return;
      }
      await active;
    }
  }

  Future<void> _wakeUpload(WakeTrigger trigger, {bool coalesced = false}) {
    if (!coalesced && _deferLiveTail(trigger)) return _inFlight ?? Future.value();
    if (trigger == WakeTrigger.liveTailDurable && _configured) _lastLiveTailPassAt = _clock();
    // Reconnect and periodic background wakes discover device storage and drain
    // backlog inside a sync-only scope. Other eligible background recovery is
    // limited to recent conversation-bound phone WALs. All are bounded in _run.
    if (!_foreground && !_isBackgroundEligible(trigger)) {
      UploadTrace.instance.noteGate('background');
      final active = _inFlight;
      if (active != null) return active;
      return Future.value();
    }

    if (!_configured) {
      _wakeBeforeConfigured = _preferWake(_wakeBeforeConfigured, trigger);
      return Future.value();
    }

    final active = _inFlight;
    if (active != null) {
      if (trigger == WakeTrigger.mobileBatchReady) _pendingReadyPhoneWake = Object();
      _pendingWake = _preferWake(_pendingWake, trigger);
      return active;
    }

    final pass = _run(trigger);
    _inFlight = pass;
    pass.whenComplete(() {
      if (!identical(_inFlight, pass)) return;
      _inFlight = null;
      final lateWake = _foreground ? _pendingWake : _readyPhoneWake(_pendingWake);
      _pendingWake = null;
      if (lateWake != null) {
        unawaited(_wakeUpload(lateWake));
      }
    }).ignore();
    return pass;
  }

  /// The wakes for one phone file that has just become uploadable, and the other one-time events. Nothing
  /// repeats them, so a pending one outlives the background pass limit; its pass drains phone audio only.
  static bool _announcesReadyPhoneFile(WakeTrigger? trigger) =>
      trigger == WakeTrigger.mobileBatchReady ||
      trigger == WakeTrigger.liveTailDurable ||
      trigger == WakeTrigger.parkedUplinkBurst ||
      trigger == WakeTrigger.chargingStarted ||
      trigger == WakeTrigger.parkedUplinkUnparked;

  WakeTrigger? _readyPhoneWake(WakeTrigger? pending) {
    if (_announcesReadyPhoneFile(pending)) return pending;
    // A manual wake can supersede the trigger, but cannot discard the ready file.
    if (pending != null && _pendingReadyPhoneWake != null) return WakeTrigger.mobileBatchReady;
    return null;
  }

  bool _isBackgroundEligible(WakeTrigger trigger) =>
      trigger == WakeTrigger.phoneBacklogReady ||
      trigger == WakeTrigger.periodic ||
      trigger == WakeTrigger.mobileBatchReady ||
      trigger == WakeTrigger.parkedUplinkBurst ||
      trigger == WakeTrigger.parkedUplinkUnparked ||
      trigger == WakeTrigger.chargingStarted ||
      trigger == WakeTrigger.ringChunkDurable ||
      trigger == WakeTrigger.liveTailDurable ||
      trigger == WakeTrigger.manualRingUpload ||
      trigger == WakeTrigger.deviceConnected ||
      trigger == WakeTrigger.connectivityRestored ||
      trigger == WakeTrigger.socketReconnected ||
      trigger == WakeTrigger.dataStalled ||
      trigger == WakeTrigger.cooldownElapsed ||
      trigger == WakeTrigger.watchdog;

  WakeTrigger _preferWake(WakeTrigger? existing, WakeTrigger incoming) {
    if (existing == null) return incoming;
    // Both drain everything a burst drains, without its budget.
    if (existing == WakeTrigger.parkedUplinkBurst &&
        (incoming == WakeTrigger.parkedUplinkUnparked || incoming == WakeTrigger.chargingStarted)) {
      return incoming;
    }
    return _wakePriority(incoming) > _wakePriority(existing) ? incoming : existing;
  }

  int _wakePriority(WakeTrigger trigger) => switch (trigger) {
        WakeTrigger.userRetry || WakeTrigger.manualRingUpload => 4,
        // Above mobileBatchReady: a coalesced burst must keep its backlog window.
        WakeTrigger.parkedUplinkBurst ||
        WakeTrigger.phoneBacklogReady ||
        WakeTrigger.parkedUplinkUnparked ||
        WakeTrigger.chargingStarted =>
          4,
        WakeTrigger.mobileBatchReady => 3,
        WakeTrigger.periodic ||
        WakeTrigger.deviceConnected ||
        WakeTrigger.connectivityRestored ||
        WakeTrigger.watchdog ||
        WakeTrigger.ringChunkDurable ||
        WakeTrigger.liveTailDurable =>
          2,
        WakeTrigger.socketReconnected || WakeTrigger.dataStalled => 1,
        _ => 0,
      };

  Future<void> _run(WakeTrigger firstWake) async {
    _backgroundLeaseLost = false;
    if (_heldWithoutWork(firstWake)) {
      // Nothing for this wake to do until the burst or unpark: no transfer lease, no keep-alive service.
      // The ready-file signal stays pending for that pass.
      _heldDispatches++;
      UploadTrace.instance.noteGate('background');
      return;
    }
    final manualRingGeneration = _manualRingGeneration;
    // Bind the account before native acquisition can yield. Holding an
    // abandoned pass's native lease below is not admission of another account.
    if (!_abandonedPassRunning) _onTransferAdmitted?.call();
    final acquire = _acquireTransferLease;
    Future<void> Function()? release;
    try {
      release = await acquire?.call();
    } on SyncTransferLeaseUnavailable {
      // Coalesced wakes would immediately repeat the same OS refusal.
      _pendingWake = null;
      return;
    }
    try {
      if (_backgroundLeaseLost) return;
      WakeTrigger wake = firstWake;
      var passes = 0;
      do {
        _pendingWake = null;
        _activeWakeTrigger = wake;
        try {
          await _runPass(wake, manualRingGeneration);
        } finally {
          _activeWakeTrigger = null;
        }
        if (_backgroundLeaseLost) return;
        passes++;
        // A superseding manual pass can exit before claiming any phone WALs.
        if (_pendingReadyPhoneWake != null &&
            _pendingWake == null &&
            (wake == WakeTrigger.manualRingUpload || wake == WakeTrigger.userRetry)) {
          _pendingWake = WakeTrigger.mobileBatchReady;
        }
        if (!_foreground) {
          final pending = _pendingWake;
          if (pending == null || passes >= 2 || !_isBackgroundEligible(pending)) {
            // A newly ready phone file still needs a pass if it arrived after
            // the second background drain took its final pending snapshot.
            _pendingWake = _readyPhoneWake(pending);
            if (_pendingWake == null || passes >= 2) break;
          }
        }
        wake = _pendingWake ?? wake;
      } while (_pendingWake != null);
    } finally {
      if (release != null) await release();
    }
  }

  /// Only the OS-granted periodic window fences live capture. A pendant
  /// reconnect must never wait on its own sync pass to start capturing: a
  /// connected, unsubscribed legacy pendant discards its audio.
  static bool fencesLiveCapture(WakeTrigger trigger) => trigger == WakeTrigger.periodic;

  Future<void> _runPass(WakeTrigger trigger, int manualRingGeneration) async {
    final fenced = fencesLiveCapture(trigger);
    final limit = fenced ? fencedPassTimeLimit : passTimeLimit;
    // The limit sits inside the scope, so a hung stage cannot hold the capture
    // fence or `_inFlight` (which every later wake joins) past it.
    final generation = ++_passGeneration;
    Future<void>? running;
    Future<void> body() => _limitedPass(limit, running = _runPassBody(trigger, generation, manualRingGeneration),
        progressBased: ringDrainRecoveryEnabled && !fenced && onRingWake == null);
    try {
      if (fenced) {
        await SyncWakeScope.run(body);
      } else {
        await body();
      }
    } on TimeoutException {
      Logger.warning('RecordingTransferCoordinator: $trigger pass exceeded ${limit.inMinutes} min; abandoning it');
      // The timeout ends the wait, not the work. Mark the body stale so it
      // stops at its next stage boundary, keep the transfer keep-alive held
      // until it really exits, and let no later pass discover or drain beside it.
      _passGeneration++;
      final abandoned = running;
      try {
        _onPassTimedOut?.call(trigger, limit);
      } catch (error) {
        Logger.debug('RecordingTransferCoordinator: pass timeout hook failed: $error');
      }
      if (abandoned != null) await _holdAbandonedPass(abandoned);
      if (!_backgroundLeaseLost) _scheduleRetry('pass exceeded its time limit');
    }
  }

  /// Races [work] against [limit]. Tests inject [_scheduleTimeout] so the limit
  /// fires at a chosen point instead of on the host's wall clock.
  Future<void> _limitedPass(Duration limit, Future<void> work, {bool progressBased = false}) {
    final scheduler = _scheduleTimeout;
    if (!progressBased && scheduler == null) return work.timeout(limit);
    final expired = Completer<void>();
    var active = true;
    Timer? timer;
    void arm() {
      final observed = _deviceProgress;
      void check() {
        if (!active) return;
        if (progressBased && observed != _deviceProgress) {
          arm();
        } else if (!expired.isCompleted) {
          expired.completeError(TimeoutException('pass no-progress limit', limit));
        }
      }

      if (scheduler != null) {
        scheduler(limit, check);
      } else {
        timer = Timer(limit, check);
      }
    }

    arm();
    return Future.any<void>([work, expired.future]).whenComplete(() {
      active = false;
      timer?.cancel();
    });
  }

  Future<void> _holdAbandonedPass(Future<void> abandoned) async {
    final acquire = _acquireTransferLease;
    Future<void> Function()? release;
    try {
      if (!_backgroundLeaseLost) release = await acquire?.call();
    } on SyncTransferLeaseUnavailable {
      // Track the old pass until it exits even when its native lease expired.
    }
    late final Future<void> tracked;
    tracked = abandoned.catchError((Object _) {}).whenComplete(() async {
      if (identical(_abandonedPass, tracked)) _abandonedPass = null;
      if (release != null) await release();
    });
    _abandonedPass = tracked;
    tracked.ignore();
  }

  /// An abandoned pass that has not exited yet blocks new discovery and drain
  /// until it really exits, so two `syncAll`s never run at once. Its sync was
  /// cancelled on timeout and every BLE/HTTP await below it is bounded.
  bool get _abandonedPassRunning => _abandonedPass != null;

  static bool _isBacklogWake(WakeTrigger trigger) =>
      trigger == WakeTrigger.periodic ||
      trigger == WakeTrigger.phoneBacklogReady ||
      trigger == WakeTrigger.deviceConnected ||
      trigger == WakeTrigger.ringChunkDurable ||
      trigger == WakeTrigger.manualRingUpload ||
      trigger == WakeTrigger.parkedUplinkBurst ||
      trigger == WakeTrigger.parkedUplinkUnparked ||
      trigger == WakeTrigger.chargingStarted ||
      trigger == WakeTrigger.watchdog;

  /// A background wake the park holds that would run no local work either: no device discovery (not a
  /// backlog wake), no connectivity recovery and no user request. It needs no transfer lease.
  bool _heldWithoutWork(WakeTrigger trigger) =>
      !_foreground &&
      !_isBacklogWake(trigger) &&
      trigger != WakeTrigger.connectivityRestored &&
      trigger != WakeTrigger.userRetry &&
      !_abandonedPassRunning &&
      _holdsBacklogForParkedUplink(trigger);

  Future<void> _runPassBody(WakeTrigger trigger, int generation, int manualRingGeneration) async {
    final periodicGeneration = _periodicGeneration;
    bool expired() =>
        generation != _passGeneration ||
        (trigger == WakeTrigger.periodic && periodicGeneration != _periodicGeneration) ||
        (trigger == WakeTrigger.manualRingUpload && manualRingGeneration != _manualRingGeneration);
    if (expired()) return;
    final userStarted = trigger == WakeTrigger.userRetry || trigger == WakeTrigger.manualRingUpload;
    // Set before any early return or await: a pass that is deferred, fails, throws or times out
    // leaves the user's Sync owed.
    if (userStarted) _userSyncOwed = true;
    if (_abandonedPassRunning) {
      _scheduleRetry('an abandoned pass has not exited yet');
      return;
    }
    final backlogWake = _isBacklogWake(trigger);
    // A newly ready phone WAL can wake us while the pendant is still
    // capturing. Only drain phone audio on those wakes.
    bool canDrainBacklog() =>
        trigger != WakeTrigger.mobileBatchReady &&
        trigger != WakeTrigger.liveTailDurable &&
        (_foreground || backlogWake);
    // The live uplink is parked so Wi-Fi can sleep across the 150 s interval. Parking can begin across any
    // await below, so every stage boundary asks again; a held pass never starts HTTP it has not started yet.
    final heldNow = _parkHoldFor(trigger);
    var discovered = false;
    // Skip HTTP reconcile and all background uploads (both historical and newly sealed live-capture WALs);
    // local connectivity recovery and device custody discovery still run, and all audio uploads together
    // on the next parkedUplinkBurst or unpark.
    Future<void> hold() async {
      _heldDispatches++;
      if (!discovered && canDrainBacklog()) {
        await _discover();
        if (expired()) return;
        await _refreshPending();
        if (expired()) return;
      }
      UploadTrace.instance.noteGate('background');
    }

    try {
      if (trigger == WakeTrigger.connectivityRestored) {
        await _onConnectivityRestored?.call();
        if (expired()) return;
      }
      if (heldNow()) return await hold();
      // Uploaded jobs are resolved before a whole-WAL drain can offer any
      // retryable bytes. `syncAll` only uploads `miss`, preserving job ids.
      // Reconciling only resolves work already on the server, so a failure here
      // must not stop new recordings from uploading — it is retried instead.
      var reconcileFailed = !await _tryReconcile();
      if (expired()) return;
      if (heldNow()) return await hold();
      // A parked burst only uploads what is already on the phone; device discovery keeps its own wakes.
      if (canDrainBacklog() &&
          trigger != WakeTrigger.parkedUplinkBurst &&
          trigger != WakeTrigger.chargingStarted &&
          trigger != WakeTrigger.parkedUplinkUnparked) {
        await _discover();
        discovered = true;
      }
      if (expired()) return;
      if (heldNow()) return await hold();
      final readyPhoneWake = _pendingReadyPhoneWake;
      await _refreshPending();
      if (expired()) return;
      if (heldNow()) return await hold();

      bool permitted() => userStarted || _userSyncOwed || _autoUploadEnabled();
      if (!permitted()) {
        UploadTrace.instance.noteGate('auto_upload_off');
        if (reconcileFailed) _scheduleRetry('reconcile pass failed');
        return;
      }

      var backlog = canDrainBacklog();
      final backlogPaced = _backlogPaced;
      if (backlog && !_foreground && backlogPaced != null) {
        // Unplugged: upload only the audio of this background stretch; the backlog waits for a charging
        // or foreground moment (backlog_pacing.dart).
        final paced = await _tryBacklogPaced(backlogPaced);
        if (expired()) return;
        if (!permitted()) {
          UploadTrace.instance.noteGate('auto_upload_off');
          if (reconcileFailed) _scheduleRetry('reconcile pass failed');
          return;
        }
        if (paced) {
          UploadTrace.instance.noteGate('thermal_paced');
          backlog = false;
        }
      }
      // Parking can begin while the asynchronous pacing read is in flight. A held pass uploads nothing,
      // not even the live tail: it waits for the next burst or unpark.
      if (heldNow()) return await hold();
      final drain = backlog
          ? (trigger == WakeTrigger.parkedUplinkBurst && !_foreground ? (_drainParkedBurst ?? _drain) : _drain)
          : _drainLiveCapture;
      if (drain == null) return;
      final RecordingTransferDrainResult result;
      // A multipart upload can take minutes. Check already accepted jobs on
      // their normal budget while this pass owns the transfer lease.
      Future<void>? readingReceipts;
      var receiptsReadDuringDrain = false;
      final hasAcceptedJobs = _hasAcceptedJobs;
      if (hasAcceptedJobs != null && ReliabilityExperiments.enabled('receipt_check_during_drain')) {
        _receiptTimer = Timer.periodic(SyncJobPoller.minimumInterval, (timer) {
          if (expired()) {
            timer.cancel();
            return;
          }
          if (readingReceipts != null || heldNow() || !hasAcceptedJobs()) return;
          receiptsReadDuringDrain = true;
          readingReceipts = _tryReconcile().then((ok) {
            if (!ok) reconcileFailed = true;
            readingReceipts = null;
          });
        });
      }
      _periodicDrainInFlight = trigger == WakeTrigger.periodic;
      final heldBeforeDrain = _heldDispatches;
      try {
        // The drain uses the pending snapshot. A WAL that became ready after
        // refresh began still owns its follow-up wake.
        if (identical(_pendingReadyPhoneWake, readyPhoneWake)) _pendingReadyPhoneWake = null;
        result = await drain();
      } finally {
        _periodicDrainInFlight = false;
        _receiptTimer?.cancel();
        // No await when no receipt check ran: the baseline has no async gap here.
        final reading = readingReceipts;
        if (reading != null) await reading;
      }
      if (expired()) return;
      // The park began inside the drain or the refresh after it: the upload gate held its requests.
      // No receipt read either.
      bool heldAfterDrain() {
        if (!heldNow()) return false;
        if (_heldDispatches == heldBeforeDrain) _heldDispatches++;
        UploadTrace.instance.noteGate('background');
        return true;
      }

      if (heldAfterDrain()) return;
      // A receipt read during the drain can land after the drain's own refresh.
      if (!result.refreshed || receiptsReadDuringDrain) {
        await _refreshPending();
        if (expired() || heldAfterDrain()) return;
      }

      // Partial upload success still leaves `uploaded` WALs that need the
      // reconciler before any failure/contention retry path runs.
      if (result.needsReconciliation) {
        reconcileFailed = !await _tryReconcile() || reconcileFailed;
        if (expired()) return;
        await _refreshPending();
        if (expired()) return;
      }

      if (result.failed) {
        _scheduleRetry('eligible WAL upload returned a retryable failure');
        return;
      }
      if (result.contended) {
        _scheduleRetry('eligible WAL drain was contended');
        return;
      }
      if (reconcileFailed) {
        _scheduleRetry('reconcile pass failed');
        return;
      }
      if (!result.heldOnly) _failureStreak = 0;
      // A clean pass over the whole backlog finishes the user's Sync. A live-capture-only drain
      // (background, parked uplink, thermal pacing) leaves the backlog, so the Sync stays owed.
      if (backlog) _userSyncOwed = false;
    } catch (error, stackTrace) {
      Logger.debug('RecordingTransferCoordinator: $trigger pass failed: $error\n$stackTrace');
      if (expired()) return;
      _scheduleRetry('pass threw while recovering recording transfers');
    }
  }

  /// The user's own ring upload and the parked burst itself are never held, nor is a charging drain
  /// until the phone is unplugged.
  bool _holdsBacklogForParkedUplink(WakeTrigger trigger) {
    if (trigger == WakeTrigger.manualRingUpload || trigger == WakeTrigger.parkedUplinkBurst) return false;
    if (trigger == WakeTrigger.chargingStarted && charging?.call() != false) return false;
    final holds = holdsBacklogForParkedUplink;
    if (holds == null) return false;
    try {
      return holds();
    } catch (error) {
      Logger.debug('RecordingTransferCoordinator: parked-uplink read failed, draining normally: $error');
      return false;
    }
  }

  Future<bool> _tryBacklogPaced(RecordingTransferBacklogPaced paced) async {
    try {
      return await paced();
    } catch (error) {
      Logger.debug('RecordingTransferCoordinator: backlog pacing read failed, draining normally: $error');
      return false;
    }
  }

  /// Runs a reconcile pass, reporting failure instead of propagating it.
  Future<bool> _tryReconcile() async {
    try {
      await _reconcile();
      return true;
    } catch (error, stackTrace) {
      Logger.debug('RecordingTransferCoordinator: reconcile failed, continuing to drain: $error\n$stackTrace');
      return false;
    }
  }

  void _scheduleRetry(String reason) {
    if (!_foreground && _failureStreak >= _maxBackgroundRetries) return;
    final index = _failureStreak.clamp(0, _failureBackoff.length - 1);
    final delay = _failureBackoff[index];
    _failureStreak++;
    nextCooldownAt = _clock().add(delay);
    Logger.debug('RecordingTransferCoordinator: scheduling $reason in ${delay.inSeconds}s');

    _cooldownTimer?.cancel();
    final generation = ++_cooldownGeneration;
    void fire() {
      if (generation != _cooldownGeneration) return;
      _cooldownTimer = null;
      nextCooldownAt = null;
      unawaited(wake(WakeTrigger.cooldownElapsed));
    }

    final scheduler = _scheduleCooldown;
    if (scheduler != null) {
      scheduler(delay, fire);
    } else {
      _cooldownTimer = Timer(delay, fire);
    }
  }

  void dispose() {
    cancelManualRingSync();
    _receiptTimer?.cancel();
    // Invalidate injected-scheduler callbacks too: those timers are not held
    // in [_cooldownTimer], so cancelling the native timer is not enough.
    _cooldownGeneration++;
    _pendingWake = null;
    _pendingReadyPhoneWake = null;
    nextCooldownAt = null;
    _connectivitySubscription?.cancel();
    _networkChangeSubscription?.cancel();
    _watchdogTimer?.cancel();
    _watchdogTimer = null;
    _cooldownTimer?.cancel();
    _cooldownTimer = null;
    _cancelDeferredLiveTail();
    _lastLiveTailPassAt = null;
  }
}
