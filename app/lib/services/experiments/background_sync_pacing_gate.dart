// Read the mobile kill switch for Wave 5B background sync pacing (SCA-7171):
// the one-pass-per-window background live-tail drain, the background sync-state
// publish interval and the 30-second ring-held pendant-tail drain.
import 'package:flutter/foundation.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// On by default. True on `mobile-bg-sync-pacing-off` returns every background
/// durable live tail to its own recording-transfer pass, publishes sync state
/// 100 ms after each WAL event and drains the pendant tail every 10 seconds.
/// Missing, unloaded or failing flag reads keep the pacing on.
abstract final class BackgroundSyncPacingGate {
  static const killSwitchFlag = 'mobile-bg-sync-pacing-off';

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
