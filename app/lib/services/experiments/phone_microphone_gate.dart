// Reads the operational kill switch for explicit phone-microphone capture.
// The controller also retains the last resolved value across offline starts.
import 'package:omi/utils/analytics/analytics_manager.dart';

class PhoneMicrophoneGate {
  static const killSwitchFlag = 'mobile-phone-mic-disabled';

  static bool get cachedDisabled => AnalyticsManager().isBooleanFeatureEnabledCached(killSwitchFlag);

  static Future<bool?> refresh() => AnalyticsManager().resolvedBooleanFeatureFlag(killSwitchFlag, refresh: true);
}
