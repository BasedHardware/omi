// The order of the first-run steps around the pendant: Connect, then its button training at once, then
// everything else; and where a relaunch in between comes back to. The sign-up paywall before it is in
// onboarding_signup_order_parity_test.dart.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/onboarding/ai_tools/ai_tools_step.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_state.dart';
import 'package:omi/pages/onboarding/first_memory/first_memory_step.dart';
import 'package:omi/pages/onboarding/found_omi/found_omi_widget.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/interactive_device_onboarding_wrapper.dart';
import 'package:omi/pages/onboarding/name/name_widget.dart';
import 'package:omi/pages/onboarding/primary_language/primary_language_widget.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_onboarding_flow.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_pairing_step.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/utils/enums.dart';

const _uid = 'order-uid';
const _resume = 'onboarding/pocket/v4/resumeStep/$_uid';
const _trainingStep = 9;
const _nameStep = 7;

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
  String? connectingToDeviceId;
  @override
  bool get isSettlingConnection => false;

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
  bool get isPaused => false;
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
  double width = 393,
}) async {
  tester.view.physicalSize = Size(width * 3, 852 * 3);
  tester.view.devicePixelRatio = 3;
  addTearDown(tester.view.reset);
  final devices = _Devices();
  await tester.pumpWidget(MultiProvider(
    key: UniqueKey(),
    providers: [
      ChangeNotifierProvider<DeviceProvider>.value(value: devices),
      ChangeNotifierProvider<OnboardingProvider>(create: (_) => _Pairing()),
      ChangeNotifierProvider<CaptureProvider>(create: (_) => _Capture()),
      ChangeNotifierProvider<ConversationProvider>(create: (_) => _Conversations()),
      ChangeNotifierProvider<HomeProvider>(create: (_) => HomeProvider()),
      ChangeNotifierProvider<UsageProvider>(create: (_) => _Usage()),
    ],
    child: MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: const [Locale('en')],
      home: PocketOnboardingFlow(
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

int get _saved => SharedPreferencesUtil().getInt(_resume, defaultValue: -1);
Finder get _training => find.byType(InteractiveDeviceOnboardingWrapper);
Finder get _connect => find.byType(PocketPairingStep);

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = _uid;
    RetentionTuning.resetForTesting();
  });
  tearDown(RetentionTuning.resetForTesting);

  testWidgets('a new run opens on Connect, before the name and everything else', (tester) async {
    await _open(tester);
    expect(_connect, findsOneWidget);
    expect(tester.widget<PocketPairingStep>(_connect).mayLeave, isFalse);
    expect(find.byType(NameWidget), findsNothing);
  });

  testWidgets('the training opens the moment an Omi connects, and the name comes after it', (tester) async {
    final devices = await _open(tester);
    devices.connect();
    await _settle(tester);
    expect(_training, findsOneWidget);
    expect(find.byType(NameWidget), findsNothing);
    expect(_saved, _trainingStep);

    await _leaveTraining(tester);
    expect(_training, findsNothing);
    expect(_connect, findsNothing);
    expect(find.byType(NameWidget), findsOneWidget);
    expect(_saved, _nameStep);
  });

  testWidgets('killed in the training: the next launch waits for the pendant and opens the training again',
      (tester) async {
    final devices = await _open(tester);
    devices.connect();
    await _settle(tester);
    expect(_training, findsOneWidget);

    final again = await _open(tester);
    expect(_training, findsNothing);
    // They were let in already, so a pendant out of reach does not hold them.
    expect(tester.widget<PocketPairingStep>(_connect).mayLeave, isTrue);
    again.connect();
    await _settle(tester);
    expect(_training, findsOneWidget);
    await _leaveTraining(tester);
    expect(find.byType(NameWidget), findsOneWidget);
  });

  group('a relaunch in the middle', () {
    const language = 3;
    testWidgets('brings back the Omi connected before: the training and the first conversation need it',
        (tester) async {
      await _connectedHere();
      for (final step in [_trainingStep, _nameStep, language]) {
        await SharedPreferencesUtil().saveInt(_resume, step);
        final devices = await _open(tester);
        expect(devices.reconnects, [('Onboarding', true)], reason: '$step');
      }
    });

    testWidgets('leaves alone an Omi that another account connected on this phone', (tester) async {
      await _connectedHere(by: 'someone-else');
      expect((await _open(tester)).reconnects, isEmpty);
      expect(tester.widget<PocketPairingStep>(_connect).mayLeave, isFalse);
    });

    testWidgets('never holds a reader at Connect for an Omi they connected here before', (tester) async {
      // Killed before the step was stored, or saved by a build with the older order.
      await _connectedHere();
      final devices = await _open(tester);
      expect(tester.widget<PocketPairingStep>(_connect).mayLeave, isTrue);
      expect(devices.reconnects, [('Onboarding', true)]);
    });

    group('of the first recording', () {
      const firstRecording = 5;
      Future<void> chooseLanguage(WidgetTester tester) async {
        tester.widget<PrimaryLanguageWidget>(find.byType(PrimaryLanguageWidget)).goNext();
        await _settle(tester);
      }

      testWidgets('waits for the Omi on the language, then opens the recording', (tester) async {
        await _connectedHere();
        await SharedPreferencesUtil().saveInt(_resume, firstRecording);
        // The recording's rows are laid out in the test font, whose glyphs are wider than the app's.
        final devices = await _open(tester, width: 800);
        expect(find.byType(PrimaryLanguageWidget), findsOneWidget);
        expect(_saved, firstRecording, reason: 'another kill comes back to the same place');
        devices.connect();
        await chooseLanguage(tester);
        expect(find.byType(FirstMemoryStep), findsOneWidget);
      });

      testWidgets('goes past it when the payload leaves it out', (tester) async {
        await _connectedHere();
        RetentionTuning.apply({
          'onboarding_skip': ['first_memory']
        });
        await SharedPreferencesUtil().saveInt(_resume, firstRecording);
        await _open(tester);
        expect(find.byType(PrimaryLanguageWidget), findsNothing);
        expect(find.byType(FirstMemoryStep), findsNothing);
        expect(_saved, isNot(firstRecording));
      });
    });
  });

  testWidgets('a new run has nothing to bring back, and does not search by itself', (tester) async {
    expect((await _open(tester)).reconnects, isEmpty);
  });

  testWidgets('killed in the training, then Not Now: on to the name without the pendant', (tester) async {
    final devices = await _open(tester);
    devices.connect();
    await _settle(tester);
    await _open(tester);
    await tester.tap(find.byKey(const Key('pairing_wake_exit')));
    await _settle(tester);
    expect(_training, findsNothing);
    expect(find.byType(NameWidget), findsOneWidget);
  });

  testWidgets('an offer after Connect comes first, then the training', (tester) async {
    final offer = Completer<void>();
    final devices = await _open(tester, afterPairing: () => offer.future);
    devices.connect();
    await _settle(tester);
    expect(_training, findsNothing);
    expect(_saved, _trainingStep);
    offer.complete();
    await _settle(tester);
    expect(_training, findsOneWidget);
  });

  testWidgets('no training for a pendant that dropped while the offer was open', (tester) async {
    final offer = Completer<void>();
    final devices = await _open(tester, afterPairing: () => offer.future);
    devices.connect();
    await _settle(tester);
    devices.drop();
    offer.complete();
    await _settle(tester);
    expect(_training, findsNothing);
    expect(find.byType(NameWidget), findsOneWidget);
  });

  group('no training', () {
    testWidgets('when it was done before', (tester) async {
      SharedPreferencesUtil().deviceOnboardingCompleted = true;
      final devices = await _open(tester);
      devices.connect();
      await _settle(tester);
      expect(_training, findsNothing);
      expect(find.byType(NameWidget), findsOneWidget);
    });

    testWidgets('for a device without the button', (tester) async {
      final devices = await _open(tester);
      devices.connect(name: 'Plaud', type: DeviceType.plaud);
      await _settle(tester);
      expect(_training, findsNothing);
      expect(find.byType(NameWidget), findsOneWidget);
    });

    testWidgets('while the tuning payload leaves it out', (tester) async {
      RetentionTuning.apply({
        'onboarding_skip': ['device_tutorial']
      });
      final devices = await _open(tester);
      devices.connect();
      await _settle(tester);
      expect(_training, findsNothing);
      expect(find.byType(NameWidget), findsOneWidget);
    });
  });

  testWidgets('a name from sign-in is not asked again: the language follows the training', (tester) async {
    SharedPreferencesUtil().givenName = 'Sam';
    SharedPreferencesUtil().deviceOnboardingCompleted = true;
    final devices = await _open(tester);
    devices.connect();
    await _settle(tester);
    expect(find.byType(PrimaryLanguageWidget), findsOneWidget);
    // Back has nothing before it to show, and Connect is not reopened.
    await tester.binding.handlePopRoute();
    await _settle(tester);
    expect(find.byType(PrimaryLanguageWidget), findsOneWidget);
    expect(_connect, findsNothing);
  });

  group('a step the tuning payload leaves out', () {
    const foundOmi = 6, agents = 8;

    Future<void> openAt(WidgetTester tester, int step, List<String> skip, {VoidCallback? onComplete}) async {
      RetentionTuning.apply({'onboarding_skip': skip});
      await SharedPreferencesUtil().saveInt(_resume, step);
      await _open(tester, onComplete: onComplete);
    }

    Future<void> tap(WidgetTester tester, String key) async {
      await tester.ensureVisible(find.byKey(Key(key)));
      await tester.tap(find.byKey(Key(key)));
      await _settle(tester);
    }

    testWidgets('gives way to the next one', (tester) async {
      await openAt(tester, foundOmi, ['found_omi']);
      expect(find.byType(AiToolsStep), findsOneWidget);
      expect(_saved, agents);
    });

    testWidgets('as the last one: the step before it finishes onboarding', (tester) async {
      var finished = 0;
      await openAt(tester, foundOmi, ['ai_tools'], onComplete: () => finished++);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      await tap(tester, 'found_omi_skip');
      expect(find.byType(AiToolsStep), findsNothing);
      expect(finished, 1);
      expect(_saved, -1, reason: 'finished: nothing to come back to');
    });

    testWidgets('while the reader was on it, the last: it stays, so onboarding ends on a tap', (tester) async {
      var finished = 0;
      await openAt(tester, agents, ['found_omi', 'ai_tools'], onComplete: () => finished++);
      expect(find.byType(AiToolsStep), findsOneWidget);
      expect(finished, 0);
      await tap(tester, 'ai_tools_skip');
      expect(finished, 1);
    });

    testWidgets('never Connect, the name or the language, whatever it lists', (tester) async {
      final everything = RetentionList.onboardingSkip.allowed;
      for (final (step, page) in [(4, PocketPairingStep), (_nameStep, NameWidget), (3, PrimaryLanguageWidget)]) {
        await openAt(tester, step, everything);
        expect(find.byType(page), findsOneWidget, reason: '$page');
      }
    });
  });

  test('a relaunch past Connect is one saved at the training or later', () async {
    expect(PocketOnboardingFlow.resumesPastPairing(_uid), isFalse);
    await SharedPreferencesUtil().saveInt(_resume, 4);
    expect(PocketOnboardingFlow.resumesPastPairing(_uid), isFalse);
    for (final step in [_trainingStep, _nameStep, 3, 5, 0, 1, 2, 6, 8]) {
      await SharedPreferencesUtil().saveInt(_resume, step);
      expect(PocketOnboardingFlow.resumesPastPairing(_uid), isTrue, reason: '$step');
    }
  });
}
