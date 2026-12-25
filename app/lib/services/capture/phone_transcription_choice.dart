import 'package:omi/backend/preferences.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';

/// A free plan's choice to transcribe on this phone, made at the monthly cloud cap.
///
/// The choice is permanent (David, 2026-11-16): it stays after the monthly reset until the reader
/// switches back in Settings › Transcription, and only a paid plan releases it automatically, unless
/// the reader picked "This phone" in Settings themselves. It is stored as the persisted on-device
/// Custom STT config plus a pin naming exactly that config, so a later release never touches a Custom
/// STT the reader set up themselves.
abstract final class PhoneTranscriptionChoice {
  /// True when the persisted STT config is the pinned free-plan phone choice.
  static bool isPinned(SharedPreferencesUtil p) {
    final pin = p.paywallOnDeviceSttConfigId;
    if (pin.isEmpty) return false;
    final config = p.customSttConfig;
    return config.provider == SttProvider.onDeviceWhisper && config.sttConfigId == pin;
  }

  static bool isChosenByHand(SharedPreferencesUtil p) =>
      isPinned(p) && p.phoneSttChosenByHand == p.customSttConfig.sttConfigId;

  /// Persists [config] as the phone choice and pins it. Raw audio stays on the phone. [byHand]: the
  /// reader picked it in Settings, so a paid plan does not end it.
  static Future<CustomSttConfig> adopt(CustomSttConfig config, SharedPreferencesUtil p, {bool byHand = false}) async {
    final persisted = CustomSttConfig.fromJson(config.copyWith(sendRawAudioToOmi: false).toJson());
    await p.saveCustomSttConfig(persisted);
    p.paywallOnDeviceSttConfigId = persisted.sttConfigId;
    p.phoneSttChosenByHand = byHand ? persisted.sttConfigId : '';
    return persisted;
  }

  /// Ends the pin, and returns to Omi's cloud transcription when the pinned choice is still the
  /// persisted config and not [isChosenByHand]. Returns true when the persisted config changed.
  static Future<bool> release(SharedPreferencesUtil p) async {
    final changed = isPinned(p) && !isChosenByHand(p);
    if (changed) await p.saveCustomSttConfig(CustomSttConfig.defaultConfig);
    if (p.paywallOnDeviceSttConfigId.isNotEmpty) p.paywallOnDeviceSttConfigId = '';
    if (p.phoneSttChosenByHand.isNotEmpty) p.phoneSttChosenByHand = '';
    return changed;
  }
}
