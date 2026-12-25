import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/services/devices/discovery/native_bluetooth_discoverer.dart';
import 'package:omi/services/devices/models.dart';

BlePeripheral _peripheral(String name, List<String> services) =>
    BlePeripheral(uuid: 'AAAA-BBBB', name: name, rssi: -60, serviceUuids: services);

void main() {
  group('NativeBluetoothDiscoverer Bee discovery', () {
    test('a Bee named Bee is a Bee', () {
      expect(NativeBluetoothDiscoverer.peripheralToDevice(_peripheral('Bee', [])).type, DeviceType.bee);
    });

    test('Android expanded service identifies a nameless reset Bee', () {
      final p = _peripheral('', ['0000d5c4-0000-1000-8000-00805f9b34fb']);
      expect(NativeBluetoothDiscoverer.isSupportedPeripheral(p), isTrue);
      final device = NativeBluetoothDiscoverer.peripheralToDevice(p);
      expect(device.type, DeviceType.bee);
      expect(device.name, 'Bee');
    });

    test('a Bee advertising only the 16-bit service is a Bee', () {
      final p = _peripheral('', ['D5C4']);
      expect(NativeBluetoothDiscoverer.isSupportedPeripheral(p), isTrue);
      expect(NativeBluetoothDiscoverer.peripheralToDevice(p).type, DeviceType.bee);
    });

    test('a Bee advertising the 128-bit service is a Bee', () {
      final p = _peripheral('', [beeServiceUuid.toUpperCase()]);
      expect(NativeBluetoothDiscoverer.peripheralToDevice(p).type, DeviceType.bee);
    });

    test('the Omi service still wins over a Bee name or Bee service', () {
      final p = _peripheral('Omi BEEF', [omiServiceUuid, 'D5C4']);
      expect(NativeBluetoothDiscoverer.peripheralToDevice(p).type, DeviceType.omi);
    });

    test('an unrelated device stays unsupported', () {
      expect(NativeBluetoothDiscoverer.isSupportedPeripheral(_peripheral('Speaker', ['180D'])), isFalse);
    });
  });
}
