import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/providers/conversation_provider.dart';

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  test('signed-out failure does not retry or request daily summaries', () async {
    var signedIn = true;
    var fetchCalls = 0;
    var dailySummaryCalls = 0;
    final response = Completer<({List<ServerConversation> items, bool ok})>();
    final provider = ConversationProvider(
      conversationListFetcher: () {
        fetchCalls++;
        return response.future;
      },
      dailySummariesChecker: () async {
        dailySummaryCalls++;
        return false;
      },
      isSignedIn: () => signedIn,
    );
    addTearDown(provider.dispose);

    final initialFetch = provider.getInitialConversations();
    signedIn = false;
    response.complete((items: <ServerConversation>[], ok: false));
    await initialFetch;

    expect(fetchCalls, 1);
    expect(dailySummaryCalls, 0);
    expect(provider.isAwaitingInitialFetchRetry, isFalse);
  });

  test('clearUserData invalidates an in-flight failure before it can retry', () async {
    final response = Completer<({List<ServerConversation> items, bool ok})>();
    var dailySummaryCalls = 0;
    final provider = ConversationProvider(
      conversationListFetcher: () => response.future,
      dailySummariesChecker: () async {
        dailySummaryCalls++;
        return false;
      },
      isSignedIn: () => true,
    );
    addTearDown(provider.dispose);

    final initialFetch = provider.getInitialConversations();
    provider.clearUserData();
    response.complete((items: <ServerConversation>[], ok: false));
    await initialFetch;

    expect(dailySummaryCalls, 0);
    expect(provider.conversationsLoadFailed, isFalse);
    expect(provider.isAwaitingInitialFetchRetry, isFalse);
  });

  test('signed-in transient failure keeps the existing retry behavior', () async {
    var dailySummaryCalls = 0;
    final provider = ConversationProvider(
      conversationListFetcher: () async => (items: <ServerConversation>[], ok: false),
      dailySummariesChecker: () async {
        dailySummaryCalls++;
        return false;
      },
      isSignedIn: () => true,
    );
    addTearDown(provider.dispose);

    await provider.getInitialConversations();

    expect(dailySummaryCalls, 0);
    expect(provider.conversationsLoadFailed, isTrue);
    expect(provider.isAwaitingInitialFetchRetry, isTrue);
  });

  testWidgets('pausing before a retry preserves its delay until a request runs', (tester) async {
    var foreground = true;
    var calls = 0;
    final provider = ConversationProvider(
      foreground: () => foreground,
      conversationListFetcher: () async {
        calls++;
        return (items: <ServerConversation>[], ok: calls == 6);
      },
      isSignedIn: () => true,
    );
    addTearDown(provider.dispose);

    await provider.getInitialConversations();
    for (final seconds in [2, 4, 6, 8, 15]) {
      final before = calls;
      for (var i = 0; i < 4; i++) {
        foreground = false;
        provider.debugApplyPollForeground();
        await tester.pump(const Duration(seconds: 20));
        foreground = true;
        provider.debugApplyPollForeground();
      }
      await tester.pump(Duration(milliseconds: seconds * 1000 - 1));
      expect(calls, before);
      await tester.pump(const Duration(milliseconds: 1));
      expect(calls, before + 1);
    }
    expect(provider.conversationsLoadFailed, isFalse);
    await tester.pump(const Duration(seconds: 30));
    expect(calls, 6);
  });

  testWidgets('a stale response cannot cancel the retry for a newer failure', (tester) async {
    final slow = Completer<({List<ServerConversation> items, bool ok})>();
    var calls = 0;
    final provider = ConversationProvider(
      conversationListFetcher: () async {
        if (++calls == 1) return slow.future;
        return (items: <ServerConversation>[], ok: calls == 3);
      },
      isSignedIn: () => true,
    );
    addTearDown(provider.dispose);

    final first = provider.getInitialConversations();
    await provider.getInitialConversations();
    slow.complete((items: <ServerConversation>[], ok: true));
    await first;
    expect(provider.isAwaitingInitialFetchRetry, isTrue);
    await tester.pump(const Duration(seconds: 2));
    expect(calls, 3);
    expect(provider.conversationsLoadFailed, isFalse);
  });

  testWidgets('clearing an account while paused discards the deferred retry', (tester) async {
    var foreground = true;
    final provider = ConversationProvider(
      foreground: () => foreground,
      conversationListFetcher: () async => (items: <ServerConversation>[], ok: false),
      isSignedIn: () => true,
    );
    addTearDown(provider.dispose);

    await provider.getInitialConversations();
    foreground = false;
    provider.debugApplyPollForeground();
    provider.clearUserData();
    foreground = true;
    provider.debugApplyPollForeground();
    expect(provider.isAwaitingInitialFetchRetry, isFalse);
  });

  testWidgets('a failed reconnect refresh keeps the initial retry with cached rows', (tester) async {
    var calls = 0;
    final provider = ConversationProvider(
      conversationListFetcher: () async {
        calls++;
        return (items: <ServerConversation>[], ok: calls == 3);
      },
      isSignedIn: () => true,
    );
    addTearDown(provider.dispose);
    provider.conversations = [_conversation('cached')];

    await provider.getInitialConversations();
    await provider.forceRefreshConversations();
    expect(provider.conversations.single.id, 'cached');
    expect(provider.isAwaitingInitialFetchRetry, isTrue);
    await tester.pump(const Duration(seconds: 2));
    expect(calls, 3);
    expect(provider.conversationsLoadFailed, isFalse);
  });

  testWidgets('reconnect retries leave search intact and resume after it closes', (tester) async {
    var calls = 0;
    final provider = ConversationProvider(
      conversationListFetcher: () async => (items: <ServerConversation>[], ok: ++calls == 3),
      conversationSearchFetcher: (query,
              {page, limit, required includeDiscarded, startDate, endDate, speakerId}) async =>
          ([_conversation('match')], 1, 1),
      isSignedIn: () => true,
    );
    addTearDown(provider.dispose);

    await provider.getInitialConversations();
    await provider.searchConversations('needle');
    await provider.forceRefreshConversations();
    await tester.pump(const Duration(seconds: 5));
    expect(provider.previousQuery, 'needle');
    expect(provider.searchedConversations.single.id, 'match');
    expect(calls, 2);
    await provider.searchConversations('');
    await tester.pump(const Duration(seconds: 2));
    expect(calls, 3);
    expect(provider.conversationsLoadFailed, isFalse);
  });

  testWidgets('closing search during a recent window still retries the full first page', (tester) async {
    final recent = Completer<({List<ServerConversation> items, bool ok})>();
    var calls = 0;
    final provider = ConversationProvider(
      conversationListFetcher: () async {
        if (++calls == 2) return recent.future;
        return (items: <ServerConversation>[], ok: calls == 3);
      },
      conversationSearchFetcher: (query,
              {page, limit, required includeDiscarded, startDate, endDate, speakerId}) async =>
          ([_conversation('match')], 1, 1),
      isSignedIn: () => true,
    );
    addTearDown(provider.dispose);

    await provider.getInitialConversations();
    final window = provider.refreshRecentConversations(DateTime.utc(2026));
    await provider.searchConversations('needle');
    await tester.pump(const Duration(seconds: 2));
    await provider.searchConversations('');
    await tester.pump(const Duration(seconds: 2));
    expect(calls, 2);
    recent.complete((items: <ServerConversation>[], ok: true));
    await window;
    expect(provider.isAwaitingInitialFetchRetry, isTrue);
    await tester.pump(const Duration(seconds: 2));
    expect(calls, 3);
    expect(provider.conversationsLoadFailed, isFalse);
  });

  testWidgets('a failed reconnect that supersedes the first read still retries', (tester) async {
    final slow = Completer<({List<ServerConversation> items, bool ok})>();
    var calls = 0;
    final provider = ConversationProvider(
      conversationListFetcher: () async {
        if (++calls == 1) return slow.future;
        return (items: <ServerConversation>[], ok: calls == 3);
      },
      isSignedIn: () => true,
    );
    addTearDown(provider.dispose);

    final first = provider.getInitialConversations();
    await provider.forceRefreshConversations();
    slow.complete((items: <ServerConversation>[], ok: false));
    await first;
    await tester.pump(const Duration(seconds: 2));
    expect(calls, 3);
    expect(provider.conversationsLoadFailed, isFalse);
  });

  for (final changeAccount in [false, true]) {
    testWidgets('a superseded refresh cannot swallow a retry (change account: $changeAccount)', (tester) async {
      final slow = Completer<({List<ServerConversation> items, bool ok})>();
      var calls = 0;
      final provider = ConversationProvider(
        conversationListFetcher: () async {
          if (++calls == 1) return slow.future;
          return (items: <ServerConversation>[], ok: calls == (changeAccount ? 4 : 3));
        },
        isSignedIn: () => true,
      );
      addTearDown(provider.dispose);

      final old = provider.forceRefreshConversations();
      if (changeAccount) provider.clearUserData();
      await provider.getInitialConversations();
      final current = provider.forceRefreshConversations();
      slow.complete((items: [_conversation('old')], ok: true));
      await Future.wait([old, current]);
      expect(provider.conversations, isEmpty);
      await tester.pump(const Duration(seconds: 2));
      expect(calls, changeAccount ? 4 : 3);
      expect(provider.conversationsLoadFailed, isFalse);
    });
  }

  test('successful initial fetch still checks daily summaries', () async {
    var dailySummaryCalls = 0;
    final provider = ConversationProvider(
      conversationListFetcher: () async => (items: <ServerConversation>[], ok: true),
      dailySummariesChecker: () async {
        dailySummaryCalls++;
        return true;
      },
      isSignedIn: () => true,
    );
    addTearDown(provider.dispose);

    await provider.getInitialConversations();

    expect(dailySummaryCalls, 1);
    expect(provider.hasDailySummaries, isTrue);
    expect(provider.isAwaitingInitialFetchRetry, isFalse);
  });

  test('clearUserData invalidates an in-flight search result', () async {
    final response = Completer<(List<ServerConversation>, int, int)>();
    final provider = ConversationProvider(
      conversationSearchFetcher: (query, {page, limit, required includeDiscarded, startDate, endDate, speakerId}) =>
          response.future,
      isSignedIn: () => true,
    );
    addTearDown(provider.dispose);

    final search = provider.searchConversations('old account');
    provider.clearUserData();
    response.complete(([_conversation('old-search-result')], 1, 1));
    await search;

    expect(provider.searchedConversations, isEmpty);
    expect(provider.groupedConversations, isEmpty);
  });

  test('clearUserData invalidates an in-flight search pagination result', () async {
    final response = Completer<(List<ServerConversation>, int, int)>();
    final provider = ConversationProvider(
      conversationSearchFetcher: (query, {page, limit, required includeDiscarded, startDate, endDate, speakerId}) =>
          response.future,
      isSignedIn: () => true,
    );
    addTearDown(provider.dispose);
    provider.previousQuery = 'old account';
    provider.currentSearchPage = 1;
    provider.totalSearchPages = 2;

    final searchMore = provider.searchMoreConversations();
    provider.clearUserData();
    response.complete(([_conversation('old-page-result')], 2, 2));
    await searchMore;

    expect(provider.searchedConversations, isEmpty);
    expect(provider.groupedConversations, isEmpty);
  });
}

ServerConversation _conversation(String id) => ServerConversation(
      id: id,
      createdAt: DateTime.utc(2026),
      structured: Structured('Old account', 'Must not reappear'),
    );
