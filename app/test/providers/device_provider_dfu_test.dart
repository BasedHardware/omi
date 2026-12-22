import 'dart:async';
import 'dart:typed_data';

import 'package:connectivity_plus_platform_interface/connectivity_plus_platform_interface.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/services.dart';

class _Offline extends ConnectivityPlatform {
  @override
  Future<List<ConnectivityResult>> checkConnectivity() async => [ConnectivityResult.none];
  @override
  Stream<List<ConnectivityResult>> get onConnectivityChanged => const Stream.empty();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUpAll(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    ConnectivityPlatform.instance = _Offline();
    await ServiceManager.init();
  });
  tearDown(() => ServiceManager.instance().device.reconnectPaused = false);

  testWidgets('DFU waits for native BLE release even beyond the two-second settling delay', (tester) async {
    final provider = DeviceProvider()..connectedDevice = BtDevice.empty();
    addTearDown(provider.dispose);
    final messenger = tester.binding.defaultBinaryMessenger;
    final release = Completer<void>();
    var disconnecting = false;
    for (final method in ['configureSavedReconnect', 'unmanageDevice']) {
      final channel = 'dev.flutter.pigeon.omi_pigeon.BleHostApi.$method';
      messenger.setMockMessageHandler(channel, (_) async {
        if (method == 'unmanageDevice') {
          disconnecting = true;
          await release.future;
        }
        return BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>[]);
      });
      addTearDown(() => messenger.setMockMessageHandler(channel, null));
    }
    var prepared = false;
    final pending = Future<void>(() async {
      await provider.prepareDFU();
      prepared = true;
    });
    await tester.pump(const Duration(seconds: 3));
    expect(disconnecting, isTrue);
    expect(ServiceManager.instance().device.reconnectPaused, isTrue);
    expect(prepared, isFalse);
    release.complete();
    await tester.pump();
    await pending;
    expect(prepared, isTrue);
  });

  for (final scenario in [
    (dfu: true, failed: true),
    (dfu: true, failed: false),
    (dfu: false, failed: true),
  ]) {
    test('native release on connected Omi $scenario', () async {
      final service = ServiceManager.instance().device;
      final id = 'dfu-${scenario.dfu}-${scenario.failed}';
      final device = BtDevice(
        id: id,
        name: 'Omi Pendant',
        type: DeviceType.omi,
        rssi: -50,
        locator: DeviceLocator.bluetooth(deviceId: id),
      );
      addTearDown(() => BleBridge.instance.clearPeripheralForTesting(id));
      final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      var releases = 0;
      for (final method in [
        'getBluetoothState',
        'manageDevice',
        'configureSavedReconnect',
        'unmanageDevice',
        'isPeripheralConnected',
        'readCharacteristic',
        'writeCharacteristic'
      ]) {
        final channel = 'dev.flutter.pigeon.omi_pigeon.BleHostApi.$method';
        addTearDown(() => messenger.setMockMessageHandler(channel, null));
        messenger.setMockMessageHandler(channel, (_) async {
          final reply = <Object?>[];
          if (method == 'getBluetoothState') reply.add('on');
          if (method == 'manageDevice') scheduleMicrotask(() => BleBridge.instance.onDeviceReady(id, []));
          if (method == 'isPeripheralConnected') reply.add(true);
          if (method == 'readCharacteristic') reply.add(Uint8List(0));
          if (method == 'unmanageDevice') {
            releases++;
            if (scenario.failed) reply.addAll(['release_failed', 'native still owns the link', null]);
          }
          return BleHostApi.pigeonChannelCodec.encodeMessage(reply);
        });
      }
      service.addAuthorizedDevice(device);
      await service.ensureConnection(id, force: true);
      final connection = service.connectionFor(id)!;
      expect(connection.status, DeviceConnectionState.connected);
      final provider = DeviceProvider()..connectedDevice = device;
      addTearDown(provider.dispose);
      final release = scenario.dfu ? provider.prepareDFU() : service.disconnectDevice(id);
      if (scenario.dfu && scenario.failed) {
        await expectLater(release, throwsStateError);
      } else {
        await release;
      }
      expect(releases, 1);
      expect(service.connectionFor(id), isNull);
      expect(service.reconnectPaused, scenario.dfu);
      expect(await connection.transport.connectionStateStream.isEmpty.timeout(const Duration(seconds: 1)), isTrue);
    });
  }
}
