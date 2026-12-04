import 'package:omi/services/capture/capture_stall_notice.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// SCA-6567 kill switch and shadow switch: one multivariate flag, `live` / `shadow` / `off`.
/// Read from the on-device Omi flag store (cached; no new request). Never resolved is `shadow`, so
/// the shadow-first ramp holds for clients that cannot read the flag; an unreadable read keeps the
/// last resolved variant.
class CaptureStallNudgePolicy {
  static const killSwitchFlag = 'capture-stall-nudge-v1';

  CaptureStallNudgePolicy({Future<String?> Function(String key)? readVariant})
      : _readVariant = readVariant ?? AnalyticsManager().getFeatureFlagVariant;

  final Future<String?> Function(String key) _readVariant;
  CaptureStallNudgeMode? _lastResolved;

  /// Whether this process has ever resolved a variant; false means `shadow` is the fallback.
  bool get resolved => _lastResolved != null;

  /// `live`, `shadow` or `off`. The store answers null both for an unset flag and for a read it
  /// could not make (identity not settled, timeout), so null, a failed read, or a variant this
  /// build does not know all keep the last resolved mode; a process that never resolved one is
  /// `shadow` (panel F5, 2026-12-04): detection and the day record only, never the row.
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

  static CaptureStallNudgeMode? parse(String variant) => switch (variant.trim().toLowerCase()) {
        'live' => CaptureStallNudgeMode.live,
        'shadow' => CaptureStallNudgeMode.shadow,
        'off' => CaptureStallNudgeMode.off,
        _ => null,
      };
}
