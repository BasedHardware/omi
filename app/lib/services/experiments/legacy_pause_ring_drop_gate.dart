// Read the mobile kill switch for dropping legacy CV1 ring audio captured
// while the user had capture paused (SCA-7060).
import 'package:flutter/foundation.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// On by default. True on `mobile-legacy-pause-ring-drop-off` restores
/// legacy ring sync to persisting all ring records regardless of mobile pause
/// windows. Missing, unloaded or failing flag reads keep the filter on.
abstract final class LegacyPauseRingDropGate {
  static const killSwitchFlag = 'mobile-legacy-pause-ring-drop-off';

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
