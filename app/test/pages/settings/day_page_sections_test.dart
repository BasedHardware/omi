import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/http/api/conversations.dart' show ReprocessResult, ReprocessTranscriptionPending;
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/day_page_sections.dart';
import 'package:omi/providers/transcription_pending_conversations.dart';

Widget _app(Widget child) => MaterialApp(
      locale: const Locale('en', 'US'),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: Scaffold(body: SingleChildScrollView(child: child)),
    );

void main() {
  final day = DateTime(2026, 12, 3);

  testWidgets('lists the day\'s conversations with Try Again on a retryable failure', (tester) async {
    final retried = <String>[];
    var reloads = 0;
    final failed = ServerConversation(
      id: 'failed-1',
      createdAt: day.add(const Duration(hours: 14, minutes: 5)),
      startedAt: day.add(const Duration(hours: 14, minutes: 5)),
      structured: Structured('', ''),
      status: ConversationStatus.failed,
    );
    final done = ServerConversation(
      id: 'done-1',
      createdAt: day.add(const Duration(hours: 16, minutes: 10)),
      startedAt: day.add(const Duration(hours: 16, minutes: 10)),
      finishedAt: day.add(const Duration(hours: 17, minutes: 2)),
      structured: Structured('Invented roadmap review', ''),
      status: ConversationStatus.completed,
    );
    await tester.pumpWidget(_app(DayConversationsSection(
      title: const Text('Conversations'),
      conversations: [done, failed],
      reprocess: (id) async {
        retried.add(id);
        return ReprocessResult.fromConversation(null);
      },
      onRetried: () => reloads++,
    )));
    expect(find.text('Conversations'), findsOneWidget);
    expect(find.text('Invented roadmap review'), findsOneWidget);
    expect(find.textContaining(RegExp(r'^Recording · 2:05\sPM$')), findsOneWidget);
    expect(find.byKey(const ValueKey('day_conversation_retry_done-1')), findsNothing);

    await tester.tap(find.byKey(const ValueKey('day_conversation_retry_failed-1')));
    await tester.pumpAndSettle();
    expect(retried, ['failed-1']);
    expect(reloads, 1);
  });

  // A failed summary left Home (David, 2026-12-06): the Day page labels it and offers Try Again, through
  // the same retry as the Activity log.
  ServerConversation summaryFailed() => ServerConversation(
        id: 'summary-1',
        createdAt: day.add(const Duration(hours: 9)),
        startedAt: day.add(const Duration(hours: 9)),
        structured: Structured('Standup', ''),
        status: ConversationStatus.completed,
        summaryRetryable: true,
      );

  testWidgets('a failed summary says Summary failed and Try Again redoes it', (tester) async {
    final retried = <String>[];
    await tester.pumpWidget(_app(DayConversationsSection(
      title: const Text('Conversations'),
      conversations: [summaryFailed()],
      reprocess: (id) async {
        retried.add(id);
        return ReprocessResult.fromConversation(null);
      },
    )));
    expect(find.text('Standup'), findsOneWidget);
    expect(find.text('Summary failed'), findsOneWidget);
    expect(find.text('Processing failed'), findsNothing);
    await tester.tap(find.byKey(const ValueKey('day_conversation_retry_summary-1')));
    await tester.pumpAndSettle();
    expect(retried, ['summary-1']);
  });

  testWidgets('Try Again answered "not transcribed yet" marks the row waiting, not an error', (tester) async {
    await tester.pumpWidget(_app(DayConversationsSection(
      title: const Text('Conversations'),
      conversations: [summaryFailed()],
      reprocess: (id) async => const ReprocessTranscriptionPending(),
    )));
    await tester.tap(find.byKey(const ValueKey('day_conversation_retry_summary-1')));
    await tester.pumpAndSettle();
    expect(TranscriptionPendingConversations.contains('summary-1'), isTrue);
    expect(find.text('Something went wrong'), findsNothing);
    // The mark expires on a timer; clear it before the tree goes.
    TranscriptionPendingConversations.reset();
    await tester.pumpAndSettle();
  });

  testWidgets('Dream\'s note counts people first, then other changes, and opens Review', (tester) async {
    var opened = 0;
    await tester.pumpWidget(_app(DreamDayRow(people: 24, other: 3, onReview: () => opened++)));
    expect(find.text('Dream tidied up 24 people'), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('day_dream_row')));
    expect(opened, 1);

    await tester.pumpWidget(_app(DreamDayRow(people: 0, other: 1, onReview: () {})));
    expect(find.text('Dream made 1 change'), findsOneWidget);
  });
}
