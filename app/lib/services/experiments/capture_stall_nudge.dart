import 'package:omi/utils/analytics/analytics_manager.dart';

/// The two states of the `capture-stall-nudge-v1` flag: `shadow` detects, records the day on
/// Mobile Device Health Daily and sends each episode's entry and clear as `Capture Stall Episode`,
/// `off` is today's behaviour. There is no state that shows anything:
/// David's 2026-12-04 ruling on SCA-6567 (15, 16) keeps capture stalls off Home, and any future
/// notice must first measure at most 5% of user-days in shadow.
enum CaptureStallNudgeMode { shadow, off }

/// SCA-6567 shadow switch and kill switch: one flag, `shadow` / `off`.
/// Read from the on-device Omi flag store. Nothing else is guaranteed to fill that store, so the
/// policy refreshes it (`GET /v1/flags`, evaluated in memory on the server) at most once per
/// [refreshInterval], only when a stall evaluation asks. Never resolved is `shadow`; an unreadable
/// read keeps the last resolved variant.
class CaptureStallNudgePolicy {
  static const killSwitchFlag = 'capture-stall-nudge-v1';

  /// How stale the store may be before an evaluation refreshes it; also how fast `off` takes hold.
  static const refreshInterval = Duration(hours: 1);
  static const _refreshTimeout = Duration(seconds: 6);

  CaptureStallNudgePolicy({
    Future<String?> Function(String key)? readVariant,
    Future<bool> Function()? refresh,
    DateTime Function()? now,
  })  : _readVariant = readVariant ?? AnalyticsManager().getFeatureFlagVariant,
        _refresh = refresh ?? (readVariant == null ? AnalyticsManager().reloadFeatureFlags : null),
        _now = now ?? DateTime.now;

  final Future<String?> Function(String key) _readVariant;
  final Future<bool> Function()? _refresh;
  final DateTime Function() _now;
  CaptureStallNudgeMode? _lastResolved;
  DateTime? _refreshedAt;

  /// Whether this process has ever resolved a variant; false means `shadow` is the fallback.
  bool get resolved => _lastResolved != null;

  /// Forgets the resolved variant, at account change: the flag store is cleared for the new
  /// identity, so an unreadable read must fall back to `shadow`, not the last account's answer.
  void reset() {
    _lastResolved = null;
    _refreshedAt = null;
  }

  Future<void> _maybeRefresh() async {
    final refresh = _refresh;
    if (refresh == null) return;
    final now = _now();
    final last = _refreshedAt;
    if (last != null && now.difference(last) < refreshInterval && !now.isBefore(last)) return;
    _refreshedAt = now;
    try {
      await refresh().timeout(_refreshTimeout);
    } catch (_) {
      // A failed refresh keeps the store's previous answer; the next interval tries again.
    }
  }

  /// `shadow` or `off`. The store answers null both for an unset flag and for a read it could not
  /// make (identity not settled, timeout), so null, a failed read, or a variant this build does
  /// not know all keep the last resolved mode; a process that never resolved one is `shadow`.
  Future<CaptureStallNudgeMode> mode() async {
    await _maybeRefresh();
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
