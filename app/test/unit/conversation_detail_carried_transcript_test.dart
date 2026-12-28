import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/conversation_summary_selection.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/folder_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// A transcript kept across a list refresh (ServerConversation.keepingTranscriptOf) may be out of
/// date: the server can have re-transcribed, re-labelled speakers or synced more audio since. The
/// detail page must re-read it rather than show the kept lines as current.
TranscriptSegment _line(String text) => TranscriptSegment(
      id: text,
      text: text,
      speaker: 'SPEAKER_0',
      isUser: true,
      personId: null,
      start: 0,
      end: 1,
      translations: [],
    );

ServerConversation _row({required List<TranscriptSegment> lines}) => ServerConversation(
      id: 'conversation-1',
      createdAt: DateTime.utc(2026, 10, 25, 9),
      structured: Structured('Ski trip', 'A useful summary.'),
      transcriptSegments: lines,
      // App results present, so the page's separate app-results fill does not fetch.
      appResults: [AppResponse('summary', appId: 'app-1')],
    );

/// No summary edit can be saved until [online].
class _OfflineSaves extends ConversationDetailProvider {
  _OfflineSaves({super.fetchConversation});

  bool online = false;
  final List<(String, String)> saved = [];

  @override
  Future<bool> persistSummaryEdit(String conversationId, String? appId, String content) async {
    if (online) saved.add((conversationId, content));
    return online;
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late int reads;

  setUp(() async {
    SharedPreferences.setMockInitialValues({'has_first_conversation': true});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    reads = 0;
  });

  Future<_OfflineSaves> open(WidgetTester tester, ServerConversation row,
      {Future<void> Function(ConversationDetailProvider)? before}) async {
    final conversations = ConversationProvider(isSignedIn: () => false)
      ..conversations = [row]
      ..groupedConversations = {
        conversationLocalDayKey(row.createdAt): [row],
      };
    final detail = _OfflineSaves(fetchConversation: (_) async {
      reads++;
      return _row(lines: [_line('fresh')]);
    });
    final apps = AppProvider();
    detail.setProviders(apps, conversations);
    addTearDown(() {
      detail.dispose();
      conversations.dispose();
      apps.dispose();
    });
    await before?.call(detail);
    await tester.pumpWidget(MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: MultiProvider(
        providers: [
          ChangeNotifierProvider<ConversationProvider>.value(value: conversations),
          ChangeNotifierProvider<ConversationDetailProvider>.value(value: detail),
          ChangeNotifierProvider<AppProvider>.value(value: apps),
          ChangeNotifierProvider(create: (_) => FolderProvider(foldersFetcher: () async => [])),
          ChangeNotifierProvider(create: (_) => ConnectivityProvider()),
          ChangeNotifierProvider(create: (_) => PeopleProvider()),
          ChangeNotifierProvider(
            create: (_) => IntegrationProvider(
              fetchStatus: (_) async => null,
              saveStatus: (_, __) async => false,
              deleteStatus: (_) async => false,
              persistPref: (_, __) async {},
            ),
          ),
        ],
        child: ConversationDetailPage(conversation: row),
      ),
    ));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    return detail;
  }

  testWidgets('opening a conversation whose transcript was carried re-reads it', (tester) async {
    final listRow = _row(lines: const []);
    final carried = listRow.keepingTranscriptOf(_row(lines: [_line('old')]));
    expect(carried.transcriptCarried, isTrue);

    final detail = await open(tester, carried);

    expect(reads, 1);
    expect(detail.conversation.transcriptSegments.single.text, 'fresh');
    await tester.tap(find.byKey(const Key('conversation_tab_transcript')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.textContaining('fresh', findRichText: true), findsWidgets);
    expect(find.textContaining('old', findRichText: true), findsNothing);
  });

  testWidgets('opening a cached server transcript refreshes detail intent once', (tester) async {
    await open(tester, _row(lines: [_line('current')]));

    // Trusted cached data still needs this open's narrow notes-escalation lease.
    expect(reads, 1);
  });

  const changed = "The summary changed, so your edit wasn't saved. Double-tap the summary to see your text.";
  for (final (name, id, over, message) in [
    ('a failed save offers Try Again', 'conversation-1', 'summary', 'Failed to save. Please check your connection.'),
    ('a changed summary points at the editor', 'conversation-1', 'before', changed),
    ('another conversation says nothing here', 'conversation-2', 'summary', null),
  ]) {
    testWidgets('an unsaved rewrite when its conversation of another day is opened: $name', (tester) async {
      await open(tester, _row(lines: [_line('current')]), before: (detail) async {
        final edited = ServerConversation(
          id: id,
          createdAt: DateTime.utc(2026, 10, 25, 9),
          structured: Structured('Ski trip', 'A useful summary.'),
          appResults: [AppResponse('summary', appId: 'app-1')],
        );
        detail.selectedDate = conversationLocalDayKey(edited.createdAt);
        detail.setCachedConversation(edited);
        await detail.saveEditingSummarySelection(
          ConversationSummarySelection(
              content: over, kind: ConversationSummaryKind.app, appId: 'app-1', resultIndex: 0),
          'My rewrite',
        );
        expect(detail.hasUnsavedSummaryEdit(id), isTrue);
        // The reader was last on a conversation of another day.
        final other = ServerConversation(
            id: 'other', createdAt: DateTime.utc(2026, 10, 12, 9), structured: Structured('Other', 'Other'));
        detail.selectedDate = conversationLocalDayKey(other.createdAt);
        detail.setCachedConversation(other);
        detail.clearError();
      });
      await tester.pump(const Duration(milliseconds: 400));
      final failed = message != null && message != changed;
      if (message != null) expect(find.text(message), findsOneWidget);
      expect(find.text(changed), message == changed ? findsOneWidget : findsNothing);
      expect(find.text('Try Again'), failed ? findsOneWidget : findsNothing);
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump(const Duration(seconds: 10));
    });
  }

  for (final change in [
    'another conversation opens',
    'a newer rewrite fails',
    'the summary changes',
    'the page closes'
  ]) {
    testWidgets('Try Again saves only the edit it was offered for: $change', (tester) async {
      final row = _row(lines: [_line('current')]);
      final detail = await open(tester, row);
      Future<void> rewrite(String text) =>
          detail.saveEditingSummarySelection(ConversationSummarySelection.select(detail.conversation), text);
      await rewrite('My rewrite');
      await tester.pump(const Duration(milliseconds: 400));
      await tester.pump(const Duration(milliseconds: 400));
      // Kept as the thumb that is already on its way down.
      final tryAgain = tester.widget<SnackBarAction>(find.byType(SnackBarAction)).onPressed;

      switch (change) {
        case 'another conversation opens':
          final other = ServerConversation(
            id: 'conversation-2',
            createdAt: row.createdAt,
            structured: Structured('Other', 'Other'),
            appResults: [AppResponse('other summary', appId: 'app-1')],
          );
          detail.setCachedConversation(other);
          await rewrite('Rewrite of the other');
        case 'a newer rewrite fails':
          await rewrite('Newer rewrite');
        case 'the summary changes':
          detail.conversation.appResults.single.content = 'Changed summary';
          detail.setCachedConversation(detail.conversation);
        case 'the page closes':
          tester.state<NavigatorState>(find.byType(Navigator).first).pushAndRemoveUntil(
              MaterialPageRoute<void>(builder: (_) => const Scaffold(body: SizedBox())), (_) => false);
      }
      for (var i = 0; i < 6; i++) {
        await tester.pump(const Duration(milliseconds: 300));
      }

      detail.online = true;
      final offers = find.text('Try Again');
      expect(offers, change == 'a newer rewrite fails' ? findsOneWidget : findsNothing);
      expect(find.text(changed), change == 'the summary changes' ? findsOneWidget : findsNothing);
      if (change != 'the page closes') {
        tryAgain();
        await tester.pump();
        expect(detail.saved, isEmpty);
      }
      if (change == 'a newer rewrite fails') {
        await tester.tap(offers);
        await tester.pump();
        expect(detail.saved, [('conversation-1', 'Newer rewrite')]);
      }
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump(const Duration(seconds: 10));
    });
  }

  testWidgets('returning to the app re-reads the open conversation', (tester) async {
    await open(tester, _row(lines: [_line('current')]));

    tester
        .state<ConversationDetailPageState>(find.byType(ConversationDetailPage))
        .didChangeAppLifecycleState(AppLifecycleState.resumed);
    await tester.pump();

    // One quiet read on entry, then one fresh read on resume.
    expect(reads, 2);
  });
}
