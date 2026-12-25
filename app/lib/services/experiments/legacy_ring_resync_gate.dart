// Read the mobile kill switch for the CV1 3.0.20/3.0.21 legacy ring resync.
import 'package:flutter/foundation.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// On by default. True on `mobile-ring-legacy-resync-off` returns legacy reads to
/// the unvalidated parser. Missing, unloaded or failing flag reads keep the resync,
/// which leaves an aligned read byte-identical.
abstract final class LegacyRingResyncGate {
  static const killSwitchFlag = 'mobile-ring-legacy-resync-off';

  @visibleForTesting
  static bool Function(String)? readFlag;

  static bool get enabled {
    try {
      return !(readFlag ?? AnalyticsManager().isBooleanFeatureEnabledCached)(killSwitchFlag);
    } catch (_) {
      return true;
    }
  }
}
