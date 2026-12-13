// The name-a-speaker sheet's voice sample: talk time and a few clips to hear before naming.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/widgets/name_speaker_sheet.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/audio/conversation_playback_controller.dart';

TranscriptSegment _line(String id, double start, double end, {int speaker = 1}) => TranscriptSegment(
      id: id,
      text: 'Line $id from this voice',
      speaker: 'SPEAKER_0$speaker',
      isUser: false,
      personId: null,
      start: start,
      end: end,
      translations: [],
    );

/// Speaker 1 talks for 4 + 12 + 6 + 1 = 23 s; speaker 2's line is not theirs.
final _segments = [
  _line('a', 0, 4),
  _line('other', 4, 30, speaker: 2),
  _line('b', 30, 42),
  _line('c', 60, 66),
  _line('d', 90, 91),
];

Future<void> _pumpSheet(
  WidgetTester tester, {
  ConversationPlaybackController? playback,
  Set<String>? playable,
}) async {
  await tester.pumpWidget(
    ChangeNotifierProvider(
      create: (_) => PeopleProvider()..people = [],
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Scaffold(
          body: NameSpeakerBottomSheet(
            speakerId: 1,
            segmentId: 'a',
            segments: _segments,
            onSpeakerAssigned: (_, __, ___, ____, _____) async => false,
            clipPlayback: playback,
            playableSegmentIds: playable,
          ),
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

({ConversationPlaybackController controller, List<String> calls, ConversationPlaybackSeekHandler handler}) _player({
  bool Function(double wall)? playableAt,
}) {
  final calls = <String>[];
  final controller = ConversationPlaybackController(segments: _segments);
  Future<void> handler(double wall, {required bool play, required bool strict}) async {
    calls.add('seek:$wall:${play ? 'play' : 'hold'}:${strict ? 'strict' : 'snap'}');
  }

  controller.attachSeekHandler(handler, playableAt: playableAt ?? (_) => true);
  controller.attachPauseHandler(() async => calls.add('pause'));
  return (controller: controller, calls: calls, handler: handler);
}

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  testWidgets('without a player the sheet shows the talk time alone', (tester) async {
    await _pumpSheet(tester);
    expect(find.text('Talk time 23s'), findsOneWidget);
    expect(find.byKey(const Key('speaker_clip_b')), findsNothing);
  });

  testWidgets('with a player it lists the three longest lines as clips, in time order, with their lengths',
      (tester) async {
    final (:controller, calls: _, handler: _) = _player();
    addTearDown(controller.dispose);
    await _pumpSheet(tester, playback: controller);

    expect(find.text('Talk time 23s'), findsOneWidget);
    for (final id in ['a', 'b', 'c']) {
      expect(find.byKey(Key('speaker_clip_$id')), findsOneWidget, reason: 'clip $id');
    }
    expect(find.byKey(const Key('speaker_clip_d')), findsNothing, reason: 'a one-second line is too short to place');
    expect(find.byKey(const Key('speaker_clip_other')), findsNothing, reason: 'another voice is never a clip');
    expect(find.text('0:30 · 8s'), findsOneWidget, reason: 'the 12 s line plays its first 8 s');
    expect(find.text('0:00 · 4s'), findsOneWidget);
    expect(find.text('1:00 · 6s'), findsOneWidget);
    final top = [
      for (final id in ['a', 'b', 'c']) tester.getTopLeft(find.byKey(Key('speaker_clip_$id'))).dy
    ];
    expect(top, orderedEquals([...top]..sort()), reason: 'clips read in the order they were said');
  });

  testWidgets('play seeks strict and plays; the clip pauses at its end; Stop stops it', (tester) async {
    final (:controller, :calls, handler: _) = _player();
    addTearDown(controller.dispose);
    controller.reportPlayback(wallSeconds: 0, playing: false, loaded: true);
    await _pumpSheet(tester, playback: controller);

    await tester.tap(find.bySemanticsLabel('Play clip at 0:30'));
    await tester.pump();
    expect(calls, ['seek:30.0:play:strict']);

    controller.reportPlayback(wallSeconds: 30.2, playing: true, loaded: true);
    await tester.pump();
    expect(find.bySemanticsLabel('Stop clip'), findsOneWidget);

    controller.reportPlayback(wallSeconds: 38.1, playing: true, loaded: true);
    await tester.pump();
    expect(calls.last, 'pause', reason: 'an 8 s clip from 0:30 ends at 0:38');
    expect(find.bySemanticsLabel('Stop clip'), findsNothing);

    await tester.tap(find.bySemanticsLabel('Play clip at 1:00'));
    await tester.pump();
    controller.reportPlayback(wallSeconds: 60.3, playing: true, loaded: true);
    await tester.pump();
    calls.clear();
    await tester.tap(find.bySemanticsLabel('Stop clip'));
    await tester.pump();
    expect(calls, ['pause']);
    expect(controller.activeClip.value, isNull);
  });

  testWidgets('a clip that cannot load says so in the sheet', (tester) async {
    final (:controller, calls: _, handler: _) = _player();
    addTearDown(controller.dispose);
    await _pumpSheet(tester, playback: controller);
    await tester.tap(find.bySemanticsLabel('Play clip at 0:30'));
    await tester.pump();
    controller.reportFailure(true);
    await tester.pump();
    expect(find.byKey(const Key('speaker_clip_failed')), findsOneWidget);
    expect(find.bySemanticsLabel('Play clip at 0:30'), findsOneWidget, reason: 'the clip can be tried again');
  });

  testWidgets('closing the sheet stops a clip that is playing', (tester) async {
    final (:controller, :calls, handler: _) = _player();
    addTearDown(controller.dispose);
    await _pumpSheet(tester, playback: controller);
    await tester.tap(find.bySemanticsLabel('Play clip at 0:00'));
    await tester.pump();
    controller.reportPlayback(wallSeconds: 0.2, playing: true, loaded: true);
    await tester.pump();

    await tester.pumpWidget(const SizedBox());
    expect(calls.last, 'pause');
    expect(controller.activeClip.value, isNull);
  });

  testWidgets('lines off this conversation\'s clock are not offered as clips', (tester) async {
    final (:controller, calls: _, handler: _) = _player();
    addTearDown(controller.dispose);
    await _pumpSheet(tester, playback: controller, playable: {'c'});
    expect(find.byKey(const Key('speaker_clip_c')), findsOneWidget);
    expect(find.byKey(const Key('speaker_clip_b')), findsNothing);
    expect(find.text('Talk time 23s'), findsOneWidget);
  });

  testWidgets('a line whose start has no captured audio is not offered as a clip', (tester) async {
    // Line b starts at 0:30, inside a gap in the captured audio.
    final (:controller, calls: _, handler: _) = _player(playableAt: (wall) => wall < 20 || wall >= 50);
    addTearDown(controller.dispose);
    await _pumpSheet(tester, playback: controller);
    expect(find.byKey(const Key('speaker_clip_b')), findsNothing);
    expect(find.byKey(const Key('speaker_clip_a')), findsOneWidget);
    expect(find.byKey(const Key('speaker_clip_c')), findsOneWidget);
  });

  testWidgets('audio that cannot be placed in time offers no clips, only the talk time', (tester) async {
    final (:controller, calls: _, handler: _) = _player(playableAt: (_) => false);
    addTearDown(controller.dispose);
    await _pumpSheet(tester, playback: controller);
    expect(find.text('Talk time 23s'), findsOneWidget);
    expect(find.byKey(const Key('speaker_clip_a')), findsNothing);
    expect(find.byKey(const Key('speaker_clip_b')), findsNothing);
  });

  testWidgets('while the player is unmounted (keyboard up) the clips are disabled, not spinning', (tester) async {
    final (:controller, :calls, :handler) = _player();
    addTearDown(controller.dispose);
    await _pumpSheet(tester, playback: controller);
    await tester.tap(find.bySemanticsLabel('Play clip at 0:30'));
    await tester.pump();
    expect(controller.activeClip.value, isNotNull);

    controller.detachSeekHandler(handler);
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(controller.activeClip.value, isNull);
    final button = tester.widget<OmiIconButton>(find.byKey(const Key('speaker_clip_play_b')));
    expect(button.onPressed, isNull, reason: 'shown disabled until the player is back');
    expect(find.byType(OmiSpinner), findsNothing);

    calls.clear();
    await tester.tap(find.byKey(const Key('speaker_clip_play_b')));
    await tester.pump();
    expect(calls, isEmpty);

    controller.attachSeekHandler(handler, playableAt: (_) => true);
    // The bar remounting notifies after its frame; the rows rebuild on the next.
    await tester.pump();
    await tester.pump();
    expect(tester.widget<OmiIconButton>(find.byKey(const Key('speaker_clip_play_b'))).onPressed, isNotNull);
  });

  testWidgets('a clip the player cannot map says so in the sheet, without failing the player', (tester) async {
    final (:controller, calls: _, handler: _) = _player();
    addTearDown(controller.dispose);
    await _pumpSheet(tester, playback: controller);
    await tester.tap(find.bySemanticsLabel('Play clip at 0:30'));
    await tester.pump();
    controller.reportClipUnplayable();
    await tester.pump();
    expect(find.text('Audio Unavailable'), findsOneWidget);
    expect(controller.playbackFailed, isFalse);
    expect(find.bySemanticsLabel('Play clip at 0:30'), findsOneWidget);
  });

  testWidgets('leaving the app stops a clip, since its end is enforced from Dart', (tester) async {
    final (:controller, :calls, handler: _) = _player();
    addTearDown(controller.dispose);
    addTearDown(() => tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed));
    controller.reportPlayback(wallSeconds: 0, playing: false, loaded: true);
    await _pumpSheet(tester, playback: controller);
    await tester.tap(find.bySemanticsLabel('Play clip at 0:30'));
    await tester.pump();
    controller.reportPlayback(wallSeconds: 30.2, playing: true, loaded: true);
    await tester.pump();

    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    await tester.pump();
    expect(controller.activeClip.value, isNotNull, reason: 'a passing system overlay is not leaving');

    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    await tester.pump();
    expect(calls.last, 'pause');
    expect(controller.activeClip.value, isNull);
  });
}
