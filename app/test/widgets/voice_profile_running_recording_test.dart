import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/onboarding/variants/yinka/activation/activation_capture.dart';
import 'package:omi/pages/voice_profile/voice_profile_page.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/enums.dart';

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
  final bool handedOff;
  final List<String> calls = [];

  @override
  String? get liveCaptureSource => source;
  @override
  bool get isPhoneMicPaused => phonePaused;
  @override
  bool get isPhoneMicBatchRecording => phoneBatch;
  @override
  bool get pendantPausedForPhone => handedOff;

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
    final continueButton = tester.widget<OmiButton>(find.byKey(const Key('first_memory_continue')));
    expect(continueButton.onPressed, isNull);
    expect(find.byKey(const Key('first_memory_skip')), findsOneWidget);
  });
}

class _BusyCapture implements ActivationCapture {
  @override
  bool get usesDevice => false;
  @override
  ValueListenable<String> get liveText => ValueNotifier('');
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
