import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/http/api/device.dart';
import 'package:omi/env/env.dart';

Uri _latestUri({String? serial, String? deviceId}) => latestFirmwareVersionUri(
      deviceModelNumber: 'Omi CV 1',
      firmwareRevision: '3.0.21',
      hardwareRevision: '5.0',
      manufacturerName: 'Based Hardware',
      serialNumber: serial,
      deviceId: deviceId,
    );

void main() {
  setUp(() => Env.overrideApiBaseUrl('https://firmware.test.invalid/'));
  tearDown(Env.clearApiBaseUrlOverrideForTesting);

  test('latest firmware query sends the serial SHA-256 hex digest, never the raw serial', () {
    const serial = '1A2B3C4D5E6F7081';
    final uri = _latestUri(serial: serial);

    expect(uri.path, endsWith('/v2/firmware/latest'));
    expect(uri.queryParameters, {
      'device_model': 'Omi CV 1',
      'firmware_revision': '3.0.21',
      'hardware_revision': '5.0',
      'manufacturer_name': 'Based Hardware',
      'device_id': '251b333538ab7f5b63b8734c80793fca98bfb098d0bd174f58bdb3271be83a18',
    });
    expect(uri.toString(), isNot(contains(serial)));
    expect(_latestUri(serial: serial), uri);
    expect(
        _latestUri(serial: '2A2B3C4D5E6F7081').queryParameters['device_id'], isNot(uri.queryParameters['device_id']));
  });

  for (final serial in [null, '', '   ']) {
    test('latest firmware query omits device_id when serial is ${serial == null ? 'null' : 'blank ($serial)'}', () {
      final uri = _latestUri(serial: serial);

      expect(uri.queryParameters.containsKey('device_id'), isFalse);
      expect(
          uri.queryParameters.keys,
          unorderedEquals([
            'device_model',
            'firmware_revision',
            'hardware_revision',
            'manufacturer_name',
          ]));
      expect(uri.toString(), isNot(contains('device_id')));
    });
  }

  test('a CV1 offer names the unit by its hashed Bluetooth identifier on both platforms', () {
    String hashed(String id) => sha256.convert(utf8.encode(id)).toString();
    // Android: the identity address; iOS: the CoreBluetooth identifier. Case and spaces do not matter.
    const androidMac = 'C6:05:04:03:02:01';
    const iosUuid = 'E621E1F8-C36C-495A-93FC-0C247A3E6E5F';
    final android = _latestUri(deviceId: androidMac).queryParameters;
    final ios = _latestUri(deviceId: ' $iosUuid ').queryParameters;
    expect(android['peripheral_id'], hashed('c6:05:04:03:02:01'));
    expect(ios['peripheral_id'], hashed('e621e1f8-c36c-495a-93fc-0c247a3e6e5f'));
    expect(_latestUri(deviceId: androidMac.toLowerCase()).queryParameters['peripheral_id'], android['peripheral_id']);
    expect(firmwarePeripheralId(iosUuid), ios['peripheral_id']);
    for (final raw in [androidMac, iosUuid, androidMac.toLowerCase(), iosUuid.toLowerCase()]) {
      expect(_latestUri(deviceId: raw).toString(), isNot(contains(raw)));
    }

    // 3.0.21 has no DIS serial: the unit is still named, and no serial hash is made up.
    expect(android.containsKey('device_id'), isFalse);
    // With a serial (3.0.24 and later) both identities are sent; device_id stays the serial's.
    const serial = '1A2B3C4D5E6F7081';
    final both = _latestUri(serial: serial, deviceId: androidMac).queryParameters;
    expect(both['device_id'], _latestUri(serial: serial).queryParameters['device_id']);
    expect(both['peripheral_id'], android['peripheral_id']);

    for (final blank in [null, '', '   ']) {
      expect(_latestUri(deviceId: blank).queryParameters.containsKey('peripheral_id'), isFalse);
    }
  });

  test('other devices never send a peripheral identity', () {
    final uri = latestFirmwareVersionUri(
      deviceModelNumber: 'Friend',
      firmwareRevision: '2.0.10',
      hardwareRevision: '1',
      manufacturerName: 'Based Hardware',
      deviceId: 'C6:05:04:03:02:01',
    );
    expect(uri.queryParameters.containsKey('peripheral_id'), isFalse);
  });

  test('the stable firmware query carries the serial hash too, never the raw serial', () {
    const serial = '1A2B3C4D5E6F7081';
    final uri = stableFirmwareVersionUri(deviceModelNumber: 'Omi CV 1', serialNumber: serial);
    expect(uri.path, endsWith('/v2/firmware/stable'));
    expect(uri.queryParameters['device_id'], _latestUri(serial: serial).queryParameters['device_id']);
    expect(uri.toString(), isNot(contains(serial)));
    for (final blank in [null, '', '   ']) {
      final none = stableFirmwareVersionUri(deviceModelNumber: 'Omi CV 1', serialNumber: blank);
      expect(none.queryParameters.containsKey('device_id'), isFalse);
    }
  });
}
