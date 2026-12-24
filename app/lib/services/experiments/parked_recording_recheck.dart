// Read the mobile rollback flag for reopening recordings an earlier build stopped for good.
import 'package:flutter/foundation.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// On: a file parked without a stored reason gets one permission check, and an allowed file retries daily.
/// Off: it stays parked. Files already reopened keep their daily retry.
abstract final class ParkedRecordingRecheck {
  static const killSwitchFlag = 'mobile-parked-recording-recheck-off';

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
