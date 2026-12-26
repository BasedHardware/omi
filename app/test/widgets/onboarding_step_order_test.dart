// Connect-first onboarding: the permissions and the language, Connect, the pendant's button training at
// once, the first conversation while it is in hand, then everything about the reader; where Back leads,
// and where a relaunch in between comes back to. The order given out next to it and the sign-up paywall
// before both are in onboarding_signup_order_parity_test.dart.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:permission_handler/permission_handler.dart' show PermissionStatus;
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/onboarding/about_you/about_you_step.dart';
import 'package:omi/pages/onboarding/ai_tools/ai_tools_step.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_flow.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_state.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_step.dart';
import 'package:omi/pages/onboarding/first_memory/first_memory_step.dart';
import 'package:omi/pages/onboarding/found_omi/found_omi_widget.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/interactive_device_onboarding_wrapper.dart';
import 'package:omi/pages/onboarding/name/name_widget.dart';
import 'package:omi/pages/onboarding/permissions/fresh_permissions_step.dart';
import 'package:omi/pages/onboarding/primary_language/primary_language_widget.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/bridges/apple_watch_bridge.dart';
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/services/capture/capture_mute_source.dart';
import 'package:omi/utils/enums.dart';

const _uid = 'order-uid';
final _resume = DeviceGateFlow.resumeKey(_uid);

class _Devices extends ChangeNotifier implements DeviceProvider {
  BtDevice? _device;

  void connect({String name = 'Omi', DeviceType type = DeviceType.omi}) {
    _device = BtDevice(id: 'omi-1', name: name, type: type, rssi: -40);
    notifyListeners();
  }

  void drop() {
    _device = null;
    notifyListeners();
  }

  /// Every reconnect the flow asked for: who asked, and whether for the saved Omi only.
  final reconnects = <(String, bool)>[];

  @override
  Future<void> initiateConnection(String caller, {bool boundDeviceOnly = false}) async =>
      reconnects.add((caller, boundDeviceOnly));

  @override
  bool get isConnected => _device != null;
  @override
  bool get isConnectedForAccount => isConnected;
  @override
  BtDevice? get connectedDevice => _device;
  @override
  BtDevice? get pairedDevice => _device;

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Pairing extends ChangeNotifier implements OnboardingProvider {
  @override
  bool isClicked = false;
  @override
  bool get isConnectingWatch => false;
  @override
  String? connectingToDeviceId;
  @override
  bool get isSettlingConnection => false;
  @override
  Future<void> askForNotificationPermissions() async {}
  @override
  Future<(bool, PermissionStatus)> askForLocationPermissions() async => (false, PermissionStatus.denied);

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// A connected Omi streams, with nothing said yet.
class _Capture extends ChangeNotifier implements CaptureProvider {
  @override
  RecordingState get recordingState => RecordingState.deviceRecord;
  @override
  List<TranscriptSegment> get segments => const [];
  @override
  bool isPaused = false;
  int resumes = 0;
  bool failResume = false;
  @override
  Future<void> resumeCapture({CaptureMuteSource source = CaptureMuteSource.other}) async {
    if (failResume) throw StateError('the pendant did not answer');
    resumes++;
    isPaused = false;
  }

  @override
  bool suppressShortCaptureNotice = false;
  @override
  Future<void> suspendBatchModeForOnboarding() async {}
  @override
  Future<void> restoreBatchModeAfterOnboarding() async {}

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Conversations extends ChangeNotifier implements ConversationProvider {
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Usage extends ChangeNotifier implements UsageProvider {
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

Future<void> _settle(WidgetTester tester) async {
  for (var i = 0; i < 12; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

/// One launch of the flow; what an earlier launch stored stays.
Future<_Devices> _open(
  WidgetTester tester, {
  Future<void> Function()? afterPairing,
  VoidCallback? onComplete,
  _Capture? capture,
}) async {
  // The rows are laid out in the test font, whose glyphs are wider than the app's.
  tester.view.physicalSize = const Size(800 * 3, 1000 * 3);
  tester.view.devicePixelRatio = 3;
  addTearDown(tester.view.reset);
  final devices = _Devices();
  await tester.pumpWidget(MultiProvider(
    key: UniqueKey(),
    providers: [
      ChangeNotifierProvider<DeviceProvider>.value(value: devices),
      ChangeNotifierProvider<OnboardingProvider>(create: (_) => _Pairing()),
      ChangeNotifierProvider<CaptureProvider>(create: (_) => capture ?? _Capture()),
      ChangeNotifierProvider<ConversationProvider>(create: (_) => _Conversations()),
      ChangeNotifierProvider<HomeProvider>(create: (_) => HomeProvider()),
      ChangeNotifierProvider<UsageProvider>(create: (_) => _Usage()),
    ],
    child: MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: const [Locale('en')],
      home: DeviceGateFlow(
        onComplete: ({required bool paywallShown}) async {
          onComplete?.call();
          return true;
        },
        onUseDifferentAccount: () async {},
        onAlreadyFinished: () {},
        afterPairing: afterPairing,
        readStanding: () async => DeviceGateStanding.newcomer,
      ),
    ),
  ));
  await _settle(tester);
  return devices;
}

/// The reader finishes (or closes) the training, which is stored either way.
Future<void> _leaveTraining(WidgetTester tester) async {
  SharedPreferencesUtil().deviceOnboardingCompleted = true;
  Navigator.of(tester.element(find.byType(InteractiveDeviceOnboardingWrapper))).pop();
  await _settle(tester);
}

/// What a connect leaves on the phone: the Omi, and which account connected it here.
Future<void> _connectedHere({String by = _uid}) async {
  SharedPreferencesUtil().btDevice = BtDevice(id: 'omi-1', name: 'Omi', type: DeviceType.omi, rssi: -40);
  await SharedPreferencesUtil().saveStringList('pairedDeviceIds:$by', ['omi-1']);
}

/// Whether the system lets Omi notify and read the location.
void _allowed(bool allowed) {
  const channel = MethodChannel('flutter.baseflow.com/permissions/methods');
  TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
    channel,
    (call) async => switch (call.method) {
      'checkServiceStatus' => 1,
      'checkPermissionStatus' => allowed ? 1 : 0,
      _ => null,
    },
  );
}

/// Finishes the step on screen the way its own button does, without what it saves or asks.
Future<void> _finish(WidgetTester tester) async {
  T? on<T extends Widget>() => tester.widgetList<T>(find.byType(T)).firstOrNull;
  if (on<PrimaryLanguageWidget>() case final step?) {
    step.goNext();
  } else if (on<FirstMemoryStep>() case final step?) {
    step.onDone(made: true);
  } else if (on<NameWidget>() case final step?) {
    step.goNext();
  } else if (on<AboutYouStep>() case final step?) {
    step.goNext();
  } else if (on<FoundOmiWidget>() case final step?) {
    step.goNext();
  } else {
    on<AiToolsStep>()!.goNext();
  }
  await _settle(tester);
}

Future<void> _systemBack(WidgetTester tester) async {
  await tester.binding.handlePopRoute();
  await _settle(tester);
}

String get _saved => SharedPreferencesUtil().getString(_resume);
Future<void> _save(DeviceGateFlowStep step) => SharedPreferencesUtil().saveString(_resume, step.name);

final _back = find.byKey(const Key('onboarding_back'));
final _training = find.byType(InteractiveDeviceOnboardingWrapper);
final _connect = find.byType(DeviceGateStep);
bool _mayLeave(WidgetTester tester) => tester.widget<DeviceGateStep>(_connect).mayLeave;

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = _uid;
    RetentionTuning.resetForTesting();
    RetentionTuning.apply({'onboarding_connect_first': 100});
    _allowed(true);
  });
  tearDown(RetentionTuning.resetForTesting);

  /// The payload that also leaves [steps] out.
  void skip(List<String> steps) => RetentionTuning.apply({'onboarding_connect_first': 100, 'onboarding_skip': steps});

  testWidgets('the whole run: every step once, in order, each stored for a relaunch', (tester) async {
    var finished = 0;
    final devices = await _open(tester, onComplete: () => finished++);
    expect(find.byType(FreshPermissionsStep), findsNothing, reason: 'both are allowed');
    expect(find.byType(PrimaryLanguageWidget), findsOneWidget);
    expect(_saved, 'language');

    await _finish(tester);
    expect(_connect, findsOneWidget);
    expect(_mayLeave(tester), isFalse);
    expect(_saved, 'connect');

    devices.connect();
    await _settle(tester);
    expect(_training, findsOneWidget, reason: 'the moment the Omi connects');
    expect(_saved, 'training');

    await _leaveTraining(tester);
    expect(_training, findsNothing);
    for (final (page, saved) in [
      (FirstMemoryStep, 'firstMemory'),
      (NameWidget, 'name'),
      (AboutYouStep, 'about'),
      (FoundOmiWidget, 'foundOmi'),
      (AiToolsStep, 'aiTools'),
    ]) {
      expect(find.byType(page), findsOneWidget);
      expect(_saved, saved);
      expect(finished, 0);
      await _finish(tester);
    }
    expect(finished, 1);
    expect(_saved, isEmpty, reason: 'finished: nothing to come back to');
  });

  testWidgets('permissions come first; a refusal says so once and does not hold the reader', (tester) async {
    _allowed(false);
    await _open(tester);
    expect(find.byType(FreshPermissionsStep), findsOneWidget);
    expect(_back, findsNothing);
    await tester.tap(find.byKey(const Key('onboarding_permissions_continue')));
    await _settle(tester);
    expect(find.byKey(const Key('onboarding_permissions_off')), findsOneWidget);
    await tester.tap(find.byKey(const Key('onboarding_permissions_without')));
    await _settle(tester);
    expect(find.byType(PrimaryLanguageWidget), findsOneWidget);
  });

  group('Back', () {
    Future<void> tapBack(WidgetTester tester) async {
      await tester.tap(_back);
      await _settle(tester);
    }

    testWidgets('before Connect leads through every step, also one with nothing left to ask', (tester) async {
      await _open(tester);
      await _finish(tester);
      expect(_connect, findsOneWidget);
      await tapBack(tester);
      expect(find.byType(PrimaryLanguageWidget), findsOneWidget);
      await _systemBack(tester);
      expect(find.byType(FreshPermissionsStep), findsOneWidget, reason: 'it stays, although both are allowed');
      expect(_back, findsNothing);
      await _systemBack(tester);
      expect(find.byType(FreshPermissionsStep), findsOneWidget);
      await tester.tap(find.byKey(const Key('onboarding_permissions_continue')));
      await _settle(tester);
      expect(find.byType(PrimaryLanguageWidget), findsOneWidget);
    });

    testWidgets('after Connect never leads back into it, the training or the first recording', (tester) async {
      SharedPreferencesUtil().deviceOnboardingCompleted = true;
      final devices = await _open(tester);
      await _finish(tester);
      devices.connect();
      await _settle(tester);
      expect(find.byType(FirstMemoryStep), findsOneWidget);
      expect(_back, findsNothing);
      await _systemBack(tester);
      expect(find.byType(FirstMemoryStep), findsOneWidget);

      await _finish(tester);
      expect(find.byType(NameWidget), findsOneWidget);
      expect(_back, findsNothing);
      await _systemBack(tester);
      expect(find.byType(NameWidget), findsOneWidget);

      await _finish(tester);
      await _finish(tester);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      await tapBack(tester);
      expect(find.byType(AboutYouStep), findsOneWidget);
      await tapBack(tester);
      expect(find.byType(NameWidget), findsOneWidget);
    });

    testWidgets('goes past a step that is left out', (tester) async {
      SharedPreferencesUtil().givenName = 'Sam';
      skip(['found_omi']);
      await _save(DeviceGateFlowStep.aiTools);
      await _open(tester);
      await tapBack(tester);
      expect(find.byType(AboutYouStep), findsOneWidget);
      expect(_back, findsNothing, reason: 'the name came from sign-in');
    });
  });

  group('a relaunch', () {
    testWidgets('killed in the training: it waits for the pendant and opens the training again', (tester) async {
      await _save(DeviceGateFlowStep.connect);
      final devices = await _open(tester);
      devices.connect();
      await _settle(tester);
      expect(_training, findsOneWidget);

      final again = await _open(tester);
      expect(_training, findsNothing);
      // They were let in already, so a pendant out of reach does not hold them.
      expect(_mayLeave(tester), isTrue);
      expect(_back, findsNothing);
      again.connect();
      await _settle(tester);
      expect(_training, findsOneWidget);
      await _leaveTraining(tester);
      expect(find.byType(FirstMemoryStep), findsOneWidget);
    });

    testWidgets('left the training with the Omi off: the first recording waits for it, or Not Now', (tester) async {
      for (final comesBack in [true, false]) {
        SharedPreferencesUtil().deviceOnboardingCompleted = false;
        await _save(DeviceGateFlowStep.training); // and once more from the waiting screen itself
        final devices = await _open(tester);
        devices.connect();
        await _settle(tester);
        expect(_training, findsOneWidget);
        devices.drop();
        await _leaveTraining(tester);
        expect(_connect, findsOneWidget);
        expect(find.byType(NameWidget), findsNothing);
        expect(_mayLeave(tester), isTrue);
        if (comesBack) {
          devices.connect();
        } else {
          await tester.tap(find.byKey(const Key('pairing_wake_exit')));
        }
        await _settle(tester);
        expect(_training, findsNothing);
        expect(find.byType(comesBack ? FirstMemoryStep : NameWidget), findsOneWidget);
      }
    });

    testWidgets('killed in the training, then Not Now: on to the name without the pendant', (tester) async {
      await _save(DeviceGateFlowStep.training);
      await _open(tester);
      await tester.tap(find.byKey(const Key('pairing_wake_exit')));
      await _settle(tester);
      expect(_training, findsNothing);
      expect(find.byType(NameWidget), findsOneWidget);
    });

    testWidgets('brings back the Omi connected before: the training and the first conversation need it',
        (tester) async {
      await _connectedHere();
      for (final step in [DeviceGateFlowStep.training, DeviceGateFlowStep.name, DeviceGateFlowStep.language]) {
        await _save(step);
        final devices = await _open(tester);
        expect(devices.reconnects, [('Onboarding', true)], reason: step.name);
      }
    });

    testWidgets('leaves alone an Omi that another account connected on this phone', (tester) async {
      await _connectedHere(by: 'someone-else');
      await _save(DeviceGateFlowStep.connect);
      expect((await _open(tester)).reconnects, isEmpty);
      expect(_mayLeave(tester), isFalse);
    });

    testWidgets('never holds a reader at Connect for an Omi they connected here before', (tester) async {
      await _connectedHere();
      await _save(DeviceGateFlowStep.connect); // killed before the next step was stored
      await _open(tester);
      expect(_mayLeave(tester), isTrue);
    });

    testWidgets('of the first recording waits for the Omi at Connect, then opens the recording', (tester) async {
      await _connectedHere();
      SharedPreferencesUtil().deviceOnboardingCompleted = true;
      await _save(DeviceGateFlowStep.firstMemory);
      final devices = await _open(tester);
      expect(_connect, findsOneWidget);
      expect(_mayLeave(tester), isTrue);
      expect(_saved, 'firstMemory', reason: 'another kill comes back to the same place');
      devices.connect();
      await _settle(tester);
      expect(find.byType(FirstMemoryStep), findsOneWidget);
    });

    testWidgets('of the first recording goes past it when the payload leaves it out', (tester) async {
      await _connectedHere();
      skip(['first_memory']);
      await _save(DeviceGateFlowStep.firstMemory);
      await _open(tester);
      expect(find.byType(NameWidget), findsOneWidget);
      expect(_saved, 'name');
    });

    test('past Connect is one saved at the training or later', () async {
      expect(DeviceGateFlow.resumesPastConnect(_uid), isFalse);
      for (final step in DeviceGateFlowStep.values) {
        await _save(step);
        expect(DeviceGateFlow.savedStep(_uid), step);
        expect(DeviceGateFlow.resumesPastConnect(_uid), step.index >= DeviceGateFlowStep.training.index,
            reason: step.name);
      }
      await SharedPreferencesUtil().saveString(_resume, 'a step of another build');
      expect(DeviceGateFlow.savedStep(_uid), isNull);
    });
  });

  testWidgets('a new run has nothing to bring back, and does not search by itself', (tester) async {
    expect((await _open(tester)).reconnects, isEmpty);
  });

  group('between Connect and the next step', () {
    Future<_Devices> atConnect(WidgetTester tester, {Future<void> Function()? afterPairing}) async {
      await _save(DeviceGateFlowStep.connect);
      return _open(tester, afterPairing: afterPairing);
    }

    testWidgets('an Omi connected here records, whatever pause the phone still held', (tester) async {
      await _save(DeviceGateFlowStep.connect);
      final capture = _Capture()..isPaused = true;
      final devices = await _open(tester, capture: capture);
      expect(capture.isPaused, isTrue, reason: 'nothing connected yet');
      devices.connect();
      await _settle(tester);
      expect(_training, findsOneWidget);
      expect(capture.isPaused, isFalse);
      expect(capture.resumes, 1);
    });

    testWidgets('a pause that cannot be lifted says so and can be tried again', (tester) async {
      await _save(DeviceGateFlowStep.connect);
      final capture = _Capture()
        ..isPaused = true
        ..failResume = true;
      final devices = await _open(tester, capture: capture);
      devices.connect();
      await _settle(tester);
      expect(_training, findsOneWidget);
      expect(capture.isPaused, isTrue);
      capture.failResume = false;
      await tester.tap(find.text('Try Again'));
      await _settle(tester);
      expect(capture.isPaused, isFalse);
    });

    testWidgets('a pause made after Connect stays when the Omi comes back', (tester) async {
      await _connectedHere();
      await _save(DeviceGateFlowStep.training);
      final capture = _Capture()..isPaused = true;
      final devices = await _open(tester, capture: capture);
      devices.connect();
      await _settle(tester);
      expect(_training, findsOneWidget);
      expect(capture.resumes, 0);
    });

    testWidgets('an offer comes first, then the training', (tester) async {
      final offer = Completer<void>();
      final devices = await atConnect(tester, afterPairing: () => offer.future);
      devices.connect();
      await _settle(tester);
      expect(_training, findsNothing);
      expect(_saved, 'training');
      offer.complete();
      await _settle(tester);
      expect(_training, findsOneWidget);
    });

    testWidgets('no training and no recording for a pendant that dropped while the offer was open', (tester) async {
      final offer = Completer<void>();
      final devices = await atConnect(tester, afterPairing: () => offer.future);
      devices.connect();
      await _settle(tester);
      devices.drop();
      offer.complete();
      await _settle(tester);
      expect(_training, findsNothing);
      expect(find.byType(NameWidget), findsOneWidget);
    });

    for (final (reason, prepare, name, type) in [
      (
        'when it was done before',
        () => SharedPreferencesUtil().deviceOnboardingCompleted = true,
        'Omi',
        DeviceType.omi,
      ),
      ('for a device without the button', () {}, 'Plaud', DeviceType.plaud),
      (
        'for an Apple Watch',
        () => AppleWatchFlutterBridge.recording.value = WatchRecording.started,
        'Apple Watch',
        DeviceType.appleWatch,
      ),
      ('while the tuning payload leaves it out', () => skip(['device_tutorial']), 'Omi', DeviceType.omi),
    ]) {
      testWidgets('no training $reason: straight to the first conversation', (tester) async {
        prepare();
        final devices = await atConnect(tester);
        devices.connect(name: name, type: type);
        await _settle(tester);
        expect(_training, findsNothing);
        expect(find.byType(FirstMemoryStep), findsOneWidget);
      });
    }

    testWidgets('the kill switch lets a reader held there on without an Omi', (tester) async {
      await atConnect(tester);
      RetentionTuning.apply({'onboarding_connect_first': 0});
      await _settle(tester);
      await tester.tap(find.byKey(const Key('pairing_wake_exit')));
      await _settle(tester);
      expect(find.byType(NameWidget), findsOneWidget);
      expect(_saved, 'name');
    });
  });

  testWidgets('a name from sign-in is not asked again', (tester) async {
    SharedPreferencesUtil().givenName = 'Sam';
    SharedPreferencesUtil().deviceOnboardingCompleted = true;
    await _save(DeviceGateFlowStep.connect);
    final devices = await _open(tester);
    devices.connect();
    await _settle(tester);
    await _finish(tester);
    expect(find.byType(AboutYouStep), findsOneWidget);
  });

  group('a step the tuning payload leaves out', () {
    Future<void> openAt(WidgetTester tester, DeviceGateFlowStep step, List<String> left,
        {VoidCallback? onComplete}) async {
      skip(left);
      await _save(step);
      await _open(tester, onComplete: onComplete);
    }

    testWidgets('gives way to the next one', (tester) async {
      await openAt(tester, DeviceGateFlowStep.name, ['about']);
      await _finish(tester);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      await openAt(tester, DeviceGateFlowStep.about, ['about', 'found_omi']);
      expect(find.byType(AiToolsStep), findsOneWidget);
      expect(_saved, 'aiTools');
    });

    testWidgets('as the last one: the step before it finishes onboarding', (tester) async {
      var finished = 0;
      await openAt(tester, DeviceGateFlowStep.foundOmi, ['ai_tools'], onComplete: () => finished++);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      await _finish(tester);
      expect(find.byType(AiToolsStep), findsNothing);
      expect(finished, 1);
      expect(_saved, isEmpty);
    });

    testWidgets('while the reader was on it, the last: it stays, so onboarding ends on a tap', (tester) async {
      var finished = 0;
      await openAt(tester, DeviceGateFlowStep.aiTools, ['found_omi', 'ai_tools'], onComplete: () => finished++);
      expect(find.byType(AiToolsStep), findsOneWidget);
      expect(finished, 0);
      await tester.tap(find.byKey(const Key('ai_tools_none')));
      await _settle(tester);
      expect(finished, 1);
    });

    testWidgets('never a permission, the language, Connect or the name, whatever it lists', (tester) async {
      _allowed(false);
      for (final (step, page) in [
        (DeviceGateFlowStep.permissions, FreshPermissionsStep),
        (DeviceGateFlowStep.language, PrimaryLanguageWidget),
        (DeviceGateFlowStep.connect, DeviceGateStep),
        (DeviceGateFlowStep.name, NameWidget),
      ]) {
        await openAt(tester, step, RetentionList.onboardingSkip.allowed);
        expect(find.byType(page), findsOneWidget, reason: '$page');
      }
    });
  });
}
