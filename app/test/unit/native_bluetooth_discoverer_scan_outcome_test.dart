import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/devices/discovery/native_bluetooth_discoverer.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

import '../helpers/fake_time.dart';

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

  testFakeTime('a completed scan counts every named peripheral it heard, supported or not', () async {
    advertised = [peripheral('Headphones'), peripheral('Watch'), peripheral('TV')];
    final before = NativeBluetoothDiscoverer.scanSequence;

    final result = await NativeBluetoothDiscoverer().discover(timeout: 1);

    expect(result.devices, isEmpty);
    expect(NativeBluetoothDiscoverer.scanSequence, before + 1);
    expect(NativeBluetoothDiscoverer.lastScan.outcome, DeviceScanEmptyDiagnosisScanOutcome.completed);
    expect(NativeBluetoothDiscoverer.lastScan.peripheralsSeen, 3);
  });

  testFakeTime('a reset Bee advertising its service with no name still surfaces for pairing', () async {
    // A freshly reset Bee advertises its 16-bit service id (d5c4) with no local
    // name. A name-only admission gate dropped it before it could be classified,
    // so it never showed up to pair. It is admitted by service now.
    advertised = [
      BlePeripheral(uuid: 'bee-reset', name: '', rssi: -50, serviceUuids: ['d5c4']),
      peripheral('Headphones'),
    ];

    final result = await NativeBluetoothDiscoverer().discover(timeout: 1);

    expect(result.devices.length, 1);
    expect(result.devices.single.type, DeviceType.bee);
  });

  testFakeTime('pending native acceptance does not count as a started scan', () async {
    advertised = [peripheral('Headphones')];

    await NativeBluetoothDiscoverer().discover(timeout: 1);

    expect(duringScan?.outcome, DeviceScanEmptyDiagnosisScanOutcome.notStarted);
    expect(duringScan?.peripheralsSeen, 0);
  });

  testFakeTime('a blocked scan replaces an earlier count instead of reporting it again', () async {
    advertised = [peripheral('Headphones'), peripheral('Watch')];
    await NativeBluetoothDiscoverer().discover(timeout: 1);
    expect(NativeBluetoothDiscoverer.lastScan.peripheralsSeen, 2);

    adapterState = 'off';
    final result = await NativeBluetoothDiscoverer().discover(timeout: 1);

    expect(result.isBlocked, isTrue);
    expect(NativeBluetoothDiscoverer.lastScan.outcome, DeviceScanEmptyDiagnosisScanOutcome.blocked);
    expect(NativeBluetoothDiscoverer.lastScan.peripheralsSeen, 0);
  });

  testFakeTime('a scan the native side rejects reports failed and clears the earlier count', () async {
    advertised = [peripheral('Headphones')];
    await NativeBluetoothDiscoverer().discover(timeout: 1);
    expect(NativeBluetoothDiscoverer.lastScan.peripheralsSeen, 1);

    messenger.setMockMessageHandler('${_prefix}startScan', (message) async {
      return BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>['channel-error', 'CoreBluetooth refused', null]);
    });

    await expectLater(NativeBluetoothDiscoverer().discover(timeout: 1), throwsA(isA<PlatformException>()));
    expect(NativeBluetoothDiscoverer.lastScan.outcome, DeviceScanEmptyDiagnosisScanOutcome.failed);
    expect(NativeBluetoothDiscoverer.lastScan.peripheralsSeen, 0);
  });

  testWidgets('a native block is never acknowledged as a started or completed scan', (tester) async {
    messenger.setMockMessageHandler('${_prefix}startScan', (message) async {
      return BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>['scan_blocked', 'bluetooth_off', null]);
    });
    final result = await NativeBluetoothDiscoverer().discover();
    expect(result.isBlocked, isTrue);
    expect(NativeBluetoothDiscoverer.lastScan.outcome, DeviceScanEmptyDiagnosisScanOutcome.blocked);
  });

  testWidgets('Android registration failure interrupts the wait and cannot complete as empty', (tester) async {
    final scan = NativeBluetoothDiscoverer().discover();
    await tester.pump();
    expect(NativeBluetoothDiscoverer.lastScan.outcome, DeviceScanEmptyDiagnosisScanOutcome.unfinished);
    final failure = expectLater(
        scan,
        throwsA(isA<PlatformException>()
            .having((e) => e.code, 'code', 'scan_failed')
            .having((e) => e.details, 'details', 2)));
    BleBridge.instance.onScanFailed(2);
    await tester.pump();
    await failure;
    expect(BleBridge.instance.scanFailedCallback, isNull);
    await tester.pump(const Duration(seconds: 6));
    expect(NativeBluetoothDiscoverer.lastScan.outcome, DeviceScanEmptyDiagnosisScanOutcome.scanFailed);
  });

  testWidgets('a scan already in flight when the window opens reports its real outcome', (tester) async {
    advertised = [peripheral('Headphones'), peripheral('Watch')];
    final result = NativeBluetoothDiscoverer().discover(timeout: 1);
    await tester.pump();
    final mark = NativeBluetoothDiscoverer.markScanWindow();
    expect(mark.inFlight, isTrue);
    await tester.pump(const Duration(seconds: 1));
    expect((await result).devices, isEmpty);
    final scan = NativeBluetoothDiscoverer.scanSince(mark);
    expect(scan.outcome, DeviceScanEmptyDiagnosisScanOutcome.completed);
    expect(scan.peripheralsSeen, 2);
  });

  testFakeTime('a scan that finished before the window opens is not reported for it', () async {
    advertised = [peripheral('Headphones'), peripheral('Watch')];
    await NativeBluetoothDiscoverer().discover(timeout: 1);

    final scan = NativeBluetoothDiscoverer.scanSince(NativeBluetoothDiscoverer.markScanWindow());

    expect(scan.outcome, DeviceScanEmptyDiagnosisScanOutcome.notStarted);
    expect(scan.peripheralsSeen, 0);
  });

  testFakeTime('anonymous advertisements count as heard without becoming devices', () async {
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
}
