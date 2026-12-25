import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/providers/conversation_provider.dart';

// A list fetch that throws must release Home's loading latch; otherwise Home
// stays on the shimmer and load-more is blocked for the rest of the session.
void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'fixture-owner'});
    await SharedPreferencesUtil.init();
  });

  test('a throwing full fetch releases the loading latch', () async {
    final provider = ConversationProvider(
      conversationListFetcher: () async => throw StateError('boom'),
      isSignedIn: () => true,
    );
    addTearDown(provider.dispose);

    await expectLater(provider.fetchConversations(), throwsStateError);

    expect(provider.isLoadingConversations, isFalse);
  });

  test('a throwing refresh releases the loading latch', () async {
    final provider = ConversationProvider(
      conversationListFetcher: () async => throw StateError('boom'),
      isSignedIn: () => true,
    );
    addTearDown(provider.dispose);

    await expectLater(provider.forceRefreshConversations(), throwsStateError);

    expect(provider.isLoadingConversations, isFalse);
  });

  test('a throwing load-more releases the latch and a retry can run', () async {
    final provider = ConversationProvider(
      conversationListFetcher: () async => (
        items: List<ServerConversation>.generate(50, (i) => _conversation('page-$i')),
        ok: true,
      ),
      isSignedIn: () => true,
    );
    addTearDown(provider.dispose);
    await provider.fetchConversations();
    expect(provider.hasMoreConversations, isTrue);

    var calls = 0;
    provider.conversationPageFetcherOverride = () async {
      calls++;
      if (calls == 1) throw StateError('boom');
      return (items: [_conversation('later')], ok: true, truncated: false);
    };

    await expectLater(provider.getMoreConversationsFromServer(), throwsStateError);
    expect(provider.isLoadingConversations, isFalse);

    expect(await provider.getMoreConversationsFromServer(), isTrue);
    expect(calls, 2);
    expect(provider.conversations.map((row) => row.id), contains('later'));
  });
}

ServerConversation _conversation(String id) => ServerConversation(
      id: id,
      createdAt: DateTime.utc(2026),
      structured: Structured('Title', 'Overview'),
      status: ConversationStatus.completed,
    );
