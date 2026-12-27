import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:permission_handler/permission_handler.dart' show PermissionStatus;
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/onboarding/first_memory/first_memory_step.dart';
import 'package:omi/pages/onboarding/found_omi/found_omi_widget.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_onboarding_flow.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_pairing_step.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/audio_sources/microphone_access.dart';
import 'package:omi/services/capture/capture_controller.dart' show PhoneMicDraft;
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/ui/omi_fresh.dart';
import 'package:omi/utils/enums.dart';

// First run with no Omi: a reader who taps Not Now on pairing is still offered the first-memory
// step, listening through the phone, whenever the capture layer says the phone may record. When it
// may not, the flow goes past the step as before; with an Omi connected nothing changes.

const _uid = 'u1';
const _firstMemoryStep = 5;
const _foundOmiStep = 6;
const _resume = 'onboarding/pocket/v3/resumeStep/$_uid';
const _bypassed = 'onboarding/pocket/v3/voiceStepBypassed/$_uid';

class _NoopBle implements CaptureBleListeners {
  @override
  void addBatchRecordingFinalizedListener(void Function(String) callback) {}
  @override
  void removeBatchRecordingFinalizedListener(void Function(String) callback) {}
}

class _WalService implements IWalService {
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// A capture provider that says whether the phone may record and logs every call that would change
/// capture. A phone start puts the capture in the phone-recording state, the way the real one does.
class _PhoneCapture extends CaptureProvider {
  _PhoneCapture({this.mayStart = true})
      : super(
          walService: _WalService(),
          connectivity: CaptureConnectivityBoundary(
              initiallyConnected: true, changes: const Stream.empty(), isConnected: () => true),
          bleListeners: _NoopBle(),
          inProgressConversationLoader: () async {},
          localSegmentStore: LocalSegmentStore.disabled(),
        );

  bool mayStart;
  void notifyStopped() => notifyListeners();

  /// What the phone start throws, when a test wants it to fail.
  Object? startError;

  /// Holds a phone start in flight until a test lets it finish.
  Completer<void>? startGate;
  final List<String> calls = [];
  bool phoneRecording = false;
  bool canSave = true;
  bool hasAudio = true;
  bool interruptOnStart = false;
  Completer<void>? saveGate;
  late VoidCallback interrupt;
  String activeSession = 'mic-1';

  @override
  bool ownsPhoneMicSession(String key) => phoneRecording && activeSession == key;

  @override
  bool get canStartPhoneMic => mayStart && !phoneRecording;

  @override
  Future<void> suspendBatchModeForOnboarding() async => calls.add('suspendBatch');

  @override
  Future<void> restoreBatchModeAfterOnboarding() async => calls.add('restoreBatch');

  @override
  Future<PhoneMicDraft> startPhoneDraft({
    required bool Function() admits,
    required void Function(double) onLevel,
    required VoidCallback onStopped,
  }) async {
    calls.add('startPhoneMic');
    await Future<void>.delayed(Duration.zero);
    await startGate?.future;
    if (!admits()) {
      calls.add('cancelStart');
      throw StateError('cancelled before native start');
    }
    final error = startError;
    if (error != null) throw error;
    phoneRecording = true;
    recordingState = RecordingState.record;
    final draft = _Draft(this, activeSession);
    interrupt = () {
      phoneRecording = false;
      onStopped();
    };
    if (interruptOnStart) interrupt();
    return draft;
  }
}

class _Draft implements PhoneMicDraft {
  _Draft(this.owner, this.key);
  final _PhoneCapture owner;
  final String key;
  bool stopped = false;
  bool resolved = false;

  @override
  Future<bool> pause() async {
    if (resolved) return false;
    if (!stopped) {
      stopped = true;
      owner.calls.add('pause');
      if (owner.ownsPhoneMicSession(key)) {
        owner.phoneRecording = false;
        owner.recordingState = RecordingState.stop;
        owner.notifyStopped();
      }
    }
    return owner.hasAudio;
  }

  @override
  Future<bool> save() async {
    if (!await pause()) return false;
    owner.calls.add('save');
    await owner.saveGate?.future;
    return resolved = owner.canSave;
  }

  @override
  Future<void> discard() async {
    if (resolved) return;
    await pause();
    owner.calls.add('discard');
    resolved = true;
  }
}

/// The phone's microphone permission as the system holds it: reading never asks, and only the
/// request prompt can change it. [asked] and [settingsOpened] say what the reader's taps reached.
class _SystemMicrophone {
  _SystemMicrophone({this.granted = false, this.grantsOnRequest = false, this.blocked = false});

  bool granted;
  bool blocked;
  final bool grantsOnRequest;
  int get status => granted ? 1 : (blocked ? 4 : 0);
  int asked = 0;
  int settingsOpened = 0;

  static const _channel = MethodChannel('flutter.baseflow.com/permissions/methods');

  void install() {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(_channel, (call) async {
      switch (call.method) {
        case 'checkPermissionStatus':
          return status;
        case 'requestPermissions':
          asked++;
          if (grantsOnRequest) granted = true;
          final permissions = (call.arguments as List).cast<int>();
          return {for (final permission in permissions) permission: status};
        case 'openAppSettings':
          settingsOpened++;
          return true;
      }
      return null;
    });
  }

  void remove() =>
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(_channel, null);
}

class _DeviceWithOmi extends DeviceProvider {
  _DeviceWithOmi() {
    isConnected = true;
    connectedDevice = BtDevice(
      name: 'Omi',
      id: 'omi-1',
      type: DeviceType.omi,
      rssi: 0,
      locator: DeviceLocator.bluetooth(deviceId: 'omi-1'),
    );
  }
}

class _OfflineHome extends HomeProvider {
  @override
  Future setupHasSpeakerProfile() async {}
}

class _Usage extends UsageProvider {
  _Usage() : super(subscriptionRequest: () async => null);
}

Future<void> _settle(WidgetTester tester, [int ticks = 10]) async {
  for (var i = 0; i < ticks; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

/// The flow on a first-run account that is about to open the first-memory step, as a relaunch there
/// (or leaving the pairing offer) would.
Future<void> _openFlow(
  WidgetTester tester, {
  required _PhoneCapture capture,
  DeviceProvider? device,
  int step = _firstMemoryStep,
  bool fresh = false,
}) async {
  tester.view.physicalSize = const Size(1179, 2556);
  tester.view.devicePixelRatio = 3;
  addTearDown(tester.view.reset);
  SharedPreferencesUtil().uid = _uid;
  await SharedPreferencesUtil().saveInt(_resume, step);
  final flow = PocketOnboardingFlow(onComplete: ({required bool paywallShown}) async => true);
  await tester.pumpWidget(MultiProvider(
    providers: [
      ChangeNotifierProvider<DeviceProvider>.value(value: device ?? DeviceProvider()),
      ChangeNotifierProvider<CaptureProvider>.value(value: capture),
      ChangeNotifierProvider<ConversationProvider>(create: (_) => ConversationProvider(isSignedIn: () => false)),
      ChangeNotifierProvider<HomeProvider>(create: (_) => _OfflineHome()),
      ChangeNotifierProvider<OnboardingProvider>(create: (_) => OnboardingProvider()),
      ChangeNotifierProvider<UsageProvider>(create: (_) => _Usage()),
    ],
    child: MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: fresh ? OmiFreshScope(child: flow) : flow,
    ),
  ));
  await _settle(tester);
}

Future<void> _tap(WidgetTester tester, String action) async {
  await tester.tap(find.byKey(Key('first_memory_$action')));
  await _settle(tester);
}

String get _allowKey => 'first_memory_allow_microphone';

void main() {
  late _SystemMicrophone microphone;

  setUpAll(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    try {
      await ServiceManager.init();
    } catch (_) {
      // No connectivity plugin in tests; the services the pairing page reads are created first.
    }
  });

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    microphone = _SystemMicrophone();
    microphone.install();
  });

  tearDown(() => microphone.remove());

  group('no Omi connected, the phone may record', () {
    testWidgets('the first-memory step explains the microphone without asking or recording', (tester) async {
      final capture = _PhoneCapture();
      await _openFlow(tester, capture: capture);

      final step = tester.widget<FirstMemoryStep>(find.byType(FirstMemoryStep));
      expect(step.deviceConnected, isFalse);
      expect(step.listensThroughPhone, isTrue);
      expect(find.byType(FoundOmiWidget), findsNothing);
      expect(SharedPreferencesUtil().getBool(_bypassed), isFalse);
      expect(SharedPreferencesUtil().getInt(_resume), _firstMemoryStep);

      // The reason is on screen, and the microphone was neither asked for nor started.
      final l10n = AppLocalizations.of(tester.element(find.byType(FirstMemoryStep)));
      expect(find.text(l10n.firstMemoryMicrophoneNeeded), findsOneWidget);
      expect(find.text(l10n.recordWithPhoneMicSubtitle), findsOneWidget);
      expect(find.byKey(Key(_allowKey)), findsOneWidget);
      expect(find.byKey(const Key('voice_profile_connect_device')), findsNothing);
      expect(microphone.asked, 0);
      expect(capture.calls, isNot(contains('startPhoneMic')));
    });

    testWidgets('Fresh explains the phone microphone, never a listening pendant', (tester) async {
      final capture = _PhoneCapture();
      await _openFlow(tester, capture: capture, fresh: true);
      final l10n = AppLocalizations.of(tester.element(find.byType(FirstMemoryStep)));
      expect(find.text(l10n.recordWithPhoneMicSubtitle), findsOneWidget);
      expect(find.text(l10n.firstMemoryFreeTalkDevice), findsNothing);
      expect(microphone.asked, 0);
      expect(capture.calls, isEmpty);
    });

    testWidgets('Allow asks once and requires a separate Start before recording', (tester) async {
      microphone = _SystemMicrophone(grantsOnRequest: true)..install();
      final capture = _PhoneCapture();
      await _openFlow(tester, capture: capture);
      await _tap(tester, 'allow_microphone');
      expect(microphone.asked, 1);
      expect(capture.calls, isEmpty);
      final l10n = AppLocalizations.of(tester.element(find.byType(FirstMemoryStep)));
      expect(find.text(l10n.firstMemoryPhoneReady), findsOneWidget);
      await _tap(tester, 'start');
      expect(capture.phoneRecording, isTrue);
      expect(find.text(l10n.firstMemoryListeningPhone), findsOneWidget);
      expect(find.text(l10n.firstMemoryTranscriptPlaceholder), findsNothing);
      expect(find.byKey(const Key('first_memory_voice_progress')), findsNothing);
      await _tap(tester, 'stop');
      expect(capture.phoneRecording, isFalse);
      expect(find.text(l10n.firstMemoryPhoneReview), findsOneWidget);
      expect(capture.calls, ['startPhoneMic', 'pause']);
      await _tap(tester, 'save');
      expect(capture.calls, ['startPhoneMic', 'pause', 'save']);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(SharedPreferencesUtil().getInt(_resume), _foundOmiStep);
    });

    for (final back in [false, true]) {
      testWidgets('an allowed microphone stays idle on entry and exit (back=$back)', (tester) async {
        microphone = _SystemMicrophone(granted: true)..install();
        final capture = _PhoneCapture();
        await _openFlow(tester, capture: capture, fresh: true);
        expect(microphone.asked, 0);
        expect(capture.calls, isEmpty);
        expect(find.byKey(const Key('first_memory_start')), findsOneWidget);
        expect(find.byKey(Key(_allowKey)), findsNothing);
        if (back) {
          await tester.binding.handlePopRoute();
          await _settle(tester);
        } else {
          await _tap(tester, 'skip');
        }
        expect(capture.calls, isEmpty);
        expect(find.byType(back ? PocketPairingStep : FoundOmiWidget), findsOneWidget);
      });
    }

    testWidgets('a soft denial does not open Settings automatically and still permits Skip', (tester) async {
      final capture = _PhoneCapture();
      await _openFlow(tester, capture: capture);
      await _tap(tester, 'allow_microphone');
      expect(microphone.asked, 1);
      expect(microphone.settingsOpened, 0);
      expect(find.byKey(Key(_allowKey)), findsOneWidget);
      await _tap(tester, 'skip');
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(capture.calls, isEmpty);
    });

    for (final blockedAtOpen in [true, false]) {
      testWidgets('a permanent denial offers Settings without another prompt (at open: $blockedAtOpen)',
          (tester) async {
        microphone = _SystemMicrophone(blocked: blockedAtOpen)..install();
        final capture = _PhoneCapture();
        await _openFlow(tester, capture: capture);
        final l10n = AppLocalizations.of(tester.element(find.byType(FirstMemoryStep)));
        if (!blockedAtOpen) {
          expect(find.text(l10n.firstMemoryAllowMicrophone), findsOneWidget);
          microphone.blocked = true;
          await tester.tap(find.byKey(Key(_allowKey)));
          await _settle(tester);
        }
        expect(find.text(l10n.micBlockedCannotRecord), findsOneWidget);
        expect(find.text(l10n.openSettings), findsOneWidget);
        expect(find.text(l10n.firstMemoryAllowMicrophone), findsNothing);
        expect(microphone.settingsOpened, 0);
        await tester.tap(find.byKey(Key(_allowKey)));
        await _settle(tester);
        expect(microphone.settingsOpened, 1);
        expect(microphone.asked, blockedAtOpen ? 0 : 1);
        expect(capture.phoneRecording, isFalse);
        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
        microphone.granted = true;
        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
        await _settle(tester);
        expect(capture.phoneRecording, isFalse, reason: 'returning from Settings must not start capture');
        expect(find.text(l10n.startRecording), findsOneWidget);
        await _tap(tester, 'start');
        expect(capture.phoneRecording, isTrue);
        expect(microphone.settingsOpened, 1);
        expect(microphone.asked, blockedAtOpen ? 0 : 1);
        await _tap(tester, 'skip');
        await _tap(tester, 'discard');
      });
    }

    for (final direction in ['back', 'skip', 'stop']) {
      for (final decision in ['save', 'discard']) {
        testWidgets('$direction stops immediately, then requires $decision before leaving', (tester) async {
          microphone = _SystemMicrophone(granted: true)..install();
          final capture = _PhoneCapture();
          await _openFlow(tester, capture: capture, fresh: true);
          await _tap(tester, 'start');
          expect(capture.phoneRecording, isTrue);
          if (direction == 'back') {
            await tester.binding.handlePopRoute();
            await _settle(tester);
          } else {
            await _tap(tester, direction);
          }
          expect(capture.phoneRecording, isFalse);
          await tester.binding.handlePopRoute();
          await _settle(tester);
          expect(capture.calls, ['startPhoneMic', 'pause']);
          expect(find.byKey(const Key('first_memory_save')), findsOneWidget);
          expect(find.byKey(const Key('first_memory_discard')), findsOneWidget);
          expect(SharedPreferencesUtil().getInt(_resume), _firstMemoryStep);
          await _tap(tester, decision);
          expect(capture.calls, ['startPhoneMic', 'pause', decision]);
          expect(find.byType(direction == 'back' ? PocketPairingStep : FoundOmiWidget), findsOneWidget);
          expect(SharedPreferencesUtil().getInt(_resume), direction == 'back' ? 4 : _foundOmiStep);
          expect(tester.takeException(), isNull);
        });
      }
    }

    testWidgets('only one request is in flight, failed Save is retryable', (tester) async {
      microphone = _SystemMicrophone(granted: true)..install();
      final capture = _PhoneCapture()
        ..canSave = false
        ..saveGate = Completer<void>();
      await _openFlow(tester, capture: capture);
      await _tap(tester, 'start');
      await _tap(tester, 'stop');
      await _tap(tester, 'save');
      await tester.binding.handlePopRoute();
      await _settle(tester);
      expect(capture.calls.where((e) => e == 'save'), hasLength(1));
      capture.saveGate!.complete();
      await _settle(tester);
      final l10n = AppLocalizations.of(tester.element(find.byType(FirstMemoryStep)));
      expect(find.text(l10n.phoneOnlySaveFailed), findsOneWidget);
      capture.canSave = true;
      await _tap(tester, 'save');
      expect(capture.calls, ['startPhoneMic', 'pause', 'save', 'save']);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
    });

    for (final reason in ['interruption', 'background', 'early stop']) {
      testWidgets('$reason cannot submit audio or resume the mic', (tester) async {
        microphone = _SystemMicrophone(granted: true)..install();
        final capture = _PhoneCapture()..interruptOnStart = reason == 'early stop';
        await _openFlow(tester, capture: capture);
        await _tap(tester, 'start');
        if (reason == 'interruption') capture.interrupt();
        if (reason == 'background') {
          for (final state in const [
            AppLifecycleState.inactive,
            AppLifecycleState.hidden,
            AppLifecycleState.paused,
            AppLifecycleState.hidden,
            AppLifecycleState.inactive,
            AppLifecycleState.resumed,
          ]) {
            tester.binding.handleAppLifecycleStateChanged(state);
          }
        }
        await _settle(tester);
        expect(capture.phoneRecording, isFalse);
        expect(capture.calls, ['startPhoneMic', 'pause']);
        await _tap(tester, 'discard');
        expect(capture.calls.last, 'discard');
      });
    }

    for (final exit in ['skip', 'back', 'background']) {
      testWidgets('$exit revokes pending admission before late native startup', (tester) async {
        microphone = _SystemMicrophone(granted: true)..install();
        final capture = _PhoneCapture()..startGate = Completer<void>();
        await _openFlow(tester, capture: capture);
        await _tap(tester, 'start');
        if (exit == 'skip') {
          await _tap(tester, 'skip');
        } else if (exit == 'back') {
          await tester.binding.handlePopRoute();
          await _settle(tester);
        } else {
          tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
          tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
        }
        capture.startGate!.complete();
        if (exit == 'background') {
          tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
          tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
        }
        await _settle(tester);
        expect(capture.phoneRecording, isFalse);
        expect(capture.calls, ['startPhoneMic', 'cancelStart']);
        if (exit == 'background') await _tap(tester, 'skip');
        expect(find.byType(exit == 'back' ? PocketPairingStep : FoundOmiWidget), findsOneWidget);
      });
    }

    for (final reviewing in [false, true]) {
      testWidgets('disposal discards unsaved speech (review=$reviewing)', (tester) async {
        microphone = _SystemMicrophone(granted: true)..install();
        final capture = _PhoneCapture();
        await _openFlow(tester, capture: capture);
        await _tap(tester, 'start');
        if (reviewing) await _tap(tester, 'stop');
        await tester.pumpWidget(const SizedBox.shrink());
        await _settle(tester);
        expect(tester.takeException(), isNull);
        expect(capture.phoneRecording, isFalse);
        expect(capture.calls, ['startPhoneMic', 'pause', 'discard']);
      });
    }

    testWidgets('skipping before any audio arrives never prompts or saves', (tester) async {
      microphone = _SystemMicrophone(granted: true)..install();
      final capture = _PhoneCapture()..hasAudio = false;
      await _openFlow(tester, capture: capture);
      await _tap(tester, 'start');
      await _tap(tester, 'skip');
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(capture.calls, ['startPhoneMic', 'pause', 'discard']);
    });

    testWidgets('cannot save an empty take', (tester) async {
      microphone = _SystemMicrophone(granted: true)..install();
      final capture = _PhoneCapture()..hasAudio = false;
      await _openFlow(tester, capture: capture);
      await _tap(tester, 'start');
      await _tap(tester, 'stop');
      expect(find.byKey(const Key('first_memory_save')), findsNothing);
      expect(capture.calls.last, 'discard');
      await _tap(tester, 'skip');
      expect(find.byType(FoundOmiWidget), findsOneWidget);
    });

    testWidgets('refusal after opening the screen leaves the recording stopped', (tester) async {
      microphone = _SystemMicrophone(granted: true)..install();
      final capture = _PhoneCapture()..startError = StateError('Capture unavailable');
      await _openFlow(tester, capture: capture);
      await _tap(tester, 'start');
      final l10n = AppLocalizations.of(tester.element(find.byType(FirstMemoryStep)));
      expect(find.text(l10n.firstMemoryCouldNotStart), findsOneWidget);
      expect(capture.phoneRecording, isFalse);
      await _tap(tester, 'skip');
      expect(find.byType(FoundOmiWidget), findsOneWidget);
    });
  });

  group('the phone may not record', () {
    testWidgets('the step is skipped exactly as before, and Back from the next step skips it too', (tester) async {
      final capture = _PhoneCapture(mayStart: false);
      await _openFlow(tester, capture: capture);

      expect(find.byType(FirstMemoryStep), findsNothing);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(SharedPreferencesUtil().getBool(_bypassed), isTrue);
      expect(SharedPreferencesUtil().getInt(_resume), _foundOmiStep);
      expect(capture.calls, isEmpty);
      expect(microphone.asked, 0);

      await tester.binding.handlePopRoute();
      await _settle(tester);
      expect(find.byType(PocketPairingStep), findsOneWidget, reason: 'no loop back into the step');
    });
  });

  group('an Omi is connected', () {
    testWidgets('the step listens through the Omi, whatever the phone may do', (tester) async {
      final capture = _PhoneCapture();
      await _openFlow(tester, capture: capture, device: _DeviceWithOmi());

      final step = tester.widget<FirstMemoryStep>(find.byType(FirstMemoryStep));
      expect(step.deviceConnected, isTrue);
      expect(step.listensThroughPhone, isFalse);
      expect(capture.calls, isNot(contains('startPhoneMic')));
      expect(microphone.asked, 0);
      await tester.tap(find.byKey(const Key('first_memory_skip')));
      await _settle(tester);
    });
  });

  group('PipelineActivationCapture on the phone', () {
    PipelineActivationCapture phoneCapture(_PhoneCapture capture, {bool granted = true}) =>
        PipelineActivationCapture.withProviders(
          capture,
          ConversationProvider(isSignedIn: () => false),
          HomeProvider(),
          phone: true,
          microphoneStatus: () async => granted ? PermissionStatus.granted : PermissionStatus.denied,
        );

    test('without the permission it asks for nothing and starts nothing', () async {
      final capture = _PhoneCapture();
      final page = phoneCapture(capture, granted: false);
      expect(await page.start(), ActivationStart.needsMicrophone);
      expect(capture.calls, isEmpty);
      await page.cancel();
      expect(capture.calls, isEmpty);
    });

    test('a start the capture layer refuses is a failed start, and nothing is left recording', () async {
      final capture = _PhoneCapture(mayStart: false);
      final page = phoneCapture(capture);
      expect(await page.start(), ActivationStart.failed);
      expect(capture.calls, isEmpty);
      await page.cancel();
      expect(capture.calls, isNot(contains('finish')));
    });

    test('a permission refusal inside the start asks the reader to allow it', () async {
      final capture = _PhoneCapture()..startError = const MicrophonePermissionDenied();
      final page = phoneCapture(capture);
      expect(await page.start(), ActivationStart.needsMicrophone);
      expect(capture.phoneRecording, isFalse);
    });

    test('a replacement session is never stopped or read on discard', () async {
      final capture = _PhoneCapture();
      final page = phoneCapture(capture);
      expect(await page.start(), ActivationStart.listening);
      capture.activeSession = 'mic-2';
      await page.cancel();
      expect(capture.phoneRecording, isTrue);
      expect(capture.calls, ['startPhoneMic', 'pause', 'discard']);
      expect(page.heardText.value, isEmpty);
    });

    test('an interrupted session cannot stop a different source', () async {
      final capture = _PhoneCapture();
      final page = phoneCapture(capture);
      expect(await page.start(), ActivationStart.listening);
      capture.phoneRecording = false;
      capture.recordingState = RecordingState.deviceRecord;
      await page.cancel();
      expect(capture.recordingState, RecordingState.deviceRecord);
    });

    test('no voice sample or live words are kept from the phone', () async {
      final capture = _PhoneCapture();
      final page = phoneCapture(capture);
      await page.start();
      expect(page.usesDevice, isFalse);
      expect(page.voiceProgress.value, 0);
      final result = await page.finish();
      expect(result.transcript, isEmpty);
      expect(capture.calls, ['startPhoneMic', 'pause', 'save']);
    });
  });
}
