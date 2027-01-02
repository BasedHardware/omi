import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/sockets/pure_socket.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';

void main() {
  late Directory directory;
  late CaptureReplayWorld world;

  Future<int> persistedFrames() async {
    final phone = world.wal.syncs.phone;
    final wals = await phone.getAllWals();
    return wals.fold<int>(0, (count, wal) => count + wal.totalFrames) + phone.testFrames.length;
  }

  Future<void> stream(int seconds, {bool heartbeat = false, bool audio = true}) async {
    for (var i = 0; i < seconds; i++) {
      if (audio) world.deviceConnection!.emitAudio(value: i & 255);
      if (heartbeat && i % 10 == 0) world.socket!.emitHeartbeat();
      await world.elapse(const Duration(seconds: 1));
    }
  }

  setUp(() async {
    directory = await Directory.systemTemp.createTemp('capture_transcript_stall_');
    world = await CaptureReplayWorld.boot(tempDir: directory, pendantCodec: BleAudioCodec.opus);
    world.socketStopReportsClose = true;
    final pendant = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40);
    world.deviceConnection = ScriptedDeviceConnection(orphanDeviceId: pendant.id);
    await world.controller.streamDeviceRecording(device: pendant);
    await world.settle();
  });

  tearDown(() async {
    await world.controller.pendingSourceSwitch;
    await world.dispose();
    directory.deleteSync(recursive: true);
  });

  test('losing Listen heartbeats while audio flows reconnects once and keeps every frame', () async {
    final before = world.sockets.length;
    final stalled = world.socket!;
    final frames = await persistedFrames();
    await stream(15, heartbeat: true);
    await stream(15);
    expect(stalled.closeCalls, 0);
    await stream(45);
    expect(stalled.sentBinary, isNotEmpty);
    expect(world.sockets.length, before + 1);
    expect(world.socket!.status, PureSocketStatus.connected);
    expect(await persistedFrames(), frames + 75);
    // A second failure before any words arrive cannot start a reconnect loop.
    await stream(15, heartbeat: true);
    await stream(180);
    expect(world.sockets.length, before + 1);
  });

  test('a late wake tick recycles a previously responsive socket with outgoing audio', () async {
    await stream(35, heartbeat: true);
    final before = world.sockets.length;
    await stream(33);
    world.scheduler.suspend(const Duration(minutes: 2));
    await stream(6);
    expect(world.sockets.length, before + 1);
  });

  test('several healthy minutes without words allow recovery from a later stall', () async {
    final before = world.sockets.length;
    await stream(15, heartbeat: true);
    await stream(60);
    expect(world.sockets.length, before + 1);
    await stream(260, heartbeat: true);
    expect(world.sockets.length, before + 1);
    await stream(75);
    expect(world.sockets.length, before + 2);
  });

  test('a paused capture never reconnects its old transport', () async {
    await stream(40, heartbeat: true);
    await world.controller.pauseCapture();
    await world.settle();
    final before = world.sockets.length;
    await stream(120);
    expect(world.sockets.length, before);
  });

  test('a quiet room with heartbeats but no words does not reconnect', () async {
    final before = world.sockets.length;
    await stream(300, heartbeat: true);
    expect(world.sockets.length, before);
  });

  test('no confirmed heartbeat or no new audio cannot establish a stall', () async {
    final before = world.sockets.length;
    await stream(120);
    await stream(15, heartbeat: true);
    await stream(120, audio: false);
    expect(world.sockets.length, before);
  });
}
