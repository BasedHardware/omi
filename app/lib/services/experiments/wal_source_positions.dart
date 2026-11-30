// Read the mobile rollback flag for source-position capture and upload.
// Streaming and WAL producers share this cached decision.
import 'package:flutter/foundation.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

abstract final class WalSourcePositions {
  static const killSwitchFlag = 'mobile-wal-source-positions-off';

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
