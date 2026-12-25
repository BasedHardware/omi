import 'package:flutter/foundation.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// Scheduling only. The existing locked_uplink_park and native park gates still own admission.
abstract final class LockedParkV2 {
  static const killSwitchFlag = 'locked_park_v2_off';

  @visibleForTesting
  static bool? disabledForTesting;

  static bool get enabled => !(disabledForTesting ?? AnalyticsManager().isBooleanFeatureEnabledCached(killSwitchFlag));
}
