// Own the server switches for orphan recovery. Recovery starts only after the
// server allows it; upload and deletion policy remain with the custody ledger.
import 'package:omi/utils/analytics/analytics_manager.dart';

/// Recovery runs only while [enabledFlag] reads true and [killSwitchFlag] does not.
/// Flags not loaded, a failed request, a missing key or an error all read as off.
class OrphanAudioRecoveryPolicy {
  static const enabledFlag = 'orphan_audio_recovery_on';
  static const killSwitchFlag = 'orphan_audio_recovery_off';

  static Future<bool> isOff() async {
    try {
      final analytics = AnalyticsManager();
      // First, so the kill switch below is read from flags that are loaded.
      if (!await analytics.isFeatureEnabled(enabledFlag)) return true;
      return await analytics.isFeatureEnabled(killSwitchFlag);
    } catch (_) {
      return true;
    }
  }
}
