import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/connectors/bee_connection.dart';
import 'package:omi/services/devices/transports/device_transport.dart';

/// A link that is up but answers nothing.
class _SilentTransport extends DeviceTransport {
  @override
  String get deviceId => 'bee-1';
  @override
  Stream<DeviceTransportState> get connectionStateStream => const Stream.empty();
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  // Omi has no firmware compatibility check for these devices: when one answers no Device Information
  // request its version is a 1.0.0 placeholder. A NotePin on PLAUD firmware 2.2 paired, saw "current
  // firmware works great with Omi", and never recorded.
  for (final (type, vendorApp) in [
    (DeviceType.plaud, 'PLAUD'),
    (DeviceType.fieldy, 'Compass'),
    (DeviceType.friendPendant, 'Friend'),
    (DeviceType.limitless, 'Limitless'),
  ]) {
    test('the ${type.name} pairing note does not promise compatibility Omi cannot check', () {
      final device = BtDevice(name: 'Test device', id: 'id-1', type: type, rssi: -50);

      final message = device.getFirmwareWarningMessage();

      expect(message, isNot(contains('works great')));
      expect(message, contains('may not be supported'));
      expect(message, contains('$vendorApp app'));
      expect(device.getFirmwareWarningTitle(), 'Compatibility Note');
      // A "Don't show again" given to the old note must not hide this one.
      expect(device.firmwareWarningAcknowledgedKey, isNot('firmware_warning_acknowledged_DeviceType.${type.name}'));
    });
  }

  test('a Bee that reported a readable version keeps its note and acknowledgment key', () {
    final bee = BtDevice(name: 'Bee', id: 'bee-1', type: DeviceType.bee, rssi: -50).copyWith(firmwareRevision: '0.6.0');
    expect(bee.getFirmwareWarningMessage(), contains('works great'));
    expect(bee.firmwareWarningAcknowledgedKey, 'firmware_warning_acknowledged_DeviceType.bee');
  });

  test('a Bee that never reported its version is not called compatible', () async {
    final bee = BtDevice(name: 'Bee', id: 'bee-1', type: DeviceType.bee, rssi: -50);
    final connection = BeeDeviceConnection(bee, _SilentTransport());

    final info = await bee.getDeviceInfo(connection);

    expect(info.firmwareRevision, 'Unknown');
    expect(info.isBeeFirmwareUnsupported, isFalse, reason: 'no version is known to need a key');
    expect(info.getFirmwareWarningMessage(), isNot(contains('works great')));
    expect(info.getFirmwareWarningMessage(), contains('may not be supported'));
    // A "Don't show again" given to "works great" must not hide this one.
    expect(info.firmwareWarningAcknowledgedKey, isNot('firmware_warning_acknowledged_DeviceType.bee'));
  });
}
