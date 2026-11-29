// The conversation player on the Transcript tab: one row paused, two rows while playing (back/forward
// 15 s, pause, tap-to-cycle speed), Back to Current while audio plays and the reader has scrolled
// away, and the
// name-a-speaker sheet's talk time and voice clips. The native audio player is faked; the fixture
// backend answers the playback URLs.
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:nested/nested.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/schema.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/widgets/conversation_bottom_bar.dart';
import 'package:omi/widgets/transcript.dart';

import '../../../test/helpers/reprocess_fakes.dart';
import '../harness.dart';

const _bar = 'lib/widgets/conversation_bottom_bar.dart (ConversationBottomBar)';
const _sheet = 'lib/pages/conversation_detail/widgets/name_speaker_sheet.dart (NameSpeakerBottomSheet)';

/// Stands in for just_audio's native side: answers load/seek/play/pause/speed and emits the
/// position the scenario sets, frozen (speed 0) so a capture never drifts.
class _AuditAudio {
  MockStreamHandlerEventSink? _events;
  MockStreamHandlerEventSink? _data;
  bool _playing = false;
  double _position = 0;

  /// Only a play or pause reports `playing`; a load or seek reports position alone, as the native
  /// side does. A stale `playing: false` after play() would otherwise read as a pause.
  void emit({bool? playing, double? position}) {
    if (position != null) _position = position;
    if (playing != null) {
      _playing = playing;
      _data?.success({'playing': _playing, 'speed': 0.0});
    }
    _events?.success({
      'processingState': 3,
      'updateTime': DateTime.now().millisecondsSinceEpoch,
      'updatePosition': (_position * 1e6).toInt(),
      'bufferedPosition': (_position * 1e6).toInt(),
      'duration': 600000000,
      'icyMetadata': null,
      'currentIndex': null,
    });
  }

  void install(WidgetTester tester) {
    final messenger = tester.binding.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(const MethodChannel('com.ryanheise.audio_session'), (call) async {
      return call.method == 'setActive' ? true : null;
    });
    messenger.setMockMethodCallHandler(const MethodChannel('com.ryanheise.just_audio.methods'), (call) async {
      if (call.method != 'init') return <String, dynamic>{};
      final id = (call.arguments as Map)['id'] as String;
      messenger.setMockMethodCallHandler(MethodChannel('com.ryanheise.just_audio.methods.$id'), (call) async {
        switch (call.method) {
          case 'load':
            emit();
            return {'duration': 600000000};
          case 'seek':
            _position = (((call.arguments as Map)['position'] as int?) ?? 0) / 1e6;
            emit();
            return <String, dynamic>{};
          case 'play':
            emit(playing: true);
            return <String, dynamic>{};
          case 'pause':
            emit(playing: false);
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
                _events = sink;
              } else {
                _data = sink;
              }
            },
          ),
        );
      }
      return null;
    });
  }
}

TranscriptSegment _line(String id, double start, double end, String text, {int speaker = 1, bool mine = false}) =>
    TranscriptSegment(
      id: id,
      text: text,
      speaker: 'SPEAKER_$speaker',
      isUser: mine,
      personId: null,
      start: start,
      end: end,
      translations: [],
    );

/// A five-minute planning call between the owner and one unnamed voice, with its audio.
ServerConversation _call() {
  final startedAt = DateTime(2026, 11, 20, 15);
  return ServerConversation(
    id: 'audit-player',
    createdAt: startedAt,
    startedAt: startedAt,
    finishedAt: startedAt.add(const Duration(minutes: 5)),
    status: ConversationStatus.completed,
    structured: Structured(
      'Venue walkthrough and catering',
      'Walkthrough moved to Friday at eleven; the catering list goes out tonight.',
      emoji: '\u{1F4C5}',
      category: 'personal',
    ),
    transcriptSegments: [
      _line('0', 0, 14, 'Thanks for calling back. I wanted to go over the walkthrough before the weekend.'),
      _line('1', 14, 20, 'Sure, I have the calendar open.', mine: true, speaker: 0),
      _line('2', 20, 41, 'Friday works on our side. Can we do it before noon so the kitchen team can join?'),
      _line('3', 41, 52, 'Eleven is fine. I will send the parking details tonight.', mine: true, speaker: 0),
      _line('4', 52, 58, 'Perfect.'),
      _line('5', 58, 80, 'One more thing about the catering list. We need final numbers by Wednesday.',
          mine: true, speaker: 0),
      _line('6', 80, 104, 'Send it over and I will look tomorrow morning. Vegetarian count matters most.'),
      _line('7', 104, 118, 'Got it. Probably twelve vegetarian, two vegan.', mine: true, speaker: 0),
      _line('8', 118, 140, 'That is easy. Do you want the terrace or the main room for the toasts?'),
      _line('9', 140, 158, 'The terrace if the weather holds, main room as the backup.', mine: true, speaker: 0),
      _line('10', 158, 181, 'I will hold both until Thursday. After that the terrace goes to another event.'),
      _line('11', 181, 196, 'Thursday is fine. I will call you either way.', mine: true, speaker: 0),
      _line('12', 196, 230, 'Great. The deposit already cleared, so the only open item is the final headcount.'),
      _line('13', 230, 244, 'Then we are set. Talk Friday.', mine: true, speaker: 0),
      _line('14', 244, 260, 'See you at eleven. Bring the floor plan if you have it.'),
    ],
    audioFiles: [
      AudioFile(
        id: 'audio-player',
        uid: 'audit',
        conversationId: 'audit-player',
        chunkTimestamps: [],
        duration: 260,
        startedAt: startedAt,
      ),
    ],
  );
}

Map<String, dynamic> _denseUrls(double seconds) => {
      'audio_files': [
        {'id': 'audio-player', 'status': 'pending', 'duration': seconds},
      ],
      'conversation_audio': {
        'status': 'cached',
        'signed_url': 'https://audio.invalid/audit-player.mp3',
        'content_type': 'audio/mpeg',
        'captured_duration': seconds,
        'duration': seconds,
        'spans': [
          {'file_id': 'audio-player', 'wall_offset': 0.0, 'artifact_offset': 0.0, 'len': seconds},
        ],
      },
    };

/// The real detail page on its Transcript tab, its audio answered by the fixture and the native
/// player faked; speaker writes are answered locally.
/// A 32 s conversation sliced from a longer recording, like the one David reported: its audio
/// files are the recording's parts (8.45 s ending before it, 60.7 s from 11.55 s before it to 17 s
/// after it), while its own artifact captured 33.194 s.
ServerConversation _slicedCall() {
  final startedAt = DateTime(2026, 11, 28, 21, 1);
  return ServerConversation(
    id: 'audit-player-sliced',
    createdAt: startedAt,
    startedAt: startedAt,
    status: ConversationStatus.completed,
    structured: Structured('Video on air quality', 'Watched a short video about burning trash and air quality.',
        emoji: '\u{1F4FA}', category: 'personal'),
    transcriptSegments: [
      _line('0', 0, 7, 'Okay, we are going to watch this video for a while.', mine: true, speaker: 0),
      _line('1', 7, 12, 'Who lives here is forced to just breathe that air.'),
      _line('2', 12, 21, 'It is not just the burning of trash that makes this some of the worst air on earth.'),
      _line('3', 21, 32, 'Most of it comes from traffic and the brick kilns outside the city.'),
    ],
    audioFiles: [
      AudioFile(
        id: 'recording-part-1',
        uid: 'audit',
        conversationId: 'audit-player-sliced',
        chunkTimestamps: [],
        duration: 8.45,
        startedAt: startedAt.subtract(const Duration(seconds: 20)),
      ),
      AudioFile(
        id: 'recording-part-2',
        uid: 'audit',
        conversationId: 'audit-player-sliced',
        chunkTimestamps: [],
        duration: 60.7,
        startedAt: startedAt.subtract(const Duration(milliseconds: 11550)),
      ),
    ],
  );
}

Map<String, dynamic> _slicedUrls() => {
      'audio_files': [
        {'id': 'recording-part-1', 'status': 'pending', 'duration': 8.45},
        {'id': 'recording-part-2', 'status': 'pending', 'duration': 60.7},
      ],
      'conversation_audio': {
        'status': 'cached',
        'signed_url': 'https://audio.invalid/audit-player-sliced.mp3',
        'content_type': 'audio/mpeg',
        'captured_duration': 33.194,
        'duration': 33.194,
        'spans': [
          {'file_id': 'recording-part-2', 'wall_offset': 0.0, 'artifact_offset': 0.0, 'len': 33.194},
        ],
      },
    };

Future<_AuditAudio> _pumpPlayer(AuditRun a, {bool sliced = false}) async {
  final conversation = sliced ? _slicedCall() : _call();
  a.server.audioUrls[conversation.id] = sliced ? _slicedUrls() : _denseUrls(260);
  final audio = _AuditAudio()..install(a.tester);
  final people = PeopleProvider(loadPeople: () async => const PeopleListResponse(people: []));
  await a.tester.runAsync(people.setPeople);
  await a.pump(
    ConversationDetailPage(conversation: conversation, initialTab: ConversationTab.transcript),
    providers: <SingleChildWidget>[
      ChangeNotifierProvider<PeopleProvider>.value(value: people),
      ChangeNotifierProvider<ConversationProvider>.value(
        value: ConversationProvider(isSignedIn: () => true)..conversations = [conversation],
      ),
      ChangeNotifierProvider(
        create: (_) => ConversationDetailProvider(
          assignSpeaker: (_, __, {isUser, personId, speakerId}) async => true,
          rejectSpeaker: (_, __, ___, {personId, segmentIds}) async => ApiSuccess(conversation),
          reprocess: conversationReprocess((_, {appId, requireSpeakerReceipt = false}) async => conversation),
          fetchConversation: (_) async => conversation,
        )..selectedDate = conversationLocalDayKey(conversation.createdAt),
      ),
    ],
  );
  return audio;
}

Finder get _transcriptList =>
    find.descendant(of: find.byType(TranscriptWidget), matching: find.byType(Scrollable)).first;

Future<void> _scrollTo(AuditRun a, double offset) async {
  a.tester.state<ScrollableState>(_transcriptList).position.jumpTo(offset);
  await a.settle();
}

/// Play, then hold the playhead at [position] seconds.
Future<void> _playAt(AuditRun a, _AuditAudio audio, double position) async {
  await a.tap(find.bySemanticsLabel('Play'));
  audio.emit(playing: true, position: position);
  await a.settle();
}

final transcriptPlayerScenarios = <AuditScenario>[
  AuditScenario(
    id: 'conversation-detail-player-controls',
    title: 'Transcript player: one row paused, two rows playing, speed cycle, Back to Current',
    page: _bar,
    state: 'A 4:20 call with its audio served by the fixture; the native player is faked and held at a position',
    run: (a) async {
      final audio = await _pumpPlayer(a);
      await _scrollTo(a, 0);
      await a.shot('Open the transcript: one bar, the waveform player and Ask', step: 'idle');

      await _playAt(a, audio, 25);
      await a.shot('Tap Play: the bar grows to two rows, waveform on top, back 15 s, pause, forward 15 s and 1x',
          step: 'playing');

      await a.tap(find.byKey(const Key('detail_audio_speed')));
      await a.shot('Tap 1x: it plays at 1.5x; the next taps go to 2x and back to 1x', step: 'speed-cycled');

      // The reader scrolls down past the playing line while the audio keeps going.
      await a.tester.drag(_transcriptList, const Offset(0, -500));
      await a.settle();
      audio.emit(playing: true, position: 27);
      await a.settle();
      await a.shot('Scroll away while it plays: Back to Current, above the bar, points up at the playing line',
          step: 'jump');

      await a.tap(find.byKey(const Key('detail_audio_back_to_current')));
      await a.tap(find.bySemanticsLabel('Pause'));
      await a.shot('Tap Pause: the bar folds back to one row', step: 'paused');
    },
  ),
  AuditScenario(
    id: 'conversation-detail-player-sliced-recording',
    title: 'Transcript player: a conversation sliced from a longer recording fills the waveform',
    page: _bar,
    state: 'A 32 s conversation whose audio files are 8.45 s and 60.7 s recording parts; its artifact is 33.194 s',
    run: (a) async {
      final audio = await _pumpPlayer(a, sliced: true);
      await _scrollTo(a, 0);
      await a.shot('Open it: the waveform spans the 32 s talked, not the 69 s of recording parts', step: 'idle');
      await _playAt(a, audio, 16.6);
      await a.shot('Play to the middle: the playhead is halfway along a full-width waveform, 0:16 left',
          step: 'playing');
      await a.tap(find.bySemanticsLabel('Pause'));
    },
  ),
  AuditScenario(
    id: 'speaker-naming-voice-clips',
    title: 'Name a speaker by voice: talk time and clips',
    page: _sheet,
    state: 'The same call; Speaker 1 talks for 2m 40s; the native player is faked',
    run: (a) async {
      final audio = await _pumpPlayer(a);
      await _scrollTo(a, 0);
      await a.tap(find.text('Speaker 1').first);
      await a.shot('Tap Speaker 1: talk time and three clips of the voice, longest lines first', step: 'sheet');

      await a.tap(find.bySemanticsLabel('Play clip at 3:16'));
      audio.emit(playing: true, position: 197);
      await a.settle();
      await a.shot('Play a clip: its row lights up and the button stops it; it pauses on its own after 8 s',
          step: 'playing');
      await a.tap(find.bySemanticsLabel('Stop clip'));
    },
  ),
];
