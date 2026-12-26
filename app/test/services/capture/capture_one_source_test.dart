// One live source at a time (David, 2026-09-25): the pendant, the phone mic and an Omi call never
// capture together, a pause keeps its conversation, and a source that another one paused comes
// back on its own. Each scenario drives the real CaptureController over the replay world.
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/phone_call.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/audio_sources/microphone_input.dart';
import 'package:omi/services/devices/connectors/apple_watch_connection.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_frame_encoder.dart';
import 'package:omi/utils/enums.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';

class _Microphone implements MicrophoneInput {
  @override
  Future<void> start(void Function(WalFrame) consume, void Function() interrupted,
      {required bool Function() admits}) async {}

  @override
  Future<void> stop() async {}
}

class _WatchLink extends ScriptedDeviceConnection implements AppleWatchDeviceConnection {
  @override
  Future<Map<String, String>> getDeviceInfo() async => {'model': 'Watch', 'systemVersion': '27.2'};
}

void main() {
  late Directory directory;
  late CaptureReplayWorld world;

  setUp(() async {
    directory = await Directory.systemTemp.createTemp('capture_one_source_');
    world = await CaptureReplayWorld.boot(
      tempDir: directory,
      initialPrefs: {'uid': 'owner'},
      microphoneInput: _Microphone.new,
    );
  });

  tearDown(() async {
    await world.dispose();
    if (directory.existsSync()) directory.deleteSync(recursive: true);
  });

  final pendant = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40);

  Future<ScriptedDeviceConnection> connectPendant() async {
    final link = ScriptedDeviceConnection();
    world.deviceConnection = link;
    await world.controller.streamDeviceRecording(device: pendant);
    await world.settle();
    return link;
  }

  /// Bytes the current socket receives when the pendant sends [packets] packets.
  Future<int> pendantBytesReaching(ScriptedDeviceConnection link, {int packets = 5}) async {
    final socket = world.socket!;
    final before = socket.sentBinary.length;
    for (var i = 0; i < packets; i++) {
      link.emitAudio();
    }
    await world.settle();
    return socket.sentBinary.length - before;
  }

  Future<void> callSwitch() async {
    await world.controller.pendingSourceSwitch;
    await world.settle();
  }

  group('(d) an Omi call pauses the pendant and gives it back', () {
    test('pendant audio stops during the call and flows again after it', () async {
      final link = await connectPendant();
      expect(await pendantBytesReaching(link), greaterThan(0));

      world.omiCall.value = PhoneCallState.active;
      await callSwitch();
      expect(world.controller.pendantPausedForCall, isTrue);
      expect(link.openAudioSubscriptions, 0);
      expect(await pendantBytesReaching(link), 0);

      world.omiCall.value = PhoneCallState.ended;
      await callSwitch();
      expect(link.openAudioSubscriptions, 1);
      expect(world.controller.recordingState, RecordingState.deviceRecord);
      expect(await pendantBytesReaching(link), greaterThan(0));
    });

    test('a pendant that drops and reconnects during the call stays off, with its transcript', () async {
      final link = await connectPendant();
      world.omiCall.value = PhoneCallState.active;
      await callSwitch();
      final recording = world.controller.activeRecordingId;

      world.controller.updateRecordingDevice(null);
      await world.controller.streamDeviceRecording(device: pendant);
      await world.settle();

      expect(world.controller.pendantPausedForCall, isTrue);
      expect(link.openAudioSubscriptions, 0);
      expect(world.controller.activeRecordingId, recording, reason: 'the reconnect must not start a new session');

      world.omiCall.value = PhoneCallState.idle;
      await callSwitch();
      expect(link.openAudioSubscriptions, 1);
    });

    test('a call does not unpause a pendant the user paused', () async {
      final link = await connectPendant();
      await world.controller.pauseCapture();
      await world.settle();
      world.omiCall.value = PhoneCallState.active;
      await callSwitch();
      world.omiCall.value = PhoneCallState.idle;
      await callSwitch();
      expect(world.controller.isPaused, isTrue);
      expect(link.openAudioSubscriptions, 0);
    });
  });

  group('a device streams only once it has the capture', () {
    test('its start is over and it streams', () async {
      expect(world.controller.isStreamingDevice, isFalse);
      world.deviceConnection = ScriptedDeviceConnection();
      await world.controller.streamDeviceRecording(device: pendant);
      expect(world.controller.isStreamingDevice, isTrue);
    });

    test('without the transcription socket too', () async {
      final link = world.deviceConnection = ScriptedDeviceConnection();
      world.connected = false;
      await world.controller.streamDeviceRecording(device: pendant);
      expect(link.openAudioSubscriptions, 1);
      expect(world.controller.isStreamingDevice, isTrue);
    });

    test('a start during a phone recording ends without a stream', () async {
      await world.controller.startPhoneMic();
      await world.settle();
      await connectPendant();
      expect(world.controller.recordingState, RecordingState.record);
      expect(world.controller.isStreamingDevice, isFalse);
    });

    test('once that recording ends it streams by itself, and says so', () async {
      await world.controller.startPhoneMic();
      await world.settle();
      await connectPendant();
      var told = false;
      world.controller.addListener(() => told |= world.controller.isStreamingDevice);
      await world.controller.stopPhoneMic();
      await world.settle();
      expect(told, isTrue);
      expect(world.controller.isStreamingDevice, isTrue);
    });

    test('a start during a call ends without a stream', () async {
      world.omiCall.value = PhoneCallState.active;
      await callSwitch();
      final link = await connectPendant();
      expect(link.openAudioSubscriptions, 0);
      expect(world.controller.isStreamingDevice, isFalse);

      world.omiCall.value = PhoneCallState.ended;
      await callSwitch();
      expect(link.openAudioSubscriptions, 1);
      expect(world.controller.isStreamingDevice, isTrue);
    });
  });

  group('what a Watch records reaches the server', () {
    final watch = BtDevice(id: 'apple-watch', name: 'Apple Watch', type: DeviceType.appleWatch, rssi: 0);
    Future<void> listen() async {
      final link = world.deviceConnection = _WatchLink();
      await world.controller.streamDeviceRecording(device: watch);
      expect(world.controller.isStreamingDevice, isTrue);
      for (var i = 0; i < 50; i++) {
        link.emitAudio();
      }
      await world.settle();
    }

    /// As WatchRecordingInbox stores a file of the Watch: the sound, then the receipt.
    Future<String> watchFile(int start) async {
      const session = '0123456789abcdef0123456789abcdef';
      final name = 'audio_omibatchwatch${session}s0_pcm16_16000_1_fs160_$start.bin';
      await File('${directory.path}/$name').writeAsBytes(encodeWalFrames(List.filled(100, List.filled(320, 0))));
      await File('${directory.path}/.watch-receipts/$name')
          .create(recursive: true)
          .then((receipt) => receipt.writeAsString(jsonEncode({
                'metadata': {'version': 1, 'sessionID': session, 'segment': 0, 'startedAt': start, 'ownerUID': 'owner'},
                'digest': 'a' * 64,
              })));
      return name;
    }

    Future<void> expectUploaded(List<String> names) async {
      final phone = world.wal.syncs.phone;
      await phone.intakeNativeRecordings();
      for (final name in names) {
        final copy = phone.nativeWalForFileName(name)!;
        expect(copy.status, WalStatus.miss, reason: 'waits for its upload');
        expect(copy.holdForUser, isFalse);
      }
      world.connected = true;
      await phone.syncAll();
      expect(world.uploads.attempts.expand((upload) => upload.fileNames), containsAll(names));
    }

    int now() => world.clock.now().millisecondsSinceEpoch ~/ 1000;

    test('without the server the phone keeps no live sound, and the copy the Watch sends later is uploaded', () async {
      world.connected = false;
      await listen();
      expect(await world.wal.syncs.phone.getAllWals(), isEmpty);
      await expectUploaded([await watchFile(now())]);
    });

    test('the app is killed and opened again during a recording: the whole copy is uploaded', () async {
      final start = now();
      await listen();
      world.killProcess();
      await world.elapse(const Duration(seconds: 20));
      await world.reconstructProcess();
      // Linked again, but the iPhone hands on no live sound of a recording that began before.
      world.deviceConnection = _WatchLink();
      await world.controller.streamDeviceRecording(device: watch);
      await world.settle();
      await expectUploaded([await watchFile(start)]);
    });

    test('a recording that goes on after a sign-out stays with its account, also when its copy comes later', () async {
      Future<void> signIn(String uid) async {
        world.killProcess();
        SharedPreferencesUtil().uid = uid;
        await world.reconstructProcess();
      }

      // The replaced process lives on in this test: let its first scan end before there is a file.
      await world.wal.syncs.phone.intakeNativeRecordings();
      final names = [await watchFile(now())];
      await signIn('next');
      names.add(await watchFile(now() + 60));
      final phone = world.wal.syncs.phone;
      await phone.intakeNativeRecordings();
      world.connected = true;
      await phone.syncAll();
      expect(await phone.getAllWals(), isEmpty);
      expect(world.uploads.attempts, isEmpty);
      for (final name in names) {
        expect(await File('${directory.path}/$name').exists(), isTrue);
      }

      await signIn('owner');
      await expectUploaded(names);
    });
  });
}
