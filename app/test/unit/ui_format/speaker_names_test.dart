import 'dart:convert';

import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:intl/intl.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_speakers.dart';
import 'package:omi/backend/schema/person.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/ui/format/speaker_names.dart';
import 'package:omi/ui/format/diarization_label.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_meta.dart';
import 'package:omi/utils/constants.dart';

TranscriptSegment seg(int speakerId, {bool isUser = false, String? personId, String text = 'hi'}) => TranscriptSegment(
      id: '$speakerId-$text',
      text: text,
      speaker: 'SPEAKER_${speakerId.toString().padLeft(2, '0')}',
      speakerId: speakerId,
      isUser: isUser,
      personId: personId,
      start: 0,
      end: 1,
      translations: const [],
    );

/// Speech the batch diarizer placed with no voice: each stretch carries a label of its own.
TranscriptSegment gap(int speakerId, {bool isUser = false, String? personId}) =>
    seg(speakerId, isUser: isUser, personId: personId, text: 'gap')..speaker = 'BATCH_UNASSIGNED_unit_$speakerId';

Person person(String id, String name) =>
    Person(id: id, name: name, createdAt: DateTime(2026), updatedAt: DateTime(2026));

/// One speaker vocabulary on every surface: "You", people's names, "Omi", and dense "Speaker N".
void main() {
  final en = lookupAppLocalizations(const Locale('en'));

  test('on-device engines carry no speaker label in UI or transcript exports', () {
    final segment = seg(0, text: 'Synthetic speech.')..sttProvider = 'on_device:parakeet_v2';
    expect(SpeakerNames.forSegments([segment], l10n: en).forSegment(segment), '');
    expect(TranscriptSegment.segmentsAsString([segment], l10n: en, people: const [], ownerName: 'Test'),
        'Synthetic speech.');
  });

  test('unlabeled local speech consumes no number on screen or in an exported slice', () {
    final local = seg(7)..sttProvider = 'on_device:parakeet_v2';
    final cloud = seg(42, text: 'Hello');
    final rows = [local, cloud];
    expect(SpeakerNames.forSegments(rows, l10n: en).forSegment(cloud), 'Speaker 1');
    expect(TranscriptSegment.getDisplaySpeakerId(42, rows), 1);
    expect(TranscriptSegment.segmentsAsString([cloud], numberingSegments: rows, l10n: en, people: [], ownerName: 'Ada'),
        'Speaker 1: Hello');
  });

  test('unlabeled local audio cannot qualify a reused live voice or collapse genuine voices', () {
    final hidden = [for (int i = 0; i < 9; i++) seg(i)..sttProvider = 'on_device:test'];
    hidden.first.end = 12;
    final short = seg(0);
    final substantial = seg(42)..end = 7;
    final rows = [...hidden, short, substantial];
    final live = SpeakerNames.forSegments(rows, l10n: en, deferShortVoices: true);
    expect(live.forSegment(short), en.unnamedSpeakerLabel);
    expect(live.forSegment(substantial), en.speakerWithId('1'));
    expect(SpeakerNames.forSegments(rows, l10n: en).forSegment(short), en.speakerWithId('1'));
  });

  test('the header cannot infer an owner, person or extra voice from on-device speech', () {
    final rows = [
      seg(2, isUser: true)..sttProvider = 'on_device:test',
      seg(3, personId: 'hidden')..sttProvider = 'on_device:test',
      seg(4)..sttProvider = 'on_device:test',
      seg(5, personId: 'known'),
      seg(6),
    ];
    final meta = ConversationDetailMeta.participants(rows,
        you: 'You',
        personName: (id) => id == 'known' ? 'Ada' : 'Bo',
        speakers: const ConversationSpeakers(status: 'resolved', participantSpeakerIds: [2, 3, 4, 5, 6]));
    expect(meta.named, ['Ada']);
    expect(meta.unnamed, 1);
    expect(meta.uncounted, isFalse);
  });

  test('anonymous speakers are numbered densely in order of first appearance', () {
    // Owner is SPEAKER_00; the others are 2 and 7 (a provider restart left a gap).
    final segments = [seg(0, isUser: true), seg(7), seg(2), seg(7), seg(0, isUser: true)];
    final names = SpeakerNames.forSegments(segments, l10n: en);
    expect(segments.map(names.forSegment).toList(), ['You', 'Speaker 1', 'Speaker 2', 'Speaker 1', 'You']);
  });

  test('naming a person does not renumber the others', () {
    final before = [seg(1), seg(2), seg(3)];
    final after = [seg(1), seg(2, personId: 'p1'), seg(3)];
    final people = [person('p1', 'Ada')];
    final names = SpeakerNames.forSegments(after, people: people, l10n: en);
    expect(after.map(names.forSegment).toList(), ['Speaker 1', 'Ada', 'Speaker 3']);
    expect(SpeakerNames.forSegments(before, l10n: en).forSegment(before[2]), 'Speaker 3');
  });

  group('speech the diarizer placed with no voice', () {
    test('reads plain Speaker, takes no number, and leaves the voices their own', () {
      final rows = [gap(1), seg(2), gap(3), seg(0, isUser: true), seg(4), seg(2)];
      final names = SpeakerNames.forSegments(rows, l10n: en);
      expect(rows.map(names.forSegment), ['Speaker', 'Speaker 1', 'Speaker', 'You', 'Speaker 2', 'Speaker 1']);
      expect(TranscriptSegment.getDisplaySpeakerId(4, rows), 2);
      expect(
        TranscriptSegment.segmentsAsString(rows, l10n: en, people: const [], ownerName: 'Test')
            .split('\n\n')
            .first
            .trim(),
        'Speaker: gap',
        reason: 'copied and shared text says what the screen says',
      );
    });

    test('the label decides, not the id a gap may share with a real voice', () {
      final rows = [seg(5), gap(5), seg(6)];
      final names = SpeakerNames.forSegments(rows, l10n: en);
      expect(rows.map(names.forSegment), ['Speaker 1', 'Speaker', 'Speaker 2']);
    });

    test('does not fold real voices into Others', () {
      final rows = [
        for (var id = 0; id < 8; id++) seg(id)..end = 10,
        for (var id = 100; id < 120; id++) gap(id)..end = 60,
      ];
      final names = SpeakerNames.forSegments(rows, l10n: en);
      expect(rows.take(8).map(names.forSegment), [for (var n = 1; n <= 8; n++) 'Speaker $n']);
      expect(rows.skip(8).map(names.forSegment).toSet(), {'Speaker'});
    });

    test('a name given to unplaced speech does not lift a brief voice with the same id out of Others', () {
      final rows = [
        for (var id = 0; id < 9; id++) seg(id)..end = id == 8 ? 0.1 : 10,
        gap(8, personId: 'p1')..end = 60,
      ];
      final names = SpeakerNames.forSegments(rows, people: [person('p1', 'Ada')], l10n: en);
      expect(names.forSegment(rows[8]), 'Others');
      expect(names.forSegment(rows[9]), 'Ada');
    });

    test('only the label the batch pipeline writes counts, whatever the id', () {
      bool unplaced(String? label, {int id = 3}) => (seg(id)..speaker = label).isUnplacedSpeech;
      expect(unplaced('BATCH_UNASSIGNED_unit_0'), isTrue);
      expect(unplaced('BATCH_UNASSIGNED_unit_0', id: 4200), isTrue);
      for (final label in [null, '', 'SPEAKER_3', 'BATCH_UNIT_3', 'X_BATCH_UNASSIGNED_3']) {
        expect(unplaced(label), isFalse, reason: '$label');
      }
    });

    test('keeps a name somebody gave it, and the other gaps and numbers do not move', () {
      final people = [person('p1', 'Ada')];
      final rows = [gap(1, personId: 'p1'), gap(2), seg(3), gap(4, isUser: true), gap(5, personId: 'deleted')];
      final names = SpeakerNames.forSegments(rows, people: people, l10n: en);
      expect(rows.map(names.forSegment), ['Ada', 'Speaker', 'Speaker 1', 'You', 'Speaker']);
    });

    test('stays unnumbered on the live page too', () {
      final rows = [gap(1)..end = 9, seg(2)..end = 9];
      final names = SpeakerNames.forSegments(rows, deferShortVoices: true, l10n: en);
      expect(rows.map(names.forSegment), ['Speaker', 'Speaker 1']);
    });

    test('a long recording: 1,170 rows, about a quarter of them gaps, twelve voices', () {
      final rows = [
        for (var i = 0; i < 1170; i++)
          if (i % 13 == 0)
            (seg(0, isUser: true)..end = 4)
          else if (i % 4 == 1)
            gap(1000 + i)
          else
            // Seven voices that talk, five that say a word or two.
            (seg(1 + (i % 90 < 5 ? 7 + i % 5 : i % 7))..end = i % 90 < 5 ? 0.1 : 4),
      ];
      final gaps = rows.where((row) => row.isUnplacedSpeech).length;
      expect(gaps, inInclusiveRange(250, 300));
      final names = SpeakerNames.forSegments(rows, l10n: en);
      final shown = {for (final row in rows) names.forSegment(row)};
      expect(rows.where((row) => names.forSegment(row) == 'Speaker').length, gaps);
      expect(shown.where((name) => name.startsWith('Speaker ')), hasLength(7));
      expect(shown, containsAll(['You', 'Speaker', 'Others']));
      expect(SpeakerNames.denseOrdinals(rows).length, 12, reason: 'numbers count voices, not gaps');

      final header = ConversationDetailMeta.participants(
        rows.where((row) => row.speakerId < 8 || row.isUnplacedSpeech).toList(),
        you: 'You',
        speakers:
            ConversationSpeakers(status: 'resolved', participantSpeakerIds: [for (var id = 1; id < 2200; id++) id]),
      );
      expect(header.named, ['You']);
      expect((header.unnamed, header.uncounted), (7, false));
    });

    test('is not one more person in the header, and is not hidden while nobody has been counted', () {
      final rows = [seg(0, isUser: true), seg(1), gap(2), gap(3)];
      final counted = ConversationDetailMeta.participants(rows,
          you: 'You', speakers: const ConversationSpeakers(status: 'resolved', participantSpeakerIds: [1, 2, 3]));
      expect((counted.unnamed, counted.uncounted), (1, false));
      final unresolved = ConversationDetailMeta.participants([rows.first, rows.last], you: 'You');
      expect((unresolved.unnamed, unresolved.uncounted), (0, true));
    });
  });

  test('live short socket epochs stay unnamed and do not spend ordinals', () {
    final rows = [for (var id = 4; id <= 8; id++) seg(id)];
    final names = SpeakerNames.forSegments(rows, deferShortVoices: true, l10n: en);
    expect(rows.map(names.forSegment).toSet(), {'Speaker'});
    expect(rows.map((r) => r.speakerId).toSet().length, 5);
    final qualified = [...rows, seg(20)..end = 5, seg(21)..end = 5];
    final next = SpeakerNames.forSegments(qualified, deferShortVoices: true, l10n: en);
    expect(qualified.take(5).map(next.forSegment).toSet(), {'Speaker'});
    expect(qualified.skip(5).map(next.forSegment), ['Speaker 1', 'Speaker 2']);
    expect(next.anonymousName(50), 'Speaker', reason: 'new arrivals have no evidence yet');
  });

  test('live evidence pools short turns once and allocates in qualification order', () {
    final first = seg(4)..end = 2.5;
    final second = seg(4)
      ..start = 3
      ..end = 5.5;
    final substantial = seg(8)..end = 5;
    final rows = [first, substantial, second];
    final names = SpeakerNames.forSegments(rows, deferShortVoices: true, l10n: en);
    expect(names.forSegment(substantial), 'Speaker 1');
    expect(names.forSegment(first), 'Speaker 2');
    final repeats = [
      first,
      seg(4)..end = 4.99,
      seg(9)
        ..start = -1
        ..end = -1
    ];
    final pending = SpeakerNames.forSegments(repeats, deferShortVoices: true, l10n: en);
    expect(repeats.map(pending.forSegment).toSet(), {'Speaker'});
  });

  test('live deferral preserves owner and manual names without guessing another owner', () {
    final rows = [seg(4, isUser: true), seg(5, personId: 'ada'), seg(6), seg(7, isUser: true)];
    final names = SpeakerNames.forSegments(rows, people: [person('ada', 'Ada')], deferShortVoices: true, l10n: en);
    expect(rows.map(names.forSegment), ['You', 'Ada', 'Speaker', 'You']);
  });

  test('Omi is "Omi", never "Speaker 100", and never takes a number', () {
    final segments = [seg(omiSpeakerId), seg(4)];
    final names = SpeakerNames.forSegments(segments, l10n: en);
    expect(names.forSegment(segments[0]), 'Omi');
    expect(names.forSegment(segments[1]), 'Speaker 1');
  });

  test('an unknown person id falls back to Speaker N; an explicit person wins', () {
    final segments = [seg(3, personId: 'gone')];
    final names = SpeakerNames.forSegments(segments, l10n: en);
    expect(names.forSegment(segments[0]), 'Speaker 1');
    expect(names.forSegment(segments[0], person: person('x', 'Grace')), 'Grace');
  });

  test('unresolved chunk ids do not appear as dozens of people', () {
    final segments = [seg(0, isUser: true), seg(27), seg(28, personId: 'p1'), seg(30)];
    final names = SpeakerNames.forSegments(segments, people: [person('p1', 'Ada')], unresolved: true, l10n: en);
    expect(segments.map(names.forSegment), ['You', 'Speaker', 'Ada', 'Speaker']);
    expect(names.anonymousName(27), 'Speaker');
    expect(names.anonymousName(30), 'Speaker');
  });

  test('unresolved keeps Omi and falls back on a missing or blank name', () {
    final segments = [seg(omiSpeakerId), seg(27, personId: 'gone'), seg(28, personId: 'blank')];
    final names = SpeakerNames.forSegments(segments, people: [person('blank', '  ')], unresolved: true, l10n: en);
    expect(segments.map(names.forSegment), ['Omi', 'Speaker', 'Speaker']);
  });

  test('owner name replaces "You" only when given', () {
    final segments = [seg(0, isUser: true)];
    expect(SpeakerNames.forSegments(segments, l10n: en).forSegment(segments[0]), 'You');
    expect(SpeakerNames.forSegments(segments, ownerName: 'Dana', l10n: en).forSegment(segments[0]), 'Dana');
    expect(SpeakerNames.forSegments(segments, ownerName: '  ', l10n: en).forSegment(segments[0]), 'You');
  });

  test('getDisplaySpeakerId matches the resolver', () {
    final segments = [seg(0, isUser: true), seg(5), seg(9)];
    expect(TranscriptSegment.getDisplaySpeakerId(5, segments), 1);
    expect(TranscriptSegment.getDisplaySpeakerId(9, segments), 2);
    expect(TranscriptSegment.getDisplaySpeakerId(11, segments), 3, reason: 'unseen ids number after the known ones');
  });

  test('raw 378/379 never become labels, including old Review responses', () {
    final rows = [seg(378), seg(379)];
    final names = SpeakerNames.forSegments(rows, l10n: en);
    expect(rows.map(names.forSegment), ['Speaker 1', 'Speaker 2']);
    expect(SpeakerNames.excerptLabel(isUser: false, speakerLabel: 'Speaker 379', l10n: en), 'Speaker');
    expect(SpeakerNames.excerptLabel(isUser: false, speakerLabel: 'Speaker B', l10n: en), 'Speaker 2');
    expect(SpeakerNames.excerptLabel(isUser: false, speakerLabel: 'Others', l10n: en), 'Others');
    expect(SpeakerNames.excerptLabel(isUser: false, speakerLabel: 'Unknown speaker', l10n: en), 'Speaker');
    expect(() => '${DiarizationLabel.fromRaw(379)}', throwsUnsupportedError);
    expect(DiarizationLabel.fromRaw(379).rawForTransport, 379);
  });

  test('voices grouped under Others do not spend the next visible speaker number', () {
    final rows = [for (var id = 400; id < 724; id++) seg(id), seg(725)..end = 30];
    final names = SpeakerNames.forSegments(rows, l10n: en);
    expect(rows.take(324).map(names.forSegment).toSet(), {'Others'});
    expect(names.forSegment(rows.last), 'Speaker 1');
    expect(TranscriptSegment.getDisplaySpeakerId(725, rows), 1);
    expect(
      TranscriptSegment.segmentsAsString(
        [rows.last],
        numberingSegments: rows,
        people: const [],
        l10n: en,
        ownerName: 'Test',
      ),
      'Speaker 1: hi',
    );
    expect(rows.last.speakerId, 725);
  });

  test('live numbering skips collapsed voices but keeps unqualified turns plain', () {
    final rows = [seg(1), for (var id = 200; id < 210; id++) seg(id)..end = 5, seg(300)..end = 30];
    final names = SpeakerNames.forSegments(rows, l10n: en, deferShortVoices: true);
    expect(names.forSegment(rows.first), 'Speaker');
    expect(names.forSegment(rows.last), 'Speaker 7');
    expect(rows.map(names.forSegment).where((label) => label == 'Others'), hasLength(4));
  });

  test('over-split tiny voices collapse, substantial and named voices stay', () {
    final rows = [seg(378)..end = 30, for (var id = 400; id < 417; id++) seg(id), seg(379, personId: 'ada')];
    final names = SpeakerNames.forSegments(rows, people: [person('ada', 'Ada')], l10n: en);
    expect(names.forSegment(rows.first), 'Speaker 1');
    expect(rows.skip(1).take(17).map(names.forSegment).toSet(), {'Others'});
    expect(names.forSegment(rows.last), 'Ada');
  });

  test('resolved over-split headers omit a numeric people count', () {
    final rows = [seg(0, isUser: true), for (var id = 378; id < 395; id++) seg(id)];
    final meta = ConversationDetailMeta.participants(rows,
        you: 'You',
        speakers:
            ConversationSpeakers(status: 'resolved', participantSpeakerIds: [for (var id = 378; id < 395; id++) id]));
    expect(meta.named, ['You']);
    expect(meta.unnamed, 0);
    expect(meta.uncounted, isTrue);
  });

  group('export (segmentsAsString)', () {
    setUp(() async {
      TestWidgetsFlutterBinding.ensureInitialized();
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
    });

    tearDown(() => Intl.defaultLocale = null);

    test('uses the same names as the screen, localized, owner by given name', () {
      final segments = [seg(0, isUser: true, text: 'Hello'), seg(3, text: 'Hi'), seg(omiSpeakerId, text: 'Noted')];
      final de = lookupAppLocalizations(const Locale('de'));
      final out = TranscriptSegment.segmentsAsString(segments, l10n: de, ownerName: 'Dana', people: const []);
      expect(out, contains('Dana: Hello'));
      expect(out, contains('${de.speakerWithId('1')}: Hi'));
      expect(out, contains('Omi: Noted'));
      expect(out, isNot(contains('Speaker 100')));
      expect(out, isNot(contains('User:')));
    });

    test('defaults: localized "You" from the app locale when no given name is set', () {
      Intl.defaultLocale = 'fr';
      final segments = [seg(0, isUser: true, text: 'Salut'), seg(2, text: 'Bonjour')];
      final fr = lookupAppLocalizations(const Locale('fr'));
      final out = TranscriptSegment.segmentsAsString(segments);
      expect(out, contains('${fr.you}: Salut'));
      expect(out, contains('${fr.speakerWithId('1')}: Bonjour'));
    });

    test('a slice keeps the whole conversation\'s numbering when told', () {
      final all = [seg(1, text: 'a'), seg(2, text: 'b')];
      final out = TranscriptSegment.segmentsAsString([all[1]], l10n: en, numberingSegments: all, people: const []);
      expect(out, 'Speaker 2: b');
    });

    test('an unavailable resolution exports the neutral "Speaker" label', () async {
      final now = DateTime.now();
      SharedPreferences.setMockInitialValues({
        'cachedPeople': [
          jsonEncode({
            'id': 'p1',
            'name': 'Ada',
            'created_at': now.toUtc().toIso8601String(),
            'updated_at': now.toUtc().toIso8601String(),
          }),
        ],
      });
      await SharedPreferencesUtil.init();

      final conversation = ServerConversation(
        id: 'c-export',
        createdAt: DateTime(2026),
        structured: Structured('Title', 'Summary'),
        transcriptSegments: [
          seg(0, isUser: true, text: 'Mine'),
          seg(27, text: 'Unsure voice'),
          seg(28, personId: 'p1', text: 'Known voice'),
        ],
        speakerResolution: const ConversationSpeakers(status: 'unavailable'),
      );
      final out = conversation.getTranscript();

      expect(out, contains('You: Mine'));
      expect(out, contains('Ada: Known voice'));
      expect(out, contains('Speaker: Unsure voice'));
      expect(out, isNot(contains('Speaker ?')));
      expect(out, isNot(contains('Speaker 1')));
    });
  });
}
