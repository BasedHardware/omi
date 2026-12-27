import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/ui/format/omi_duration.dart';

void main() {
  test('transcript offsets before recording start display as zero', () {
    TranscriptSegment segment(double start, double end) => TranscriptSegment(
          id: 'line',
          text: 'Ready?',
          speaker: 'SPEAKER_00',
          isUser: false,
          personId: null,
          start: start,
          end: end,
          translations: [],
        );

    final early = segment(-5, 3);
    expect(early.getTimestampString(), '00:00:00 - 00:00:03');
    expect(early.start, -5);
    expect(OmiDuration.offset(early.start), '0:00');
    expect(segment(-5, -2).getTimestampString(), '00:00:00 - 00:00:00');
    expect(segment(65.9, 3665).getTimestampString(), '00:01:05 - 01:01:05');
  });
}
