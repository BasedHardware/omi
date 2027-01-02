import 'package:flutter/material.dart';
import 'package:flutter_markdown/flutter_markdown.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/chat_evidence_reference.dart';
import 'package:omi/pages/chat/widgets/ai_message.dart';
import 'package:omi/pages/chat/widgets/jump_to_latest_button.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/ui/format/omi_date_format.dart';

void main() {
  ServerMessage messageWithMemories({int memoryCount = 3, ChatEvidenceReferenceEnvelope? evidence}) {
    final createdAt = DateTime.parse('2026-08-23T12:00:00Z');
    final memories = List<MessageConversation>.generate(
      memoryCount,
      (index) =>
          MessageConversation('convo-$index', createdAt, MessageConversationStructured('Conversation $index', '🧠')),
    );
    return ServerMessage(
      'ai-1',
      createdAt,
      'You talked about shipping the citation fix.',
      MessageSender.ai,
      MessageType.text,
      null,
      false,
      const [],
      const [],
      memories,
      evidenceEnvelope: evidence,
    );
  }

  Future<void> pumpCitations(
    WidgetTester tester, {
    required ServerMessage message,
    Future<ServerConversation?> Function(String id)? fetchConversation,
    ConversationProvider? conversations,
  }) async {
    final ownedProvider = conversations == null;
    final conversationProvider = conversations ?? ConversationProvider(isSignedIn: () => false);
    if (ownedProvider) {
      addTearDown(conversationProvider.dispose);
    }

    await tester.pumpWidget(
      MultiProvider(
        providers: [
          ChangeNotifierProvider.value(value: conversationProvider),
          ChangeNotifierProvider(create: (_) => ConnectivityProvider()),
        ],
        child: MaterialApp(
          theme: ThemeData.dark(),
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Scaffold(
            body: SingleChildScrollView(
              child: AIMessage(
                message: message,
                sendMessage: (_) {},
                displayOptions: false,
                updateConversation: (_) {},
                setMessageNps: (int value, {String? reason}) {},
                fetchConversation: fetchConversation,
              ),
            ),
          ),
        ),
      ),
    );
  }

  testWidgets('citation GestureDetectors are not wrapped by SelectionArea', (tester) async {
    await pumpCitations(tester, message: messageWithMemories());

    expect(find.byKey(const ValueKey('chat-citation-list')), findsNothing);
    await tester.tap(find.byKey(const ValueKey('chat-sources-toggle')).first);
    await tester.pumpAndSettle();
    final citation = find.byKey(const ValueKey('chat-citation-convo-0'));
    expect(citation, findsOneWidget);
    expect(find.ancestor(of: citation, matching: find.byType(SelectionArea)), findsNothing);
    expect(find.ancestor(of: find.byType(MarkdownBody), matching: find.byType(SelectionArea)), findsOneWidget);
  });

  testWidgets('a citation without a name shows its date', (tester) async {
    final message = messageWithMemories(memoryCount: 2);
    message.memories.first.structured.title = '';
    await pumpCitations(tester, message: message);
    await tester.tap(find.byKey(const ValueKey('chat-sources-toggle')).first);
    await tester.pumpAndSettle();
    final row = find.byKey(const ValueKey('chat-citation-convo-0'));
    final context = tester.element(row);
    final date = OmiDateFormat.of(context).dateTime(message.memories.first.createdAt.toLocal());
    expect(find.descendant(of: row, matching: find.text('🧠 $date')), findsOneWidget);
    expect(find.text('🧠 Conversation 1'), findsOneWidget);
  });

  testWidgets('a memories message renders one source list and all attached citations', (tester) async {
    const evidence = ChatEvidenceReferenceEnvelope(
      references: [
        ChatEvidenceReference(
          id: 'summary-0',
          kind: ChatEvidenceReferenceKind.conversationSummary,
          state: ChatEvidenceReferenceState.available,
          conversationId: 'convo-0',
          title: 'Conversation 0',
          summary: 'Standup overview that must not duplicate the citation pills.',
        ),
        ChatEvidenceReference(
          id: 'summary-1',
          kind: ChatEvidenceReferenceKind.conversationSummary,
          state: ChatEvidenceReferenceState.available,
          conversationId: 'convo-1',
          title: 'Conversation 1',
          summary: 'Another dead overview card.',
        ),
      ],
    );

    await pumpCitations(tester, message: messageWithMemories(memoryCount: 5, evidence: evidence));

    expect(find.byKey(const ValueKey('chat-citation-list')), findsNothing);
    await tester.tap(find.byKey(const ValueKey('chat-sources-toggle')).first);
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('chat-citation-list')), findsOneWidget);
    expect(find.byKey(const ValueKey('chat-evidence-reference-list')), findsNothing);
    for (var index = 0; index < 5; index++) {
      expect(find.byKey(ValueKey('chat-citation-convo-$index')), findsOneWidget);
      expect(find.textContaining('Conversation $index'), findsOneWidget);
    }
  });

  testWidgets('evidence without memories renders only the answer in AIMessage', (tester) async {
    final message = ServerMessage.fromJson({
      'id': 'ai-evidence-only',
      'created_at': '2026-08-23T12:00:00Z',
      'text': 'The answer remains available.',
      'sender': 'ai',
      'type': 'text',
      'evidence': {
        'schema_version': 1,
        'references': [
          for (final kind in ChatEvidenceReferenceKind.values)
            {
              'id': kind.wireValue,
              'kind': kind.wireValue,
              'state': 'available',
              'conversation_id': 'convo-0',
              'segment_id': 'segment-0',
              'frame_id': 'frame-0',
              'request_id': 'request-0',
              'title': 'Evidence title',
              'summary': 'Evidence snippet',
            },
        ],
      },
    });

    await pumpCitations(tester, message: message);

    expect(message.memories, isEmpty);
    expect(message.evidenceEnvelope!.references, hasLength(ChatEvidenceReferenceKind.values.length));
    expect(find.text('The answer remains available.'), findsOneWidget);
    expect(find.byKey(const ValueKey('chat-evidence-reference-list')), findsNothing);
    expect(find.byWidgetPredicate((widget) => widget.key.toString().contains('chat-evidence-')), findsNothing);
    expect(find.byKey(const ValueKey('chat-citation-list')), findsNothing);
    expect(find.text('Evidence title'), findsNothing);
    expect(find.text('Evidence snippet'), findsNothing);
  });

  testWidgets('citation tap fetches by id on a local miss and surfaces failure', (tester) async {
    final fetchedIds = <String>[];
    final conversations = ConversationProvider(isSignedIn: () => false);
    addTearDown(conversations.dispose);

    await pumpCitations(
      tester,
      message: messageWithMemories(memoryCount: 1),
      conversations: conversations,
      fetchConversation: (id) async {
        fetchedIds.add(id);
        return null;
      },
    );

    expect(find.byKey(const ValueKey('chat-citation-list')), findsNothing);
    await tester.tap(find.byKey(const ValueKey('chat-sources-toggle')).first);
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('chat-citation-convo-0')));
    await tester.pumpAndSettle();

    expect(fetchedIds, ['convo-0']);
    expect(find.text("Couldn't open this conversation."), findsOneWidget);
  });

  test('resolveChatCitationConversation fetches when the grouped map misses', () async {
    final conversations = ConversationProvider(isSignedIn: () => false);
    addTearDown(conversations.dispose);

    var fetched = false;
    final fetchedConversation = ServerConversation(
      id: 'remote-1',
      createdAt: DateTime.parse('2026-08-23T12:00:00Z'),
      structured: Structured('Remote', 'Overview', emoji: '🧠'),
    );

    final resolved = await resolveChatCitationConversation(
      conversations: conversations,
      conversationId: 'remote-1',
      fetchConversation: (id) async {
        fetched = true;
        expect(id, 'remote-1');
        return fetchedConversation;
      },
    );

    expect(fetched, isTrue);
    expect(resolved, same(fetchedConversation));
  });

  test('resolveChatCitationConversation uses the local group and skips the fetch', () async {
    final conversations = ConversationProvider(isSignedIn: () => false);
    addTearDown(conversations.dispose);
    final local = ServerConversation(
      id: 'local-1',
      createdAt: DateTime.parse('2026-08-23T12:00:00Z'),
      structured: Structured('Local', 'Overview', emoji: '🧠'),
    );
    conversations.conversations = [local];
    conversations.groupedConversations = {
      conversationLocalDayKey(local.createdAt): [local],
    };

    var fetched = false;
    final resolved = await resolveChatCitationConversation(
      conversations: conversations,
      conversationId: 'local-1',
      fetchConversation: (_) async {
        fetched = true;
        return null;
      },
    );

    expect(fetched, isFalse);
    expect(resolved, same(local));
  });

  testWidgets('Latest chip does not absorb taps beside itself', (tester) async {
    var behindTapped = false;
    var chipTapped = false;

    await tester.pumpWidget(
      MaterialApp(
        home: SizedBox(
          width: 400,
          height: 400,
          child: Stack(
            alignment: Alignment.bottomCenter,
            children: [
              Positioned.fill(
                child: GestureDetector(
                  onTap: () => behindTapped = true,
                  behavior: HitTestBehavior.opaque,
                  child: const ColoredBox(color: Color(0xFF111111)),
                ),
              ),
              ChatJumpToLatestButton(label: 'Latest', onTap: () => chipTapped = true),
            ],
          ),
        ),
      ),
    );

    await tester.tapAt(const Offset(24, 372));
    expect(behindTapped, isTrue);
    expect(chipTapped, isFalse);

    await tester.tap(find.text('Latest'));
    expect(chipTapped, isTrue);
  });
}
