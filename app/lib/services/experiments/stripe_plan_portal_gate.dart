import 'package:flutter/foundation.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// Rollback to the original plan picker. A missing flag keeps management available.
abstract final class StripePlanPortalGate {
  static const killSwitchFlag = 'mobile-stripe-plan-portal-off';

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
