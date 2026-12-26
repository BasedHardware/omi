import 'dart:async';

import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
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

void main() {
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
      test('missing sources stay hidden but recoverable through offline reopen, target=$target', () async {
        final prefs = SharedPreferencesUtil()..cachedConversations = [row('a'), row('b'), row('other')];
        var refreshes = 0;
        var released = false;
        ConversationProvider make() => ConversationProvider(
              isSignedIn: () => true,
              mergeConversationFetcher: (id) async => released && id != 'target' ? ApiSuccess(row(id)) : missing,
              conversationListFetcher: () async {
                refreshes++;
                return (items: <ServerConversation>[], ok: refreshes == 1);
              },
            )
              ..mergeProbeInterval = const Duration(milliseconds: 5)
              ..mergeProbeLimit = const Duration(milliseconds: 80);
        final provider = make()
          ..conversations = [row('a'), row('b')]
          ..searchedConversations = [row('a')]
          ..processingConversations = [row('b')];
        provider.watchMerge(['a', 'b'], targetId: target);
        await until(() => refreshes > 0 && !provider.isLoadingConversations);
        provider.upsertConversation(row('a'));
        expect(provider.conversations.map((c) => c.id), isNot(contains('a')));
        expect(provider.searchedConversations.map((c) => c.id), isNot(contains('a')));
        expect(provider.processingConversations, isEmpty);
        expect((await prefs.loadCachedConversations()).map((c) => c.id), unorderedEquals(['a', 'b', 'other']));
        expect(journal(), contains('"a"'));
        provider.dispose();

        final reopened = make();
        addTearDown(reopened.dispose);
        await reopened.showCachedConversations();
        expect(reopened.conversations.map((c) => c.id), ['other']);
        reopened.conversations.clear();
        await reopened.fetchConversations();
        expect(reopened.conversations.map((c) => c.id), ['other']);
        await until(() => refreshes >= 3);
        expect((await prefs.loadCachedConversations()).map((c) => c.id), unorderedEquals(['a', 'b', 'other']));
        released = true;
        await reopened.fetchConversations();
        await until(() => !journal().contains('"a"'));
        expect(reopened.conversations.map((c) => c.id), unorderedEquals(['a', 'b', 'other']));
      });
    }

    test('an unrelated page cannot retire missing sources before confirmed completion', () async {
      final prefs = SharedPreferencesUtil()..cachedConversations = [row('a'), row('b'), row('unrelated-undo')];
      var refreshes = 0;
      final provider = ConversationProvider(
        isSignedIn: () => true,
        mergeConversationFetcher: (_) async => missing,
        conversationListFetcher: () async {
          refreshes++;
          return (items: [row('other'), row('a')], ok: true);
        },
      )
        ..mergeProbeInterval = const Duration(milliseconds: 5)
        ..conversations = [row('a'), row('b')]
        ..memoriesToDelete = {'unrelated-undo': row('unrelated-undo')};
      addTearDown(provider.dispose);
      provider.watchMerge(['a', 'b']);
      await until(() => refreshes > 0 && !provider.isLoadingConversations);
      await provider.fetchConversations(restoreMergeWatches: false);
      await until(() => prefs.cachedConversations.any((c) => c.id == 'other'));
      expect(provider.conversations.map((c) => c.id), ['other']);
      expect(prefs.cachedConversations.map((c) => c.id), unorderedEquals(['a', 'b', 'other', 'unrelated-undo']));
      await provider.onMergeCompleted('target', ['a', 'b'], merged: row('target'));
      expect(prefs.cachedConversations.map((c) => c.id), unorderedEquals(['target', 'other', 'unrelated-undo']));
      expect(journal(), isNot(contains('"a"')));
    });

    test('a merge the server rejected starts no watch and leaves no journal', () async {
      PlatformManager.initializeForLocalHarness();
      final provider = ConversationProvider(isSignedIn: () => true)
        ..mergeAdmissionOverride = (_) async => (response: null, rejected: true);
      addTearDown(provider.dispose);
      provider.mergingConversationIds.addAll(['a', 'b']);
      expect(await provider.initiateConversationMerge(conversationIds: ['a', 'b']), isNull);
      expect(provider.mergingConversationIds, isEmpty);
      await Future<void>.delayed(const Duration(milliseconds: 20));
      expect(journal(), isEmpty);
    });

    test('a merge whose answer was lost is still watched', () async {
      PlatformManager.initializeForLocalHarness();
      final provider = ConversationProvider(
        isSignedIn: () => true,
        mergeConversationFetcher: (id) async => ApiSuccess(row(id, status: ConversationStatus.merging)),
      )..mergeAdmissionOverride = (_) async => (response: null, rejected: false);
      addTearDown(provider.dispose);
      await provider.initiateConversationMerge(conversationIds: ['a', 'b']);
      await until(() => journal().contains('"a"'));
    });

    test('released originals stay selectable through refresh and restart and can be merged again', () async {
      PlatformManager.initializeForLocalHarness();
      var status = ConversationStatus.merging;
      ServerConversation serverRow(String id) => row(id, status: status);
      ConversationProvider make() => ConversationProvider(
            isSignedIn: () => true,
            mergeConversationFetcher: (id) async => ApiSuccess(serverRow(id)),
            conversationLifecycleFetcher: (id) async => (item: serverRow(id), ok: true),
            conversationListFetcher: () async => (items: [serverRow('a'), serverRow('b')], ok: true),
          );
      final provider = make()
        ..conversations = [row('a'), row('b')]
        ..mergeProbeInterval = const Duration(milliseconds: 5)
        ..mergeProbeLimit = const Duration(milliseconds: 200)
        ..mergeRecoveryInterval = const Duration(milliseconds: 20);
      provider.watchMerge(['a', 'b'], targetId: 'target');
      await until(() => provider.processingConversations.length == 2); // Entered slow recovery.
      expect(journal(), contains('"target"'));
      expect(provider.isConversationEligibleForMerge('a'), isFalse);

      status = ConversationStatus.completed;
      await until(() => provider.processingConversations.isEmpty);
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
