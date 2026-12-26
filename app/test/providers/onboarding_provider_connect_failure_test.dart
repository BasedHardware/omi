import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/pages/onboarding/variants/pocket/accessory_pairing_step.dart' show releaseAccessory;
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/devices/transports/device_transport.dart';
import 'package:omi/services/services.dart';

BtDevice _device({required String id, required String name, DeviceType type = DeviceType.omi, int rssi = -60}) =>
    BtDevice(id: id, name: name, type: type, rssi: rssi);

/// A link that comes up, or one that ends at once; [lost] when iOS says the radio link was lost.
class _Link extends DeviceTransport implements LinkLossReporter {
  _Link(this.deviceId, {required this.comesUp, this.lost = false});

  final bool lost;
  @override
  bool get linkLost => !comesUp && lost;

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

/// The app's device state, as far as a connect sets it.
class _Devices extends ChangeNotifier implements DeviceProvider {
  @override
  BtDevice? connectedDevice;
  @override
  bool isConnected = false;
  @override
  int get batteryLevel => -1;
  @override
  Future<void> setConnectedDevice(BtDevice? device) async => connectedDevice = device;
  @override
  void setIsConnected(bool value) => isConnected = value;
  @override
  Future<void> scanAndConnectToDevice() async {}

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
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

    test('refusing the Android window is an answer: no dialog asks to pair again', () async {
      const requests = 'dev.flutter.pigeon.omi_pigeon.BleHostApi';
      final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      final asked = <Object?>[];
      messenger.setMockMessageHandler('$requests.stopScan', (_) async {
        return BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>[null]);
      });
      messenger.setMockMessageHandler('$requests.requestCompanionDeviceAssociation', (message) async {
        asked.addAll(BleHostApi.pigeonChannelCodec.decodeMessage(message)! as List<Object?>);
        return BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>['']);
      });
      addTearDown(() {
        messenger.setMockMessageHandler('$requests.stopScan', null);
        messenger.setMockMessageHandler('$requests.requestCompanionDeviceAssociation', null);
      });
      expect(SharedPreferencesUtil().companionAssociationPrompted, isFalse);

      await OnboardingProvider().askCompanionAssociation('AA:BB:CC:DD:EE:01');

      expect(asked, ['AA:BB:CC:DD:EE:01']);
      expect(SharedPreferencesUtil().companionAssociationPrompted, isTrue);
    });

    test('an Omi that just connected is not given back to iOS while it is being saved', () async {
      const id = 'A1B2C3D4-0000-4000-8000-000000000001';
      final picked = BtDevice(
          id: id, name: 'Omi', type: DeviceType.friendPendant, rssi: 0, locator: DeviceLocator.bluetooth(deviceId: id));
      final givenBack = <Object?>[];
      final previous = AccessorySetup.instance;
      AccessorySetup.instance = AccessorySetup(
        isIOS: true,
        debugLog: (_) {},
        invoke: (method, [arguments]) async {
          if (method == 'remove') givenBack.add(arguments);
          return method == 'isSupported' ? true : null;
        },
      );
      DeviceConnectionFactory.debugTransportOverride = (device) => _Link(device.id, comesUp: true);
      addTearDown(() {
        AccessorySetup.instance = previous;
        DeviceConnectionFactory.debugTransportOverride = null;
      });

      final provider = OnboardingProvider()..deviceProvider = _Devices();
      final connect = provider.connectAuthorizedDevice(picked);
      for (var i = 0; i < 300 && !provider.isSettlingConnection; i++) {
        await Future<void>.delayed(const Duration(milliseconds: 10));
      }
      expect(provider.isSaving(picked), isTrue);
      expect(provider.isSaving(_device(id: 'AA:BB:CC:DD:EE:05', name: 'Omi')), isFalse);

      await releaseAccessory(picked, provider);
      expect(givenBack, isEmpty);
      expect(await connect, isTrue);
      expect(SharedPreferencesUtil().btDevice.id, id);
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

  group('the link of a tapped device', () {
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

    void giveLinks(List<bool> comeUp, {bool lost = false}) {
      DeviceConnectionFactory.debugTransportOverride = (device) {
        links.add(_Link(device.id, comesUp: comeUp[links.length], lost: lost));
        return links.last;
      };
    }

    Future<DeviceConnection?> link({bool android = true, bool Function()? cancelled, bool Function()? onScreen}) =>
        OnboardingProvider().linkTapped(
          tapped,
          android: android,
          cancelled: cancelled ?? () => false,
          onScreen: onScreen,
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

    test('no second link after the reader stopped the attempt, or for a failure on iOS that is no lost link', () async {
      giveLinks([false, true]);
      expect(await link(cancelled: () => links.isNotEmpty), isNull);
      expect(links, hasLength(1));

      links = [];
      ServiceManager.instance().device.addAuthorizedDevice(tapped);
      expect(await link(android: false), isNull);
      expect(links, hasLength(1));
    });

    test('on iOS a lost first link is made again, once', () async {
      ServiceManager.instance().device.addAuthorizedDevice(tapped);
      giveLinks([false, true], lost: true);
      expect((await link(android: false))?.status, DeviceConnectionState.connected);
      expect(links, hasLength(2));

      await ServiceManager.instance().device.disconnectDevice(tapped.id);
      links = [];
      ServiceManager.instance().device.addAuthorizedDevice(tapped);
      giveLinks([false, false], lost: true);
      expect((await link(android: false))?.status, isNot(DeviceConnectionState.connected));
      expect(links, hasLength(2));
    });

    test('on iOS no second link after the reader stopped the attempt or left the screen', () async {
      for (final stopped in [true, false]) {
        links = [];
        ServiceManager.instance().device.addAuthorizedDevice(tapped);
        giveLinks([false, true], lost: true);
        expect(
          await link(
            android: false,
            cancelled: () => stopped && links.isNotEmpty,
            onScreen: () => stopped || links.isEmpty,
          ),
          isNull,
        );
        expect(links, hasLength(1));
      }
    });
  });
}
