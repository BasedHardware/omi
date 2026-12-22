import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/providers/conversation_provider.dart';

final _start = DateTime.utc(2026, 10, 20, 12);

ServerConversation _row(String id,
        {String title = 'Cached',
        DateTime? at,
        ConversationStatus status = ConversationStatus.completed,
        String? mergedInto,
        bool deleted = false,
        bool discarded = false,
        List<TranscriptSegment> segments = const []}) =>
    ServerConversation(
        id: id,
        createdAt: at ?? _start,
        structured: Structured(title, 'Synthetic summary'),
        status: status,
        syncMergedInto: mergedInto,
        deleted: deleted,
        discarded: discarded,
        transcriptSegments: segments);

List<TranscriptSegment> _said(int count) => [
      for (var i = 0; i < count; i++)
        TranscriptSegment(
            id: 's-$i',
            text: 'Synthetic transcript $i',
            speaker: 'SPEAKER_00',
            isUser: true,
            personId: null,
            translations: [],
            start: i * 5.0,
            end: i * 5.0 + 4),
    ];

typedef _Answer = ({List<ServerConversation> items, bool ok});
typedef _Page = Future<_Answer> Function();

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner-1'});
    await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
  });

  /// A signed-in account whose first page is [page] and whose cache read is [cache].
  ConversationProvider providerOf(
      {_Page? page, Future<List<ServerConversation>> Function()? cache, bool Function()? isSignedIn}) {
    final provider = ConversationProvider(
      isSignedIn: isSignedIn ?? () => true,
      conversationListFetcher: page ?? () async => (items: <ServerConversation>[], ok: true),
      conversationCacheLoader: cache,
      dailySummariesChecker: () async => false,
    );
    addTearDown(provider.dispose);
    return provider;
  }

  Future<void> cache(List<ServerConversation> rows) => SharedPreferencesUtil().cacheConversations(rows);

  test("last session's rows go on the empty list, newest first, as the cache stored them", () async {
    await cache([
      _row('older', title: 'Design review', at: _start.subtract(const Duration(days: 1))),
      _row('newer', title: 'Standup', at: _start, segments: _said(60)),
    ]);
    final provider = providerOf();
    var notified = 0;
    provider.addListener(() => notified++);

    expect(await provider.showCachedConversations(), isTrue);

    expect(provider.conversations.map((row) => (row.id, row.structured.title)),
        [('newer', 'Standup'), ('older', 'Design review')]);
    expect(provider.conversations.first.transcriptSegments, isEmpty,
        reason: 'Home draws no transcript, and the cache keeps none');
    expect(provider.searchedConversations, same(provider.conversations));
    expect(notified, 1);
    expect(provider.isLoadingConversations, isFalse);
    expect(provider.hasMoreConversations, isFalse,
        reason: 'no page has set a cursor yet, so nothing asks for page two against the cache');
  });

  test('nothing is shown without a cache this account wrote', () async {
    await SharedPreferencesUtil().saveStringList('cachedConversations', [jsonEncode(_row('old').toJson())]);
    expect(await providerOf().showCachedConversations(), isFalse, reason: 'a cache from before accounts were stamped');

    await cache([_row('mine')]);
    SharedPreferencesUtil().uid = 'owner-2';
    expect(await providerOf().showCachedConversations(), isFalse, reason: "another account's cache");
    SharedPreferencesUtil().uid = 'owner-1';

    expect(await providerOf(isSignedIn: () => false).showCachedConversations(), isFalse, reason: 'signed out');
    expect(await (providerOf()..showStarredOnly = true).showCachedConversations(), isFalse,
        reason: 'a filter is active');
    expect(await (providerOf()..showDiscardedConversations = true).showCachedConversations(), isFalse,
        reason: 'a saved list preference filters Home');
    expect(await (providerOf()..conversations = [_row('listed')]).showCachedConversations(), isFalse,
        reason: 'rows are already up');
  });

  test('a confirmed delete, a pending delete and rows Home hides never come back', () async {
    await SharedPreferencesUtil().recordConfirmedConversationDelete('confirmed');
    await cache([_row('confirmed'), _row('kept')]);
    final stored = providerOf();
    expect(await stored.showCachedConversations(), isTrue);
    expect(stored.conversations.map((row) => row.id), ['kept'], reason: 'the stored cache, through the default read');

    // A cache from before the delete was confirmed: the paint keeps its own fence.
    final provider = providerOf(
        cache: () async => [
              _row('kept'),
              _row('confirmed'),
              _row('pending'),
              _row('donor', mergedInto: 'survivor'),
              _row('gone', deleted: true),
              _row('discarded', discarded: true),
              _row('untitled', status: ConversationStatus.processing),
              _row('owned'),
            ])
      ..memoriesToDelete['pending'] = _row('pending');
    provider.addProcessingConversation(_row('owned', status: ConversationStatus.processing));

    expect(await provider.showCachedConversations(), isTrue);

    expect(provider.conversations.map((row) => row.id), ['kept']);
  });

  test('a row delivered while the cache is read wins over the cached copy of its id', () async {
    await cache([_row('same')]);
    final read = Completer<List<ServerConversation>>();
    final provider = providerOf(cache: () => read.future);

    final painting = provider.showCachedConversations();
    await provider.addConversation(_row('same', title: 'Live'));
    read.complete([_row('same', title: 'Stale'), _row('cached-only')]);

    expect(await painting, isTrue);
    expect(provider.conversations.map((row) => (row.id, row.structured.title)),
        [('same', 'Live'), ('cached-only', 'Cached')]);
  });

  test('a fetch that starts while the cache is read leaves the rows to its page', () async {
    await cache([_row('cached')]);
    final read = Completer<List<ServerConversation>>();
    final page = Completer<_Answer>();
    final provider = providerOf(page: () => page.future, cache: () => read.future);

    final painting = provider.showCachedConversations();
    final fetching = provider.fetchConversations();
    read.complete([_row('cached')]);

    expect(await painting, isFalse);
    expect(provider.conversations, isEmpty);
    page.complete((items: [_row('fresh')], ok: true));
    expect(await fetching, isTrue);
    expect(provider.conversations.map((row) => row.id), ['fresh']);
  });

  test('a sign-out, an owner change or a clear while the cache is read abandons the rows', () async {
    await cache([_row('cached')]);
    for (final change in ['sign-out', 'owner', 'clear']) {
      var signedIn = true;
      final read = Completer<List<ServerConversation>>();
      final provider = providerOf(cache: () => read.future, isSignedIn: () => signedIn);

      final painting = provider.showCachedConversations();
      switch (change) {
        case 'sign-out':
          signedIn = false;
        case 'owner':
          SharedPreferencesUtil().uid = 'owner-2';
        case 'clear':
          provider.clearUserData();
      }
      read.complete([_row('cached')]);

      expect(await painting, isFalse, reason: change);
      expect(provider.conversations, isEmpty, reason: change);
      SharedPreferencesUtil().uid = 'owner-1';
    }
  });

  test('the first page replaces the painted rows in place, and its copy of a row wins', () async {
    final stale = _row('same', title: 'Stale title');
    final fresh = _row('same', title: 'Fresh title');
    final newest = _row('fresh', at: _start.add(const Duration(hours: 1)));
    await cache([stale, _row('older', at: _start.subtract(const Duration(days: 10)))]);
    final provider = providerOf(page: () async => (items: [fresh, newest], ok: true));
    expect(await provider.showCachedConversations(), isTrue);
    expect(provider.conversations.map((row) => row.id), ['same', 'older']);

    await provider.getInitialConversations(checkDailySummaries: false);
    expect(provider.conversations.map((row) => row.id), ['fresh', 'same', 'older'],
        reason: "the page's rows; the older cached row stays reachable below, as after any refresh");
    expect(provider.conversations.firstWhere((row) => row.id == 'same').structured.title, 'Fresh title');
    expect(provider.conversationsLoadFailed, isFalse);
  });

  test('a first page that fails keeps the painted rows', () async {
    await cache([_row('same'), _row('older', at: _start.subtract(const Duration(days: 1)))]);
    final provider = providerOf(page: () async => (items: <ServerConversation>[], ok: false));
    expect(await provider.showCachedConversations(), isTrue);

    expect(await provider.fetchConversations(), isFalse);

    expect(provider.conversations.map((row) => row.id), ['same', 'older']);
    expect(provider.conversationsLoadFailed, isTrue);
    expect(provider.isAwaitingInitialFetchRetry, isTrue);
    provider.clearUserData();
  });
}
