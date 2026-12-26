// What a person chose about recording on this phone, kept when they leave an account.
// A missing value means "record" and "send", so losing one would undo the choice unasked.
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/capture/capture_policy.dart';
import 'package:omi/services/wals/legacy_pause_filter.dart';
import 'package:omi/utils/logger.dart';

/// The keys [SharedPreferencesUtil.clear] must leave in place, for the next account too: a paused
/// Omi stays paused until someone changes it. "Keep everything on this phone" belongs to the account that
/// chose it instead (`keep_on_phone.dart`).
Future<Set<String>> recordingChoicesToKeep() async {
  final util = SharedPreferencesUtil();
  final prefs = SharedPreferencesUtil.rawPreferences;
  if (prefs == null) return const {};

  // A phone recording borrows the shared pause while it runs. Leaving ends that recording, so the
  // choice from before it applies again.
  final before = prefs.get(CapturePolicy.beforePhoneRecordingKey(util.uid));
  if (before == 'muted' || before == 'open') {
    try {
      await util.setCaptureMuted(before == 'muted');
    } catch (error) {
      Logger.debug('Could not return to the earlier pause: ${error.runtimeType}');
    }
  }

  return {
    if (util.capturePolicy.muted) SharedPreferencesUtil.capturePolicyKey,
    // Without it a kept pause would look like one no pendant was told about, and go to the next one.
    SharedPreferencesUtil.pendantMuteRequestsKey,
    // Older pendants keep recording while paused; these say which of their sound to drop.
    LegacyPauseWindowStore.windowsPrefsKey,
    LegacyPauseWindowStore.knownLegacyDevicesPrefsKey,
  };
}
