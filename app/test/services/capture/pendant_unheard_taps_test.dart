// A pendant single tap that no Dart code can hear must still show up in `Pendant Voice Question Dropped`.
// iOS relaunches the app in the background without a Flutter scene, and a tap with no capture listener
// dies in the transport: both left no trace.
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/transports/native_ble_transport.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/recording_analytics.dart';

/// The transport stays disconnected, so no platform call is made.
class _IdleBleHostApi extends BleHostApi {}

void main() {
  late RecordingAnalytics analytics;

  setUp(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    AnalyticsManager.resetForTesting();
    analytics = RecordingAnalytics();
    AnalyticsManager.configure(analytics.adapter);
    await AnalyticsManager.init();
  });

  tearDown(AnalyticsManager.resetForTesting);

  Future<List<Object?>> drops() async {
    await AnalyticsManager.flushPending(force: true);
    return [for (final event in analytics.propertiesOf('Pendant Voice Question Dropped')) event['reason']];
  }

  test('taps iOS counted before the Flutter engine ran are reported once', () async {
    final directory = await Directory.systemTemp.createTemp('pendant_unheard_taps_');
    final world = await CaptureReplayWorld.boot(
      tempDir: directory,
      pendantCodec: BleAudioCodec.opus,
      initialPrefs: {'uid': 'owner', 'pendantButtonTapsBeforeFlutter': 2},
    );
    addTearDown(() async {
      await world.dispose();
      directory.deleteSync(recursive: true);
    });
    await world.settle();
    expect(await drops(), ['no_flutter_engine', 'no_flutter_engine']);
    expect(SharedPreferencesUtil().getInt('pendantButtonTapsBeforeFlutter'), 0);
  });

  test('a single tap with no button listener is reported; other states and heard taps are not', () async {
    final transport = NativeBleTransport('pendant-1', hostApi: _IdleBleHostApi());
    addTearDown(transport.dispose);
    final tap = Uint8List.fromList([1, 0, 0, 0]);
    BleBridge.instance
        .onCharacteristicValueUpdated('pendant-1', buttonServiceUuid, buttonTriggerCharacteristicUuid, tap);
    BleBridge.instance.onCharacteristicValueUpdated(
        'pendant-1', buttonServiceUuid, buttonTriggerCharacteristicUuid, Uint8List.fromList([2, 0, 0, 0]));
    final heard = <List<int>>[];
    final listener =
        transport.getCharacteristicStream(buttonServiceUuid, buttonTriggerCharacteristicUuid).listen(heard.add);
    addTearDown(listener.cancel);
    BleBridge.instance
        .onCharacteristicValueUpdated('pendant-1', buttonServiceUuid, buttonTriggerCharacteristicUuid, tap);
    await Future<void>.delayed(Duration.zero);
    expect(heard, hasLength(1));
    expect(await drops(), ['no_button_listener']);
  });
}
