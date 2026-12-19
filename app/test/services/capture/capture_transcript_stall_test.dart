import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/sockets/pure_socket.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';

/// A ready transcription socket whose server stopped answering while pendant
/// audio flows used to stay open forever, silently losing live transcript.
void main() {
  late Directory directory;
  late CaptureReplayWorld world;
  var controllerDisposed = false;
  var segmentId = 0;
  // CV1 3.0.18+ stops sending audio in silence; the DevKit streams a quiet room.
  final cv1 = BtDevice(
      id: 'pendant-1',
      name: 'Omi',
      type: DeviceType.omi,
      rssi: -40,
      modelNumber: 'Omi CV 1',
      firmwareRevision: '3.0.18');
  final devKit =
      BtDevice(id: 'pendant-1', name: 'Omi DevKit 2', type: DeviceType.omi, rssi: -40, modelNumber: 'Omi DevKit 2');
  var pendant = cv1;

  HeartbeatScriptedPureSocket transport() => world.socket! as HeartbeatScriptedPureSocket;

  Future<int> persistedFrames() async {
    final wals = await world.wal.syncs.phone.getAllWals();
    return wals.fold<int>(0, (count, wal) => count + wal.totalFrames) + world.wal.syncs.phone.testFrames.length;
  }

  void emitSegment() => transport().emitServerMessage(jsonEncode([
        {
          'id': 'seg-${segmentId++}',
          'text': 'hello',
          'speaker': 'SPEAKER_00',
          'speaker_id': 0,
          'is_user': false,
          'start': 0.0,
          'end': 1.0
        }
      ]));

  /// One second per step for [seconds]: a pendant packet when [audio] is set,
  /// Listen's heartbeat every 10 s when [heartbeat] is set, and a transcript
  /// segment every [segmentEvery] seconds when given.
  Future<void> stream(int seconds, {bool heartbeat = true, bool audio = true, int? segmentEvery}) async {
    for (var i = 0; i < seconds; i++) {
      if (audio) world.deviceConnection!.emitAudio(value: i & 255);
      if (heartbeat && i % 10 == 0) transport().emitHeartbeat();
      if (segmentEvery != null && i % segmentEvery == 0) emitSegment();
      await world.elapse(const Duration(seconds: 1));
    }
  }

  setUp(() async {
    controllerDisposed = false;
    segmentId = 0;
    directory = await Directory.systemTemp.createTemp('capture_transcript_stall_');
    world = await CaptureReplayWorld.boot(tempDir: directory, pendantCodec: BleAudioCodec.opus);
    world.serverHeartbeats = true;
    world.socketStopReportsClose = true;
    world.deviceConnection = ScriptedDeviceConnection(orphanDeviceId: pendant.id);
    await world.controller.streamDeviceRecording(device: pendant);
    await world.settle();
  });

  tearDown(() async {
    if (!controllerDisposed) await world.controller.pendingSourceSwitch;
    await world.dispose();
    directory.deleteSync(recursive: true);
  });

  group('socket silent (no frame at all, heartbeat included)', () {
    test('reconnects once after 30 s with audio flowing, keeping the audio', () async {
      expect(world.controller.transcriptServiceReady, true);
      expect(world.controller.transcriptStallWatchdogArmedForTesting, true);
      final before = world.sockets.length;
      final stalled = transport();
      final framesBefore = await persistedFrames();
      await stream(15, segmentEvery: 5);
      await stream(25, heartbeat: false);
      expect(stalled.closeCalls, 0, reason: 'under 30 s of silence is not a stall');
      await stream(20, heartbeat: false);
      expect(stalled.closeCalls, 1, reason: 'the silent socket is closed once');
      expect(world.sockets.length, before + 1, reason: 'one reconnect, not a loop');
      expect(world.socket!.status, PureSocketStatus.connected);
      expect(world.controller.transcriptServiceReady, true);
      expect(stalled.sentBinary, isNotEmpty, reason: 'audio really was sent to the stalled socket');
      await world.settle();
      expect(await persistedFrames(), framesBefore + 60,
          reason: 'INV-CAP-1: frames sent during the stall stay durable');
    });

    test('heartbeats keep a socket with no transcript from tripping the 30 s check', () async {
      final before = world.sockets.length;
      await stream(55);
      expect(transport().closeCalls, 0);
      expect(world.sockets.length, before);
    });
  });

  group('transcript silent (heartbeats only)', () {
    test('reconnects after 60 s of pendant audio with no transcript', () async {
      final before = world.sockets.length;
      final stalled = transport();
      await stream(50);
      expect(stalled.closeCalls, 0);
      await stream(25);
      expect(stalled.closeCalls, 1);
      expect(world.sockets.length, before + 1);
      expect(world.socket!.status, PureSocketStatus.connected);
    });

    test('regular transcripts never reconnect', () async {
      final before = world.sockets.length;
      await stream(300, segmentEvery: 20);
      expect(transport().closeCalls, 0);
      expect(world.sockets.length, before);
    });

    test('no pendant audio being sent never reconnects', () async {
      // A pendant that stops sending in silence: speech, then a long quiet room.
      await stream(20, segmentEvery: 10);
      final before = world.sockets.length;
      await stream(300, audio: false);
      expect(transport().closeCalls, 0);
      expect(world.sockets.length, before);
      expect(world.controller.transcriptStallWatchdogArmedForTesting, true);
    });

    test('a transcript after a stall reconnect resets the backoff', () async {
      final before = world.sockets.length;
      await stream(75);
      expect(world.sockets.length, before + 1);
      // Backed off: 60 s more is not enough for the second reconnect.
      await stream(75);
      expect(world.sockets.length, before + 1);
      emitSegment();
      await stream(75);
      expect(world.sockets.length, before + 2, reason: 'the transcript restored the 60 s limit');
    });
  });

  test('a backend that answers heartbeats but never transcribes backs off instead of storming', () async {
    final before = world.sockets.length;
    final reconnectAt = <int>[];
    for (var second = 0; second < 900; second += 5) {
      final count = world.sockets.length;
      await stream(5);
      if (world.sockets.length != count) reconnectAt.add(second);
    }
    // 60 s, then 120, 240 and 480: four reconnects in 15 minutes, not fifteen.
    expect(world.sockets.length - before, inInclusiveRange(3, 4));
    for (var i = 2; i < reconnectAt.length; i++) {
      expect(reconnectAt[i] - reconnectAt[i - 1], greaterThan(reconnectAt[i - 1] - reconnectAt[i - 2]),
          reason: 'each gap is longer than the last: $reconnectAt');
    }
  });

  group('pendant that streams a quiet room', () {
    setUpAll(() => pendant = devKit);
    tearDownAll(() => pendant = cv1);

    test('heartbeats with no transcript for 10 minutes never reconnect', () async {
      final before = world.sockets.length;
      await stream(600);
      expect(transport().closeCalls, 0);
      expect(world.sockets.length, before);
    });

    test('a fully silent socket still reconnects', () async {
      final stalled = transport();
      await stream(15);
      await stream(45, heartbeat: false);
      expect(stalled.closeCalls, 1);
    });
  });

  test('a server that never sent a heartbeat is judged only by transcript silence', () async {
    final before = world.sockets.length;
    await stream(300, heartbeat: false, segmentEvery: 40);
    expect(transport().closeCalls, 0);
    expect(world.sockets.length, before);
  });

  test('silence while paused never reconnects', () async {
    await stream(15);
    await world.controller.pauseCapture();
    await world.settle();
    final before = world.sockets.length;
    await stream(300, heartbeat: false);
    expect(world.sockets.length, before, reason: 'no stall reconnect while paused');
  });

  test('dispose leaves no watchdog timer', () async {
    expect(world.controller.transcriptStallWatchdogArmedForTesting, true);
    controllerDisposed = true;
    world.disposeController();
    expect(world.controller.transcriptStallWatchdogArmedForTesting, false);
  });
}
