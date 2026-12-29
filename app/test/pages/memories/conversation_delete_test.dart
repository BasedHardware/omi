import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/memories.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/memory.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/pages/memories/page.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/folder_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/memories_provider.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/platform/platform_manager.dart';

Memory _memory(String id, {String? conversation, List<Map<String, dynamic>> evidence = const []}) => Memory(
      id: id,
      uid: 'owner',
      content: id,
      category: MemoryCategory.system,
      createdAt: DateTime(2026, 10, 1),
      updatedAt: DateTime(2026, 10, 1),
      conversationId: conversation,
      evidence: evidence,
      visibility: MemoryVisibility.private,
    );

Map<String, dynamic> _source(String id) => {'source_type': 'conversation', 'source_id': id};

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late ConversationProvider conversations;
  late MemoriesProvider memories;
  late ServerConversation source;
  late List<String> requests;

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });

  Future<void> openList(WidgetTester tester) async {
    await tester.binding.setSurfaceSize(const Size(430, 932));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    source = ServerConversation(
      id: 'a',
      createdAt: DateTime(2026, 9, 20, 10),
      structured: Structured('Design review', 'Overview'),
      status: ConversationStatus.completed,
    );
    requests = [];
    conversations = ConversationProvider(isSignedIn: () => true);
    conversations.conversationDetailsFetcherOverride = (_) async => source;
    conversations.conversationDeleteFetcherOverride = (id) async {
      requests.add(id);
      return true;
    };
    addTearDown(conversations.dispose);
    memories = MemoriesProvider(
      fetchMemoriesRequest: ({int limit = 100, int offset = 0, bool thisDeviceOnly = false}) async =>
          GetMemoriesResult([
        _memory('direct', conversation: 'a'),
        _memory('evidence', evidence: [_source('a')]),
        _memory('shared', conversation: 'a', evidence: [_source('b')]),
        _memory('unrelated', conversation: 'b'),
      ], true),
    );
    addTearDown(memories.dispose);
    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider.value(value: conversations),
        ChangeNotifierProvider.value(value: memories),
        ChangeNotifierProvider(create: (_) => HomeProvider()),
        ChangeNotifierProvider(create: (_) => AppProvider()),
        ChangeNotifierProvider(create: (_) => ConnectivityProvider()),
        ChangeNotifierProvider(create: (_) => FolderProvider(foldersFetcher: () async => [])),
        ChangeNotifierProvider(
          create: (context) => ConversationDetailProvider()..setProviders(context.read<AppProvider>(), conversations),
        ),
      ],
      child: const MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: [Locale('en')],
        home: MemoriesPage(showMindMap: false),
      ),
    ));
    await tester.pumpAndSettle();
    expect(find.text('direct'), findsOneWidget);
    expect(find.text('evidence'), findsOneWidget);
  }

  void expectHidden() {
    expect(find.text('direct'), findsNothing);
    expect(find.text('evidence'), findsNothing);
    expect(find.text('shared'), findsOneWidget);
    expect(find.text('unrelated'), findsOneWidget);
  }

  test('only active, exclusively deleted conversation sources count', () {
    const deleted = {'a'};
    bool hidden(Memory memory) => memory.comesOnlyFromConversations(deleted);
    expect(hidden(_memory('a')), isFalse);
    expect(hidden(_memory('typed', conversation: 'a')..manuallyAdded = true), isFalse);
    final edited = _memory('edited', conversation: 'a')..edited = true;
    expect(hidden(edited), isFalse);
    expect(hidden(edited..userReview = false), isTrue);
    final shared = _memory('shared', conversation: 'b', evidence: [_source('a')]);
    expect(hidden(shared), isFalse);
    expect(shared.comesOnlyFromConversations({'a', 'b'}), isTrue);
    expect(hidden(_memory('unknown', conversation: 'a', evidence: [{}])), isFalse);
    final other = {'source_type': 'manual_edit', 'source_id': 'a'};
    expect(hidden(_memory('other', evidence: [other])), isFalse);
    final redacted = {..._source('b'), 'redaction_status': 'tombstoned'};
    expect(hidden(_memory('redacted', conversation: 'a', evidence: [redacted])), isTrue);
  });

  test('a tombstoned last source copied to conversation_id does not keep the memory visible', () {
    final inactive = {..._source('b'), 'redaction_status': 'tombstoned'};
    final memory = _memory('two sources', conversation: 'b', evidence: [_source('a'), inactive]);
    expect(memory.comesOnlyFromConversations({'a'}), isTrue);
    expect(memory.comesOnlyFromConversations({'b'}), isFalse);
    expect(memory.comesOnlyFromConversations({}), isFalse);
    final live = _memory('still supported', conversation: 'b', evidence: [_source('a'), inactive, _source('b')]);
    expect(live.comesOnlyFromConversations({'a'}), isFalse);
  });

  testWidgets('deleting from detail updates the still-open Memories list and Undo restores it', (tester) async {
    await openList(tester);
    final list = tester.state(find.byType(MemoriesPage));
    // Start with the synthetic response to the memory row's conversation lookup.
    final context = tester.element(find.text('direct'));
    final date = conversations.ensureConversationInGroup(source);
    context.read<ConversationDetailProvider>().updateConversation(source.id, date);
    routeToPage(context, ConversationDetailPage(conversation: source));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('conversation_more')));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Delete'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Delete'));
    await tester.pumpAndSettle();

    expect(tester.state(find.byType(MemoriesPage)), same(list));
    expectHidden();
    await tester.tap(find.text('Undo'));
    await tester.pumpAndSettle();
    expect(find.text('direct'), findsOneWidget);
    expect(find.text('evidence'), findsOneWidget);
    await tester.pump(ConversationProvider.pendingDeleteWindow);
    expect(requests, isEmpty);
  });

  testWidgets('the last source hides a shared row and undoing just that delete brings it back', (tester) async {
    await openList(tester);
    final other = ServerConversation(
      id: 'b',
      createdAt: source.createdAt,
      structured: Structured('Other', 'Overview'),
      status: ConversationStatus.completed,
    );
    await conversations.deleteConversationLocally(source);
    await conversations.deleteConversationLocally(other);
    await tester.pumpAndSettle();
    expect(find.text('shared'), findsNothing);
    expect(find.text('unrelated'), findsNothing);
    expect(find.byKey(const Key('memories_empty_state')), findsOneWidget);
    expect(find.byType(FloatingActionButton), findsNothing);
    await conversations.undoDeletedConversation(other);
    await tester.pumpAndSettle();
    expectHidden();
    await conversations.undoDeletedConversation(source);
    await tester.pumpAndSettle();
  });

  for (final accepted in [false, true]) {
    testWidgets('stale refresh while deleting, then server accepted = $accepted', (tester) async {
      await openList(tester);
      final response = Completer<bool>();
      conversations.conversationDeleteFetcherOverride = (_) => response.future;
      await conversations.deleteConversationLocally(source);
      await tester.pump();
      expectHidden();
      final sent = conversations.deleteConversationOnServer(source.id);
      await memories.loadMemories();
      await tester.pump();
      expectHidden();
      response.complete(accepted);
      await tester.pumpAndSettle();
      expect(conversations.memoriesToDelete, isEmpty);
      await sent;
      if (accepted) {
        await memories.loadMemories();
        await tester.pumpAndSettle();
        expectHidden();
      } else {
        expect(find.text('direct'), findsOneWidget);
        expect(find.text('evidence'), findsOneWidget);
      }
    });
  }
}
