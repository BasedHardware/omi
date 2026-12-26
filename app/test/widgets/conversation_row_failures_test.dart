import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:share_plus/share_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/folder.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversations/conversation_actions.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/folder_provider.dart';

class _RefusingFolders extends FolderProvider {
  final moves = <(String, String?)>[];

  @override
  List<Folder> get folders => [
        Folder(
          id: 'work',
          name: 'Work',
          color: '#6B7280',
          icon: 'folder',
          createdAt: DateTime(2026),
          updatedAt: DateTime(2026),
          order: 0,
          isDefault: false,
          isSystem: false,
          conversationCount: 0,
        ),
      ];

  @override
  Future<bool> moveConversation(String conversationId, String? folderId) async {
    moves.add((conversationId, folderId));
    return false;
  }
}

void main() {
  late ConversationProvider conversations;
  late _RefusingFolders folders;
  late ServerConversation conversation;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    conversations = ConversationProvider(
      conversationListFetcher: () async => (items: <ServerConversation>[], ok: true),
      isSignedIn: () => true,
    );
    folders = _RefusingFolders();
    conversation = ServerConversation(
      id: 'a',
      createdAt: DateTime(2026, 9, 20, 10),
      structured: Structured('Standup notes', 'Overview'),
      status: ConversationStatus.completed,
      folderId: 'home',
    );
  });

  tearDown(() {
    conversations.dispose();
    folders.dispose();
  });

  Future<void> run(WidgetTester tester, Future<void> Function(BuildContext context) action) async {
    await tester.pumpWidget(
      MultiProvider(
        providers: [
          ChangeNotifierProvider<ConversationProvider>.value(value: conversations),
          ChangeNotifierProvider<FolderProvider>.value(value: folders),
        ],
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: const [Locale('en')],
          home: Scaffold(
            body: Builder(
              builder: (context) => TextButton(onPressed: () => action(context), child: const Text('go')),
            ),
          ),
        ),
      ),
    );
    await tester.tap(find.text('go'));
    await tester.pumpAndSettle();
  }

  testWidgets('a move the server refused puts the folder back and says so', (tester) async {
    await run(tester, (context) => moveConversationToFolder(context, conversation));
    await tester.tap(find.text('Work'));
    await tester.pumpAndSettle();

    expect(folders.moves, [('a', 'work')]);
    expect(conversation.folderId, 'home');
    expect(find.text('Failed to update folder'), findsOneWidget);
    expect(find.text('Try Again'), findsOneWidget);
  });

  testWidgets('a cancelled share that cannot be undone says the conversation is still shared', (tester) async {
    final sets = <ConversationVisibility>[];
    var undoWorks = false;
    await run(
      tester,
      (context) => shareConversation(
        context,
        conversation,
        setVisibility: (visibility) async {
          sets.add(visibility);
          return visibility == ConversationVisibility.shared || undoWorks;
        },
        openSheet: (_) async => ShareResultStatus.dismissed,
      ),
    );
    await tester.tap(find.text('Share'));
    await tester.pumpAndSettle();

    expect(sets, [ConversationVisibility.shared, ConversationVisibility.private_]);
    expect(conversation.visibility, ConversationVisibility.shared);
    expect(find.text("It's still shared by link."), findsOneWidget);

    undoWorks = true;
    await tester.tap(find.text('Make Private'));
    await tester.pumpAndSettle();
    expect(conversation.visibility, ConversationVisibility.private_);
  });

  testWidgets('a share sheet that does not open leaves the conversation private', (tester) async {
    await run(
      tester,
      (context) => shareConversation(
        context,
        conversation,
        setVisibility: (_) async => true,
        openSheet: (_) async => throw StateError('no share sheet'),
      ),
    );
    await tester.tap(find.text('Share'));
    await tester.pumpAndSettle();
    expect(conversation.visibility, ConversationVisibility.private_);
  });
}
