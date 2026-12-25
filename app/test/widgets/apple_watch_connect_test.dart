// Connecting an Apple Watch: from the Connect page's own row on iOS 18+, where Apple's accessory picker
// cannot list a Watch, and from the scan list on iOS 17 and older. The native Watch bridge is faked at
// its channel, and so is Bluetooth; the connect runs through the real DeviceService, DeviceProvider and
// OnboardingProvider, and only the capture it ends in is a stand-in. With
// `--dart-define=OMI_RENDER_OUTPUT=<dir>` it also writes the PNGs used as PR evidence.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:provider/single_child_widget.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/l10n/app_localizations_en.dart';
import 'package:omi/pages/capture/apple_watch_connect.dart';
import 'package:omi/pages/capture/connect.dart';
import 'package:omi/pages/onboarding/find_device/found_devices.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/services.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/enums.dart';

import '../helpers/render_shells.dart';
import '../support/crashlytics_recorder.dart';

final _l10n = AppLocalizationsEn();
const _row = Key('connect_apple_watch');
const _add = Key('connect_accessory_add_device');
const _watchId = 'apple-watch';
const _omiId = 'B56E190F-1298-F479-A89D-21C3B506DEA5';

/// What the iPhone reports about its Watch and the Omi, and what the app asked of them.
class _Phone {
  bool paired = true;
  bool installed = true;
  bool reachable = true;
  bool mic = true;

  /// The saved Omi is on and in reach.
  bool omiNear = false;

  /// How long every native call takes.
  Duration latency = Duration.zero;
  final calls = <String>[];

  /// Its sound reaches the iPhone.
  bool sound = true;
  Timer? _pieces;

  bool get records => calls.lastIndexOf('startRecording') > calls.lastIndexOf('stopRecording');

  /// The Watch sends its sound in pieces of 1.5 seconds.
  void _record(WidgetTester tester) {
    _pieces?.cancel();
    _pieces = null;
    if (!sound || !records) return;
    _pieces = Timer.periodic(const Duration(milliseconds: 1500), (piece) {
      tester.binding.defaultBinaryMessenger.handlePlatformMessage(
        'dev.flutter.pigeon.omi_pigeon.WatchRecorderFlutterAPI.onAudioChunk',
        WatchRecorderFlutterAPI.pigeonChannelCodec.encodeMessage(<Object?>[Uint8List(320), piece.tick, false, 16000.0]),
        (_) {},
      );
    });
  }

  /// Stays installed after the test: the cleanup of a failed one still has devices to let go.
  void install(WidgetTester tester) {
    final messenger = tester.binding.defaultBinaryMessenger;
    void answer(String api, MessageCodec<Object?> codec, String method, Object? Function(List<Object?> args) reply) {
      final channel = 'dev.flutter.pigeon.omi_pigeon.$api.$method';
      messenger.setMockMessageHandler(channel, (message) async {
        calls.add(method);
        if (method.endsWith('Recording')) _record(tester);
        final args = codec.decodeMessage(message) as List<Object?>? ?? const [];
        if (latency > Duration.zero) await Future<void>.delayed(latency);
        return codec.encodeMessage(<Object?>[reply(args)]);
      });
    }

    final watch = <String, Object? Function()>{
      'isWatchSessionSupported': () => true,
      'isWatchPaired': () => paired,
      'isWatchReachable': () => reachable,
      'isWatchAppInstalled': () => installed,
      'checkMainAppMicrophonePermission': () => mic,
      'requestMainAppMicrophonePermission': () => null,
      'startRecording': () => null,
      'stopRecording': () => null,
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
        const audio = '19b10000-e8f2-537e-4f6c-d104768a1214';
        if (omiNear) {
          scheduleMicrotask(() => BleBridge.instance.onDeviceReady(args.first! as String, [
                BleService(uuid: audio, characteristicUuids: ['19b10001-e8f2-537e-4f6c-d104768a1214']),
              ]));
        }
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

  /// The phone's own recording has the capture: a device's start ends without a stream.
  bool phoneRecords = false;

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

class _Recordings extends ChangeNotifier implements LocalRecordingsProvider {
  @override
  Future<void> refresh({bool force = false}) async {}
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// The app's own, except that a page does not search by itself.
class _Devices extends DeviceProvider {
  _Devices() : super(bleDiagnosticsLoader: (_) async => throw StateError('no diagnostics'));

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

Future<void> disconnectAll() async {
  for (final id in [_watchId, _omiId]) {
    await _service.disconnectDevice(id).timeout(const Duration(seconds: 2), onTimeout: () {});
  }
}

void main() {
  late _Phone phone;
  late _Capture capture;
  late _Devices devices;
  late OnboardingProvider onboarding;
  var closed = false;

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
    phone = _Phone();
    capture = _Capture();
    devices = _Devices()..bindProviders(capture, _Recordings());
    onboarding = OnboardingProvider()..setDeviceProvider(devices);
    closed = false;
  });
  // After a failed test, which never got to its own close: the next one shares the device service.
  tearDown(() async {
    if (closed) return;
    phone.latency = Duration.zero;
    devices.dispose();
    onboarding.dispose();
    await disconnectAll();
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

  Future<void> tapWatch(WidgetTester tester) async {
    await tester.ensureVisible(find.byKey(_row));
    await tester.tap(find.byKey(_row));
  }

  /// Past the time the app gets to stream the Watch, and its let-go, which closes streams on the real event loop.
  Future<void> waitUntilLetGo(WidgetTester tester) async {
    await tester.pump(const Duration(seconds: 45));
    for (var i = 0; i < 3; i++) {
      await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 50)));
      await settleRenderFrames(tester, frames: 4);
    }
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
    await tester.runAsync(disconnectAll);
    closed = true;
    await tester.pump(const Duration(seconds: 90));
  }

  group('Connect page, iOS 18+', () {
    testWidgets('offers the Watch below Add Device only when one is paired', (tester) async {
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
      await close(tester);
    });

    testWidgets('a reachable Watch connects and the app streams it', (tester) async {
      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 45);
      expectWatchStreamed(connected);

      await tester.runAsync(() => _service.disconnectDevice(_watchId, userInitiated: true));
      expect(phone.records, isFalse);
      expect(_service.connectionFor(_watchId), isNull);
      await close(tester);
    });

    for (final near in [true, false]) {
      for (final ms in [0, 1, 3, 10, 40]) {
        testWidgets(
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
          await close(tester);
        });
      }
    }

    for (final omi in [false, true]) {
      testWidgets(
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
        await close(tester);
      });
    }

    testWidgets('a Watch that records but whose sound does not arrive is let go, and the saved Omi is back',
        (tester) async {
      phone.sound = false;
      await haveOmi(tester, near: false);
      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 60);
      expect(capture.streamed, [DeviceType.appleWatch]);
      expect(connected, isEmpty, reason: 'streamed, but still silent');

      await tester.pump(const Duration(seconds: 30));
      for (var i = 0; i < 3; i++) {
        await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 50)));
        await settleRenderFrames(tester, frames: 4);
      }
      expect(find.text(_l10n.appleWatchNotReachable), findsOneWidget);
      expect(phone.records, isFalse);
      expect(devices.isConnected, isFalse);
      expect(connected, isEmpty);
      expect(SharedPreferencesUtil().btDevice.id, _omiId);
      await close(tester);
    });

    testWidgets('a slow network: the Watch is kept until its stream starts', (tester) async {
      await haveOmi(tester, near: true);
      capture.delay = const Duration(seconds: 20); // the transcription socket gives up after 15
      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 25);
      await tester.pump(const Duration(seconds: 16));
      expect(connected, isEmpty);
      expect(phone.records, isTrue);
      await tester.pump(const Duration(seconds: 4));
      await settleRenderFrames(tester, frames: 45);
      expectWatchStreamed(connected);
      await close(tester);
    });

    testWidgets('during a phone recording the Watch is not called connected', (tester) async {
      await haveOmi(tester, near: false);
      capture.phoneRecords = true;
      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 25);
      expect(connected, isEmpty);
      await waitUntilLetGo(tester);
      expect(connected, isEmpty);
      expect(phone.records, isFalse);
      expect(devices.isConnected, isFalse);
      expect(SharedPreferencesUtil().btDevice.id, _omiId);
      await close(tester);
    });

    testWidgets('a Watch that drops and links again is connected only once it streams again', (tester) async {
      await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester, frames: 45);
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
      await close(tester);
    });

    testWidgets('while an Omi connects, the Watch does not', (tester) async {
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
      await close(tester);
    });

    testWidgets('one connect at a time: the Omi buttons and the row wait for the Watch', (tester) async {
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
      await close(tester);
    });

    testWidgets('a Watch that cannot be reached any more says so', (tester) async {
      final connected = await pumpConnectPage(tester);
      phone.latency = const Duration(milliseconds: 100);
      await tapWatch(tester);
      await tester.pump(const Duration(milliseconds: 150)); // reachable when asked, gone when connecting
      phone.reachable = false;
      await settleRenderFrames(tester, frames: 12);
      expect(find.text(_l10n.appleWatchNotReachable), findsOneWidget);
      expect(connected, isEmpty);
      expect(tester.widget<OmiSettingsRow>(find.byKey(_row)).onTap, isNotNull);
      await close(tester);
    });

    testWidgets('an Omi with a stale Bluetooth pairing is named as what stops the Watch', (tester) async {
      _service.requireStaleBondRecovery();
      addTearDown(_service.clearStaleBondRecoveryRequirement);
      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester);
      expect(find.text(_l10n.pairingBondRecovery), findsOneWidget);
      expect(find.text(_l10n.appleWatchNotReachable), findsNothing);
      expect(connected, isEmpty);
      await close(tester);
    });

    testWidgets('without Omi on the Watch, Open Watch App opens the Watch app', (tester) async {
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
      await close(tester);
    });

    testWidgets('Omi closed on the Watch: opening it and confirming connects', (tester) async {
      phone.reachable = false;
      final connected = await pumpConnectPage(tester);
      await tapWatch(tester);
      await settleRenderFrames(tester);
      expect(find.text(_l10n.openOmiOnAppleWatch), findsOneWidget);

      phone.reachable = true;
      await tester.tap(find.text(_l10n.iveInstalledAndOpenedTheApp));
      await settleRenderFrames(tester, frames: 45);
      expectWatchStreamed(connected);
      await close(tester);
    });

    testWidgets('without microphone access, asks for it before going on', (tester) async {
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
      await settleRenderFrames(tester, frames: 45);
      expectWatchStreamed(connected);
      expect(find.text(_l10n.microphonePermission), findsNothing);
      await close(tester);
    });

    testWidgets('backing out of the microphone page leaves a connected Omi streaming', (tester) async {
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
      await close(tester);
    });

    testWidgets('cannot be tapped while the Omi pairing sheet is up', (tester) async {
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
      await close(tester);
    });
  });

  for (final near in [null, true, false]) {
    final before = switch (near) { null => 'no Omi', true => 'an Omi connected', false => 'an Omi out of reach' };
    testWidgets('iOS 17 and older, $before: the Watch connects from the scan list and the app streams it',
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
      await close(tester);
    });
  }
}
