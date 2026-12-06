import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/pages/conversation_detail/widgets/speaker_voice_sample.dart';

TranscriptSegment _line(String id, double start, double end, {String text = 'words'}) => TranscriptSegment(
      id: id,
      text: text,
      speaker: 'SPEAKER_01',
      isUser: false,
      personId: null,
      start: start,
      end: end,
      translations: [],
    );

void main() {
  test('talk time sums every line of the voice', () {
    final sample = SpeakerVoiceSample.from([_line('a', 0, 4), _line('b', 10, 30.5), _line('c', 40, 41)]);
    expect(sample.talkSeconds, 4 + 20.5 + 1);
  });

  test('lines with no length or broken times add no talk time and no clips', () {
    final sample = SpeakerVoiceSample.from([_line('a', 5, 5), _line('b', 9, 3), _line('c', 0, double.nan)]);
    expect(sample.talkSeconds, 0);
    expect(sample.clips, isEmpty);
  });

  test('clips are the three longest lines, in the order they were said', () {
    final sample = SpeakerVoiceSample.from([
      _line('short', 0, 2),
      _line('long', 10, 16),
      _line('longest', 20, 27),
      _line('mid', 30, 34),
      _line('tiny', 40, 41),
    ]);
    expect(sample.clips.map((c) => c.segmentId), ['long', 'longest', 'mid']);
  });

  test('a clip runs at most 8 s from its line start; shorter lines play whole', () {
    final sample = SpeakerVoiceSample.from([_line('speech', 60, 95), _line('brief', 100, 103.5)]);
    final speech = sample.clips.firstWhere((c) => c.segmentId == 'speech');
    final brief = sample.clips.firstWhere((c) => c.segmentId == 'brief');
    expect(speech.start, 60);
    expect(speech.end, 68);
    expect(speech.seconds, SpeakerVoiceSample.maxClipSeconds);
    expect(brief.seconds, 3.5);
  });

  test('one-word lines are skipped while longer ones exist, and used when nothing else does', () {
    final mixed = SpeakerVoiceSample.from([_line('yeah', 0, 0.6), _line('sentence', 5, 9)]);
    expect(mixed.clips.map((c) => c.segmentId), ['sentence']);

    final onlyShort = SpeakerVoiceSample.from([_line('yeah', 0, 0.6), _line('ok', 5, 5.8)]);
    expect(onlyShort.clips.map((c) => c.segmentId), ['yeah', 'ok']);
  });

  test('clips come only from playable lines; talk time still counts every line', () {
    final sample = SpeakerVoiceSample.from(
      [_line('here', 0, 5), _line('other-recording', 0, 30)],
      playable: {'here'},
    );
    expect(sample.clips.map((c) => c.segmentId), ['here']);
    expect(sample.talkSeconds, 35);
  });

  test('equal lengths keep the earlier line', () {
    final sample = SpeakerVoiceSample.from(
      [for (var i = 0; i < 5; i++) _line('l$i', i * 10.0, i * 10.0 + 4)],
    );
    expect(sample.clips.map((c) => c.segmentId), ['l0', 'l1', 'l2']);
  });
}
