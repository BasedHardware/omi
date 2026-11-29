// The detail player's transport: playback speed (kept across conversations), back/forward 15 s
// on the heard-audio clock, and the Back to Current pill while audio plays.
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/audio.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/providers/conversation_provider.dart' show conversationLocalDayKey;
import 'package:omi/utils/audio/audio_timeline_mapper.dart';
import 'package:omi/utils/audio/conversation_playback_controller.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/widgets/conversation_bottom_bar.dart';
import 'package:omi/widgets/transcript.dart';

final _start = DateTime.utc(2026, 11, 28, 9);

TranscriptSegment _segment(String id, double start, double end) => TranscriptSegment(
      id: id,
      text: 'Words for $id',
      speaker: 'SPEAKER_00',
      isUser: false,
      personId: null,
      start: start,
      end: end,
      translations: [],
    );

ServerConversation _conversation(String id, List<TranscriptSegment> segments) => ServerConversation(
      id: id,
      createdAt: _start,
      startedAt: _start,
      structured: Structured('A call', ''),
      audioFiles: [
        AudioFile(id: 'a', uid: 'u', conversationId: id, chunkTimestamps: const [], duration: 420, startedAt: _start),
      ],
      transcriptSegments: segments,
    );

/// A dense artifact whose spans run artifact seconds 1:1 with wall seconds inside each span.
ApiResult<AudioUrlsResponse> _dense(List<ConversationAudioSpan> spans) => ApiSuccess(
      AudioUrlsResponse(
        files: [
          AudioFileUrlInfo(id: 'a', status: 'pending', signedUrl: null, contentType: null, duration: 420),
        ],
        conversationAudio: ConversationAudioUrlInfo(
          status: 'cached',
          signedUrl: 'https://audio.test/conversation.mp3',
          capturedDuration: spans.last.artifactEnd,
          spans: spans,
        ),
      ),
    );

const _oneSpan = [ConversationAudioSpan(fileId: 'a', wallOffset: 0, artifactOffset: 0, len: 120)];

/// Wall 0–60 is artifact 0–60; wall 360–420 is artifact 60–120 (a five-minute gap collapsed).
const _gapSpans = [
  ConversationAudioSpan(fileId: 'a', wallOffset: 0, artifactOffset: 0, len: 60),
  ConversationAudioSpan(fileId: 'b', wallOffset: 360, artifactOffset: 60, len: 60),
];

/// Stands in for the native just_audio player: records seek/play/pause/speed calls and emits
/// deterministic position/state events.
class _FakeAudioDevice {
  final calls = <String>[];
  MockStreamHandlerEventSink? events;
  MockStreamHandlerEventSink? data;
  bool playing = false;
  double positionSec = 0;

  void emit({bool? playing, double? positionSec, bool reportPlaying = true}) {
    if (positionSec != null) this.positionSec = positionSec;
    if (playing != null) this.playing = playing;
    // speed 0 pins the reported position; createPositionStream would otherwise interpolate.
    if (reportPlaying) data?.success({'playing': this.playing, 'speed': 0.0});
    events?.success({
      'processingState': 3,
      'updateTime': DateTime.now().millisecondsSinceEpoch,
      'updatePosition': (this.positionSec * 1e6).toInt(),
      'bufferedPosition': (this.positionSec * 1e6).toInt(),
      'duration': 1200000000,
      'icyMetadata': null,
      'currentIndex': null,
    });
  }
}

void _fakeAudioPlatform(WidgetTester tester, _FakeAudioDevice fake) {
  final messenger = tester.binding.defaultBinaryMessenger;
  messenger.setMockMethodCallHandler(const MethodChannel('com.ryanheise.audio_session'), (call) async {
    return call.method == 'setActive' ? true : null;
  });
  messenger.setMockMethodCallHandler(const MethodChannel('com.ryanheise.just_audio.methods'), (call) async {
    if (call.method != 'init') return <String, dynamic>{};
    final id = (call.arguments as Map)['id'] as String;
    messenger.setMockMethodCallHandler(MethodChannel('com.ryanheise.just_audio.methods.$id'), (call) async {
      final args = call.arguments as Map?;
      switch (call.method) {
        case 'load':
          fake.calls.add('load');
          fake.emit();
          return {'duration': 1200000000};
        case 'seek':
          fake.positionSec = ((args?['position'] as int?) ?? 0) / 1e6;
          fake.calls.add('seek:${fake.positionSec.toStringAsFixed(3)}');
          fake.emit(reportPlaying: false);
          return <String, dynamic>{};
        case 'play':
          fake.calls.add('play');
          fake.emit(playing: true);
          return <String, dynamic>{};
        case 'pause':
          fake.calls.add('pause');
          fake.emit(playing: false);
          return <String, dynamic>{};
        case 'setSpeed':
          fake.calls.add('speed:${args?['speed']}');
          return <String, dynamic>{};
        default:
          return <String, dynamic>{};
      }
    });
    for (final stream in ['events', 'data']) {
      messenger.setMockStreamHandler(
        EventChannel('com.ryanheise.just_audio.$stream.$id'),
        MockStreamHandler.inline(
          onListen: (_, sink) {
            if (stream == 'events') {
              fake.events = sink;
            } else {
              fake.data = sink;
            }
          },
        ),
      );
    }
    return null;
  });
}

/// The detail page's composition: one controller shared by a real transcript and a real bar.
Future<ConversationPlaybackController> _pumpDetail(
  WidgetTester tester,
  ServerConversation conversation, {
  required List<ConversationAudioSpan> spans,
  required _FakeAudioDevice fake,
}) async {
  _fakeAudioPlatform(tester, fake);
  final controller = ConversationPlaybackController()..updateSegments(conversation.transcriptSegments);
  addTearDown(controller.dispose);
  final provider = ConversationDetailProvider()
    ..selectedDate = conversationLocalDayKey(conversation.createdAt)
    ..setCachedConversation(conversation);
  addTearDown(provider.dispose);
  await tester.pumpWidget(
    MaterialApp(
      localizationsDelegates: const [
        AppLocalizations.delegate,
        GlobalMaterialLocalizations.delegate,
        GlobalWidgetsLocalizations.delegate,
        GlobalCupertinoLocalizations.delegate,
      ],
      supportedLocales: AppLocalizations.supportedLocales,
      home: ChangeNotifierProvider<ConversationDetailProvider>.value(
        value: provider,
        child: Scaffold(
          body: Column(
            children: [
              Expanded(
                child: ListenableBuilder(
                  listenable: controller,
                  builder: (context, _) => TranscriptWidget(
                    segments: conversation.transcriptSegments,
                    isConversationDetail: true,
                    followLatest: false,
                    horizontalMargin: false,
                    bottomMargin: 150,
                    currentSegmentId: controller.currentSegmentId,
                    followTargetSegmentId: controller.followTargetSegmentId,
                    followCurrentSegment:
                        controller.isFollowing && (controller.isPlaying || controller.followRequest > 0),
                    playbackFollowRequest: controller.followRequest,
                    onUserScroll: controller.suspendFollowing,
                    onTopVisibleSegmentChanged: controller.readerMovedTo,
                  ),
                ),
              ),
              ConversationBottomBar(
                key: ValueKey('bar-${conversation.id}'),
                mode: ConversationBottomBarMode.detail,
                selectedTab: ConversationTab.transcript,
                onTabSelected: (_) {},
                onStopPressed: () {},
                conversation: conversation,
                fetchAudioUrls: (_) async => _dense(spans),
                playbackController: controller,
              ),
            ],
          ),
        ),
      ),
    ),
  );
  await tester.pump();
  return controller;
}

/// Mock channel replies and stream events settle on the real async queue.
Future<void> _flush(WidgetTester tester, [int rounds = 6]) async {
  for (var i = 0; i < rounds; i++) {
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 10)));
    await tester.pump();
  }
}

/// just_audio's position stream keeps a periodic timer until the player is disposed.
Future<void> _remove(WidgetTester tester) async {
  await tester.pumpWidget(const SizedBox());
  await tester.pump(const Duration(milliseconds: 200));
}

Future<void> _play(WidgetTester tester, _FakeAudioDevice fake) async {
  await tester.tap(find.bySemanticsLabel('Play'));
  await _flush(tester);
  expect(fake.calls, contains('play'));
}

List<double> _seeks(List<String> calls) => [
      for (final c in calls)
        if (c.startsWith('seek:')) double.parse(c.substring(5)),
    ];

final _lines = [for (var i = 0; i < 12; i++) _segment('seg$i', i * 10.0, i * 10.0 + 8)];

void main() {
  setUpAll(() {
    TestWidgetsFlutterBinding.ensureInitialized();
    PlatformManager.initializeForLocalHarness();
  });

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  group('playback speed', () {
    testWidgets('the speed and skip row appears once the audio loads', (tester) async {
      final fake = _FakeAudioDevice();
      await _pumpDetail(tester, _conversation('c1', _lines), spans: _oneSpan, fake: fake);
      expect(find.byKey(const Key('detail_audio_transport')), findsNothing, reason: 'nothing to skip before audio');

      await _play(tester, fake);
      expect(find.byKey(const Key('detail_audio_transport')), findsOneWidget);
      expect(find.text('1×'), findsOneWidget);
      expect(find.bySemanticsLabel('Back 15 seconds'), findsOneWidget);
      expect(find.bySemanticsLabel('Forward 15 seconds'), findsOneWidget);
      await _remove(tester);
    });

    testWidgets('choosing a speed applies it to the player and remembers it', (tester) async {
      final fake = _FakeAudioDevice();
      await _pumpDetail(tester, _conversation('c1', _lines), spans: _oneSpan, fake: fake);
      await _play(tester, fake);

      await tester.tap(find.byKey(const Key('detail_audio_speed')));
      await tester.pumpAndSettle();
      expect(find.text('Playback Speed'), findsOneWidget);
      for (final label in ['0.75×', '1×', '1.25×', '1.5×', '1.75×', '2×']) {
        expect(find.text(label), findsWidgets, reason: '$label is offered');
      }

      await tester.tap(find.byKey(const Key('detail_audio_speed_1.5')));
      await tester.pumpAndSettle();
      await _flush(tester);
      expect(find.text('Playback Speed'), findsNothing, reason: 'picking a speed closes the sheet');
      expect(fake.calls, contains('speed:1.5'));
      expect(SharedPreferencesUtil().playbackSpeed, 1.5);
      expect(find.text('1.5×'), findsOneWidget);
      await _remove(tester);
    });

    testWidgets('the remembered speed carries to the next conversation', (tester) async {
      SharedPreferencesUtil().playbackSpeed = 1.75;
      final fake = _FakeAudioDevice();
      await _pumpDetail(tester, _conversation('c2', _lines), spans: _oneSpan, fake: fake);
      await _play(tester, fake);
      expect(fake.calls, contains('speed:1.75'));
      expect(find.text('1.75×'), findsOneWidget);
      await _remove(tester);
    });

    testWidgets('at 2x the playhead and the current line still follow the reported position', (tester) async {
      SharedPreferencesUtil().playbackSpeed = 2.0;
      final fake = _FakeAudioDevice();
      final controller = await _pumpDetail(tester, _conversation('c3', _lines), spans: _oneSpan, fake: fake);
      await _play(tester, fake);
      expect(fake.calls, contains('speed:2.0'));

      fake.emit(playing: true, positionSec: 75);
      await _flush(tester);
      await tester.pump(const Duration(milliseconds: 500));
      expect(controller.wallPosition.value, 75);
      expect(controller.currentSegmentId, 'seg7');
      expect(find.byKey(const ValueKey('transcript_current_seg7')), findsOneWidget);
      await _remove(tester);
    });
  });

  group('skip', () {
    testWidgets('back and forward move 15 s of heard audio and clamp at both ends', (tester) async {
      final fake = _FakeAudioDevice();
      await _pumpDetail(tester, _conversation('c4', _lines), spans: _oneSpan, fake: fake);
      await _play(tester, fake);

      fake.emit(playing: true, positionSec: 40);
      await _flush(tester);
      fake.calls.clear();
      await tester.tap(find.byKey(const Key('detail_audio_skip_back')));
      await _flush(tester);
      await tester.tap(find.byKey(const Key('detail_audio_skip_forward')));
      await _flush(tester);
      await tester.tap(find.byKey(const Key('detail_audio_skip_forward')));
      await _flush(tester);
      expect(_seeks(fake.calls), [25, 40, 55]);
      expect(fake.calls, isNot(contains('pause')), reason: 'a skip keeps playing');

      fake.emit(playing: true, positionSec: 6);
      await _flush(tester);
      fake.calls.clear();
      await tester.tap(find.byKey(const Key('detail_audio_skip_back')));
      await _flush(tester);
      expect(_seeks(fake.calls), [0], reason: 'back from 0:06 stops at the start');

      fake.emit(playing: true, positionSec: 112);
      await _flush(tester);
      fake.calls.clear();
      await tester.tap(find.byKey(const Key('detail_audio_skip_forward')));
      await _flush(tester);
      expect(_seeks(fake.calls), [120], reason: 'forward near the end stops at the end');
      await _remove(tester);
    });

    testWidgets('skips cross a collapsed gap by heard audio, and the transcript follows on the wall clock',
        (tester) async {
      final fake = _FakeAudioDevice();
      final lines = [
        _segment('early', 40, 58),
        _segment('late0', 360, 368),
        _segment('late1', 370, 380),
      ];
      final controller = await _pumpDetail(tester, _conversation('c5', lines), spans: _gapSpans, fake: fake);
      await _play(tester, fake);

      // Artifact 65 s is wall 365 s, five seconds into the second span.
      fake.emit(playing: true, positionSec: 65);
      await _flush(tester);
      fake.calls.clear();
      await tester.tap(find.byKey(const Key('detail_audio_skip_back')));
      await _flush(tester);
      expect(_seeks(fake.calls).single, moreOrLessEquals(50, epsilon: 0.001));
      expect(controller.wallPosition.value, moreOrLessEquals(50, epsilon: 0.001));
      expect(controller.currentSegmentId, 'early', reason: 'back 15 s lands before the gap, not at its far edge');

      fake.calls.clear();
      await tester.tap(find.byKey(const Key('detail_audio_skip_forward')));
      await _flush(tester);
      expect(_seeks(fake.calls).single, moreOrLessEquals(65, epsilon: 0.001));
      expect(controller.wallPosition.value, moreOrLessEquals(365, epsilon: 0.001));
      expect(controller.currentSegmentId, 'late0');
      await _remove(tester);
    });
  });

  group('Back to Current pill', () {
    testWidgets('shows while playing after a reader scroll, hides on pause, and re-follows on tap', (tester) async {
      final fake = _FakeAudioDevice();
      final controller = await _pumpDetail(tester, _conversation('c6', _lines), spans: _oneSpan, fake: fake);
      await _play(tester, fake);
      fake.emit(playing: true, positionSec: 2);
      await _flush(tester);
      await tester.pump(const Duration(milliseconds: 500));
      final pill = find.byKey(const Key('detail_audio_back_to_current'));
      expect(pill, findsNothing, reason: 'following the playing line: no pill');

      await tester.fling(find.byType(ListView), const Offset(0, -400), 800);
      await tester.pumpAndSettle();
      expect(pill, findsOneWidget);
      expect(
        find.descendant(of: pill, matching: find.byIcon(Icons.arrow_upward_rounded)),
        findsOneWidget,
        reason: 'the reader scrolled past the playing line, which is above',
      );

      await tester.tap(find.bySemanticsLabel('Pause'));
      await _flush(tester);
      expect(pill, findsNothing, reason: 'paused, the reader is the read point; there is no current to go back to');

      await tester.tap(find.bySemanticsLabel('Play'));
      await _flush(tester);
      // Play re-engages follow; scroll away again to bring the pill back.
      await tester.pumpAndSettle();
      await tester.fling(find.byType(ListView), const Offset(0, -400), 800);
      await tester.pumpAndSettle();
      expect(pill, findsOneWidget);

      await tester.tap(pill);
      await tester.pumpAndSettle();
      expect(pill, findsNothing);
      expect(controller.isFollowing, isTrue);
      await _remove(tester);
    });

    testWidgets('points down when the playing line is below the reader', (tester) async {
      final fake = _FakeAudioDevice();
      await _pumpDetail(tester, _conversation('c7', _lines), spans: _oneSpan, fake: fake);
      await _play(tester, fake);
      fake.emit(playing: true, positionSec: 112);
      await _flush(tester);
      await tester.pumpAndSettle();

      // Drag back toward the top: the playing line is now below.
      await tester.fling(find.byType(ListView), const Offset(0, 600), 1200);
      await tester.pumpAndSettle();
      final pill = find.byKey(const Key('detail_audio_back_to_current'));
      expect(pill, findsOneWidget);
      expect(find.descendant(of: pill, matching: find.byIcon(Icons.arrow_downward_rounded)), findsOneWidget);
      await _remove(tester);
    });
  });
}
