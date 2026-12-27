import 'dart:async';
import 'dart:convert';

import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';
import 'package:omi/pages/conversations/home/home_model.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/services/conversation_merge_watch.dart';
import 'package:omi/utils/platform/platform_manager.dart';

ServerConversation row(String id, {ConversationStatus status = ConversationStatus.completed}) => ServerConversation(
      id: id,
      createdAt: DateTime.utc(2026, 10, 1),
      structured: Structured(id, 'summary'),
      status: status,
    );
const missing = ApiFailure<ServerConversation>(ApiProblem(ApiProblemKind.notFound, statusCode: 404));

class _RefuseWrite extends InMemorySharedPreferencesStore {
  _RefuseWrite(this.key) : super.withData({'flutter.uid': 'merge-owner'});
  final String key;

  @override
  Future<bool> setValue(String valueType, String name, Object value) async {
    if (name == 'flutter.$key') return false;
    return super.setValue(valueType, name, value);
  }
}

void main() {
  for (final failing in ['s49', 't']) {
    test('persistent error on $failing backs off without reusing stale 404s', () {
      fakeAsync((clock) {
        var reads = 0;
        var recovered = false;
        var completed = false;
        final watch = ConversationMergeWatch(
            sourceIds: List.generate(50, (i) => 's$i'),
            targetId: 't',
            fetch: (id) async {
              reads++;
              if (id == failing && !recovered) return const ApiFailure(ApiProblem(ApiProblemKind.server));
              if (id == 's0' && recovered) return ApiSuccess(row(id));
              return id == 't' ? ApiSuccess(row('t')) : missing;
            },
            isCurrent: () => true,
            onCompleted: (_) async {
              completed = true;
            },
            onRefresh: (_) async {},
            interval: const Duration(seconds: 4),
            limit: const Duration(minutes: 3));
        clock.elapse(const Duration(seconds: 115));
        expect(reads, lessThan(60));
        recovered = true;
        final before = reads;
        clock.elapse(const Duration(seconds: 45));
        expect(reads, greaterThanOrEqualTo(before + 50));
        expect(completed, isFalse);
        watch.cancel();
      });
    });
  }

  for (final kind in [
    ApiProblemKind.transport,
    ApiProblemKind.paymentRequired,
    ApiProblemKind.forbidden,
    ApiProblemKind.unprocessable,
    ApiProblemKind.server,
    ApiProblemKind.decode
  ]) {
    test('$kind is not evidence that a source was deleted', () {
      fakeAsync((clock) {
        final server = <String, ApiResult<ServerConversation>>{
          'a': ApiFailure(ApiProblem(kind)),
          'b': missing,
          'target': ApiSuccess(row('target'))
        };
        var completed = false;
        final watch = ConversationMergeWatch(
            sourceIds: ['a', 'b'],
            targetId: 'target',
            fetch: (id) async => server[id]!,
            isCurrent: () => true,
            onCompleted: (_) async {
              completed = true;
            },
            onRefresh: (_) async {},
            interval: const Duration(seconds: 1),
            limit: const Duration(minutes: 3));
        clock.elapse(const Duration(seconds: 2));
        expect(completed, false);
        server['a'] = missing;
        clock.elapse(const Duration(seconds: 1));
        expect(completed, true);
        watch.cancel();
      });
    });
  }

  test('a completed original is never mistaken for the new merged target', () {
    fakeAsync((clock) {
      final server = <String, ApiResult<ServerConversation>>{
        'a': ApiSuccess(row('a')),
        'b': missing,
        'target': ApiSuccess(row('target'))
      };
      final completed = <String>[];
      final watch = ConversationMergeWatch(
          sourceIds: ['a', 'b'],
          targetId: 'target',
          fetch: (id) async => server[id]!,
          isCurrent: () => true,
          onCompleted: (target) async {
            completed.add(target.id);
          },
          onRefresh: (_) async {},
          interval: const Duration(seconds: 1),
          limit: const Duration(minutes: 3));
      clock.elapse(const Duration(seconds: 1));
      expect(completed, isEmpty);
      server['a'] = missing;
      server['target'] = ApiSuccess(row('target', status: ConversationStatus.processing));
      clock.elapse(const Duration(seconds: 1));
      expect(completed, isEmpty);
      server['target'] = ApiSuccess(row('target'));
      clock.elapse(const Duration(seconds: 1));
      expect(completed, ['target']);
      watch.cancel();
    });
  });

  test('a known target settles only when every original is confirmed released in one probe', () {
    fakeAsync((clock) {
      ApiResult<ServerConversation> second = ApiSuccess(row('b', status: ConversationStatus.merging));
      final refreshes = <MergeRefreshReason>[];
      final watch = ConversationMergeWatch(
          sourceIds: ['a', 'b'],
          targetId: 'target',
          fetch: (id) async => id == 'a' ? ApiSuccess(row('a')) : second,
          isCurrent: () => true,
          onCompleted: (_) async => fail('released originals are not a merged target'),
          onRefresh: (reason) async => refreshes.add(reason),
          interval: const Duration(seconds: 1),
          limit: const Duration(minutes: 3));
      clock.elapse(const Duration(seconds: 1));
      second = const ApiFailure(ApiProblem(ApiProblemKind.transport));
      clock.elapse(const Duration(seconds: 1));
      second = missing;
      clock.elapse(const Duration(seconds: 1));
      expect(refreshes, isEmpty);
      second = ApiSuccess(row('b'));
      clock.elapse(const Duration(seconds: 1));
      expect(refreshes, [MergeRefreshReason.sourcesReleased]);
      clock.elapse(const Duration(minutes: 4));
      expect(refreshes, hasLength(1));
      watch.cancel();
    });
  });

  test('old server without target ID refreshes only after every source returns 404', () {
    fakeAsync((clock) {
      final refreshes = <MergeRefreshReason>[];
      final watch = ConversationMergeWatch(
          sourceIds: ['a', 'b'],
          targetId: null,
          fetch: (_) async => missing,
          isCurrent: () => true,
          onCompleted: (_) async => fail('no target'),
          onRefresh: (reason) async {
            refreshes.add(reason);
          },
          interval: const Duration(seconds: 1),
          limit: const Duration(minutes: 3));
      clock.elapse(const Duration(seconds: 5));
      expect(refreshes, [MergeRefreshReason.sourcesGone]);
      watch.cancel();
    });
  });

  test('deadline cancels probes and requests a nonterminal refresh once', () {
    fakeAsync((clock) {
      final refreshes = <MergeRefreshReason>[];
      var reads = 0;
      final watch = ConversationMergeWatch(
          sourceIds: ['a', 'b'],
          targetId: 'target',
          fetch: (id) async {
            reads++;
            return ApiSuccess(row(id, status: ConversationStatus.processing));
          },
          isCurrent: () => true,
          onCompleted: (_) async => fail('unfinished'),
          onRefresh: (reason) async {
            refreshes.add(reason);
          },
          interval: const Duration(seconds: 1),
          limit: const Duration(seconds: 3));
      clock.elapse(const Duration(seconds: 4));
      final stoppedAt = reads;
      clock.elapse(const Duration(minutes: 2));
      expect(reads, stoppedAt);
      expect(refreshes, [MergeRefreshReason.inconclusive]);
      watch.cancel();
    });
  });

  test('a slow server cleanup remains observed after the fast polling window without push', () {
    fakeAsync((clock) {
      var done = false;
      var completed = false;
      var recoveryRefreshes = 0;
      var reads = 0;
      final watch = ConversationMergeWatch(
          sourceIds: ['a', 'b'],
          targetId: 'target',
          fetch: (id) async {
            reads++;
            return id == 'target'
                ? ApiSuccess(row('target'))
                : done
                    ? missing
                    : ApiSuccess(row(id, status: ConversationStatus.merging));
          },
          isCurrent: () => true,
          onCompleted: (_) async {
            completed = true;
          },
          onRefresh: (_) async => fail('must keep observing the admitted operation'),
          onRecoveryRefresh: () async {
            recoveryRefreshes++;
          },
          interval: const Duration(seconds: 1),
          limit: const Duration(seconds: 3),
          recoveryInterval: const Duration(seconds: 10),
          recoveryLimit: const Duration(minutes: 1));
      clock.elapse(const Duration(seconds: 4));
      expect(completed, false);
      expect(recoveryRefreshes, 1);
      final fastReads = reads;
      clock.elapse(const Duration(seconds: 5));
      expect(reads, fastReads, reason: 'recovery probes use the lower bounded rate');
      done = true;
      clock.elapse(const Duration(seconds: 10));
      expect(completed, true);
      watch.cancel();
    });
  });

  test('unreadable target never announces success after missing source reads', () {
    fakeAsync((clock) {
      final refreshes = <MergeRefreshReason>[];
      final watch = ConversationMergeWatch(
          sourceIds: ['a', 'b'],
          targetId: 'target',
          fetch: (id) async => id == 'target'
              ? const ApiFailure<ServerConversation>(ApiProblem(ApiProblemKind.paymentRequired))
              : missing,
          isCurrent: () => true,
          onCompleted: (_) async => fail('locked target cannot complete'),
          onRefresh: (reason) async {
            refreshes.add(reason);
          },
          interval: const Duration(seconds: 1),
          limit: const Duration(seconds: 3));
      clock.elapse(const Duration(seconds: 5));
      expect(refreshes, [MergeRefreshReason.sourcesGone]);
      watch.cancel();
    });
  });

  test('deadline refresh failure is contained and cannot escape as an unhandled timer error', () {
    fakeAsync((clock) {
      final watch = ConversationMergeWatch(
          sourceIds: ['a', 'b'],
          targetId: 'target',
          fetch: (id) async => ApiSuccess(row(id, status: ConversationStatus.processing)),
          isCurrent: () => true,
          onCompleted: (_) async => fail('unfinished'),
          onRefresh: (_) async => throw StateError('synthetic cache unavailable'),
          interval: const Duration(seconds: 1),
          limit: const Duration(seconds: 3));
      clock.elapse(const Duration(seconds: 5));
      watch.cancel();
    });
  });

  test('an account/backend fence suppresses a late in-flight read', () {
    fakeAsync((clock) {
      final result = Completer<ApiResult<ServerConversation>>();
      var current = true;
      final watch = ConversationMergeWatch(
          sourceIds: ['a', 'b'],
          targetId: 'target',
          fetch: (_) => result.future,
          isCurrent: () => current,
          onCompleted: (_) async => fail('stale completion'),
          onRefresh: (_) async => fail('stale refresh'),
          interval: const Duration(seconds: 1),
          limit: const Duration(seconds: 3));
      clock.elapse(const Duration(seconds: 1));
      current = false;
      result.complete(missing);
      clock.elapse(const Duration(seconds: 5));
      watch.cancel();
    });
  });

  for (final status in [ConversationStatus.completed, ConversationStatus.merging]) {
    test('a deadline reports whether the sources were still there and $status', () {
      fakeAsync((clock) {
        final refreshes = <MergeRefreshReason>[];
        final watch = ConversationMergeWatch(
            sourceIds: ['a', 'b'],
            targetId: null,
            fetch: (id) async => ApiSuccess(row(id, status: status)),
            isCurrent: () => true,
            onCompleted: (_) async => fail('no target'),
            onRefresh: (reason) async => refreshes.add(reason),
            interval: const Duration(seconds: 1),
            limit: const Duration(seconds: 3),
            recoveryLimit: const Duration(seconds: 3));
        clock.elapse(const Duration(seconds: 2));
        expect(refreshes, isEmpty);
        clock.elapse(const Duration(seconds: 8));
        expect(refreshes, [
          status == ConversationStatus.completed ? MergeRefreshReason.sourcesReleased : MergeRefreshReason.inconclusive
        ]);
        watch.cancel();
      });
    });
  }

  test('a deadline during an in-flight probe keeps the last conclusive source reads', () {
    fakeAsync((clock) {
      final refreshes = <MergeRefreshReason>[];
      Map<String, ServerConversation> released = const {};
      var reads = 0;
      Completer<ApiResult<ServerConversation>>? stalled;
      late final ConversationMergeWatch watch;
      watch = ConversationMergeWatch(
          sourceIds: ['a', 'b'],
          targetId: null,
          fetch: (id) {
            reads++;
            if (reads <= 2) return Future.value(ApiSuccess(row(id)));
            return (stalled ??= Completer<ApiResult<ServerConversation>>()).future;
          },
          isCurrent: () => true,
          onCompleted: (_) async => fail('no target'),
          onRefresh: (reason) async {
            refreshes.add(reason);
            released = watch.releasedSources;
          },
          interval: const Duration(seconds: 1),
          limit: const Duration(seconds: 3));
      clock.elapse(const Duration(seconds: 2));
      expect(refreshes, isEmpty);
      clock.elapse(const Duration(seconds: 1));
      expect(refreshes, [MergeRefreshReason.sourcesReleased]);
      expect(released.keys, unorderedEquals(['a', 'b']));
      stalled?.complete(missing);
      watch.cancel();
    });
  });

  test('older admission response without target ID remains decodable', () {
    final response = MergeConversationsResponse.fromJson({
      'status': 'merging',
      'message': 'Merge started',
      'conversation_ids': ['a', 'b'],
    });
    expect(response.mergedConversationId, isNull);
    expect(response.conversationIds, ['a', 'b']);
  });

  group('persisted provider watch', () {
    setUp(() async {
      Env.overrideApiBaseUrl('http://127.0.0.1:1/');
      SharedPreferences.setMockInitialValues({'uid': 'merge-owner'});
      await SharedPreferencesUtil.init();
    });
    tearDown(Env.clearApiBaseUrlOverrideForTesting);

    test('reopen resumes the same new target without push and removes originals from cache', () async {
      var done = false;
      ApiResult<ServerConversation> fetch(String id) => done && id != 'target' ? missing : ApiSuccess(row(id));
      ConversationProvider make() => ConversationProvider(
            mergeConversationFetcher: (id) async => fetch(id),
            isSignedIn: () => true,
            conversationListFetcher: () async => (items: [row('a'), row('b')], ok: true),
          )..mergeProbeInterval = const Duration(milliseconds: 5);
      final before = make();
      before.watchMerge(['a', 'b'], targetId: 'target');
      before.dispose();
      final reopened = make();
      addTearDown(reopened.dispose);
      final completion = Completer<void>();
      reopened.addListener(() {
        if (!completion.isCompleted && reopened.conversations.any((c) => c.id == 'target')) completion.complete();
      });
      await reopened.fetchConversations();
      done = true;
      await completion.future.timeout(const Duration(seconds: 5));
      expect(reopened.conversations.map((c) => c.id), ['target']);
      expect((await SharedPreferencesUtil().loadCachedConversations()).map((c) => c.id), ['target']);
      expect(SharedPreferencesUtil().getString('pendingConversationMerges:merge-owner'), contains('[]'));
    });

    String journal() => SharedPreferencesUtil().getString('pendingConversationMerges:merge-owner');

    Future<void> until(bool Function() done) async {
      for (var i = 0; i < 500 && !done(); i++) {
        await Future<void>.delayed(const Duration(milliseconds: 10));
      }
      expect(done(), isTrue);
    }

    for (final target in [null, 'target']) {
      for (final failure in [ApiProblemKind.notFound, ApiProblemKind.server, ApiProblemKind.transport]) {
        test('unreadable result keeps originals through offline reopen, $target $failure', () async {
          final prefs = SharedPreferencesUtil()..cachedConversations = [row('a'), row('b')];
          var refreshes = 0;
          ConversationProvider make() => ConversationProvider(
                isSignedIn: () => true,
                mergeConversationFetcher: (id) async => id == target ? ApiFailure(ApiProblem(failure)) : missing,
                conversationListFetcher: () async {
                  refreshes++;
                  return (items: <ServerConversation>[], ok: false);
                },
                conversationSearchFetcher: (query,
                        {page, limit, required includeDiscarded, startDate, endDate, speakerId}) async =>
                    ([row('a'), row('b')], 1, 1),
              )
                ..mergeProbeInterval = const Duration(milliseconds: 5)
                ..mergeProbeLimit = const Duration(milliseconds: 70);
          final provider = make()..conversations = [row('a'), row('b')];
          await provider.searchConversations('needle');
          provider.watchMerge(['a', 'b'], targetId: target);
          await until(() => refreshes > 0 && !provider.isLoadingConversations);
          expect(provider.previousQuery, 'needle');
          expect(provider.searchedConversations.map((c) => c.id), unorderedEquals(['a', 'b']));
          expect(provider.conversations.map((c) => c.id), unorderedEquals(['a', 'b']));
          expect(journal(), contains('"a"'));
          provider.dispose();
          final reopened = make();
          addTearDown(reopened.dispose);
          await reopened.showCachedConversations();
          expect(reopened.conversations.map((c) => c.id), unorderedEquals(['a', 'b']));
          await reopened.fetchConversations();
          expect(prefs.cachedConversations.map((c) => c.id), unorderedEquals(['a', 'b']));
        });
      }
    }

    test('a page started before admission cannot replace the pending rows or their saved copies', () async {
      final prefs = SharedPreferencesUtil()..cachedConversations = [row('a'), row('b')];
      final first = Completer<({List<ServerConversation> items, bool ok})>();
      var started = false;
      final provider = ConversationProvider(
        isSignedIn: () => true,
        mergeConversationFetcher: (_) async => missing,
        conversationListFetcher: () {
          started = true;
          return first.future;
        },
      )..conversations = [row('a'), row('b')];
      addTearDown(provider.dispose);
      final refresh = provider.fetchConversations();
      await until(() => started);
      provider.watchMerge(['a', 'b'], targetId: 'target');
      first.complete((
        items: [
          ServerConversation(
              id: 'old',
              createdAt: DateTime.utc(2025),
              structured: Structured('', ''),
              status: ConversationStatus.completed)
        ],
        ok: true
      ));
      await refresh;
      await until(() => prefs.cachedConversations.any((c) => c.id == 'old'));
      expect(provider.conversations.map((c) => c.id), unorderedEquals(['a', 'b', 'old']));
      expect(prefs.cachedConversations.map((c) => c.id), unorderedEquals(['a', 'b', 'old']));
    });

    for (final target in [null, 'target']) {
      test('a complete page without a replacement retains both originals, $target', () async {
        final prefs = SharedPreferencesUtil()..cachedConversations = [row('a'), row('b')];
        var unavailable = true;
        final provider = ConversationProvider(
          isSignedIn: () => true,
          mergeConversationFetcher: (id) async {
            if (!unavailable) return missing;
            if (target == null) throw TimeoutException('no detail response');
            return const ApiFailure(ApiProblem(ApiProblemKind.transport));
          },
          conversationListFetcher: () async => (items: [row('a')], ok: true),
        )..conversations = [row('a'), row('b')];
        addTearDown(provider.dispose);
        provider.watchMerge(['a', 'b'], targetId: target);
        await provider.fetchConversations();
        expect(provider.conversations.map((c) => c.id), unorderedEquals(['a', 'b']));
        unavailable = false;
        await provider.fetchConversations();
        expect(provider.conversations.map((c) => c.id), unorderedEquals(['a', 'b']));
        expect(prefs.cachedConversations.map((c) => c.id), unorderedEquals(['a', 'b']));
        expect(journal(), contains('"a"'));
      });
    }

    test('a completed list target replaces originals once, including after reopen and a citation', () async {
      final prefs = SharedPreferencesUtil()..cachedConversations = [row('a'), row('b'), row('undo')];
      var probes = 0;
      ConversationProvider make() => ConversationProvider(
            isSignedIn: () => true,
            mergeConversationFetcher: (_) async {
              probes++;
              return missing;
            },
            conversationListFetcher: () async => (items: [row('target')], ok: true),
          );
      final provider = make()
        ..conversations = [row('a'), row('b')]
        ..memoriesToDelete = {'undo': row('undo')};
      provider.watchMerge(['a', 'b'], targetId: 'target');
      await provider.fetchConversations();
      await until(() => !journal().contains('"a"'));
      expect(provider.conversations.map((c) => c.id), ['target']);
      expect(provider.addConversationWithDateGrouped(row('a')).$1, -1);
      expect(provider.conversations.single.id, 'target');
      await until(() => prefs.cachedConversations.any((c) => c.id == 'target'));
      expect(prefs.cachedConversations.map((c) => c.id), unorderedEquals(['target', 'undo']));
      expect(journal(), isNot(contains('"a"')));
      provider.dispose();
      final reopened = make();
      addTearDown(reopened.dispose);
      await reopened.showCachedConversations();
      expect(reopened.conversations.map((c) => c.id), isNot(contains('a')));
      await reopened.fetchConversations();
      expect(probes, 2);
    });

    for (final header in ['x-omi-has-more', 'x-omi-list-truncated']) {
      test('an incomplete page ($header) keeps pending originals on a cold refresh', () async {
        final prefs = SharedPreferencesUtil()..cachedConversations = [row('a'), row('b')];
        final api = ConversationApi(
            baseUrl: 'http://127.0.0.1:1/',
            send: (_) async => http.Response(jsonEncode([row('other').toJson()]), 200, headers: {header: 'true'}));
        final provider = ConversationProvider(
            isSignedIn: () => true, conversationApi: api, mergeConversationFetcher: (_) async => missing);
        addTearDown(provider.dispose);
        provider.watchMerge(['a', 'b']);
        await provider.fetchConversations();
        expect(provider.conversations.map((r) => r.id), unorderedEquals(['a', 'b', 'other']));
        await until(() => prefs.cachedConversations.length == 3);
        expect(journal(), contains('"a"'));
      });
    }

    test('a matching target on an older page cannot retire either original', () async {
      var first = true;
      final prefs = SharedPreferencesUtil()..cachedConversations = [row('a'), row('b')];
      final api = ConversationApi(
          baseUrl: 'http://127.0.0.1:1/',
          send: (_) async {
            final more = first;
            first = false;
            return http.Response(jsonEncode([row(more ? 'other' : 'target').toJson()]), 200,
                headers: {'x-omi-has-more': '$more'});
          });
      final provider = ConversationProvider(
          isSignedIn: () => true, conversationApi: api, mergeConversationFetcher: (_) async => missing)
        ..conversations = [row('a'), row('b')];
      addTearDown(provider.dispose);
      provider.watchMerge(['a', 'b'], targetId: 'target');
      await provider.fetchConversations();
      expect(provider.conversations.map((r) => r.id), unorderedEquals(['a', 'b', 'other']));
      expect(await provider.getMoreConversationsFromServer(), isTrue);
      expect(provider.conversations.map((r) => r.id), unorderedEquals(['a', 'b', 'other', 'target']));
      expect(prefs.cachedConversations.map((r) => r.id), containsAll(['a', 'b']));
      expect(journal(), contains('"a"'));
    });

    for (final flag in ['home_hidden', 'failed', 'noise', 'queued', 'missing']) {
      for (final path in ['pull', 'push', 'poll']) {
        test('$path cannot replace originals with $flag target', () async {
          final wire = Map<String, dynamic>.of(row('t').toJson());
          if (flag == 'home_hidden') wire['home_hidden'] = true;
          if (flag == 'failed') wire['tile_state'] = 'failed';
          if (flag == 'noise') wire['home_step'] = 'noise';
          if (flag == 'queued') wire['status'] = 'queued';
          if (flag == 'missing') wire.remove('status');
          final target = ServerConversation.fromJson(wire);
          final prefs = SharedPreferencesUtil()..cachedConversations = [row('a'), row('b')];
          var reads = 0;
          final provider = ConversationProvider(
            isSignedIn: () => true,
            mergeConversationFetcher: (id) async {
              reads++;
              return id == 't' ? ApiSuccess(target) : missing;
            },
            conversationListFetcher: () async => (items: [target], ok: true),
          )..conversations = [row('a'), row('b')];
          addTearDown(provider.dispose);
          if (path == 'poll') provider.mergeProbeInterval = const Duration(milliseconds: 5);
          provider.watchMerge(['a', 'b'], targetId: 't');
          if (path == 'poll') await until(() => reads >= 3);
          if (path == 'pull') await provider.fetchConversations();
          if (path == 'push') await provider.onMergeCompleted('t', ['a', 'b'], merged: target);
          await Future<void>.delayed(const Duration(milliseconds: 30));
          final home = buildHome(HomeInputs(
            now: DateTime.utc(2026, 10, 2),
            listed: provider.conversations,
            defaultView: true,
            showFiltered: false,
          ));
          expect(home.rows.whereType<HomeConversationRow>().map((r) => r.conversation.id), containsAll(['a', 'b']));
          expect(prefs.cachedConversations.map((r) => r.id), containsAll(['a', 'b']));
          expect(journal(), contains('"t"'));
        });
      }
    }

    test('a different push target cannot retire originals even with all 404s', () async {
      final provider = ConversationProvider(isSignedIn: () => true, mergeConversationFetcher: (_) async => missing)
        ..conversations = [row('a'), row('b')];
      addTearDown(provider.dispose);
      provider.watchMerge(['a', 'b'], targetId: 't');
      await provider.onMergeCompleted('other', ['b', 'a'], merged: row('other'));
      expect(provider.conversations.map((r) => r.id), unorderedEquals(['a', 'b']));
      expect(journal(), contains('"t"'));
    });

    test('a refused result cache write leaves the originals and the link for retry', () async {
      SharedPreferences.setMockInitialValues({});
      SharedPreferencesStorePlatform.instance = _RefuseWrite('cachedConversations');
      await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
      final provider = ConversationProvider(isSignedIn: () => true, mergeConversationFetcher: (_) async => missing)
        ..conversations = [row('a'), row('b')];
      addTearDown(provider.dispose);
      await provider.onMergeCompleted('t', ['a', 'b'], merged: row('t'));
      expect(provider.conversations.map((r) => r.id), unorderedEquals(['a', 'b']));
      expect(journal(), contains('"t"'));
    });

    test('undo cannot restore a retired original after verified completion', () async {
      final provider = ConversationProvider(isSignedIn: () => true, mergeConversationFetcher: (_) async => missing)
        ..conversations = [row('a'), row('b')];
      addTearDown(provider.dispose);
      await provider.deleteConversationLocally(row('a'));
      await provider.onMergeCompleted('t', ['a', 'b'], merged: row('t'));
      await provider.undoDeletedConversation(row('a'));
      expect(provider.conversations.single.id, 't');
      expect(provider.isConversationEligibleForMerge('t'), isTrue);
    });

    test('a completion on another device recovers from one 503 without another event', () async {
      final prefs = SharedPreferencesUtil()..cachedConversations = [row('a'), row('b')];
      var first = true;
      final provider = ConversationProvider(
        isSignedIn: () => true,
        mergeConversationFetcher: (id) async {
          if (first) {
            first = false;
            return const ApiFailure(ApiProblem(ApiProblemKind.server, statusCode: 503));
          }
          return id == 't' ? ApiSuccess(row('t')) : missing;
        },
      )
        ..conversations = [row('a'), row('b')]
        ..mergeProbeInterval = const Duration(milliseconds: 30);
      addTearDown(provider.dispose);
      await provider.onMergeCompleted('t', ['a', 'b'], merged: row('t'));
      expect(journal(), contains('"t"'));
      await until(() => !journal().contains('"t"'));
      expect(provider.conversations.single.id, 't');
      expect(prefs.cachedConversations.single.id, 't');
    });

    test('a lost cross-device detail read resumes after restart', () async {
      final prefs = SharedPreferencesUtil()..cachedConversations = [row('a'), row('b')];
      final first = ConversationProvider(
          isSignedIn: () => true, conversationLifecycleFetcher: (_) async => (item: null, ok: false));
      await first.onMergeCompleted('t', ['a', 'b']);
      first.dispose();
      expect(journal(), contains('"t"'));
      final reopened = ConversationProvider(
          isSignedIn: () => true, mergeConversationFetcher: (id) async => id == 't' ? ApiSuccess(row('t')) : missing)
        ..mergeProbeInterval = const Duration(milliseconds: 10);
      addTearDown(reopened.dispose);
      await reopened.showCachedConversations();
      await until(() => !journal().contains('"t"'));
      expect(prefs.cachedConversations.single.id, 't');
    });

    test('the disk holds the scrolled rows and journal before admission without a refresh', () async {
      PlatformManager.initializeForLocalHarness();
      final prefs = SharedPreferencesUtil()..cachedConversations = [row('first')];
      final ids = List.generate(50, (index) => 'selected-$index');
      final load = Completer<List<ServerConversation>>();
      final admission = Completer<MergeAdmission>();
      var sent = false;
      final provider = ConversationProvider(isSignedIn: () => true, conversationCacheLoader: () => load.future)
        ..conversations = [row('first'), ...ids.map((id) => row(id))]
        ..selectedConversationIds.addAll(ids)
        ..mergeAdmissionOverride = (_) {
          sent = true;
          return admission.future;
        };
      addTearDown(provider.dispose);
      final merge = provider.initiateConversationMerge(conversationIds: provider.markSelectedAsMergingAndExit());
      await Future<void>.delayed(Duration.zero);
      expect(sent, isFalse);
      load.complete(prefs.cachedConversations);
      await until(() => sent);
      final reopened = ConversationProvider(isSignedIn: () => true);
      addTearDown(reopened.dispose);
      await reopened.showCachedConversations();
      expect(reopened.conversations.map((r) => r.id), unorderedEquals(['first', ...ids]));
      expect(journal(), contains('"selected-49"'));
      admission.complete((response: null, rejected: true));
      await merge;
      expect(journal(), isNot(contains('"selected-49"')));
    });

    for (final failure in [
      'read',
      'cachedConversations',
      'cachedConversationsOwner',
      'pendingConversationMerges:merge-owner',
      'missing row'
    ]) {
      test('no merge request after a failed save or stale confirmation: $failure', () async {
        PlatformManager.initializeForLocalHarness();
        SharedPreferences.setMockInitialValues({});
        SharedPreferencesStorePlatform.instance = _RefuseWrite(failure);
        await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
        var sent = false;
        final provider = ConversationProvider(
            isSignedIn: () => true,
            conversationCacheLoader: () async {
              if (failure == 'read') throw StateError('read failed');
              return [];
            })
          ..conversations = [row('a'), if (failure != 'missing row') row('b')]
          ..selectedConversationIds.addAll(['a', 'b'])
          ..mergeAdmissionOverride = (_) async {
            sent = true;
            return (response: null, rejected: false);
          };
        addTearDown(provider.dispose);
        expect(
            await provider.initiateConversationMerge(conversationIds: provider.markSelectedAsMergingAndExit()), isNull);
        expect(sent, isFalse);
        expect(provider.mergingConversationIds, isEmpty);
        expect(journal(), isNot(contains('"a"')));
      });
    }

    for (final target in [null, 't']) {
      test('an expired unresolved merge protects its originals and result from a second request: $target', () async {
        PlatformManager.initializeForLocalHarness();
        var sent = false;
        final provider = ConversationProvider(
            isSignedIn: () => true,
            conversationListFetcher: () async => (items: <ServerConversation>[], ok: false),
            mergeConversationFetcher: (_) async => const ApiFailure(ApiProblem(ApiProblemKind.server)))
          ..conversations = [row('a'), row('b'), row('t'), row('c')]
          ..mergeProbeLimit = const Duration(milliseconds: 20)
          ..mergeAdmissionOverride = (_) async {
            sent = true;
            return (response: null, rejected: true);
          };
        addTearDown(provider.dispose);
        provider.watchMerge(['a', 'b'], targetId: target);
        await until(() => provider.mergingConversationIds.isEmpty);
        expect(provider.isConversationEligibleForMerge('a'), isFalse);
        if (target != null) expect(provider.isConversationEligibleForMerge(target), isFalse);
        for (final pair in [
          ['b', 'a'],
          if (target != null) [target, 'c']
        ]) {
          provider.selectedConversationIds.addAll(pair);
          await provider.initiateConversationMerge(conversationIds: provider.markSelectedAsMergingAndExit());
          expect(sent, isFalse);
          expect(journal(), contains('"a"'));
          if (target != null) expect(journal(), contains('"t"'));
        }
      });
    }

    for (final rejected in [true, false]) {
      test('protect scrolled originals at confirmation until admission answers, rejected=$rejected', () async {
        PlatformManager.initializeForLocalHarness();
        final prefs = SharedPreferencesUtil()..cachedConversations = [row('first')];
        final admission = Completer<MergeAdmission>();
        final provider = ConversationProvider(
          isSignedIn: () => true,
          mergeConversationFetcher: (_) async => fail('no poll before admission'),
          conversationListFetcher: () async => (items: [row('other')], ok: true),
        )
          ..conversations = [row('first'), row('a'), row('b')]
          ..selectedConversationIds.addAll(['a', 'b'])
          ..mergeAdmissionOverride = (_) => admission.future;
        addTearDown(provider.dispose);
        final ids = provider.markSelectedAsMergingAndExit();
        final merge = provider.initiateConversationMerge(conversationIds: ids);
        await provider.fetchConversations();
        await until(() => prefs.cachedConversations.any((r) => r.id == 'other'));
        expect(provider.conversations.map((r) => r.id), containsAll(ids));
        expect(prefs.cachedConversations.map((r) => r.id), containsAll(ids));
        admission.complete((
          response: rejected
              ? null
              : MergeConversationsResponse(
                  status: 'merging', message: '', conversationIds: ids, mergedConversationId: 'target'),
          rejected: rejected
        ));
        await merge;
        expect(provider.isConversationMerging('a'), !rejected);
        expect(journal().contains('"a"'), !rejected);
        final reopened = ConversationProvider(isSignedIn: () => true);
        addTearDown(reopened.dispose);
        await reopened.showCachedConversations();
        expect(reopened.conversations.map((r) => r.id), containsAll(ids));
      });
    }

    for (final reason in ['deleted', 'present', 'unavailable', 'mixed']) {
      test('leave both originals when the target or a source is unresolved: $reason', () async {
        final prefs = SharedPreferencesUtil()..cachedConversations = [row('a'), row('b')];
        if (reason == 'deleted') await prefs.recordConfirmedConversationDelete('target');
        final calls = <String>[];
        final provider = ConversationProvider(
          isSignedIn: () => true,
          mergeConversationFetcher: (id) async {
            calls.add(id);
            if (id == 'b' && reason == 'present') return ApiSuccess(row(id));
            if (id == 'b' && reason == 'unavailable') return const ApiFailure(ApiProblem(ApiProblemKind.transport));
            return missing;
          },
          conversationListFetcher: () async => (items: [if (reason == 'mixed') row('a'), row('target')], ok: true),
        )..conversations = [row('a'), row('b')];
        addTearDown(provider.dispose);
        provider.watchMerge(['a', 'b'], targetId: 'target');
        await provider.fetchConversations();
        await Future<void>.delayed(const Duration(milliseconds: 20));
        expect(calls, reason == 'mixed' || reason == 'deleted' ? isEmpty : equals(['a', 'b']));
        expect(provider.conversations.map((r) => r.id), containsAll(['a', 'b']));
        expect(prefs.cachedConversations.map((r) => r.id), containsAll(['a', 'b']));
        expect(journal(), contains('"a"'));
      });
    }

    test('a pull shares the poll in progress without waiting for the source reads', () async {
      final read = Completer<ApiResult<ServerConversation>>();
      final calls = <String>[];
      final provider = ConversationProvider(
        isSignedIn: () => true,
        mergeConversationFetcher: (id) async {
          calls.add(id);
          return id == 'a' ? await read.future : missing;
        },
        conversationListFetcher: () async => (items: [row('target')], ok: true),
      )
        ..conversations = [row('a'), row('b')]
        ..mergeProbeInterval = const Duration(milliseconds: 20);
      addTearDown(provider.dispose);
      provider.watchMerge(['a', 'b'], targetId: 'target');
      await until(() => calls.isNotEmpty);
      await provider.fetchConversations().timeout(const Duration(seconds: 1));
      await Future<void>.delayed(const Duration(milliseconds: 40));
      expect(calls, ['a']);
      expect(provider.conversations.map((r) => r.id), containsAll(['a', 'b', 'target']));
      read.complete(missing);
      await until(() => provider.conversations.length == 1);
      expect(provider.conversations.single.id, 'target');
      expect(calls.where((id) => id != 'target'), ['a', 'b']);
    });

    test('a deadline and an empty successful page cannot retire originals without a target', () async {
      final prefs = SharedPreferencesUtil()..cachedConversations = [row('a'), row('b')];
      var refreshes = 0;
      final provider = ConversationProvider(
        isSignedIn: () => true,
        mergeConversationFetcher: (_) async => missing,
        conversationListFetcher: () async {
          refreshes++;
          return (items: <ServerConversation>[], ok: true);
        },
      )
        ..conversations = [row('a'), row('b')]
        ..mergeProbeInterval = const Duration(milliseconds: 5)
        ..mergeProbeLimit = const Duration(milliseconds: 35);
      addTearDown(provider.dispose);
      provider.watchMerge(['a', 'b'], targetId: 'target');
      await until(() => refreshes > 0 && !provider.isLoadingConversations);
      expect(provider.conversations.map((r) => r.id), unorderedEquals(['a', 'b']));
      expect(prefs.cachedConversations.map((r) => r.id), unorderedEquals(['a', 'b']));
      expect(journal(), contains('"target"'));
    });

    test('a push cannot bypass the source checks or choose another target', () async {
      final provider = ConversationProvider(
        isSignedIn: () => true,
        mergeConversationFetcher: (id) async => id == 'b' ? ApiSuccess(row('b')) : missing,
      )..conversations = [row('a'), row('b')];
      addTearDown(provider.dispose);
      provider.watchMerge(['a', 'b'], targetId: 'target');
      await provider.onMergeCompleted('other', ['a', 'b'], merged: row('other'));
      await provider.onMergeCompleted('target', ['a', 'b'], merged: row('target'));
      await provider.onMergeCompleted('other', ['a'], merged: row('other'));
      expect(provider.conversations.map((r) => r.id), unorderedEquals(['a', 'b']));
      expect(journal(), contains('"target"'));
    });

    test('a superseded list cannot use its late detail to retire an original', () async {
      final prefs = SharedPreferencesUtil()..cachedConversations = [row('a'), row('b')];
      final read = Completer<ApiResult<ServerConversation>>();
      var waiting = false;
      final provider = ConversationProvider(
        isSignedIn: () => true,
        mergeConversationFetcher: (id) {
          waiting = true;
          return read.future;
        },
        conversationListFetcher: () async => (items: waiting ? [row('a'), row('b')] : [row('target')], ok: true),
      )..conversations = [row('a'), row('b')];
      addTearDown(provider.dispose);
      provider.watchMerge(['a', 'b'], targetId: 'target');
      await provider.fetchConversations().timeout(const Duration(seconds: 1));
      await until(() => waiting);
      await provider.fetchConversations();
      read.complete(missing);
      await Future<void>.delayed(const Duration(milliseconds: 20));
      expect(provider.conversations.map((r) => r.id), containsAll(['a', 'b']));
      expect(prefs.cachedConversations.map((r) => r.id), containsAll(['a', 'b']));
    });

    test('rollback with one confirmed deletion restores the survivor even if Home is offline', () async {
      final prefs = SharedPreferencesUtil()..cachedConversations = [row('a'), row('b')];
      await prefs.recordConfirmedConversationDelete('b');
      final provider = ConversationProvider(
        isSignedIn: () => true,
        mergeConversationFetcher: (id) async => id == 'a' ? ApiSuccess(row('a')) : missing,
        conversationListFetcher: () async => (items: <ServerConversation>[], ok: false),
        conversationSearchFetcher: (query,
                {page, limit, required includeDiscarded, startDate, endDate, speakerId}) async =>
            ([row('a'), row('b')], 1, 1),
      )
        ..mergeProbeInterval = const Duration(milliseconds: 5)
        ..mergeProbeLimit = const Duration(milliseconds: 80);
      addTearDown(provider.dispose);
      provider.watchMerge(['a', 'b'], targetId: 'target');
      await until(() => provider.mergingConversationIds.isEmpty);
      expect(provider.conversations.single.id, 'a');
      expect(prefs.cachedConversations.single.id, 'a');
      await provider.searchConversations('needle');
      expect(provider.searchedConversations.single.id, 'a');
      expect(journal(), isNot(contains('"a"')));
    });

    test('a compact rollback keeps the cached on-device transcript', () async {
      final spoken = row('a').withTranscriptSegments([
        TranscriptSegment(
            id: 's',
            text: 'kept',
            speaker: 'SPEAKER_00',
            isUser: true,
            personId: null,
            translations: [],
            start: 0,
            end: 1,
            sttProvider: 'on_device:test')
      ]);
      final prefs = SharedPreferencesUtil()..cachedConversations = [spoken, row('b')];
      final provider = ConversationProvider(
        isSignedIn: () => true,
        mergeConversationFetcher: (id) async => ApiSuccess(row(id)),
        conversationListFetcher: () async => (items: <ServerConversation>[], ok: false),
      )..mergeProbeInterval = const Duration(milliseconds: 5);
      addTearDown(provider.dispose);
      provider.watchMerge(['a', 'b'], targetId: 'target');
      await until(() => provider.mergingConversationIds.isEmpty);
      expect(prefs.cachedConversations.firstWhere((c) => c.id == 'a').transcriptSegments.single.text, 'kept');
    });

    test('a merge the server rejected starts no watch and leaves no journal', () async {
      PlatformManager.initializeForLocalHarness();
      final provider = ConversationProvider(isSignedIn: () => true)
        ..conversations = [row('a'), row('b')]
        ..mergeAdmissionOverride = (_) async => (response: null, rejected: true);
      addTearDown(provider.dispose);
      provider.mergingConversationIds.addAll(['a', 'b']);
      expect(await provider.initiateConversationMerge(conversationIds: ['a', 'b']), isNull);
      expect(provider.mergingConversationIds, isEmpty);
      await Future<void>.delayed(const Duration(milliseconds: 20));
      expect(journal(), isNot(contains('"a"')));
    });

    test('a merge whose answer was lost is still watched', () async {
      PlatformManager.initializeForLocalHarness();
      final provider = ConversationProvider(
        isSignedIn: () => true,
        mergeConversationFetcher: (id) async => ApiSuccess(row(id, status: ConversationStatus.merging)),
      )
        ..conversations = [row('a'), row('b')]
        ..mergeAdmissionOverride = (_) async => (response: null, rejected: false);
      addTearDown(provider.dispose);
      await provider.initiateConversationMerge(conversationIds: ['a', 'b']);
      await until(() => journal().contains('"a"'));
    });

    test('released originals stay selectable through refresh and restart and can be merged again', () async {
      PlatformManager.initializeForLocalHarness();
      var refreshes = 0;
      var status = ConversationStatus.merging;
      ServerConversation serverRow(String id) => row(id, status: status);
      ConversationProvider make() => ConversationProvider(
            isSignedIn: () => true,
            mergeConversationFetcher: (id) async => ApiSuccess(serverRow(id)),
            conversationLifecycleFetcher: (id) async => (item: serverRow(id), ok: true),
            conversationListFetcher: () async {
              refreshes++;
              return (items: [serverRow('a'), serverRow('b')], ok: true);
            },
          );
      final provider = make()
        ..conversations = [row('a'), row('b')]
        ..mergeProbeInterval = const Duration(milliseconds: 5)
        ..mergeProbeLimit = const Duration(milliseconds: 200)
        ..mergeRecoveryInterval = const Duration(milliseconds: 20);
      provider.watchMerge(['a', 'b'], targetId: 'target');
      await until(() => refreshes > 0); // Entered slow recovery.
      expect(provider.conversations.map((r) => r.id), unorderedEquals(['a', 'b']));
      expect(journal(), contains('"target"'));
      expect(provider.isConversationEligibleForMerge('a'), isFalse);

      status = ConversationStatus.completed;
      await until(() => provider.mergingConversationIds.isEmpty);
      expect(journal(), isNot(contains('"target"')));
      expect(provider.mergingConversationIds, isEmpty);
      expect(provider.isConversationEligibleForMerge('a'), isTrue);
      await provider.fetchConversations();
      expect(provider.mergingConversationIds, isEmpty);
      provider.dispose();

      final reopened = make();
      addTearDown(reopened.dispose);
      await reopened.fetchConversations();
      for (final id in ['a', 'b']) {
        expect(reopened.isConversationMerging(id), isFalse);
        expect(reopened.isConversationEligibleForMerge(id), isTrue);
        reopened.toggleConversationSelection(id);
      }
      expect(reopened.canMerge, isTrue);
      reopened.mergeAdmissionOverride = (ids) async => (
            response: MergeConversationsResponse(
                status: 'merging', message: '', conversationIds: ids, mergedConversationId: 'retry'),
            rejected: false,
          );
      await reopened.initiateConversationMerge();
      expect(journal(), contains('"retry"'));
      expect(reopened.mergingConversationIds, unorderedEquals(['a', 'b']));
    });

    test('released originals can be selected after a failed list refresh and an offline restart', () async {
      PlatformManager.initializeForLocalHarness();
      ServerConversation merging(String id) => row(id, status: ConversationStatus.merging);
      await SharedPreferencesUtil().cacheConversations([merging('a'), merging('b'), row('other')]);
      var refreshes = 0;
      ConversationProvider make() => ConversationProvider(
            isSignedIn: () => true,
            mergeConversationFetcher: (id) async => ApiSuccess(row(id)),
            conversationListFetcher: () async {
              refreshes++;
              return (items: <ServerConversation>[], ok: false);
            },
          );
      final provider = make()
        ..mergeProbeInterval = const Duration(milliseconds: 5)
        ..conversations = [merging('a')]
        ..searchedConversations = [merging('a')]
        ..processingConversations = [merging('b')];
      provider.watchMerge(['a', 'b'], targetId: 'target');
      await until(() => refreshes > 0);

      void selectOriginals(ConversationProvider home) {
        for (final id in ['a', 'b']) {
          expect(home.isConversationMerging(id), isFalse);
          expect(home.isConversationEligibleForMerge(id), isTrue);
          home.toggleConversationSelection(id);
        }
        expect(home.canMerge, isTrue);
      }

      selectOriginals(provider);
      expect(provider.processingConversations, isEmpty);
      expect(provider.searchedConversations.single.status, ConversationStatus.completed);
      expect(journal(), isNot(contains('"target"')));
      provider.dispose();

      final reopened = make();
      addTearDown(reopened.dispose);
      expect(await reopened.fetchConversations(), isFalse);
      expect(reopened.conversations.map((c) => c.id), unorderedEquals(['a', 'b', 'other']));
      selectOriginals(reopened);
    });

    test('an expired watch without a target whose sources never merged drops its journal row', () async {
      final provider = ConversationProvider(
        isSignedIn: () => true,
        mergeConversationFetcher: (id) async => ApiSuccess(row(id)),
        conversationListFetcher: () async => (items: [row('a'), row('b')], ok: true),
      )
        ..mergeProbeInterval = const Duration(milliseconds: 5)
        ..mergeProbeLimit = const Duration(milliseconds: 200);
      addTearDown(provider.dispose);
      provider.watchMerge(['a', 'b']);
      await until(() => journal().contains('"a"'));
      await until(() => !journal().contains('"a"'));
      expect(provider.mergingConversationIds, isEmpty);

      final reopened = ConversationProvider(
        isSignedIn: () => true,
        conversationListFetcher: () async => (items: [row('a'), row('b')], ok: true),
      );
      addTearDown(reopened.dispose);
      await reopened.fetchConversations();
      expect(reopened.mergingConversationIds, isEmpty, reason: 'a refresh does not bring back "merging"');
    });

    test('signing out forgets the pending merge journal', () async {
      final provider = ConversationProvider(isSignedIn: () => true);
      addTearDown(provider.dispose);
      provider.watchMerge(['a', 'b'], targetId: 'target');
      await until(() => journal().contains('"a"'));
      provider.clearUserData();
      await until(() => journal().isEmpty);
    });

    test('another backend does not restore this backend journal', () async {
      final before = ConversationProvider(isSignedIn: () => true);
      before.watchMerge(['a', 'b'], targetId: 'target');
      before.dispose();
      Env.overrideApiBaseUrl('http://127.0.0.1:2/');
      var reads = 0;
      final reopened = ConversationProvider(
          isSignedIn: () => true,
          mergeConversationFetcher: (_) async {
            reads++;
            return missing;
          },
          conversationListFetcher: () async => (items: <ServerConversation>[], ok: true));
      addTearDown(reopened.dispose);
      await reopened.fetchConversations();
      expect(reopened.mergingConversationIds, isEmpty);
      expect(reads, 0);
    });
  });
}
