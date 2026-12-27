import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/search.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/action_item.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/daily_summary.dart';
import 'package:omi/backend/schema/folder.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/search/global_search.dart';
import 'package:omi/providers/folder_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';

class _SignedOut implements AuthTokenGateway {
  @override
  AuthUserSnapshot? get currentUser => null;
  @override
  Future<RefreshedAuthToken?> forceRefresh() async => null;
  @override
  Future<void> signOut() async {}
}

class _ScriptedSource extends GlobalSearchSource {
  Future<ConversationScopePage> Function(int, String?)? onScope;
  Future<ConversationSearchResult> Function(String query)? onConversations;
  Future<ApiResult<List<DailySummary>>> Function(String query)? onRecaps;
  Future<ApiResult<List<ActionItemWithMetadata>>> Function(String query)? onTasks;
  Future<ApiResult<List<MemorySearchHit>>> Function(String query)? onMemories;

  static const _empty = ConversationSearchResult(
      items: [], currentPage: 1, totalPages: 1, outcome: ConversationSearchResultOutcome.success);

  @override
  Future<ApiResult<SearchOverview>> overview() async =>
      const ApiFailure(ApiProblem(ApiProblemKind.notFound, statusCode: 404));

  @override
  Future<ConversationSearchResult> conversations(String query,
          {String? speakerId, DateTime? startDate, DateTime? endDate, bool includeNoise = false}) =>
      onConversations?.call(query) ?? Future.value(_empty);

  @override
  Future<ConversationScopePage> conversationsIn(
          {String? folderId, bool starred = false, int offset = 0, String? cursor}) async =>
      onScope!(offset, cursor);

  @override
  Future<ApiResult<List<DailySummary>>> recaps(String query) =>
      onRecaps?.call(query) ?? Future.value(const ApiSuccess(<DailySummary>[]));

  @override
  Future<ApiResult<List<ActionItemWithMetadata>>> tasks(String query) =>
      onTasks?.call(query) ?? Future.value(const ApiSuccess(<ActionItemWithMetadata>[]));

  @override
  Future<ApiResult<List<MemorySearchHit>>> memories(String query) =>
      onMemories?.call(query) ?? Future.value(const ApiSuccess(<MemorySearchHit>[]));
}

class _BrowseSource extends _ScriptedSource {
  _BrowseSource(this.fetch);

  final Future<List<ServerConversation>> Function(String?, bool) fetch;

  @override
  Future<ConversationScopePage> conversationsIn(
          {String? folderId, bool starred = false, int offset = 0, String? cursor}) async =>
      (items: await fetch(folderId, starred), nextOffset: null, nextCursor: null);

  @override
  Future<ApiResult<SearchOverview>> overview() async => const ApiSuccess(SearchOverview(folders: [
        SearchFolderCount(id: 'work', name: 'Work', icon: 'folder', color: '#112233'),
      ]));
}

ServerConversation _conversation(String id, String title) => ServerConversation.fromJson({
      'id': id,
      'created_at': DateTime(2026, 9, 28, 10).toUtc().toIso8601String(),
      'started_at': DateTime(2026, 9, 28, 10).toUtc().toIso8601String(),
      'finished_at': DateTime(2026, 9, 28, 10, 12).toUtc().toIso8601String(),
      'structured': {'title': title, 'overview': '', 'emoji': '', 'category': 'work'},
      'status': 'completed',
      'transcript_segments': [],
    });

ConversationSearchResult _conversations(List<ServerConversation> items) => ConversationSearchResult(
    items: items, currentPage: 1, totalPages: 1, outcome: ConversationSearchResultOutcome.success);

Future<void> _pumpSearch(WidgetTester tester, GlobalSearchSource source, {String? initialQuery}) {
  return tester.pumpWidget(MultiProvider(
    providers: [
      ChangeNotifierProvider(create: (_) => FolderProvider(foldersFetcher: () async => <Folder>[])),
    ],
    child: MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: Scaffold(body: GlobalSearchPage(initialQuery: initialQuery, source: source)),
    ),
  ));
}

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  testWidgets('Starred retries a failed read and appends the next storage page', (tester) async {
    final offsets = <int>[];
    final source = _ScriptedSource()
      ..onScope = (offset, cursor) async {
        expect(cursor, offset == 0 ? null : 'more');
        offsets.add(offset);
        if (offsets.length == 1) throw StateError('offline');
        if (offset == 0) return (items: [_conversation('1', 'First result')], nextOffset: 50, nextCursor: 'more');
        return (items: [_conversation('2', 'Later result')], nextOffset: null, nextCursor: null);
      };
    await _pumpSearch(tester, source);
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('search_tile_starred')));
    await tester.pumpAndSettle();
    expect(find.byType(OmiErrorState), findsOneWidget);
    await tester.tap(find.text('Try Again'));
    await tester.pumpAndSettle();
    expect(find.text('First result'), findsOneWidget);
    await tester.tap(find.text('Show More'));
    await tester.pumpAndSettle();
    expect(offsets, [0, 0, 50]);
    expect(find.text('First result'), findsOneWidget);
    expect(find.text('Later result'), findsOneWidget);
    expect(find.text('Show More'), findsNothing);
  });

  testWidgets('Has tasks filters in place and restoring all keeps the query', (tester) async {
    AuthService.installLocalHarnessTokenGateway(_SignedOut());
    final queries = <String>[];
    final source = _ScriptedSource()
      ..onConversations = (q) async {
        queries.add(q);
        return _conversations([]);
      };
    await _pumpSearch(tester, source, initialQuery: 'launch');
    await tester.pumpAndSettle();
    final chip = find.byKey(const ValueKey('global_search_has_tasks'));
    await tester.tap(chip);
    await tester.pump();
    expect(find.byKey(const ValueKey('global_search_field')), findsOneWidget);
    expect(find.byKey(const ValueKey('tasks_filter_query')), findsNothing);
    expect(find.text('launch'), findsOneWidget);
    await tester.tap(chip);
    await tester.pump(const Duration(milliseconds: 350));
    await tester.pumpAndSettle();
    expect(queries.last, 'launch');
    expect(find.text('launch'), findsOneWidget);
  });

  testWidgets('a hung kind settles at the deadline: error state, no spinner', (tester) async {
    final source = _ScriptedSource()..onTasks = (_) => Completer<ApiResult<List<ActionItemWithMetadata>>>().future;
    await _pumpSearch(tester, source, initialQuery: 'bluetooth');
    await tester.pump();

    expect(find.byType(OmiSpinner), findsOneWidget, reason: 'searching indicator while the kind hangs');

    await tester.pump(const Duration(seconds: 16));
    await tester.pump();

    expect(find.byType(OmiErrorState), findsOneWidget, reason: 'no rows at deadline shows the error state');
    expect(find.byType(OmiSpinner), findsNothing, reason: 'the search must not wait forever');
  });

  testWidgets('completed rows survive a hung kind: results stay, partial retry offered', (tester) async {
    final source = _ScriptedSource();
    source.onConversations = (_) async => _conversations([_conversation('c1', 'Device Connection Troubleshooting')]);
    source.onTasks = (_) => Completer<ApiResult<List<ActionItemWithMetadata>>>().future;
    await _pumpSearch(tester, source, initialQuery: 'bluetooth');
    await tester.pump();
    await tester.pump(const Duration(seconds: 16));
    await tester.pump();

    expect(find.text('Device Connection Troubleshooting'), findsOneWidget, reason: 'finished rows stay visible');
    expect(find.byType(OmiErrorState), findsNothing, reason: 'rows present means partial notice, not error state');
    expect(find.byKey(const ValueKey('search_partial_retry')), findsOneWidget, reason: 'partial retry is offered');
    expect(find.byType(OmiSpinner), findsNothing);
  });

  testWidgets('an unexpected source throw shows the error state; retry clears it', (tester) async {
    var throwSource = true;
    final source = _ScriptedSource()
      ..onConversations = (_) async {
        if (throwSource) throw StateError('source blew up');
        return _conversations([_conversation('c1', 'Device Connection Troubleshooting')]);
      };
    await _pumpSearch(tester, source, initialQuery: 'bluetooth');
    await tester.pump();
    await tester.pumpAndSettle();

    expect(find.byType(OmiErrorState), findsOneWidget, reason: 'a thrown source lands on the error path');

    throwSource = false;
    await tester.tap(find.text('Try Again'));
    await tester.pumpAndSettle();

    expect(find.byType(OmiErrorState), findsNothing);
    expect(find.text('Device Connection Troubleshooting'), findsOneWidget);
  });

  testWidgets('editing a query keeps the page searching through the debounce window', (tester) async {
    final source = _ScriptedSource()
      ..onConversations = (_) async => _conversations([_conversation('c1', 'Device Connection Troubleshooting')]);
    await _pumpSearch(tester, source, initialQuery: 'bluetooth');
    await tester.pumpAndSettle();

    expect(find.text('Device Connection Troubleshooting'), findsOneWidget);

    await tester.enterText(
        find.descendant(of: find.byKey(const ValueKey('global_search_field')), matching: find.byType(TextField)),
        'bluetooh');
    await tester.pump(const Duration(milliseconds: 50));

    expect(find.byType(OmiSpinner), findsOneWidget, reason: 'the debounce window is a pending search, not a result');
    expect(find.text('No results found'), findsNothing,
        reason: 'cleared results must not render an empty state before the request starts');

    await tester.pumpAndSettle();
    expect(find.text('Device Connection Troubleshooting'), findsOneWidget);
  });

  testWidgets('a newer query is not clobbered by the previous run finishing late', (tester) async {
    final staleCompleter = Completer<ConversationSearchResult>();
    final source = _ScriptedSource()
      ..onConversations = (query) =>
          query == 'old' ? staleCompleter.future : Future.value(_conversations([_conversation('c-new', 'New Answer')]));
    await _pumpSearch(tester, source, initialQuery: 'old');
    await tester.pump();

    await tester.enterText(
        find.descendant(of: find.byKey(const ValueKey('global_search_field')), matching: find.byType(TextField)),
        'new');
    await tester.pump(const Duration(milliseconds: 400));
    await tester.pumpAndSettle();
    expect(find.text('New Answer'), findsOneWidget);

    staleCompleter.complete(_conversations([_conversation('c-old', 'Stale Answer')]));
    await tester.pumpAndSettle();

    expect(find.text('Stale Answer'), findsNothing, reason: 'late completions never overwrite newer results');
    expect(find.text('New Answer'), findsOneWidget);
  });

  testWidgets('clearing the field discards a pending run entirely', (tester) async {
    final staleCompleter = Completer<ConversationSearchResult>();
    final source = _ScriptedSource()..onConversations = (_) => staleCompleter.future;
    await _pumpSearch(tester, source, initialQuery: 'old');
    await tester.pump();

    await tester.enterText(
        find.descendant(of: find.byKey(const ValueKey('global_search_field')), matching: find.byType(TextField)), '');
    await tester.pump();
    staleCompleter.complete(_conversations([_conversation('c-old', 'Stale Answer')]));
    await tester.pumpAndSettle();

    expect(find.text('Stale Answer'), findsNothing);
    expect(find.byType(OmiSpinner), findsNothing, reason: 'a cleared field is not still searching');
  });

  testWidgets('a source completing after the deadline cannot rewrite the committed state', (tester) async {
    final lateTasks = Completer<ApiResult<List<ActionItemWithMetadata>>>();
    final source = _ScriptedSource();
    source.onConversations = (_) async => _conversations([_conversation('c1', 'Device Connection Troubleshooting')]);
    source.onTasks = (_) => lateTasks.future;
    await _pumpSearch(tester, source, initialQuery: 'bluetooth');
    await tester.pump();
    await tester.pump(const Duration(seconds: 16));
    await tester.pump();

    expect(find.text('Device Connection Troubleshooting'), findsOneWidget);
    expect(find.byKey(const ValueKey('search_partial_retry')), findsOneWidget);

    lateTasks.complete(const ApiSuccess(<ActionItemWithMetadata>[]));
    await tester.pumpAndSettle();

    expect(find.text('Device Connection Troubleshooting'), findsOneWidget,
        reason: 'a post-deadline completion must not rewrite settled rows');
    expect(find.byKey(const ValueKey('search_partial_retry')), findsOneWidget,
        reason: 'the committed partial flag survives a late success');
  });

  testWidgets('a fresh query shows the searching state during the debounce window', (tester) async {
    final source = _ScriptedSource();
    await _pumpSearch(tester, source);
    await tester.pumpAndSettle();

    await tester.enterText(
        find.descendant(of: find.byKey(const ValueKey('global_search_field')), matching: find.byType(TextField)),
        'bluetooth');
    await tester.pump();

    expect(find.byType(OmiSpinner), findsOneWidget,
        reason: 'a pending debounced search already reads as searching, not empty');
    expect(find.text('No results found'), findsNothing);

    await tester.pump(const Duration(milliseconds: 400));
    await tester.pumpAndSettle();
  });

  test('the scope API tells a failed or unproven page apart from an empty one', () async {
    final row = _conversation('partial', 'Available conversation');
    Future<ConversationScopePage> load({
      List<ServerConversation> items = const [],
      int stored = 0,
      bool ok = true,
      bool truncated = false,
      ConversationPageHeaders headers = const ConversationPageHeaders(),
      int offset = 0,
    }) =>
        ApiGlobalSearchSource(
            fetchScope: ({limit = 50, offset = 0, cursor, folderId, starred, onStorageCount, onPageHeaders}) async {
          onStorageCount?.call(stored);
          onPageHeaders?.call(headers);
          return (items: items, ok: ok, truncated: truncated);
        }).conversationsIn(starred: true, offset: offset);

    await expectLater(load(ok: false), throwsStateError);
    await expectLater(load(truncated: true), throwsStateError);
    expect((await load()).nextOffset, isNull);
    final partial = await load(items: [row], stored: 1, truncated: true);
    expect(partial.items, [row]);
    expect(partial.nextOffset, isNull);
    final next = await load(
        items: [row], stored: 50, offset: 50, headers: const ConversationPageHeaders(hasMore: true, nextCursor: 'n'));
    expect((next.nextOffset, next.nextCursor), (100, 'n'));
  });

  for (final scope in [
    (tile: 'starred', title: 'Starred', folder: null, starred: true),
    (tile: 'folder_work', title: 'Work', folder: 'work', starred: false),
  ]) {
    testWidgets('${scope.title} shows empty only after a successful empty response', (tester) async {
      await _pumpSearch(tester, _BrowseSource((_, __) async => []));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(ValueKey('search_tile_${scope.tile}')));
      await tester.pumpAndSettle();

      expect(find.text('No conversations yet'), findsOneWidget);
      expect(find.byType(OmiErrorState), findsNothing);
    });

    testWidgets('${scope.title} retries a failed load in the same scope', (tester) async {
      final requests = <(String?, bool)>[];
      await _pumpSearch(tester, _BrowseSource((folder, starred) async {
        requests.add((folder, starred));
        if (requests.length == 1) throw const FormatException();
        return [_conversation('c1', 'Recovered conversation')];
      }));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(ValueKey('search_tile_${scope.tile}')));
      await tester.pumpAndSettle();

      expect(find.byType(OmiErrorState), findsOneWidget);
      expect(find.byType(OmiEmptyState), findsNothing);
      expect(find.text(scope.title), findsOneWidget);
      await tester.tap(find.text('Try Again'));
      await tester.pumpAndSettle();

      expect(requests, [(scope.folder, scope.starred), (scope.folder, scope.starred)]);
      expect(find.byType(OmiErrorState), findsNothing);
      expect(find.text('Recovered conversation'), findsOneWidget);
    });
  }

  testWidgets('a hung Starred request offers retry even if the search field contains only spaces', (tester) async {
    final pending = Completer<List<ServerConversation>>();
    await _pumpSearch(tester, _BrowseSource((_, __) => pending.future));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('search_tile_starred')));
    await tester.pump();
    await tester.enterText(find.byType(TextField), ' ');
    await tester.pump(const Duration(seconds: 16));
    await tester.pump();

    expect(find.byType(OmiSpinner), findsNothing);
    expect(find.byType(OmiErrorState), findsOneWidget);
    expect(find.text('Try Again'), findsOneWidget);
  });

  for (final failsLate in [false, true]) {
    testWidgets('late Starred retry (failure: $failsLate) cannot replace a newer folder', (tester) async {
      final retry = Completer<List<ServerConversation>>();
      var attempts = 0;
      await _pumpSearch(tester, _BrowseSource((folder, starred) async {
        if (folder == 'work') return [_conversation('folder', 'Folder result')];
        if (++attempts == 1) throw const FormatException();
        return retry.future;
      }));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('search_tile_starred')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Try Again'));
      await tester.pump();
      expect(find.byType(OmiSpinner), findsOneWidget);
      await tester.tap(find.byType(OmiBackButton));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('search_tile_folder_work')));
      await tester.pumpAndSettle();
      expect(find.text('Folder result'), findsOneWidget);

      if (failsLate) {
        retry.completeError(const FormatException());
      } else {
        retry.complete([_conversation('stale', 'Stale conversation')]);
      }
      await tester.pumpAndSettle();
      expect(find.text('Folder result'), findsOneWidget);
      expect(find.text('Stale conversation'), findsNothing);
      expect(find.byType(OmiErrorState), findsNothing);
    });
  }

  test('conversation search carries a 15s deadline with zero retries', () {
    final source = File('lib/backend/http/api/conversations.dart').readAsStringSync();
    final fn = RegExp(r'searchConversationsServerResult[\s\S]*?makeApiCall\(([\s\S]*?)\);').firstMatch(source);
    expect(fn, isNotNull, reason: 'searchConversationsServerResult must go through makeApiCall');
    expect(fn!.group(1), contains('timeout: const Duration(seconds: 15)'));
    expect(fn.group(1), contains('retries: 0'));
  });
}
