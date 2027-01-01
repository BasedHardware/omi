import 'package:flutter/foundation.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// Default-on remote switch for parking the live pendant uplink while locked (SCA-7154, SCA-9092).
///
/// Missing, unloaded, or unreadable flag state keeps parking enabled (`ops_kill` semantics).
/// Only an explicit `false` from the Omi flag store disables parking (which also disables
/// older released clients reading the same `locked_uplink_park` key).
abstract final class LockedUplinkParkGate {
  static const enabledFlag = 'locked_uplink_park';

  @visibleForTesting
  static bool? overrideForTesting;

  static bool enabled({bool? Function(String key)? readFlag}) {
    final override = overrideForTesting;
    if (override != null) return override;
    try {
      return (readFlag ?? AnalyticsManager().resolvedCachedBoolean)(enabledFlag) ?? true;
    } catch (_) {
      return true;
    }
  }
}
