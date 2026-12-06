// SCA-6567: the capture-stall detector's local state. Two kinds of SharedPreferences rows, both
// fenced by `AnalyticsManager.identityEpoch` and dropped at identity retirement with the other
// `device_health_*` rows (DeviceHealthTelemetry.syncPolicy):
//
// - one progress-clock row, so the 6 h window survives process death;
// - one row per local day (pruned to 8 days), read by `Mobile Device Health Daily` at rollup; it
//   also remembers which capture-stall episodes were sent (capture_stall_episode.dart).
//
// Nothing here leaves the device except through that existing daily event, and only whether a
// condition held or cleared that day: the sent marks never do.

import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/services/capture/capture_stall_detector.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// How the day's evaluations ran: `shadow` is flag-resolved; `unresolved` is the fallback of a
/// process that never read the flag, which the shadow read must not count.
enum CaptureStallDayVariant { shadow, unresolved }

/// What one local day saw. Merged monotonically: a flag never goes back to false within a day.
@immutable
class CaptureStallDay {
  const CaptureStallDay({
    required this.variant,
    this.phoneFired = false,
    this.deviceFired = false,
    this.phoneCleared24h = false,
    this.deviceCleared24h = false,
    this.phoneEntrySent = false,
    this.deviceEntrySent = false,
    this.phoneClearSent = false,
    this.deviceClearSent = false,
  });

  final CaptureStallDayVariant variant;

  /// Condition A held at an evaluation that day.
  final bool phoneFired;

  /// Condition B held at an evaluation that day.
  final bool deviceFired;

  /// A condition A episode that started this day was cleared by an upload within 24 h, as known
  /// by the day's emit. A lapse (offline, retries running out) is never a clearance.
  final bool phoneCleared24h;

  /// A condition B episode that started this day was cleared by the device draining within 24 h.
  /// A disconnect is never a clearance.
  final bool deviceCleared24h;

  /// Whether this day already sent each condition's entry and its clear (`Capture Stall Episode`),
  /// each at most once a day. Local only: never part of the daily event.
  final bool phoneEntrySent;
  final bool deviceEntrySent;
  final bool phoneClearSent;
  final bool deviceClearSent;

  CaptureStallDay merge(CaptureStallDay other) => CaptureStallDay(
        // The strongest resolution seen wins, so one fallback evaluation does not hide a shadow day.
        variant: variant.index <= other.variant.index ? variant : other.variant,
        phoneFired: phoneFired || other.phoneFired,
        deviceFired: deviceFired || other.deviceFired,
        phoneCleared24h: phoneCleared24h || other.phoneCleared24h,
        deviceCleared24h: deviceCleared24h || other.deviceCleared24h,
        phoneEntrySent: phoneEntrySent || other.phoneEntrySent,
        deviceEntrySent: deviceEntrySent || other.deviceEntrySent,
        phoneClearSent: phoneClearSent || other.phoneClearSent,
        deviceClearSent: deviceClearSent || other.deviceClearSent,
      );

  Map<String, Object> toJson() => {
        'variant': variant.name,
        'phone': phoneFired,
        'device': deviceFired,
        'phone_cleared_24h': phoneCleared24h,
        'device_cleared_24h': deviceCleared24h,
        'phone_entry_sent': phoneEntrySent,
        'device_entry_sent': deviceEntrySent,
        'phone_clear_sent': phoneClearSent,
        'device_clear_sent': deviceClearSent,
      };

  static CaptureStallDay? fromJson(Map<dynamic, dynamic> json) {
    final variant = CaptureStallDayVariant.values.where((v) => v.name == json['variant']).firstOrNull;
    if (variant == null) return null;
    return CaptureStallDay(
      variant: variant,
      phoneFired: json['phone'] == true,
      deviceFired: json['device'] == true,
      phoneCleared24h: json['phone_cleared_24h'] == true,
      deviceCleared24h: json['device_cleared_24h'] == true,
      phoneEntrySent: json['phone_entry_sent'] == true,
      deviceEntrySent: json['device_entry_sent'] == true,
      phoneClearSent: json['phone_clear_sent'] == true,
      deviceClearSent: json['device_clear_sent'] == true,
    );
  }

  /// Properties merged into `Mobile Device Health Daily` (legacy map fields on the existing
  /// envelope; the typed registry refuses a second row on that wire name).
  Map<String, Object> toDailyProperties() => {
        'capture_stall_variant': variant.name,
        'capture_stall_phone_fired': phoneFired,
        'capture_stall_device_fired': deviceFired,
        'capture_stall_phone_cleared_24h': phoneCleared24h,
        'capture_stall_device_cleared_24h': deviceCleared24h,
      };

  @override
  bool operator ==(Object other) =>
      other is CaptureStallDay &&
      other.variant == variant &&
      other.phoneFired == phoneFired &&
      other.deviceFired == deviceFired &&
      other.phoneCleared24h == phoneCleared24h &&
      other.deviceCleared24h == deviceCleared24h &&
      other.phoneEntrySent == phoneEntrySent &&
      other.deviceEntrySent == deviceEntrySent &&
      other.phoneClearSent == phoneClearSent &&
      other.deviceClearSent == deviceClearSent;

  @override
  int get hashCode => Object.hash(variant, phoneFired, deviceFired, phoneCleared24h, deviceCleared24h, phoneEntrySent,
      deviceEntrySent, phoneClearSent, deviceClearSent);
}

/// The detector's persistence. [memory] for tests and platforms without preferences.
abstract class CaptureStallLedger {
  factory CaptureStallLedger.memory() = _MemoryCaptureStallLedger;
  factory CaptureStallLedger.preferences() = _PreferencesCaptureStallLedger;

  Future<CaptureStallClocks?> loadClocks();
  Future<void> saveClocks(CaptureStallClocks clocks);
  Future<void> markDay(DateTime day, CaptureStallDay mark);
  Future<CaptureStallDay?> dayRecord(DateTime day);
  Future<void> clear();

  static const String keyPrefix = 'device_health_capture_stall_';
  static const String clocksKey = '${keyPrefix}clocks';
  static const String dayKeyPrefix = '${keyPrefix}day_';
  static const int keptDays = 8;

  static String dayKey(DateTime day) {
    String two(int n) => n.toString().padLeft(2, '0');
    return '$dayKeyPrefix${day.year}-${two(day.month)}-${two(day.day)}';
  }

  /// The rollup's read: the day row for [day] written under [identityEpoch], or null when that
  /// day was never evaluated (flag off, no event, another identity) — unobserved, never false.
  static CaptureStallDay? readDay(SharedPreferences prefs, DateTime day, int identityEpoch) {
    try {
      final raw = prefs.getString(dayKey(day));
      if (raw == null) return null;
      final json = jsonDecode(raw);
      if (json is! Map || json['identity_epoch'] != identityEpoch) return null;
      return CaptureStallDay.fromJson(json);
    } catch (_) {
      return null;
    }
  }
}

class _MemoryCaptureStallLedger implements CaptureStallLedger {
  CaptureStallClocks? _clocks;
  final Map<String, CaptureStallDay> _days = {};

  @override
  Future<CaptureStallClocks?> loadClocks() async => _clocks;

  @override
  Future<void> saveClocks(CaptureStallClocks clocks) async => _clocks = clocks;

  @override
  Future<void> markDay(DateTime day, CaptureStallDay mark) async {
    final key = CaptureStallLedger.dayKey(day);
    final existing = _days[key];
    _days[key] = existing == null ? mark : existing.merge(mark);
  }

  @override
  Future<CaptureStallDay?> dayRecord(DateTime day) async => _days[CaptureStallLedger.dayKey(day)];

  @override
  Future<void> clear() async {
    _clocks = null;
    _days.clear();
  }
}

class _PreferencesCaptureStallLedger implements CaptureStallLedger {
  // Last value written per key in this process: repeated evaluations that change nothing write nothing.
  final Map<String, String> _written = {};

  static Future<SharedPreferences?> _prefs() async {
    try {
      ServicesBinding.instance;
      return await SharedPreferences.getInstance();
    } catch (_) {
      return null;
    }
  }

  Future<void> _write(SharedPreferences prefs, String key, Map<String, Object?> value, int epoch) async {
    final encoded = jsonEncode({...value, 'identity_epoch': epoch});
    if (_written[key] == encoded) return;
    // Product-analytics opt-out stops local device-health rows too, as for the outage writers.
    if (!AnalyticsManager.deviceHealthRecordingEnabled) return;
    // A retirement between the read and this write must not leave the old identity's row behind.
    if (epoch != AnalyticsManager.identityEpoch) return;
    // Remembered only once stored, so a failed write is tried again by the next evaluation.
    if (await prefs.setString(key, encoded)) _written[key] = encoded;
  }

  @override
  Future<CaptureStallClocks?> loadClocks() async {
    final prefs = await _prefs();
    if (prefs == null) return null;
    try {
      final raw = prefs.getString(CaptureStallLedger.clocksKey);
      if (raw == null) return null;
      final json = jsonDecode(raw);
      if (json is! Map || json['identity_epoch'] != AnalyticsManager.identityEpoch) return null;
      return CaptureStallClocks.fromJson(json);
    } catch (_) {
      return null;
    }
  }

  @override
  Future<void> saveClocks(CaptureStallClocks clocks) async {
    final epoch = AnalyticsManager.identityEpoch;
    final prefs = await _prefs();
    if (prefs == null) return;
    await _write(prefs, CaptureStallLedger.clocksKey, clocks.toJson(), epoch);
  }

  @override
  Future<void> markDay(DateTime day, CaptureStallDay mark) async {
    final epoch = AnalyticsManager.identityEpoch;
    final prefs = await _prefs();
    if (prefs == null) return;
    final key = CaptureStallLedger.dayKey(day);
    final existing = CaptureStallLedger.readDay(prefs, day, epoch);
    final merged = existing == null ? mark : existing.merge(mark);
    if (existing == null) await _prune(prefs, day);
    await _write(prefs, key, merged.toJson(), epoch);
  }

  @override
  Future<CaptureStallDay?> dayRecord(DateTime day) async {
    final prefs = await _prefs();
    if (prefs == null) return null;
    return CaptureStallLedger.readDay(prefs, day, AnalyticsManager.identityEpoch);
  }

  /// Keeps [CaptureStallLedger.keptDays] local days, the daily event's catch-up window plus one.
  Future<void> _prune(SharedPreferences prefs, DateTime today) async {
    final oldest =
        CaptureStallLedger.dayKey(DateTime(today.year, today.month, today.day - CaptureStallLedger.keptDays));
    for (final key in prefs.getKeys().where((k) => k.startsWith(CaptureStallLedger.dayKeyPrefix)).toList()) {
      if (key.compareTo(oldest) <= 0) {
        _written.remove(key);
        await prefs.remove(key);
      }
    }
  }

  @override
  Future<void> clear() async {
    _written.clear();
    final prefs = await _prefs();
    if (prefs == null) return;
    for (final key in prefs.getKeys().where((k) => k.startsWith(CaptureStallLedger.keyPrefix)).toList()) {
      await prefs.remove(key);
    }
  }
}
