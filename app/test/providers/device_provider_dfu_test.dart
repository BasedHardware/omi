import 'dart:async';

import 'package:connectivity_plus_platform_interface/connectivity_plus_platform_interface.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/services.dart';

class _Offline extends ConnectivityPlatform {
  @override
  Future<List<ConnectivityResult>> checkConnectivity() async => [ConnectivityResult.none];
  @override
  Stream<List<ConnectivityResult>> get onConnectivityChanged => const Stream.empty();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('DFU waits for native BLE release even beyond the two-second settling delay', (tester) async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    ConnectivityPlatform.instance = _Offline();
    await ServiceManager.init();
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
}
