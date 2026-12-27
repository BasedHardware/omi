// When the paused-pendant reminder is checked, through the real capture controller: the pendant
// reconnecting, and a linked pendant on a later check (DeviceProvider gates those). Then what each
// phone's native side lets through while the app is not on screen.
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/audio_sources/microphone_input.dart';
import 'package:omi/services/capture/capture_mute_source.dart';
import 'package:omi/services/experiments/paused_pendant_reminder.dart';
import 'package:omi/services/wals/legacy_pause_filter.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';

class _Microphone implements MicrophoneInput {
  @override
  Future<void> start(void Function(WalFrame) consume, void Function() interrupted,
      {required bool Function() admits}) async {}

  @override
  Future<void> stop() async {}
}

void main() {
  late Directory directory;
  late CaptureReplayWorld world;
  late ScriptedDeviceConnection connection;
  late int posts;
  late List<String> events;
  final pendant = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40);

  setUp(() async {
    directory = await Directory.systemTemp.createTemp('paused_reminder_');
    world = await CaptureReplayWorld.boot(
      tempDir: directory,
      pendantCodec: BleAudioCodec.opus,
      initialPrefs: {'uid': 'owner'},
      microphoneInput: _Microphone.new,
      deviceMuteReader: (_) async => null,
      deviceMuteWriter: (_, __) async {},
    );
    world.deviceConnection = connection = ScriptedDeviceConnection();
    LegacyPauseWindowStore.clock = world.clock.now;
    posts = 0;
    events = [];
    PausedPendantReminder.instance = PausedPendantReminder(
      arm: () => 'test',
      notificationsAllowed: () async => true,
      post: (_) async {
        posts++;
        return true;
      },
      withdraw: () {},
      session: () => () => true,
      emit: (event) => events.add(event.wireName.replaceFirst('Paused Omi Reminder ', '')),
    );
  });

  tearDown(() async {
    await world.dispose();
    PausedPendantReminder.resetForTesting();
    LegacyPauseWindowStore.clock = DateTime.now;
    directory.deleteSync(recursive: true);
  });

  /// The pendant is recording, then paused [ago] before the world's present moment.
  Future<void> pausedFor(Duration ago) async {
    await world.controller.streamDeviceRecording(device: pendant);
    await world.settle();
    LegacyPauseWindowStore.clock = () => world.clock.now().subtract(ago);
    await world.controller.pauseCapture(source: CaptureMuteSource.livePage);
    LegacyPauseWindowStore.clock = world.clock.now;
    await world.settle();
  }

  test('a pendant that reconnects still paused after 12 hours earns one reminder', () async {
    await pausedFor(const Duration(hours: 13));
    expect(posts, 0);
    expect(await world.controller.applyReconnectMute(deviceMuted: true), isTrue);
    await world.settle();
    expect(posts, 1);
    await world.controller.applyReconnectMute(deviceMuted: true);
    world.controller.checkPausedReminder();
    await world.settle();
    expect(posts, 1);
    expect(events, ['Enrolled', 'Notified']);
    // It only reminds: the pendant is still paused.
    expect(world.controller.isPaused, isTrue);
    // Home still has its live row for the paused pendant, so there is somewhere to resume.
    expect(world.controller.liveCaptureSource, isNot(anyOf(isNull, 'phone')));
  });

  test('a pendant that never disconnected is checked when the app returns or on a round', () async {
    await pausedFor(const Duration(hours: 13));
    world.controller.checkPausedReminder();
    await world.settle();
    expect(posts, 1);
  });

  test('a reconnect whose mute could not be read is left to a later check', () async {
    await pausedFor(const Duration(hours: 13));
    await world.controller.applyReconnectMute(deviceMuted: null);
    await world.settle();
    expect(posts, 0);
  });

  test('a pause the pendant has not confirmed on this link earns nothing', () async {
    await pausedFor(const Duration(hours: 13));
    world.controller.pendantLinkInterrupted();
    expect(world.controller.pausePending, isTrue);
    world.controller.checkPausedReminder();
    await world.settle();
    expect(events, isEmpty);
  });

  test('a pause the phone only learns of on reconnect counts from then', () async {
    await world.controller.streamDeviceRecording(device: pendant);
    await world.settle();
    await world.controller.applyReconnectMute(deviceMuted: true);
    expect(SharedPreferencesUtil().pausedSince, world.clock.now().toLocal());
    expect(posts, 0);
  });

  test('a recent pause, a running pendant and an absent pendant earn nothing', () async {
    world.controller.checkPausedReminder();
    await pausedFor(const Duration(hours: 11));
    await world.controller.applyReconnectMute(deviceMuted: true);
    await world.controller.applyReconnectMute(deviceMuted: false);
    LegacyPauseWindowStore.clock = () => world.clock.now().subtract(const Duration(days: 2));
    await world.controller.pauseCapture();
    world.controller.updateRecordingDevice(null);
    world.controller.checkPausedReminder();
    await world.settle();
    expect(events, isEmpty);
  });

  test('Resume on Home ends the pause, and the next pendant audio counts as recorded', () async {
    await pausedFor(const Duration(hours: 13));
    await world.controller.applyReconnectMute(deviceMuted: true);
    await world.settle();
    await world.controller.resumeCapture(source: CaptureMuteSource.homeRow);
    await world.settle();
    expect(world.controller.isPaused, isFalse);
    expect(PausedPendantReminder.instance.offersResume, isFalse);
    expect(events, ['Enrolled', 'Notified', 'Resumed']);
    connection.emitAudio();
    connection.emitAudio();
    await world.settle();
    expect(events, ['Enrolled', 'Notified', 'Resumed', 'Recorded']);
  });

  group('the native side decides whether Dart runs at all', () {
    String native(String path) => File(path).readAsStringSync();

    test('Android: a destroyed activity stops pendant events reaching Dart until the app is opened', () {
      final activity = native('android/app/src/main/kotlin/com/example/my_project/MainActivity.kt');
      expect(
          activity.indexOf('OmiBleManager.isFlutterAlive = false'), greaterThan(activity.indexOf('fun onDestroy()')));
      expect(native('android/app/src/main/kotlin/com/friend/ios/ble/OmiBleManager.kt'),
          contains('if (!isFlutterAlive) return\n            val api = flutterApi ?: return'));
    });

    test('iPhone: a cold background launch does not start Dart', () {
      final app = native('ios/Runner/AppDelegate.swift');
      expect(app, contains('// A Bluetooth background launch can run without a Flutter scene.'));
      expect(app, contains('guard periodicSyncReady, let channel = periodicSyncChannel else {'));
      expect(native('ios/Runner/Info.plist'), contains('<string>bluetooth-central</string>'));
    });
  });
}
