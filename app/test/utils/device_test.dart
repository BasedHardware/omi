import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/utils/device.dart';

void main() {
  test('stock Omi names accept the factory short ID without matching variants', () {
    expect(DeviceUtils.isDefaultOmiName('Omi'), isTrue);
    expect(DeviceUtils.isDefaultOmiName('Omi 0BEE'), isTrue);
    expect(DeviceUtils.getDeviceImagePath(deviceName: 'Omi 0BEE'), DeviceUtils.getDeviceImagePath(deviceName: 'Omi'));
    for (final name in [null, 'Omi DevKit 2', 'OmiGlass', 'Omi Neo', 'Omi G000', 'Omi 00000']) {
      expect(DeviceUtils.isDefaultOmiName(name), isFalse, reason: '$name');
    }
  });

  group('DeviceUtils.analyticsHardwareFamily', () {
    BtDevice device(DeviceType type, String model, {String name = 'Omi'}) =>
        BtDevice(id: 'device-id', name: name, type: type, rssi: -50, modelNumber: model);

    test('normalizes Omi hardware variants', () {
      expect(DeviceUtils.analyticsHardwareFamily(device(DeviceType.omi, 'Omi CV 1')), 'omi_cv1');
      expect(DeviceUtils.analyticsHardwareFamily(device(DeviceType.omi, 'Omi DevKit 2')), 'omi_devkit');
      expect(DeviceUtils.analyticsHardwareFamily(device(DeviceType.omi, 'Omi Neo')), 'omi_neo');
      expect(DeviceUtils.analyticsHardwareFamily(device(DeviceType.openglass, 'Unknown')), 'omi_glass');
    });

    test('normalizes partner hardware without using arbitrary model text', () {
      expect(DeviceUtils.analyticsHardwareFamily(device(DeviceType.limitless, 'Limitless Pendant')), 'limitless');
      expect(DeviceUtils.analyticsHardwareFamily(device(DeviceType.friendPendant, 'Model 1')), 'friend_pendant');
      expect(DeviceUtils.analyticsHardwareFamily(device(DeviceType.raybanMeta, 'Ray-Ban Meta')), 'rayban_meta');
    });
  });

  group('DeviceUtils.pausesAudioInSilence', () {
    BtDevice device(DeviceType type, String model, {String? firmware = '3.0.21'}) =>
        BtDevice(id: 'device-id', name: 'Omi', type: type, rssi: -50, modelNumber: model, firmwareRevision: firmware);

    test('CV1 firmware 3.0.18 and later pauses audio in silence', () {
      expect(DeviceUtils.pausesAudioInSilence(device(DeviceType.omi, 'Omi CV 1')), isTrue);
      expect(DeviceUtils.pausesAudioInSilence(device(DeviceType.omi, 'Omi CV 1', firmware: '3.0.18')), isTrue);
      expect(DeviceUtils.pausesAudioInSilence(device(DeviceType.omi, 'Unknown')), isTrue,
          reason: 'a failed model read falls back to the advertised CV1 name');
    });

    test('earlier or unknown CV1 firmware and other devices stream continuously', () {
      expect(DeviceUtils.pausesAudioInSilence(device(DeviceType.omi, 'Omi CV 1', firmware: '3.0.17')), isFalse);
      expect(DeviceUtils.pausesAudioInSilence(device(DeviceType.omi, 'Omi CV 1', firmware: 'Unknown')), isFalse);
      expect(DeviceUtils.pausesAudioInSilence(device(DeviceType.omi, 'Omi DevKit 2')), isFalse);
      expect(DeviceUtils.pausesAudioInSilence(device(DeviceType.limitless, 'Limitless Pendant')), isFalse);
      expect(DeviceUtils.pausesAudioInSilence(device(DeviceType.raybanMeta, 'Ray-Ban Meta')), isFalse);
    });
  });

  group('DeviceUtils.isOmiDevKit', () {
    test('detects DevKit 2 by model number', () {
      expect(DeviceUtils.isOmiDevKit(modelNumber: 'OMI DEVKIT 2'), isTrue);
    });

    test('detects DevKit by advertised name', () {
      expect(DeviceUtils.isOmiDevKit(deviceName: 'Omi DevKit'), isTrue);
    });

    test('detects the spaced "Dev Kit" spelling (Friend Dev Kit 1)', () {
      expect(DeviceUtils.isOmiDevKit(deviceName: 'Friend Dev Kit 1'), isTrue);
      expect(DeviceUtils.isOmiDevKit(modelNumber: 'Omi Dev Kit 2'), isTrue);
    });

    test('is case-insensitive', () {
      expect(DeviceUtils.isOmiDevKit(modelNumber: 'omi devkit 2'), isTrue);
    });

    test('consumer pendant is NOT a DevKit', () {
      expect(DeviceUtils.isOmiDevKit(modelNumber: 'Omi', deviceName: 'Omi'), isFalse);
    });

    test("default 'Omi Device' fallback is NOT a DevKit (contains DEV but not DEVKIT)", () {
      expect(DeviceUtils.isOmiDevKit(modelNumber: 'Omi Device', deviceName: 'Omi'), isFalse);
    });

    test('Neo consumer device is NOT a DevKit', () {
      expect(DeviceUtils.isOmiDevKit(modelNumber: 'Omi Neo', deviceName: 'Neo'), isFalse);
    });

    test('null / empty inputs are NOT a DevKit', () {
      expect(DeviceUtils.isOmiDevKit(), isFalse);
      expect(DeviceUtils.isOmiDevKit(modelNumber: '', deviceName: ''), isFalse);
    });
  });

  // The "How to use your Omi" tutorial is CV1-only. Other omi-enumerated
  // variants (DevKit, Glass, Neo, Friend) share DeviceType.omi, so isOmiCv1
  // distinguishes them by GATT model number / advertised name.
  group('DeviceUtils.isOmiCv1', () {
    test('CV1 model is CV1', () {
      expect(DeviceUtils.isOmiCv1(modelNumber: 'Omi CV 1'), isTrue);
    });

    test("default 'Omi Device' fallback is treated as CV1", () {
      expect(DeviceUtils.isOmiCv1(modelNumber: 'Omi Device', deviceName: 'Omi'), isTrue);
    });

    test('DevKit 2 is NOT CV1', () {
      expect(DeviceUtils.isOmiCv1(modelNumber: 'Omi DevKit 2'), isFalse);
    });

    test('DevKit by name is NOT CV1', () {
      expect(DeviceUtils.isOmiCv1(deviceName: 'Omi DevKit'), isFalse);
    });

    test('Friend DevKit 1 is NOT CV1', () {
      expect(DeviceUtils.isOmiCv1(modelNumber: 'Friend DevKit 1'), isFalse);
    });

    test('Friend Dev Kit 1 (spaced) is NOT CV1 — the forced-onboarding regression', () {
      expect(DeviceUtils.isOmiCv1(deviceName: 'Friend Dev Kit 1'), isFalse);
      expect(DeviceUtils.isOmiCv1(modelNumber: 'Friend Dev Kit 1'), isFalse);
    });

    test('Glass is NOT CV1', () {
      expect(DeviceUtils.isOmiCv1(modelNumber: 'OMI Glass'), isFalse);
    });

    test('Neo is NOT CV1', () {
      expect(DeviceUtils.isOmiCv1(modelNumber: 'Neo One', deviceName: 'Neo'), isFalse);
    });

    test('is case-insensitive', () {
      expect(DeviceUtils.isOmiCv1(modelNumber: 'omi devkit 2'), isFalse);
    });

    test('a non-variant name alone is enough to treat as CV1', () {
      expect(DeviceUtils.isOmiCv1(deviceName: 'Omi'), isTrue);
    });

    test('concrete CV1 model is authoritative — name cannot veto it', () {
      expect(DeviceUtils.isOmiCv1(modelNumber: 'Omi CV 1', deviceName: 'Omi Neo'), isTrue);
    });

    test('generic fallback model defers to the name (DevKit with failed read)', () {
      expect(DeviceUtils.isOmiCv1(modelNumber: 'Omi Device', deviceName: 'Omi DevKit'), isFalse);
      expect(DeviceUtils.isOmiCv1(modelNumber: 'Unknown', deviceName: 'Omi DevKit'), isFalse);
    });

    test('no identifier at all is NOT positively CV1', () {
      expect(DeviceUtils.isOmiCv1(), isFalse);
      expect(DeviceUtils.isOmiCv1(modelNumber: '', deviceName: ''), isFalse);
      expect(DeviceUtils.isOmiCv1(modelNumber: '   ', deviceName: '  '), isFalse);
    });
  });

  group('DeviceUtils.firmwareFloor', () {
    FirmwareFloor floor(String current, Object? min) =>
        DeviceUtils.firmwareFloor(currentFirmware: current, minVersion: min);

    test('below, equal and above the minimum', () {
      expect(floor('3.0.21', '3.0.22'), FirmwareFloor.belowMinimum);
      expect(floor('3.0.22', '3.0.22'), FirmwareFloor.met);
      expect(floor('3.0.27', '3.0.22'), FirmwareFloor.met);
    });

    test('reads a v prefix and whitespace on either side like the backend', () {
      expect(floor('3.0.21', 'v3.0.22'), FirmwareFloor.belowMinimum);
      expect(floor('3.0.21', ' V3.0.22 '), FirmwareFloor.belowMinimum);
      expect(floor(' 3.0.22 ', 'v3.0.22'), FirmwareFloor.met);
      expect(floor('v3.0.21', '3.0.22'), FirmwareFloor.belowMinimum);
    });

    test('a malformed declared minimum fails closed; an absent one refuses nothing', () {
      expect(floor('3.0.27', 'not-a-version'), FirmwareFloor.floorUnreadable);
      expect(floor('3.0.27', 'v'), FirmwareFloor.floorUnreadable);
      expect(floor('3.0.21', null), FirmwareFloor.met);
      expect(floor('3.0.21', '  '), FirmwareFloor.met);
    });

    test('a failed revision read is unknown; a custom non-semver build may proceed', () {
      for (final sentinel in ['', ' ', 'Unknown', 'unknown']) {
        expect(floor(sentinel, '3.0.22'), FirmwareFloor.currentUnknown, reason: sentinel);
      }
      expect(floor('not-a-version', '3.0.22'), FirmwareFloor.met);
      expect(floor('dev', '3.0.22'), FirmwareFloor.met);
    });
  });
}
