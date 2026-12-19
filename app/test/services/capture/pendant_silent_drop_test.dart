// A pendant tap that ends without a voice request must say why in `Pendant Voice Question Dropped`.
// Silent returns made lost 1-taps impossible to place from telemetry.
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/providers/device_onboarding_provider.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';
import '../../support/recording_analytics.dart';

void main() {
  late Directory directory;
  late CaptureReplayWorld world;
  late RecordingAnalytics analytics;
  final pendant = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40);

  setUp(() async {
    directory = await Directory.systemTemp.createTemp('pendant_silent_drop_');
    world = await CaptureReplayWorld.boot(
      tempDir: directory,
      pendantCodec: BleAudioCodec.opus,
      initialPrefs: {'uid': 'owner'},
    );
    world.deviceConnection = ScriptedDeviceConnection();
    await world.controller.streamDeviceRecording(device: pendant);
    await world.settle();
    AnalyticsManager.resetForTesting();
    analytics = RecordingAnalytics();
    AnalyticsManager.configure(analytics.adapter);
    await AnalyticsManager.init();
  });

  tearDown(() async {
    await world.dispose();
    AnalyticsManager.resetForTesting();
    directory.deleteSync(recursive: true);
  });

  Future<List<Object?>> drops() async {
    await world.settle();
    await AnalyticsManager.flushPending(force: true);
    return [for (final event in analytics.propertiesOf('Pendant Voice Question Dropped')) event['reason']];
  }

  test('a button state the firmware does not define is reported', () async {
    world.controller.handleButtonEventForTesting(pendant.id, 9);
    expect(await drops(), ['unknown_button_state']);
  });

  test('press and release states stay silent', () async {
    world.controller.handleButtonEventForTesting(pendant.id, 4);
    world.controller.handleButtonEventForTesting(pendant.id, 5);
    expect(await drops(), isEmpty);
  });

  test('a single tap taken by the device tutorial outside its question step is reported', () async {
    final tutorial = DeviceOnboardingProvider()
      ..startOnboarding()
      ..advanceStep();
    world.controller.deviceOnboardingProvider = tutorial;
    world.controller.handleButtonEventForTesting(pendant.id, 1);
    world.controller.handleButtonEventForTesting(pendant.id, 2);
    expect(await drops(), ['tutorial_consumed']);
    expect(world.controller.hasVoiceCommandSessionForTesting, isFalse);
  });
}
