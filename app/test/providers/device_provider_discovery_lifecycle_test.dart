import 'package:connectivity_plus_platform_interface/connectivity_plus_platform_interface.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/services.dart';

class _OfflineConnectivity extends ConnectivityPlatform {
  @override
  Future<List<ConnectivityResult>> checkConnectivity() async => [
        ConnectivityResult.none,
      ];

  @override
  Stream<List<ConnectivityResult>> get onConnectivityChanged => const Stream.empty();
}

void main() {
  setUpAll(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    ConnectivityPlatform.instance = _OfflineConnectivity();
    try {
      await ServiceManager.init();
    } catch (_) {}
  });

  tearDown(() {
    TestWidgetsFlutterBinding.instance.handleAppLifecycleStateChanged(
      AppLifecycleState.resumed,
    );
  });

  testWidgets('discovery pauses while locked and stays off once connected', (
    tester,
  ) async {
    final devices = DeviceProvider(chargingConnectionLoader: (_) async => null);
    addTearDown(devices.dispose);

    devices.startDiscoveryScanningForTesting();
    expect(devices.hasActiveDiscoveryTimer, isTrue);

    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    expect(devices.hasActiveDiscoveryTimer, isFalse);
    await tester.pump(const Duration(seconds: 12));
    expect(devices.hasActiveDiscoveryTimer, isFalse);

    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    expect(devices.hasActiveDiscoveryTimer, isTrue);

    devices.setIsConnected(true);
    expect(devices.hasActiveDiscoveryTimer, isFalse);

    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    expect(devices.hasActiveDiscoveryTimer, isFalse);
  });

  testWidgets('a paired pendant does not install a discovery timer', (
    tester,
  ) async {
    SharedPreferencesUtil().btDevice = BtDevice(
      id: 'pendant-1',
      name: 'Omi',
      type: DeviceType.omi,
      rssi: -40,
    );
    addTearDown(() {
      SharedPreferencesUtil().btDevice = BtDevice(
        id: '',
        name: '',
        type: DeviceType.omi,
        rssi: 0,
      );
    });
    final devices = DeviceProvider(chargingConnectionLoader: (_) async => null);
    addTearDown(devices.dispose);

    devices.startDiscoveryScanningForTesting();
    expect(devices.hasActiveDiscoveryTimer, isFalse);

    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    expect(devices.hasActiveDiscoveryTimer, isFalse);
  });
}
