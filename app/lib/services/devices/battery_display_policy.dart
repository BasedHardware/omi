import 'package:flutter/foundation.dart';

// Owns which Omi battery percentage the UI may show. It never changes the raw reading the
// pendant sent; it only withholds numbers the shipping firmware is known to get wrong.

/// Why a pendant battery percentage is being withheld from the UI.
enum BatteryHideReason {
  /// The pendant is charging and reports a low number. Firmware 3.0.24 repeats the
  /// last off-charger reading for the whole charge, so a low number here is stale.
  chargingLow,

  /// A first pairing reports a near-empty, non-charging reading. Users pair a
  /// freshly charged pendant, so a near-empty number then is most likely stuck.
  firstPairing,

  /// The app watched a long charge end and the pendant still reports near-empty.
  longCharge,

  /// A near-empty reading has not moved for a long time. A real near-empty Omi
  /// keeps stepping down and powers itself off; a stuck filter stays flat.
  flat,

  /// A near-empty reading this connection has not yet seen fall. A stuck filter never
  /// falls, so the number waits for that proof (or turns [flat] after [BatteryDisplayPolicy.flatHold]).
  unconfirmed,
}

/// Emitted once when a previously withheld Omi battery reading resolves to a believable one.
class BatteryReadingReveal {
  const BatteryReadingReveal({
    required this.reason,
    required this.elapsed,
    required this.firstCharge,
    required this.wasCharging,
  });

  final BatteryHideReason reason;
  final Duration elapsed;
  final bool firstCharge;
  final bool wasCharging;
}

/// Where readings judged stuck, pending first-charge flags, and hidden-since timestamps
/// are remembered across reconnects and app restarts.
abstract class BatteryStuckStore {
  /// Device id -> (percent, when it was judged stuck).
  Map<String, (int, DateTime)> load();
  void save(Map<String, (int, DateTime)> readings);

  /// Device id -> when first pairing started waiting for a believable reading.
  Map<String, DateTime> loadFirstChargePending() => {};
  void saveFirstChargePending(Map<String, DateTime> pending) {}

  /// Device id -> (initial hide reason, when first hidden, was awaiting first charge).
  Map<String, (BatteryHideReason, DateTime, bool)> loadHiddenSince() => {};
  void saveHiddenSince(Map<String, (BatteryHideReason, DateTime, bool)> hidden) {}
}

class InMemoryBatteryStuckStore implements BatteryStuckStore {
  Map<String, (int, DateTime)> _readings = {};
  Map<String, DateTime> _firstChargePending = {};
  Map<String, (BatteryHideReason, DateTime, bool)> _hiddenSince = {};

  @override
  Map<String, (int, DateTime)> load() => Map.of(_readings);
  @override
  void save(Map<String, (int, DateTime)> readings) => _readings = Map.of(readings);

  @override
  Map<String, DateTime> loadFirstChargePending() => Map.of(_firstChargePending);
  @override
  void saveFirstChargePending(Map<String, DateTime> pending) => _firstChargePending = Map.of(pending);

  @override
  Map<String, (BatteryHideReason, DateTime, bool)> loadHiddenSince() => Map.of(_hiddenSince);
  @override
  void saveHiddenSince(Map<String, (BatteryHideReason, DateTime, bool)> hidden) => _hiddenSince = Map.of(hidden);
}

/// Decides whether an Omi battery reading is believable enough to show.
///
/// Firmware 3.0.19 and 3.0.21 can keep notifying ~1% after a full charge until the
/// pendant restarts (its filter refuses increases while the charge pin reads idle).
/// 3.0.24 repeats its pre-charge reading while charging. In both cases the number is
/// wrong and alarming, so the app shows the device without a percentage instead.
///
/// Raw readings are untouched: firmware-update gating, diagnostics and telemetry keep
/// using the value the pendant sent. A near-empty reading shows only after it falls on
/// this connection, because a real near-empty battery drops and a stuck one does not.
class BatteryDisplayPolicy {
  BatteryDisplayPolicy({DateTime Function()? clock, BatteryStuckStore? store})
      : _clock = clock ?? DateTime.now,
        _store = store ?? InMemoryBatteryStuckStore();

  /// Below this, a charging reading is not shown.
  static const lowWhileCharging = 20;

  /// At or below this (and above 0), a non-charging reading can be stale.
  static const nearEmpty = 5;

  /// A charge this long cannot end near empty.
  static const longCharge = Duration(minutes: 20);

  /// How long after a long charge a near-empty reading stays suspect.
  static const longChargeMemory = Duration(hours: 2);

  /// How long a near-empty reading may stay flat before it is treated as stuck.
  static const flatHold = Duration(minutes: 10);

  /// How long a stuck reading is remembered for the same device.
  static const stuckMemory = Duration(days: 7);

  /// How long a pending first-charge hint stays active before expiring on its own.
  static const firstChargeMemory = Duration(days: 7);

  /// How long a hidden-since timestamp stays valid for measuring reveal latency.
  static const hiddenMemory = Duration(days: 7);

  final DateTime Function() _clock;
  final BatteryStuckStore _store;

  /// False when the remote kill switch is set; every reading then shows as reported.
  bool enabled = true;

  // Per-device charge history. A long charge that ended is kept across reconnects;
  // a charge still in progress is dropped when the link is re-established.
  final Map<String, DateTime> _chargeStartedAt = {};
  final Map<String, DateTime> _longChargeEndedAt = {};
  final Set<String> _firstPairing = {};

  String? _deviceId;

  /// The last off-charger notification on this connection, or -1. The opening read is not one:
  /// 3.0.19/3.0.21 refresh the readable value only while connected, so it can be the previous
  /// connection's number.
  int _drainBase = -1;
  int? _flatLevel;
  DateTime? _flatSince;

  /// A falling near-empty reading proved itself real for this connection.
  bool _confirmedDrain = false;

  /// This device's remembered stuck reading, loaded once per connection.
  (int, DateTime)? _remembered;

  /// When this device's first pairing started waiting for a believable reading.
  DateTime? _firstChargePendingAt;

  /// When this device's current hidden-reading episode began, for reveal telemetry.
  (BatteryHideReason, DateTime, bool)? _hiddenSince;

  /// Whether the connected Omi pendant is still awaiting its first believable reading.
  bool get awaitingFirstCharge => awaitingFirstChargeFor(_deviceId);

  /// Whether [deviceId] is still awaiting its first believable reading.
  bool awaitingFirstChargeFor(String? deviceId) {
    if (!enabled || deviceId == null) return false;
    if (_firstPairing.contains(deviceId)) return true;
    if (deviceId != _deviceId) return false;
    final pendingAt = _firstChargePendingAt;
    return pendingAt != null && _clock().difference(pendingAt) <= firstChargeMemory;
  }

  /// Starts a new connection to [deviceId]. A charge in progress is not carried over: the
  /// app did not observe the gap, so it cannot count toward a long charge.
  void beginConnection(String deviceId) {
    _chargeStartedAt.remove(deviceId);
    _deviceId = deviceId;
    _drainBase = -1;
    _flatLevel = null;
    _flatSince = null;
    _confirmedDrain = false;
    final now = _clock();
    _remembered = _store.load()[deviceId];
    final pendingAt = _store.loadFirstChargePending()[deviceId];
    _firstChargePendingAt = pendingAt != null && now.difference(pendingAt) <= firstChargeMemory ? pendingAt : null;
    final hidden = _store.loadHiddenSince()[deviceId];
    _hiddenSince = hidden != null && now.difference(hidden.$2) <= hiddenMemory ? hidden : null;
  }

  /// Marks [deviceId] as being paired for the first time and persists that state until
  /// the pendant produces its first believable reading.
  void markFirstPairing(String deviceId) {
    final now = _clock();
    _firstPairing.add(deviceId);
    if (deviceId == _deviceId) _firstChargePendingAt = now;
    final pending = _store.loadFirstChargePending()
      ..removeWhere((_, at) => now.difference(at) > firstChargeMemory)
      ..[deviceId] = now;
    _store.saveFirstChargePending(pending);
  }

  /// Records a charging-status reading from the pendant.
  void onCharging(String deviceId, bool charging) {
    final now = _clock();
    if (charging) {
      _chargeStartedAt.putIfAbsent(deviceId, () => now);
      // A drain seen before this charge says nothing about the reading after it, and a sample
      // from before it cannot start one.
      if (deviceId == _deviceId) {
        _confirmedDrain = false;
        _drainBase = -1;
      }
      return;
    }
    final started = _chargeStartedAt.remove(deviceId);
    if (started != null && now.difference(started) >= longCharge) {
      _longChargeEndedAt[deviceId] = now;
    }
  }

  /// The largest one-step fall that counts as a real drain; a bigger jump is a stale value catching up.
  static const maxDrainStep = 2;

  /// Records a battery sample from the current connection. [opening] marks the read made when the
  /// link comes up, which may still hold the previous connection's value.
  void onSample(int level, {required bool charging, bool opening = false}) {
    if (level < 0 || level > 100) return;
    final now = _clock();
    final id = _deviceId;
    if (level == 0) {
      // A real 0% ends any remembered stuck value (a stuck filter never reads 0).
      if (id != null) {
        _forgetStuck(id);
        if (!charging) _clearFirstChargePending(id);
      }
    } else if (level > nearEmpty) {
      // A reading above the near-empty band clears stuck memory; first-charge calibration
      // clears only once the reading is actually believable (not while charging <20%, and not
      // on an opening <20% sample taken before charging status is known).
      _confirmedDrain = false;
      if (id != null) {
        _longChargeEndedAt.remove(id);
        _forgetStuck(id);
        if (level >= lowWhileCharging || (!charging && !opening)) _clearFirstChargePending(id);
      }
    } else if (!charging && _drainBase >= 0 && level < _drainBase && _drainBase - level <= maxDrainStep) {
      // A small off-charger step into or within the near-empty band on this connection: a stuck
      // filter never moves, and a stale opening or pre-charge value does not count as the step's start.
      _confirmedDrain = true;
      if (id != null) {
        _forgetStuck(id);
        _clearFirstChargePending(id);
      }
    }
    if (_flatLevel != level) {
      _flatLevel = level;
      _flatSince = now;
    }
    _drainBase = charging || opening ? -1 : level;
  }

  /// The reason [level] should be withheld, or null to show it.
  BatteryHideReason? hideReason(int level, {required bool charging}) {
    if (!enabled || level < 0 || level > 100) return null;
    if (charging) return level < lowWhileCharging ? BatteryHideReason.chargingLow : null;
    // 0% is never stuck: the old firmware filter only clamps a nonzero value.
    if (level == 0 || level > nearEmpty || _confirmedDrain) return null;
    final id = _deviceId;
    if (id != null && awaitingFirstCharge) return BatteryHideReason.firstPairing;
    final ended = id == null ? null : _longChargeEndedAt[id];
    if (ended != null && _clock().difference(ended) <= longChargeMemory) return BatteryHideReason.longCharge;
    final since = _flatSince;
    if (_flatLevel == level && since != null && _clock().difference(since) >= flatHold) {
      return BatteryHideReason.flat;
    }
    // The same pendant was stuck at exactly this reading before a reconnect or app restart.
    final remembered = _remembered;
    if (remembered != null && remembered.$1 == level && _clock().difference(remembered.$2) <= stuckMemory) {
      return BatteryHideReason.flat;
    }
    return BatteryHideReason.unconfirmed;
  }

  /// Updates persisted hidden-episode tracking and returns a [BatteryReadingReveal] once
  /// a previously hidden reading resolves to a believable one.
  BatteryReadingReveal? noteDisplayState({
    required int level,
    required bool charging,
    required BatteryHideReason? reason,
    required bool recordHide,
  }) {
    final id = _deviceId;
    if (!enabled || id == null) return null;
    final now = _clock();
    if (reason != null) {
      rememberIfStuck(level, charging: charging);
      if (recordHide && _hiddenSince == null) {
        final entry = (reason, now, awaitingFirstCharge);
        _hiddenSince = entry;
        final hidden = _store.loadHiddenSince()
          ..removeWhere((_, value) => now.difference(value.$2) > hiddenMemory)
          ..[id] = entry;
        _store.saveHiddenSince(hidden);
      }
      return null;
    }
    if (level < 0 || level > 100) return null;
    final wasFirstCharge = awaitingFirstCharge;
    if (recordHide) _clearFirstChargePending(id);
    final hidden = _hiddenSince;
    if (hidden == null) return null;
    _forgetHiddenSince(id);
    final elapsed = now.difference(hidden.$2);
    if (elapsed > hiddenMemory) return null;
    return BatteryReadingReveal(
      reason: hidden.$1,
      elapsed: elapsed.isNegative ? Duration.zero : elapsed,
      firstCharge: hidden.$3 || wasFirstCharge,
      wasCharging: charging,
    );
  }

  void _clearFirstChargePending(String id) {
    final removedMem = _firstPairing.remove(id);
    final hadPending = id == _deviceId && _firstChargePendingAt != null;
    if (id == _deviceId) _firstChargePendingAt = null;
    if (!removedMem && !hadPending) return;
    final pending = _store.loadFirstChargePending();
    if (pending.remove(id) != null) _store.saveFirstChargePending(pending);
  }

  void _forgetHiddenSince(String id) {
    if (_hiddenSince == null) return;
    _hiddenSince = null;
    final hidden = _store.loadHiddenSince();
    if (hidden.remove(id) != null) _store.saveHiddenSince(hidden);
  }

  /// Remembers [level] for the current device when it is proven stuck (flat, or near empty
  /// after a long charge), so the next connection hides it at once instead of after another
  /// [flatHold]. A first-pairing suspicion is never remembered: that pendant may really be empty.
  void rememberIfStuck(int level, {required bool charging}) {
    final id = _deviceId;
    final reason = hideReason(level, charging: charging);
    if (id == null || (reason != BatteryHideReason.flat && reason != BatteryHideReason.longCharge)) return;
    if (_remembered?.$1 == level) return;
    final now = _clock();
    _remembered = (level, now);
    final readings = _store.load()
      ..removeWhere((_, value) => now.difference(value.$2) > stuckMemory)
      ..[id] = (level, now);
    _store.save(readings);
  }

  void _forgetStuck(String id) {
    if (_remembered == null) return;
    _remembered = null;
    final readings = _store.load();
    if (readings.remove(id) != null) _store.save(readings);
  }

  /// How long until an unconfirmed near-empty reading would turn flat, or null.
  Duration? untilFlat(int level, {required bool charging}) {
    if (!enabled || charging || level <= 0 || level > nearEmpty || _confirmedDrain) return null;
    if (hideReason(level, charging: charging) != BatteryHideReason.unconfirmed) return null;
    final since = _flatSince;
    if (_flatLevel != level || since == null) return null;
    final remaining = flatHold - _clock().difference(since);
    return remaining.isNegative ? Duration.zero : remaining;
  }

  @visibleForTesting
  bool get confirmedDrainForTesting => _confirmedDrain;
}
