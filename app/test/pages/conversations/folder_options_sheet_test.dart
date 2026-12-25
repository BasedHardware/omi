import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/folder.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversations/widgets/folder_options_sheet.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/folder_provider.dart';

import '../../helpers/home_fixture_env.dart';

Folder _folder(String id, String name) => Folder(
      id: id,
      name: name,
      color: '#FFFFFF',
      icon: 'folder',
      createdAt: DateTime.utc(2026),
      updatedAt: DateTime.utc(2026),
      order: 0,
      isDefault: false,
      isSystem: false,
      conversationCount: 1,
    );

ServerConversation _conversation(String id, int hour, {String? folderId}) => ServerConversation.fromJson({
      'id': id,
      'created_at': DateTime.utc(2026, 9, 12, hour).toIso8601String(),
      'started_at': DateTime.utc(2026, 9, 12, hour).toIso8601String(),
      'finished_at': DateTime.utc(2026, 9, 12, hour, 10).toIso8601String(),
      'structured': {'title': id, 'overview': '', 'emoji': '', 'category': 'work'},
      'status': 'completed',
      'folder_id': folderId,
      'transcript_segments': [],
    });

/// Stands in for the server: a delete moves the folder's conversations, and the next list read says so.
/// Models an account without a default folder; with one, the server files No Folder conversations there.
class _Server {
  _Server({this.deletes = true});

  final bool deletes;
  final deleted = <({String id, String? movedTo})>[];
  int listReads = 0;
  String? workFolder = 'work';

  Future<({List<ServerConversation> items, bool ok})> list() async {
    listReads++;
    return (
      items: [
        _conversation('in-work', 12, folderId: workFolder),
        _conversation('in-archive', 11, folderId: 'archive'),
        _conversation('unfiled', 10),
      ],
      ok: true,
    );
  }
}

class _FolderProvider extends FolderProvider {
  _FolderProvider(this.server)
      : super(foldersFetcher: () async => [_folder('work', 'Work'), _folder('archive', 'Archive')]);

  final _Server server;

  @override
  Future<bool> deleteFolder(String folderId, {String? moveToFolderId}) async {
    server.deleted.add((id: folderId, movedTo: moveToFolderId));
    if (server.deletes) server.workFolder = moveToFolderId;
    return server.deletes;
  }
}

void main() {
  setUpAll(() => Env.init(HomeFixtureEnv()));

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  /// Loads Home, long-presses "Work" into its options sheet, deletes it and picks [destination].
  Future<ConversationProvider> deleteWork(WidgetTester tester, _Server server, {required String destination}) async {
    final folders = _FolderProvider(server);
    final home = ConversationProvider(conversationListFetcher: server.list, isSignedIn: () => true);
    addTearDown(folders.dispose);
    addTearDown(home.dispose);
    await folders.loadFolders();
    await home.fetchConversations();
    expect(server.listReads, 1);

    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider<FolderProvider>.value(value: folders),
        ChangeNotifierProvider<ConversationProvider>.value(value: home),
      ],
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Scaffold(
          body: Builder(
            builder: (context) => TextButton(
              onPressed: () => unawaited(showFolderOptions(context, folders.getFolderById('work')!)),
              child: const Text('open'),
            ),
          ),
        ),
      ),
    ));
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Delete Folder'));
    await tester.pumpAndSettle();
    await tester.tap(find.text(destination));
    await tester.pumpAndSettle();
    return home;
  }

  Map<String, String?> shownFolders(ConversationProvider home) =>
      {for (final conversation in home.displayedConversations) conversation.id: conversation.folderId};

  testWidgets('deleting a folder into another one leaves Home unfiltered', (tester) async {
    final server = _Server();
    final home = await deleteWork(tester, server, destination: 'Archive');

    expect(server.deleted, [(id: 'work', movedTo: 'archive')]);
    expect(home.selectedFolderId, isNull);
    expect(home.hasActiveHomeFilter, isFalse);
    expect(server.listReads, 2);
    expect(shownFolders(home), {'in-work': 'archive', 'in-archive': 'archive', 'unfiled': null});
  });

  testWidgets('deleting a folder into No Folder reloads Home too', (tester) async {
    final server = _Server();
    final home = await deleteWork(tester, server, destination: 'No Folder');

    expect(server.deleted, [(id: 'work', movedTo: null)]);
    expect(home.hasActiveHomeFilter, isFalse);
    expect(server.listReads, 2);
    expect(shownFolders(home), {'in-work': null, 'in-archive': 'archive', 'unfiled': null});
  });

  testWidgets('a failed delete neither filters nor reloads Home', (tester) async {
    final server = _Server(deletes: false);
    final home = await deleteWork(tester, server, destination: 'Archive');

    expect(server.deleted, hasLength(1));
    expect(find.text('Failed to delete folder'), findsOneWidget);
    expect(home.hasActiveHomeFilter, isFalse);
    expect(server.listReads, 1);
    expect(shownFolders(home), {'in-work': 'work', 'in-archive': 'archive', 'unfiled': null});
    await tester.pumpAndSettle(const Duration(seconds: 10));
  });
}
