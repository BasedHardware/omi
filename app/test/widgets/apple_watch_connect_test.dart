// Connecting an Apple Watch: from the Connect page's own row on iOS 18+, where Apple's accessory picker
// cannot list a Watch, and from the scan list on iOS 17 and older. The native Watch bridge is faked at
// its channel, and so is Bluetooth; the connect runs through the real DeviceService, DeviceProvider and
// OnboardingProvider, and only the capture it ends in is a stand-in. With
// `--dart-define=OMI_RENDER_OUTPUT=<dir>` it also writes the PNGs used as PR evidence.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:permission_handler/permission_handler.dart';
import 'package:provider/provider.dart';
import 'package:provider/single_child_widget.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/phone_call.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/l10n/app_localizations_en.dart';
import 'package:omi/pages/capture/apple_watch_connect.dart';
import 'package:omi/pages/capture/connect.dart';
import 'package:omi/pages/onboarding/find_device/found_devices.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_pairing_step.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/providers/phone_call_provider.dart';
import 'package:omi/services/bridges/apple_watch_bridge.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/services.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/enums.dart';

import '../helpers/render_shells.dart';
import '../support/crashlytics_recorder.dart';

final _l10n = AppLocalizationsEn();
const _row = Key('connect_apple_watch');
const _add = Key('connect_accessory_add_device');
const _watchId = 'apple-watch';
const _omiId = 'B56E190F-1298-F479-A89D-21C3B506DEA5';

/// What the Watch answers when the app asks it to record.
enum _Answer { started, soundOnly, microphoneDenied, otherError, nothing }

/// What the iPhone reports about its Watch and the Omi, and what the app asked of them.
class _Phone {
  bool paired = true;
  bool installed = true;
  bool reachable = true;
  bool mic = true;
  _Answer answer = _Answer.started;

  /// The saved Omi is on and in reach.
  bool omiNear = false;

  /// How long every native call takes.
  Duration latency = Duration.zero;

  /// The person said no to the microphone before: iOS does not ask again.
  bool micRefused = false;
  int settingsOpened = 0;

  /// Set, the Watch's device info is not answered before this completes.
  Completer<void>? infoHeld;
  final calls = <String>[];

  /// The Watch's microphone is on.
  bool records = false;

  /// The Watch recorded when the app was opened again: the iPhone hands on none of its sound, and it does not
  /// answer a start.
  bool recordedBeforeLaunch = false;

  /// The app was closed or killed: what its old parts still send reaches nobody.
  bool appGone = false;

  /// A message of the Watch, as the iPhone hands it to the app.
  void watchSays(WidgetTester tester, String method, [List<Object?>? args]) {
    unawaited(tester.binding.defaultBinaryMessenger.handlePlatformMessage(
      'dev.flutter.pigeon.omi_pigeon.WatchRecorderFlutterAPI.$method',
      WatchRecorderFlutterAPI.pigeonChannelCodec.encodeMessage(args),
      (_) {},
    ));
  }

  /// The iPhone has the Omi's link; the app hears of it only when it asked for that Omi.
  void omiReady() => BleBridge.instance.onDeviceReady(_omiId, [
        BleService(
          uuid: '19b10000-e8f2-537e-4f6c-d104768a1214',
          characteristicUuids: ['19b10001-e8f2-537e-4f6c-d104768a1214'],
        ),
      ]);

  void _answerStart(WidgetTester tester) {
    if (recordedBeforeLaunch) return;
    switch (answer) {
      case _Answer.started:
        records = true;
        watchSays(tester, 'onRecordingStarted');
      case _Answer.soundOnly:
        watchSays(tester, 'onAudioChunk', [Uint8List(8), 0, false, 16000.0]);
      case _Answer.microphoneDenied:
        watchSays(tester, 'onRecordingError', ['Microphone permission denied']);
      case _Answer.otherError:
        watchSays(tester, 'onRecordingError', ['Audio engine failed']);
      case _Answer.nothing:
    }
  }

  void install(WidgetTester tester) {
    final messenger = tester.binding.defaultBinaryMessenger;
    const permissions = MethodChannel('flutter.baseflow.com/permissions/methods');
    messenger.setMockMethodCallHandler(permissions, (call) async {
      if (call.method == 'openAppSettings') settingsOpened++;
      if (call.method == 'checkPermissionStatus') {
        return (micRefused ? PermissionStatus.permanentlyDenied : PermissionStatus.denied).index;
      }
      return true;
    });
    addTearDown(() => messenger.setMockMethodCallHandler(permissions, null));
    void answer(String api, MessageCodec<Object?> codec, String method, Object? Function(List<Object?> args) reply) {
      final channel = 'dev.flutter.pigeon.omi_pigeon.$api.$method';
      messenger.setMockMessageHandler(channel, (message) async {
        if (appGone) return codec.encodeMessage(<Object?>[null]);
        calls.add(method);
        final args = codec.decodeMessage(message) as List<Object?>? ?? const [];
        if (latency > Duration.zero) await Future<void>.delayed(latency);
        if (method == 'getWatchInfo') await infoHeld?.future;
        return codec.encodeMessage(<Object?>[reply(args)]);
      });
      addTearDown(() => messenger.setMockMessageHandler(channel, null));
    }

    final watch = <String, Object? Function()>{
      'isWatchSessionSupported': () => true,
      'isWatchPaired': () => paired,
      'isWatchReachable': () => reachable,
      'isWatchAppInstalled': () => installed,
      'checkMainAppMicrophonePermission': () => mic,
      'requestMainAppMicrophonePermission': () => null,
      'startRecording': () => scheduleMicrotask(() => _answerStart(tester)),
      'stopRecording': () {
        records = false;
        return null;
      },
      'requestWatchBatteryUpdate': () => null,
      'getWatchBatteryLevel': () => 80.0,
      'getWatchInfo': () => <String, String>{'name': 'Apple Watch', 'model': 'Watch', 'systemVersion': '27.2'},
    };
    watch.forEach((method, reply) =>
        answer('WatchRecorderHostAPI', WatchRecorderHostAPI.pigeonChannelCodec, method, (_) => reply()));

    final bluetooth = <String, Object? Function(List<Object?> args)>{
      'getBluetoothState': (_) => 'on',
      'stopScan': (_) => null,
      'configureSavedReconnect': (_) => null,
      'manageDevice': (args) {
        if (omiNear) scheduleMicrotask(omiReady);
        return null;
      },
      'unmanageDevice': (_) => null,
      'isPeripheralConnected': (_) => omiNear,
      'subscribeCharacteristic': (_) => null,
      'unsubscribeCharacteristic': (_) => null,
      'writeCharacteristic': (_) => null,
      'readCharacteristic': (_) => Uint8List.fromList([80]),
    };
    bluetooth.forEach((method, reply) => answer('BleHostApi', BleHostApi.pigeonChannelCodec, method, reply));
  }
}

/// Records which device the app streams.
class _Capture extends ChangeNotifier implements CaptureProvider {
  final streamed = <DeviceType?>[];
  DeviceType? recordingFrom;

  /// Set, the stream never starts.
  bool stuck = false;

  /// How long the stream takes to start: the real one waits for the transcription socket.
  Duration delay = Duration.zero;

  /// The phone's own recording has the capture: a device's start ends without a stream, which comes by itself
  /// when that recording ends.
  bool phoneRecords = false;
  void phoneRecording(bool on) {
    phoneRecords = on;
    if (!on && recordingFrom != null) {
      recordingState = RecordingState.deviceRecord;
      streamed.add(recordingFrom);
    }
    notifyListeners();
  }

  @override
  RecordingState recordingState = RecordingState.stop;
  @override
  String? get liveCaptureSource => phoneRecords ? 'phone' : streamed.lastOrNull?.name;

  @override
  void updateRecordingDevice(BtDevice? device, {String? reconnectDeviceId}) => recordingFrom = device?.type;
  @override
  Future streamDeviceRecording({BtDevice? device, bool userInitiated = false}) async {
    if (stuck) await Completer<void>().future;
    if (delay > Duration.zero) await Future<void>.delayed(delay);
    if (phoneRecords) return;
    recordingState = RecordingState.deviceRecord;
    streamed.add(device?.type);
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Events implements AnalyticsAdapter {
  final events = <(String, Map<String, Object>)>[];

  @override
  bool get isInitialized => true;
  @override
  Future<void> init() async {}
  @override
  void track({required String eventName, Map<String, Object>? properties}) => events.add((eventName, properties ?? {}));
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Recordings extends ChangeNotifier implements LocalRecordingsProvider {
  @override
  Future<void> refresh({bool force = false}) async {}
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// The app's own, except that a page does not search by itself.
class _Devices extends DeviceProvider {
  _Devices({super.deviceInfoConnectionLoader})
      : super(bleDiagnosticsLoader: (_) async => throw StateError('no diagnostics'));

  @override
  Future<void> initiateConnection(String caller, {bool boundDeviceOnly = false}) async {
    if (caller == 'HomePageWrapper') await super.initiateConnection(caller, boundDeviceOnly: boundDeviceOnly);
  }
}

final _watchDevice = BtDevice(
  name: 'Apple Watch',
  id: _watchId,
  type: DeviceType.appleWatch,
  rssi: 0,
  locator: DeviceLocator.watchConnectivity(),
);
final _omi = BtDevice(
  name: 'Omi',
  id: _omiId,
  type: DeviceType.omi,
  rssi: -50,
  locator: DeviceLocator.bluetooth(deviceId: _omiId),
);

DeviceService get _service => ServiceManager.instance().device;

void main() {
  late _Phone phone;
  late _Capture capture;
  late _Devices devices;
  late OnboardingProvider onboarding;

  setUpAll(() async {
    await loadFonts();
    await installCrashlyticsRecorder();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
      ..setMockMethodCallHandler(
          const MethodChannel('dev.fluttercommunity.plus/connectivity'), (_) async => <String>['wifi'])
      ..setMockMethodCallHandler(
          const MethodChannel('dev.fluttercommunity.plus/connectivity_status'), (_) async => null);
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    await ServiceManager.init();
  });
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'reader'});
    await SharedPreferencesUtil.init();
    AppleWatchFlutterBridge.resetForTesting();
    phone = _Phone();
    capture = _Capture();
    devices = _Devices()..bindProviders(capture, _Recordings());
    onboarding = OnboardingProvider()..setDeviceProvider(devices);
  });

  List<SingleChildWidget> providers() => [
        ChangeNotifierProvider<OnboardingProvider>.value(value: onboarding),
        ChangeNotifierProvider<DeviceProvider>.value(value: devices),
      ];

  /// Home's Connect page on iOS 18+. [pick] holds Apple's sheet open; [listed] is set up for the app.
  /// The answer has what the app streamed when the page was told the Watch is connected.
  Future<List<DeviceType?>> pumpConnectPage(
    WidgetTester tester, {
    Future<Object?> Function()? pick,
    bool listed = false,
  }) async {
    phone.install(tester);
    // Opened anew, not the page before.
    await tester.pumpWidget(const SizedBox.shrink());
    final previous = AccessorySetup.instance;
    AccessorySetup.instance = AccessorySetup(
      isIOS: true,
      debugLog: (_) {},
      invoke: (method, [args]) async => switch (method) {
        'isSupported' => true,
        'status' => {
            'active': true,
            'accessories': [
              if (listed) {'bluetoothId': _omiId, 'state': 'authorized', 'name': 'Omi', 'serviceUuid': omiServiceUuid},
            ],
          },
        'nearby' => <String, int>{},
        'pick' => await pick!(),
        _ => null,
      },
    );
    addTearDown(() => AccessorySetup.instance = previous);
    final connected = <DeviceType?>[];
    await pumpRenderApp(
      tester,
      ConnectDevicePage(onConnected: () => connected.add(capture.streamed.lastOrNull)),
      brightness: Brightness.light,
      viewport: const Size(393, 852),
      includeDefaultProviders: false,
      providers: providers(),
    );
    return connected;
  }

  /// The Omi saved before: connected and streaming, or out of reach with the app still looking for it.
  Future<void> haveOmi(WidgetTester tester, {required bool near}) async {
    phone
      ..omiNear = near
      ..install(tester);
    unawaited(SharedPreferencesUtil().btDeviceSet(_omi));
    unawaited(devices.initiateConnection('HomePageWrapper'));
    await settleRenderFrames(tester, frames: 25);
    expect(devices.connectedDevice?.id, near ? _omiId : null);
    expect(capture.streamed, near ? [DeviceType.omi] : isEmpty);
  }

  /// The app closes and is opened again: only what it wrote to storage is left.
  Future<void> restart(WidgetTester tester) async {
    await tester.pumpWidget(const SizedBox.shrink());
    final before = phone.calls.length;
    devices.dispose();
    onboarding.dispose();
    await tester.runAsync(() async {
      await _service.stop();
      expect(phone.calls.skip(before), isNot(contains('stopRecording')), reason: 'closing the app');
      phone.appGone = true;
      _service
        ..savedDeviceReleased = false
        ..start();
      await (await SharedPreferences.getInstance()).reload();
      await SharedPreferencesUtil.init();
    });
    phone.appGone = false;
    capture = _Capture();
    devices = _Devices()..bindProviders(capture, _Recordings());
    onboarding = OnboardingProvider()..setDeviceProvider(devices);
    unawaited(devices.initiateConnection('HomePageWrapper'));
    await settleRenderFrames(tester, frames: 25);
  }

  Future<void> tapWatch(WidgetTester tester) async {
    await tester.ensureVisible(find.byKey(_row));
    await tester.tap(find.byKey(_row));
  }

  /// The let-go of the Watch, which closes streams on the real event loop.
  Future<void> settleLetGo(WidgetTester tester) async {
    for (var i = 0; i < 3; i++) {
      await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 50)));
      await settleRenderFrames(tester, frames: 4);
    }
  }

  /// Past the time the app gets to stream the Watch, and its let-go.
  Future<void> waitUntilLetGo(WidgetTester tester) async {
    await tester.pump(const Duration(seconds: 45));
    await settleLetGo(tester);
  }

  void expectWatchStreamed(List<DeviceType?> connected) {
    expect(connected, [DeviceType.appleWatch], reason: 'told once, with the Watch already streamed');
    expect(capture.streamed.where((type) => type == DeviceType.appleWatch), hasLength(1));
    expect(capture.recordingFrom, DeviceType.appleWatch);
    expect(phone.records, isTrue);
    expect(devices.isConnected, isTrue);
    expect(devices.connectedDevice?.id, _watchId);
    expect(SharedPreferencesUtil().btDevice.id, _watchId);
    expect(onboarding.isConnected, isTrue);
    expect(onboarding.isClicked, isFalse);
  }

  /// Leaves no timer of a connected device behind. Outside the fake clock, as closing a device's streams
  /// completes on the real event loop.
  Future<void> close(WidgetTester tester) async {
    phone.latency = Duration.zero;
    await tester.pumpWidget(const SizedBox.shrink());
    devices.dispose();
    onboarding.dispose();
    await tester.runAsync(() async {
      for (final id in [_watchId, _omiId]) {
        await _service.disconnectDevice(id).timeout(const Duration(seconds: 2), onTimeout: () {});
      }
    });
    await tester.pump(const Duration(seconds: 90));
  }

  /// Closes after a failed [body] too, while its fake clock still runs: the next test shares the device service.
  void watchTest(String name, Future<void> Function(WidgetTester tester) body) => testWidgets(name, (tester) async {
        try {
          await body(tester);
        } finally {
          await close(tester);
        }
      });

  group('Connect page, iOS 18+', () {
    watchTest('offers the Watch below Add Device only when one is paired', (tester) async {
      phone.paired = false;
      await pumpConnectPage(tester);
      expect(find.byKey(_row), findsNothing);

      // Paired in the Watch app meanwhile: back in Omi, the row is there.
      phone.paired = true;
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await settleRenderFrames(tester);
      expect(tester.getRect(find.byKey(_row)).top, greaterThan(tester.getRect(find.byKey(_add)).bottom));
      expect(find.text(_l10n.pairingTitleAppleWatch), findsOneWidget);
      await captureRenderFrame(tester, '001-mobile-ios-connect-apple-watch');
    });

    watchTest('a reachable Watch connects and the app streams it', (tester) async {
      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 25);
      expectWatchStreamed(connected);

      await tester.runAsync(() => _service.disconnectDevice(_watchId, userInitiated: true));
      expect(phone.records, isFalse);
      expect(_service.connectionFor(_watchId), isNull);
    });

    for (final near in [true, false]) {
      for (final ms in [0, 1, 3, 10, 40]) {
        watchTest(
            'an Omi ${near ? 'connected' : 'saved but out of reach'}, native calls of $ms ms: the app moves on '
            'to the Watch and streams it', (tester) async {
          phone.latency = Duration(milliseconds: ms);
          await haveOmi(tester, near: near);
          final connected = await pumpConnectPage(tester);
          await tapWatch(tester);
          // Past every late event of the Omi that is let go.
          await settleRenderFrames(tester, frames: 60);
          expectWatchStreamed(connected);
          expect(_service.connectionFor(_omiId)?.status, isNot(DeviceConnectionState.connected));
        });
      }
    }

    for (final omi in [false, true]) {
      watchTest(
          'a Watch the app does not get to stream is let go${omi ? ', and the Omi saved before is back' : ''}, and '
          'says so', (tester) async {
        if (omi) await haveOmi(tester, near: false);
        capture.stuck = true;
        final connected = await pumpConnectPage(tester);
        var releasedConnected = false;
        onboarding.addListener(() => releasedConnected |= !onboarding.isClicked && devices.isConnected);
        await tapWatch(tester);
        await settleRenderFrames(tester, frames: 25);
        expect(phone.records, isTrue);
        expect(devices.connectedDevice?.id, _watchId);

        await waitUntilLetGo(tester);
        expect(releasedConnected, isFalse, reason: 'the hold ends only once the app has dropped the Watch');
        expect(find.text(_l10n.appleWatchNotReachable), findsOneWidget);
        expect(phone.records, isFalse);
        expect(devices.isConnected, isFalse);
        expect(onboarding.isClicked, isFalse);
        expect(connected, isEmpty);
        expect(SharedPreferencesUtil().btDevice.id, omi ? _omiId : isEmpty);
      });
    }

    watchTest('a slow network: the Watch is kept until its stream starts', (tester) async {
      await haveOmi(tester, near: true);
      capture.delay = const Duration(seconds: 20); // the transcription socket gives up after 15
      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 25);
      await tester.pump(const Duration(seconds: 16));
      expect(connected, isEmpty);
      expect(phone.records, isTrue);
      await tester.pump(const Duration(seconds: 4));
      await settleRenderFrames(tester);
      expectWatchStreamed(connected);
    });

    /// Told at once, not after the time the Watch gets.
    Future<void> expectRefused(WidgetTester tester, String reason, List<DeviceType?> connected) async {
      await settleLetGo(tester);
      expect(find.text(reason), findsOneWidget);
      expect(find.text(_l10n.appleWatchNotReachable), findsNothing);
      expect(connected, isEmpty);
      expect(phone.records, isFalse);
      expect(devices.connectedDevice?.id, isNot(_watchId));
      expect(SharedPreferencesUtil().btDevice.id, _omiId);
      expect(onboarding.isClicked, isFalse);
    }

    for (final (answer, reason) in [
      (_Answer.microphoneDenied, _l10n.permissionNotGrantedYet),
      (_Answer.otherError, _l10n.couldNotStartRecording),
    ]) {
      watchTest('a Watch that refuses to record ($answer) is let go at once and says why', (tester) async {
        phone.answer = answer;
        await haveOmi(tester, near: true);
        final connected = await pumpConnectPage(tester);
        await tapWatch(tester);
        await settleRenderFrames(tester, frames: 8);
        await expectRefused(tester, reason, connected);
        await tester.pump(const Duration(seconds: 5));
        await settleRenderFrames(tester, frames: 25);
        expect(devices.connectedDevice?.id, _omiId, reason: 'the Omi comes back by itself');
        expect(capture.streamed.last, DeviceType.omi);
      });
    }

    watchTest('a Watch that never says it records is not connected', (tester) async {
      phone.answer = _Answer.nothing;
      await haveOmi(tester, near: false);
      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 25);
      expect(devices.capturedDeviceId, _watchId, reason: 'the app listens');
      expect(connected, isEmpty);
      await waitUntilLetGo(tester);
      expect(find.text(_l10n.appleWatchNotReachable), findsOneWidget);
      expect(connected, isEmpty);
      expect(phone.records, isFalse);
      expect(SharedPreferencesUtil().btDevice.id, _omiId);
    });

    for (final near in [null, true, false]) {
      final before = switch (near) { null => 'no Omi', true => 'an Omi connected', false => 'an Omi out of reach' };
      for (final frames in [1, 25]) {
        watchTest(
            '$before, the app closed ${frames == 1 ? 'as the Watch links' : 'before the Watch says it records'}: '
            'after a restart the app has the device saved before', (tester) async {
          phone.answer = _Answer.nothing;
          if (near != null) await haveOmi(tester, near: near);
          final connected = await pumpConnectPage(tester);
          await tapWatch(tester);
          await settleRenderFrames(tester, frames: frames);
          expect(phone.calls, contains('startRecording'));
          if (frames > 1) expect(devices.capturedDeviceId, _watchId);
          expect(connected, isEmpty);

          phone.omiNear = near != null;
          await restart(tester);
          expect(SharedPreferencesUtil().btDevice.id, near == null ? isEmpty : _omiId);
          expect(devices.connectedDevice?.id, near == null ? null : _omiId);
          expect(capture.streamed, near == null ? isEmpty : [DeviceType.omi]);
        });
      }
    }

    watchTest('the saved Omi comes back in reach while the Watch connects: the Watch keeps the app', (tester) async {
      phone.answer = _Answer.nothing;
      await haveOmi(tester, near: false);
      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 25);
      expect(devices.capturedDeviceId, _watchId);

      phone
        ..omiNear = true
        ..omiReady();
      await settleRenderFrames(tester, frames: 25);
      expect(devices.connectedDevice?.id, _watchId);
      expect(SharedPreferencesUtil().btDevice.id, _omiId, reason: 'the Watch does not record yet');
      phone
        ..records = true
        ..watchSays(tester, 'onRecordingStarted');
      await settleRenderFrames(tester, frames: 5);
      phone.watchSays(tester, 'onAudioChunk', [Uint8List(8), 0, false, 16000.0]);
      await settleRenderFrames(tester, frames: 5);
      expectWatchStreamed(connected);
    });

    for (final omi in [false, true]) {
      watchTest('a Watch whose device info cannot be read is saved as itself${omi ? ', not as the Omi' : ''}',
          (tester) async {
        devices.dispose();
        onboarding.dispose();
        devices = _Devices(
          deviceInfoConnectionLoader: (id) async => id == _watchId ? null : await _service.ensureConnection(id),
        )..bindProviders(capture, _Recordings());
        onboarding = OnboardingProvider()..setDeviceProvider(devices);
        if (omi) await haveOmi(tester, near: false);
        final connected = await pumpConnectPage(tester);
        await tapWatch(tester);
        await settleRenderFrames(tester, frames: 25);
        expectWatchStreamed(connected);
        expect(SharedPreferencesUtil().btDevice.type, DeviceType.appleWatch);
      });
    }

    watchTest('a Watch that records is still the saved device after a restart', (tester) async {
      await haveOmi(tester, near: false);
      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 25);
      expectWatchStreamed(connected);
      await restart(tester);
      expect(SharedPreferencesUtil().btDevice.id, _watchId);
      expect(devices.connectedDevice?.id, _watchId);
    });

    for (final near in [true, false]) {
      for (final ms in [0, 100, 300, 480, 600, 2000]) {
        watchTest(
            'an Omi ${near ? 'connected' : 'out of reach'}, the Watch refuses and a device info read ends $ms ms after '
            'that: the Omi stays the saved device and comes back', (tester) async {
          phone.answer = _Answer.nothing;
          await haveOmi(tester, near: near);
          final connected = await pumpConnectPage(tester);
          await tapWatch(tester);
          int reads() => phone.calls.where((call) => call == 'getWatchInfo').length;
          for (var i = 0; i < 100 && !phone.calls.contains('startRecording'); i++) {
            await tester.pump(const Duration(milliseconds: 1));
          }
          phone.infoHeld = Completer<void>();
          for (var i = 0; i < 100 && reads() < 2; i++) {
            await tester.pump(const Duration(milliseconds: 5));
          }
          expect(reads(), 2, reason: 'the app reads the linked Watch');
          phone.watchSays(tester, 'onRecordingError', ['Microphone permission denied']);

          final held = ms ~/ 20;
          for (var i = 0; i < 200 && (i <= held || onboarding.isClicked); i++) {
            if (i == held) phone.infoHeld!.complete();
            await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 2)));
            await tester.pump(const Duration(milliseconds: 20));
          }
          expect(onboarding.isClicked, isFalse, reason: 'let go');
          expect(find.text(_l10n.permissionNotGrantedYet), findsOneWidget);
          await settleRenderFrames(tester);
          expect(SharedPreferencesUtil().btDevice.id, _omiId);

          if (!near) {
            phone
              ..omiNear = true
              ..omiReady();
          }
          await tester.pump(const Duration(seconds: 5));
          await settleRenderFrames(tester, frames: 25);
          expect(connected, isEmpty);
          expect(devices.connectedDevice?.id, _omiId);
          expect(devices.capturedDeviceId, _omiId);
          expect(SharedPreferencesUtil().btDevice.id, _omiId);
        });
      }
    }

    for (final records in [true, false]) {
      for (final reachable in [true, false]) {
        watchTest(
            'the app opens with a saved Watch that ${records ? 'records' : 'was stopped last week'}, '
            '${reachable ? 'in' : 'out of'} reach: it is asked nothing', (tester) async {
          // As an earlier version saved it: nothing says how the last recording ended.
          await tester.runAsync(() => SharedPreferencesUtil().btDeviceSet(_watchDevice));
          phone
            ..records = records
            ..recordedBeforeLaunch = records
            ..reachable = reachable
            ..install(tester);
          await restart(tester);
          expect(devices.connectedDevice?.id, reachable ? _watchId : null);

          // Back in the foreground, and a second try by the app itself.
          tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
          tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
          unawaited(devices.initiateConnection('HomePageWrapper'));
          await settleRenderFrames(tester, frames: 25);
          expect(phone.calls, isNot(contains('startRecording')));
          expect(phone.calls, isNot(contains('stopRecording')));
          expect(phone.records, records);
          expect(SharedPreferencesUtil().btDevice.id, _watchId);
        });
      }
    }

    watchTest('the app is killed while the Watch it connected records: the recording goes on', (tester) async {
      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 25);
      expectWatchStreamed(connected);

      phone
        ..recordedBeforeLaunch = true
        ..calls.clear();
      await restart(tester);
      expect(devices.connectedDevice?.id, _watchId);
      expect(phone.calls, isNot(contains('startRecording')));
      expect(phone.calls, isNot(contains('stopRecording')));
      expect(phone.records, isTrue);
    });

    watchTest('the app links a recording Watch again by itself: the recording goes on; Disconnect ends it',
        (tester) async {
      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 25);
      expectWatchStreamed(connected);
      phone.calls.clear();

      await tester.runAsync(() => _service.recoverConnection(_watchId, shouldRetry: () => true));
      await settleRenderFrames(tester, frames: 25);
      phone.reachable = false;
      await tester.runAsync(() => _service.ensureConnection(_watchId, force: true));
      phone.reachable = true;
      await tester.runAsync(() => _service.ensureConnection(_watchId, force: true));
      await settleRenderFrames(tester, frames: 25);
      expect(devices.connectedDevice?.id, _watchId);
      expect(phone.calls, isNot(contains('startRecording')));
      expect(phone.calls, isNot(contains('stopRecording')));
      expect(phone.records, isTrue);

      await tester.runAsync(() => _service.disconnectDevice(_watchId, userInitiated: true));
      expect(phone.records, isFalse);
    });

    watchTest('an Omi loses its Bluetooth pairing while the saved Watch records: the recording goes on', (
      tester,
    ) async {
      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 25);
      expectWatchStreamed(connected);
      phone.calls.clear();
      addTearDown(_service.clearStaleBondRecoveryRequirement);

      BleBridge.instance.pairingLostCallback!();
      await settleLetGo(tester);
      expect(devices.isConnected, isFalse);
      expect(phone.calls, isNot(contains('stopRecording')));
      expect(phone.records, isTrue);
    });

    for (final reachable in [true, false]) {
      watchTest(
          'signing out while the Watch records, ${reachable ? 'in' : 'out of'} reach: it is stopped '
          '${reachable ? 'then' : 'neither then'}, ${reachable ? 'not' : 'nor'} at the next sign-in, and its live sound '
          'stays with the account that recorded it', (tester) async {
        final connected = await pumpConnectPage(tester);
        await tapWatch(tester);
        await settleRenderFrames(tester, frames: 25);
        expectWatchStreamed(connected);
        void sound([int piece = 511]) => phone.watchSays(tester, 'onAudioChunk', [Uint8List(8), piece, false, 16000.0]);
        Future<int> heardWhen(void Function() happens) async {
          final heard = <List<int>>[];
          final stream = _service
              .connectionFor(_watchId)!
              .transport
              .getCharacteristicStream('watch-audio-service', 'watch-audio-data')
              .listen(heard.add);
          happens();
          await settleLetGo(tester);
          unawaited(stream.cancel());
          return heard.length;
        }

        expect(await heardWhen(sound), 1);
        phone
          ..reachable = reachable
          ..calls.clear();
        devices.clearUserData();
        SharedPreferencesUtil().uid = '';
        await settleLetGo(tester);
        expect(phone.calls.where((call) => call == 'stopRecording'), hasLength(reachable ? 1 : 0));
        expect(phone.records, !reachable);

        phone
          ..reachable = true
          ..calls.clear();
        SharedPreferencesUtil().uid = 'next';
        await tester.runAsync(() => devices.dropLinkOfPreviousAccount());
        await tester.runAsync(() => _service.ensureConnection(_watchId, force: true));
        await settleRenderFrames(tester, frames: 25);
        expect(await heardWhen(sound), 0, reason: 'from before the sign-in');
        expect(phone.calls, isNot(contains('stopRecording')));
        expect(phone.calls, isNot(contains('startRecording')));

        phone.watchSays(tester, 'onRecordingStarted');
        expect(await heardWhen(sound), 0, reason: 'left over from the recording before');
        expect(await heardWhen(() => sound(0)), 1, reason: 'its own recording');
        expect(await heardWhen(() => sound(512)), 0, reason: 'left over from the recording before');
        expect(await heardWhen(() => sound(0)), 0, reason: 'left over from the recording before');
        expect(await heardWhen(() => sound(1)), 1);
        expect(await heardWhen(() => sound(15)), 1, reason: 'after a short gap');

        phone.watchSays(tester, 'onRecordingStarted');
        expect(await heardWhen(() => sound(16)), 0, reason: 'left over from the recording before');
        expect(await heardWhen(() => sound(0)), 1, reason: 'its next recording');
      });
    }

    watchTest('sound left over from an older recording is not heard after the app was closed', (tester) async {
      final heard = <WatchRecording>[];
      Future<void> says(String method, [List<Object?>? args]) async {
        AppleWatchFlutterBridge.recording.value = WatchRecording.unknown;
        phone.watchSays(tester, method, args);
        await tester.pump();
        heard.add(AppleWatchFlutterBridge.recording.value);
      }

      await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 25);
      await tester.runAsync(clearPreferencesForSignOut);
      SharedPreferencesUtil().uid = 'next';
      AppleWatchFlutterBridge.resetForTesting();
      await says('onAudioChunk', [Uint8List(8), 40, false, 16000.0]);
      await says('onRecordingStarted');
      await says('onAudioChunk', [Uint8List(8), 41, false, 16000.0]);
      await says('onAudioChunk', [Uint8List(8), 0, false, 16000.0]);
      expect(heard, [
        WatchRecording.unknown,
        WatchRecording.started,
        WatchRecording.unknown,
        WatchRecording.running,
      ]);
    });

    for (final omi in [null, 'near', 'far']) {
      for (final fails in [false, true]) {
        watchTest(
            'a tapped Watch counts as paired ${fails ? 'not when it fails' : 'once, as a Watch'}'
            '${omi == null ? '' : ', with an Omi $omi'}', (tester) async {
          final sent = _Events();
          await tester.runAsync(() async {
            AnalyticsManager.configure(sent);
            await AnalyticsManager.init();
            AnalyticsManager().identify();
          });
          addTearDown(AnalyticsManager.resetForTesting);
          Future<List<Object?>> paired() async {
            await tester.runAsync(() => AnalyticsManager.flushPending(force: true));
            return [
              for (final (name, properties) in sent.events)
                if (name == 'Device Paired') properties['type'],
            ];
          }

          if (omi != null) await haveOmi(tester, near: omi == 'near');
          final before = await paired();
          expect(before, isNot(contains('appleWatch')));
          if (fails) phone.answer = _Answer.nothing;
          await pumpConnectPage(tester);
          await tapWatch(tester);
          await settleRenderFrames(tester, frames: 60);
          if (fails) await waitUntilLetGo(tester);
          await settleLetGo(tester);
          expect(await paired(), [...before, if (!fails) 'appleWatch']);

          if (fails) phone.answer = _Answer.started;
          await tapWatch(tester);
          await settleRenderFrames(tester, frames: 60);
          await settleLetGo(tester);
          expect(await paired(), [...before, 'appleWatch'], reason: 'once');
        });
      }
    }

    watchTest('a linked Watch the app does not stream is linked anew by the next tap', (tester) async {
      await tester.runAsync(() => SharedPreferencesUtil().btDeviceSet(_watchDevice));
      phone
        ..answer = _Answer.nothing
        ..install(tester);
      await restart(tester);
      expect(devices.connectedDevice?.id, _watchId);
      // The stream ended, the link stayed.
      capture.recordingState = RecordingState.stop;
      expect(devices.capturedDeviceId, isNull);

      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 25);
      await waitUntilLetGo(tester);
      expect(connected, isEmpty);
      expect(devices.isConnected, isFalse);

      phone.answer = _Answer.started;
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 25);
      expect(connected, [DeviceType.appleWatch]);
      expect(devices.capturedDeviceId, _watchId);
    });

    watchTest('a phone recording that began on the microphone page leaves a linked Watch linked', (tester) async {
      await tester.runAsync(() => SharedPreferencesUtil().btDeviceSet(_watchDevice));
      phone.install(tester);
      await restart(tester);
      phone
        ..mic = false
        ..calls.clear();
      await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 10);
      capture.phoneRecording(true);
      addTearDown(() => capture.phoneRecording(false));
      phone.mic = true;
      await tester.tap(find.text(_l10n.grantPermissionButton));
      await settleRenderFrames(tester);
      await tester.tap(find.text(_l10n.continueButton));
      await settleRenderFrames(tester, frames: 25);
      await settleLetGo(tester);
      expect(find.text(_l10n.recordingWithYourPhone), findsOneWidget);
      expect(devices.connectedDevice?.id, _watchId);
      expect(phone.calls, isNot(contains('startRecording')));
    });

    for (final after in ['signing in as the same person', 'nothing']) {
      watchTest('the live sound of a recording goes on after $after', (tester) async {
        await pumpConnectPage(tester);
        await tapWatch(tester);
        await settleRenderFrames(tester, frames: 25);
        if (after != 'nothing') {
          SharedPreferencesUtil().uid = '';
          SharedPreferencesUtil().uid = 'reader';
        }
        AppleWatchFlutterBridge.recording.value = WatchRecording.unknown;
        phone.watchSays(tester, 'onAudioChunk', [Uint8List(8), 1, false, 16000.0]);
        await tester.pump();
        expect(AppleWatchFlutterBridge.recording.value, WatchRecording.running);
      });
    }

    watchTest('a tap without an answer leaves a Watch linked that was linked before; Disconnect still ends it', (
      tester,
    ) async {
      await tester.runAsync(() => SharedPreferencesUtil().btDeviceSet(_watchDevice));
      phone
        ..records = true
        ..recordedBeforeLaunch = true
        ..install(tester);
      await restart(tester);
      expect(devices.connectedDevice?.id, _watchId);
      phone.calls.clear();

      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 25);
      expect(phone.calls, contains('startRecording'));
      phone.calls.clear();
      await waitUntilLetGo(tester);
      expect(find.text(_l10n.appleWatchNotReachable), findsOneWidget);
      expect(connected, isEmpty);
      expect(onboarding.isClicked, isFalse);
      expect(devices.isConnected, isTrue);
      expect(devices.connectedDevice?.id, _watchId);
      expect(devices.capturedDeviceId, _watchId, reason: 'the next recording has live words');
      expect(phone.calls, contains('getWatchInfo'), reason: 'it replaces a start the iPhone still holds');
      expect(phone.calls, isNot(contains('stopRecording')));
      expect(phone.records, isTrue);

      await tester.runAsync(() => _service.disconnectDevice(_watchId, userInitiated: true));
      expect(phone.records, isFalse);
    });

    watchTest('a saved Watch that is let go still comes back on its own', (tester) async {
      await tester.runAsync(() => SharedPreferencesUtil().btDeviceSet(_watchDevice));
      phone.answer = _Answer.microphoneDenied;
      await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleLetGo(tester);
      expect(find.text(_l10n.permissionNotGrantedYet), findsOneWidget);
      expect(devices.isConnected, isFalse);
      expect(SharedPreferencesUtil().btDevice.id, _watchId);
      expect(_service.canAutoReconnectDevice(_watchId), isTrue);
    });

    for (final starts in [true, false]) {
      watchTest(
          'a phone recording begins right after the tap and the start '
          '${starts ? 'arrives late: the Watch is stopped again' : 'fails late: it is replaced after that'}', (
        tester,
      ) async {
        phone.answer = _Answer.nothing;
        await haveOmi(tester, near: false);
        final connected = await pumpConnectPage(tester);
        await tapWatch(tester);
        await settleRenderFrames(tester, frames: 25);
        expect(phone.calls, contains('startRecording'));
        capture.phoneRecording(true);
        addTearDown(() => capture.phoneRecording(false));
        phone.calls.clear();
        await tester.pump(const Duration(seconds: 2));
        expect(phone.calls, isNot(contains('getWatchInfo')), reason: 'it waits for the answer');
        if (starts) {
          phone
            ..records = true
            ..watchSays(tester, 'onRecordingStarted');
        } else {
          await tester.pump(const Duration(seconds: 3));
        }
        await settleLetGo(tester);
        expect(find.text(_l10n.recordingWithYourPhone), findsOneWidget);
        expect(phone.calls, contains(starts ? 'stopRecording' : 'getWatchInfo'));
        expect(phone.calls, isNot(contains(starts ? 'getWatchInfo' : 'stopRecording')));
        expect(phone.records, isFalse);
        expect(connected, isEmpty);
        expect(devices.isConnected, isFalse);
        expect(SharedPreferencesUtil().btDevice.id, _omiId);
      });
    }

    watchTest('the microphone already refused: Grant and Continue lead to Settings', (tester) async {
      phone
        ..mic = false
        ..micRefused = true;
      await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 10);
      await tester.tap(find.text(_l10n.grantPermissionButton));
      await settleRenderFrames(tester);
      expect(phone.settingsOpened, 1);
      expect(phone.calls, isNot(contains('requestMainAppMicrophonePermission')));
      await tester.tap(find.text(_l10n.continueButton));
      await settleRenderFrames(tester);
      await tester.tap(find.text(_l10n.openSettings));
      await settleRenderFrames(tester);
      expect(phone.settingsOpened, 2);
      await tester.tap(find.byType(OmiBackButton).last);
      await settleRenderFrames(tester, frames: 10);
    });

    watchTest('a Watch that already records is connected by its sound, and its recording is not cut', (tester) async {
      phone
        ..answer = _Answer.soundOnly
        ..records = true;
      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 25);
      expectWatchStreamed(connected);
      expect(phone.calls, isNot(contains('stopRecording')));
    });

    for (final heard in [true, false]) {
      watchTest(
          'a Watch that already records and is not connected${heard ? '' : ', its sound not handed on,'} goes on '
          'recording', (tester) async {
        phone
          ..answer = _Answer.soundOnly
          ..recordedBeforeLaunch = !heard
          ..records = true;
        capture.stuck = heard;
        await haveOmi(tester, near: false);
        final connected = await pumpConnectPage(tester);
        await tapWatch(tester);
        await settleRenderFrames(tester, frames: 25);
        expect(phone.calls, contains('startRecording'));
        phone.calls.clear();
        await waitUntilLetGo(tester);
        expect(find.text(_l10n.appleWatchNotReachable), findsOneWidget);
        expect(connected, isEmpty);
        expect(devices.isConnected, isFalse);
        expect(SharedPreferencesUtil().btDevice.id, _omiId);
        expect(phone.calls, isNot(contains('stopRecording')));
        expect(phone.records, isTrue);
        expect(phone.calls, contains('getWatchInfo'), reason: 'it replaces a start the iPhone still holds');
        expect(phone.calls, isNot(contains('startRecording')));
      });
    }

    for (final call in [false, true]) {
      final what = call ? 'an Omi call' : 'a phone recording';
      final reason = call ? _l10n.callAlreadyInProgress : _l10n.recordingWithYourPhone;
      void hold(bool on) {
        if (call) {
          (PhoneCallProvider.callStateListenable as ValueNotifier<PhoneCallState>).value =
              on ? PhoneCallState.active : PhoneCallState.idle;
        } else {
          capture.phoneRecording(on);
        }
      }

      watchTest('during $what no Watch is linked, and the page says so', (tester) async {
        await haveOmi(tester, near: true);
        hold(true);
        addTearDown(() => hold(false));
        final connected = await pumpConnectPage(tester);
        await tapWatch(tester);
        await settleRenderFrames(tester);
        expect(phone.calls, isNot(contains('startRecording')));
        expect(devices.connectedDevice?.id, _omiId);
        await expectRefused(tester, reason, connected);
      });

      watchTest('$what that starts while the Watch connects ends that at once', (tester) async {
        await haveOmi(tester, near: false);
        capture.stuck = true;
        final connected = await pumpConnectPage(tester);
        await tapWatch(tester);
        await settleRenderFrames(tester, frames: 25);
        expect(devices.connectedDevice?.id, _watchId);
        hold(true);
        addTearDown(() => hold(false));
        await expectRefused(tester, reason, connected);
      });
    }

    watchTest('a Watch that came back during a phone recording is connected once that ended, and stays',
        (tester) async {
      await haveOmi(tester, near: false);
      final before = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 25);
      expectWatchStreamed(before);
      await _service.connectionFor(_watchId)!.transport.disconnect();
      await tester.pump(const Duration(seconds: 1));
      capture.phoneRecording(true);
      await _service.ensureConnection(_watchId, force: true);
      await settleRenderFrames(tester, frames: 25);
      expect(devices.connectedDevice?.id, _watchId);
      expect(devices.capturedDeviceId, isNull);

      capture.phoneRecording(false);
      expect(devices.capturedDeviceId, _watchId);
      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 25);
      expect(connected, [DeviceType.appleWatch]);
      await tester.pump(const Duration(seconds: 50));
      expect(devices.capturedDeviceId, _watchId);
      expect(phone.records, isTrue);
    });

    for (final near in [true, false]) {
      for (var gone = 2; gone <= 6; gone++) {
        watchTest(
            'an Omi ${near ? 'connected' : 'out of reach'}, the Watch out of reach at check $gone only: it records '
            'or it is let go', (tester) async {
          await haveOmi(tester, near: near);
          final connected = await pumpConnectPage(tester);
          var checks = 0;
          tester.binding.defaultBinaryMessenger.setMockMessageHandler(
            'dev.flutter.pigeon.omi_pigeon.WatchRecorderHostAPI.isWatchReachable',
            (_) async => WatchRecorderHostAPI.pigeonChannelCodec.encodeMessage(<Object?>[++checks != gone]),
          );
          await tapWatch(tester);
          final reason = find.text(_l10n.appleWatchNotReachable);
          await settleRenderFrames(tester, frames: 8);
          await settleLetGo(tester);
          var told = reason.evaluate().isNotEmpty;
          await waitUntilLetGo(tester);
          told |= reason.evaluate().isNotEmpty;
          expect(checks, greaterThanOrEqualTo(gone));
          expect(onboarding.isClicked, isFalse);
          if (connected.isNotEmpty) return expectWatchStreamed(connected);
          expect(told, isTrue);
          expect(phone.records, isFalse);
          expect(devices.connectedDevice?.id, isNot(_watchId));
          expect(SharedPreferencesUtil().btDevice.id, _omiId);
        });
      }
    }

    watchTest('a Watch that drops and links again is connected only once it streams again', (tester) async {
      await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 25);
      expect(devices.capturedDeviceId, _watchId);

      capture.stuck = true;
      await _service.connectionFor(_watchId)!.transport.disconnect();
      await tester.pump();
      expect(devices.capturedDeviceId, isNull);
      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 25);
      expect(devices.connectedDevice?.id, _watchId);
      expect(connected, isEmpty);
      await waitUntilLetGo(tester);
      expect(connected, isEmpty);
    });

    watchTest('while an Omi connects, the Watch does not', (tester) async {
      await pumpConnectPage(tester);
      onboarding.holdPairing(_omi);
      phone.calls.clear();
      var connected = false;
      unawaited(connectAppleWatch(tester.element(find.byKey(_row)),
          device: _watchDevice, onConnected: () => connected = true));
      await settleRenderFrames(tester, frames: 25);
      expect(connected, isFalse);
      expect(phone.calls, isEmpty);
      expect(onboarding.isClicked, isTrue, reason: 'still held for the Omi');
      onboarding.holdPairing(null);
    });

    watchTest('one connect at a time: the Omi buttons and the row wait for the Watch', (tester) async {
      phone.latency = const Duration(milliseconds: 100);
      final connected = await pumpConnectPage(tester, listed: true);
      await settleRenderFrames(tester, frames: 25);
      final listedOmi = find.byKey(const Key('accessory_device_$_omiId'));
      bool omiWaits() =>
          tester.widget<OmiSettingsRow>(listedOmi).onTap == null &&
          tester.widget<OmiButton>(find.byKey(_add)).onPressed == null;
      expect(omiWaits(), isFalse);

      await tapWatch(tester);
      await tester.pump();
      expect(omiWaits(), isTrue);
      expect(tester.widget<OmiSettingsRow>(find.byKey(_row)).onTap, isNull);
      await settleRenderFrames(tester, frames: 120);
      expectWatchStreamed(connected);
      expect(phone.calls.where((call) => call == 'startRecording'), hasLength(1));
      expect(omiWaits(), isFalse);
    });

    watchTest('the page left and opened again still waits for the Watch', (tester) async {
      capture.stuck = true;
      await pumpConnectPage(tester, listed: true);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 25);
      await tester.pumpWidget(const SizedBox.shrink());
      await pumpConnectPage(tester, listed: true);
      await settleRenderFrames(tester, frames: 10);
      final listedOmi = find.byKey(const Key('accessory_device_$_omiId'));
      final row = find.byKey(_row);
      expect(tester.widget<OmiSettingsRow>(listedOmi).onTap, isNull);
      expect(tester.widget<OmiButton>(find.byKey(_add)).onPressed, isNull);
      expect(tester.widget<OmiSettingsRow>(row).onTap, isNull);
      expect(find.descendant(of: row, matching: find.byType(OmiSpinner)), findsOneWidget);

      await waitUntilLetGo(tester);
      expect(tester.widget<OmiSettingsRow>(listedOmi).onTap, isNotNull);
      expect(tester.widget<OmiButton>(find.byKey(_add)).onPressed, isNotNull);
      expect(tester.widget<OmiSettingsRow>(row).onTap, isNotNull);
      expect(find.descendant(of: row, matching: find.byType(OmiSpinner)), findsNothing);
    });

    watchTest('an Omi still connecting from a page that was left keeps the list live', (tester) async {
      onboarding.holdPairing(_omi);
      await pumpConnectPage(tester, listed: true);
      await settleRenderFrames(tester, frames: 10);
      expect(tester.widget<OmiSettingsRow>(find.byKey(const Key('accessory_device_$_omiId'))).onTap, isNotNull);
      expect(tester.widget<OmiButton>(find.byKey(_add)).onPressed, isNotNull);
      onboarding.holdPairing(null);
    });

    watchTest('a Watch that cannot be reached any more says so', (tester) async {
      final connected = await pumpConnectPage(tester);
      phone.latency = const Duration(milliseconds: 100);
      await tapWatch(tester);
      await tester.pump(const Duration(milliseconds: 150)); // reachable when asked, gone when connecting
      phone.reachable = false;
      await settleRenderFrames(tester, frames: 12);
      expect(find.text(_l10n.appleWatchNotReachable), findsOneWidget);
      expect(connected, isEmpty);
      expect(tester.widget<OmiSettingsRow>(find.byKey(_row)).onTap, isNotNull);
    });

    watchTest('an Omi with a stale Bluetooth pairing is named as what stops the Watch', (tester) async {
      _service.requireStaleBondRecovery();
      addTearDown(_service.clearStaleBondRecoveryRequirement);
      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester);
      expect(find.text(_l10n.pairingBondRecovery), findsOneWidget);
      expect(find.text(_l10n.appleWatchNotReachable), findsNothing);
      expect(connected, isEmpty);
    });

    watchTest('without Omi on the Watch, Open Watch App opens the Watch app', (tester) async {
      phone
        ..installed = false
        ..reachable = false;
      final launched = <String>[];
      const launcher = MethodChannel('plugins.flutter.io/url_launcher');
      tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(launcher, (call) async {
        // iOS: a scheme that Info.plist does not list cannot be queried, only opened.
        if (call.method == 'canLaunch') return false;
        launched.add((call.arguments as Map)['url'] as String);
        return true;
      });
      addTearDown(() => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(launcher, null));

      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester);
      expect(find.text(_l10n.installOmiOnAppleWatch), findsOneWidget);
      await captureRenderFrame(tester, '002-mobile-ios-connect-apple-watch-install');

      await tester.tap(find.text(_l10n.openWatchApp));
      await settleRenderFrames(tester, frames: 10);
      expect(launched, ['itms-watchs://']);
      expect(find.text(_l10n.installOmiOnAppleWatch), findsNothing);
      expect(connected, isEmpty);
      expect(tester.widget<OmiSettingsRow>(find.byKey(_row)).onTap, isNotNull);
    });

    watchTest('Omi closed on the Watch: opening it and confirming connects', (tester) async {
      phone.reachable = false;
      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester);
      expect(find.text(_l10n.openOmiOnAppleWatch), findsOneWidget);

      phone.reachable = true;
      await tester.tap(find.text(_l10n.iveInstalledAndOpenedTheApp));
      await settleRenderFrames(tester, frames: 25);
      expectWatchStreamed(connected);
    });

    watchTest('without microphone access, asks for it before going on', (tester) async {
      phone.mic = false;
      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 10);
      expect(find.text(_l10n.microphonePermission), findsOneWidget);
      expect(connected, isEmpty);

      await tester.tap(find.text(_l10n.grantPermissionButton));
      await settleRenderFrames(tester);
      expect(phone.calls, contains('requestMainAppMicrophonePermission'));
      phone.mic = true;
      await tester.tap(find.text(_l10n.continueButton));
      await settleRenderFrames(tester, frames: 25);
      expectWatchStreamed(connected);
      expect(find.text(_l10n.microphonePermission), findsNothing);
    });

    watchTest('backing out of the microphone page leaves a connected Omi streaming', (tester) async {
      await haveOmi(tester, near: true);
      phone.mic = false;
      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 25);
      expect(find.text(_l10n.microphonePermission), findsOneWidget);
      await tester.tap(find.byType(OmiBackButton).last);
      await settleRenderFrames(tester, frames: 25);

      expect(connected, isEmpty);
      expect(phone.calls, isNot(contains('startRecording')));
      expect(capture.streamed, [DeviceType.omi]);
      expect(capture.recordingFrom, DeviceType.omi);
      expect(devices.isConnected, isTrue);
      expect(devices.connectedDevice?.id, _omiId);
      expect(_service.connectionFor(_omiId)?.status, DeviceConnectionState.connected);
      expect(SharedPreferencesUtil().btDevice.id, _omiId);
      expect(onboarding.isClicked, isFalse);
    });

    watchTest('cannot be tapped while the Omi pairing sheet is up', (tester) async {
      final sheet = Completer<Object?>();
      await pumpConnectPage(tester, pick: () => sheet.future);
      await tester.tap(find.byKey(_add));
      await settleRenderFrames(tester);
      phone.calls.clear();
      await tapWatch(tester);
      await settleRenderFrames(tester);
      expect(phone.calls, isEmpty);

      sheet.complete({'outcome': 'cancelled'});
      await settleRenderFrames(tester);
      phone.reachable = false;
      await tapWatch(tester);
      await settleRenderFrames(tester);
      expect(find.text(_l10n.openOmiOnAppleWatch), findsOneWidget);
    });
  });

  watchTest('onboarding, iOS 17 and older: a linked Watch does not end the pairing step before it streams',
      (tester) async {
    phone.install(tester);
    capture.stuck = true;
    final previous = AccessorySetup.instance;
    AccessorySetup.instance = AccessorySetup(isIOS: false, debugLog: (_) {}, invoke: (_, [__]) async => null);
    addTearDown(() => AccessorySetup.instance = previous);
    onboarding
      ..hasBluetoothPermission = true
      ..onDevices([_watchDevice]);
    final done = <bool>[];
    await pumpRenderApp(tester, PocketPairingStep(onDone: done.add),
        includeDefaultProviders: false, providers: providers());
    unawaited(connectAppleWatch(tester.element(find.byType(PocketPairingStep)),
        device: _watchDevice, onConnected: () => done.add(true)));
    await settleRenderFrames(tester, frames: 25);
    expect(devices.isConnected, isTrue);
    expect(devices.connectedDevice?.id, _watchId);
    expect(done, isEmpty);
    await waitUntilLetGo(tester);
    expect(done, isEmpty);
  });

  for (final near in [null, true, false]) {
    final before = switch (near) { null => 'no Omi', true => 'an Omi connected', false => 'an Omi out of reach' };
    watchTest('iOS 17 and older, $before: the Watch connects from the scan list and the app streams it',
        (tester) async {
      phone.install(tester);
      if (near != null) await haveOmi(tester, near: near);
      onboarding
        ..hasBluetoothPermission = true
        ..onDevices([_watchDevice]);
      final connected = <DeviceType?>[];
      await pumpRenderApp(
        tester,
        Scaffold(
          body: SingleChildScrollView(
            child: FoundDevices(isFromOnboarding: true, goNext: () => connected.add(capture.streamed.lastOrNull)),
          ),
        ),
        includeDefaultProviders: false,
        providers: providers(),
      );
      expect(find.byType(AppleWatchConnectRow), findsNothing);
      await tester.tap(find.text('Apple Watch'));
      await settleRenderFrames(tester, frames: 60);
      expectWatchStreamed(connected);
    });
  }
}
