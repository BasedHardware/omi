// What a person chose about recording must hold after they sign out, the app restarts and an
// account signs in: a paused Omi records nothing, and "Keep everything on this phone" sends nothing.
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/audio_sources/microphone_input.dart';
import 'package:omi/services/capture/local_stt_custody.dart';
import 'package:omi/services/experiments/on_device_runner_gate.dart';
import 'package:omi/services/on_device/on_device_engine.dart';
import 'package:omi/services/on_device/on_device_runner.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/sync_job_poller.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/auth/finish_account_deletion.dart';
import 'package:omi/utils/enums.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';
import '../../support/custody_test_helpers.dart';
import '../../support/on_device_fakes.dart';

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

  group('pause', () {
    final pendant = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40);
    late Directory directory;
    late CaptureReplayWorld world;
    bool? firmwareMuted;

    Future<void> boot({required bool firmwareHasMute}) async {
      directory = await Directory.systemTemp.createTemp('recording_choices_');
      firmwareMuted = firmwareHasMute ? false : null;
      world = await CaptureReplayWorld.boot(
        tempDir: directory,
        pendantCodec: BleAudioCodec.opus,
        initialPrefs: {'uid': 'owner'},
        microphoneInput: _Microphone.new,
        deviceMuteReader: (_) async => firmwareMuted,
        deviceMuteWriter: (_, muted) async {
          if (firmwareMuted != null) firmwareMuted = muted;
        },
      );
    }

    tearDown(() async {
      await world.dispose();
      directory.deleteSync(recursive: true);
    });

    Future<void> connect() async {
      world.deviceConnection = ScriptedDeviceConnection();
      await world.controller.streamDeviceRecording(device: pendant);
      await world.settle();
    }

    Future<int> sentOf(int packets) async {
      int sent() => world.sockets.fold(0, (sum, socket) => sum + socket.transport.sentBinary.length);
      final before = sent();
      for (var i = 0; i < packets; i++) {
        world.deviceConnection!.emitAudio();
      }
      await world.settle();
      return sent() - before;
    }

    Future<void> leaveAndSignIn(Future<void> Function() leave, String uid) async {
      await world.controller.clearUserData();
      await world.settle();
      await leave();
      world.killProcess();
      await world.reconstructProcess();
      SharedPreferencesUtil().uid = uid;
    }

    for (final MapEntry(key: name, value: leave) in _leave.entries) {
      for (final uid in ['owner', 'someone-else']) {
        for (final firmwareHasMute in [false, true]) {
          test('$name, sign in as $uid: still paused (pendant stores its own mute: $firmwareHasMute)', () async {
            await boot(firmwareHasMute: firmwareHasMute);
            await connect();
            expect(await sentOf(5), 5);
            await world.controller.pauseCapture();
            await world.settle();
            expect(await sentOf(10), 0);

            await leaveAndSignIn(leave, uid);
            final pausedBeforeConnect = world.controller.isPaused;
            await connect();

            expect({
              'paused before the pendant connects': pausedBeforeConnect,
              'shown as': world.controller.recordingState,
              'audio subscriptions': world.deviceConnection!.openAudioSubscriptions,
              'packets sent of 10': await sentOf(10),
            }, {
              'paused before the pendant connects': true,
              'shown as': RecordingState.pause,
              'audio subscriptions': 0,
              'packets sent of 10': 0,
            });

            await world.controller.resumeCapture();
            await world.settle();
            expect(await sentOf(10), 10);
          });
        }
      }
    }

    test('an Omi that was not paused records after sign out as before', () async {
      await boot(firmwareHasMute: false);
      await connect();
      await leaveAndSignIn(clearPreferencesForSignOut, 'owner');
      await connect();
      expect(world.controller.isPaused, isFalse);
      expect(await sentOf(10), 10);
    });

    // A phone recording borrows the shared pause while it runs and owes the earlier choice back.
    for (final omiPaused in [false, true]) {
      test('sign out during a phone recording returns to the choice before it (paused: $omiPaused)', () async {
        await boot(firmwareHasMute: false);
        await SharedPreferencesUtil().setCaptureMuted(omiPaused);
        await world.controller.startPhoneMic();
        await world.settle();
        expect(world.controller.liveCaptureSource, 'phone');
        expect(SharedPreferencesUtil().capturePolicy.muted, isFalse);
        if (!omiPaused) {
          await world.controller.pauseCapture();
          await world.settle();
          expect(SharedPreferencesUtil().capturePolicy.muted, isTrue);
        }

        await leaveAndSignIn(clearPreferencesForSignOut, 'owner');
        await connect();

        expect(world.controller.isPaused, omiPaused);
        expect(await sentOf(10), omiPaused ? 0 : 10);
      });
    }
  });

  // Capture keeps delivering for a moment while an account changes. Those packets keep the route
  // their recording started on.
  group('on-phone transcription while the account changes', () {
    for (final MapEntry(key: name, value: leave) in {
      ..._leave,
      'delete the account': clearPreferencesForDeletion,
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

  group('keep everything on this phone', () {
    late Directory directory;

    setUp(() async {
      directory = await Directory.systemTemp.createTemp('recording_choices_keep_');
      LiveWalReceipt.syncDirectoryForTesting = (_) async {};
      SharedPreferences.setMockInitialValues({'uid': 'owner'});
      await SharedPreferencesUtil.init();
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
          const MethodChannel('plugins.flutter.io/path_provider'), (_) async => directory.path);
    });
    tearDown(() async {
      LiveWalReceipt.syncDirectoryForTesting = null;
      AnalyticsManager.resetForTesting();
      OnDeviceRunnerGate.debugReset();
      SyncJobPoller.instance.resetForTesting();
      await directory.delete(recursive: true);
    });

    /// Transcribes one waiting recording with the stored settings, as after a launch.
    Future<({int transcribed, List<String> sent})> runWaiting(OnDeviceTranscriptionController controller) async {
      final audio = BytesBuilder();
      for (var i = 0; i < 100; i++) {
        audio.add((ByteData(4)..setUint32(0, 320, Endian.little)).buffer.asUint8List());
        audio.add(Uint8List(320));
      }
      File('${directory.path}/waiting.bin').writeAsBytesSync(audio.takeBytes());
      // With an account set the runner waits until the recording list is loaded.
      final sync = await custodyLedger(persist: (_) async {})
        ..testWals = [
          Wal(
              timerStart: 1700000000,
              codec: BleAudioCodec.pcm16,
              seconds: 1,
              status: WalStatus.miss,
              storage: WalStorage.disk,
              filePath: 'waiting.bin',
              device: 'omi',
              ownerUid: SharedPreferencesUtil().uid,
              originalStorage: WalStorage.sdcard,
              onDeviceOnly: true,
              capturedOnDeviceOnly: true)
        ];
      var transcribed = 0;
      final sent = <String>[];
      final runner = OnDeviceRunner(
          sync: sync,
          controller: controller,
          publish: (_) {},
          cloudBaseUrl: 'http://127.0.0.1:1/',
          transcribeChunk: (_, __) async {
            transcribed++;
            return const OnDeviceBatchResult(
                engine: 'synthetic', text: 'Private words.', words: [OnDeviceWord('Private words.', 0, 1)]);
          },
          send: (request) async {
            if (request.method == 'POST') {
              final body = jsonDecode(request.body) as Map<String, dynamic>;
              sent.addAll([for (final segment in body['transcript_segments'] as List) segment['text'] as String]);
              return http.Response(jsonEncode({'id': 'cloud'}), 200);
            }
            final row = ServerConversation(
                id: 'cloud', createdAt: DateTime.utc(2026), structured: Structured('t', 'o'), transcriptSegments: []);
            return http.Response(jsonEncode(row.toJson()), 200);
          });
      addTearDown(runner.dispose);
      await runner.run(transcribeNow: true);
      return (transcribed: transcribed, sent: sent);
    }

    OnDeviceTranscriptionController launch() {
      final controller = OnDeviceTranscriptionController(
          model: FakeOnDeviceModel(), power: FakePhonePowerSource(), manageNativeCustody: false)
        ..debugActivate(settings: OnDeviceSettingsStore().load())
        ..updateEntitlement(atCap: false, paid: true);
      addTearDown(controller.dispose);
      return controller;
    }

    const chosen = OnDeviceSettings(
        enabled: true, saveLiveHours: true, keepEverythingOnDevice: true, schedule: OnDeviceSchedule.asYouTalk);

    for (final MapEntry(key: name, value: leave) in _leave.entries) {
      for (final uid in ['owner', 'someone-else']) {
        test('$name, sign in as $uid: still nothing leaves the phone', () async {
          await OnDeviceSettingsStore().save(chosen);

          await leave();
          await SharedPreferencesUtil.rawPreferences!.reload();
          await SharedPreferencesUtil.init();
          SharedPreferencesUtil().uid = uid;

          final controller = launch();
          final waiting = await runWaiting(controller);
          expect({
            'the switch shows': controller.settings.enabled && controller.settings.keepEverythingOnDevice,
            'new audio stays on the phone': controller.shouldKeepAudioLocal,
            'waiting recordings transcribed': waiting.transcribed,
            'text sent for them': waiting.sent,
          }, {
            'the switch shows': true,
            'new audio stays on the phone': true,
            'waiting recordings transcribed': 1,
            'text sent for them': isEmpty,
          });
          expect(controller.settings.schedule, OnDeviceSchedule.whileCharging, reason: 'not part of the choice');
        });
      }
    }

    test('without that choice the on-phone settings are cleared as before', () async {
      await OnDeviceSettingsStore().save(chosen.copyWith(keepEverythingOnDevice: false));
      await clearPreferencesForSignOut();
      expect(OnDeviceSettingsStore().load(), const OnDeviceSettings());
    });
  });
}
