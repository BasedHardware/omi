import 'package:omi/utils/analytics/analytics_manager.dart';

/// Applies only after locked_uplink_park admission. Missing means native enabled.
abstract final class NativeLockedBgPark {
  static const killSwitchFlag = 'native_locked_bg_park_off';

  static bool get disabled => AnalyticsManager().isBooleanFeatureEnabledCached(killSwitchFlag);
}
