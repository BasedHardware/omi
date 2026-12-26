import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/devices/connectors/omiglass_connection.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/transports/device_transport.dart';
import 'package:omi/services/devices/transports/native_ble_transport.dart';

const _uuid = 'AA:BB:CC:DD:EE:61';

class _OtaHostApi extends BleHostApi {
  final writes = <List<int>>[];
  int reads = 0;

  @override
  Future<bool> isPeripheralConnected(String uuid) async => true;

  @override
  Future<Uint8List> readCharacteristic(String peripheralUuid, String serviceUuid, String characteristicUuid) async {
    reads++;
    return Uint8List.fromList([0x00]);
  }

  @override
  Future<void> writeCharacteristic(
    String peripheralUuid,
    String serviceUuid,
    String characteristicUuid,
    Uint8List data,
  ) async {
    writes.add(data.toList());
  }
}

/// A non-native transport that, like Watch or Ray-Ban, reads empty and drops writes.
class _SilentTransport extends DeviceTransport {
  int writes = 0;

  @override
  String get deviceId => 'glass-silent';

  @override
  Future<void> connect() async {}

  @override
  Future<void> disconnect() async {}

  @override
  Future<bool> isConnected() async => true;

  @override
  Future<bool> ping() async => true;

  @override
  Stream<List<int>> getCharacteristicStream(String s, String c) => const Stream.empty();

  @override
  Future<List<int>> readCharacteristic(String s, String c) async => [];

  @override
  Future<void> writeCharacteristic(String s, String c, List<int> d) async => writes++;

  @override
  Stream<DeviceTransportState> get connectionStateStream => const Stream.empty();

  @override
  Future<void> dispose() async {}
}

OmiGlassConnection _connection(DeviceTransport transport) =>
    OmiGlassConnection(BtDevice(id: _uuid, name: 'OmiGlass', type: DeviceType.openglass, rssi: -40), transport);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late _OtaHostApi host;
  late OmiGlassConnection connection;

  setUp(() {
    host = _OtaHostApi();
    final transport = NativeBleTransport(_uuid, hostApi: host);
    addTearDown(transport.dispose);
    connection = _connection(transport);
  });

  test('a glass without the OTA characteristic reports no OTA and writes nothing', () async {
    BleBridge.instance.onDeviceReady(_uuid, [
      BleService(uuid: omiServiceUuid, characteristicUuids: [audioDataStreamCharacteristicUuid]),
    ]);

    expect(await connection.isOtaSupported(), isFalse);
    expect(await connection.setOtaWifiCredentials('home', 'password'), isFalse);
    expect(await connection.setOtaFirmwareUrl('https://example.invalid/fw.bin'), isFalse);
    expect(await connection.startOtaUpdate(), isFalse);
    expect(host.writes, isEmpty);
  });

  test('a glass exposing the OTA characteristic still updates', () async {
    BleBridge.instance.onDeviceReady(_uuid, [
      BleService(uuid: omiGlassOtaServiceUuid, characteristicUuids: [omiGlassOtaControlCharacteristicUuid]),
    ]);

    expect(await connection.isOtaSupported(), isTrue);
    expect(await connection.startOtaUpdate(), isTrue);
    expect(host.writes, [
      [otaCmdStartOta],
    ]);
  });

  test('a transport that reads empty is not taken as OTA support', () async {
    final transport = _SilentTransport();
    final glass = _connection(transport);

    expect(await glass.isOtaSupported(), isFalse);
    expect(await glass.setOtaWifiCredentials('home', 'password'), isFalse);
    expect(await glass.startOtaUpdate(), isFalse);
    expect(transport.writes, 0);
  });
}
