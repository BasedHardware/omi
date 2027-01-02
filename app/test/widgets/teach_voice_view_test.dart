import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/onboarding/first_memory/first_memory_step.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';
import 'package:omi/pages/voice_profile/teach_voice_view.dart';
import 'package:omi/pages/voice_profile/voice_profile_page.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/other/temp.dart';

import '../support/capture/capture_replay_world.dart';
import '../support/capture/scripted_device_connection.dart';

// The one voice-teaching experience: first run's step and the page Home and Settings open show the
// same view; the page leaves on Continue, Skip and back, and records a new sample even when a
// voice profile exists.

const _fifteenWords = 'one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen';

class _Capture implements ActivationCapture, VoiceSampleProgress {
  final ValueNotifier<String> live = ValueNotifier('');
  final ValueNotifier<double> voice = ValueNotifier(0.3);
  int finished = 0;
  int cancelled = 0;

  @override
  bool get usesDevice => false;
  @override
  ValueListenable<String> get liveText => live;

  /// The server's words; the shown words unless a test separates them (the phone's lead).
  ValueNotifier<String>? server;
  @override
  ValueListenable<String> get heardText => server ?? live;
  @override
  ValueListenable<double> get level => ValueNotifier(0);
  @override
  ValueListenable<double> get voiceProgress => voice;
  @override
  Future<ActivationStart> start() async => ActivationStart.listening;
  @override
  Future<ActivationResult> finish({Duration timeout = const Duration(seconds: 30)}) async {
    finished++;
    return ActivationResult(transcript: live.value);
  }

  @override
  Future<void> cancel() async => cancelled++;
}

class _Events implements AnalyticsAdapter {
  final List<(String, Map<String, Object>)> tracked = [];
  bool _initialized = false;

  Map<String, Object>? propertiesOf(String event) {
    for (final (name, properties) in tracked) {
      if (name == event) return properties;
    }
    return null;
  }

  @override
  bool get isInitialized => _initialized;
  @override
  Future<void> init() async => _initialized = true;
  @override
  void identify({required String userId, Map<String, Object>? userProperties}) {}
  @override
  void alias({required String newUserId}) {}
  @override
  void track({required String eventName, Map<String, Object>? properties}) =>
      tracked.add((eventName, properties ?? const {}));
  @override
  void setInteractionContext({String? screenName, required String target}) {}
  @override
  void registerSuperProperties(Map<String, Object> properties) {}
  @override
  void enable() {}
  @override
  void disable() {}
  @override
  void reset() {}
}

MaterialApp _app(Widget home) => MaterialApp(
      theme: buildOmiTheme(),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: const [Locale('en')],
      home: home,
    );

/// A screen with one button that pushes the voice profile page, the way Settings and Home do.
Widget _host(_Capture capture) => _app(
      Builder(
        builder: (context) => Scaffold(
          body: Center(
            child: TextButton(
              onPressed: () => routeToPage(
                context,
                VoiceProfilePage(entry: VoiceProfileEntry.settings, deviceConnected: false, capture: capture),
              ),
              child: const Text('open'),
            ),
          ),
        ),
      ),
    );

Future<void> _open(WidgetTester tester, _Capture capture) async {
  await tester.pumpWidget(_host(capture));
  await tester.tap(find.text('open'));
  await tester.pumpAndSettle();
  expect(find.byType(VoiceProfilePage), findsOneWidget);
}

void main() {
  late _Events events;

  setUp(() async {
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({});
    PackageInfo.setMockInitialValues(
      appName: 'Omi Test',
      packageName: 'com.omi.test',
      version: '1.0.0',
      buildNumber: '1',
      buildSignature: '',
    );
    await SharedPreferencesUtil.init();
    events = _Events();
    AnalyticsManager.configure(events);
    await AnalyticsManager.init();
  });

  tearDown(AnalyticsManager.resetForTesting);

  group('VoiceProfilePage', () {
    testWidgets('Started is sent once per page, even when Allow starts again after a microphone ask', (tester) async {
      const channel = MethodChannel('flutter.baseflow.com/permissions/methods');
      // Allow microphone: the system grants it (7 is the microphone, 1 granted).
      tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
        channel,
        (call) async => call.method == 'requestPermissions' ? {7: 1} : 1,
      );
      addTearDown(() => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, null));
      final capture = _AskFirstCapture();
      await tester.pumpWidget(
        _app(VoiceProfilePage(entry: VoiceProfileEntry.settings, deviceConnected: false, capture: capture)),
      );
      await tester.pump();
      expect(tester.widget<OmiPageBar>(find.byType(OmiPageBar)).isStep, isTrue,
          reason: 'the side rail offers no tab that would leave the microphone running');
      await tester.tap(find.byKey(const Key('first_memory_allow_microphone')));
      await tester.pumpAndSettle();
      expect(capture.starts, 2, reason: 'Allow starts the capture again');
      await AnalyticsManager.flushPending(force: true);
      final started = events.tracked.where((e) => e.$1 == 'Voice Profile Capture Started').toList();
      expect(started, hasLength(1));
      expect(started.single.$2, containsPair('result', 'needsMicrophone'));
    });

    testWidgets('Continue waits for the voice bar, hands the talk over, returns and says where the notes go',
        (tester) async {
      final capture = _Capture();
      await _open(tester, capture);
      expect(find.text('Tell Omi about your week'), findsOneWidget);

      await tester.tap(find.byKey(const Key('first_memory_continue')));
      await tester.pump();
      expect(capture.finished, 0, reason: 'nothing heard yet');

      capture.live.value = _fifteenWords;
      await tester.pump();
      await tester.tap(find.byKey(const Key('first_memory_continue')));
      await tester.pump();
      expect(capture.finished, 0, reason: 'words alone do not finish a voice sample');

      capture.voice.value = 1;
      await tester.pump();
      expect(find.text('Got your voice'), findsOneWidget);
      await tester.tap(find.byKey(const Key('first_memory_continue')));
      await tester.pumpAndSettle();

      expect(capture.finished, 1);
      expect(capture.cancelled, 0);
      expect(find.byType(VoiceProfilePage), findsNothing);
      expect(find.text('Your notes are on their way to Home'), findsOneWidget);

      await AnalyticsManager.flushPending(force: true);
      expect(events.propertiesOf('Voice Profile Capture Completed'), containsPair('entry', 'settings'));
      expect(events.propertiesOf('Voice Profile Capture Completed'), containsPair('words', 15));
      expect(events.propertiesOf('Onboarding First Memory Completed'), isNull,
          reason: 'the page never counts as onboarding on the dashboards');
    });

    testWidgets('Skip cancels the recording and returns without a toast', (tester) async {
      final capture = _Capture();
      await _open(tester, capture);
      await tester.tap(find.byKey(const Key('first_memory_skip')));
      await tester.pumpAndSettle();
      expect(capture.cancelled, 1);
      expect(capture.finished, 0);
      expect(find.byType(VoiceProfilePage), findsNothing);
      expect(find.text('Your notes are on their way to Home'), findsNothing);
      await AnalyticsManager.flushPending(force: true);
      expect(events.propertiesOf('Voice Profile Capture Skipped'), containsPair('entry', 'settings'));
    });

    testWidgets('back leaves without leaving the microphone on', (tester) async {
      final capture = _Capture();
      await _open(tester, capture);
      await tester.tap(find.byType(OmiBackButton));
      await tester.pumpAndSettle();
      expect(find.byType(VoiceProfilePage), findsNothing);
      expect(capture.cancelled, 1);
      expect(capture.finished, 0);
    });

    testWidgets('a running Omi conversation is ended and saved, then the page listens', (tester) async {
      final capture = _RecordingCapture();
      await _open(tester, capture);
      expect(find.byKey(const Key('voice_profile_recording_in_progress')), findsOneWidget);
      expect(find.text('End Conversation and Teach'), findsOneWidget);
      expect(find.byKey(const Key('first_memory_continue')), findsNothing);

      await tester.tap(find.byKey(const Key('voice_profile_end_and_teach')));
      await tester.pumpAndSettle();
      expect(capture.ended, 1);
      expect(capture.starts, 2);
      expect(find.byKey(const Key('voice_profile_recording_in_progress')), findsNothing);
      expect(find.byKey(const Key('first_memory_continue')), findsOneWidget);
    });

    testWidgets('ending that fails keeps the notice and says so', (tester) async {
      final capture = _RecordingCapture(endSucceeds: false);
      await _open(tester, capture);
      await tester.tap(find.byKey(const Key('voice_profile_end_and_teach')));
      await tester.pumpAndSettle();
      expect(capture.starts, 1, reason: 'nothing starts while the recording still runs');
      expect(find.byKey(const Key('voice_profile_recording_in_progress')), findsOneWidget);
      expect(find.text("Couldn't end the conversation. Try again."), findsOneWidget);
    });

    testWidgets('a recording the page cannot end offers only Skip', (tester) async {
      await _open(tester, _RecordingCapture(endable: false));
      expect(find.byKey(const Key('voice_profile_recording_in_progress')), findsOneWidget);
      expect(find.byKey(const Key('voice_profile_end_and_teach')), findsNothing);
      expect(find.byKey(const Key('first_memory_skip')), findsOneWidget);
    });

    testWidgets("End appears once the running conversation is verified as this phone's", (tester) async {
      final capture = _RecordingCapture(endable: false);
      final live = _Live();
      addTearDown(live.dispose);
      await tester
          .pumpWidget(ChangeNotifierProvider<ConversationsV3Provider?>.value(value: live, child: _host(capture)));
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('voice_profile_end_and_teach')), findsNothing);

      capture.endable = true;
      live.changed();
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('voice_profile_end_and_teach')), findsOneWidget);
    });

    testWidgets('records a new voice sample even when a profile exists', (tester) async {
      SharedPreferencesUtil().hasSpeakerProfile = true;
      await _open(tester, _Capture());
      expect(find.text('Keep talking…'), findsOneWidget);
    });

    testWidgets('a full voice bar says so, then moves on by itself', (tester) async {
      final capture = _Capture()..live.value = _fifteenWords;
      await _open(tester, capture);
      capture.voice.value = 1;
      await tester.pump();
      expect(find.text('Got your voice'), findsOneWidget);
      expect(capture.finished, 0, reason: 'the finish moment shows first');
      await tester.pump(TeachVoiceView.autoAdvanceDelay);
      await tester.pumpAndSettle();
      expect(capture.finished, 1);
      expect(find.byType(VoiceProfilePage), findsNothing);
      await AnalyticsManager.flushPending(force: true);
      expect(events.propertiesOf('Voice Profile Capture Completed'), containsPair('auto', true));
    });

    testWidgets('a full voice bar finishes even when the server sends no words', (tester) async {
      // #27519: the bar fills from the Omi's own audio; when no live words come back, a reader who
      // talked must still be able to finish, and the sample is kept from the audio.
      final capture = _Capture()..server = ValueNotifier('');
      await _open(tester, capture);
      capture.live.value = _fifteenWords; // The phone's own words: display only.
      capture.voice.value = 1;
      await tester.pump();
      expect(find.text('Got your voice'), findsOneWidget);
      final continueButton = tester.widget<OmiButton>(find.byKey(const Key('first_memory_continue')));
      expect(continueButton.onPressed, isNotNull, reason: 'a full bar turns Continue on');
      await tester.pump(TeachVoiceView.autoAdvanceDelay);
      await tester.pumpAndSettle();
      expect(capture.finished, 1, reason: 'a full bar moves on by itself');
      await AnalyticsManager.flushPending(force: true);
      expect(events.propertiesOf('Voice Profile Capture Completed'), containsPair('words', 0));
    });

    testWidgets('a voice bar that is not full still needs Continue to wait', (tester) async {
      final capture = _Capture()..server = ValueNotifier('');
      await _open(tester, capture);
      capture.live.value = _fifteenWords;
      capture.voice.value = 0.9;
      await tester.pump();
      await tester.tap(find.byKey(const Key('first_memory_continue')));
      await tester.pump(TeachVoiceView.autoAdvanceDelay * 2);
      expect(capture.finished, 0);
    });

    testWidgets('a quiet speaker whose bar lags can still continue after plenty of words', (tester) async {
      final capture = _Capture();
      await _open(tester, capture);
      capture.live.value = List.filled(TeachVoiceView.voiceFallbackWords, 'word').join(' ');
      await tester.pump();
      await tester.tap(find.byKey(const Key('first_memory_continue')));
      await tester.pumpAndSettle();
      expect(capture.finished, 1);
    });

    testWidgets("the phone's own words alone do not count toward Continue; the server's do", (tester) async {
      final capture = _Capture()..server = ValueNotifier('');
      await _open(tester, capture);
      final plenty = List.filled(TeachVoiceView.voiceFallbackWords, 'word').join(' ');
      capture.live.value = plenty;
      await tester.pump();
      await tester.tap(find.byKey(const Key('first_memory_continue')));
      await tester.pump();
      expect(capture.finished, 0, reason: 'no server words yet');
      capture.server!.value = plenty;
      await tester.pump();
      await tester.tap(find.byKey(const Key('first_memory_continue')));
      await tester.pumpAndSettle();
      expect(capture.finished, 1);
    });
  });

  group('voice sample', () {
    // #27519: the bar is filled by the reader's own loud speech, so a full bar keeps the sample
    // even when no live words came back (the server checks the audio for speech itself).
    test('a full voice bar is kept with no server words; a short or quiet one needs words', () {
      const second = 16000 * 2;
      final full = PipelineActivationCapture.voiceTargetSeconds.toDouble();
      expect(PipelineActivationCapture.worthEnrolling(pcmBytes: 30 * second, voicedSeconds: full, words: 0), isTrue);
      expect(PipelineActivationCapture.worthEnrolling(pcmBytes: 30 * second, voicedSeconds: 4, words: 0), isFalse);
      expect(PipelineActivationCapture.worthEnrolling(pcmBytes: 30 * second, voicedSeconds: 4, words: 10), isTrue);
      expect(PipelineActivationCapture.worthEnrolling(pcmBytes: 3 * second, voicedSeconds: full, words: 40), isFalse);
    });

    for (final (hasSample, known) in [(true, true), (false, true), (true, false)]) {
      final learns = !hasSample || !known;
      test(
          'Continue with ${!known ? 'an unread profile' : hasSample ? 'a sample already' : 'no sample yet'}: '
          '${learns ? 'it is collected and sent' : 'nothing is collected or sent, it stays'}', () async {
        final directory = await Directory.systemTemp.createTemp('first-recording-sample-');
        final world = await CaptureReplayWorld.boot(
            tempDir: directory, pendantCodec: BleAudioCodec.pcm16, initialPrefs: {'uid': 'owner'});
        addTearDown(() async {
          await world.dispose();
          await directory.delete(recursive: true);
        });
        world.deviceConnection = ScriptedDeviceConnection();
        AnalyticsManager.resetForTesting();
        AnalyticsManager.configure(events);
        await AnalyticsManager.init();
        SharedPreferencesUtil().hasSpeakerProfile = hasSample;
        await world.controller
            .streamDeviceRecording(device: BtDevice(id: 'omi', name: 'Omi', type: DeviceType.omi, rssi: -40));
        await world.settle();
        final page = PipelineActivationCapture.withProviders(world.controller,
            ConversationProvider(isSignedIn: () => false), HomeProvider()..speakerProfileKnown = known,
            expectDevice: true);
        expect(await page.start(), ActivationStart.listening);
        for (var second = 0; second < 30; second++) {
          world.deviceConnection!.emitAudio(value: 32, payloadLength: 32000);
          await world.settle();
        }
        expect(page.voiceProgress.value, learns ? 1 : 0);
        await page.finish(timeout: const Duration(milliseconds: 100));
        await world.settle();
        await AnalyticsManager.flushPending(force: true);
        // Every upload, sent or failed, reports itself.
        final uploads = events.tracked.where((event) => event.$1.startsWith('Speech Profile'));
        expect(uploads, learns ? isNotEmpty : isEmpty);
        if (hasSample) expect(SharedPreferencesUtil().hasSpeakerProfile, isTrue);
      });
    }
  });

  group('FirstMemoryStep', () {
    testWidgets('shows the same view and reports under the onboarding names', (tester) async {
      final capture = _Capture()..live.value = _fifteenWords;
      bool? result;
      await tester.pumpWidget(_app(Scaffold(
        body:
            FirstMemoryStep(deviceConnected: false, onDone: ({required bool made}) => result = made, capture: capture),
      )));
      await tester.pump();
      expect(find.text('Tell Omi about your week'), findsOneWidget);
      expect(find.text('Keep talking…'), findsOneWidget);

      capture.voice.value = 1;
      await tester.pump();
      await tester.tap(find.byKey(const Key('first_memory_continue')));
      await tester.pump();
      expect(capture.finished, 1);
      expect(result, isTrue);
      await AnalyticsManager.flushPending(force: true);
      expect(events.propertiesOf('Onboarding First Memory Completed'), isNotNull);
      expect(events.propertiesOf('Onboarding First Memory Completed')!.containsKey('entry'), isFalse);
      expect(events.propertiesOf('Voice Profile Capture Completed'), isNull);
    });

    testWidgets('learns the voice when the profile could not be read', (tester) async {
      SharedPreferencesUtil().hasSpeakerProfile = true;
      await tester.pumpWidget(_app(ChangeNotifierProvider(
        create: (_) => HomeProvider(),
        child: Scaffold(
          body: FirstMemoryStep(deviceConnected: false, onDone: ({required bool made}) {}, capture: _Capture()),
        ),
      )));
      await tester.pump();
      expect(find.text('Keep talking…'), findsOneWidget);
    });

    testWidgets('keeps an existing voice profile', (tester) async {
      SharedPreferencesUtil().hasSpeakerProfile = true;
      await tester.pumpWidget(_app(Scaffold(
        body: FirstMemoryStep(deviceConnected: false, onDone: ({required bool made}) {}, capture: _Capture()),
      )));
      await tester.pump();
      expect(find.text('Tell Omi about your week'), findsOneWidget);
      expect(find.text('Keep talking…'), findsNothing);
    });

    group('with a voice sample already', () {
      late _Capture capture;
      bool? result;

      Future<void> open(WidgetTester tester) async {
        SharedPreferencesUtil().hasSpeakerProfile = true;
        capture = _Capture()..server = ValueNotifier('');
        result = null;
        await tester.pumpWidget(_app(Scaffold(
          body: FirstMemoryStep(
              deviceConnected: false, onDone: ({required bool made}) => result = made, capture: capture),
        )));
        await tester.pump();
      }

      bool canContinue(WidgetTester tester) =>
          tester.widget<OmiButton>(find.byKey(const Key('first_memory_continue'))).onPressed != null;

      String words(int count) => List.filled(count, 'word').join(' ');

      testWidgets("the phone's words alone turn Continue on at the same number of words", (tester) async {
        await open(tester);
        capture.live.value = words(TeachVoiceView.minWords - 1);
        await tester.pump();
        expect(canContinue(tester), isFalse);
        capture.live.value = words(TeachVoiceView.minWords);
        await tester.pump();
        expect(canContinue(tester), isTrue);
        await tester.tap(find.byKey(const Key('first_memory_continue')));
        await tester.pump();
        expect(capture.finished, 1);
        expect(result, isTrue);
        await AnalyticsManager.flushPending(force: true);
        expect(events.propertiesOf('Onboarding First Memory Completed'), containsPair('words', 0),
            reason: "the event still counts the server's words");
      });

      testWidgets('no words: Continue stays off, however long and loud', (tester) async {
        await open(tester);
        capture.voice.value = 1;
        await tester.pump(const Duration(minutes: 5));
        expect(canContinue(tester), isFalse);
        expect(capture.finished, 0);
      });

      testWidgets('silence or a restart of the recogniser never turns Continue off again', (tester) async {
        await open(tester);
        capture.live.value = words(TeachVoiceView.minWords);
        await tester.pump();
        capture.live.value = '';
        await tester.pump(const Duration(minutes: 1));
        expect(canContinue(tester), isTrue);
        capture.live.value = 'word';
        await tester.pump();
        expect(canContinue(tester), isTrue);
      });
    });

    testWidgets("without a voice sample the phone's words still do not count", (tester) async {
      final capture = _Capture()..server = ValueNotifier('');
      await tester.pumpWidget(_app(Scaffold(
        body: FirstMemoryStep(deviceConnected: false, onDone: ({required bool made}) {}, capture: capture),
      )));
      await tester.pump();
      capture.live.value = List.filled(TeachVoiceView.voiceFallbackWords, 'word').join(' ');
      await tester.pump();
      await tester.tap(find.byKey(const Key('first_memory_continue')));
      await tester.pump();
      expect(capture.finished, 0);
    });
  });
}

/// Asks for the microphone on the first start, listens on the next.
class _AskFirstCapture extends _Capture {
  int starts = 0;

  @override
  Future<ActivationStart> start() async => ++starts == 1 ? ActivationStart.needsMicrophone : ActivationStart.listening;
}

/// The live read, which a test can announce as changed.
class _Live extends ConversationsV3Provider {
  _Live() : super(fetchLive: () async => const ApiFailure(ApiProblem(ApiProblemKind.transport)), uid: () => 'u1');

  void changed() => notifyListeners();
}

/// An Omi conversation is running when the page opens; ending it lets the page listen.
class _RecordingCapture extends _Capture implements EndsRecordingInProgress {
  _RecordingCapture({this.endable = true, this.endSucceeds = true});

  bool endable;
  final bool endSucceeds;
  bool running = true;
  int starts = 0;
  int ended = 0;

  @override
  Future<ActivationStart> start() async {
    starts++;
    return running ? ActivationStart.busy : ActivationStart.listening;
  }

  @override
  bool get canEndRecordingInProgress => endable;

  @override
  Future<bool> endRecordingInProgress() async {
    ended++;
    if (endSucceeds) running = false;
    return endSucceeds;
  }
}
