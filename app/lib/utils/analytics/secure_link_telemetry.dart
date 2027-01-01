// Local daily counters for Bluetooth link-readiness outcomes.
//
// Persisted per device and local calendar day in SharedPreferences under keys
// fenced by `AnalyticsManager.identityEpoch` and dropped at identity/consent
// retirement alongside the other `device_health_*` rows
// (`DeviceHealthTelemetry.syncPolicy`).
//
// Nothing leaves the device except through the existing `Mobile Device Health
// Daily` aggregate event. The local device id is used only as a storage key and
// is never emitted. Days with no recorded outcomes omit these fields entirely.

import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/device_health_telemetry.dart';

/// Closed vocabulary of Bluetooth link-readiness attempt outcomes.
enum SecureLinkOutcome {
  admitted('admitted'),
  staleKey('stale_key'),
  refused('refused'),
  cancelled('cancelled'),
  timeout('timeout'),
  failed('failed'),
  featuresUnreadable('features_unreadable');

  const SecureLinkOutcome(this.wireName);

  final String wireName;

  static final Map<String, SecureLinkOutcome> _byWireName = {
    for (final value in SecureLinkOutcome.values) value.wireName: value,
  };

  static SecureLinkOutcome? fromWireName(Object? raw) => raw is String ? _byWireName[raw] : null;
}

/// Aggregated link-readiness counts for one device on one local calendar day.
@immutable
class SecureLinkDayRecord {
  SecureLinkDayRecord({required Map<SecureLinkOutcome, int> counts, this.maxSecondsToAdmit})
      : counts = Map<SecureLinkOutcome, int>.unmodifiable({
          for (final outcome in SecureLinkOutcome.values)
            if ((counts[outcome] ?? 0) > 0) outcome: counts[outcome]!,
        });

  /// Positive outcome counts keyed by closed [SecureLinkOutcome].
  final Map<SecureLinkOutcome, int> counts;

  /// Maximum admission duration (whole seconds) observed across `admitted`
  /// outcomes on this day, or null when no admission duration was recorded.
  final int? maxSecondsToAdmit;

  bool get isEmpty => counts.isEmpty;

  /// Properties merged into `Mobile Device Health Daily`.
  ///
  /// Only non-zero outcome counters are included, matching `disconnects_by_reason`
  /// and `device_resets_by_reason`. Returns an empty map if [counts] is empty.
  Map<String, Object> toDailyProperties() {
    if (counts.isEmpty) return const {};
    final outcomes = <String, int>{
      for (final outcome in SecureLinkOutcome.values)
        if ((counts[outcome] ?? 0) > 0) outcome.wireName: counts[outcome]!,
    };
    return {
      'secure_link_outcomes': Map<String, int>.unmodifiable(outcomes),
      if (maxSecondsToAdmit != null && (counts[SecureLinkOutcome.admitted] ?? 0) > 0)
        'max_seconds_to_admit': maxSecondsToAdmit!,
    };
  }

  Map<String, Object> toJson() => {
        'outcomes': {for (final entry in counts.entries) entry.key.wireName: entry.value},
        if (maxSecondsToAdmit != null && (counts[SecureLinkOutcome.admitted] ?? 0) > 0)
          'max_seconds_to_admit': maxSecondsToAdmit!,
      };

  static SecureLinkDayRecord? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final rawOutcomes = raw['outcomes'];
    if (rawOutcomes is! Map) return null;
    final parsed = <SecureLinkOutcome, int>{};
    for (final entry in rawOutcomes.entries) {
      final outcome = SecureLinkOutcome.fromWireName(entry.key);
      final count = entry.value;
      if (outcome == null || count is! int || count <= 0) continue;
      parsed[outcome] = count;
    }
    if (parsed.isEmpty) return null;
    int? maxSeconds;
    final rawMax = raw['max_seconds_to_admit'];
    if (rawMax is int && rawMax >= 0 && (parsed[SecureLinkOutcome.admitted] ?? 0) > 0) {
      maxSeconds = rawMax.clamp(0, SecureLinkTelemetry.maxSecondsToAdmitCap);
    }
    return SecureLinkDayRecord(counts: parsed, maxSecondsToAdmit: maxSeconds);
  }
}

/// Persists and reads per-device daily link-readiness counters for
/// `Mobile Device Health Daily`.
class SecureLinkTelemetry {
  static const String keyPrefix = 'device_health_secure_link_';
  static const int keptDays = 8;
  static const int maxSecondsToAdmitCap = 86400;

  static Future<void> _storageWrite = Future.value();

  /// Resolves when all link-readiness writes queued so far have settled.
  static Future<void> get settled => _storageWrite;

  static String storageKey(String deviceId) => '$keyPrefix${deviceId.trim().toUpperCase()}';

  static String dayKey(DateTime day) {
    String two(int n) => n.toString().padLeft(2, '0');
    return '${day.year.toString().padLeft(4, '0')}-${two(day.month)}-${two(day.day)}';
  }

  static bool get _hasBinding {
    try {
      ServicesBinding.instance;
      return true;
    } on FlutterError {
      return false;
    } on TypeError {
      return false;
    }
  }

  static Future<SharedPreferences?> _availablePreferences() async {
    if (!_hasBinding) return null;
    try {
      return await SharedPreferences.getInstance();
    } catch (_) {
      return null;
    }
  }

  /// Records one link-readiness [outcome] for [deviceId] on the local calendar
  /// day of [at] (defaults to `DateTime.now()`).
  ///
  /// [timeToAdmit] is recorded only for [SecureLinkOutcome.admitted] when
  /// non-negative, updating the day's `max_seconds_to_admit`.
  static Future<void> recordOutcome(String deviceId, SecureLinkOutcome outcome, {Duration? timeToAdmit, DateTime? at}) {
    final normalizedId = deviceId.trim();
    if (normalizedId.isEmpty) return Future.value();
    if (!AnalyticsManager.deviceHealthRecordingEnabled) return Future.value();
    final epoch = AnalyticsManager.identityEpoch;
    final policy = DeviceHealthTelemetry.policySettled;
    final key = storageKey(normalizedId);
    final timestamp = (at ?? DateTime.now()).toLocal();
    final currentDay = DateTime(timestamp.year, timestamp.month, timestamp.day);
    final currentDayKey = dayKey(currentDay);
    final admittedSeconds = outcome == SecureLinkOutcome.admitted && timeToAdmit != null && !timeToAdmit.isNegative
        ? timeToAdmit.inSeconds.clamp(0, maxSecondsToAdmitCap)
        : null;

    final next = _storageWrite.catchError((Object _) {}).then((_) async {
      await policy.catchError((Object _) {});
      if (!AnalyticsManager.deviceHealthRecordingEnabled || epoch != AnalyticsManager.identityEpoch) return;
      final prefs = await _availablePreferences();
      if (prefs == null) return;
      if (!AnalyticsManager.deviceHealthRecordingEnabled || epoch != AnalyticsManager.identityEpoch) return;

      try {
        Map<String, dynamic> stored = {};
        final raw = prefs.getString(key);
        if (raw != null) {
          final decoded = jsonDecode(raw);
          if (decoded is Map && decoded['identity_epoch'] == epoch) {
            stored = Map<String, dynamic>.from(decoded);
          }
        }

        final rawDays = stored['days'];
        final days = <String, Map<String, Object>>{};
        if (rawDays is Map) {
          for (final entry in rawDays.entries) {
            if (entry.key is! String) continue;
            final existingRecord = SecureLinkDayRecord.fromJson(entry.value);
            if (existingRecord != null && !existingRecord.isEmpty) {
              days[entry.key as String] = existingRecord.toJson();
            }
          }
        }

        final existingToday = SecureLinkDayRecord.fromJson(days[currentDayKey]);
        final nextCounts = Map<SecureLinkOutcome, int>.from(existingToday?.counts ?? const {});
        nextCounts[outcome] = (nextCounts[outcome] ?? 0) + 1;
        int? nextMax = existingToday?.maxSecondsToAdmit;
        if (admittedSeconds != null && (nextMax == null || admittedSeconds > nextMax)) {
          nextMax = admittedSeconds;
        }
        days[currentDayKey] = SecureLinkDayRecord(counts: nextCounts, maxSecondsToAdmit: nextMax).toJson();

        _pruneDays(days, currentDay);

        if (!AnalyticsManager.deviceHealthRecordingEnabled || epoch != AnalyticsManager.identityEpoch) return;
        await prefs.setString(key, jsonEncode({'identity_epoch': epoch, 'days': days}));
      } catch (_) {
        // Telemetry must never break BLE flows.
      }
    }).catchError((Object _) {});

    _storageWrite = next;
    return next;
  }

  /// Reads the aggregated counters for [deviceId] on [day] under
  /// [identityEpoch], or returns null when no outcomes were recorded for that
  /// device, day, and identity (unobserved / unused).
  static SecureLinkDayRecord? readDay(SharedPreferences prefs, String deviceId, DateTime day, int identityEpoch) {
    final normalizedId = deviceId.trim();
    if (normalizedId.isEmpty) return null;
    try {
      final raw = prefs.getString(storageKey(normalizedId));
      if (raw == null) return null;
      final decoded = jsonDecode(raw);
      if (decoded is! Map || decoded['identity_epoch'] != identityEpoch) return null;
      final days = decoded['days'];
      if (days is! Map) return null;
      final record = SecureLinkDayRecord.fromJson(days[dayKey(day)]);
      if (record == null || record.isEmpty) return null;
      return record;
    } catch (_) {
      return null;
    }
  }

  static void _pruneDays(Map<String, Map<String, Object>> days, DateTime today) {
    final todayKey = dayKey(today);
    final oldestCutoff = dayKey(DateTime(today.year, today.month, today.day - keptDays));
    days.removeWhere((k, _) => k.compareTo(oldestCutoff) <= 0 || k.compareTo(todayKey) > 0);
    if (days.length > keptDays) {
      final sortedKeys = days.keys.toList()..sort();
      for (final stale in sortedKeys.take(days.length - keptDays)) {
        days.remove(stale);
      }
    }
  }
}
