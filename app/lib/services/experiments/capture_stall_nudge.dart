import 'package:omi/utils/analytics/analytics_manager.dart';

/// The two states of the `capture-stall-nudge-v1` flag: `shadow` detects and records the day on
/// Mobile Device Health Daily, `off` is today's behaviour. There is no state that shows anything:
/// David's 2026-12-04 ruling on SCA-6567 (15, 16) keeps capture stalls off Home, and any future
/// notice must first measure at most 5% of user-days in shadow.
enum CaptureStallNudgeMode { shadow, off }

/// SCA-6567 shadow switch and kill switch: one flag, `shadow` / `off`.
/// Read from the on-device Omi flag store (cached; no new request). Never resolved is `shadow`;
/// an unreadable read keeps the last resolved variant.
class CaptureStallNudgePolicy {
  static const killSwitchFlag = 'capture-stall-nudge-v1';

  CaptureStallNudgePolicy({Future<String?> Function(String key)? readVariant})
      : _readVariant = readVariant ?? AnalyticsManager().getFeatureFlagVariant;

  final Future<String?> Function(String key) _readVariant;
  CaptureStallNudgeMode? _lastResolved;

  /// Whether this process has ever resolved a variant; false means `shadow` is the fallback.
  bool get resolved => _lastResolved != null;

  /// Forgets the resolved variant, at account change: the flag store is cleared for the new
  /// identity, so an unreadable read must fall back to `shadow`, not the last account's answer.
  void reset() => _lastResolved = null;

  /// `shadow` or `off`. The store answers null both for an unset flag and for a read it could not
  /// make (identity not settled, timeout), so null, a failed read, or a variant this build does
  /// not know all keep the last resolved mode; a process that never resolved one is `shadow`.
  Future<CaptureStallNudgeMode> mode() async {
    final String? variant;
    try {
      variant = await _readVariant(killSwitchFlag);
    } catch (_) {
      return _lastResolved ?? CaptureStallNudgeMode.shadow;
    }
    final parsed = variant == null ? null : parse(variant);
    if (parsed == null) return _lastResolved ?? CaptureStallNudgeMode.shadow;
    _lastResolved = parsed;
    return parsed;
  }

  /// `live` is read as `shadow`: this build has no notice to show (SCA-6567 ruling 15).
  static CaptureStallNudgeMode? parse(String variant) => switch (variant.trim().toLowerCase()) {
        'shadow' || 'live' => CaptureStallNudgeMode.shadow,
        'off' => CaptureStallNudgeMode.off,
        _ => null,
      };
}
