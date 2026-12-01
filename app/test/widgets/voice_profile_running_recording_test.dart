import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/onboarding/variants/yinka/activation/activation_capture.dart';
import 'package:omi/pages/voice_profile/voice_profile_page.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/services/capture/capture_coordinator.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/services/live_preview/live_preview_controller.dart';
import 'package:omi/services/live_preview/live_preview_telemetry.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/enums.dart';

import '../services/capture/capture_coordinator_test.dart' show environment;
import '../support/live_preview_fakes.dart';

// Opening the voice profile page from Home or Settings never stops, pauses or absorbs a recording
// the reader already has running (it may be a meeting): the page does not start and says why.
// First run is unchanged.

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

/// A capture provider in a chosen state that records every call that would change capture.
class _Capture extends CaptureProvider {
  _Capture({
    RecordingState state = RecordingState.stop,
    this.source,
    this.phonePaused = false,
    this.phoneBatch = false,
    this.handedOff = false,
    this.pendantBatch = false,
    this.conversationStartedAt,
    bool heard = false,
  }) : super(
          walService: _WalService(),
          connectivity: CaptureConnectivityBoundary(
              initiallyConnected: true, changes: const Stream.empty(), isConnected: () => true),
          bleListeners: _NoopBle(),
          inProgressConversationLoader: () async {},
          localSegmentStore: LocalSegmentStore.disabled(),
        ) {
    recordingState = state;
    if (heard) hear();
  }

  /// Someone is talking: the current conversation has words in it.
  void hear() {
    segments = [
      TranscriptSegment(
        id: 's1',
        text: 'Let us go through the quarterly numbers.',
        speaker: 'SPEAKER_00',
        isUser: false,
        personId: null,
        translations: [],
        start: 0,
        end: 3,
      ),
    ];
  }

  /// An Omi starts streaming a conversation that already has words in it.
  void omiConversationStarts() {
    recordingState = RecordingState.deviceRecord;
    source = 'omi';
    hear();
  }

  /// Runs while [suspendBatchModeForOnboarding] is awaited: something else happens meanwhile.
  void Function()? duringSuspend;

  String? source;
  final bool phonePaused;
  final bool phoneBatch;
  bool handedOff;
  final bool pendantBatch;

  /// When the server's in-progress conversation began, or null when it has none.
  DateTime? conversationStartedAt;
  final List<String> calls = [];

  /// The last `resumeHandedOffPendant` a phone stop asked for.
  bool? resumedHandedOff;

  @override
  String? get liveCaptureSource => source;
  @override
  bool get isPhoneMicPaused => phonePaused;
  @override
  bool get isPhoneMicBatchRecording => phoneBatch;
  @override
  bool get pendantPausedForPhone => handedOff;
  @override
  bool get isPendantBatchRecording => pendantBatch;
  @override
  DateTime? get liveTranscriptStartedAt => conversationStartedAt;

  /// The phone's own speech recogniser, when a test gives it one.
  LivePreviewController? preview;

  @override
  LivePreviewController? get livePreview => preview;

  @override
  Future<void> suspendBatchModeForOnboarding() async {
    calls.add('suspendBatch');
    await Future<void>.delayed(Duration.zero);
    duringSuspend?.call();
  }

  @override
  Future<void> restoreBatchModeAfterOnboarding() async => calls.add('restoreBatch');
  @override
  streamRecording({bool resumeCapture = true}) async => calls.add('streamRecording');
  @override
  Future<bool> stopStreamRecording({String reason = 'user_stopped', bool resumeHandedOffPendant = true}) async {
    calls.add('stopStreamRecording');
    resumedHandedOff = resumeHandedOffPendant;
    return true;
  }

  @override
  Future<void> forceProcessingCurrentConversation({bool manualFinish = false, String? liveConversationId}) async =>
      calls.add('forceProcessing');
  @override
  Future<void> pauseCapture() async => calls.add('pauseCapture');
  @override
  Future<void> onRecordProfileSettingChanged() async => calls.add('recordProfileChanged');
}

PipelineActivationCapture _page(_Capture capture, {bool expectDevice = false}) =>
    PipelineActivationCapture.withProviders(
      capture,
      ConversationProvider(isSignedIn: () => false),
      HomeProvider(),
      expectDevice: expectDevice,
      standalone: true,
    );

/// Starts the page's capture on [capture], then leaves it the way back or Skip does.
Future<ActivationStart> _openAndLeave(_Capture capture, {bool expectDevice = false}) async {
  final page = _page(capture, expectDevice: expectDevice);
  final result = await page.start();
  await page.cancel();
  return result;
}

void _expectUntouched(_Capture capture) {
  expect(capture.calls, isEmpty, reason: 'the running recording must not be stopped, paused or closed');
  expect(capture.phoneMicAudioTap, isNull);
  expect(capture.deviceAudioTap, isNull);
  expect(capture.suppressShortCaptureNotice, isFalse);
}

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  group('the voice profile page leaves a running recording alone', () {
    test('a phone recording', () async {
      final capture = _Capture(state: RecordingState.record, source: 'phone');
      expect(await _openAndLeave(capture), ActivationStart.busy);
      _expectUntouched(capture);
    });

    test('a paused phone recording', () async {
      final capture = _Capture(state: RecordingState.pause, source: 'phone', phonePaused: true);
      expect(await _openAndLeave(capture), ActivationStart.busy);
      _expectUntouched(capture);
    });

    test('a phone recording interrupted by a call', () async {
      final capture = _Capture(state: RecordingState.interrupted);
      expect(await _openAndLeave(capture), ActivationStart.busy);
      _expectUntouched(capture);
    });

    test('a phone recording for Transcribe Later', () async {
      final capture = _Capture(phoneBatch: true);
      expect(await _openAndLeave(capture), ActivationStart.busy);
      _expectUntouched(capture);
    });

    test('an Omi handed off to a phone recording', () async {
      final capture = _Capture(state: RecordingState.deviceRecord, handedOff: true);
      expect(await _openAndLeave(capture, expectDevice: true), ActivationStart.busy);
      _expectUntouched(capture);
    });

    test('an Omi streaming a conversation that already has words in it', () async {
      final capture = _Capture(state: RecordingState.deviceRecord, source: 'omi', heard: true);
      expect(await _openAndLeave(capture, expectDevice: true), ActivationStart.busy);
      _expectUntouched(capture);
      expect(capture.segments, hasLength(1), reason: 'the conversation is not closed or cleared');
    });
  });

  group('a recording that starts while the page is starting is left alone too', () {
    test('an Omi conversation that starts while Transcribe Later is being turned off', () async {
      final capture = _Capture();
      capture.duringSuspend = capture.omiConversationStarts;
      final page = _page(capture, expectDevice: true);
      expect(await page.start(), ActivationStart.busy);
      expect(capture.calls, ['suspendBatch', 'restoreBatch'], reason: 'nothing force-processed or stopped');
      await page.cancel();
      expect(capture.calls, ['suspendBatch', 'restoreBatch'], reason: 'leaving touches nothing more');
      expect(capture.deviceAudioTap, isNull);
      expect(capture.segments, hasLength(1), reason: 'the conversation is not closed or cleared');
    });

    test('an Omi that connects mid-conversation while the page waits for it', () async {
      final capture = _Capture();
      Future<void>.delayed(const Duration(milliseconds: 100), capture.omiConversationStarts);
      final page = _page(capture, expectDevice: true);
      expect(await page.start(), ActivationStart.busy);
      expect(capture.calls, ['suspendBatch', 'restoreBatch']);
      expect(capture.deviceAudioTap, isNull);
      expect(capture.segments, hasLength(1));
    });

    test('a phone recording that starts while Transcribe Later is being turned off', () async {
      final capture = _Capture();
      capture.duringSuspend = () {
        capture.recordingState = RecordingState.record;
        capture.source = 'phone';
      };
      final page = _page(capture);
      expect(await page.start(), ActivationStart.busy);
      expect(capture.calls, ['suspendBatch', 'restoreBatch'], reason: 'the microphone is not taken over');
      expect(capture.phoneMicAudioTap, isNull);
    });

    test('an Omi that starts streaming silence while the page waits: listens, closes nothing', () async {
      final capture = _Capture();
      Future<void>.delayed(const Duration(milliseconds: 100), () {
        capture.recordingState = RecordingState.deviceRecord;
        capture.source = 'omi';
      });
      final page = _page(capture, expectDevice: true);
      expect(await page.start(), ActivationStart.listening);
      expect(capture.calls, ['suspendBatch']);
      await page.cancel();
    });
  });

  group("the phone's own recogniser shows the dictation word by word", () {
    late FakeLivePreviewEngine engine;
    late _Capture capture;

    setUp(() {
      engine = FakeLivePreviewEngine();
      capture = _Capture(state: RecordingState.deviceRecord, source: 'omi')
        ..preview = LivePreviewController(
          engine: engine,
          telemetry: LivePreviewTelemetry(emit: (_) {}),
          platform: LivePreviewPlatform.ios,
          osMajor: 26,
        );
    });

    tearDown(() => capture.preview?.dispose());

    test('its words show before the server sends any; leaving the page stops it', () async {
      final page = _page(capture, expectDevice: true);
      expect(await page.start(), ActivationStart.listening);
      await pumpEventQueue();
      expect(engine.startedLanguages, hasLength(1), reason: 'started without a server grant');
      final now = DateTime.now();
      engine.emit('old', 'from before the page', true,
          startedAt: now.subtract(const Duration(seconds: 30)), endedAt: now.subtract(const Duration(seconds: 28)));
      engine.emit('p1', 'hello I am working', false,
          startedAt: now.add(const Duration(seconds: 1)), endedAt: now.add(const Duration(seconds: 2)));
      await pumpEventQueue();
      expect(page.liveText.value, 'hello I am working');
      await page.cancel();
      await pumpEventQueue();
      expect(engine.stops, 1);
      expect(capture.preview!.phase, LivePreviewPhase.inactive);
    });

    test('a capture end does not start the recogniser again; a new capture does', () async {
      // #26833 review F2 / #26852 review F2: a capture end's notifications used to put the screen
      // reason back, also when they arrive before capture's state leaves "recording".
      final page = _page(capture, expectDevice: true);
      expect(await page.start(), ActivationStart.listening);
      await pumpEventQueue();
      expect(engine.startedLanguages, hasLength(1));

      // A session roll ends the preview first; capture's state still reads deviceRecord.
      capture.preview!.endCapture();
      capture.notifyListeners();
      await pumpEventQueue();
      expect(capture.preview!.phase, LivePreviewPhase.inactive);
      expect(engine.startedLanguages, hasLength(1), reason: 'a stale "recording" state does not restart it');

      capture.recordingState = RecordingState.stop;
      capture.notifyListeners();
      await pumpEventQueue();
      expect(engine.startedLanguages, hasLength(1), reason: 'no capture, no recogniser');

      capture.recordingState = RecordingState.deviceRecord;
      capture.notifyListeners();
      await pumpEventQueue();
      expect(capture.preview!.phase, LivePreviewPhase.streaming, reason: 'the next capture brings it back');
      expect(engine.startedLanguages, hasLength(2));

      // The state moving first ends it too, and the preview end after it starts nothing.
      capture.recordingState = RecordingState.stop;
      capture.notifyListeners();
      capture.preview!.endCapture();
      await pumpEventQueue();
      expect(capture.preview!.phase, LivePreviewPhase.inactive);
      expect(engine.startedLanguages, hasLength(2));
      await page.cancel();
    });

    test("the server's words lead; the dictation is matched on them alone", () async {
      final conversations = ConversationProvider(isSignedIn: () => false);
      final page = PipelineActivationCapture.withProviders(capture, conversations, HomeProvider(),
          expectDevice: true, standalone: true);
      expect(await page.start(), ActivationStart.listening);
      await pumpEventQueue();
      final began = DateTime.now();
      capture.conversationStartedAt = began;
      capture.segments = [
        TranscriptSegment(
          id: 's1',
          text: 'Quarterly numbers.',
          speaker: 'SPEAKER_00',
          isUser: true,
          personId: null,
          translations: [],
          start: 0,
          end: 2,
        ),
      ];
      // The phone heard words the server's transcript will never hold. They show, after the server's.
      engine.emit('p1', 'zebra quantum marmalade xylophone', false,
          startedAt: began.add(const Duration(seconds: 20)), endedAt: began.add(const Duration(seconds: 22)));
      await pumpEventQueue();
      expect(page.liveText.value, 'Quarterly numbers. zebra quantum marmalade xylophone');
      expect(page.heardText.value, 'Quarterly numbers.', reason: "the server's words alone finish the dictation");
      // Matched on the shown text, the dictation's conversation would be refused: only 2 of its
      // first 6 words are in it.
      final finishing = page.finish(timeout: const Duration(seconds: 2));
      conversations.conversations = [
        ServerConversation(
          id: 'dictation',
          createdAt: began,
          startedAt: began,
          structured: Structured('Quarterly numbers', 'Going through the numbers'),
          transcriptSegments: capture.segments,
        ),
      ];
      conversations.notifyListeners();
      final result = await finishing;
      expect(result.title, 'Quarterly numbers', reason: "the dictation's conversation was found");
      expect(result.transcript, 'Quarterly numbers.');
    });
  });

  group('a conversation that began before the page (its transcript still on the way)', () {
    test('one the server already has open is busy, even with no words on the phone yet', () async {
      final capture = _Capture(
        state: RecordingState.deviceRecord,
        source: 'omi',
        conversationStartedAt: DateTime.now().subtract(const Duration(seconds: 4)),
      );
      expect(await _openAndLeave(capture, expectDevice: true), ActivationStart.busy);
      _expectUntouched(capture);
    });

    test('one that only shows up after the page opened is not force-processed or learned from', () async {
      final capture = _Capture(state: RecordingState.deviceRecord, source: 'omi');
      final page = _page(capture, expectDevice: true);
      expect(await page.start(), ActivationStart.listening);
      // The meeting's first words land now; the server says it began before the page.
      capture.conversationStartedAt = DateTime.now().subtract(const Duration(seconds: 10));
      capture.hear();
      await page.finish(timeout: const Duration(milliseconds: 10));
      expect(capture.calls, ['suspendBatch', 'restoreBatch'], reason: 'the meeting is left open');
      expect(capture.calls, isNot(contains('forceProcessing')));
    });

    test("the dictation's own conversation is closed into a conversation as usual", () async {
      final capture = _Capture(state: RecordingState.deviceRecord, source: 'omi');
      final page = _page(capture, expectDevice: true);
      expect(await page.start(), ActivationStart.listening);
      capture.conversationStartedAt = DateTime.now();
      capture.hear();
      await page.finish(timeout: const Duration(milliseconds: 10));
      expect(capture.calls, ['suspendBatch', 'forceProcessing', 'restoreBatch']);
    });
  });

  group('an Omi recording for Transcribe Later', () {
    test("is not busy: the page takes the Settings toggle's path and closes nothing", () async {
      final capture = _Capture(state: RecordingState.deviceRecord, source: 'omi', pendantBatch: true);
      expect(PipelineActivationCapture.recordingInProgress(capture), isFalse);
      final page = _page(capture, expectDevice: true);
      expect(await page.start(), ActivationStart.listening);
      expect(capture.calls, ['suspendBatch'], reason: 'no stop, no force-process of the Transcribe Later audio');
      await page.cancel();
      expect(capture.calls, ['suspendBatch', 'restoreBatch'], reason: 'Transcribe Later comes back');
    });

    test("the page's suspend leaves the pendant session exactly as the Settings toggle does", () {
      var state = _pendantRecording(batch: true);
      expect(state.phase, CapturePhase.pendantBatchLive);
      final page =
          transitionCapture(state, const OnboardingBatchChanged(suspended: true), environment(state, batch: true));
      final settings =
          transitionCapture(state, const BatchModeSetRequested(enabled: false), environment(state, batch: true));
      expect(page.state.phase, CapturePhase.pendantLive);
      expect(page.state.phase, settings.state.phase);
      expect(page.state.active!.sessionKey, settings.state.active!.sessionKey);
      expect(page.state.active!.recordingId, settings.state.active!.recordingId);
      expect(page.state.active!.mode, settings.state.active!.mode);
    });
  });

  group('an Omi that reconnects while the page records through the phone', () {
    setUp(() {
      // The phone microphone is allowed.
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('flutter.baseflow.com/permissions/methods'),
        (call) async => call.method == 'checkPermissionStatus' ? 1 : null,
      );
    });
    tearDown(() {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('flutter.baseflow.com/permissions/methods'),
        null,
      );
    });

    test('Skip hands the Omi its recording back', () async {
      final capture = _Capture();
      final page = _page(capture);
      expect(await page.start(), ActivationStart.listening);
      expect(capture.calls, ['suspendBatch', 'streamRecording']);
      capture.handedOff = true; // the Omi connected and was parked behind the phone
      await page.cancel();
      expect(capture.calls, contains('stopStreamRecording'));
      expect(capture.resumedHandedOff, isTrue);
    });

    test('resuming is a no-op without a parked Omi, and frees a parked one', () {
      final phone = _phoneRecording();
      CaptureCoordinatorState stop(CaptureCoordinatorState s, {required bool resume}) => transitionCapture(
            s,
            PhoneStopRequested(reason: 'user_stopped', userStop: true, resumeSuspendedPendant: resume),
            environment(s),
          ).state;
      // No Omi parked: asking to resume changes nothing.
      expect(stop(phone, resume: true).encode(), stop(phone, resume: false).encode());
      // An Omi parked behind the phone: without resume it stays parked; with resume it records again.
      final parked = transitionCapture(phone, DeviceStartRequested(device: _omi), environment(phone)).state;
      expect(parked.pendantSuspension?.reason, SuspendReason.phone);
      expect(stop(parked, resume: false).awaitingPhoneResume, isTrue);
      final resumed = stop(parked, resume: true);
      expect(resumed.awaitingPhoneResume, isFalse);
      expect(resumed.pendantSuspension, isNull);
      expect(resumed.phase, CapturePhase.pendantLive);
    });
  });

  group('when nothing is being recorded', () {
    test('an Omi streaming silence: the page listens through it without closing anything', () async {
      final capture = _Capture(state: RecordingState.deviceRecord, source: 'omi');
      final page = _page(capture, expectDevice: true);
      expect(await page.start(), ActivationStart.listening);
      expect(page.usesDevice, isTrue);
      expect(capture.calls, ['suspendBatch']);
      await page.cancel();
      expect(capture.calls, ['suspendBatch', 'restoreBatch']);
      expect(capture.deviceAudioTap, isNull);
    });

    test('first run still closes the audio from before the step (unboxing) as before', () async {
      final capture = _Capture(state: RecordingState.deviceRecord, source: 'omi', heard: true);
      final firstRun = PipelineActivationCapture.withProviders(
        capture,
        ConversationProvider(isSignedIn: () => false),
        HomeProvider(),
        expectDevice: true,
      );
      expect(await firstRun.start(), ActivationStart.listening);
      expect(capture.calls, ['suspendBatch', 'forceProcessing']);
      await firstRun.cancel();
      expect(capture.calls, ['suspendBatch', 'forceProcessing'], reason: 'first run leaves Transcribe Later to Home');
    });
  });

  testWidgets('the page says why it did not start and offers only Skip and back', (tester) async {
    await tester.pumpWidget(MaterialApp(
      theme: buildOmiTheme(),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: const [Locale('en')],
      home: VoiceProfilePage(entry: VoiceProfileEntry.home, deviceConnected: true, capture: _BusyCapture()),
    ));
    await tester.pump();
    expect(find.byKey(const Key('voice_profile_recording_in_progress')), findsOneWidget);
    expect(find.textContaining('Finish it first'), findsOneWidget);
    expect(find.text('Learning your voice'), findsNothing);
    // No "just talk" instructions next to a notice that says not to.
    expect(find.textContaining('Just talk'), findsNothing);
    expect(find.textContaining('For example'), findsNothing);
    expect(find.byKey(const Key('first_memory_continue')), findsNothing, reason: 'nothing to continue to');
    expect(find.byKey(const Key('first_memory_skip')), findsOneWidget);
  });
}

final _omi = BtDevice(id: 'omi-1', name: 'Omi', type: DeviceType.omi, rssi: -40);

/// An Omi recording (live, or for Transcribe Later), through the coordinator's own reducer.
CaptureCoordinatorState _pendantRecording({required bool batch}) {
  final idle = CaptureCoordinatorState.idle();
  return transitionCapture(idle, DeviceStartRequested(device: _omi), environment(idle, batch: batch)).state;
}

/// A phone recording, through the coordinator's own reducer.
CaptureCoordinatorState _phoneRecording() {
  final idle = CaptureCoordinatorState.idle();
  return transitionCapture(idle, const PhoneStartRequested(), environment(idle)).state;
}

class _BusyCapture implements ActivationCapture {
  @override
  bool get usesDevice => false;
  @override
  ValueListenable<String> get liveText => ValueNotifier('');
  @override
  ValueListenable<String> get heardText => ValueNotifier('');
  @override
  ValueListenable<double> get level => ValueNotifier(0);
  @override
  Future<ActivationStart> start() async => ActivationStart.busy;
  @override
  Future<ActivationResult> finish({Duration timeout = const Duration(seconds: 30)}) async =>
      const ActivationResult(transcript: '');
  @override
  Future<void> cancel() async {}
}
