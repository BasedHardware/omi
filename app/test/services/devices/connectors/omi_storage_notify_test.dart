import 'dart:async';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/devices/transports/device_transport.dart';
import 'package:omi/services/devices/transports/native_ble_transport.dart';

import '../../../helpers/fake_time.dart';

/// Replays [replies] on the storage data characteristic after each write.
class _StorageTransport extends DeviceTransport {
  final _data = StreamController<List<int>>.broadcast();
  List<List<int>> replies = [];
  final writes = <List<int>>[];

  @override
  String get deviceId => 'omi-storage-test';

  @override
  Future<void> connect() async {}

  @override
  Future<void> disconnect() async {}

  @override
  Future<bool> isConnected() async => true;

  @override
  Future<bool> ping() async => true;

  @override
  Stream<List<int>> getCharacteristicStream(String s, String c) => _data.stream;

  @override
  Future<List<int>> readCharacteristic(String s, String c) async => [];

  @override
  Future<void> writeCharacteristic(String s, String c, List<int> d) async {
    writes.add(d);
    for (final reply in replies) {
      _data.add(reply);
    }
  }

  @override
  Stream<DeviceTransportState> get connectionStateStream => const Stream.empty();

  @override
  Future<void> dispose() async {}
}

/// A connected pendant that answers storage commands only while the phone is subscribed to them.
class _StorageHost extends BleHostApi {
  int subscribes = 0;
  int failures = 0;

  /// Older firmware answers the same command byte with its file list instead of the ring INFO.
  bool multiFile = false;
  final writes = <List<int>>[];
  bool _notifying = false;

  @override
  Future<bool> isPeripheralConnected(String uuid) async => true;

  @override
  Future<void> unmanageDevice(String uuid) async {}

  @override
  Future<void> subscribeCharacteristic(String uuid, String service, String characteristic) async {
    subscribes++;
    if (failures > 0) {
      failures--;
      throw StateError('BUSY');
    }
    _notifying = true;
  }

  @override
  Future<void> writeCharacteristic(String uuid, String service, String characteristic, Uint8List data) async {
    writes.add(data);
    if (!_notifying) return;
    final reply = multiFile
        ? Uint8List.fromList([0x01, 0x65, 0x00, 0x00, 0x10, 0x00, 0x00, 0x04, 0x00])
        : (Uint8List(31)..[0] = RingProtocol.notifyInfo);
    scheduleMicrotask(() => BleBridge.instance.onCharacteristicValueUpdated(uuid, service, characteristic, reply));
  }
}

OmiDeviceConnection _connection(DeviceTransport transport) =>
    OmiDeviceConnection(BtDevice(id: 'omi', name: 'Omi', type: DeviceType.omi, rssi: -40), transport);

void main() {
  late _StorageTransport transport;
  late OmiDeviceConnection connection;

  setUp(() {
    transport = _StorageTransport();
    connection = _connection(transport);
  });

  test('a 31-byte ring INFO starting with 0x02 is not a two-file list', () async {
    final info = List<int>.generate(31, (i) => i == 0 ? 0x02 : 0xA0 + i);
    final oneFile = [0x01, 0x65, 0x00, 0x00, 0x10, 0x00, 0x00, 0x04, 0x00];
    transport.replies = [info, oneFile];

    final files = await connection.performListStorageFiles();

    expect(files, hasLength(1));
    expect(files.single.timestamp, 0x65000010);
    expect(files.single.sizeBytes, 0x400);
  });

  test('an empty file list is still a single zero byte', () async {
    transport.replies = [
      [0x00],
    ];

    expect(await connection.performListStorageFiles(), isEmpty);
  });

  test('a multi-byte notify starting with 0x00 is not a delete ack', () async {
    transport.replies = [
      List<int>.filled(20, 0x00),
      [0x01],
    ];

    expect(await connection.performDeleteStorageFile(3), isFalse);
    expect(transport.writes.single, [0x12, 0x03]);
  });

  test('the single-byte 0x00 ack after a data notify reports success', () async {
    transport.replies = [
      List<int>.filled(20, 0x00),
      [0x00],
    ];

    expect(await connection.performDeleteStorageFile(3), isTrue);
  });

  testFakeTime('one failed storage subscribe is retried, so stored recordings answer without a reconnect', () async {
    final host = _StorageHost()..failures = 1;
    final native = NativeBleTransport('omi', hostApi: host);
    addTearDown(native.dispose);
    BleBridge.instance.onDeviceReady('omi', [
      BleService(uuid: storageDataStreamServiceUuid, characteristicUuids: [storageDataStreamCharacteristicUuid]),
    ]);
    final connection = _connection(native);
    // The listener the app keeps on stored recordings while the pendant is connected.
    final listener = await connection.performGetBleStorageBytesListener(onStorageBytesReceived: (_) {});
    addTearDown(() => listener?.cancel());
    await Future<void>.delayed(const Duration(milliseconds: 400));

    expect(await connection.getRingInfo(), isNotNull);
    host.multiFile = true;
    expect(await connection.listStorageFiles(), hasLength(1));
    expect(host.writes, [
      [0x10],
      [0x10],
    ]);
    expect(host.subscribes, 2);
  });
}
