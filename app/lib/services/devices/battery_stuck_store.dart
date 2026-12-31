import 'dart:convert';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/devices/battery_display_policy.dart';

/// Persisted per-device Omi battery display guard state in SharedPreferences:
/// stuck readings, pending first-charge calibration, and hidden-since timestamps.
/// Entries for devices that are no longer saved (forgotten) are dropped on read and write.
class PrefsBatteryStuckStore implements BatteryStuckStore {
  static const key = 'batteryStuckReadings';
  static const firstChargeKey = 'batteryFirstChargePending';
  static const hiddenSinceKey = 'batteryHiddenSince';

  @override
  Map<String, (int, DateTime)> load() {
    try {
      final encoded = SharedPreferencesUtil().getString(key);
      if (encoded.isEmpty) return {};
      final saved = _savedIds();
      final decoded = jsonDecode(encoded) as Map<String, dynamic>;
      final readings = {
        for (final entry in decoded.entries)
          if (saved.contains(entry.key.toUpperCase()) && entry.value is List && (entry.value as List).length == 2)
            entry.key: (
              (entry.value as List)[0] as int,
              DateTime.fromMillisecondsSinceEpoch((entry.value as List)[1] as int),
            ),
      };
      // A forgotten device's record is erased, not just skipped.
      if (readings.length != decoded.length) save(readings);
      return readings;
    } catch (_) {
      return {};
    }
  }

  @override
  void save(Map<String, (int, DateTime)> readings) {
    try {
      final saved = _savedIds();
      SharedPreferencesUtil().saveString(
        key,
        jsonEncode({
          for (final entry in readings.entries)
            if (saved.contains(entry.key.toUpperCase()))
              entry.key: [entry.value.$1, entry.value.$2.millisecondsSinceEpoch],
        }),
      );
    } catch (_) {
      // Preferences unavailable (early startup or tests): the in-session rules still apply.
    }
  }

  @override
  Map<String, DateTime> loadFirstChargePending() {
    try {
      final encoded = SharedPreferencesUtil().getString(firstChargeKey);
      if (encoded.isEmpty) return {};
      final saved = _savedIds();
      final decoded = jsonDecode(encoded) as Map<String, dynamic>;
      final pending = {
        for (final entry in decoded.entries)
          if (saved.contains(entry.key.toUpperCase()) && entry.value is int)
            entry.key: DateTime.fromMillisecondsSinceEpoch(entry.value as int),
      };
      if (pending.length != decoded.length) saveFirstChargePending(pending);
      return pending;
    } catch (_) {
      return {};
    }
  }

  @override
  void saveFirstChargePending(Map<String, DateTime> pending) {
    try {
      // Do not filter against _savedIds() on save: first pairing marks the device before
      // btDeviceSet finishes writing it. Forgotten devices are pruned on loadFirstChargePending().
      SharedPreferencesUtil().saveString(
        firstChargeKey,
        jsonEncode({
          for (final entry in pending.entries) entry.key: entry.value.millisecondsSinceEpoch,
        }),
      );
    } catch (_) {}
  }

  @override
  Map<String, (BatteryHideReason, DateTime, bool)> loadHiddenSince() {
    try {
      final encoded = SharedPreferencesUtil().getString(hiddenSinceKey);
      if (encoded.isEmpty) return {};
      final saved = _savedIds();
      final decoded = jsonDecode(encoded) as Map<String, dynamic>;
      final hidden = <String, (BatteryHideReason, DateTime, bool)>{};
      for (final entry in decoded.entries) {
        if (!saved.contains(entry.key.toUpperCase())) continue;
        final value = entry.value;
        if (value is! List || value.length != 3) continue;
        final reason = _parseReason(value[0]);
        if (reason == null || value[1] is! int || value[2] is! bool) continue;
        hidden[entry.key] = (reason, DateTime.fromMillisecondsSinceEpoch(value[1] as int), value[2] as bool);
      }
      if (hidden.length != decoded.length) saveHiddenSince(hidden);
      return hidden;
    } catch (_) {
      return {};
    }
  }

  @override
  void saveHiddenSince(Map<String, (BatteryHideReason, DateTime, bool)> hidden) {
    try {
      final saved = _savedIds();
      SharedPreferencesUtil().saveString(
        hiddenSinceKey,
        jsonEncode({
          for (final entry in hidden.entries)
            if (saved.contains(entry.key.toUpperCase()))
              entry.key: [entry.value.$1.name, entry.value.$2.millisecondsSinceEpoch, entry.value.$3],
        }),
      );
    } catch (_) {}
  }

  static BatteryHideReason? _parseReason(Object? raw) {
    if (raw is! String) return null;
    for (final value in BatteryHideReason.values) {
      if (value.name == raw) return value;
    }
    return null;
  }

  static Set<String> _savedIds() => {
        for (final device in SharedPreferencesUtil().btDevices) device.id.toUpperCase(),
        SharedPreferencesUtil().btDevice.id.toUpperCase(),
      };
}
