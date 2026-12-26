import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations_v3.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_detail_chip.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_detail_header.dart';
import 'package:omi/pages/conversations/widgets/conversation_list_item.dart';
import 'package:omi/pages/conversations/widgets/live_conversation_end_button.dart';
import 'package:omi/pages/conversations/widgets/live_conversation_pause_button.dart';
import 'package:omi/pages/conversations/widgets/live_running_length.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/folder_provider.dart';
import 'package:omi/services/capture/capture_external_actions.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/reliability_experiments.dart';

import '../helpers/home_fixture_env.dart';
import '../support/surface_render.dart';

/// Review renders: `--dart-define=SURFACE_RENDER_THEME=light` draws the light palette.
const _renderLight = String.fromEnvironment('SURFACE_RENDER_THEME') == 'light';

const _row = Key('conversation_row_live_length');
const _liveChip = Key('conversation_when_live');
const _finishedChip = Key('conversation_when');

class _LocalCapture extends CaptureProvider {
  _LocalCapture(this.start, this.recordingId, {this.windowStart})
      : super(
          externalActions: const NoopCaptureExternalActions(),
          inProgressConversationLoader: () async {},
          localSegmentStore: LocalSegmentStore.disabled(),
        );

  // Listen rotates its ID while the client capture continues. Pausing retires the socket.
  @override
  String? activeRecordingId = 'initial-client-recording';

  @override
  Iterable<String> locallyReceivedSegmentIds = const [];

  bool closed = false;
  @override
  bool hasClosedServerRecording(String id) => closed && id == recordingId;

  Future<void> setPaused(bool value) async {
    await applyReconnectMute(deviceMuted: value);
    notifyListeners();
  }

  bool _pending = false;
  @override
  bool get pausePending => _pending;
  set pausePending(bool value) {
    _pending = value;
    notifyListeners();
  }

  final DateTime start;
  final DateTime? windowStart;
  final String recordingId;

  @override
  String? get liveCaptureSource => 'omi';
  @override
  DateTime? get liveCaptureStartedAt => start;
  @override
  DateTime? get liveWindowStartedAt => windowStart ?? start;
  @override
  String? get verifiedLiveServerRecordingId => isPaused ? null : recordingId;
}

ServerConversation _conversation(DateTime start,
        {required bool live, required bool hasSegments, bool startKnown = true, String? uploadDevice}) =>
    ServerConversation.fromJson({
      'id': 'synthetic-live',
      'created_at': start.toIso8601String(),
      'started_at': startKnown ? start.toIso8601String() : null,
      'finished_at': start.add(const Duration(seconds: 5)).toIso8601String(),
      'source': 'omi',
      'status': live ? 'in_progress' : 'completed',
      'structured': {'title': live ? '' : 'Morning walk', 'overview': ''},
      'transcript_segments': [
        if (hasSegments)
          {'id': 'synthetic-segment', 'text': 'A morning walk.', 'start': 0.0, 'end': 159.0, 'is_user': true},
      ],
      'kind': 'conversation',
      'tile_state': live ? 'live' : 'done',
      'v3_recording_ids': [uploadDevice == null ? 'synthetic-recording' : 'uploaded-file'],
      if (uploadDevice != null) 'v3_capture_device_id': uploadDevice,
    });

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(() async {
    Env.init(HomeFixtureEnv());
    await loadSurfaceRenderFonts();
  });
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'fixture-only'});
    await SharedPreferencesUtil.init();
    ExperimentalDesign.debugOverride = true;
  });
  tearDown(() => ExperimentalDesign.debugOverride = null);

  Future<void> exercise(
    WidgetTester tester, {
    required bool local,
    required bool live,
    (String home, String detail)? screenshots,
    bool startKnown = true,
    bool checkPause = false,
    String? uploadDevice,
    bool rolled = false,
    bool silentAfterRoll = false,
  }) async {
    final originalNow = LiveRunningLength.now;
    LiveRunningLength.now = tester.binding.clock.now;
    addTearDown(() => LiveRunningLength.now = originalNow);
    final now = LiveRunningLength.now();
    final serverStart = now.subtract(const Duration(seconds: 12));
    if (uploadDevice != null) {
      ReliabilityExperiments.overrideForTesting({'end_button_by_device'});
      addTearDown(() => ReliabilityExperiments.overrideForTesting(null));
      final own = LiveConversationEndButton.ownDeviceId;
      LiveConversationEndButton.ownDeviceId = () => 'ios_here';
      addTearDown(() => LiveConversationEndButton.ownDeviceId = own);
    }
    final home = _conversation(serverStart,
        live: live, hasSegments: !startKnown, startKnown: startKnown, uploadDevice: uploadDevice);
    final details = _conversation(
      live ? serverStart.subtract(const Duration(seconds: 4)) : serverStart,
      live: live,
      hasSegments: true,
      startKnown: startKnown,
      uploadDevice: uploadDevice,
    );
    // A rolled capture streamed through an earlier conversation's close 5s ago: the recording is
    // older, and the server's 12s start predates that close, so the conversation began at the close.
    final capture = _LocalCapture(
      now.subtract(Duration(minutes: rolled ? 112 : 2, seconds: 39)),
      uploadDevice != null ? 'listen' : (local ? 'synthetic-recording' : 'other-recording'),
      // A silent gap after the roll: the server's 12s start is later than the 10-minute-old close.
      windowStart: rolled ? now.subtract(Duration(seconds: silentAfterRoll ? 600 : 5)) : null,
    );
    // A previous local segment can still appear on detail when the latest speech came from another phone.
    if (uploadDevice != null) capture.locallyReceivedSegmentIds = const ['synthetic-segment'];
    final v3 = ConversationsV3Provider(
      uid: () => 'fixture-only',
      cached: 'fixture-only:1',
      fetchLive: () async => ApiSuccess(ConversationsLiveRead(v3: true, conversation: live ? home : null)),
    );
    final conversations = ConversationProvider(isSignedIn: () => false)..conversations = [home];
    final detail = ConversationDetailProvider()
      ..selectedDate = serverStart
      ..setCachedConversation(details);
    final folders = FolderProvider();
    addTearDown(() {
      folders.dispose();
      detail.dispose();
      conversations.dispose();
      v3.dispose();
      capture.dispose();
    });
    await v3.refresh();

    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(393, 852);
    addTearDown(tester.view.reset);
    OmiColors.active = _renderLight ? OmiPalette.light : OmiPalette.dark;
    addTearDown(() => OmiColors.active = OmiPalette.light);

    final row =
        ConversationListItem(conversation: home, date: serverStart, conversationIdx: 0, fromHomeLiveSlot: checkPause);
    final chip = ConversationDetailHeader(onOpenRecordings: (_) {});
    Future<void> show(List<Widget> children) async {
      debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
      try {
        await tester.pumpWidget(RepaintBoundary(
          child: MultiProvider(
            providers: [
              ChangeNotifierProvider<CaptureProvider>.value(value: capture),
              ChangeNotifierProvider<ConversationProvider>.value(value: conversations),
              ChangeNotifierProvider<ConversationDetailProvider>.value(value: detail),
              ChangeNotifierProvider<ConversationsV3Provider>.value(value: v3),
              ChangeNotifierProvider<FolderProvider>.value(value: folders),
            ],
            child: MaterialApp(
              debugShowCheckedModeBanner: false,
              theme: buildOmiTheme(brightness: _renderLight ? Brightness.light : Brightness.dark),
              localizationsDelegates: AppLocalizations.localizationsDelegates,
              supportedLocales: AppLocalizations.supportedLocales,
              home: Scaffold(
                body: SafeArea(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: children,
                  ),
                ),
              ),
            ),
          ),
        ));
        await tester.pump();
        expect(tester.takeException(), isNull);
      } finally {
        debugDefaultTargetPlatformOverride = null;
      }
    }

    await show([row, chip, if (checkPause) LiveConversationPauseButton(conversation: details)]);
    if (live) {
      void expectBoth(String value) {
        expect(tester.widget<Text>(find.byKey(_row)).data, 'Live · $value');
        expect(tester.widget<ConversationDetailChip>(find.byKey(_liveChip)).label, 'Live · $value');
      }

      expectBoth(silentAfterRoll ? '12s' : (rolled ? '5s' : (local || !startKnown ? '2m 39s' : '12s')));
      await tester.pump(const Duration(seconds: 1));
      expectBoth(silentAfterRoll ? '13s' : (rolled ? '6s' : (local ? '2m 40s' : (startKnown ? '13s' : '2m 39s'))));
      if (checkPause) {
        final canPause = local || uploadDevice == 'ios_here';
        expect(find.byKey(const Key('live_conversation_pause')), canPause ? findsOneWidget : findsNothing);
        expect(capture.activeRecordingId, isNot(capture.verifiedLiveServerRecordingId));
        await tester.runAsync(() => capture.setPaused(true));
        expect(capture.verifiedLiveServerRecordingId, isNull);
        await tester.pump();
        void expectPaused() {
          expect(tester.widget<Text>(find.byKey(_row)).data, 'Paused');
          expect(tester.widget<ConversationDetailChip>(find.byKey(_liveChip)).label, 'Paused');
          expect(find.text('Listening'), findsNothing);
          expect(find.byIcon(Icons.play_arrow_rounded), findsOneWidget);
          expect(find.byKey(const Key('conversation_tile_live')), findsNothing);
        }

        if (canPause) {
          if (local) await writeSurfaceRender(tester, '005-mobile-ios-paused');
          expectPaused();

          // The pendant has not confirmed it, so it may still record.
          capture.pausePending = true;
          await tester.pump();
          expect(tester.widget<Text>(find.byKey(_row)).data, 'Waiting for device…');
          expect(tester.widget<ConversationDetailChip>(find.byKey(_liveChip)).label, 'Waiting for device…');
          expect(find.text('Paused'), findsNothing);
          expect(find.byIcon(Icons.pause_rounded), findsNothing);
          expect(find.byIcon(Icons.play_arrow_rounded), findsOneWidget, reason: 'Resume stays in reach');
          if (local) await writeSurfaceRender(tester, '006-mobile-ios-pause-pending');
          capture.pausePending = false;
          await tester.pump();
          expectPaused();
          await tester.pump(const Duration(seconds: 9));
          expectPaused();
          await tester.runAsync(() => capture.setPaused(false));
          await tester.pump();
          expectBoth(local ? '2m 49s' : '22s');
          await tester.pump(const Duration(seconds: 1));
          expectBoth(local ? '2m 50s' : '23s');
        } else {
          expect(find.byKey(const Key('live_conversation_pause')), findsNothing);
          expectBoth('13s');
          await tester.pump(const Duration(seconds: 1));
          expectBoth('14s');
        }
      }
      if (screenshots != null) {
        await show([row]);
        await writeSurfaceRender(tester, screenshots.$1);
        await show([chip]);
        await writeSurfaceRender(tester, screenshots.$2);
      }
    } else {
      expect(find.byKey(_row), findsNothing);
      expect(find.byKey(_liveChip), findsNothing);
      expect(find.textContaining('5s'), findsOneWidget);
      expect(tester.widget<ConversationDetailChip>(find.byKey(_finishedChip)).label, endsWith('2m 39s'));
      await tester.pump(const Duration(seconds: 1));
      expect(find.textContaining('5s'), findsOneWidget);
      expect(tester.widget<ConversationDetailChip>(find.byKey(_finishedChip)).label, endsWith('2m 39s'));
    }
  }

  testWidgets(
      'Home and detail tick from the verified local start with Experimental Design enabled',
      (tester) => exercise(tester,
          local: true,
          live: true,
          screenshots: ('003-mobile-ios-home-live-timer', '004-mobile-ios-detail-live-timer')));

  testWidgets(
      'a recording that streamed through an earlier close counts from that close, not its own start',
      (tester) => exercise(tester,
          local: true,
          live: true,
          rolled: true,
          screenshots: ('001-mobile-ios-home-live-after-close', '002-mobile-ios-detail-live-after-close')));

  testWidgets('after a close and a silent gap the server\'s later start wins over the stale close',
      (tester) => exercise(tester, local: true, live: true, rolled: true, silentAfterRoll: true));

  test('pause proof is scoped to the account, capture and open server recording', () async {
    final capture = _LocalCapture(DateTime.utc(2026), 'rotated');
    addTearDown(capture.dispose);
    await capture.setPaused(true);
    expect(capture.pausedServerRecordingId, 'rotated');
    SharedPreferencesUtil().uid = 'another-owner';
    expect(capture.pausedServerRecordingId, isNull);
    SharedPreferencesUtil().uid = 'fixture-only';
    final client = capture.activeRecordingId;
    capture.activeRecordingId = 'next-client';
    expect(capture.pausedServerRecordingId, isNull);
    capture.activeRecordingId = client;
    expect(capture.pausedServerRecordingId, 'rotated');
    capture.closed = true;
    expect(capture.pausedServerRecordingId, isNull);
  });

  testWidgets('this phone uploaded the speech as a file, so Paused and Resume survive Listen teardown',
      (tester) => exercise(tester, local: false, live: true, checkPause: true, uploadDevice: 'ios_here'));

  testWidgets('another phone uploaded the speech, so a stale segment cannot claim its live clock',
      (tester) => exercise(tester, local: false, live: true, checkPause: true, uploadDevice: 'ios_elsewhere'));

  testWidgets('pause replaces both local clocks until resume',
      (tester) => exercise(tester, local: true, live: true, checkPause: true));

  testWidgets('a local pause leaves another device’s clocks running',
      (tester) => exercise(tester, local: false, live: true, checkPause: true));

  testWidgets('another device uses the same server start on both surfaces',
      (tester) => exercise(tester, local: false, live: true));

  testWidgets('a missing start falls back to the stored speech duration',
      (tester) => exercise(tester, local: false, live: true, startKnown: false));

  testWidgets('completed conversations retain their stored duration rules',
      (tester) => exercise(tester, local: true, live: false));
}
