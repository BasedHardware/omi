// Connecting an Apple Watch: from the Connect page's own row on iOS 18+, where Apple's accessory picker
// cannot list a Watch, and from the scan list on iOS 17 and older. The native Watch bridge is faked at
// its channel; the connect runs through the real DeviceService and OnboardingProvider. With
// `--dart-define=OMI_RENDER_OUTPUT=<dir>` it also writes the PNGs used as PR evidence.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/l10n/app_localizations_en.dart';
import 'package:omi/pages/capture/apple_watch_connect.dart';
import 'package:omi/pages/capture/connect.dart';
import 'package:omi/pages/onboarding/find_device/found_devices.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/services.dart';

import '../../integration_test/visual_audit/fakes.dart' show AuditDeviceProvider;
import '../helpers/render_shells.dart';

final _l10n = AppLocalizationsEn();
const _row = Key('connect_apple_watch');
const _watchId = 'apple-watch';

/// What the iPhone reports about its Watch, and what the app asked of it.
class _Watch {
  bool paired = true;
  bool installed = true;
  bool reachable = true;
  bool mic = true;
  final calls = <String>[];

  void install(WidgetTester tester) {
    final answers = <String, Object? Function()>{
      'isWatchSessionSupported': () => true,
      'isWatchPaired': () => paired,
      'isWatchReachable': () => reachable,
      'isWatchAppInstalled': () => installed,
      'checkMainAppMicrophonePermission': () => mic,
      'requestMainAppMicrophonePermission': () => null,
      'startRecording': () => null,
      'stopRecording': () => null,
      'getWatchInfo': () => <String, String>{'name': 'Apple Watch', 'model': 'Watch', 'systemVersion': '27.2'},
    };
    for (final MapEntry(key: method, value: answer) in answers.entries) {
      final channel = 'dev.flutter.pigeon.omi_pigeon.WatchRecorderHostAPI.$method';
      tester.binding.defaultBinaryMessenger.setMockMessageHandler(channel, (_) async {
        calls.add(method);
        return WatchRecorderHostAPI.pigeonChannelCodec.encodeMessage(<Object?>[answer()]);
      });
      addTearDown(() => tester.binding.defaultBinaryMessenger.setMockMessageHandler(channel, null));
    }
    // Disconnecting a device that never connected still tells the Bluetooth layer to let it go.
    const unmanage = 'dev.flutter.pigeon.omi_pigeon.BleHostApi.unmanageDevice';
    tester.binding.defaultBinaryMessenger
        .setMockMessageHandler(unmanage, (_) async => BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>[null]));
  }
}

/// Records which device was the saved one when the page asked for a connect.
class _Devices extends AuditDeviceProvider {
  String? connectedSavedId;

  @override
  Future<void> initiateConnection(String caller, {bool boundDeviceOnly = false}) async {}

  @override
  Future scanAndConnectToDevice() async => connectedSavedId = SharedPreferencesUtil().btDevice.id;
}

final _watchDevice = BtDevice(
  name: 'Apple Watch',
  id: _watchId,
  type: DeviceType.appleWatch,
  rssi: 0,
  locator: DeviceLocator.watchConnectivity(),
);

void main() {
  late _Watch watch;
  late _Devices devices;
  late OnboardingProvider onboarding;

  setUpAll(() async {
    await loadFonts();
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
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    watch = _Watch();
    devices = _Devices();
    onboarding = OnboardingProvider()..setDeviceProvider(devices);
  });

  /// Home's Connect page on iOS 18+, with nothing set up. [pick] holds Apple's sheet open.
  Future<List<String>> pumpConnectPage(
    WidgetTester tester, {
    Future<Object?> Function()? pick,
    Brightness brightness = Brightness.light,
  }) async {
    watch.install(tester);
    final previous = AccessorySetup.instance;
    AccessorySetup.instance = AccessorySetup(
      isIOS: true,
      debugLog: (_) {},
      invoke: (method, [args]) async => switch (method) {
        'isSupported' => true,
        'status' => {'active': true, 'accessories': const []},
        'nearby' => <String, int>{},
        'pick' => await pick!(),
        _ => null,
      },
    );
    addTearDown(() => AccessorySetup.instance = previous);
    addTearDown(() => ServiceManager.instance().device.disconnectDevice(_watchId));
    final connected = <String>[];
    await pumpRenderApp(
      tester,
      ConnectDevicePage(onConnected: () => connected.add(SharedPreferencesUtil().btDevice.id)),
      brightness: brightness,
      viewport: const Size(393, 852),
      includeDefaultProviders: false,
      providers: [
        ChangeNotifierProvider<OnboardingProvider>.value(value: onboarding),
        ChangeNotifierProvider<DeviceProvider>.value(value: devices),
      ],
    );
    return connected;
  }

  group('Connect page, iOS 18+', () {
    testWidgets('offers the Watch below Add Device only when one is paired', (tester) async {
      watch.paired = false;
      await pumpConnectPage(tester);
      expect(find.byKey(_row), findsNothing);

      // Paired in the Watch app meanwhile: back in Omi, the row is there.
      watch.paired = true;
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await settleRenderFrames(tester);
      final add = tester.getRect(find.byKey(const Key('connect_accessory_add_device')));
      expect(tester.getRect(find.byKey(_row)).top, greaterThan(add.bottom));
      expect(find.text(_l10n.pairingTitleAppleWatch), findsOneWidget);
      await captureRenderFrame(tester, '001-mobile-ios-connect-apple-watch');
    });

    testWidgets('a reachable Watch connects, records and becomes the saved device over an old Omi', (tester) async {
      await SharedPreferencesUtil().btDeviceSet(
        BtDevice(name: 'Omi', id: 'AA:BB:CC:DD:EE:01', type: DeviceType.omi, rssi: 0),
      );
      final connected = await pumpConnectPage(tester);
      await tester.tap(find.byKey(_row));
      await settleRenderFrames(tester);

      expect(watch.calls, contains('startRecording'));
      expect(devices.connectedSavedId, _watchId, reason: 'the page connects the Watch, not the Omi saved before');
      expect(connected, [_watchId]);
      expect(onboarding.isConnected, isTrue);

      // Outside the fake clock: closing the Watch's streams completes on the real event loop.
      await tester.runAsync(() => ServiceManager.instance().device.disconnectDevice(_watchId, userInitiated: true));
      expect(watch.calls.last, 'stopRecording');
      expect(ServiceManager.instance().device.connectionFor(_watchId), isNull);
    });

    testWidgets('without Omi on the Watch, Open Watch App opens the Watch app', (tester) async {
      watch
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
      await tester.tap(find.byKey(_row));
      await settleRenderFrames(tester);
      expect(find.text(_l10n.installOmiOnAppleWatch), findsOneWidget);
      await captureRenderFrame(tester, '002-mobile-ios-connect-apple-watch-install');

      await tester.tap(find.text(_l10n.openWatchApp));
      await settleRenderFrames(tester, frames: 10);
      expect(launched, ['itms-watchs://']);
      expect(find.text(_l10n.installOmiOnAppleWatch), findsNothing);
      expect(connected, isEmpty);
    });

    testWidgets('Omi closed on the Watch: opening it and confirming connects', (tester) async {
      watch.reachable = false;
      final connected = await pumpConnectPage(tester);
      await tester.tap(find.byKey(_row));
      await settleRenderFrames(tester);
      expect(find.text(_l10n.openOmiOnAppleWatch), findsOneWidget);

      watch.reachable = true;
      await tester.tap(find.text(_l10n.iveInstalledAndOpenedTheApp));
      await settleRenderFrames(tester, frames: 10);
      expect(connected, [_watchId]);
      await tester.pump(const Duration(seconds: 6)); // the confirmation toast
    });

    testWidgets('without microphone access, asks for it before connecting', (tester) async {
      watch.mic = false;
      final connected = await pumpConnectPage(tester);
      await tester.tap(find.byKey(_row));
      await settleRenderFrames(tester, frames: 10);
      expect(find.text(_l10n.microphonePermission), findsOneWidget);
      expect(connected, isEmpty);

      await tester.tap(find.text(_l10n.grantPermissionButton));
      await settleRenderFrames(tester);
      expect(watch.calls, contains('requestMainAppMicrophonePermission'));
      watch.mic = true;
      await tester.tap(find.text(_l10n.continueButton));
      await settleRenderFrames(tester, frames: 10);
      expect(watch.calls, contains('startRecording'));
      expect(connected, [_watchId]);
      expect(find.text(_l10n.microphonePermission), findsNothing);
      await tester.pump(const Duration(seconds: 6)); // the confirmation toast
    });

    testWidgets('cannot be tapped while the Omi pairing sheet is up', (tester) async {
      final sheet = Completer<Object?>();
      await pumpConnectPage(tester, pick: () => sheet.future);
      await tester.tap(find.byKey(const Key('connect_accessory_add_device')));
      await settleRenderFrames(tester);
      watch.calls.clear();
      await tester.tap(find.byKey(_row));
      await settleRenderFrames(tester);
      expect(watch.calls, isEmpty);

      sheet.complete({'outcome': 'cancelled'});
      await settleRenderFrames(tester);
      watch.reachable = false;
      await tester.ensureVisible(find.byKey(_row));
      await tester.tap(find.byKey(_row));
      await settleRenderFrames(tester);
      expect(find.text(_l10n.openOmiOnAppleWatch), findsOneWidget);
    });
  });

  testWidgets('iOS 17 and older: the Watch still connects from the scan list, with no second row', (tester) async {
    watch.install(tester);
    addTearDown(() => ServiceManager.instance().device.disconnectDevice(_watchId));
    onboarding
      ..hasBluetoothPermission = true
      ..onDevices([_watchDevice]);
    var next = 0;
    await pumpRenderApp(
      tester,
      Scaffold(
        body: SingleChildScrollView(child: FoundDevices(isFromOnboarding: true, goNext: () => next++)),
      ),
      includeDefaultProviders: false,
      providers: [
        ChangeNotifierProvider<OnboardingProvider>.value(value: onboarding),
        ChangeNotifierProvider<DeviceProvider>.value(value: devices),
      ],
    );
    expect(find.byType(AppleWatchConnectRow), findsNothing);
    await tester.tap(find.text('Apple Watch'));
    await settleRenderFrames(tester);
    expect(watch.calls, contains('startRecording'));
    expect(devices.connectedSavedId, _watchId);
    expect(next, 1);
  });
}
