// Own the server switches for orphan recovery. Recovery starts only after the
// server allows it; upload and deletion policy remain with the custody ledger.
import 'package:omi/utils/analytics/analytics_manager.dart';

/// Recovery runs only while the last flag answer has [enabledFlag] on and [killSwitchFlag] not on.
/// Flags not loaded, a missing key, an error or a failed refresh after an earlier yes all read as off.
class OrphanAudioRecoveryPolicy {
  static const enabledFlag = 'orphan_audio_recovery_on';
  static const killSwitchFlag = 'orphan_audio_recovery_off';

  static Future<bool> isOff() async => !await AnalyticsManager().currentAnswerAllows(enabledFlag, veto: killSwitchFlag);
}
