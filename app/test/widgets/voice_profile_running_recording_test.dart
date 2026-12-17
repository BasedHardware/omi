import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';
import 'package:omi/pages/voice_profile/voice_profile_page.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/services/capture/capture_coordinator.dart';
import 'package:omi/services/capture/capture_mute_source.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/empty_recording_notice.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/services/live_preview/live_preview_controller.dart';
import 'package:omi/services/live_preview/live_preview_engine.dart';
import 'package:omi/services/live_preview/live_preview_telemetry.dart';
import 'package:omi/utils/reliability_experiments.dart';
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
  final bool pendantBatch;

  /// When the server's in-progress conversation began, or null when it has none.
  DateTime? conversationStartedAt;
  final List<String> calls = [];

  @override
  String? get liveCaptureSource => source;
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

  /// The codec the Omi's audio arrives in, when a test needs one (raw PCM keeps the voice sample).
  BleAudioCodec? tapCodec;

  @override
  BleAudioCodec get pendantTapCodec => tapCodec ?? super.pendantTapCodec;

  /// Closing the conversation before the dictation throws, as a network failure would.
  bool forceProcessingFails = false;

  /// End clears the conversation the way the real close does once the audio is handed over.
  bool endClears = false;

  /// The real capture clears its local conversation before the request goes out, so even a failed
  /// End leaves nothing local.
  bool clearsBeforeAnswer = false;
  int finishes = 0;

  /// The server's answer to Finish; defaults to a saved conversation.
  InProgressProcessOutcome Function() finishAnswer = () => InProgressProcessOutcome(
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

  /// The conversation each Finish was aimed at.
  final List<String?> finishTargets = [];

  @override
  Future<InProgressProcessOutcome> finishCaptureWithOutcome({String? liveConversationId}) async {
    calls.add('finish');
    finishTargets.add(liveConversationId);
    finishes++;
    final answer = finishAnswer();
    if (clearsBeforeAnswer || (endClears && answer.response?.conversation != null)) {
      segments = [];
      conversationStartedAt = null;
    }
    return answer;
  }

  @override
  Future<void> forceProcessingCurrentConversation(
      {bool manualFinish = false, String? liveConversationId, int? pendantEndPacket, DateTime? tappedAt}) async {
    calls.add(manualFinish ? 'forceProcessing(manual)' : 'forceProcessing');
    if (forceProcessingFails) throw StateError('could not close the conversation');
    if (endClears) {
      segments = [];
      conversationStartedAt = null;
    }
  }

  @override
  Future<void> pauseCapture({CaptureMuteSource source = CaptureMuteSource.other}) async => calls.add('pauseCapture');
  @override
  Future<void> onRecordProfileSettingChanged() async => calls.add('recordProfileChanged');
}

/// [owned] is the account's open conversation when this phone captures it.
PipelineActivationCapture _page(_Capture capture, {bool expectDevice = false, String? owned = 'live'}) =>
    PipelineActivationCapture.withProviders(
      capture,
      ConversationProvider(isSignedIn: () => false),
      HomeProvider(),
      expectDevice: expectDevice,
      standalone: true,
      ownedLiveId: () => owned,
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
  expect(capture.deviceAudioTap, isNull);
  expect(capture.suppressShortCaptureNotice, isFalse);
}

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  group('the voice profile page leaves a running recording alone', () {
    test('an Omi streaming a conversation that already has words in it', () async {
      final capture = _Capture(state: RecordingState.deviceRecord, source: 'omi', heard: true);
      expect(await _openAndLeave(capture, expectDevice: true), ActivationStart.busy);
      _expectUntouched(capture);
      expect(capture.segments, hasLength(1), reason: 'the conversation is not closed or cleared');
    });
  });

  group('End Conversation and Teach', () {
    test('ends a running Omi conversation the way End does, then the page can listen', () async {
      final capture = _Capture(state: RecordingState.deviceRecord, source: 'omi', heard: true)..endClears = true;
      final page = _page(capture, expectDevice: true);
      expect(await page.start(), ActivationStart.busy);
      expect(page.canEndRecordingInProgress, isTrue);
      expect(await page.endRecordingInProgress(), isTrue);
      expect(capture.calls, ['finish']);
      expect(capture.finishTargets, ['live'], reason: 'aimed at the conversation this phone captures');
      expect(await page.start(), ActivationStart.listening);
      await page.cancel();
    });

    test('a conversation another device feeds is not ended, though an Omi streams here', () async {
      final capture = _Capture(state: RecordingState.deviceRecord, source: 'omi', heard: true)..endClears = true;
      final page = _page(capture, expectDevice: true, owned: null);
      expect(await page.start(), ActivationStart.busy);
      expect(page.canEndRecordingInProgress, isFalse);
      expect(await page.endRecordingInProgress(), isFalse);
      expect(capture.calls, isEmpty, reason: 'no Finish was sent');
      expect(capture.segments, hasLength(1));
    });

    test('a Finish with no answer keeps the page from listening', () async {
      final capture = _Capture(state: RecordingState.deviceRecord, source: 'omi', heard: true)
        ..endClears = true
        ..finishAnswer = () => const InProgressProcessOutcome(absence: ProcessAbsence.transport);
      final page = _page(capture, expectDevice: true);
      expect(await page.endRecordingInProgress(), isFalse);
      expect(await page.start(), ActivationStart.busy, reason: 'the conversation is still open');
    });

    test('a retry after a failed End sends again instead of trusting the cleared capture', () async {
      var fail = true;
      final capture = _Capture(state: RecordingState.deviceRecord, source: 'omi', heard: true)
        ..clearsBeforeAnswer = true;
      capture.finishAnswer = () => fail
          ? const InProgressProcessOutcome(absence: ProcessAbsence.transport)
          : const InProgressProcessOutcome(absence: ProcessAbsence.notFound);
      String? owned = 'live';
      final page = PipelineActivationCapture.withProviders(
          capture, ConversationProvider(isSignedIn: () => false), HomeProvider(),
          expectDevice: true, standalone: true, ownedLiveId: () => owned);
      expect(await page.endRecordingInProgress(), isFalse);
      expect(capture.segments, isEmpty, reason: 'the local capture is cleared even though End failed');

      fail = false;
      owned = null; // the cleared capture no longer proves ownership
      expect(await page.endRecordingInProgress(), isTrue);
      expect(capture.finishes, 2, reason: 'the retry asked the server again');
      expect(capture.finishTargets, ['live', 'live'], reason: 'for the same conversation');
    });

    test('a conversation the server left open is not treated as ended', () async {
      final capture = _Capture(state: RecordingState.deviceRecord, source: 'omi', heard: true)
        ..finishAnswer = () => InProgressProcessOutcome(
              response: CreateConversationResponse(
                messages: const [],
                conversation: ServerConversation(
                  id: 'open',
                  createdAt: DateTime(2026, 12, 1),
                  structured: Structured('', ''),
                  status: ConversationStatus.in_progress,
                  v3: const ConversationV3Fields(recording: true),
                ),
              ),
            );
      final page = _page(capture, expectDevice: true);
      expect(await page.endRecordingInProgress(), isFalse);
    });

    test('gives up when the conversation does not let go', () async {
      final saved = PipelineActivationCapture.endTimeout;
      PipelineActivationCapture.endTimeout = const Duration(milliseconds: 300);
      addTearDown(() => PipelineActivationCapture.endTimeout = saved);
      final capture = _Capture(state: RecordingState.deviceRecord, source: 'omi', heard: true);
      final page = _page(capture, expectDevice: true);
      expect(await page.endRecordingInProgress(), isFalse);
      expect(capture.segments, hasLength(1));
    });

    test('a phone recording is not ended from here', () async {
      final capture = _Capture(state: RecordingState.record, heard: true)..endClears = true;
      final page = _page(capture);
      expect(page.canEndRecordingInProgress, isFalse);
      expect(await page.endRecordingInProgress(), isFalse);
      expect(capture.calls, isEmpty);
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

    test('words since a mark: each guided question gets only what was said after it opened', () async {
      final conversations = ConversationProvider(isSignedIn: () => false);
      final page = PipelineActivationCapture.withProviders(capture, conversations, HomeProvider(),
          expectDevice: true, standalone: true);
      expect(await page.start(), ActivationStart.listening);
      await pumpEventQueue();
      // The first answer was ten seconds ago.
      final began = DateTime.now().subtract(const Duration(seconds: 10));
      capture.conversationStartedAt = began;
      capture.segments = [_said('s1', 'Love pizza and anything spicy.', 0)];
      engine.emit('p1', 'Uh pizza and anything spicy', false,
          startedAt: began.add(const Duration(seconds: 1)), endedAt: began.add(const Duration(seconds: 3)));
      capture.notifyListeners();
      await pumpEventQueue();
      final first = LiveTextMark(at: began, conversationStartedAt: began);
      // The third question opens; the phone's words for the first answer are still on screen.
      final third = page.markLiveText();
      capture.segments = [...capture.segments, _said('s2', 'Call the plumber.', 10)];
      engine.emit('p2', 'on Monday', false,
          startedAt: DateTime.now().add(const Duration(seconds: 1)),
          endedAt: DateTime.now().add(const Duration(seconds: 2)));
      capture.notifyListeners();
      await pumpEventQueue();
      expect(page.liveTextSince(third), 'Call the plumber. on Monday',
          reason: 'the first answer, repeated while the server catches up, stays with the first question');
      expect(page.liveTextSince(first), contains('Love pizza'));
      // Rewritten text: the server's words replace the phone's and the full text shrinks.
      capture.segments = [_said('s1', 'Love pizza.', 0), _said('s2', 'Call the plumber on Monday.', 10)];
      capture.notifyListeners();
      await pumpEventQueue();
      expect(page.liveTextSince(third), startsWith('Call the plumber on Monday.'));
      expect(page.liveTextSince(third), isNot(contains('pizza')));
      // A new segment with a broken time cannot be placed: left out, never a crash.
      capture.segments = [...capture.segments, _said('s3', 'Lost in time.', double.nan)];
      capture.notifyListeners();
      await pumpEventQueue();
      expect(page.liveTextSince(third), isNot(contains('Lost in time')));
      await page.cancel();
      expect(page.liveTextSince(third), '', reason: 'nothing once it stopped listening');
    });

    group('no live words from the server: the phone counts only the audio it got', () {
      late PipelineActivationCapture page;
      late DateTime origin;

      /// The Omi sends this much audio: only that moves the phone recogniser's timeline.
      void audio(double seconds) {
        for (var i = 0; i < seconds * 10; i++) {
          capture.deviceAudioTap!([0, 0, 0, ...List<int>.filled(3200, 0)]);
        }
      }

      /// [words] with each word's start on the phone's timeline, half a second long.
      Future<void> write(String id, Map<double, String> words, {bool isFinal = false}) async {
        DateTime at(double s) => origin.add(Duration(milliseconds: (s * 1000).round()));
        engine.emit(id, words.values.join(' '), isFinal,
            startedAt: at(words.keys.first),
            endedAt: at(words.keys.last + 0.5),
            spans: [
              for (final w in words.entries)
                LivePreviewSpan(text: w.value, startedAt: at(w.key), endedAt: at(w.key + 0.5)),
            ]);
        await pumpEventQueue();
      }

      final name = {1.0: 'You', 1.5: 'can', 2.0: 'call', 2.5: 'me', 3.0: 'Sam.'};

      setUp(() async {
        capture.tapCodec = BleAudioCodec.pcm16;
        page = PipelineActivationCapture.withProviders(
            capture, ConversationProvider(isSignedIn: () => false), HomeProvider(),
            expectDevice: true, standalone: true);
        expect(await page.start(), ActivationStart.listening);
        await pumpEventQueue();
        // The phone has listened through minutes of quiet: its timeline is far behind the clock.
        origin = DateTime.now().subtract(const Duration(minutes: 5));
      });

      tearDown(() async {
        ReliabilityExperiments.overrideForTesting(null);
        await page.cancel();
      });

      test('an answer shows under its own question, even a quick one, and the earlier one stays out', () async {
        page.markLiveText();
        audio(4);
        await write('p1', name, isFinal: true);
        expect(page.liveText.value, 'You can call me Sam.');
        final third = page.markLiveText();
        expect(page.liveTextSince(third), '');
        audio(1);
        await write('p2', {4.2: 'Milk'});
        expect(page.liveTextSince(third), 'Milk');
      });

      test('words from before the first question stay out', () async {
        await page.cancel();
        // The phone was already listening when the page opened.
        capture.preview!.setScreenCapture(true, language: 'en');
        await pumpEventQueue();
        await write('p0', {1.0: 'Unboxing', 1.5: 'chatter'}, isFinal: true);
        page = PipelineActivationCapture.withProviders(
            capture, ConversationProvider(isSignedIn: () => false), HomeProvider(),
            expectDevice: true, standalone: true);
        expect(await page.start(), ActivationStart.listening);
        expect(capture.preview!.lines, isNotEmpty);
        final first = page.markLiveText();
        expect(page.liveTextSince(first), '');
      });

      test('words written late, split off or given a new line id stay with the question they answer', () async {
        page.markLiveText();
        audio(3);
        await write('p1', {1.0: 'You', 1.5: 'can', 2.0: 'call'});
        audio(1);
        final third = page.markLiveText();
        // The rest of the first answer, written after the third question opened, on another line.
        await write('p1', {1.0: 'You', 1.5: 'can'}, isFinal: true);
        await write('p2', {2.0: 'call', 2.5: 'me', 3.0: 'Sam.'}, isFinal: true);
        expect(page.liveTextSince(third), '');
        audio(3);
        await write('p2', {2.0: 'call', 2.5: 'me', 3.0: 'Sam.', 4.5: 'Buy', 5.0: 'milk.'}, isFinal: true);
        expect(page.liveTextSince(third), 'Buy milk.');
      });

      test('a line with no word times shows only what was added to it', () async {
        page.markLiveText();
        engine.emit('p1', 'You can call me Sam', false);
        await pumpEventQueue();
        final third = page.markLiveText();
        expect(page.liveTextSince(third), '');
        engine.emit('p1', 'You can call me Sam call the plumber', false);
        await pumpEventQueue();
        expect(page.liveTextSince(third), 'call the plumber');
      });

      test('a one-word name, then the next answer in the same line before it has word times', () async {
        page.markLiveText();
        // An older iPhone gives every word the line's start until the line is final.
        Future<void> untimed(List<String> words) async {
          engine.emit('p1', words.join(' '), false, startedAt: origin, endedAt: origin, spans: [
            for (final w in words) LivePreviewSpan(text: w, startedAt: origin, endedAt: origin),
          ]);
          await pumpEventQueue();
        }

        audio(1);
        await untimed(['Sam']);
        audio(1);
        final third = page.markLiveText();
        expect(page.liveTextSince(third), '');
        audio(1);
        await untimed(['Sam', 'buy', 'milk']);
        expect(page.liveTextSince(third), 'buy milk');
        // Final: the words get their times, and the name still stays out, also one said after a wait.
        await write('p1', {5.0: 'Sam', 7.2: 'buy', 7.7: 'milk'}, isFinal: true);
        expect(page.liveTextSince(third), 'buy milk');
      });

      test('one word with a real time, then its line grows: late words stay with the first question', () async {
        page.markLiveText();
        audio(1.5);
        await write('p1', {1.0: 'You'});
        audio(2.5);
        final third = page.markLiveText();
        await write('p1', name);
        expect(page.liveTextSince(third), '');
        audio(2);
        await write('p1', {...name, 4.5: 'Buy', 5.0: 'milk.'}, isFinal: true);
        expect(page.liveTextSince(third), 'Buy milk.');
      });

      test("the server's first words replace the phone's at once, never shown twice", () async {
        final first = page.markLiveText();
        audio(4);
        await write('p1', name, isFinal: true);
        final shown = <String>[];
        void note() => shown.addAll([page.liveText.value, page.liveTextSince(first)]);
        page.liveText.addListener(note);
        page.heardText.addListener(note);
        capture.conversationStartedAt = origin;
        capture.segments = [_said('s1', 'You can call me Sam.', 1)];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(shown, isNotEmpty);
        for (final text in shown) {
          expect('Sam'.allMatches(text).length, lessThan(2), reason: text);
        }
      });

      test('with the live words experiment on, the times are right already and the old rule stays', () async {
        ReliabilityExperiments.overrideForTesting({LivePreviewController.liveWordsExperiment});
        page.markLiveText();
        final third = page.markLiveText();
        await write('p1', name, isFinal: true);
        expect(page.liveTextSince(third), '');
      });

      test("today's voice step, which asks no questions, keeps its own rule", () async {
        await write('p1', name);
        expect(page.liveText.value, '');
      });
    });

    group('a real Omi pendant, which sends nothing in silence', () {
      late PipelineActivationCapture page;
      late DateTime began;

      setUp(() async {
        page = PipelineActivationCapture.withProviders(
            capture, ConversationProvider(isSignedIn: () => false), HomeProvider(),
            expectDevice: true, standalone: true);
        expect(await page.start(), ActivationStart.listening);
        await pumpEventQueue();
        // The recording opened a minute before any audio arrived (the Omi was still handing over
        // older recordings), so the server's times run far behind the phone's clock.
        began = DateTime.now().subtract(const Duration(minutes: 3));
        capture.conversationStartedAt = began;
      });

      tearDown(() => page.cancel());

      test("words after a long quiet pause still show: the server's times skip silence", () async {
        capture.segments = [_said('s1', 'You can call me Sam.', 2)];
        capture.notifyListeners();
        await pumpEventQueue();
        // Minutes of real time pass on the help question and in thought; the Omi sent nothing, so
        // the server's next words are only seconds later on its own timeline.
        final third = page.markLiveText();
        capture.segments = [...capture.segments, _said('s2', 'Send Maya the plan by Friday.', 6)];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.liveTextSince(third), 'Send Maya the plan by Friday.');
      });

      test("speech the server adds to the end of an earlier segment counts, the segment's earlier words do not",
          () async {
        capture.segments = [_said('s1', 'You can call me Sam', 2)];
        capture.notifyListeners();
        await pumpEventQueue();
        final third = page.markLiveText();
        // Same speaker within the server's few seconds of audio, sentence unfinished: it merges.
        capture.segments = [_said('s1', 'You can call me Sam and send Maya the plan.', 2)];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.liveTextSince(third), 'and send Maya the plan.');
      });

      test('a segment first seen later but placed before the mark is older speech, not the new answer', () async {
        capture.segments = [_said('s1', 'You can call me Sam.', 2)];
        capture.notifyListeners();
        await pumpEventQueue();
        final third = page.markLiveText();
        // The server split the earlier segment under a new id: the same old speech.
        capture.segments = [_said('s1', 'You can call', 2), _said('s1b', 'me Sam.', 3), _said('s2', 'Hi.', 9)];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.liveTextSince(third), 'Hi.');
      });

      test('a server roll (a long quiet ends the conversation) starts fresh: every word in it is new', () async {
        capture.segments = [_said('s1', 'You can call me Sam.', 2), _said('s2', 'And more.', 5)];
        capture.notifyListeners();
        await pumpEventQueue();
        final third = page.markLiveText();
        capture.conversationStartedAt = DateTime.now();
        capture.segments = [_said('n1', 'Send Maya the plan.', 0)];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.liveTextSince(third), 'Send Maya the plan.');
        // The roll grows past where the dictation began counting: still all of it.
        capture.segments = [...capture.segments, _said('n2', 'By Friday.', 3), _said('n3', 'Thanks.', 5)];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.liveTextSince(third), 'Send Maya the plan. By Friday. Thanks.');
      });

      test('a question opened in the gap between two conversations still shows every word of the next', () async {
        capture.tapCodec = BleAudioCodec.pcm16;
        for (var i = 0; i < 70; i++) {
          capture.deviceAudioTap!([0, 0, 0, ...List<int>.filled(3200, 0)]); // 7 s of speech, 0.1 s each
        }
        capture.segments = [_said('s1', 'You can call me Sam.', 2), _said('s2', 'And more.', 5)];
        capture.notifyListeners();
        await pumpEventQueue();
        // A long quiet: the server closes the conversation and the screen empties before the next begins.
        capture.conversationStartedAt = null;
        capture.segments = [];
        capture.notifyListeners();
        await pumpEventQueue();
        final third = page.markLiveText();
        capture.conversationStartedAt = DateTime.now();
        capture.segments = [_said('n1', 'Buy oat milk.', 0)];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.liveTextSince(third), 'Buy oat milk.',
            reason: 'a short answer in the new conversation is not hidden');
        expect(page.voiceWords, 10, reason: '7 words before the gap and 3 after, each counted once');
        expect(page.enrollProgress.value, 1, reason: 'enough words to save the voice: "Got your voice"');
        // The new conversation rewrites its segment as more is heard: still counted once.
        capture.segments = [_said('n1', 'Buy oat milk today.', 0)];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.voiceWords, 11);
      });

      test('the voice is saved when the words on both sides of a closed conversation add up', () async {
        capture.tapCodec = BleAudioCodec.pcm16;
        // Seven seconds of audio, quiet enough that only words can fill the bar.
        for (var i = 0; i < 70; i++) {
          capture.deviceAudioTap!([0, 0, 0, ...List<int>.filled(3200, 0)]);
        }
        capture.segments = [_said('s1', 'You can call me Sam.', 2), _said('s2', 'And more.', 5)];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.enrollProgress.value, lessThan(1), reason: '7 words are not enough on their own');
        capture.conversationStartedAt = null;
        capture.segments = [];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.voiceWords, 7, reason: 'the empty screen between conversations takes nothing away');
        capture.conversationStartedAt = DateTime.now();
        capture.segments = [_said('n1', 'Buy oat milk.', 0)];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.voiceWords, 10);
        expect(
          PipelineActivationCapture.worthEnrolling(
            pcmBytes: 7 * 32000,
            voicedSeconds: 0,
            words: page.voiceWords,
          ),
          isTrue,
          reason: '7 + 3 words with 7 s of audio is enough to save the voice',
        );
      });

      test('words spoken just before a quick Back, written by the server after it, stay with their question', () async {
        capture.tapCodec = BleAudioCodec.pcm16;
        void audio(double seconds) {
          for (var i = 0; i < (seconds * 10).round(); i++) {
            capture.deviceAudioTap!([0, 0, 0, ...List<int>.filled(3200, 0)]); // 0.1 s each
          }
        }

        // Q1 answered: ten seconds of audio, written by the server up to 12 s on its timeline.
        audio(10);
        capture.segments = [_said('s1', 'You can call me Sam.', 10)];
        capture.notifyListeners();
        await pumpEventQueue();
        // Q3 answered for three seconds, then two quick Backs before the server writes it.
        audio(3);
        final first = page.markLiveText();
        capture.segments = [...capture.segments, _said('s2', 'Send Maya the plan.', 12.5)];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.liveTextSince(first), '', reason: 'Q3\'s late words never land on Q1');
        // The reader answers Q1 again: new speech after the mark shows.
        audio(2);
        capture.segments = [...capture.segments, _said('s3', 'Call me Sammy.', 15.2)];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.liveTextSince(first), 'Call me Sammy.');
      });

      test('a reader whose voice Omi already knows gets the same protection; the voice is not kept again', () async {
        await page.cancel();
        SharedPreferencesUtil().hasSpeakerProfile = true;
        page = PipelineActivationCapture.withProviders(
            capture, ConversationProvider(isSignedIn: () => false), HomeProvider(),
            expectDevice: true); // first run, voice already known: nothing kept
        expect(await page.start(), ActivationStart.listening);
        capture.conversationStartedAt = began;
        capture.tapCodec = BleAudioCodec.pcm16;
        void audio(double seconds) {
          for (var i = 0; i < (seconds * 10).round(); i++) {
            capture.deviceAudioTap!([0, 0, 0, ...List<int>.filled(3200, 0)]);
          }
        }

        audio(10);
        capture.segments = [_said('s1', 'You can call me Sam.', 10)];
        capture.notifyListeners();
        await pumpEventQueue();
        audio(3);
        final first = page.markLiveText();
        capture.segments = [...capture.segments, _said('s2', 'Send Maya the plan.', 12.5)];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.liveTextSince(first), '', reason: 'late words from the last question stay there');
        expect(page.voiceProgress.value, 0, reason: 'a known voice is not kept or learned again');
      });

      test('if the server misses audio, the next words correct the estimate: new speech is never hidden', () async {
        capture.tapCodec = BleAudioCodec.pcm16;
        void audio(double seconds) {
          for (var i = 0; i < (seconds * 10).round(); i++) {
            capture.deviceAudioTap!([0, 0, 0, ...List<int>.filled(3200, 0)]);
          }
        }

        audio(10);
        capture.segments = [_said('s1', 'You can call me Sam.', 10)]; // lead 2 s
        capture.notifyListeners();
        await pumpEventQueue();
        // Twenty seconds of audio the server never got (a network gap), then more words: its
        // timeline is now behind the phone's count, and the newest words say so.
        audio(25);
        capture.segments = [...capture.segments, _said('s2', 'Tasks please.', 15)];
        capture.notifyListeners();
        await pumpEventQueue();
        final next = page.markLiveText();
        audio(2);
        capture.segments = [...capture.segments, _said('s3', 'Send Maya the plan.', 17.5)];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.liveTextSince(next), 'Send Maya the plan.');
      });

      test('a late segment that began before the mark but runs well past it shows: new words are never hidden',
          () async {
        capture.segments = [_said('s1', 'You can call me Sam.', 2)]; // ends at 4 s
        capture.notifyListeners();
        await pumpEventQueue();
        final next = page.markLiveText();
        // The reader started speaking as the question opened; the server wrote one segment for it.
        capture.segments = [
          ...capture.segments,
          TranscriptSegment(
              id: 's2',
              text: 'Send Maya the plan by Friday.',
              speaker: 'SPEAKER_00',
              isUser: true,
              personId: null,
              translations: [],
              start: 3.8,
              end: 9)
        ];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.liveTextSince(next), 'Send Maya the plan by Friday.');
      });

      test('a segment the server rewrites as new speech joins it shows what changed, even at the same length',
          () async {
        capture.segments = [_said('s1', 'I need help', 2)]; // ends at 4 s
        capture.notifyListeners();
        await pumpEventQueue();
        final next = page.markLiveText();
        capture.segments = [
          TranscriptSegment(
              id: 's1',
              text: 'I need Alex',
              speaker: 'SPEAKER_00',
              isUser: true,
              personId: null,
              translations: [],
              start: 2,
              end: 9)
        ];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.liveTextSince(next), 'Alex');
        // A correction of the old words alone (nothing past the mark) is not new speech.
        final again = page.markLiveText();
        capture.segments = [
          TranscriptSegment(
              id: 's1',
              text: 'I need Alice',
              speaker: 'SPEAKER_00',
              isUser: true,
              personId: null,
              translations: [],
              start: 2,
              end: 9)
        ];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.liveTextSince(again), '');
      });

      test('a mark taken before the server named the conversation never shows audio from before the dictation',
          () async {
        // First run: the unboxing talk is still on screen and the server has not named a conversation.
        final unboxing = _Capture(state: RecordingState.deviceRecord, source: 'omi', heard: true);
        final firstRun = PipelineActivationCapture.withProviders(
            unboxing, ConversationProvider(isSignedIn: () => false), HomeProvider(),
            expectDevice: true);
        expect(await firstRun.start(), ActivationStart.listening);
        final mark = firstRun.markLiveText();
        expect(mark.conversationStartedAt, isNull);
        unboxing.conversationStartedAt = DateTime.now();
        unboxing.segments = [...unboxing.segments, _said('s2', 'Call me Sam.', 5)];
        unboxing.notifyListeners();
        await pumpEventQueue();
        expect(firstRun.liveTextSince(mark), 'Call me Sam.', reason: 'the quarterly numbers were before the step');
        await firstRun.cancel();
      });

      test('a start that fails part way leaves no audio tap or meter timer behind', () async {
        final failing = _Capture(state: RecordingState.deviceRecord, source: 'omi', heard: true)
          ..forceProcessingFails = true;
        final firstRun = PipelineActivationCapture.withProviders(
            failing, ConversationProvider(isSignedIn: () => false), HomeProvider(),
            expectDevice: true);
        expect(await firstRun.start(), ActivationStart.failed);
        expect(failing.deviceAudioTap, isNull);
      });

      test('the meter drops to zero once no audio arrives, instead of holding the last loud packet', () async {
        for (var i = 0; i < 5; i++) {
          capture.deviceAudioTap!(List<int>.filled(140, 7)); // loud speech
        }
        expect(page.level.value, greaterThan(0.15));
        // The Omi goes quiet: no packets at all.
        await Future<void>.delayed(PipelineActivationCapture.meterQuietAfter * 3);
        expect(page.level.value, 0, reason: 'a held loud level would read as speech in silence');
        capture.deviceAudioTap!(List<int>.filled(140, 7));
        expect(page.level.value, greaterThan(0), reason: 'new audio moves it again');
      });

      test('streaming says whether the Omi still records through this phone', () async {
        expect(page.streaming, isTrue);
        capture.recordingState = RecordingState.pause;
        expect(page.streaming, isFalse);
        capture.recordingState = RecordingState.deviceRecord;
        expect(page.streaming, isTrue);
      });

      test('a roll announced before its new words arrive never counts the old words twice', () async {
        capture.segments = [_said('s1', 'one two three four five six', 2)];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.voiceWords, 6);
        // The new conversation's start arrives first; the old words are still on screen.
        capture.conversationStartedAt = DateTime.now();
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.voiceWords, 6, reason: 'six words said, six counted: not enough to save a voice on their own');
        capture.segments = [_said('n1', 'seven eight', 0)];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.voiceWords, 8);
      });

      test('a segment the server merges into another within the conversation is not counted twice', () async {
        capture.segments = [_said('s1', 'You can call', 2), _said('s2', 'me Sam', 3)];
        capture.notifyListeners();
        await pumpEventQueue();
        capture.segments = [_said('s1', 'You can call me Sam', 2)];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.voiceWords, 5);
      });

      test('"Got your voice" stays after a server roll, and the voice is judged on every word said', () async {
        capture.tapCodec = BleAudioCodec.pcm16;
        // Six seconds of audio, quiet enough that only words can fill the bar.
        for (var i = 0; i < 60; i++) {
          capture.deviceAudioTap!([0, 0, 0, ...List<int>.filled(3200, 0)]);
        }
        capture.segments = [_said('s1', 'You can call me Sam and I need to send Maya the plan by Friday.', 2)];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.enrollProgress.value, 1);
        // A long quiet: the server rolls over and the new conversation has one word so far.
        capture.conversationStartedAt = DateTime.now();
        capture.segments = [_said('n1', 'Done.', 0)];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.enrollProgress.value, 1, reason: 'the bar never goes back once it said "Got your voice"');
        expect(page.voiceWords, greaterThanOrEqualTo(10), reason: 'the words before the roll still count for Done');
        // The roll is announced before the old words leave the screen: they are not counted twice.
        expect(page.voiceWords, 16, reason: "15 words before the roll and 1 after, each counted once");
        // The server rewrites its words shorter: the count never goes down either.
        capture.segments = [_said('n1', 'Ok.', 0)];
        capture.notifyListeners();
        await pumpEventQueue();
        expect(page.enrollProgress.value, 1);
      });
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

    test('counts each piece of audio from the Omi, quiet or loud, so "nothing arrives" can be told apart', () async {
      final capture = _Capture(state: RecordingState.deviceRecord, source: 'omi');
      final page = _page(capture, expectDevice: true);
      expect(await page.start(), ActivationStart.listening);
      expect(page.audioArrivals, 0);
      capture.deviceAudioTap!(List<int>.filled(20, 0)); // silence: a small packet
      capture.deviceAudioTap!(List<int>.filled(120, 7)); // speech: a bigger one
      expect(page.audioArrivals, 2);
      await page.cancel();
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
    expect(find.textContaining('Open it at the top of Home and tap End Conversation'), findsOneWidget);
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

/// A server segment from the reader, [start] seconds into its conversation on the server's timeline.
TranscriptSegment _said(String id, String text, double start) => TranscriptSegment(
      id: id,
      text: text,
      speaker: 'SPEAKER_00',
      isUser: true,
      personId: null,
      translations: [],
      start: start,
      end: start + 2,
    );
