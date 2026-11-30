import 'dart:async';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/transports/device_transport.dart';

/// Records the order of bonding and characteristic traffic.
class _BondTransport extends DeviceTransport {
  _BondTransport({required this.features, this.bonds = true, this.dropsWhileBonding = false});

  final int features;
  final bool bonds;
  final bool dropsWhileBonding;
  bool _connected = true;
  final events = <String>[];
  final _state = StreamController<DeviceTransportState>.broadcast();

  @override
  String get deviceId => 'AA:BB:CC:DD:EE:01';

  @override
  Future<void> connect() async {}

  @override
  Future<void> disconnect() async {}

  @override
  Future<bool> isConnected() async => _connected;

  @override
  Future<bool> ping() async => true;

  @override
  Future<bool> requestBond() async {
    events.add('bond');
    if (dropsWhileBonding) _connected = false;
    return bonds;
  }

  @override
  Stream<List<int>> getCharacteristicStream(String serviceUuid, String characteristicUuid) => const Stream.empty();

  @override
  Future<List<int>> readCharacteristic(String serviceUuid, String characteristicUuid) async {
    events.add('read:$characteristicUuid');
    if (characteristicUuid == OmiDeviceConnection.featuresCharacteristicUuid) {
      return (ByteData(4)..setUint32(0, features, Endian.little)).buffer.asUint8List();
    }
    return const [];
  }

  @override
  Future<void> writeCharacteristic(String serviceUuid, String characteristicUuid, List<int> data) async {
    events.add('write:$characteristicUuid');
  }

  @override
  Stream<DeviceTransportState> get connectionStateStream => _state.stream;

  @override
  Future<void> dispose() async => _state.close();
}

// Firmware below the ring-custody probe keeps connect() to DIS, features and time sync.
BtDevice _device() =>
    BtDevice(id: 'AA:BB:CC:DD:EE:01', name: 'Omi', type: DeviceType.omi, rssi: -40, firmwareRevision: '3.0.10');

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  var pairingLost = 0;

  setUpAll(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  setUp(() {
    pairingLost = 0;
    BleBridge.instance.pairingLostCallback = () => pairingLost++;
  });

  tearDown(() => BleBridge.instance.pairingLostCallback = null);

  test('firmware without the encrypted-link bit is never asked to bond', () async {
    final t = _BondTransport(features: OmiFeatures.captureMute);
    await OmiDeviceConnection(_device(), t).connect();

    expect(t.events, isNot(contains('bond')));
    expect(t.events, contains('write:$timeSyncWriteCharacteristicUuid'));
    expect(pairingLost, 0);
  });

  test('firmware with the encrypted-link bit bonds before any protected write', () async {
    final t = _BondTransport(features: OmiFeatures.captureMute | OmiFeatures.encryptedLink);
    await OmiDeviceConnection(_device(), t).connect();

    final bond = t.events.indexOf('bond');
    expect(bond, greaterThanOrEqualTo(0));
    expect(t.events.indexWhere((e) => e.startsWith('write:')), greaterThan(bond));
    expect(pairingLost, 0);
  });

  test('a refused bond shows the pendant reset path and stops before protected traffic', () async {
    final t = _BondTransport(features: OmiFeatures.encryptedLink, bonds: false);

    await expectLater(OmiDeviceConnection(_device(), t).connect(), throwsA(isA<DeviceConnectionException>()));

    expect(pairingLost, 1);
    expect(BleBridge.instance.lastPairingLostNeedsPendantReset, isTrue);
    expect(t.events.where((e) => e.startsWith('write:')), isEmpty);
  });

  test('a link that drops while pairing is an ordinary disconnect', () async {
    final t = _BondTransport(features: OmiFeatures.encryptedLink, bonds: false, dropsWhileBonding: true);

    await expectLater(OmiDeviceConnection(_device(), t).connect(), throwsA(isA<DeviceConnectionException>()));

    expect(pairingLost, 0);
  });

  test('a native pairing loss on any other device keeps the existing Bluetooth-settings message', () async {
    await BleBridge.instance.onPeripheralDisconnected('limitless-1', 'pairing_lost');

    expect(pairingLost, 1);
    expect(BleBridge.instance.lastPairingLostNeedsPendantReset, isFalse);
  });
}
