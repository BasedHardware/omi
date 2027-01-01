// Read the mobile rollback flag for the retry of recordings a 503 keeps refusing.
import 'package:flutter/foundation.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// On: a 503 never parks a recording; past 72 hours it retries once a day.
/// Off: a 503 at least 72 hours after the first refusal parks it for good.
abstract final class WalTemporary503Retry {
  static const killSwitchFlag = 'mobile-wal-temporary-503-retry-off';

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
