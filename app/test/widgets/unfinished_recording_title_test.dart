import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversations/widgets/conversation_list_item.dart';
import 'package:omi/ui/ui.dart';

final _now = DateTime(2026, 12, 9, 9, 30);

ServerConversation _row(
  String id, {
  required DateTime start,
  Duration? length,
  String title = '',
  String? homeStep = 'transcribing',
  String? admission,
  ConversationStatus status = ConversationStatus.processing,
  List<TranscriptSegment> segments = const [],
}) {
  return ServerConversation(
    id: id,
    createdAt: start,
    startedAt: start,
    finishedAt: length == null ? null : start.add(length),
    structured: Structured(title, ''),
    status: status,
    homeStep: homeStep,
    transcriptionAdmission: admission,
    transcriptSegments: segments,
  );
}

void main() {
  late BuildContext context;

  Future<void> pump(WidgetTester tester) => tester.pumpWidget(
        MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Builder(builder: (c) => (context = c, const SizedBox()).$2),
        ),
      );

  // intl puts a narrow no-break space before AM/PM; compare with plain spaces.
  String title(ServerConversation c) =>
      withClock(Clock.fixed(_now), () => conversationRowTitle(context, c)).replaceAll('\u202f', ' ');

  testWidgets('two unfinished rows today read as their start time and length', (tester) async {
    await pump(tester);
    final early = _row('a', start: DateTime(2026, 12, 9, 6, 2), length: const Duration(minutes: 14));
    final late =
        _row('b', start: DateTime(2026, 12, 9, 8, 41), length: const Duration(minutes: 3), homeStep: 'writing_notes');
    expect(title(early), '6:02 AM · 14m');
    expect(title(late), '8:41 AM · 3m');
  });

  testWidgets("the server's Transcribing… stand-in is not a name", (tester) async {
    await pump(tester);
    final held = _row(
      'c',
      start: DateTime(2026, 12, 9, 6, 2),
      length: const Duration(minutes: 22),
      title: 'Transcribing…',
      admission: 'processing',
      homeStep: null,
    );
    expect(title(held), '6:02 AM · 22m');
  });

  testWidgets('an earlier day adds the short weekday, an older one the month and day', (tester) async {
    await pump(tester);
    final yesterday = _row('d', start: DateTime(2026, 12, 8, 18, 5), length: const Duration(minutes: 40));
    final older = _row('e', start: DateTime(2026, 11, 28, 7, 0), length: const Duration(minutes: 5));
    expect(title(yesterday), 'Tue 6:05 PM · 40m');
    expect(title(older), 'Nov 28 7:00 AM · 5m');
  });

  testWidgets('an unknown length shows the start time only', (tester) async {
    await pump(tester);
    expect(title(_row('f', start: DateTime(2026, 12, 9, 6, 2))), '6:02 AM');
  });

  testWidgets('named rows keep their name and nameless rows use timing even with words', (tester) async {
    await pump(tester);
    final start = DateTime(2026, 12, 9, 6, 2);
    expect(
        title(_row('g', start: start, length: const Duration(minutes: 9), title: 'Lunch with Sam')), 'Lunch with Sam');
    final worded = _row(
      'h',
      start: start,
      length: const Duration(minutes: 9),
      homeStep: 'writing_notes',
      segments: [
        TranscriptSegment(
            id: 's0',
            text: 'Call the dentist tomorrow.',
            speaker: 'SPEAKER_00',
            isUser: false,
            personId: null,
            start: 0,
            end: 2,
            translations: [])
      ],
    );
    expect(title(worded), '6:02 AM · 2s');
    final finished = _row('i',
        start: start, length: const Duration(minutes: 9), homeStep: 'ready', status: ConversationStatus.completed);
    expect(title(finished), OmiDateFormat.of(context).dateTime(start).replaceAll('\u202f', ' '));
  });
}
