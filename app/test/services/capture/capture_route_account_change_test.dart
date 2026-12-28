// Audio that arrives while an account changes belongs to the recording that is still running, so it
// keeps the route that recording started on.
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/audio_sources/microphone_input.dart';
import 'package:omi/services/capture/local_stt_custody.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';

class _Microphone implements MicrophoneInput {
  void Function(WalFrame)? _consume;

  @override
  Future<void> start(void Function(WalFrame) consume, void Function() interrupted,
          {required bool Function() admits}) async =>
      _consume = consume;

  void frame(int index) => _consume!(WalFrame(
        payload: [0x55, index],
        syncKey: FrameSyncKey.fromIndex(index),
        micSampleStart: index * 160,
        micEpoch: 'input',
      ));

  @override
  Future<void> stop() async {}
}

/// The ways off an account. Account deletion passes the same full reset as Use a Different Account.
final _leave = <String, Future<void> Function()>{
  'sign out': clearPreferencesForSignOut,
  'use a different account': () async => SharedPreferencesUtil().clear(),
};

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  // Capture keeps delivering for a moment while an account changes. Those packets keep the route
  // their recording started on.
  group('on-phone transcription while the account changes', () {
    for (final MapEntry(key: name, value: leave) in {
      ..._leave,
    }.entries) {
      for (final fromPhone in [false, true]) {
        test('$name: ${fromPhone ? 'phone microphone' : 'Omi'} audio keeps its route', () async {
          final directory = await Directory.systemTemp.createTemp('recording_choices_late_');
          final input = _Microphone();
          final omi = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40);
          const onPhone = CustomSttConfig(provider: SttProvider.onDeviceWhisper, sendRawAudioToOmi: false);
          final world = await CaptureReplayWorld.boot(
            tempDir: directory,
            pendantCodec: BleAudioCodec.opus,
            initialPrefs: {'uid': 'owner', 'customSttConfig': jsonEncode(onPhone.toJson())},
            microphoneInput: () => input,
          );
          addTearDown(() async {
            LocalSttCustody.selectedLocalRoute = false;
            await world.dispose();
            await directory.delete(recursive: true);
          });
          if (fromPhone) {
            await world.controller.startPhoneMic();
          } else {
            world.deviceConnection = ScriptedDeviceConnection();
            await world.controller.streamDeviceRecording(device: omi);
          }
          await world.settle();
          var sent = 0;
          void frames() {
            for (final end = sent + 20; sent < end; sent++) {
              fromPhone
                  ? input.frame(sent)
                  : world.deviceConnection!.emitRawAudio([sent, 0, 0, ...List<int>.filled(80, 7)]);
            }
          }

          frames();
          expect(LocalSttCustody.keepsPhoneAudio, isTrue);
          final deleting = name == 'delete the account';
          final phone = world.wal.syncs.phone;
          final retiring = world.controller.clearUserData(accountDeleted: deleting);
          frames();
          final whileLeaving = LocalSttCustody.keepsPhoneAudio;
          await retiring;
          final saved = {...phone.testWals};
          phone.clearUserData(ownerUid: 'owner');
          await leave();
          // A connected Omi goes on until the phone lets it go.
          if (!fromPhone) frames();
          await phone.sealForRouteChange();
          await world.settle();
          saved.addAll([...phone.testRetiredWals, ...phone.testWals]);

          int packets(bool onPhoneOnly) =>
              saved.where((row) => row.onDeviceOnly == onPhoneOnly).fold(0, (sum, row) => sum + row.totalFrames);
          expect('other route ${packets(false)}, during $whileLeaving, after ${LocalSttCustody.keepsPhoneAudio}',
              'other route 0, during true, after true');
          if (!deleting) expect(packets(true), greaterThanOrEqualTo(20));

          // The next account's recording follows that account's own choice.
          SharedPreferencesUtil().uid = 'someone-else';
          world.deviceConnection = ScriptedDeviceConnection();
          await world.controller.streamDeviceRecording(device: omi);
          await world.settle();
          expect(LocalSttCustody.keepsPhoneAudio, isFalse);
        });
      }
    }
  });
}
