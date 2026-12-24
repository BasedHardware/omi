import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/services.dart';

BtDevice _device({required String id, required String name, DeviceType type = DeviceType.omi, int rssi = -60}) =>
    BtDevice(id: id, name: name, type: type, rssi: rssi);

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
}
