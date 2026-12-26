import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/devices/transports/device_transport.dart';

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
}
