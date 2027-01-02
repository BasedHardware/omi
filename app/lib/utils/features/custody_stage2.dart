import 'package:omi/utils/analytics/analytics_manager.dart';

/// Roll back display and manual routing on the next read, without rewriting custody.
abstract final class CustodyStage2 {
  static const killSwitch = 'mobile-custody-stage2-owner-off';

  static bool get enabled => !AnalyticsManager().isBooleanFeatureEnabledCached(killSwitch);
}
