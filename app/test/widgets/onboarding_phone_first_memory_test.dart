import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:permission_handler/permission_handler.dart' show PermissionStatus;
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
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
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/empty_recording_notice.dart';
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

  /// What the phone start throws, when a test wants it to fail.
  Object? startError;

  /// Holds a phone start in flight until a test lets it finish.
  Completer<void>? startGate;
  final List<String> calls = [];
  bool phoneRecording = false;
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
  Future<String> startPhoneMicSession() async {
    calls.add('startPhoneMic');
    await Future<void>.delayed(Duration.zero);
    await startGate?.future;
    final error = startError;
    if (error != null) throw error;
    phoneRecording = true;
    recordingState = RecordingState.record;
    return activeSession;
  }

  @override
  Future<InProgressProcessOutcome> finishPhoneMicSession(String key, {String? liveConversationId}) async {
    expect(key, activeSession);
    calls.add('finish');
    phoneRecording = false;
    recordingState = RecordingState.stop;
    // The real Finish publishes the mute change before its first await.
    notifyListeners();
    return InProgressProcessOutcome(
      response: CreateConversationResponse(
        messages: const [],
        conversation: ServerConversation(
          id: 'ended',
          createdAt: DateTime(2026, 12, 1),
          structured: Structured('Ended', ''),
          status: ConversationStatus.completed,
        ),
      ),
    );
  }

  @override
  Future<void> stopPhoneMicSession(String key) async {
    if (!ownsPhoneMicSession(key)) return;
    calls.add('stopPhoneMic');
    phoneRecording = false;
    recordingState = RecordingState.stop;
  }

  void hear(String text) {
    segments = [
      TranscriptSegment(
        id: 's1',
        text: text,
        speaker: 'SPEAKER_00',
        isUser: true,
        personId: null,
        translations: [],
        start: 0,
        end: 3,
      ),
    ];
    notifyListeners();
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
    testWidgets('the first-memory step is shown, listening through the phone, and asks for nothing yet',
        (tester) async {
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
      expect(find.text(l10n.firstMemoryFreeTalkPhone), findsOneWidget);
      expect(find.byKey(Key(_allowKey)), findsOneWidget);
      expect(find.byKey(const Key('voice_profile_connect_device')), findsNothing);
      expect(microphone.asked, 0);
      expect(capture.calls, isNot(contains('startPhoneMic')));
    });

    testWidgets('Fresh explains the phone microphone, never a listening pendant', (tester) async {
      final capture = _PhoneCapture();
      await _openFlow(tester, capture: capture, fresh: true);
      final l10n = AppLocalizations.of(tester.element(find.byType(FirstMemoryStep)));
      expect(find.text(l10n.firstMemoryFreeTalkPhone), findsOneWidget);
      expect(find.text(l10n.firstMemoryFreeTalkDevice), findsNothing);
      expect(microphone.asked, 0);
      expect(capture.calls, isEmpty);
    });

    testWidgets('Allow asks once, then the phone listens and the talk is the first conversation', (tester) async {
      microphone = _SystemMicrophone(grantsOnRequest: true)..install();
      final capture = _PhoneCapture();
      await _openFlow(tester, capture: capture);

      await tester.tap(find.byKey(Key(_allowKey)));
      await _settle(tester);
      expect(microphone.asked, 1);
      expect(capture.calls, ['suspendBatch', 'startPhoneMic']);
      final l10n = AppLocalizations.of(tester.element(find.byType(FirstMemoryStep)));
      expect(find.text(l10n.firstMemoryListeningPhone), findsOneWidget);

      // No voice bar: the phone's audio stays inside capture, so Continue waits for words alone.
      expect(find.byKey(const Key('first_memory_voice_progress')), findsNothing);
      final continueButton = find.byKey(const Key('first_memory_continue'));
      await tester.tap(continueButton);
      await _settle(tester);
      expect(find.byType(FirstMemoryStep), findsOneWidget, reason: 'nothing heard yet');

      capture.hear('one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen');
      await _settle(tester);
      await tester.tap(continueButton);
      await _settle(tester);
      expect(capture.calls.where((c) => c == 'finish'), hasLength(1), reason: 'one Finish stops the phone');
      expect(capture.phoneRecording, isFalse);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(SharedPreferencesUtil().getInt(_resume), _foundOmiStep);
    });

    testWidgets('a microphone already allowed starts listening without asking', (tester) async {
      microphone = _SystemMicrophone(granted: true)..install();
      final capture = _PhoneCapture();
      await _openFlow(tester, capture: capture);
      expect(microphone.asked, 0);
      expect(capture.calls, ['suspendBatch', 'startPhoneMic']);
      expect(find.byKey(Key(_allowKey)), findsNothing);
      await tester.tap(find.byKey(const Key('first_memory_skip')));
      await _settle(tester);
    });

    testWidgets('a denied microphone says so and offers Open Settings, and the step can still be skipped',
        (tester) async {
      final capture = _PhoneCapture();
      await _openFlow(tester, capture: capture);

      await tester.tap(find.byKey(Key(_allowKey)));
      await _settle(tester);
      expect(microphone.asked, 1);
      expect(microphone.settingsOpened, 1, reason: 'a refusal sends the reader to Settings');
      expect(capture.calls, isNot(contains('startPhoneMic')));
      final l10n = AppLocalizations.of(tester.element(find.byType(FirstMemoryStep)));
      expect(find.text(l10n.firstMemoryMicrophoneNeeded), findsOneWidget);
      expect(find.byKey(Key(_allowKey)), findsOneWidget);

      await tester.tap(find.byKey(const Key('first_memory_skip')));
      await _settle(tester);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(capture.calls, isNot(contains('finish')), reason: 'nothing was recording');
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
        expect(find.text(l10n.firstMemoryAllowMicrophone), findsOneWidget);
        await tester.tap(find.byKey(Key(_allowKey)));
        await _settle(tester);
        expect(capture.phoneRecording, isTrue);
        expect(microphone.settingsOpened, 1);
        expect(microphone.asked, blockedAtOpen ? 1 : 2);
        await tester.tap(find.byKey(const Key('first_memory_skip')));
        await _settle(tester);
      });
    }

    testWidgets('Skip stops the recording and goes on', (tester) async {
      microphone = _SystemMicrophone(granted: true)..install();
      final capture = _PhoneCapture();
      await _openFlow(tester, capture: capture);
      expect(capture.phoneRecording, isTrue);

      await tester.tap(find.byKey(const Key('first_memory_skip')));
      await _settle(tester);
      expect(capture.phoneRecording, isFalse, reason: 'no orphan phone capture running into the next screen');
      expect(capture.calls.where((c) => c == 'finish'), hasLength(1));
      expect(find.byType(FoundOmiWidget), findsOneWidget);
    });

    testWidgets('Back finishes once outside the locked widget tree and returns to pairing', (tester) async {
      microphone = _SystemMicrophone(granted: true)..install();
      final capture = _PhoneCapture();
      await _openFlow(tester, capture: capture);
      expect(capture.phoneRecording, isTrue);

      await tester.binding.handlePopRoute();
      await _settle(tester);
      expect(tester.takeException(), isNull, reason: 'Finish must not notify the provider during disposal');
      expect(capture.phoneRecording, isFalse);
      expect(capture.calls.where((c) => c == 'finish'), hasLength(1));
      expect(find.byType(FirstMemoryStep), findsNothing);
      expect(find.byType(PocketPairingStep), findsOneWidget);
      expect(SharedPreferencesUtil().getInt(_resume), 4);
    });

    testWidgets('leaving the screen any other way stops the recording too', (tester) async {
      microphone = _SystemMicrophone(granted: true)..install();
      final capture = _PhoneCapture();
      await _openFlow(tester, capture: capture);
      expect(capture.phoneRecording, isTrue);

      await tester.pumpWidget(const SizedBox.shrink());
      await _settle(tester);
      expect(capture.phoneRecording, isFalse);
    });

    testWidgets('the capture layer refusing the phone after the step opened says it could not start', (tester) async {
      microphone = _SystemMicrophone(granted: true)..install();
      final capture = _PhoneCapture()..startError = StateError('Capture unavailable');
      await _openFlow(tester, capture: capture);
      final l10n = AppLocalizations.of(tester.element(find.byType(FirstMemoryStep)));
      expect(find.text(l10n.firstMemoryCouldNotStart), findsOneWidget);
      expect(capture.phoneRecording, isFalse);
      await tester.tap(find.byKey(const Key('first_memory_skip')));
      await _settle(tester);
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
      expect(capture.calls, ['suspendBatch']);
      await page.cancel();
      expect(capture.calls, isNot(contains('finish')));
    });

    test('a permission refusal inside the start asks the reader to allow it', () async {
      final capture = _PhoneCapture()..startError = const MicrophonePermissionDenied();
      final page = phoneCapture(capture);
      expect(await page.start(), ActivationStart.needsMicrophone);
      expect(capture.phoneRecording, isFalse);
    });

    test('Continue and cancel both end in the one Finish, and a second call sends nothing', () async {
      final capture = _PhoneCapture();
      final page = phoneCapture(capture);
      expect(await page.start(), ActivationStart.listening);
      expect(page.usesDevice, isFalse);
      expect(page.voiceProgress.value, 0);
      await page.finish();
      await page.cancel();
      expect(capture.calls, ['suspendBatch', 'startPhoneMic', 'finish']);
    });

    for (final cancel in [false, true]) {
      test('a replacement session keeps its words and its recording (cancel=$cancel)', () async {
        final capture = _PhoneCapture();
        final page = phoneCapture(capture);
        expect(await page.start(), ActivationStart.listening);
        capture.hear('my first memory');
        capture.activeSession = 'mic-2';
        capture.hear('other session');
        expect(page.heardText.value, 'my first memory');
        if (cancel) {
          await page.cancel();
        } else {
          expect((await page.finish()).transcript, 'my first memory');
        }
        expect(capture.phoneRecording, isTrue);
        expect(capture.calls, ['suspendBatch', 'startPhoneMic']);
      });
    }

    test('a new owner before the deferred Finish keeps its recording', () async {
      final capture = _PhoneCapture();
      final page = phoneCapture(capture);
      expect(await page.start(), ActivationStart.listening);
      final cancelled = page.cancel();
      capture.activeSession = 'mic-2';
      await cancelled;
      expect(capture.phoneRecording, isTrue);
      expect(capture.calls, ['suspendBatch', 'startPhoneMic']);
    });

    test('an interrupted phone session cannot finish a different source', () async {
      final capture = _PhoneCapture();
      final page = phoneCapture(capture);
      expect(await page.start(), ActivationStart.listening);
      capture.phoneRecording = false;
      capture.recordingState = RecordingState.deviceRecord;
      await page.cancel();
      expect(capture.calls, ['suspendBatch', 'startPhoneMic']);
      expect(capture.recordingState, RecordingState.deviceRecord);
    });

    test('a failed Finish cannot stop a newer session', () async {
      final capture = _FailingFinishCapture()..replaced = true;
      final page = phoneCapture(capture);
      expect(await page.start(), ActivationStart.listening);
      await page.cancel();
      expect(capture.calls, ['suspendBatch', 'startPhoneMic', 'finish']);
      expect(capture.phoneRecording, isTrue);
    });

    test('a cancel that arrives while the phone is starting stops it once it is up', () async {
      final capture = _PhoneCapture()..startGate = Completer<void>();
      final page = phoneCapture(capture);
      final started = page.start();
      while (!capture.calls.contains('startPhoneMic')) {
        await Future<void>.delayed(Duration.zero);
      }
      final cancelled = page.cancel();
      capture.startGate!.complete();
      expect(await started, ActivationStart.failed);
      await cancelled;
      expect(capture.phoneRecording, isFalse);
      expect(capture.calls.where((c) => c == 'finish'), hasLength(1));
    });

    test('a Finish that fails falls back to a plain stop', () async {
      final capture = _FailingFinishCapture();
      final page = phoneCapture(capture);
      expect(await page.start(), ActivationStart.listening);
      await page.cancel();
      expect(capture.phoneRecording, isFalse);
      expect(capture.calls, contains('stopPhoneMic'));
    });

    test('no voice sample is kept from the phone', () async {
      final capture = _PhoneCapture();
      final page = phoneCapture(capture);
      await page.start();
      final result = await page.finish();
      expect(result.transcript, isEmpty);
      expect(capture.calls, isNot(contains('forceProcessing')));
    });
  });
}

class _FailingFinishCapture extends _PhoneCapture {
  bool replaced = false;

  @override
  Future<InProgressProcessOutcome> finishPhoneMicSession(String key, {String? liveConversationId}) async {
    calls.add('finish');
    if (replaced) activeSession = 'mic-2';
    throw StateError('offline');
  }
}
