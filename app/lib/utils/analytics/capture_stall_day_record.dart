import 'dart:convert';

/// The per-install, per-day record behind the capture-stall fields on `Mobile
/// Device Health Daily` (SCA-6567). Aggregates only: it holds booleans, times
/// and closed enum names — no recording ids, no audio, no user content.
///
/// The detector writes one record per local day, pruned to [keepDays] like the
/// outage records. The daily event reads the record for the day it rolls up, so
/// a day is measured only when its record exists: a day recorded under another
/// identity, before this build, or with detection off contributes nothing and
/// is never read as "no stall".
class CaptureStallDayRecord {
  CaptureStallDayRecord._();

  static const String dayKeyPrefix = 'capture_stall_day_';
  static const String epochKey = 'identity_epoch';
  static const int keepDays = 8;

  /// How long a stall must clear within for the clearance to count.
  static const Duration clearanceWindow = Duration(hours: 24);

  static String dayKey(DateTime moment) {
    final month = moment.month.toString().padLeft(2, '0');
    final day = moment.day.toString().padLeft(2, '0');
    return '$dayKeyPrefix${moment.year}-$month-$day';
  }

  /// The event properties for a day's stored record, or null when the install
  /// recorded nothing for that day under [identityEpoch].
  static Map<String, Object>? fieldsFrom(String? raw, {required int identityEpoch}) {
    if (raw == null || raw.isEmpty) return null;
    try {
      final record = jsonDecode(raw);
      if (record is! Map || record[epochKey] != identityEpoch) return null;
      final variant = record['variant'];
      if (variant is! String) return null;
      final kinds = record['kinds'];
      final hasPhone = kinds is Map && kinds['phone'] is Map;
      final hasDevice = kinds is Map && kinds['device'] is Map;
      final entries = kinds is Map ? kinds.values.whereType<Map>().toList() : const <Map>[];
      final fired = hasPhone || hasDevice;
      final kind = !fired
          ? 'none'
          : hasPhone && hasDevice
              ? 'both'
              : hasPhone
                  ? 'phone'
                  : 'device';
      // Unobserved either way stays absent: an unknown outcome is never a failure.
      // A day keeps one entry per queue, so a stall observed holding past the
      // window is also kept on the day itself, where a later stall cannot
      // replace it.
      bool? cleared;
      if (fired) {
        final outcomes = entries.map(_clearedWithin).toList();
        if (record['held_late'] == true || outcomes.contains(false)) {
          cleared = false;
        } else if (outcomes.every((outcome) => outcome == true)) {
          cleared = true;
        }
      }
      return {
        'capture_stall_variant': variant,
        'capture_stall_fired': fired,
        'capture_stall_shown': fired && record['shown'] == true && variant == 'live',
        'capture_stall_kind': kind,
        if (cleared != null) 'capture_stall_cleared_24h': cleared,
      };
    } on FormatException {
      return null;
    } on TypeError {
      return null;
    }
  }

  /// True when the stall was observed cleared within the window, false when it
  /// was observed still holding or cleared late, null when neither was observed.
  static bool? _clearedWithin(Map entry) {
    final since = entry['since'];
    if (since is! int) return null;
    if (entry['still_24h'] == true) return false;
    final clearedAt = entry['cleared_at'];
    if (clearedAt is! int) return null;
    return clearedAt - since < clearanceWindow.inMilliseconds;
  }
}
