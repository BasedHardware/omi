import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/services/auth/auth_token_result.dart' show AuthSessionSnapshot;
import 'package:omi/backend/schema/gen/flags_wire.g.dart' show GeneratedClientFlag;
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/onboarding/first_memory/first_memory_step.dart';
import 'package:omi/pages/onboarding/found_omi/found_omi_widget.dart';
import 'package:omi/pages/onboarding/guided_first_memory/guided_first_memory_events.dart';
import 'package:omi/pages/onboarding/guided_first_memory/guided_first_memory_step.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_onboarding_flow.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/memories_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/experiments/guided_first_memory_gate.dart';
import 'package:omi/services/services.dart';
import 'package:omi/utils/enums.dart';

// Where the guided first memory sits in the native onboarding flow: in place of today's
// first-memory step, only with its flag on and a pendant connected, decided once as the step opens.

const _uid = 'reader';
const _firstMemoryStep = 5;

/// A connected Omi streams, with nothing said yet.
class _IdleCapture extends ChangeNotifier implements CaptureProvider {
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

/// Keeps the experiment exposures the flow reports.
class _Events extends GuidedFirstMemoryEvents {
  final exposures = <bool>[];

  @override
  void exposure({required bool guided}) => exposures.add(guided);
}

class _OfflineHomeProvider extends HomeProvider {
  @override
  Future setupHasSpeakerProfile() async {}
}

class _NoConversations extends ChangeNotifier implements ConversationProvider {
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// Opens the flow at the first-memory step. [relaunch] keeps what is on disk, as when the app is
/// killed mid-step and opened again (the flag is unknown again until it is asked).
Future<void> _openFirstMemory(WidgetTester tester,
    {required bool flag, required bool pendant, bool relaunch = false, bool inTest = true}) async {
  // Wide, as Omi's own flow tests use: today's step's labels overflow a phone width in the test font.
  tester.view.physicalSize = const Size(2400, 2556);
  tester.view.devicePixelRatio = 3;
  addTearDown(tester.view.reset);
  if (relaunch) {
    final prefs = await SharedPreferences.getInstance();
    SharedPreferences.setMockInitialValues({for (final key in prefs.getKeys()) key: prefs.get(key)!});
    await SharedPreferencesUtil.init();
  } else {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = _uid;
    SharedPreferencesUtil().givenName = 'Sam';
    await SharedPreferencesUtil().saveInt('onboarding/pocket/v3/resumeStep/$_uid', _firstMemoryStep);
  }
  GuidedFirstMemoryGate.debugSetFlag(flag, inTest: inTest);
  addTearDown(GuidedFirstMemoryGate.debugReset);
  final devices = DeviceProvider();
  if (pendant) {
    devices.connectedDevice = BtDevice(id: 'omi-1', name: 'Omi', type: DeviceType.omi, rssi: -40);
    devices.setIsConnected(true);
  }
  final memories = MemoriesProvider();
  addTearDown(memories.dispose);
  await tester.pumpWidget(MultiProvider(
    providers: [
      ChangeNotifierProvider<DeviceProvider>.value(value: devices),
      ChangeNotifierProvider<CaptureProvider>(create: (_) => _IdleCapture()),
      ChangeNotifierProvider<ConversationProvider>(create: (_) => _NoConversations()),
      ChangeNotifierProvider<MemoriesProvider>.value(value: memories),
      ChangeNotifierProvider<HomeProvider>(create: (_) => _OfflineHomeProvider()),
      ChangeNotifierProvider<OnboardingProvider>(create: (_) => OnboardingProvider()),
    ],
    child: MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: PocketOnboardingFlow(onComplete: ({required bool paywallShown}) async => true),
    ),
  ));
  for (var i = 0; i < 5; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

Future<void> _close(WidgetTester tester) async {
  await tester.pumpWidget(const SizedBox.shrink());
  await tester.pump();
}

void main() {
  setUpAll(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    try {
      await ServiceManager.init();
    } catch (_) {
      // No connectivity plugin in tests; the services the pairing page reads are created first.
    }
  });

  /// Opens the flow fresh, at [resumeStep] when given, with a flag request that counts its asks.
  Future<int Function()> openCountingAsks(WidgetTester tester, {int? resumeStep}) async {
    tester.view.physicalSize = const Size(2400, 2556);
    tester.view.devicePixelRatio = 3;
    addTearDown(tester.view.reset);
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = _uid;
    SharedPreferencesUtil().givenName = 'Sam';
    if (resumeStep != null) {
      await SharedPreferencesUtil().saveInt('onboarding/pocket/v3/resumeStep/$_uid', resumeStep);
    }
    var asks = 0;
    const session = AuthSessionSnapshot(ownerUid: _uid, generation: 1);
    GuidedFirstMemoryGate.debugConfigure(
      session: () => session,
      isCurrent: (s) => s.ownerUid == session.ownerUid && s.generation == session.generation,
      fetch: () async {
        asks++;
        return const ApiSuccess([GeneratedClientFlag(key: GuidedFirstMemoryGate.enabledFlag, enabled: true)]);
      },
      sessionChanges: () => const Stream<int>.empty(),
    );
    addTearDown(GuidedFirstMemoryGate.debugReset);
    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider<DeviceProvider>(create: (_) => DeviceProvider()),
        ChangeNotifierProvider<CaptureProvider>(create: (_) => _IdleCapture()),
        ChangeNotifierProvider<ConversationProvider>(create: (_) => _NoConversations()),
        ChangeNotifierProvider<HomeProvider>(create: (_) => _OfflineHomeProvider()),
        ChangeNotifierProvider<OnboardingProvider>(create: (_) => OnboardingProvider()),
      ],
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: PocketOnboardingFlow(onComplete: ({required bool paywallShown}) async => true),
      ),
    ));
    await tester.pump();
    return () => asks;
  }

  testWidgets('the flag is asked for as the flow opens, before pairing', (tester) async {
    // With a pendant already connected the pairing page closes at once; an ask made only there
    // came back after the first-memory step had opened, so the reader got today's step.
    final asks = await openCountingAsks(tester);
    expect(asks(), 1);
    expect(GuidedFirstMemoryGate.enabled, isTrue);
    await _close(tester);
  });

  testWidgets('a run already past the first-memory step does not ask for the flag', (tester) async {
    final asks = await openCountingAsks(tester, resumeStep: 6);
    expect(asks(), 0);
    await _close(tester);
  });

  testWidgets('flag off (the default): today’s first-memory step, unchanged', (tester) async {
    await _openFirstMemory(tester, flag: false, pendant: true);
    expect(find.byType(FirstMemoryStep), findsOneWidget);
    expect(find.byType(GuidedFirstMemoryStep), findsNothing);
    await _close(tester);
  });

  testWidgets('flag on with a pendant: the guided step in its place', (tester) async {
    await _openFirstMemory(tester, flag: true, pendant: true);
    expect(find.byType(GuidedFirstMemoryStep), findsOneWidget);
    expect(find.byType(FirstMemoryStep), findsNothing);
    await _close(tester);
  });

  testWidgets('flag on without a pendant: never the guided step (the flow goes past, as today)', (tester) async {
    await _openFirstMemory(tester, flag: true, pendant: false);
    expect(find.byType(GuidedFirstMemoryStep), findsNothing);
    expect(find.byType(FoundOmiWidget), findsOneWidget);
    await _close(tester);
  });

  testWidgets('a flag answer that lands while the step is open never swaps it', (tester) async {
    await _openFirstMemory(tester, flag: true, pendant: true);
    GuidedFirstMemoryGate.debugSetFlag(false);
    await tester.pump();
    expect(find.byType(GuidedFirstMemoryStep), findsOneWidget);
    await _close(tester);
  });

  testWidgets('killed mid-step: the relaunch shows the guided step again, before the flag is known', (tester) async {
    await _openFirstMemory(tester, flag: true, pendant: true);
    expect(find.byType(GuidedFirstMemoryStep), findsOneWidget);
    await _close(tester);
    await _openFirstMemory(tester, flag: false, pendant: true, relaunch: true);
    expect(find.byType(GuidedFirstMemoryStep), findsOneWidget);
    await _close(tester);
  });

  testWidgets('killed mid-step on today’s step: a flag that turns on later never swaps it', (tester) async {
    await _openFirstMemory(tester, flag: false, pendant: true);
    expect(find.byType(FirstMemoryStep), findsOneWidget);
    await _close(tester);
    await _openFirstMemory(tester, flag: true, pendant: true, relaunch: true);
    expect(find.byType(FirstMemoryStep), findsOneWidget);
    expect(find.byType(GuidedFirstMemoryStep), findsNothing);
    await _close(tester);
  });

  testWidgets('a saved guided choice still needs a pendant: without one the flow goes past', (tester) async {
    await _openFirstMemory(tester, flag: true, pendant: true);
    await _close(tester);
    await _openFirstMemory(tester, flag: true, pendant: false, relaunch: true);
    expect(find.byType(GuidedFirstMemoryStep), findsNothing);
    expect(find.byType(FoundOmiWidget), findsOneWidget);
    await _close(tester);
  });

  testWidgets('system Back inside the guided step goes back one question, and stays in the step', (tester) async {
    await _openFirstMemory(tester, flag: true, pendant: true);
    Future<void> settle() async {
      for (var i = 0; i < 5; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }
    }

    await tester.tap(find.byKey(const Key('guided_first_memory_start')));
    await settle();
    await tester.tap(find.byKey(const Key('guided_first_memory_skip')));
    await settle();
    final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    expect(find.text(l10n.guidedFirstMemoryHelpQuestion), findsWidgets);
    await tester.binding.handlePopRoute();
    await settle();
    expect(find.byType(GuidedFirstMemoryStep), findsOneWidget);
    expect(find.text(l10n.guidedFirstMemoryNameQuestion), findsWidgets);
    await _close(tester);
  });

  group('who saw the test (exposure)', () {
    late _Events events;
    setUp(() {
      events = _Events();
      GuidedFirstMemoryEvents.debugUse(events);
    });
    tearDown(() => GuidedFirstMemoryEvents.debugUse(null));

    testWidgets('guided group: one exposure when the step first opens, not again after a relaunch', (tester) async {
      await _openFirstMemory(tester, flag: true, pendant: true);
      expect(events.exposures, [true]);
      await _close(tester);
      await _openFirstMemory(tester, flag: true, pendant: true, relaunch: true);
      expect(events.exposures, [true]);
      await _close(tester);
    });

    testWidgets('control group: the rule reaches the reader with off, counted as control', (tester) async {
      await _openFirstMemory(tester, flag: false, pendant: true);
      expect(events.exposures, [false]);
      await _close(tester);
    });

    testWidgets('no rule, or no answer yet: not counted (not the control group)', (tester) async {
      await _openFirstMemory(tester, flag: false, pendant: true, inTest: false);
      expect(events.exposures, isEmpty);
      await _close(tester);
    });

    testWidgets('no pendant: not counted', (tester) async {
      await _openFirstMemory(tester, flag: true, pendant: false);
      expect(events.exposures, isEmpty);
      await _close(tester);
    });
  });
}
