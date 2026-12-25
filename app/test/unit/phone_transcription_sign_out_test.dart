// "This phone" in Settings > Transcription is a choice about where sound goes. It must hold after a
// sign-out: without it, new sound goes to Omi's servers.
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/services/capture/stt_mode_resolver.dart';
import 'package:omi/services/freemium_transcription_service.dart';

const _onPhone = CustomSttConfig(provider: SttProvider.onDeviceWhisper, language: 'de', sendRawAudioToOmi: false);

/// The ways off an account. Account deletion uses the same full reset as Use a Different Account.
final _leave = <String, Future<void> Function()>{
  'sign out': clearPreferencesForSignOut,
  'use a different account': () async => SharedPreferencesUtil().clear(),
};

/// The decision capture makes before it opens a socket.
Future<SttModeDecision> _nextRecording() => SttModeResolver(
      flagReader: () => false,
      killSwitchReader: () async => false,
      readinessReader: ({String? language}) async => FreemiumReadiness.ready,
    ).decide(persistedCustomStt: SharedPreferencesUtil().customSttConfig, codec: BleAudioCodec.opus);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
  });

  for (final MapEntry(key: name, value: leave) in _leave.entries) {
    for (final uid in ['owner', 'someone-else']) {
      test('$name, sign in as $uid: new sound is still transcribed on the phone', () async {
        await SharedPreferencesUtil().saveCustomSttConfig(_onPhone);
        await leave();
        await SharedPreferencesUtil.init();
        SharedPreferencesUtil().uid = uid;

        final decision = await _nextRecording();
        expect(decision.opensManagedOmiSocket, isFalse);
        expect(decision.transcribesOnPhone, isTrue);
        expect(SharedPreferencesUtil().customSttConfig.sttConfigId, _onPhone.sttConfigId);
        expect(SharedPreferencesUtil().onDeviceSttSelected, isTrue, reason: 'pendant sound stays on the phone too');

        await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
        expect((await _nextRecording()).opensManagedOmiSocket, isTrue, reason: 'until someone chooses Omi');
      });
    }

    test('$name: Omi stays Omi, and an own provider is erased with its key', () async {
      for (final config in [
        CustomSttConfig.defaultConfig,
        const CustomSttConfig(provider: SttProvider.deepgramLive, apiKey: 'secret'),
      ]) {
        SharedPreferencesUtil().uid = 'owner';
        await SharedPreferencesUtil().saveCustomSttConfig(config);
        await leave();
        expect(SharedPreferencesUtil.rawPreferences!.containsKey('customSttConfig'), isFalse);
        expect((await _nextRecording()).opensManagedOmiSocket, isTrue);
      }
    });
  }
}
