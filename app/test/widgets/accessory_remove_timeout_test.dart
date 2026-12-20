import 'dart:async';

import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/onboarding/variants/pocket/accessory_pairing_step.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';

// Remove From Omi must finish even when the native unmanage call never returns.
void main() {
  const id = 'A1B2C3D4-0000-4000-8000-00000000BEEF';
  final device =
      BtDevice(name: 'Omi', id: id, type: DeviceType.omi, rssi: 0, locator: DeviceLocator.bluetooth(deviceId: id));

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    final previous = AccessorySetup.instance;
    AccessorySetup.instance = AccessorySetup(
      isIOS: true,
      debugLog: (_) {},
      invoke: (method, [args]) async => switch (method) {
        'isSupported' => true,
        'status' => {'active': true, 'accessories': <Object>[]},
        'remove' => {'removed': true, 'found': true},
        _ => null,
      },
    );
    addTearDown(() => AccessorySetup.instance = previous);
  });

  test('a hung forget gives up after 10 seconds and the removal still succeeds', () {
    fakeAsync((async) {
      String? forgotten;
      bool? result;
      unawaited(removeAccessoryDevice(device, forgetDevice: (id) {
        forgotten = id;
        return Completer<void>().future; // never completes
      }).then((value) => result = value));

      async.elapse(const Duration(seconds: 9));
      expect(forgotten, id);
      expect(result, isNull, reason: 'still waiting on the unmanage call');

      async.elapse(const Duration(seconds: 1));
      expect(result, isTrue);
    });
  });

  test('a prompt forget completes without waiting for the timeout', () async {
    var calls = 0;
    expect(await removeAccessoryDevice(device, forgetDevice: (_) async => calls++), isTrue);
    expect(calls, 1);
  });
}
