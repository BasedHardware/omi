// Thermal and unplugged backlog pacing (SCA-7171).
//
// A long background backlog drain keeps the radio and CPU busy for minutes. On a phone that is
// already hot, or unplugged with the OS battery saver on and warming up, that drain is the work
// most worth postponing: the audio is safe on disk, only its upload waits. While paced, background
// backlog wakes upload only recent phone audio (the last [BacklogPacing.pacedCaptureAge]) and leave
// older recordings for a cooler, charging or foreground moment.
//
// INV-CAP-1: pacing only changes which durable WALs a background pass offers for upload. It never
// touches capture, the safety WAL or custody. Pacing ends at once when the app comes to the
// foreground, the phone starts charging, it cools to fair or below (without battery saver), local
// storage is at risk, or the backlog has already been deferred for [BacklogPacing.maxDeferral].
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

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
  BacklogPacing({PhoneBatteryReader? readBattery, DateTime Function()? clock})
      : _readBattery = readBattery ?? _readPhoneBattery,
        _clock = clock ?? DateTime.now;

  static final BacklogPacing instance = BacklogPacing();

  /// The native snapshot is read at most once per this interval.
  static const readInterval = Duration(seconds: 60);

  /// Pacing never defers the backlog longer than this in one continuous stretch.
  static const maxDeferral = Duration(hours: 2);

  /// While paced, a background drain offers only phone audio captured within this age.
  static const pacedCaptureAge = Duration(minutes: 10);

  static const _channel = MethodChannel('com.omi/phone_battery');

  final PhoneBatteryReader _readBattery;
  final DateTime Function() _clock;

  Map<String, Object?>? _snapshot;
  DateTime? _readAt;
  Future<Map<String, Object?>?>? _reading;
  DateTime? _pacedSince;
  bool _exhausted = false;
  bool _active = false;

  /// The most recent decision of [shouldPace].
  bool get active => _active;

  /// Decides whether a background backlog pass should drain only recent audio. Reads the native
  /// battery snapshot at most once per [readInterval]; a failed read never paces.
  Future<bool> shouldPace({required bool foreground, required bool retentionRisk}) async {
    if (foreground || retentionRisk) return _end();
    final snapshot = await _currentSnapshot();
    if (snapshot == null || snapshot['battery_charging'] == true) return _end();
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
  void end() => _end();

  bool _end() {
    _pacedSince = null;
    _exhausted = false;
    return _active = false;
  }

  Future<Map<String, Object?>?> _currentSnapshot() {
    final readAt = _readAt;
    final now = _clock();
    if (readAt != null && now.difference(readAt) < readInterval && now.difference(readAt) >= Duration.zero) {
      return Future.value(_snapshot);
    }
    final inFlight = _reading;
    if (inFlight != null) return inFlight;
    late final Future<Map<String, Object?>?> reading;
    reading = _readSafely().then((snapshot) {
      if (identical(_reading, reading)) _reading = null;
      _snapshot = snapshot;
      _readAt = _clock();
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
    _end();
  }
}
