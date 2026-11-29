// Pilot admission for fleet sync telemetry through the existing Omi flag store.
// Failed or unavailable flag refreshes keep the sender off.

import 'package:omi/utils/analytics/analytics_manager.dart';

abstract final class SyncBacklogFleetGate {
  static const enabledFlag = 'sync-backlog-fleet-snapshot';

  static bool get cached => AnalyticsManager().isBooleanFeatureEnabledCached(enabledFlag);

  static Future<bool> refresh() =>
      AnalyticsManager().refreshBooleanFeatureFlag(enabledFlag, requireSuccessfulReload: true);
}
