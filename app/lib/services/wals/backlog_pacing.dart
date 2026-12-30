// Unplugged and thermal backlog pacing (SCA-7171).
//
// A long background backlog drain keeps the radio and CPU busy for minutes. On a phone that runs on
// its battery, that drain is the work most worth postponing: the audio is safe on disk, only its
// upload waits. While paced, background backlog wakes upload only the audio of this background
// stretch (plus the last [BacklogPacing.pacedCaptureAge]) and leave older recordings for a charging
// or foreground moment.
//
// INV-CAP-1: pacing only changes which durable WALs a background pass offers for upload. It never
// touches capture, the safety WAL or custody. Pacing ends at once when the app comes to the
// foreground, the phone starts charging, or local storage may refuse new audio.
//
// The kill switch of the locked schedule ([LockedParkV2]) restores the earlier rule: pace only under
// thermal pressure, for at most [BacklogPacing.maxDeferral]. That rule also covers a phone whose
// charging state was never readable.
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import 'package:omi/services/experiments/locked_park_v2.dart';
import 'package:omi/utils/logger.dart';

/// One `com.omi/phone_battery` `read` snapshot, or null when the platform could not provide one.
typedef PhoneBatteryReader = Future<Map<String, Object?>?> Function();

/// Coarse thermal pressure shared by the iOS (`ProcessInfo.thermalState`) and Android
/// (`PowerManager.currentThermalStatus`) labels the native channel reports.
enum PhoneThermalLevel { nominal, fair, serious }

/// Maps the channel's `thermal_state` label; null when the platform reports none.
PhoneThermalLevel? phoneThermalLevel(Object? label) => switch (label) {
      'nominal' || 'none' => PhoneThermalLevel.nominal,
      'fair' || 'light' || 'moderate' => PhoneThermalLevel.fair,
      'serious' || 'critical' || 'severe' || 'emergency' || 'shutdown' => PhoneThermalLevel.serious,
      _ => null,
    };

class BacklogPacing {
  BacklogPacing({PhoneBatteryReader? readBattery, DateTime Function()? clock, bool Function()? paceUnplugged})
      : _readBattery = readBattery ?? _readPhoneBattery,
        _clock = clock ?? DateTime.now,
        _paceUnplugged = paceUnplugged ?? (() => LockedParkV2.enabled);

  static final BacklogPacing instance = BacklogPacing();

  /// The native snapshot is read at most once per this interval.
  static const readInterval = Duration(seconds: 60);

  /// Thermal pacing never defers the backlog longer than this in one continuous stretch.
  static const maxDeferral = Duration(hours: 2);

  /// While paced, a background drain offers only phone audio captured since this long before the app
  /// left the foreground.
  static const pacedCaptureAge = Duration(minutes: 10);

  static const _channel = MethodChannel('com.omi/phone_battery');

  final PhoneBatteryReader _readBattery;
  final DateTime Function() _clock;
  final bool Function() _paceUnplugged;

  /// Called when the phone goes from unplugged to charging.
  VoidCallback? onChargingStarted;

  Map<String, Object?>? _snapshot;

  /// The last charging state the phone reported, by [onBatteryStateChanged] or a read. A failed read
  /// keeps it. Null until the first report.
  bool? _charging;
  bool _chargingFromEvent = false;
  DateTime? _readAt;
  Future<Map<String, Object?>?>? _reading;
  DateTime? _pacedSince;
  bool _exhausted = false;
  bool _active = false;

  /// The most recent decision of [shouldPace].
  bool get active => _active;

  /// Whether the phone last reported that it is charging.
  bool get charging => _charging == true;

  /// Receives the native `onBatteryStateChanged` events (`{battery_charging, battery_level}`). They
  /// report changes only, so one that says charging always starts a drain: the phone may have been
  /// unplugged unseen since the last read.
  void listen() => _channel.setMethodCallHandler((call) async {
        if (call.method != 'onBatteryStateChanged') return;
        final arguments = call.arguments;
        if (arguments is Map) _noteCharging(arguments['battery_charging'], changed: true);
      });

  void _noteCharging(Object? charging, {bool changed = false}) {
    if (charging is! bool) return;
    final started = charging && (changed || _charging == false);
    _charging = charging;
    _chargingFromEvent = changed;
    if (started) onChargingStarted?.call();
  }

  /// Decides whether a background backlog pass should drain only recent audio. [retentionRisk] means
  /// storage may refuse new audio, so the backlog must be freed now. Reads the native battery snapshot
  /// at most once per [readInterval]; when a cached read (not a live event) said charging under
  /// unplugged pacing, re-reads immediately so an unplug cannot admit an unpaced backlog drain.
  Future<bool> shouldPace({required bool foreground, required bool retentionRisk}) async {
    if (foreground || retentionRisk) return _end();
    final snapshot = await _currentSnapshot(
      force: _charging == true && !_chargingFromEvent && _paceUnplugged(),
    );
    if (_charging == true) return _end();
    if (_charging == false && _paceUnplugged()) {
      _end();
      return _active = true;
    }
    if (snapshot == null) return _end();
    final thermal = phoneThermalLevel(snapshot['thermal_state']);
    final batterySaver = snapshot['os_battery_saver'] == true;
    final pressured = thermal == PhoneThermalLevel.serious || (thermal == PhoneThermalLevel.fair && batterySaver);
    if (!pressured) return _end();
    if (_exhausted) return _active = false;
    final now = _clock();
    final since = _pacedSince ??= now;
    if (now.difference(since) >= maxDeferral) {
      // Two hours deferred: drain normally until the pressure clears and a new stretch can begin.
      _exhausted = true;
      return _active = false;
    }
    return _active = true;
  }

  /// Ends pacing and its deferral stretch (foreground return, account change).
  void end() {
    _chargingFromEvent = false;
    _end();
  }

  bool _end() {
    _pacedSince = null;
    _exhausted = false;
    return _active = false;
  }

  Future<Map<String, Object?>?> _currentSnapshot({bool force = false}) {
    final readAt = _readAt;
    final now = _clock();
    if (!force && readAt != null && now.difference(readAt) < readInterval && now.difference(readAt) >= Duration.zero) {
      return Future.value(_snapshot);
    }
    final inFlight = _reading;
    if (inFlight != null) return inFlight;
    late final Future<Map<String, Object?>?> reading;
    reading = _readSafely().then((snapshot) {
      if (identical(_reading, reading)) _reading = null;
      _snapshot = snapshot;
      _readAt = _clock();
      _noteCharging(snapshot?['battery_charging']);
      return snapshot;
    });
    return _reading = reading;
  }

  Future<Map<String, Object?>?> _readSafely() async {
    try {
      return await _readBattery();
    } catch (error) {
      Logger.debug('BacklogPacing: phone battery read failed: $error');
      return null;
    }
  }

  static Future<Map<String, Object?>?> _readPhoneBattery() async {
    try {
      return await _channel.invokeMapMethod<String, Object?>('read');
    } on PlatformException {
      return null;
    } on MissingPluginException {
      return null;
    }
  }

  @visibleForTesting
  void resetForTesting() {
    _snapshot = null;
    _readAt = null;
    _reading = null;
    _charging = null;
    _chargingFromEvent = false;
    onChargingStarted = null;
    _end();
  }
}
