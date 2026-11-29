import 'package:flutter_test/flutter_test.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/utils/audio/audio_timeline_mapper.dart';
import 'package:omi/utils/audio/playback_transport.dart';
import 'package:omi/widgets/conversation_bottom_bar.dart' show formatPlaybackSpeed;

/// Two minutes of audio with a five-minute collapsed gap: wall 0–60 is artifact 0–60, wall
/// 360–420 is artifact 60–120.
final _gapped = AudioTimelineMapper(const [
  ConversationAudioSpan(fileId: 'a', wallOffset: 0, artifactOffset: 0, len: 60),
  ConversationAudioSpan(fileId: 'b', wallOffset: 360, artifactOffset: 60, len: 60),
]);

double _skip(double from, double delta, {AudioTimelineMapper? mapper, double wallEnd = 420}) =>
    skipWallTarget(currentWall: from, deltaSeconds: delta, mapper: mapper ?? _gapped, wallEnd: wallEnd);

void main() {
  group('playback speed', () {
    test('a tap cycles 1x, 1.5x, 2x and back to 1x', () {
      expect(kPlaybackSpeeds, [1.0, 1.5, 2.0]);
      expect(nextPlaybackSpeed(1.0), 1.5);
      expect(nextPlaybackSpeed(1.5), 2.0);
      expect(nextPlaybackSpeed(2.0), 1.0);
    });

    test('a stored speed that is not offered reads as 1x', () {
      expect(normalizePlaybackSpeed(1.5), 1.5);
      expect(normalizePlaybackSpeed(2.0), 2.0);
      for (final stale in [0.75, 1.25, 1.75, 1.3, 3, 0, -2, double.nan, double.infinity]) {
        expect(normalizePlaybackSpeed(stale.toDouble()), 1.0, reason: '$stale');
      }
      expect(nextPlaybackSpeed(1.25), 1.5, reason: 'a stale 1.25 counts as 1x, so the next tap is 1.5x');
    });
  });

  group('speed label', () {
    test('drops trailing zeros and follows the reader\'s decimal separator', () {
      expect(formatPlaybackSpeed(1.0, 'en'), '1\u00d7');
      expect(formatPlaybackSpeed(1.5, 'en'), '1.5\u00d7');
      expect(formatPlaybackSpeed(2.0, 'en'), '2\u00d7');
      expect(formatPlaybackSpeed(1.5, 'de'), '1,5\u00d7');
    });

    test('every app locale formats without throwing', () {
      for (final locale in [...AppLocalizations.supportedLocales.map((l) => l.toString()), 'xx']) {
        expect(formatPlaybackSpeed(1.5, locale), endsWith('\u00d7'), reason: locale);
      }
    });
  });

  group('skip', () {
    test('moves 15 s within a span', () {
      expect(_skip(30, kPlaybackSkipSeconds), 45);
      expect(_skip(30, -kPlaybackSkipSeconds), 15);
    });

    test('clamps at the start and the end of the captured audio', () {
      expect(_skip(5, -15), 0, reason: 'back from 0:05 lands on the very start, not before it');
      expect(_skip(0, -15), 0);
      expect(_skip(410, 15), 420, reason: 'forward near the end stops at the last captured second');
      expect(_skip(420, 15), 420);
    });

    test('forward across a collapsed gap continues in the next span by heard audio', () {
      // 10 s left in the first span, then 5 s into the second one.
      expect(_skip(50, 15), 365);
    });

    test('back across a collapsed gap replays the end of the previous span', () {
      // 5 s into the second span: 10 s more come from the end of the first span. On the wall
      // clock 365 - 15 = 350 would sit in the gap and snap forward to 360, barely moving back.
      expect(_skip(365, -15), 50);
    });

    test('a point inside a gap skips from where the next span begins', () {
      expect(_skip(200, 15), 375, reason: 'a gap position maps to the next span start (artifact 60)');
      expect(_skip(200, -15), 45);
    });

    test('lead-in before the first span clamps to the first captured second', () {
      final mapper = AudioTimelineMapper(const [
        ConversationAudioSpan(fileId: 'a', wallOffset: 12, artifactOffset: 0, len: 60),
      ]);
      expect(_skip(20, -15, mapper: mapper, wallEnd: 72), 12);
    });

    test('without a mapper the skip runs on the wall clock, clamped to the wall end', () {
      expect(skipWallTarget(currentWall: 10, deltaSeconds: -15, mapper: null, wallEnd: 90), 0);
      expect(skipWallTarget(currentWall: 80, deltaSeconds: 15, mapper: null, wallEnd: 90), 90);
      expect(skipWallTarget(currentWall: 40, deltaSeconds: 15, mapper: null, wallEnd: 90), 55);
    });
  });
}
