import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/pages/home/widgets/first_hour_recap.dart';

void main() {
  final from = DateTime.utc(2026, 12, 29, 2);
  final until = from.add(const Duration(hours: 1));
  FirstHourRecap select(Iterable<ServerConversation> rows) => FirstHourRecap.select(rows, from: from, until: until);

  ServerConversation row({
    ConversationSource source = ConversationSource.omi,
    ConversationStatus status = ConversationStatus.completed,
    bool locked = false,
    bool deleted = false,
    bool loaded = true,
    bool discarded = false,
    DateTime? start,
    String citation = 'a',
    String owner = 'user',
    double offset = 10,
  }) {
    final at = start ?? from;
    return ServerConversation(
        id: 'recap',
        source: source,
        startedAt: at,
        finishedAt: at.add(const Duration(minutes: 4)),
        createdAt: until.add(const Duration(days: 1)),
        status: status,
        isLocked: locked,
        deleted: deleted,
        discarded: discarded,
        transcriptSegmentsLoaded: loaded,
        transcriptSegments: [
          if (loaded)
            TranscriptSegment(
                id: 'a',
                text: 'Example',
                speaker: null,
                isUser: true,
                personId: null,
                start: offset,
                end: offset + 1,
                translations: [])
        ],
        structured: Structured('Example', '')
          ..actionItems = [
            ActionItem('Follow up', captureOwner: owner, sourceSegmentIds: [citation])
          ]);
  }

  test('a cited promise is measured at the original spoken moment even when synced later', () {
    expect(select([row()]).highlight, 'Follow up');
    expect(select([row(loaded: false)]).highlight, 'Follow up');
    expect(select([row(start: from.subtract(const Duration(minutes: 1)), offset: 61)]).hasHighlight, isTrue);
  });

  test('ignore unrelated, restricted and uncited promises', () {
    for (final item in [
      row(source: ConversationSource.phone),
      row(locked: true),
      row(deleted: true),
      row(discarded: true),
      row(citation: 'bad'),
      row(owner: 'other'),
      row(start: until),
      row(start: from.subtract(const Duration(minutes: 1))),
      row(offset: 3600),
      row(loaded: false, start: from.subtract(const Duration(minutes: 1)))
    ]) {
      expect(select([item]).hasHighlight, isFalse);
    }
  });

  test('a cited section can stand on its own without a promise', () {
    final item = row(owner: 'other');
    item.structured.sections
        .add(const Section(heading: 'Review', bodyMarkdown: 'Bring the report.', sourceSegmentIds: ['a']));
    expect(select([item]).highlight, 'Bring the report.');
  });

  test('pending shows a wait state unless a completed source is available', () {
    final pending = row(status: ConversationStatus.processing);
    expect(select([pending]).processing, isTrue);
    expect(select([pending, row()]).processing, isFalse);
    expect(select([row(status: ConversationStatus.failed)]).processing, isFalse);
  });

  test('selection stays bounded even on an unlimited history', () {
    expect(
        select(Iterable.generate(6800, (i) {
          if (i >= 16) fail('read past first batch');
          return row(locked: true);
        })).hasHighlight,
        isFalse);
  });
}
