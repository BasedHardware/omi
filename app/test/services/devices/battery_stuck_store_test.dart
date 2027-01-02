import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/battery_display_policy.dart';
import 'package:omi/services/devices/battery_display_telemetry.dart';
import 'package:omi/services/devices/battery_stuck_store.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  test('round-trips a saved device and drops a forgotten one', () async {
    final omi = BtDevice(id: 'AA:BB', name: 'Omi', type: DeviceType.omi, rssi: -40);
    await SharedPreferencesUtil().btDeviceSet(omi);
    final at = DateTime.fromMillisecondsSinceEpoch(1764000000000);
    final store = PrefsBatteryStuckStore()..save({'AA:BB': (1, at), 'gone': (2, at)});
    expect(store.load(), {'AA:BB': (1, at)});

    await SharedPreferencesUtil().btDeviceForget('AA:BB');
    expect(store.load(), isEmpty, reason: 'Forget Device ends the stuck record');
    expect(SharedPreferencesUtil().getString(PrefsBatteryStuckStore.key), '{}',
        reason: 'the forgotten device id and reading are erased from disk');
  });

  test('a corrupt record reads as empty', () async {
    await SharedPreferencesUtil().saveString(PrefsBatteryStuckStore.key, '{"AA":"x"');
    await SharedPreferencesUtil().saveString(PrefsBatteryStuckStore.firstChargeKey, '{bad');
    await SharedPreferencesUtil().saveString(PrefsBatteryStuckStore.hiddenSinceKey, '{bad');
    final store = PrefsBatteryStuckStore();
    expect(store.load(), isEmpty);
    expect(store.loadFirstChargePending(), isEmpty);
    expect(store.loadHiddenSince(), isEmpty);
  });

  test('first-charge pending and hidden-since round-trip and drop on Forget Device', () async {
    final omi = BtDevice(id: 'AA:BB', name: 'Omi', type: DeviceType.omi, rssi: -40);
    final at = DateTime.fromMillisecondsSinceEpoch(1764000000000);
    final store = PrefsBatteryStuckStore();

    // First-charge pending may be saved before btDeviceSet finishes; load returns it once saved.
    store.saveFirstChargePending({'AA:BB': at, 'gone': at});
    await SharedPreferencesUtil().btDeviceSet(omi);
    expect(store.loadFirstChargePending(), {'AA:BB': at});

    store.saveHiddenSince(
        {'AA:BB': (BatteryHideReason.chargingLow, at, true), 'gone': (BatteryHideReason.flat, at, false)});
    expect(store.loadHiddenSince(), {'AA:BB': (BatteryHideReason.chargingLow, at, true)});

    await SharedPreferencesUtil().btDeviceForget('AA:BB');
    expect(store.loadFirstChargePending(), isEmpty);
    expect(store.loadHiddenSince(), isEmpty);
  });

  test('firmware classification identifies freeze-on-dock versions accurately', () {
    expect(classifyBatteryFirmwareFamily('3.0.19'), BatteryReadingRevealedFirmwareFamily.legacy3021OrOlder);
    expect(classifyBatteryFirmwareFamily('3.0.21'), BatteryReadingRevealedFirmwareFamily.legacy3021OrOlder);
    expect(classifyBatteryFirmwareFamily('3.0.24'), BatteryReadingRevealedFirmwareFamily.frozen3024Or26);
    expect(classifyBatteryFirmwareFamily('v3.0.26'), BatteryReadingRevealedFirmwareFamily.frozen3024Or26);
    expect(classifyBatteryFirmwareFamily('3.0.27'), BatteryReadingRevealedFirmwareFamily.newer3027Plus);
    expect(classifyBatteryFirmwareFamily('Unknown'), BatteryReadingRevealedFirmwareFamily.unknown);
    expect(classifyBatteryFirmwareFamily(null), BatteryReadingRevealedFirmwareFamily.unknown);

    expect(firmwareFreezesLowReadingWhileCharging('3.0.21'), isFalse);
    expect(firmwareFreezesLowReadingWhileCharging('3.0.24'), isTrue);
    expect(firmwareFreezesLowReadingWhileCharging('3.0.26'), isTrue);
    expect(firmwareFreezesLowReadingWhileCharging('3.0.27'), isFalse);
    expect(firmwareFreezesLowReadingWhileCharging(null), isFalse);
  });
}
