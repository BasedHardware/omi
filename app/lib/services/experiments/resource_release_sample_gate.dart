// Account targeting for release measurements under the existing product analytics preference.
import 'package:omi/utils/analytics/analytics_manager.dart';

abstract final class ResourceReleaseSampleGate {
  static const enabledFlag = 'mobile-resource-release-samples';

  static bool get cached => AnalyticsManager().isBooleanFeatureEnabledCached(enabledFlag);

  static Future<bool> refresh() =>
      AnalyticsManager().refreshBooleanFeatureFlag(enabledFlag, requireSuccessfulReload: true);
}
