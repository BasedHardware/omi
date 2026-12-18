import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/devices/discovery/native_bluetooth_discoverer.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

const _prefix = 'dev.flutter.pigeon.omi_pigeon.BleHostApi.';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('classifies short-ID and renamed pendants by the audio service UUID', () {
    for (final name in ['Omi', 'Omi BEEF', 'My Pendant']) {
      final peripheral = BlePeripheral(uuid: 'pendant', name: name, rssi: -55, serviceUuids: [omiServiceUuid]);
      expect(NativeBluetoothDiscoverer.isSupportedPeripheral(peripheral), isTrue);
      final device = NativeBluetoothDiscoverer.peripheralToDevice(peripheral);
      expect(device.type, DeviceType.omi);
      expect(device.name, name);
    }
  });

  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;

  late String adapterState;
  late List<BlePeripheral> advertised;
  ({DeviceScanEmptyDiagnosisScanOutcome outcome, int peripheralsSeen})? duringScan;

  void handle(String method, Object? Function() reply) {
    messenger.setMockMessageHandler('$_prefix$method', (message) async {
      return BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>[reply()]);
    });
  }

  setUp(() {
    adapterState = 'on';
    advertised = [];
    duringScan = null;
    handle('getBluetoothState', () => adapterState);
    handle('startScan', () {
      duringScan = NativeBluetoothDiscoverer.lastScan;
      advertised.forEach(BleBridge.instance.peripheralDiscoveredCallback!);
      return null;
    });
    handle('stopScan', () => null);
  });

  tearDown(() {
    for (final method in ['getBluetoothState', 'startScan', 'stopScan']) {
      messenger.setMockMessageHandler('$_prefix$method', null);
    }
  });

  BlePeripheral peripheral(String name, {List<String> services = const []}) =>
      BlePeripheral(uuid: name, name: name, rssi: -60, serviceUuids: services);

  test('a completed scan counts every named peripheral it heard, supported or not', () async {
    advertised = [peripheral('Headphones'), peripheral('Watch'), peripheral('TV')];
    final before = NativeBluetoothDiscoverer.scanSequence;

    final result = await NativeBluetoothDiscoverer().discover(timeout: 1);

    expect(result.devices, isEmpty);
    expect(NativeBluetoothDiscoverer.scanSequence, before + 1);
    expect(NativeBluetoothDiscoverer.lastScan.outcome, DeviceScanEmptyDiagnosisScanOutcome.completed);
    expect(NativeBluetoothDiscoverer.lastScan.peripheralsSeen, 3);
  });

  test('a scan in flight reports unfinished with no peripheral count', () async {
    advertised = [peripheral('Headphones')];

    await NativeBluetoothDiscoverer().discover(timeout: 1);

    expect(duringScan?.outcome, DeviceScanEmptyDiagnosisScanOutcome.unfinished);
    expect(duringScan?.peripheralsSeen, 0);
  });

  test('a blocked scan replaces an earlier count instead of reporting it again', () async {
    advertised = [peripheral('Headphones'), peripheral('Watch')];
    await NativeBluetoothDiscoverer().discover(timeout: 1);
    expect(NativeBluetoothDiscoverer.lastScan.peripheralsSeen, 2);

    adapterState = 'off';
    final result = await NativeBluetoothDiscoverer().discover(timeout: 1);

    expect(result.isBlocked, isTrue);
    expect(NativeBluetoothDiscoverer.lastScan.outcome, DeviceScanEmptyDiagnosisScanOutcome.blocked);
    expect(NativeBluetoothDiscoverer.lastScan.peripheralsSeen, 0);
  });

  test('a scan the native side rejects reports failed and clears the earlier count', () async {
    advertised = [peripheral('Headphones')];
    await NativeBluetoothDiscoverer().discover(timeout: 1);
    expect(NativeBluetoothDiscoverer.lastScan.peripheralsSeen, 1);

    messenger.setMockMessageHandler('${_prefix}startScan', (message) async {
      return BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>['scan_failed', 'CoreBluetooth refused', null]);
    });

    await expectLater(NativeBluetoothDiscoverer().discover(timeout: 1), throwsA(isA<PlatformException>()));
    expect(NativeBluetoothDiscoverer.lastScan.outcome, DeviceScanEmptyDiagnosisScanOutcome.failed);
    expect(NativeBluetoothDiscoverer.lastScan.peripheralsSeen, 0);
  });

  test('a scan already in flight when the window opens reports its real outcome, not not_started', () async {
    advertised = [peripheral('Headphones'), peripheral('Watch')];
    ({int sequence, bool inFlight})? mark;
    handle('startScan', () {
      mark = NativeBluetoothDiscoverer.markScanWindow(); // Connect opens mid-scan.
      advertised.forEach(BleBridge.instance.peripheralDiscoveredCallback!);
      return null;
    });

    final result = await NativeBluetoothDiscoverer().discover(timeout: 1);

    expect(result.devices, isEmpty);
    final scan = NativeBluetoothDiscoverer.scanSince(mark!);
    expect(scan.outcome, DeviceScanEmptyDiagnosisScanOutcome.completed);
    expect(scan.peripheralsSeen, 2);
  });

  test('a scan that finished before the window opens is not reported for it', () async {
    advertised = [peripheral('Headphones'), peripheral('Watch')];
    await NativeBluetoothDiscoverer().discover(timeout: 1);

    final scan = NativeBluetoothDiscoverer.scanSince(NativeBluetoothDiscoverer.markScanWindow());

    expect(scan.outcome, DeviceScanEmptyDiagnosisScanOutcome.notStarted);
    expect(scan.peripheralsSeen, 0);
  });

  test('anonymous advertisements count as heard without becoming devices', () async {
    advertised = [
      BlePeripheral(uuid: 'anon-1', name: '', rssi: -70, serviceUuids: []),
      BlePeripheral(uuid: 'anon-2', name: '', rssi: -72, serviceUuids: []),
      BlePeripheral(uuid: 'anon-1', name: '', rssi: -69, serviceUuids: []), // Same advertiser again.
    ];

    final result = await NativeBluetoothDiscoverer().discover(timeout: 1);

    expect(result.devices, isEmpty);
    expect(NativeBluetoothDiscoverer.lastScan.outcome, DeviceScanEmptyDiagnosisScanOutcome.completed);
    expect(NativeBluetoothDiscoverer.lastScan.peripheralsSeen, 2);
  });

  test('a nameless Bee advertising only its service still surfaces for pairing', () async {
    advertised = [
      BlePeripheral(uuid: 'anon-noise', name: '', rssi: -70, serviceUuids: ['180D']), // Unrelated, stays out.
      BlePeripheral(uuid: 'bee-16bit', name: '', rssi: -55, serviceUuids: ['D5C4']),
      BlePeripheral(uuid: 'bee-128bit', name: '', rssi: -58, serviceUuids: [beeServiceUuid.toUpperCase()]),
    ];

    final result = await NativeBluetoothDiscoverer().discover(timeout: 1);

    expect(result.devices.map((d) => d.id), containsAll(['bee-16bit', 'bee-128bit']));
    expect(result.devices.every((d) => d.type == DeviceType.bee), isTrue);
    expect(result.devices.any((d) => d.id == 'anon-noise'), isFalse);
    expect(NativeBluetoothDiscoverer.lastScan.peripheralsSeen, 3);
  });
}
