import 'dart:io';

import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/audio_sources/microphone_input.dart';
import 'package:omi/services/notifications/full_phone_notice.dart';
import 'package:omi/services/wals/local_wal_sync.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';

const _almostFull = 'Phone storage almost full';
const _full = 'Phone storage full';

class _Input implements MicrophoneInput {
  late void Function(WalFrame) emit;

  @override
  Future<void> start(void Function(WalFrame) consume, void Function() interrupted,
          {required bool Function() admits}) async =>
      emit = consume;

  void frame(int index) => emit(WalFrame(
        payload: [0x55, index & 255],
        syncKey: FrameSyncKey.fromIndex(index),
        micSampleStart: index * 160,
        micEpoch: 'input',
      ));

  @override
  Future<void> stop() async {}
}

/// Real frames through the capture controller and the phone's storage check.
void main() {
  late Directory directory;
  late CaptureReplayWorld world;
  late DateTime now;
  late List<String> shown;
  final input = _Input();
  final link = ScriptedDeviceConnection();
  final pendant = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40);
  var sequence = 0;

  LocalWalSyncImpl phone() => world.wal.syncs.phone;
  Future<bool> store() => phone().ensureStorageAdmission(bytes: 1024, admittedGeneration: phone().sessionGeneration);

  Future<void> boot({bool connected = true}) async {
    directory = await Directory.systemTemp.createTemp('full_phone_notice_');
    world = await CaptureReplayWorld.boot(
      tempDir: directory,
      initialPrefs: {'uid': 'owner'},
      pendantCodec: BleAudioCodec.opus,
      initiallyConnected: connected,
      microphoneInput: () => input,
    );
    world.deviceConnection = link;
    shown = [];
    now = DateTime(2026, 12, 26, 12);
    FullPhoneNotice.instance = FullPhoneNotice(
      now: () => now,
      lifecycle: () => AppLifecycleState.paused,
      show: (title, _) async {
        shown.add(title);
        return true;
      },
      clear: () {},
    );
    addTearDown(() async {
      FullPhoneNotice.instance = FullPhoneNotice();
      await world.dispose();
      await directory.delete(recursive: true);
    });
  }

  Future<void> pendantFrame() async {
    final seq = sequence++;
    link.emitRawAudio([seq & 0xFF, (seq >> 8) & 0xFF, 0, ...List<int>.filled(80, 7)]);
    await world.settle();
  }

  Future<void> fillPhone() async {
    world.freeDiskBytes = minFreeDiskReserveBytes;
    expect(await store(), isFalse);
    phone().debugRefusePendantFrames = true;
  }

  test('a nearly full phone is named while recordings still fit, a refused one does not say it again', () async {
    await boot();
    expect(await store(), isTrue);
    await world.settle();
    expect(shown, isEmpty);
    world.freeDiskBytes = lowPhoneStorageWarningBytes;
    expect(await store(), isTrue);
    await world.settle();
    expect(shown, [_almostFull]);
    world.freeDiskBytes = minFreeDiskReserveBytes;
    expect(await store(), isFalse);
    await world.settle();
    expect(shown, [_almostFull]);
  });

  test('the phone microphone: the frame a full phone refuses says recording is paused', () async {
    await boot();
    await world.controller.startPhoneMic();
    world.freeDiskBytes = minFreeDiskReserveBytes;
    expect(await store(), isFalse);
    var index = 0;
    expect(() {
      while (index < 5000) {
        input.frame(index++);
      }
    }, throwsStateError);
    await world.settle();
    expect(index, lessThan(5000));
    expect(shown, [_full]);
  });

  test('a connected pendant keeps recording through the server, so nothing says it paused', () async {
    await boot();
    await world.controller.streamDeviceRecording(device: pendant);
    await world.settle();
    await fillPhone();
    final sent = world.socket!.sentBinary.length;
    await pendantFrame();
    now = now.add(const Duration(minutes: 5));
    await pendantFrame();
    expect(world.socket!.sentBinary.length, sent + 2);
    expect(shown, isEmpty);
  });

  test('a pendant without a connection has paused once a minute of its sound found no place', () async {
    await boot(connected: false);
    await world.controller.streamDeviceRecording(device: pendant);
    await world.settle();
    await fillPhone();
    await pendantFrame();
    expect(shown, isEmpty);
    now = now.add(FullPhoneNotice.pausedAfter);
    await pendantFrame();
    expect(shown, [_full]);
  });

  test('unknown free space is not called full', () async {
    await boot(connected: false);
    await world.controller.streamDeviceRecording(device: pendant);
    await world.settle();
    phone().debugRefusePendantFrames = true;
    await pendantFrame();
    now = now.add(const Duration(hours: 1));
    await pendantFrame();
    expect(shown, isEmpty);
  });
}
