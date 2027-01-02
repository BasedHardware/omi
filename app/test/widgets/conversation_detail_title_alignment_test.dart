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
import 'package:omi/pages/conversation_detail/widgets.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_detail_header.dart';
import 'package:omi/pages/conversations/widgets/conversation_list_item.dart' show conversationRowTitle;
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/folder_provider.dart';
import 'package:omi/ui/format/omi_date_format.dart';
import 'package:omi/ui/ui.dart';

import '../helpers/render_shells.dart';

class _TitlePersistenceSpy extends ConversationDetailProvider {
  final savedTitles = <String>[];

  @override
  Future<bool> persistTitleEdit(String conversationId, String title) async {
    savedTitles.add(title);
    return true;
  }
}

void main() {
  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  for (final initialTitle in ['Short title', '']) {
    testWidgets('detail title layout and recording fallback: $initialTitle', (tester) async {
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);

      final conversation = ServerConversation(
        id: 'title-alignment',
        createdAt: DateTime(2026, 9, 28, 12),
        structured: Structured(initialTitle, '', emoji: '🧠'),
      );
      final detail = _TitlePersistenceSpy()
        ..selectedDate = conversationLocalDayKey(conversation.createdAt)
        ..setCachedConversation(conversation)
        ..titleController = TextEditingController(text: conversation.structured.title)
        ..titleFocusNode = FocusNode();
      final folders = FolderProvider(foldersFetcher: () async => []);
      addTearDown(detail.dispose);
      addTearDown(folders.dispose);

      await tester.pumpWidget(
        MultiProvider(
          providers: [
            ChangeNotifierProvider<ConversationDetailProvider>.value(value: detail),
            ChangeNotifierProvider<FolderProvider>.value(value: folders),
          ],
          child: MaterialApp(
            theme: buildOmiTheme(),
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            home: Scaffold(body: ConversationDetailHeader(onOpenRecordings: (_) {})),
          ),
        ),
      );

      final titleField = find.byType(ConversationTitleField);
      const lineHeight = 28.0 * 1.15; // OmiType.title1 with the header's line height.

      void expectLines(int lines) {
        expect(tester.getSize(titleField).height, closeTo(lineHeight * lines, 1));
      }

      expect(find.text('🧠'), findsNothing);
      expectLines(1);
      if (initialTitle.isEmpty) {
        expect(
          find.text(OmiDateFormat.of(tester.element(titleField)).dateTime(conversation.createdAt.toLocal())),
          findsOneWidget,
        );
        expect(find.text('Untitled Conversation'), findsNothing);
        expect(detail.titleController!.text, isEmpty);
        expect(conversation.structured.title, isEmpty);
      }

      // Rename without an edit must never persist the displayed date placeholder.
      await tester.tap(titleField);
      await tester.pump();
      expect(detail.titleFocusNode!.hasFocus, isTrue);
      detail.titleFocusNode!.unfocus();
      await tester.pump();
      expect(detail.savedTitles, isEmpty);
      expect(detail.titleController!.text, initialTitle);
      expect(conversation.structured.title, initialTitle);

      detail.titleController!.text = 'First line\nSecond line';
      await tester.pump();
      expectLines(2);

      detail.titleController!.text = 'One\nTwo\nThree\nFour';
      await tester.pump();
      expectLines(3);
    });
  }

  testWidgets('a recording still transcribing is titled by its time and length, as its Home row is', (tester) async {
    final conversation = ServerConversation(
      id: 'title-transcribing',
      createdAt: DateTime(2026, 9, 28, 12),
      startedAt: DateTime(2026, 9, 28, 12),
      finishedAt: DateTime(2026, 9, 28, 12, 14),
      status: ConversationStatus.processing,
      structured: Structured('Transcribing…', ''),
    );
    final detail = _TitlePersistenceSpy()
      ..selectedDate = conversationLocalDayKey(conversation.createdAt)
      ..setCachedConversation(conversation)
      ..titleController = TextEditingController(text: conversation.structured.title)
      ..titleFocusNode = FocusNode();
    final folders = FolderProvider(foldersFetcher: () async => []);
    addTearDown(detail.dispose);
    addTearDown(folders.dispose);
    await pumpRenderApp(
      tester,
      Scaffold(body: SafeArea(child: ConversationDetailHeader(onOpenRecordings: (_) {}))),
      includeDefaultProviders: false,
      providers: [
        ChangeNotifierProvider<ConversationDetailProvider>.value(value: detail),
        ChangeNotifierProvider<FolderProvider>.value(value: folders),
      ],
    );
    await captureRenderFrame(tester, 'detail-title-transcribing');
    final context = tester.element(find.byType(ConversationTitleField));
    final atRest = tester.widget<Text>(find.byKey(const Key('conversation_title_at_rest'))).data;
    expect(atRest, conversationRowTitle(context, conversation));
    expect(atRest, contains('14m'));
    expect(find.byKey(const Key('conversation_when')), findsOneWidget);

    // Leaving the field untouched keeps the stored title.
    await tester.tap(find.byType(ConversationTitleField));
    await tester.pump();
    expect(detail.titleController!.text, 'Transcribing…');
    detail.titleFocusNode!.unfocus();
    await tester.pump();
    expect(detail.savedTitles, isEmpty);
  });

  testWidgets('a legacy title shows repaired at rest but edits from the stored title', (tester) async {
    final conversation = ServerConversation(
      id: 'title-citations',
      createdAt: DateTime(2026, 9, 28, 12),
      structured: Structured('Kickoff [s01234]', ''),
      transcriptSegments: [
        TranscriptSegment(
            id: 's01234', text: 'Hi', speaker: null, isUser: false, personId: null, start: 0, end: 1, translations: []),
      ],
    );
    final detail = _TitlePersistenceSpy()
      ..selectedDate = conversationLocalDayKey(conversation.createdAt)
      ..setCachedConversation(conversation)
      ..titleController = TextEditingController(text: conversation.structured.title)
      ..titleFocusNode = FocusNode();
    final folders = FolderProvider(foldersFetcher: () async => []);
    addTearDown(detail.dispose);
    addTearDown(folders.dispose);

    await tester.pumpWidget(
      MultiProvider(
        providers: [
          ChangeNotifierProvider<ConversationDetailProvider>.value(value: detail),
          ChangeNotifierProvider<FolderProvider>.value(value: folders),
        ],
        child: MaterialApp(
          theme: buildOmiTheme(),
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Scaffold(body: ConversationDetailHeader(onOpenRecordings: (_) {})),
        ),
      ),
    );

    final atRest = tester.widget<Text>(find.byKey(const Key('conversation_title_at_rest')));
    expect(atRest.data, 'Kickoff');
    await tester.tap(find.byType(ConversationTitleField));
    await tester.pump();
    expect(detail.titleController!.text, 'Kickoff [s01234]');
    detail.titleFocusNode!.unfocus();
    await tester.pump();
    expect(detail.savedTitles, isEmpty, reason: 'an untouched title is never saved, repaired or not');
    expect(conversation.structured.title, 'Kickoff [s01234]');
  });

  testWidgets('a title that was only debris reads as untitled at rest, never as the debris', (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: buildOmiTheme(),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Scaffold(
          body: ConversationTitleField(
            style: const TextStyle(fontSize: 20),
            controller: TextEditingController(text: '[s01234]'),
            focusNode: FocusNode(),
            hintText: 'Recording at noon',
            displayText: (stored) => '',
          ),
        ),
      ),
    );
    final atRest = tester.widget<Text>(find.byKey(const Key('conversation_title_at_rest')));
    expect(atRest.data, 'Recording at noon');
  });

  testWidgets('an empty stored title renders its transient preview without saving it', (tester) async {
    final controller = TextEditingController();
    final focus = FocusNode();
    const title = 'Planning the next family visit and the holiday trip together';
    await tester.pumpWidget(
      MaterialApp(
        theme: buildOmiTheme(),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Scaffold(
          body: SizedBox(
            width: 240,
            child: ConversationTitleField(
              style: const TextStyle(fontSize: 20),
              controller: controller,
              focusNode: focus,
              hintText: 'Writing your summary',
              displayText: (_) => title,
            ),
          ),
        ),
      ),
    );
    final atRest = find.byKey(const Key('conversation_title_at_rest'));
    expect(tester.widget<Text>(atRest).data, title);
    expect(tester.getSize(atRest).height, greaterThan(30));
    expect(tester.getSize(find.byType(TextField)).height, greaterThanOrEqualTo(tester.getSize(atRest).height));
    expect(controller.text, isEmpty, reason: 'displaying a draft never changes the editable canonical title');
  });
}
