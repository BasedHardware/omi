import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/ui/format/omi_date_format.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversations/widgets/synced_conversation_list_item.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/transcription_pending_conversations.dart';

import '../helpers/transcription_hold_wire.dart';

Future<AppLocalizations> _pump(WidgetTester tester, Future<ReprocessResult> Function(String) reprocess,
    {ServerConversation? conversation}) async {
  final provider = ConversationProvider(
    conversationListFetcher: () async => (items: <ServerConversation>[], ok: true),
    isSignedIn: () => true,
  );
  addTearDown(provider.dispose);
  await tester.pumpWidget(
    ChangeNotifierProvider<ConversationProvider>.value(
      value: provider,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Scaffold(
          body: SyncedConversationListItem(
            conversation: conversation ?? heldListRow(),
            date: DateTime.utc(2026, 11, 17),
            conversationIdx: 0,
            showReprocess: true,
            reprocess: reprocess,
          ),
        ),
      ),
    ),
  );
  await tester.pump();
  return AppLocalizations.of(tester.element(find.byType(Scaffold)));
}

void main() {
  setUpAll(initHeldWireEnv);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    TranscriptionPendingConversations.reset();
  });
  tearDown(TranscriptionPendingConversations.reset);

  testWidgets('synced rows switch to the date when the name goes away, including discarded rows', (tester) async {
    final start = DateTime(2026, 12, 24, 15, 40);
    const words = 'The first sentence of this recording.';
    ServerConversation row(String title, {bool discarded = false}) => ServerConversation(
          id: 'same',
          createdAt: start,
          structured: Structured(title, ''),
          status: ConversationStatus.completed,
          discarded: discarded,
          transcriptSegments: [
            TranscriptSegment(
                id: 's', text: words, speaker: null, isUser: false, personId: null, start: 0, end: 1, translations: []),
          ],
        );
    Future<ReprocessResult> unexpected(String id) async => throw StateError('unexpected retry');
    await _pump(tester, unexpected, conversation: row('Picnic'));
    expect(find.text('Picnic'), findsOneWidget);
    for (final discarded in [false, true]) {
      await _pump(tester, unexpected, conversation: row('', discarded: discarded));
      final dates = OmiDateFormat.of(tester.element(find.byType(SyncedConversationListItem)));
      expect(find.text(dates.dateTime(start)), findsOneWidget);
      expect(find.text(words), findsNothing);
      expect(find.text('Picnic'), findsNothing);
    }
  });

  testWidgets('a reprocess answered transcription pending says not transcribed, not nothing', (tester) async {
    final l10n = await _pump(tester,
        (id) => reProcessConversationServer(id, send: (_) async => heldJsonResponse(409, heldReprocess409Body)));
    await tester.tap(find.byIcon(Icons.refresh_outlined));
    await tester.pump();
    expect(find.text(l10n.summaryTranscriptionPendingBody), findsOneWidget);
    expect(find.text(l10n.somethingWentWrong), findsNothing);
    await tester.pumpAndSettle(const Duration(seconds: 5));
    // The expiry timer must not outlive the test body.
    TranscriptionPendingConversations.reset();
  });

  testWidgets('a reprocess of a recording the server gave up on promises no summary', (tester) async {
    final l10n = await _pump(
      tester,
      (id) => reProcessConversationServer(id, send: (_) async => heldJsonResponse(409, heldReprocess409Body)),
      conversation: ServerConversation.fromJson({
        ...heldListRowJson(),
        'transcription_wait': 'failed',
        'structured': {...heldListRowJson()['structured'] as Map<String, dynamic>, 'title': 'Venue planning'},
      }),
    );
    await tester.tap(find.byIcon(Icons.refresh_outlined));
    await tester.pump();
    expect(find.text(l10n.summaryTranscriptionFailedTitle), findsOneWidget);
    expect(find.text(l10n.summaryTranscriptionPendingBody), findsNothing);
    await tester.pumpAndSettle(const Duration(seconds: 5));
    TranscriptionPendingConversations.reset();
  });

  testWidgets('a reprocess inside the transcription window shows the waiting copy and the notice', (tester) async {
    final l10n = await _pump(
      tester,
      (id) => reProcessConversationServer(id, send: (_) async => heldJsonResponse(200, heldRetryWaitingJson())),
    );
    await tester.tap(find.byIcon(Icons.refresh_outlined));
    await tester.pump();
    expect(find.text(l10n.summaryTranscriptionPendingBody), findsOneWidget);
    expect(find.text(l10n.somethingWentWrong), findsNothing);
    await tester.pumpAndSettle(const Duration(seconds: 5));
  });

  testWidgets('a busy answer explains itself, not "Something went wrong"', (tester) async {
    final l10n = await _pump(tester, (_) async => const ReprocessBusy());
    await tester.tap(find.byIcon(Icons.refresh_outlined));
    await tester.pump();
    expect(find.text(l10n.summaryBusyBody), findsOneWidget);
    expect(find.text(l10n.somethingWentWrong), findsNothing);
    await tester.pumpAndSettle(const Duration(seconds: 5));
  });

  testWidgets('a rate-limited answer explains itself, not "Something went wrong"', (tester) async {
    final l10n = await _pump(tester, (_) async => const ReprocessRateLimited(retryAfter: Duration(minutes: 2)));
    await tester.tap(find.byIcon(Icons.refresh_outlined));
    await tester.pump();
    expect(find.text(l10n.summaryLimitBody), findsOneWidget);
    expect(find.text(l10n.somethingWentWrong), findsNothing);
    await tester.pumpAndSettle(const Duration(seconds: 5));
  });

  testWidgets('a failed reprocess is an error, no longer silent', (tester) async {
    final l10n = await _pump(tester, (_) async => const ReprocessFailed(statusCode: 500));
    await tester.tap(find.byIcon(Icons.refresh_outlined));
    await tester.pump();
    expect(find.text(l10n.somethingWentWrong), findsOneWidget);
    await tester.pumpAndSettle(const Duration(seconds: 10));
  });
}
