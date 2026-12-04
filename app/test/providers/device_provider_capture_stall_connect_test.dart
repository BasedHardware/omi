import 'package:connectivity_plus_platform_interface/connectivity_plus_platform_interface.dart';
import 'package:fake_async/fake_async.dart';
import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_core_platform_interface/test.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/capture/capture_stall_detector.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/services.dart';

import '../services/capture/capture_stall_fakes.dart';

// The capture-stall conditions are re-read when the pendant connects or
// drops, from the last snapshot a sync cycle took. The connect path that
// publishes a device runs only for an admitted link, so this drives the native
// bridge the way the platform does.

const _deviceId = 'B56E190F-1298-F479-A89D-21C3B506DEA5';
final _services = [
  BleService(
      uuid: '19b10000-e8f2-537e-4f6c-d104768a1214', characteristicUuids: ['19b10001-e8f2-537e-4f6c-d104768a1215']),
];

class _TestConnectivityPlatform extends ConnectivityPlatform {
  @override
  Future<List<ConnectivityResult>> checkConnectivity() async => [ConnectivityResult.none];

  @override
  Stream<List<ConnectivityResult>> get onConnectivityChanged => const Stream.empty();
}

/// Keeps the connection-change re-reads it was asked for.
class _Spy extends CaptureWedgeMonitor {
  _Spy({required DateTime Function() now, required CaptureStallDetector detector})
      : super(
          now: now,
          featureGate: () async => true,
          track: (_, __) {},
          bleRetry: (_) async {},
          appBuild: () => '1',
          platform: () => 'ios',
          stallDetector: detector,
          stallTreatment: () async => liveCaptureStall,
        );

  final connectionReads = <bool>[];

  @override
  Future<void> onCaptureDeviceConnectionChanged({required bool connected}) async {
    connectionReads.add(connected);
    return super.onCaptureDeviceConnectionChanged(connected: connected);
  }
}

/// Firebase-core mock whose initialize response advertises Crashlytics plugin
/// constants, satisfying `FirebaseCrashlyticsPlatform.instanceFor`'s assertion;
/// disconnect logs there before anything else.
class _CrashlyticsCapableFirebaseCore implements TestFirebaseCoreHostApi {
  @override
  Future<PigeonInitializeResponse> initializeApp(String appName, PigeonFirebaseOptions initializeAppRequest) async {
    return PigeonInitializeResponse(
      name: appName,
      options: initializeAppRequest,
      pluginConstants: {
        'plugins.flutter.io/firebase_crashlytics': {'isCrashlyticsCollectionEnabled': true},
      },
    );
  }

  @override
  Future<List<PigeonInitializeResponse?>> initializeCore() async => [];

  @override
  Future<PigeonFirebaseOptions> optionsFromResource() async => throw UnimplementedError();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  final channels = <String>{};

  void pairPendant() => SharedPreferencesUtil().btDeviceSet(BtDevice(
        id: _deviceId,
        name: 'Omi',
        type: DeviceType.omi,
        rssi: -60,
        locator: DeviceLocator.bluetooth(deviceId: _deviceId),
      ));

  /// A native link that becomes ready while the app is connecting: the path
  /// that admits the connect and publishes the device.
  void connect(FakeAsync async, DeviceProvider provider) {
    provider.initiateConnection('HomePageWrapper', boundDeviceOnly: true);
    async.flushMicrotasks();
    BleBridge.instance.onDeviceReady(_deviceId, _services);
    async.elapse(const Duration(seconds: 5));
    async.flushMicrotasks();
    expect(provider.isConnected, isTrue);
  }

  void handle(String method, Object? Function(List<Object?> args) reply) {
    final name = 'dev.flutter.pigeon.omi_pigeon.BleHostApi.$method';
    channels.add(name);
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMessageHandler(name, (message) async {
      final args = (BleHostApi.pigeonChannelCodec.decodeMessage(message) as List<Object?>?) ?? const [];
      return BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>[reply(args)]);
    });
  }

  setUpAll(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    ConnectivityPlatform.instance = _TestConnectivityPlatform();
    TestFirebaseCoreHostApi.setup(_CrashlyticsCapableFirebaseCore());
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/firebase_crashlytics'),
      (call) async => null,
    );
    if (Firebase.apps.isEmpty) {
      await Firebase.initializeApp(
        options: const FirebaseOptions(
          apiKey: 'fake',
          appId: '1:1:ios:fake',
          messagingSenderId: '1',
          projectId: 'demo-omi-local',
        ),
      );
    }
    try {
      await ServiceManager.init();
    } catch (_) {}
  });

  setUp(() {
    handle('getBluetoothState', (_) => 'on');
    handle('configureSavedReconnect', (_) => null);
    handle('manageDevice', (_) => null);
    handle('unmanageDevice', (_) => null);
    handle('isPeripheralConnected', (_) => true);
    handle('subscribeCharacteristic', (_) => null);
    handle('unsubscribeCharacteristic', (_) => null);
    handle('writeCharacteristic', (_) => null);
    handle('readCharacteristic', (_) => Uint8List.fromList([80]));
  });

  tearDown(() async {
    await ServiceManager.instance().device.forgetDevice(_deviceId);
    for (final name in channels) {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMessageHandler(name, null);
    }
    channels.clear();
    BleBridge.instance.clearPeripheralForTesting(_deviceId);
  });

  // One link for the whole scenario: the service admits a physical connect once,
  // so a second connect in the same process is not a fresh publication.
  test('a pendant connecting or dropping re-reads the last sync snapshot with the device as it is', () {
    fakeAsync((async) {
      pairPendant();
      var now = DateTime(2026, 9, 25, 12);
      final monitor = _Spy(
        now: () => now,
        detector: CaptureStallDetector(
          now: () => now,
          store: MemoryCaptureStallStore(),
          recordEnabled: () => false,
          identityEpoch: () => 1,
        ),
      );
      final provider = DeviceProvider(captureWedgeMonitor: monitor);

      // The last sync cycle found audio on the pendant while it was off the
      // link: safe there, so no stall.
      monitor.observeCaptureStall(deviceHolding(35, connected: false));
      async.flushMicrotasks();
      expect(monitor.captureStall, isNull);

      connect(async, provider);
      expect(monitor.connectionReads, [true], reason: 'the connect that publishes the device re-reads once');

      // The pendant is back and still holding: it owes the floor from here.
      expect(monitor.captureStall, isNull);
      now = now.add(CaptureStallDetector.stallFloor);
      monitor.observeCaptureStall(deviceHolding(35));
      async.flushMicrotasks();
      expect(monitor.captureStall?.kind, CaptureStallKind.device,
          reason: 'the clock started at the connect, not at the next sync cycle');

      // Link loss is what the platform reports; the provider clears the device itself.
      provider.onDeviceDisconnected(captureLinkAlreadyHandled: true);
      async.flushMicrotasks();
      expect(monitor.connectionReads, [true, false]);
      expect(monitor.captureStall, isNull, reason: 'audio cannot come off a pendant that is not there');

      provider.dispose();
      monitor.dispose();
      async.flushTimers();
    });
  });
}
