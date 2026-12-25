// "Connect Apple Watch" on onboarding's Connect, in both orders: only a Watch whose sound the app gets lets
// the reader past it. The native Watch bridge is faked at its channel; the connect runs through the
// real DeviceService, DeviceProvider and OnboardingProvider. With `--dart-define=OMI_RENDER_OUTPUT=<dir>`
// it also writes the PNGs used as PR evidence.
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
import 'package:omi/pages/onboarding/device_gate/device_gate_menu.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_state.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_step.dart';
import 'package:omi/pages/onboarding/first_memory/first_memory_step.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_pairing_step.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/services/services.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/enums.dart';

import '../../integration_test/visual_audit/fakes.dart' show AuditDeviceProvider, AuditVoiceCapture;
import '../helpers/render_shells.dart';
import '../support/crashlytics_recorder.dart';
import 'onboarding_polish_test.dart' show PairingHomeProvider;

final _l10n = AppLocalizationsEn();
const _row = Key('connect_apple_watch');
const _watchId = 'apple-watch';
const _omiId = 'B56E190F-1298-F479-A89D-21C3B506DEA5';

/// What the iPhone reports about its Watch, and what the app asked of it.
class _Watch {
  bool paired = true;
  bool reachable = true;
  bool mic = true;
  bool starts = true;

  /// Its sound reaches the iPhone.
  bool sound = true;
  Timer? _pieces;
  final calls = <String>[];

  bool get records => calls.lastIndexOf('startRecording') > calls.lastIndexOf('stopRecording');

  /// The Watch sends its sound in pieces of 1.5 seconds.
  void _record(WidgetTester tester) {
    _pieces?.cancel();
    _pieces = null;
    if (!sound || !records) return;
    _pieces = Timer.periodic(const Duration(milliseconds: 1500), (piece) {
      _say(tester, 'onAudioChunk', [Uint8List(320), piece.tick, false, 16000.0]);
    });
  }

  /// A message of the Watch, as the iPhone hands it to the app.
  void _say(WidgetTester tester, String method, List<Object?>? args) {
    unawaited(tester.binding.defaultBinaryMessenger.handlePlatformMessage(
      'dev.flutter.pigeon.omi_pigeon.WatchRecorderFlutterAPI.$method',
      WatchRecorderFlutterAPI.pigeonChannelCodec.encodeMessage(args),
      (_) {},
    ));
  }

  void install(WidgetTester tester) {
    final answers = <String, Object? Function()>{
      'isWatchSessionSupported': () => true,
      'isWatchPaired': () => paired,
      'isWatchReachable': () => reachable,
      'isWatchAppInstalled': () => true,
      'checkMainAppMicrophonePermission': () => mic,
      'requestMainAppMicrophonePermission': () => null,
      'startRecording': () => null,
      'stopRecording': () => null,
      'requestWatchBatteryUpdate': () => null,
      'getWatchBatteryLevel': () => 80.0,
      'getWatchInfo': () => <String, String>{'name': 'Apple Watch', 'model': 'Watch', 'systemVersion': '27.2'},
    };
    for (final MapEntry(key: method, value: answer) in answers.entries) {
      final channel = 'dev.flutter.pigeon.omi_pigeon.WatchRecorderHostAPI.$method';
      tester.binding.defaultBinaryMessenger.setMockMessageHandler(channel, (_) async {
        calls.add(method);
        final failed = method == 'startRecording' && !starts;
        if (!failed && method.endsWith('Recording')) _record(tester);
        if (!failed && method == 'startRecording') scheduleMicrotask(() => _say(tester, 'onRecordingStarted', null));
        return WatchRecorderHostAPI.pigeonChannelCodec
            .encodeMessage(failed ? <Object?>['failed', 'The Watch did not answer', null] : <Object?>[answer()]);
      });
      addTearDown(() => tester.binding.defaultBinaryMessenger.setMockMessageHandler(channel, null));
    }
    // Disconnecting a device that never connected still tells the Bluetooth layer to let it go.
    tester.binding.defaultBinaryMessenger.setMockMessageHandler(
      'dev.flutter.pigeon.omi_pigeon.BleHostApi.unmanageDevice',
      (_) async => BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>[null]),
    );
  }
}

/// Records which device the app streams.
class _Capture extends ChangeNotifier implements CaptureProvider {
  final streamed = <DeviceType?>[];

  @override
  RecordingState recordingState = RecordingState.stop;
  @override
  String? get liveCaptureSource => streamed.lastOrNull?.name;
  @override
  Future streamDeviceRecording({BtDevice? device, bool userInitiated = false}) async {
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

enum _Order { connectFirst, today }

/// The pairing step of one order, on the page after "Turn on Omi", where Apple's sheet was closed.
class _Pairing {
  _Pairing(this.tester, this.watch, this.order);

  final WidgetTester tester;
  final _Watch watch;
  final _Order order;
  final done = <bool>[];
  final capture = _Capture();
  late final DeviceProvider devices = DeviceProvider()..bindProviders(capture, _Recordings());
  late final OnboardingProvider onboarding = OnboardingProvider()..setDeviceProvider(devices);

  Future<void> open({Size viewport = const Size(393, 852), bool listed = false}) async {
    watch.install(tester);
    RetentionTuning.apply({'onboarding_connect_first': 100});
    addTearDown(RetentionTuning.resetForTesting);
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
            ]
          },
        'nearby' => <String, int>{},
        'pick' => {'outcome': 'cancelled'},
        _ => null,
      },
    );
    addTearDown(() => AccessorySetup.instance = previous);
    await AccessorySetup.instance.isActive();
    await pumpRenderApp(
      tester,
      order == _Order.connectFirst
          ? DeviceGateStep(
              onDone: done.add,
              onUseDifferentAccount: () async {},
              onAlreadyFinished: () {},
              readStanding: () async => DeviceGateStanding.newcomer,
              refreshTuning: () async {},
            )
          : PocketPairingStep(onDone: done.add),
      brightness: Brightness.light,
      fresh: order == _Order.connectFirst,
      viewport: viewport,
      includeDefaultProviders: false,
      providers: [
        ChangeNotifierProvider<OnboardingProvider>.value(value: onboarding),
        ChangeNotifierProvider<DeviceProvider>.value(value: devices),
        ChangeNotifierProvider<HomeProvider>(create: (_) => PairingHomeProvider()),
      ],
    );
    await tester.tap(find.byKey(const Key('pairing_wake_next')));
    await settleRenderFrames(tester, frames: 12);
  }

  Future<void> tapRow() async {
    await tester.ensureVisible(find.byKey(_row));
    await tester.tap(find.byKey(_row));
    await settleRenderFrames(tester, frames: 45);
  }

  Future<void> tapText(String text) async {
    await tester.tap(find.text(text).last);
    await settleRenderFrames(tester, frames: 45);
  }

  void expectPassed() {
    expect(done, [true], reason: 'goes on once');
    expect(watch.records, isTrue);
    expect(capture.streamed, contains(DeviceType.appleWatch));
    expect(devices.isConnectedForAccount, isTrue);
    expect(devices.connectedDevice?.type, DeviceType.appleWatch);
    expect(SharedPreferencesUtil().btDevice.type, DeviceType.appleWatch);
  }

  /// Still on Connect, with nothing connected or saved: a relaunch would hold the reader there too.
  /// [open] while the connect still waits for the reader.
  void expectHeld({bool open = false}) {
    expect(done, isEmpty);
    expect(devices.isConnected, isFalse);
    expect(watch.records, isFalse);
    expect(SharedPreferencesUtil().btDevice.id, isEmpty);
    expect(SharedPreferencesUtil().savedDeviceOwnership?.paired, isNot(true));
    expect(onboarding.isClicked, open);
    expect(find.byKey(_row), findsOneWidget);
  }

  /// Outside the fake clock, as closing the Watch's streams completes on the real event loop. Leaves no
  /// timer of the connected device behind.
  Future<void> close() async {
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.runAsync(() => ServiceManager.instance().device.disconnectDevice(_watchId, userInitiated: true));
    await tester.pump(const Duration(seconds: 10));
    devices.dispose();
    onboarding.dispose();
    await tester.pump(const Duration(seconds: 1));
  }
}

void main() {
  late _Watch watch;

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
    SharedPreferences.setMockInitialValues({'uid': 'newcomer'});
    await SharedPreferencesUtil.init();
    watch = _Watch();
  });

  for (final order in _Order.values) {
    group(order.name, () {
      final connectFirst = order == _Order.connectFirst;

      testWidgets('no paired Watch: no row', (tester) async {
        watch.paired = false;
        final pairing = _Pairing(tester, watch, order);
        await pairing.open();
        expect(find.byKey(_row), findsNothing);
        expect(find.byKey(Key(connectFirst ? 'pairing_accessory_exit' : 'pairing_accessory_not_now')), findsOneWidget);
        await pairing.close();
      });

      testWidgets('a paired Watch alone does not pass; tapping it connects, records and goes on once', (tester) async {
        final pairing = _Pairing(tester, watch, order);
        await pairing.open();
        await tester.pump(const Duration(seconds: 30));
        pairing.expectHeld();
        await tester.ensureVisible(find.byKey(_row));
        await captureRenderFrame(tester, connectFirst ? '001-mobile-ios-onboarding-connect-watch' : 'today-connect');

        await pairing.tapRow();
        pairing.expectPassed();
        await pairing.close();
      });

      testWidgets('Omi not open on the Watch: nothing passes until it is', (tester) async {
        watch.reachable = false;
        final pairing = _Pairing(tester, watch, order);
        await pairing.open();
        await pairing.tapRow();
        expect(find.text(_l10n.openOmiOnAppleWatch), findsOneWidget);
        await captureRenderFrame(tester, connectFirst ? '002-mobile-ios-onboarding-open-on-watch' : 'today-open');
        pairing.expectHeld(open: true);

        watch.reachable = true;
        await pairing.tapText(_l10n.iveInstalledAndOpenedTheApp);
        pairing.expectPassed();
        await pairing.close();
      });

      testWidgets('backing out of the microphone page returns with nothing connected', (tester) async {
        watch.mic = false;
        final pairing = _Pairing(tester, watch, order);
        await pairing.open();
        await pairing.tapRow();
        expect(find.text(_l10n.microphonePermission), findsOneWidget);
        await captureRenderFrame(tester, connectFirst ? '003-mobile-ios-onboarding-watch-microphone' : 'today-mic');
        await tester.pump(const Duration(seconds: 30));
        expect(pairing.done, isEmpty);

        await tester.tap(find.byType(OmiBackButton).last);
        await settleRenderFrames(tester, frames: 20);
        expect(find.text(_l10n.microphonePermission), findsNothing);
        await tester.pump(const Duration(seconds: 30));
        pairing.expectHeld();
        await pairing.close();
      });

      testWidgets('the microphone: refused stays, allowed goes on once and records', (tester) async {
        watch.mic = false;
        final pairing = _Pairing(tester, watch, order);
        await pairing.open();
        await pairing.tapRow();
        await pairing.tapText(_l10n.grantPermissionButton);
        expect(watch.calls, contains('requestMainAppMicrophonePermission'));
        await pairing.tapText(_l10n.continueButton);
        expect(find.text(_l10n.permissionRequestedExclaim), findsOneWidget);
        expect(pairing.done, isEmpty);
        expect(pairing.devices.isConnected, isFalse);

        watch.mic = true;
        await pairing.tapText(_l10n.continueButton);
        expect(find.text(_l10n.permissionRequestedExclaim), findsNothing);
        pairing.expectPassed();
        await pairing.close();
      });

      testWidgets('a Watch that links but does not start recording is let go', (tester) async {
        watch.starts = false;
        final pairing = _Pairing(tester, watch, order);
        await pairing.open();
        await tester.ensureVisible(find.byKey(_row));
        await tester.tap(find.byKey(_row));
        await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 200)));
        await settleRenderFrames(tester, frames: 20);
        await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 200)));
        await settleRenderFrames(tester, frames: 20);
        pairing.expectHeld();
        await pairing.close();
      });

      testWidgets('a Watch that records but sends no sound does not pass, and is let go', (tester) async {
        watch.sound = false;
        final pairing = _Pairing(tester, watch, order);
        await pairing.open();
        await pairing.tapRow();
        expect(pairing.devices.isConnectedForAccount && watch.records, isTrue);
        expect(pairing.done, isEmpty, reason: 'connected, recording and streamed, but silent');
        // The whole wait and half a second beyond the let-go, in small steps: it must never pass in between.
        for (var i = 0; i < 40; i++) {
          await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 5)));
          await settleRenderFrames(tester, frames: 10);
          expect(pairing.done, isEmpty);
        }
        pairing.expectHeld();

        watch.sound = true;
        await tester.pump(const Duration(seconds: 10)); // the notice leaves the row
        await settleRenderFrames(tester);
        await pairing.tapRow();
        pairing.expectPassed();
        await pairing.close();
      });

      testWidgets('one connect at a time: an Omi waits for the Watch', (tester) async {
        watch.sound = false;
        final pairing = _Pairing(tester, watch, order);
        await pairing.open(listed: true);
        final omi = find.byKey(const Key('accessory_device_$_omiId'));
        final add = find.byKey(const Key('pairing_accessory_pair_new'));
        bool waits() =>
            tester.widget<OmiSettingsRow>(omi).onTap == null && tester.widget<OmiButton>(add).onPressed == null;
        expect(waits(), isFalse);
        await pairing.tapRow();
        expect(waits(), isTrue);
        await pairing.close();
      });

      testWidgets('small phone: the row and the way off are both in reach', (tester) async {
        final pairing = _Pairing(tester, watch, order);
        await pairing.open(viewport: const Size(375, 667));
        await tester.ensureVisible(find.byKey(_row));
        await captureRenderFrame(tester, 'small-${order.name}');
        await tester
            .ensureVisible(find.byKey(Key(connectFirst ? 'pairing_accessory_exit' : 'pairing_accessory_not_now')));
        expect(find.byKey(_row).hitTestable(), findsOneWidget);
        await pairing.close();
      });
    });
  }

  group('the first recording says what listens', () {
    for (final (type, instruction, source) in [
      (DeviceType.appleWatch, _l10n.firstMemoryFreeTalkWatch, _l10n.firstMemoryListeningWatch),
      (DeviceType.omi, _l10n.firstMemoryFreeTalkDevice, _l10n.firstMemoryListeningDevice),
    ]) {
      testWidgets(type.name, (tester) async {
        await SharedPreferencesUtil().btDeviceSet(BtDevice(name: 'Device', id: 'device', type: type, rssi: 0));
        await pumpRenderApp(
          tester,
          OmiFreshScope(
            child: OmiFreshChrome(
              progress: 0.7,
              trailing: DeviceGateMenu(onUseDifferentAccount: () async {}),
              child: FirstMemoryStep(
                deviceConnected: true,
                onDone: ({required bool made}) {},
                capture: AuditVoiceCapture(device: true),
              ),
            ),
          ),
          brightness: Brightness.light,
          fresh: true,
          viewport: const Size(393, 852),
          includeDefaultProviders: false,
          providers: [
            ChangeNotifierProvider<DeviceProvider>(create: (_) => AuditDeviceProvider(connected: false)),
            ChangeNotifierProvider<HomeProvider>(create: (_) => PairingHomeProvider()),
          ],
        );
        expect(find.text(instruction), findsOneWidget);
        expect(find.text(source), findsOneWidget);
        await precacheRenderImages(tester); // the page's background picture
        await settleRenderFrames(tester);
        await captureRenderFrame(
            tester, type == DeviceType.appleWatch ? '004-mobile-ios-onboarding-first-recording-watch' : 'omi-first');
      });
    }
  });
}
