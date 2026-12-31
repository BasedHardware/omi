// The real BeeDeviceConnection under the real CaptureController: readable sound always reaches the server.
import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/audio_sources/microphone_input.dart';
import 'package:omi/services/devices/bee_key_store.dart';
import 'package:omi/services/devices/connectors/bee_cloud_crypto.dart';
import 'package:omi/services/devices/connectors/bee_connection.dart';
import 'package:omi/services/devices/connectors/bee_protocol.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/transports/device_transport.dart';
import 'package:omi/services/sockets/pure_socket.dart';
import 'package:omi/utils/enums.dart';

import '../../support/capture/capture_replay_world.dart';

/// One plain ADTS frame of 8 bytes; the last byte is its number.
List<int> adts(int n) => [0xFF, 0xF1, 0x60, 0x40, 0x01, 0x1F, 0xFC, n];

class LiveTransport extends DeviceTransport {
  LiveTransport(this.id);
  final String id;
  final control = StreamController<List<int>>.broadcast();
  final audio = StreamController<List<int>>.broadcast(sync: true);
  final states = StreamController<DeviceTransportState>.broadcast(sync: true);
  List<int>? firmware;
  bool Function(int cmd) writeFails = (_) => false;
  bool idsRefused = false;
  final writes = <int>[];
  int packet = 0;

  void plain(int n) => audio.add([packet++ & 0xFF, 0, ...adts(n)]);

  @override
  String get deviceId => id;
  @override
  Future<void> connect() async => states.add(DeviceTransportState.connected);
  @override
  Future<void> disconnect() async {}
  @override
  Future<bool> isConnected() async => true;
  @override
  Future<bool> ping() async => true;
  @override
  Stream<List<int>> getCharacteristicStream(String s, String c) =>
      c == beeAudioCharacteristicUuid ? audio.stream : control.stream;
  @override
  Future<List<int>> readCharacteristic(String s, String c) async => [];
  @override
  Future<void> writeCharacteristic(String s, String c, List<int> d) async {
    final cmd = d[0] | (d[1] << 8);
    writes.add(cmd);
    if (writeFails(cmd)) throw PlatformException(code: 'WRITE_FAILED');
    if (cmd == beeCmdGetSecureIds && idsRefused) {
      scheduleMicrotask(() => control.add([0x03, 0x80]));
      return;
    }
    final List<int>? payload = switch (cmd) {
      beeCmdGetFirmwareVersion => firmware,
      0xC006 => const [1],
      0xC00F => const [80, 0],
      _ => null,
    };
    if (payload != null) scheduleMicrotask(() => control.add([0x00, 0x80, cmd & 0xFF, cmd >> 8, ...payload]));
  }

  @override
  Stream<DeviceTransportState> get connectionStateStream => states.stream;
  @override
  Future<void> dispose() async {}
}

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
  final bee = BtDevice(id: 'bee-1', name: 'Bee', type: DeviceType.bee, rssi: -40);
  BeeEncryptionStatus? status() => BeeDeviceConnection.encryptionStatus.value[bee.id];
  void set(BeeEncryptionStatus? v) => BeeDeviceConnection.encryptionStatus.value = v == null ? const {} : {bee.id: v};
  List<int> sent() => [for (final s in world.sockets) ...s.transport.sentBinary.map((p) => p.last)];

  setUp(() async {
    BeeKeyStore.backendForTesting = InMemoryBeeSecureBackend();
    set(null);
    directory = await Directory.systemTemp.createTemp('bee_real_sound_');
    world = await CaptureReplayWorld.boot(
        tempDir: directory,
        pendantCodec: BleAudioCodec.aac,
        initialPrefs: {'uid': 'owner-a'},
        microphoneInput: _Microphone.new);
  });
  tearDown(() async {
    await world.controller.pendingSourceSwitch;
    await world.dispose();
    set(null);
    directory.deleteSync(recursive: true);
  });

  Future<void> closeSilent() async {
    world.socket!.emitClose(1001);
    await world.settle();
    await world.elapse(const Duration(seconds: 20));
  }

  group('real Bee connection', () {
    late LiveTransport link;
    late BeeDeviceConnection conn;

    Future<void> connectBee() async {
      conn = BeeDeviceConnection(bee, link);
      world.deviceConnectionOverride = (_) async => conn;
      await conn.connect();
      await world.controller.streamDeviceRecording(device: bee);
      await world.settle();
      expect(world.controller.recordingState, RecordingState.deviceRecord);
      expect(world.socket!.status, PureSocketStatus.connected);
    }

    test('plain 0.6.0: sound goes on after the server closes the socket', () async {
      link = LiveTransport(bee.id)..firmware = const [0, 6, 0];
      await connectBee();
      expect(status(), isNull);
      link.plain(1);
      await world.settle();
      await closeSilent();
      link.plain(2);
      await world.settle();
      expect(sent(), [1, 2]);
    });

    test('no version: held first sound arrives once and in order', () async {
      link = LiveTransport(bee.id)..idsRefused = true;
      await connectBee();
      expect(status(), BeeEncryptionStatus.awaitingAudio);
      await closeSilent();
      for (var n = 1; n <= 3; n++) {
        link.plain(n);
      }
      await world.settle();
      await world.elapse(const Duration(seconds: 20));
      link.plain(4);
      link.plain(5); // Without a version, a frame goes out once the next one confirms it.
      await world.settle();
      expect(status(), isNull);
      expect(sent(), [1, 2, 3, 4]);
    }, timeout: const Timeout(Duration(seconds: 60)));

    test('failed setup: readable sound survives a socket close and reads as listening', () async {
      link = LiveTransport(bee.id)..writeFails = (cmd) => cmd == beeCmdGetFirmwareVersion || cmd == beeCmdGetSecureIds;
      await connectBee();
      expect(status(), BeeEncryptionStatus.setupFailed);
      link.plain(1);
      link.plain(2);
      await world.settle();
      expect(sent(), [1]);
      expect(status(), isNull, reason: 'sound that decodes is readable, whatever the setup said');
      await closeSilent();
      for (var n = 3; n <= 41; n++) {
        link.plain(n);
        await world.elapse(const Duration(seconds: 15));
      }
      expect(sent().last, 40);
      expect(sent().length, greaterThan(30));
    });

    test('key fetched again on a working Bee and the page left early: sound goes on', () async {
      const key = [0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17, 0x18, 0x19, 0x1a, 0x1b, 0x1c, 0x1d, 0x1e, 0x1f];
      const nonce = [0xa1, 0xa2, 0xa3, 0xa4, 0xa5, 0xa6, 0xa7, 0xa8, 0xa9, 0xaa, 0xab, 0xac];
      link = LiveTransport(bee.id)..firmware = const [0, 6, 0];
      await connectBee();
      conn.debugSetEncryptedSession(key, nonce);
      final d = BeeAudioDecryptor(key);
      var seq = 0;
      void sealed(int n) {
        final s = seq++;
        link.audio.add([0, 0, s >> 8, s & 0xFF, ...d.decrypt(adts(n), beeCounterBlock(nonce, s)!)]);
      }

      sealed(1);
      sealed(2);
      await world.settle();
      expect(status(), BeeEncryptionStatus.ready);
      // BeeAudioKeyPage._runFetch returns right after this when the page is gone.
      final token = [0xbe, 0xef, 0, 1, 1, 2, 3, 4, 5, 6, 7, 8, ...key, ...List.filled(80, 0x33)];
      await BeeDeviceConnection.storeFetchedKey(
          bee.id, '0102030405060708', Future.value(BeeKeyFetchResult(Uint8List.fromList(token), 'x')));
      expect(status(), BeeEncryptionStatus.keySaved);
      sealed(3);
      await world.settle();
      expect(sent(), isNotEmpty, reason: 'still decoding on the open socket');
      expect(status(), BeeEncryptionStatus.ready);
      final before = sent().length;
      await closeSilent();
      for (var n = 4; n <= 30; n++) {
        sealed(n);
        await world.elapse(const Duration(seconds: 15));
      }
      expect(sent().length, greaterThan(before + 20));
    });

    test('sound held for the Bee never goes into the phone recording that follows it', () async {
      link = LiveTransport(bee.id)..firmware = const [0, 6, 0];
      await connectBee();
      await closeSilent();
      world.setConnected(false);
      link.plain(77);
      await world.elapse(const Duration(seconds: 20));
      expect(world.controller.canStartPhoneMic, isFalse, reason: 'the Bee holds capture until it leaves');
      world.controller.updateRecordingDevice(null);
      await world.settle();
      world.setConnected(true);
      final before = world.sockets.length;
      await world.controller.startPhoneMic();
      await world.settle();
      await world.elapse(const Duration(seconds: 20));
      expect(world.sockets.length, greaterThan(before));
      expect(sent(), isNot(contains(77)));
    });

    test('encrypted sound without a version is never called readable, sent, or given a new socket', () async {
      link = LiveTransport(bee.id)..idsRefused = true;
      await connectBee();
      expect(status(), BeeEncryptionStatus.awaitingAudio);
      const key = [0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17, 0x18, 0x19, 0x1a, 0x1b, 0x1c, 0x1d, 0x1e, 0x1f];
      const nonce = [0xa1, 0xa2, 0xa3, 0xa4, 0xa5, 0xa6, 0xa7, 0xa8, 0xa9, 0xaa, 0xab, 0xac];
      final d = BeeAudioDecryptor(key);
      var bytes = 0;
      for (var s = 0; s < 1000 && status() != null; s++) {
        final plain = [for (var i = 0; i < 160; i++) (i * 7 + s) & 0xFF];
        link.audio.add([0, 0, s >> 8, s & 0xFF, ...d.decrypt(plain, beeCounterBlock(nonce, s)!)]);
        bytes += 160;
      }
      await world.settle();
      expect(status(), isNotNull, reason: 'called plain and readable after $bytes bytes of encrypted sound');
      expect(sent(), isEmpty);
      final before = world.sockets.length;
      await closeSilent();
      expect(world.sockets.length, before);
    }, timeout: const Timeout(Duration(seconds: 60)));
  });
}
