// Separate admission for identified product analytics from the anonymous fleet pilot.
import 'package:omi/services/experiments/sync_backlog_fleet_gate.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

abstract final class ResourceReleaseSampleGate {
  static const enabledFlag = 'mobile-resource-release-samples';

  static bool get cached =>
      SyncBacklogFleetGate.cached && AnalyticsManager().isBooleanFeatureEnabledCached(enabledFlag);
}
