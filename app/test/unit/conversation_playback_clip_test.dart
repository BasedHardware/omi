import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/utils/audio/conversation_playback_controller.dart';

TranscriptSegment _line(String id, double start, double end) => TranscriptSegment(
      id: id,
      text: id,
      speaker: 'SPEAKER_00',
      isUser: false,
      personId: null,
      start: start,
      end: end,
      translations: [],
    );

final _lines = [for (var i = 0; i < 10; i++) _line('s$i', i * 10.0, i * 10.0 + 8)];

/// A controller with a recording seek and pause handler, already loaded like the bar leaves it.
({ConversationPlaybackController controller, List<String> calls}) _loaded() {
  final calls = <String>[];
  final controller = ConversationPlaybackController(segments: _lines);
  controller.attachSeekHandler((wall, {required play, required strict}) async {
    calls.add('seek:$wall:${play ? 'play' : 'hold'}:${strict ? 'strict' : 'snap'}');
  });
  controller.attachPauseHandler(() async => calls.add('pause'));
  controller.reportPlayback(wallSeconds: 0, playing: false, loaded: true);
  return (controller: controller, calls: calls);
}

void main() {
  group('speaker clips', () {
    test('a clip seeks strict, plays, and pauses when the playhead reaches its end', () {
      final (:controller, :calls) = _loaded();
      addTearDown(controller.dispose);

      controller.playClip(20, 26);
      expect(calls, ['seek:20.0:play:strict']);
      expect(controller.activeClip.value, const PlaybackClip(start: 20, end: 26));

      controller.reportPlayback(wallSeconds: 20.1, playing: true, loaded: true);
      controller.reportPlayback(wallSeconds: 24, playing: true, loaded: true);
      expect(calls, isNot(contains('pause')));

      controller.reportPlayback(wallSeconds: 26.05, playing: true, loaded: true);
      expect(calls.last, 'pause');
      expect(controller.activeClip.value, isNull);
    });

    test('a stale position from before the clip seek cannot end it', () {
      final (:controller, :calls) = _loaded();
      addTearDown(controller.dispose);
      controller.reportPlayback(wallSeconds: 70, playing: true, loaded: true);

      controller.playClip(20, 26);
      // The player still reports where it was before the seek landed.
      controller.reportPlayback(wallSeconds: 70.2, playing: true, loaded: true);
      expect(calls, isNot(contains('pause')));
      expect(controller.activeClip.value, isNotNull);

      controller.reportPlayback(wallSeconds: 20, playing: true, loaded: true);
      controller.reportPlayback(wallSeconds: 26, playing: true, loaded: true);
      expect(calls.last, 'pause');
    });

    test('stopClip pauses and clears; pausing elsewhere clears without a second pause', () {
      final (:controller, :calls) = _loaded();
      addTearDown(controller.dispose);

      controller.playClip(40, 48);
      controller.reportPlayback(wallSeconds: 40.2, playing: true, loaded: true);
      controller.stopClip();
      expect(calls.last, 'pause');
      expect(controller.activeClip.value, isNull);

      calls.clear();
      controller.playClip(50, 58);
      controller.reportPlayback(wallSeconds: 50.2, playing: true, loaded: true);
      controller.reportPlayback(wallSeconds: 51, playing: false, loaded: true);
      expect(controller.activeClip.value, isNull);
      expect(calls.where((c) => c == 'pause'), isEmpty);
    });

    test('another seek (a line tap, a scrub, a skip) replaces the clip', () {
      final (:controller, calls: _) = _loaded();
      addTearDown(controller.dispose);
      controller.playClip(40, 48);
      controller.seek(70);
      expect(controller.activeClip.value, isNull);
    });

    test('a load failure ends the clip and is reported to listeners', () {
      final (:controller, calls: _) = _loaded();
      addTearDown(controller.dispose);
      var notified = 0;
      controller.addListener(() => notified++);
      controller.playClip(40, 48);
      controller.reportFailure(true);
      expect(controller.playbackFailed, isTrue);
      expect(controller.activeClip.value, isNull);
      expect(notified, greaterThan(0));
      controller.reportFailure(false);
      expect(controller.playbackFailed, isFalse);
    });
  });

  test('the player is expanded only while loaded audio plays', () {
    final controller = ConversationPlaybackController(segments: _lines);
    addTearDown(controller.dispose);
    expect(controller.playerExpanded, isFalse);
    controller.reportPlayback(wallSeconds: 0, playing: false, loaded: true);
    expect(controller.playerExpanded, isFalse);
    controller.reportPlayback(wallSeconds: 1, playing: true, loaded: true);
    expect(controller.playerExpanded, isTrue);
    controller.reportPlayback(wallSeconds: 2, playing: false, loaded: true);
    expect(controller.playerExpanded, isFalse);
    controller.reportPlayback(wallSeconds: 2, playing: true, loaded: true);
    controller.playerDetached();
    expect(controller.playerExpanded, isFalse, reason: 'a torn-down player folds the bar');
  });

  group('Back to Current', () {
    test('shows only while audio plays and the reader has scrolled away', () {
      final (:controller, calls: _) = _loaded();
      addTearDown(controller.dispose);
      controller.reportPlayback(wallSeconds: 41, playing: true, loaded: true);
      expect(controller.showBackToCurrent, isFalse, reason: 'following: nothing to go back to');

      controller.suspendFollowing();
      expect(controller.showBackToCurrent, isTrue);

      controller.reportPlayback(wallSeconds: 42, playing: false, loaded: true);
      expect(controller.showBackToCurrent, isFalse, reason: 'paused, a reader scroll moves the read point itself');

      controller.reportPlayback(wallSeconds: 42, playing: true, loaded: true);
      expect(controller.showBackToCurrent, isTrue);

      controller.backToCurrent();
      expect(controller.showBackToCurrent, isFalse);
    });

    test('points at the playing line: up when the reader scrolled past it, down when behind', () {
      final (:controller, calls: _) = _loaded();
      addTearDown(controller.dispose);
      controller.reportPlayback(wallSeconds: 41, playing: true, loaded: true);

      controller.readerMovedTo(_lines[8]);
      expect(controller.showBackToCurrent, isTrue);
      expect(controller.playingLineAbove, isTrue, reason: 'reader at 80 s, playing at 41 s');

      var notified = 0;
      controller.addListener(() => notified++);
      controller.readerMovedTo(_lines[1]);
      expect(controller.playingLineAbove, isFalse, reason: 'reader at 10 s, playing at 41 s');
      expect(notified, 1, reason: 'the arrow turns without waiting for the next playback tick');

      // Playback moves past the reader: the arrow turns again on the position report.
      controller.reportPlayback(wallSeconds: 5, playing: true, loaded: true);
      expect(controller.playingLineAbove, isTrue);
    });
  });
}
