import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/services/capture/capture_seams.dart';

// Native capture health repairs a link that goes quiet. It may not do that to a pendant whose firmware
// sends nothing in a quiet room, so each authorization tells it which firmware it watches.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = 'dev.flutter.pigeon.omi_pigeon.BleHostApi.setCaptureAuthorized';
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  final sent = <List<Object?>>[];

  setUp(() async {
    sent.clear();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    messenger.setMockMessageHandler(channel, (message) async {
      sent.add(BleHostApi.pigeonChannelCodec.decodeMessage(message)! as List<Object?>);
      return BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>[null]);
    });
  });
  tearDown(() {
    debugDefaultTargetPlatformOverride = null;
    messenger.setMockMessageHandler(channel, null);
  });

  void save(String model, String firmware) => SharedPreferencesUtil().btDevice = BtDevice(
        id: 'pendant',
        name: 'Omi',
        type: DeviceType.omi,
        rssi: -40,
        modelNumber: model,
        firmwareRevision: firmware,
      );

  for (final (model, firmware, pauses) in [
    ('Omi CV 1', '3.0.18', true),
    ('Omi CV 1', '3.0.17', false),
    ('Omi CV 1', 'Unknown', false),
    ('Omi DevKit 2', '3.0.18', false),
  ]) {
    test('$model on $firmware: silence is ${pauses ? 'normal' : 'a stall'}', () async {
      save(model, firmware);
      const port = BleBridgeCaptureListeners();
      await port.setCaptureAuthorized('pendant', true);
      await port.setCaptureAuthorized('pendant', false);
      expect(sent, [
        ['pendant', true, pauses],
        ['pendant', false, pauses],
      ]);
    });
  }

  test('another saved pendant says nothing about this one', () async {
    save('Omi CV 1', '3.0.18');
    await const BleBridgeCaptureListeners().setCaptureAuthorized('other', true);
    expect(sent, [
      ['other', true, false],
    ]);
  });
}
