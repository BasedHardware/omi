// Check CV1 tutorial access for the current session.
// Verify the pendant mute state before assigning the double-tap shortcut.
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/capture/capture_controller.dart';
import 'package:omi/services/capture/capture_mute_source.dart';
import 'package:omi/services/experiments/session_flag_request.dart';

abstract final class PendantRecordingChoice {
  static const enabledFlag = 'mobile-onboarding-recording-choice';
  static final access = SessionFlagRequest(enabledFlag);

  /// Only a confirmed choice can change the shortcut. Never resume a pendant
  /// if the user saw Continue instead of the explicit Resume action.
  static Future<bool> apply({
    required CaptureController capture,
    required SharedPreferencesUtil prefs,
    required String deviceId,
    required bool manual,
    required bool wasPaused,
    required bool Function() isCurrent,
    required Future<bool?> Function() readMuted,
    bool retry = false,
  }) async {
    bool ready() =>
        access.enabled &&
        isCurrent() &&
        prefs.omiButtonActionsEnabled &&
        capture.recordingDevice?.id == deviceId &&
        (capture.liveCaptureSource == 'omi' ||
            (retry && (manual || wasPaused) && capture.canRetryPendantControl(deviceId)));
    if (!ready() || capture.isPaused != wasPaused) return false;
    try {
      if (manual != wasPaused) {
        if (manual) {
          await capture.pauseDeviceRecording(source: CaptureMuteSource.deviceSettings);
        } else {
          await capture.resumeDeviceRecording(source: CaptureMuteSource.deviceSettings);
        }
      }
      if (!ready() || capture.isPaused != manual) return false;
      if (await readMuted().timeout(const Duration(seconds: 2)) != manual) return false;
      if (!ready() || capture.isPaused != manual) return false;
      if (!manual) return capture.liveCaptureSource == 'omi';
      if (capture.liveCaptureSource == null) {
        // Retry restored the mute without opening an audio session. A double
        // tap can now start the idle pendant through the normal Resume path.
        if (!await capture.restorePausedPendantButton(deviceId) || !ready()) return false;
      }
      return await prefs.saveDoubleTapAction(1);
    } catch (_) {
      // The choice screen stays open and offers a retry.
      return false;
    }
  }
}
