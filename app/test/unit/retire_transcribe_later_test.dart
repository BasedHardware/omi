import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/utils/batch_recording.dart';

/// Transcribe Later is retired (SCA-4440): startup turns the opt-in off, and what it already kept
/// stays held for the user by its file marker, not by the preference.
void main() {
  test('startup turns a kept-on Transcribe Later off, and an onboarding suspension with it', () async {
    SharedPreferences.setMockInitialValues({'batchModeEnabled': true, 'batchModeSuspendedForOnboarding': true});
    await SharedPreferencesUtil.init();
    final prefs = SharedPreferencesUtil();

    expect(prefs.retireTranscribeLater(), isTrue);
    expect(prefs.batchModeEnabled, isFalse);
    expect(prefs.batchModeSuspendedForOnboarding, isFalse);
    expect(prefs.retireTranscribeLater(), isFalse, reason: 'a second launch has nothing to retire');
  });

  test('recordings kept with Transcribe Later stay held for the user once it is off', () async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    expect(SharedPreferencesUtil().batchModeEnabled, isFalse);

    for (final marker in [batchRecordingDevice, phoneBatchRecordingDevice]) {
      final info = BatchRecordingInfo.fromFileName('audio_${marker}_opus_16000_1_fs160_1764460800.bin');
      expect(info?.holdForUser, isTrue, reason: marker);
    }
    final auto =
        BatchRecordingInfo.fromFileName('audio_${phoneBatchAutoRecordingDevice}_opus_16000_1_fs160_1764460800.bin');
    expect(auto?.holdForUser, isFalse);
  });
}
