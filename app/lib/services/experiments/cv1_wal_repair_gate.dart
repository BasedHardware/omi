// Runtime rollback for the on-device repair of refused CV1 legacy-ring
// recordings (SCA-6839). Missing or false keeps the repair on.
import 'package:flutter/foundation.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

abstract final class Cv1WalRepairGate {
  static const killSwitchFlag = 'mobile-cv1-wal-repair-off';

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
