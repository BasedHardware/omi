import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/devices/transports/device_transport.dart';
import 'package:omi/services/services.dart';

BtDevice _device({required String id, required String name, DeviceType type = DeviceType.omi, int rssi = -60}) =>
    BtDevice(id: id, name: name, type: type, rssi: rssi);

/// A link that comes up, or one that Android ends at once.
class _Link extends DeviceTransport {
  _Link(this.deviceId, {required this.comesUp});

  @override
  final String deviceId;
  final bool comesUp;
  final _states = StreamController<DeviceTransportState>.broadcast(sync: true);
  bool _up = false;

  @override
  Stream<DeviceTransportState> get connectionStateStream => _states.stream;
  @override
  Future<void> connect() async {
    if (!comesUp) throw 'gatt_status_133';
    _up = true;
    _states.add(DeviceTransportState.connected);
  }

  @override
  Future<void> disconnect() async => _up = false;
  @override
  Future<bool> isConnected() async => _up;
  @override
  Future<bool> ping() async => _up;
  @override
  Stream<List<int>> getCharacteristicStream(String serviceUuid, String characteristicUuid) => const Stream.empty();
  @override
  Future<List<int>> readCharacteristic(String serviceUuid, String characteristicUuid) async => const [];
  @override
  Future<void> writeCharacteristic(String serviceUuid, String characteristicUuid, List<int> data) async {}
  @override
  Future<void> dispose() => _states.close();
}

void main() {
  setUp(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    try {
      await ServiceManager.init();
    } catch (_) {
      // Ignore if already initialized
    }
  });

  group('OnboardingProvider connection failure handling', () {
    test('handleTap failure retains found device row and emits error notification', () async {
      final provider = OnboardingProvider();
      final deviceProvider = DeviceProvider();
      provider.deviceProvider = deviceProvider;

      final testDevice = _device(id: 'FF:EE:DD:CC:BB:AA', name: 'My Omi Device');
      provider.onDevices([testDevice]);

      expect(provider.visibleDeviceList.any((d) => d.id == testDevice.id), isTrue);
      expect(provider.isSavedDevice(testDevice), isFalse);

      // Calling handleTap with an unconnectable fake device will trigger the catch block.
      await provider.handleTap(
        device: testDevice,
        isFromOnboarding: false,
      );

      // Verify state was reset properly so user can tap again
      expect(provider.isClicked, isFalse);
      expect(provider.connectingToDeviceId, isNull);
      expect(provider.isConnected, isFalse);

      // Key regression fix: the device must NOT have been silently removed from the list!
      expect(provider.visibleDeviceList.any((d) => d.id == testDevice.id), isTrue);
      expect(provider.foundDevicesMap.containsKey(testDevice.id), isTrue);

      // notifyError stores the code on MessageNotifierMixin.error for FoundDevices to display.
      expect(provider.error, 'DEVICE_CONNECT_FAILED');
    });

    test('a connect the pairing screen stopped ends quietly and can be tapped again', () async {
      final provider = OnboardingProvider();
      provider.deviceProvider = DeviceProvider();
      final testDevice = _device(id: 'AA:BB:CC:DD:EE:01', name: 'Omi');

      const unmanage = 'dev.flutter.pigeon.omi_pigeon.BleHostApi.unmanageDevice';
      final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      messenger.setMockMessageHandler(
          unmanage, (_) async => BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>[null]));
      addTearDown(() => messenger.setMockMessageHandler(unmanage, null));

      final tap = provider.handleTap(device: testDevice, isFromOnboarding: true, goNext: () => fail('not connected'));
      expect(provider.connectingToDeviceId, testDevice.id);
      await provider.cancelConnect(testDevice);
      expect(provider.isClicked, isFalse);
      expect(provider.connectingToDeviceId, isNull);
      await tap;

      expect(provider.error, isNull, reason: 'a stopped attempt reports no connect failure');
      expect(provider.pairingFailureReason, isNull);
      expect(provider.isClicked, isFalse);
    });

    test(
        'stopping the current device keeps its link and reconnect; stopping another device leaves '
        'a running attempt alone', () async {
      final provider = OnboardingProvider();
      provider.deviceProvider = DeviceProvider();
      final current = _device(id: 'AA:BB:CC:DD:EE:02', name: 'Omi');
      final other = _device(id: 'AA:BB:CC:DD:EE:03', name: 'Omi');
      await SharedPreferencesUtil().btDeviceSet(current);

      const unmanage = 'dev.flutter.pigeon.omi_pigeon.BleHostApi.unmanageDevice';
      final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      final unmanaged = <Object?>[];
      messenger.setMockMessageHandler(unmanage, (message) async {
        unmanaged.add(BleHostApi.pigeonChannelCodec.decodeMessage(message));
        return BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>[null]);
      });
      addTearDown(() => messenger.setMockMessageHandler(unmanage, null));

      await provider.cancelConnect(current);
      expect(unmanaged, isEmpty, reason: 'the current device is not disconnected');

      final tap = provider.handleTap(device: other, isFromOnboarding: true, goNext: () {});
      await provider.cancelConnect(current);
      expect(provider.connectingToDeviceId, other.id, reason: "another device's attempt keeps running");
      expect(provider.isClicked, isTrue);
      await tap;
    });
  });

  group('the link of a tapped device on Android', () {
    late List<_Link> links;
    // Friend stands in for any pendant: its connection sets nothing up on the link.
    final tapped = BtDevice(
      id: 'AA:BB:CC:DD:EE:21',
      name: 'Friend',
      type: DeviceType.friendPendant,
      rssi: -60,
      locator: DeviceLocator.bluetooth(deviceId: 'AA:BB:CC:DD:EE:21'),
    );
    const unmanage = 'dev.flutter.pigeon.omi_pigeon.BleHostApi.unmanageDevice';
    final messenger = TestWidgetsFlutterBinding.ensureInitialized().defaultBinaryMessenger;

    setUp(() {
      links = [];
      messenger.setMockMessageHandler(
          unmanage, (_) async => BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>[null]));
      ServiceManager.instance().device.devices.clear();
    });
    tearDown(() async {
      DeviceConnectionFactory.debugTransportOverride = null;
      await ServiceManager.instance().device.disconnectDevice(tapped.id);
      messenger.setMockMessageHandler(unmanage, null);
    });

    void giveLinks(List<bool> comeUp) {
      DeviceConnectionFactory.debugTransportOverride = (device) {
        links.add(_Link(device.id, comesUp: comeUp[links.length]));
        return links.last;
      };
    }

    Future<DeviceConnection?> link({bool android = true, bool Function()? cancelled}) =>
        OnboardingProvider().linkTapped(
          tapped,
          android: android,
          cancelled: cancelled ?? () => false,
          pause: Duration.zero,
        );

    test('comes up when the scan that ended meanwhile lost the device', () async {
      giveLinks([true]);
      expect((await link())?.status, DeviceConnectionState.connected);
    });

    test('a link Android ends at once is made again, once', () async {
      giveLinks([false, true]);
      expect((await link())?.status, DeviceConnectionState.connected);
      expect(links, hasLength(2));

      await ServiceManager.instance().device.disconnectDevice(tapped.id);
      links = [];
      giveLinks([false, false]);
      expect((await link())?.status, isNot(DeviceConnectionState.connected));
      expect(links, hasLength(2));
    });

    test('no second link after the reader forgot the device', () async {
      DeviceConnectionFactory.debugTransportOverride = (device) {
        SharedPreferencesUtil().saveStringList('manualBleDisconnects', [device.id]);
        links.add(_Link(device.id, comesUp: links.isNotEmpty));
        return links.last;
      };
      expect(await link(), isNull);
      expect(links, hasLength(1));
    });

    test('no second link after the reader stopped the attempt, or on iOS', () async {
      giveLinks([false, true]);
      expect(await link(cancelled: () => links.isNotEmpty), isNull);
      expect(links, hasLength(1));

      links = [];
      ServiceManager.instance().device.addAuthorizedDevice(tapped);
      expect(await link(android: false), isNull);
      expect(links, hasLength(1));
    });
  });
}
