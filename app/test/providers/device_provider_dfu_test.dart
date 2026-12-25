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
    final provider = DeviceProvider()
      ..connectedDevice = BtDevice.empty().copyWith(id: 'target')
      ..isConnected = true;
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
      await provider.prepareDFU('target');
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

  for (final (live, connected) in [(null, false), ('other', true), ('target', false)]) {
    test('DFU refuses a stale target before BLE teardown (live: $live, connected: $connected)', () async {
      final provider = DeviceProvider()
        ..connectedDevice = live == null ? null : BtDevice.empty().copyWith(id: live)
        ..isConnected = connected;
      addTearDown(provider.dispose);
      final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      final calls = <String>[];
      for (final method in ['configureSavedReconnect', 'unmanageDevice']) {
        final channel = 'dev.flutter.pigeon.omi_pigeon.BleHostApi.$method';
        addTearDown(() => messenger.setMockMessageHandler(channel, null));
        messenger.setMockMessageHandler(channel, (_) async {
          calls.add(method);
          return BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>[]);
        });
      }
      await expectLater(provider.prepareDFU('target'), throwsStateError);
      expect(calls, isEmpty);
      expect(ServiceManager.instance().device.reconnectPaused, isFalse);
    });
  }

  test('a late disarm after timeout cannot release the next DFU attempt', () async {
    final owner = DeviceService(reconnectKilled: () => true)..reconnectPaused = true;
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    final disarm = Completer<void>();
    final calls = <String>[];
    for (final method in ['configureSavedReconnect', 'unmanageDevice']) {
      final channel = 'dev.flutter.pigeon.omi_pigeon.BleHostApi.$method';
      addTearDown(() => messenger.setMockMessageHandler(channel, null));
      messenger.setMockMessageHandler(channel, (_) async {
        calls.add(method);
        if (method == 'configureSavedReconnect') await disarm.future;
        return BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>[]);
      });
    }
    final old = owner.disconnectDevice('dfu', requireNativeRelease: true);
    await expectLater(old.timeout(Duration.zero), throwsA(isA<TimeoutException>()));
    expect(calls, ['configureSavedReconnect']);
    owner.reconnectPaused = false;
    owner.reconnectPaused = true;
    disarm.complete();
    await expectLater(old, throwsStateError);
    expect(calls, ['configureSavedReconnect']);
  });

  for (final scenario in [
    (dfu: true, connected: true, failure: 'unmanage'),
    (dfu: true, connected: true, failure: null),
    (dfu: false, connected: true, failure: 'unmanage'),
    for (final connected in [true, false])
      for (final error in ['temporarily_unavailable', 'unsupported', 'missing_channel'])
        (dfu: true, connected: connected, failure: error),
  ]) {
    test('native release on Omi $scenario', () async {
      final service = ServiceManager.instance().device;
      final id = 'dfu-${scenario.dfu}-${scenario.connected}-${scenario.failure}';
      final device = BtDevice(
        id: id,
        name: 'Omi Pendant',
        type: DeviceType.omi,
        rssi: -50,
        locator: DeviceLocator.bluetooth(deviceId: id),
      );
      addTearDown(() => BleBridge.instance.clearPeripheralForTesting(id));
      final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      final calls = <Object?>[];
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
        messenger.setMockMessageHandler(channel, (message) async {
          final reply = <Object?>[];
          if (method == 'getBluetoothState') reply.add('on');
          if (method == 'manageDevice') {
            // A pendant without the features characteristic: nothing to secure.
            final services = [BleService(uuid: '180a', characteristicUuids: [])];
            scheduleMicrotask(() => BleBridge.instance.onDeviceReady(id, services));
          }
          if (method == 'isPeripheralConnected') reply.add(true);
          if (method == 'readCharacteristic') reply.add(Uint8List(0));
          if (method == 'configureSavedReconnect' || method == 'unmanageDevice') {
            calls.add([method, BleHostApi.pigeonChannelCodec.decodeMessage(message)]);
          }
          if (method == 'configureSavedReconnect' && scenario.failure != null && scenario.failure != 'unmanage') {
            if (scenario.failure == 'missing_channel') return null;
            reply.addAll([scenario.failure, 'native intent still armed', null]);
          }
          if (method == 'unmanageDevice' && scenario.failure == 'unmanage') {
            reply.addAll(['release_failed', 'native still owns the link', null]);
          }
          return BleHostApi.pigeonChannelCodec.encodeMessage(reply);
        });
      }
      if (scenario.connected) {
        service.addAuthorizedDevice(device);
        await service.ensureConnection(id, force: true);
      }
      final connection = service.connectionFor(id);
      expect(connection?.status, scenario.connected ? DeviceConnectionState.connected : null);
      final provider = DeviceProvider()
        ..connectedDevice = device
        ..isConnected = true;
      addTearDown(provider.dispose);
      final release = scenario.dfu ? provider.prepareDFU(id) : service.disconnectDevice(id);
      if (scenario.dfu && scenario.failure != null) {
        await expectLater(release, throwsStateError);
      } else {
        await release;
      }
      expect(calls, [
        if (scenario.dfu)
          [
            'configureSavedReconnect',
            [id, false]
          ],
        [
          'unmanageDevice',
          [id]
        ],
      ]);
      expect(service.connectionFor(id), isNull);
      expect(service.reconnectPaused, scenario.dfu);
      if (connection != null) {
        expect(await connection.transport.connectionStateStream.isEmpty.timeout(const Duration(seconds: 1)), isTrue);
      }
    });
  }
}
