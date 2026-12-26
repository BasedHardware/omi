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

const _almostFull = 'Phone storage low';
const _full = 'Omi can’t save audio';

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
  int cancels = 0;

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
    cancels = 0;
    now = DateTime(2026, 12, 26, 12);
    FullPhoneNotice.instance = FullPhoneNotice(
      now: () => now,
      lifecycle: () => AppLifecycleState.paused,
      show: (title, _, valid) async {
        if (!await valid()) return false;
        shown.add(title);
        return true;
      },
      clear: (_) async {
        cancels++;
      },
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

  test('a refused mic chunk needs more than the remaining 1024 bytes', () async {
    await boot(connected: false);
    await world.controller.startPhoneMic();
    world.freeDiskBytes = minFreeDiskReserveBytes + 1024;
    for (var i = 0; i < 600; i++) {
      input.frame(i);
    }
    await phone().finalizeCurrentSession();
    await world.settle();
    expect(await phone().cannotSaveFrame(1500), isTrue);
    expect(await phone().cannotSaveFrame(2), isTrue);
    var i = 600;
    expect(() {
      while (i < 5000) {
        input.frame(i++);
      }
    }, throwsStateError);
    expect(i, 2001);
    await world.settle();
    expect(shown, [_full]);
  });
  test('space recovery clears the low warning even with a pending transfer', () async {
    await boot();
    await world.controller.startPhoneMic();
    world.freeDiskBytes = 800 << 20;
    for (var i = 0; i < 600; i++) {
      input.frame(i);
    }
    await phone().finalizeCurrentSession();
    await world.settle();
    expect(shown, [_almostFull]);
    world.freeDiskBytes = 1025 << 20;
    final release = await phone().reserveStorageSpool(2 << 20, admittedGeneration: phone().sessionGeneration);
    expect(release, isNotNull);
    for (var i = 600; i < 1200; i++) {
      input.frame(i);
    }
    await phone().finalizeCurrentSession();
    await world.settle();
    expect(shown, [_almostFull]);
    expect(cancels, 1);
    release!();
    await world.settle();
    expect(cancels, 1);
    for (var i = 1200; i < 1800; i++) {
      input.frame(i);
    }
    await phone().finalizeCurrentSession();
    await world.settle();
    expect(cancels, 1);
  });
  test('a pending transfer cannot hide a mic refusal below the reserve', () async {
    await boot(connected: false);
    await world.controller.startPhoneMic();
    world.freeDiskBytes = 800 << 20;
    expect(await store(), isTrue);
    world.freeDiskBytes = 500 << 20;
    expect(await store(), isFalse);
    var i = 0;
    expect(() {
      while (i < 5000) {
        input.frame(i++);
      }
    }, throwsStateError);
    await world.settle();
    expect(shown, [_full]);
  });
  test('transfer reservations are not recordings and do not predict live space', () async {
    await boot();
    const mib = 1024 * 1024;
    expect(minFreeDiskReserveBytes, 512 * mib);
    expect(lowPhoneStorageWarningBytes, 1024 * mib);
    world.freeDiskBytes = 3072 * mib;
    final release = await phone().reserveStorageSpool(2304 * mib, admittedGeneration: phone().sessionGeneration);
    expect(release, isNotNull);
    await world.settle();
    release!();
    expect(await phone().reserveStorageSpool(2700 * mib, admittedGeneration: phone().sessionGeneration), isNull);
    expect(await phone().cannotSaveFrame(1024), isFalse);
    world.freeDiskBytes = 600 * mib;
    expect(await phone().reserveStorageSpool(100 * mib, admittedGeneration: phone().sessionGeneration), isNull);
    expect(await phone().cannotSaveFrame(1024), isFalse);
    expect(await store(), isTrue);
    await world.settle();
    expect(shown, isEmpty);
  });

  test('a saved microphone recording can warn about measured low space', () async {
    await boot();
    await world.controller.startPhoneMic();
    world.freeDiskBytes = 800 << 20;
    for (var i = 0; i < 600; i++) {
      input.frame(i);
    }
    await phone().finalizeCurrentSession();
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
    for (var i = 0; i < 60; i++) {
      now = now.add(const Duration(seconds: 1));
      await pendantFrame();
    }
    expect(shown, [_full]);
  });

  test('unknown free space is not called full', () async {
    await boot(connected: false);
    await world.controller.streamDeviceRecording(device: pendant);
    await world.settle();
    await fillPhone();
    world.freeDiskBytes = null;
    expect(await phone().cannotSaveFrame(1024), isFalse);
    await pendantFrame();
    now = now.add(const Duration(hours: 1));
    await pendantFrame();
    expect(shown, isEmpty);
  });
}
