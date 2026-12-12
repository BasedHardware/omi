import 'dart:async';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/bee_key_store.dart';
import 'package:omi/services/devices/connectors/bee_cloud_api.dart';
import 'package:omi/services/devices/connectors/bee_connection.dart';
import 'package:omi/services/devices/connectors/bee_protocol.dart';
import 'package:omi/services/devices/models.dart' show beeAudioCharacteristicUuid;
import 'package:omi/services/devices/transports/device_transport.dart';

class _SealedBee extends DeviceTransport {
  @override
  final String deviceId;
  final int secureIdByte;
  final control = StreamController<List<int>>.broadcast();

  _SealedBee(this.deviceId, this.secureIdByte);

  @override
  Future<void> connect() async {}

  @override
  Future<void> disconnect() async {}

  @override
  Future<bool> isConnected() async => true;

  @override
  Future<bool> ping() async => true;

  @override
  Stream<List<int>> getCharacteristicStream(String service, String characteristic) =>
      characteristic == beeAudioCharacteristicUuid ? const Stream.empty() : control.stream;

  @override
  Future<List<int>> readCharacteristic(String service, String characteristic) async => [];

  @override
  Future<void> writeCharacteristic(String service, String characteristic, List<int> data) async {
    final command = data[0] | data[1] << 8;
    final reply = switch (command) {
      beeCmdGetFirmwareVersion => [1, 6, 0],
      beeCmdGetSecureIds => [...List.filled(8, secureIdByte), 1],
      beeCmdGetSessionNonce => List.filled(12, 0),
      beeCmdGetDeviceState => [0, 1],
      _ => throw StateError('Unexpected command $command'),
    };
    control.add([0, 0x80, data[0], data[1], ...reply]);
  }

  @override
  Stream<DeviceTransportState> get connectionStateStream => const Stream.empty();

  @override
  Future<void> dispose() => control.close();
}

void main() {
  test('a sealed second bracelet cannot use the first bracelet’s key', () async {
    FlutterSecureStorage.setMockInitialValues({});
    final key = BeeKeyMaterial.fromBytes(List.filled(16, 1))!;
    await BeeKeyStore.save('0101010101010101', key);

    Future<BeeDeviceConnection> connect(String id, int secureIdByte) async {
      final transport = _SealedBee(id, secureIdByte);
      final connection = BeeDeviceConnection(
        BtDevice(id: id, name: 'Bee', type: DeviceType.bee, rssi: -40, firmwareRevision: '0.6.1'),
        transport,
      );
      addTearDown(() async {
        await connection.disconnect();
        await transport.dispose();
      });
      await connection.connect();
      return connection;
    }

    final first = await connect('bee-a', 1);
    expect(first.device.isBeeFirmwareUnsupported, isFalse);
    expect(first.encryptionStatus.value, isNot('Encrypted audio ready'));

    const frame = [0xff, 0xf1, 0x50, 0x80, 0x01, 0x1f, 0xfc, 0x42];
    List<int> packet(List<int> key) => [
          0,
          0,
          0,
          0,
          ...BeeAudioDecryptor(key).decrypt(frame, List.filled(16, 0)),
        ];
    expect(first.processAudioFrames(packet(key.ctrKey)), [frame]);
    expect(first.encryptionStatus.value, 'Encrypted audio ready');

    final second = await connect('bee-b', 2);
    expect(second.secureDeviceIdHex, '0202020202020202');
    expect(second.device.isBeeFirmwareUnsupported, isTrue);
    expect(second.audioUnavailable.value, isTrue);
    expect(second.encryptionStatus.value, isNot('Encrypted audio ready'));
    expect(first.encryptionStatus.value, 'Encrypted audio ready');

    await BeeKeyStore.save('0303030303030303', key);
    final incorrectKey = await connect('bee-c', 3);
    expect(incorrectKey.processAudioFrames(packet(List.filled(16, 0))), isEmpty);
    expect(incorrectKey.audioUnavailable.value, isTrue);
    expect(incorrectKey.encryptionStatus.value, isNot('Encrypted audio ready'));
  });

  test('the direct key fetch sends no request to a host outside the Bee allowlist', () async {
    var requests = 0;
    final client = MockClient((_) async {
      requests++;
      return http.Response('', 500);
    });
    addTearDown(client.close);
    await expectLater(
      BeeCloudApi.fetchBraceletToken(
        host: 'example.invalid',
        deviceIdHex: '0101010101010101',
        proof: 'test-proof',
        secret: 'test-secret',
        sessionToken: 'test-token',
        client: client,
      ),
      throwsA(isA<BeeCloudException>()),
    );
    expect(requests, 0);
  });
}
