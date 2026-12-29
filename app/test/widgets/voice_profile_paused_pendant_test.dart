import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/onboarding/first_memory/first_memory_step.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';
import 'package:omi/pages/voice_profile/voice_profile_page.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/services/capture/capture_mute_source.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/enums.dart';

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

class _Capture extends CaptureProvider {
  _Capture({
    RecordingState state = RecordingState.pause,
    this.source = 'omi',
    this.conversationStartedAt,
    this.resumeHandler,
    bool paused = true,
    bool callActive = false,
    bool pendantCallPaused = false,
    bool heard = false,
    bool hasPhoto = false,
  })  : _paused = paused,
        _callActive = callActive,
        _pendantCallPaused = pendantCallPaused,
        super(
          walService: _WalService(),
          connectivity: CaptureConnectivityBoundary(
            initiallyConnected: true,
            changes: const Stream.empty(),
            isConnected: () => true,
          ),
          bleListeners: _NoopBle(),
          inProgressConversationLoader: () async {},
          localSegmentStore: LocalSegmentStore.disabled(),
        ) {
    recordingState = state;
    if (heard) hear();
    if (hasPhoto) addPhoto();
  }

  String? source;
  DateTime? conversationStartedAt;
  Future<void> Function()? resumeHandler;
  void Function()? duringSuspend;
  bool _paused;
  final bool _callActive;
  final bool _pendantCallPaused;
  final List<String> calls = [];
  final List<CaptureMuteSource> resumeSources = [];

  @override
  String? get liveCaptureSource => source;

  @override
  DateTime? get liveTranscriptStartedAt => conversationStartedAt;

  @override
  bool get isPaused => _paused;

  @override
  bool get isCallActive => _callActive;

  @override
  bool get pendantPausedForCall => _pendantCallPaused;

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

  void addPhoto() {
    photos = [
      ConversationPhoto(
        id: 'p1',
        base64: '',
        description: 'whiteboard',
        createdAt: DateTime(2026, 12, 14),
      ),
    ];
  }

  void unpauseExternally() {
    _paused = false;
    recordingState = RecordingState.deviceRecord;
    notifyListeners();
  }

  @override
  Future<void> suspendBatchModeForOnboarding() async {
    calls.add('suspendBatch');
    await Future<void>.delayed(Duration.zero);
    duringSuspend?.call();
  }

  @override
  Future<void> restoreBatchModeAfterOnboarding() async {
    calls.add('restoreBatch');
  }

  @override
  Future<void> resumeCapture({CaptureMuteSource source = CaptureMuteSource.other}) async {
    calls.add('resumeCapture');
    resumeSources.add(source);
    if (resumeHandler != null) {
      await resumeHandler!();
      return;
    }
    _paused = false;
    recordingState = RecordingState.deviceRecord;
    notifyListeners();
  }
}

class _Events implements AnalyticsAdapter {
  final List<(String, Map<String, Object>)> tracked = [];
  bool _initialized = false;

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

PipelineActivationCapture _pipeline(
  _Capture capture, {
  bool standalone = true,
  String? ownedLiveId = 'live',
}) =>
    PipelineActivationCapture.withProviders(
      capture,
      ConversationProvider(isSignedIn: () => false),
      HomeProvider(),
      expectDevice: true,
      standalone: standalone,
      ownedLiveId: () => ownedLiveId,
    );

Widget _host(
  _Capture capture, {
  Widget? child,
  ConversationsV3Provider? live,
  TextScaler? textScaler,
  Brightness brightness = Brightness.light,
}) {
  final palette = OmiColors.forBrightness(brightness);
  OmiColors.active = palette;
  final app = MaterialApp(
    theme: buildOmiTheme(brightness: brightness),
    localizationsDelegates: AppLocalizations.localizationsDelegates,
    supportedLocales: AppLocalizations.supportedLocales,
    builder: textScaler == null
        ? null
        : (context, w) => MediaQuery(
              data: MediaQuery.of(context).copyWith(textScaler: textScaler),
              child: w!,
            ),
    home: child ??
        const VoiceProfilePage(
          entry: VoiceProfileEntry.home,
          deviceConnected: true,
        ),
  );
  return MultiProvider(
    providers: [
      ChangeNotifierProvider<CaptureProvider>.value(value: capture),
      ChangeNotifierProvider<ConversationProvider>.value(value: ConversationProvider(isSignedIn: () => false)),
      ChangeNotifierProvider<HomeProvider>.value(value: HomeProvider()),
      ChangeNotifierProvider<ConversationsV3Provider?>.value(value: live),
    ],
    child: app,
  );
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

  tearDown(() {
    OmiColors.active = OmiColors.forBrightness(Brightness.dark);
    AnalyticsManager.resetForTesting();
  });

  _registerUnitTests();
  _registerWidgetTests(() => events);
}

void _registerUnitTests() {
  group('PipelineActivationCapture paused pendant detection', () {
    test('paused pendant with no open conversation starts in paused and cancel touches nothing', () async {
      final capture = _Capture(state: RecordingState.pause, source: 'omi', paused: true);
      final page = _pipeline(capture);
      final result = await page.start();
      expect(result, ActivationStart.paused);
      expect(capture.calls, isEmpty, reason: 'must not suspend batch mode or change capture');
      await page.cancel();
      expect(capture.calls, isEmpty, reason: 'cancel before listening touches nothing');
    });

    test('pausedPendant excludes phone capture, call holds, and open conversations', () {
      expect(
        PipelineActivationCapture.pausedPendant(_Capture(state: RecordingState.pause, source: 'omi')),
        isTrue,
      );
      expect(
        PipelineActivationCapture.pausedPendant(_Capture(state: RecordingState.pause, source: 'phone')),
        isFalse,
      );
      expect(
        PipelineActivationCapture.pausedPendant(_Capture(state: RecordingState.pause, source: 'omi', callActive: true)),
        isFalse,
      );
      expect(
        PipelineActivationCapture.pausedPendant(
          _Capture(state: RecordingState.pause, source: 'omi', pendantCallPaused: true),
        ),
        isFalse,
      );
      expect(
        PipelineActivationCapture.pausedPendant(_Capture(state: RecordingState.pause, source: 'omi', heard: true)),
        isFalse,
      );
      expect(
        PipelineActivationCapture.pausedPendant(_Capture(state: RecordingState.pause, source: 'omi', hasPhoto: true)),
        isFalse,
      );
      expect(
        PipelineActivationCapture.pausedPendant(
          _Capture(state: RecordingState.pause, source: 'omi', conversationStartedAt: DateTime.now()),
        ),
        isFalse,
      );
      expect(
        PipelineActivationCapture.pausedPendant(_Capture(state: RecordingState.deviceRecord, source: 'omi')),
        isFalse,
      );
    });

    test('resumePausedCapture handles success, failure, and stuck-paused states cleanly', () async {
      final okCapture = _Capture(state: RecordingState.pause, source: 'omi', paused: true);
      final okPage = _pipeline(okCapture);
      expect(await okPage.resumePausedCapture(), isTrue);
      expect(okCapture.resumeSources, [CaptureMuteSource.deviceSettings]);
      expect(await okPage.start(), ActivationStart.listening);
      await okPage.cancel();

      final failCapture = _Capture(
        state: RecordingState.pause,
        source: 'omi',
        paused: true,
        resumeHandler: () async => throw StateError('BLE disconnected'),
      );
      expect(await _pipeline(failCapture).resumePausedCapture(), isFalse);

      final stuckCapture = _Capture(
        state: RecordingState.pause,
        source: 'omi',
        paused: true,
        resumeHandler: () async {},
      );
      expect(await _pipeline(stuckCapture).resumePausedCapture(), isFalse);
    });

    test('paused mid-conversation with segments stays busy', () async {
      final capture = _Capture(state: RecordingState.pause, source: 'omi', paused: true, heard: true);
      final page = _pipeline(capture);
      final result = await page.start();
      expect(result, ActivationStart.busy);
      await page.cancel();
      expect(capture.calls, isEmpty);
    });

    test('paused mid-conversation with photos stays busy', () async {
      final capture = _Capture(state: RecordingState.pause, source: 'omi', paused: true, hasPhoto: true);
      final page = _pipeline(capture);
      final result = await page.start();
      expect(result, ActivationStart.busy);
      await page.cancel();
      expect(capture.calls, isEmpty);
    });

    test('paused mid-conversation with liveTranscriptStartedAt stays busy', () async {
      final capture = _Capture(
        state: RecordingState.pause,
        source: 'omi',
        paused: true,
        conversationStartedAt: DateTime.now().subtract(const Duration(seconds: 5)),
      );
      final page = _pipeline(capture);
      final result = await page.start();
      expect(result, ActivationStart.busy);
      await page.cancel();
      expect(capture.calls, isEmpty);
    });

    test('pendant pausing while start awaits suspendBatch restores batch mode and yields paused', () async {
      final capture = _Capture(state: RecordingState.stop, source: null, paused: false);
      capture.duringSuspend = () {
        capture.recordingState = RecordingState.pause;
        capture.source = 'omi';
        capture._paused = true;
      };
      final page = _pipeline(capture);
      final result = await page.start();
      expect(result, ActivationStart.paused);
      expect(capture.calls, ['suspendBatch', 'restoreBatch']);
      await page.cancel();
      expect(capture.calls, ['suspendBatch', 'restoreBatch']);
    });
  });
}

void _registerWidgetTests(_Events Function() getEvents) {
  group('VoiceProfilePage paused pendant UI', () {
    testWidgets('shows paused notice and Resume Recording, then resumes into listening on tap', (tester) async {
      final gate = Completer<void>();
      late _Capture capture;
      capture = _Capture(
        state: RecordingState.pause,
        source: 'omi',
        paused: true,
        resumeHandler: () async {
          await gate.future;
          capture._paused = false;
          capture.recordingState = RecordingState.deviceRecord;
          capture.notifyListeners();
        },
      );

      await tester.pumpWidget(_host(capture));
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('voice_profile_paused')), findsOneWidget);
      expect(find.text('Your Omi is paused. Resume recording to teach Omi your voice.'), findsOneWidget);
      expect(find.byKey(const Key('voice_profile_resume_recording')), findsOneWidget);
      expect(find.text('Resume Recording'), findsOneWidget);
      expect(find.byKey(const Key('voice_profile_recording_in_progress')), findsNothing);
      expect(find.byKey(const Key('voice_profile_end_and_teach')), findsNothing);
      expect(find.byKey(const Key('first_memory_continue')), findsNothing);
      expect(find.byKey(const Key('first_memory_skip')), findsOneWidget);
      expect(find.textContaining('Just talk'), findsNothing);

      // Tap Resume Recording -> shows loading and ignores duplicate taps.
      await tester.tap(find.byKey(const Key('voice_profile_resume_recording')));
      await tester.pump();
      expect(capture.resumeSources, [CaptureMuteSource.deviceSettings]);
      final loadingButton = tester.widget<OmiButton>(find.byKey(const Key('voice_profile_resume_recording')));
      expect(loadingButton.isLoading, isTrue);

      await tester.tap(find.byKey(const Key('voice_profile_resume_recording')));
      await tester.pump();
      expect(capture.resumeSources, hasLength(1), reason: 'duplicate tap while loading is ignored');

      // Resume succeeds -> transitions cleanly into listening.
      gate.complete();
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('voice_profile_paused')), findsNothing);
      expect(find.byKey(const Key('voice_profile_resume_recording')), findsNothing);
      expect(find.byKey(const Key('first_memory_continue')), findsOneWidget);
      expect(find.text('Keep talking…'), findsOneWidget);

      await AnalyticsManager.flushPending(force: true);
      final started = getEvents().tracked.where((e) => e.$1 == 'Voice Profile Capture Started').toList();
      expect(started, hasLength(1));
      expect(started.single.$2, containsPair('result', 'paused'));
    });

    testWidgets('resume failure shows error and clears loading so reader can retry or Skip', (tester) async {
      var fail = true;
      late _Capture capture;
      capture = _Capture(
        state: RecordingState.pause,
        source: 'omi',
        paused: true,
        resumeHandler: () async {
          if (fail) throw StateError('BLE disconnected');
          capture._paused = false;
          capture.recordingState = RecordingState.deviceRecord;
          capture.notifyListeners();
        },
      );

      await tester.pumpWidget(_host(capture));
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const Key('voice_profile_resume_recording')));
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('voice_profile_paused')), findsOneWidget);
      expect(find.text("Couldn't resume recording. Try again."), findsOneWidget);
      final button = tester.widget<OmiButton>(find.byKey(const Key('voice_profile_resume_recording')));
      expect(button.isLoading, isFalse, reason: 'loading clears on failure for retry');

      // Retry succeeds.
      fail = false;
      await tester.tap(find.byKey(const Key('voice_profile_resume_recording')));
      await tester.pumpAndSettle();
      expect(capture.calls, contains('resumeCapture'));
      expect(find.byKey(const Key('first_memory_continue')), findsOneWidget);
    });

    testWidgets('paused mid-conversation stays on busy with Skip only and does not offer Resume Recording',
        (tester) async {
      final capture = _Capture(
        state: RecordingState.pause,
        source: 'omi',
        paused: true,
        heard: true,
      );
      await tester.pumpWidget(_host(capture));
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('voice_profile_recording_in_progress')), findsOneWidget);
      expect(find.textContaining('Open it at the top of Home and tap End Conversation'), findsOneWidget);
      expect(find.byKey(const Key('voice_profile_paused')), findsNothing);
      expect(find.byKey(const Key('voice_profile_resume_recording')), findsNothing);
      expect(find.byKey(const Key('voice_profile_end_and_teach')), findsNothing);
      expect(find.byKey(const Key('first_memory_skip')), findsOneWidget);
    });

    testWidgets('paused mid-conversation with liveTranscriptStartedAt stays on busy', (tester) async {
      final capture = _Capture(
        state: RecordingState.pause,
        source: 'omi',
        paused: true,
        conversationStartedAt: DateTime.now().subtract(const Duration(seconds: 5)),
      );
      await tester.pumpWidget(_host(capture));
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('voice_profile_recording_in_progress')), findsOneWidget);
      expect(find.byKey(const Key('voice_profile_paused')), findsNothing);
      expect(find.byKey(const Key('voice_profile_resume_recording')), findsNothing);
    });

    testWidgets('streaming open conversation still shows End Conversation and Teach', (tester) async {
      final capture = _Capture(
        state: RecordingState.deviceRecord,
        source: 'omi',
        paused: false,
        heard: true,
      );
      await tester.pumpWidget(
        _host(
          capture,
          child: VoiceProfilePage(
            entry: VoiceProfileEntry.home,
            deviceConnected: true,
            capture: _pipeline(capture, ownedLiveId: 'live'),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('voice_profile_recording_in_progress')), findsOneWidget);
      expect(find.byKey(const Key('voice_profile_end_and_teach')), findsOneWidget);
      expect(find.text('End Conversation and Teach'), findsOneWidget);
      expect(find.byKey(const Key('voice_profile_resume_recording')), findsNothing);
    });

    testWidgets('active phone recording still shows busy notice with Skip only', (tester) async {
      final capture = _Capture(
        state: RecordingState.record,
        source: 'phone',
        paused: false,
      );
      await tester.pumpWidget(_host(capture));
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('voice_profile_recording_in_progress')), findsOneWidget);
      expect(find.textContaining('Open it at the top of Home and tap End Conversation'), findsOneWidget);
      expect(find.byKey(const Key('voice_profile_resume_recording')), findsNothing);
      expect(find.byKey(const Key('voice_profile_end_and_teach')), findsNothing);
      expect(find.byKey(const Key('first_memory_skip')), findsOneWidget);
    });

    testWidgets('external unpause while staying on VoiceProfilePage moves into listening automatically',
        (tester) async {
      final capture = _Capture(state: RecordingState.pause, source: 'omi', paused: true);
      await tester.pumpWidget(_host(capture));
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('voice_profile_paused')), findsOneWidget);
      expect(find.byKey(const Key('voice_profile_resume_recording')), findsOneWidget);

      capture.unpauseExternally();
      await tester.pumpAndSettle();

      expect(capture.resumeSources, isEmpty, reason: 'external unpause must not send a second resumeCapture');
      expect(find.byKey(const Key('voice_profile_paused')), findsNothing);
      expect(find.byKey(const Key('first_memory_continue')), findsOneWidget);
      expect(find.text('Keep talking…'), findsOneWidget);
    });

    testWidgets('AX5 largest text size renders paused state cleanly with zero overflow on small phone', (tester) async {
      tester.view.physicalSize = const Size(320, 568);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);

      final capture = _Capture(state: RecordingState.pause, source: 'omi', paused: true);
      await tester.pumpWidget(_host(capture, textScaler: const TextScaler.linear(3.1)));
      await tester.pumpAndSettle();

      expect(tester.takeException(), isNull);
      expect(find.byKey(const Key('voice_profile_paused')), findsOneWidget);
      expect(find.byKey(const Key('voice_profile_resume_recording')), findsOneWidget);
      expect(find.byKey(const Key('first_memory_skip')), findsOneWidget);
      expect(find.byKey(const Key('voice_profile_resume_recording')).hitTestable(), findsOneWidget);
      expect(find.byKey(const Key('first_memory_skip')).hitTestable(), findsOneWidget);
    });

    testWidgets('FirstMemoryStep also handles paused pendant cleanly, including at AX5', (tester) async {
      tester.view.physicalSize = const Size(320, 568);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);

      final capture = _Capture(state: RecordingState.pause, source: 'omi', paused: true);
      await tester.pumpWidget(
        _host(
          capture,
          textScaler: const TextScaler.linear(3.1),
          child: Scaffold(
            body: FirstMemoryStep(deviceConnected: true, onDone: ({required bool made}) {}),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(tester.takeException(), isNull);
      expect(find.byKey(const Key('voice_profile_paused')), findsOneWidget);
      expect(find.byKey(const Key('voice_profile_resume_recording')), findsOneWidget);
      await tester.tap(find.byKey(const Key('voice_profile_resume_recording')));
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.byKey(const Key('first_memory_continue')), findsOneWidget);
    });
  });
}
